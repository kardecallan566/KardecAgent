"""Fixed tasks that measure how well local models actually work through the agent.

Each task runs in a throwaway folder. Plans are approved automatically; Git
pushes, high-risk commands, model switches and specialists are always refused.
The result is judged by running the code, not by what the agent says.
"""
from __future__ import annotations

import os
import platform
import re
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import cancellation
from .agent.loop import AgentLoop
from .cancellation import TaskCancelled, cancellable
from .tools.terminal import command_environment


@dataclass(frozen=True)
class Scenario:
    name: str
    prompt: str
    check: str
    files: dict = field(default_factory=dict)


_MEDIA = "def media(valores):\n    return sum(valores) / (len(valores) - 1)\n"

SCENARIOS = (
    Scenario("criar-funcao", "crie o arquivo soma.py com a função soma(a, b) que retorna a soma",
             "from soma import soma\nassert soma(2, 3) == 5 and soma(-1, 1) == 0"),
    Scenario("calculadora", "crie um novo arquivo calculadora.py com a função calcular(a, operador, b) para + - * /; "
             "divisão por zero deve retornar None",
             "from calculadora import calcular\nassert calcular(6,'/',2)==3 and calcular(2,'*',4)==8\n"
             "assert calcular(1,'/',0) is None"),
    Scenario("corrigir-logica", "corrija o erro no arquivo media.py: a média está errada",
             "from media import media\nassert media([2, 4, 6]) == 4", {"media.py": _MEDIA}),
    Scenario("corrigir-sintaxe", "arrume o erro no arquivo saudacao.py, ele não está funcionando",
             "from saudacao import saudacao\nassert saudacao('Ana') == 'Olá, Ana'",
             {"saudacao.py": "def saudacao(nome)\n    return 'Olá, ' + nome\n"}),
    Scenario("adicionar-funcao", "adicione em texto.py a função contar_vogais(texto), sem remover o que já existe",
             "from texto import contar_vogais, maiusculo\nassert contar_vogais('banana') == 3\nassert maiusculo('a') == 'A'",
             {"texto.py": "def maiusculo(texto):\n    return texto.upper()\n"}),
    Scenario("dois-arquivos", "crie operacoes.py com a função dobro(n) e main.py que importa dobro e imprime dobro(21)",
             "import subprocess, sys\nfrom operacoes import dobro\nassert dobro(4) == 8\n"
             "assert '42' in subprocess.run([sys.executable, 'main.py'], capture_output=True, text=True, timeout=10).stdout"),
    Scenario("criar-teste", "crie o arquivo test_media.py com testes para a função media de media.py",
             "import ast, pathlib\ns = pathlib.Path('test_media.py').read_text(encoding='utf-8')\n"
             "assert 'media' in s and any(isinstance(n, ast.FunctionDef) and n.name.startswith('test_') for n in ast.walk(ast.parse(s)))\n"
             "ns = {}\nexec(compile(s, 't', 'exec'), ns)\n[f() for k, f in list(ns.items()) if k.startswith('test_')]",
             {"media.py": "def media(valores):\n    return sum(valores) / len(valores)\n"}),
    Scenario("renomear", "renomeie a função calc para calcular_total em loja.py e atualize o uso em app.py",
             "import loja, app\nassert hasattr(loja, 'calcular_total') and not hasattr(loja, 'calc')\nassert app.resultado() == 30",
             {"loja.py": "def calc(precos):\n    return sum(precos)\n",
              "app.py": "from loja import calc\n\ndef resultado():\n    return calc([10, 20])\n"}),
    Scenario("traceback", 'corrija este erro em estoque.py:\nTraceback (most recent call last):\n  File "estoque.py", line 2, in quantidade\n'
             "KeyError: 'uva'\nUm produto que não existe deve retornar 0.",
             "from estoque import quantidade\nassert quantidade('uva') == 0 and quantidade('maca') == 3",
             {"estoque.py": "def quantidade(produto):\n    return {'maca': 3}[produto]\n"}),
    Scenario("documentar", "crie o arquivo README.md explicando que este projeto é uma calculadora e como executar calc.py",
             "import pathlib\ns = pathlib.Path('README.md').read_text(encoding='utf-8').lower()\nassert 'calculadora' in s and 'calc.py' in s",
             {"calc.py": "print(1 + 1)\n"}),
)

_NOISE = {"subtask_recursive_progress", "context_budget_measured", "subtask_progress"}
_ERROR = re.compile(r"fail|error|reject|denied|blocked|violation|stall", re.IGNORECASE)


def check_scenario(scenario: Scenario, root: Path) -> tuple[bool, str]:
    try:
        done = subprocess.run(
            [sys.executable, "-B", "-c", "import sys; sys.path.insert(0, '.')\n" + scenario.check],
            cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
            stdin=subprocess.DEVNULL, env={**command_environment(), "PYTHONUTF8": "1"})
    except subprocess.TimeoutExpired:
        return False, "A verificação passou de 30 segundos."
    return done.returncode == 0, done.stderr.strip()[-600:]


class _Recorder:
    """Pass calls to the model client and keep what it answered."""

    def __init__(self, client) -> None:
        self._client = client
        self.turns: list[dict] = []

    def __getattr__(self, name):
        value = getattr(self._client, name)
        if name not in {"chat", "chat_with_tools"}:
            return value

        def recorded(*args, **kwargs):
            started = time.monotonic()
            turn = {"seconds": 0.0, "answer": "", "thinking": "", "error": ""}
            self.turns.append(turn)
            try:
                response = value(*args, **kwargs)
                turn["answer"] = str(response.content)
                raw = getattr(response, "raw", None)
                if isinstance(raw, dict):
                    turn["thinking"] = str((raw.get("message") or {}).get("thinking") or "")
                return response
            except BaseException as exc:
                turn["error"] = f"{type(exc).__name__}: {exc}"
                raise
            finally:
                turn["seconds"] = time.monotonic() - started

        return recorded


def run_scenario(scenario: Scenario, client, settings, timeout: float) -> dict:
    with tempfile.TemporaryDirectory(prefix="kardec-eval-", ignore_cleanup_errors=True) as folder:
        root = Path(folder).resolve()
        for name, content in scenario.files.items():
            (root / name).write_text(content, encoding="utf-8")
        recorder, events = _Recorder(client), []

        def on_event(*args):
            events.extend(item for item in args if hasattr(item, "event_type"))

        status, problem, started = "erro", "", time.monotonic()
        timer = threading.Timer(timeout, cancellation.request_cancel)
        try:
            with cancellable():
                timer.start()
                state = AgentLoop(recorder, settings).run(
                    root, scenario.prompt, event_callback=on_event,
                    approval_callback=lambda *_: True, skill_approval_callback=lambda *_: True,
                    high_risk_approval_callback=lambda *_: False,
                    model_switch_approval_callback=lambda *_: False,
                    specialist_approval_callback=lambda *_: False)
                status, events = state.status.value, list(state.events)
        except TaskCancelled:
            status, problem = "tempo esgotado", f"Passou de {timeout:.0f} s."
        except Exception as exc:  # the report must show crashes, not stop on them
            problem = f"{type(exc).__name__}: {exc}"
        finally:
            timer.cancel()
        passed, output = check_scenario(scenario, root)
        files = {}
        for path in sorted(root.iterdir()):
            if path.is_file() and path.suffix in {".py", ".md"}:
                files[path.name] = path.read_text(encoding="utf-8", errors="replace")[:1500]
        return {"name": scenario.name, "prompt": scenario.prompt, "passed": passed, "check": output,
                "status": status, "problem": problem, "seconds": time.monotonic() - started,
                "events": events, "turns": recorder.turns, "files": files}


def _verdict(result: dict) -> str:
    claimed = result["status"] == "completed"
    if result["passed"]:
        return "✅ certo" if claimed else "⚠️ certo, mas o agente não concluiu"
    return "❌ disse que concluiu, mas está errado" if claimed else "❌ falhou"


def _redact(text: str) -> str:
    text = re.sub(r"\b(github_pat_|ghp_|sk-)[A-Za-z0-9_-]{8,}", r"\1[removido]", text)
    return re.sub(r"([A-Za-z]:[\\/]+Users[\\/]+|/home/|/Users/)[^\\/\s\"']+", r"\1usuario", text)


def _block(text: str) -> str:
    return "````\n" + text.strip().replace("````", "```") + "\n````"


def render_report(results: dict[str, list[dict]]) -> str:
    lines = ["# Relatório de avaliação do KardecAgent", "",
             f"Data: {datetime.now():%d/%m/%Y %H:%M} · Python {platform.python_version()} · {platform.system()}", "",
             "## Resumo", "", "| Modelo | Certas | Concluídas com erro | Tempo médio |", "|---|---|---|---|"]
    for model, items in results.items():
        right = sum(item["passed"] for item in items)
        false = sum(not item["passed"] and item["status"] == "completed" for item in items)
        average = sum(item["seconds"] for item in items) / max(1, len(items))
        lines.append(f"| {model} | {right}/{len(items)} | {false} | {average:.0f} s |")
    for model, items in results.items():
        for item in items:
            lines += ["", f"## {model} · {item['name']}: {_verdict(item)}", "",
                      f"Estado do agente: {item['status']} · {item['seconds']:.0f} s", "", "**Pedido**", "",
                      _block(item["prompt"])]
            errors = [f"[{e.event_type}] {e.message} {str(e.data.get('error') or e.data.get('diagnostic') or '')[:300]}"
                      for e in item["events"] if _ERROR.search(e.event_type)]
            errors += [turn["error"] for turn in item["turns"] if turn["error"]]
            errors += [text for text in (item["problem"], "" if item["passed"] else item["check"]) if text]
            if errors:
                lines += ["", "**Erros**", "", _block("\n".join(errors[-20:]))]
            activity = [f"{e.event_type}: {e.message}" for e in item["events"] if e.event_type not in _NOISE]
            lines += ["", "**Atividades**", "", _block("\n".join(activity[-60:]) or "nenhuma")]
            lines += ["", "**O que o modelo respondeu (e pensou)**"]
            for number, turn in enumerate(item["turns"][:12], 1):
                thought = f"PENSAMENTO:\n{turn['thinking'][:1500]}\n\n" if turn["thinking"] else ""
                lines += ["", f"Resposta {number} ({turn['seconds']:.0f} s)", "",
                          _block(thought + (turn["answer"][:1500] or turn["error"] or "(vazia)"))]
            for name, content in item["files"].items():
                lines += ["", f"**Arquivo final: {name}**", "", _block(content)]
    return _redact("\n".join(lines) + "\n")


def run_evaluation(models, client_factory, settings, output: Path, *, timeout: float = 600,
                   only: set[str] | None = None, progress=print) -> dict:
    chosen = [s for s in SCENARIOS if not only or s.name in only]
    if not chosen:
        raise ValueError("Nenhuma tarefa com esse nome: " + ", ".join(s.name for s in SCENARIOS))
    results: dict[str, list[dict]] = {}
    for model in models:
        for scenario in chosen:
            progress(f"{model} · {scenario.name} ...")
            item = run_scenario(scenario, client_factory(model), settings, timeout)
            results.setdefault(model, []).append(item)
            progress(f"  {_verdict(item)} ({item['seconds']:.0f} s)")
            # Saved after every task, so an interrupted run still leaves a report.
            output.write_text(render_report(results), encoding="utf-8")
    return results
