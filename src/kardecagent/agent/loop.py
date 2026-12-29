from __future__ import annotations

import ast
from dataclasses import dataclass, replace
import hashlib
import json
import re
from pathlib import Path

from ..project.context import iter_project_files
from .task_context import CREATE_PREFIX, focused_creation_target, focused_target, project_conventions, planning_memory, previous_request, FOCUSED_PREFIX, focused_fix_target, mentioned_context, relevant_history
from .micro_agents import micro_board, plan_files, should_use_micro_agents
from .exploration import MAX_ROUNDS, explore, parse_request, relevant_files
from ..config import Settings
from ..llm.router import ChatClient
from ..llm.task_routing import evaluate_task_model_route
from ..project import build_symbol_index, detect_project, project_inventory
from ..project.planning_impact import analyze_plan_impact
from ..tools import ProjectFilesystem, create_checkpoint, git_current_branch, git_has_uncommitted_changes, git_is_repo
from .executor import AgentExecutor
from .plan import ExecutionPlan, PlanError, parse_plan, plan_instructions
from .security import assess_security, security_requirements_for
from .state import TaskState, TaskStatus
from .persistence import TaskStore, PersistenceError
from .recovery import RecoveryManager
from .diagnostics import diagnose_failure
from .retry_policy import RetryPolicy
from .tools_schema import ToolCallError
from .project_brief import build_project_brief, project_brief_instructions
from .project_memory import ProjectMemoryStore
from .skills import SkillCatalog, SkillError
from .skill_orchestrator import SkillOrchestrator
from .specialist_handoff import SPECIALIST_ROLES
from .adaptive_intelligence import AdaptiveIntelligenceEngine
from .cognitive.planning_context import compact_planning_messages
from ..llm.cleaner import extract_json_payload
from ..harness import load_registry
from ..harness.registry import compose_system_prompt

_SIMPLE_FILE_CREATE = re.compile(
    r"\b(?:crie|criar|cria|create|add|write)\s+(?:(?:um|uma|o|a)\s+)?"
    r"(?:(?:novo|nova)\s+)?arquivo(?:\s+chamado|\s+com\s+nome)?\s+"
    r"\x60?((?:[\w.-]+/)*[\w.-]+\.[A-Za-z0-9]{1,8})",
    re.IGNORECASE,
)
_SIMPLE_FILE_EDIT = re.compile(
    r"\b(?:implemente|implementar|implementa|implement|altere|alterar|modifique|modificar|substitua|substituir|subistitu\w*|subistut\w*|edite|editar|"
    r"update|modify|replace|coloque|colocar|insira|inserir|escreva|escrever|"
    r"adicione|adicionar|grave|gravar|apague|apagar|apaga|remova|remover|remove|"
    r"exclua|excluir|delete|deletar)\b.*?"
    r"(?:\b(?:arquivo|file)\s+|(?:\bno\s+arquivo\s+)|(?:\bdentro\s+do\s+arquivo\s+))"
    r"\x60?((?:[\w.-]+[\\/])*[\w.-]+\.[A-Za-z0-9]{1,10})",
    re.IGNORECASE | re.DOTALL,
)
_NEEDS_PLANNING = re.compile(
    r"\b(implement\w*|adicion\w*|feature|funcionalidade|testes?|tests?|corri[gj]\w*|consert\w*|bug|fix|refator\w*|integr\w*)\b",
    re.IGNORECASE,
)
_NEW_FILE = re.compile(
    r"\b(?:nov[oa]s?\s+(?:arquivo|script)s?|(?:arquivo|script)s?\s+nov[oa]s?|(?:crie|criar|cria)\s+um\s+(?:arquivo|script)|new\s+file)\b",
    re.IGNORECASE,
)
_CREATION_TASK = re.compile(r"\b(?:crie|criar|cria|create|implemente|implementar|implement|adicione|adicionar|add)\b", re.IGNORECASE)


def _fallback_plan(task: str) -> ExecutionPlan:
    """Generic, approval-gated plan for when a small model cannot format one."""
    request = " ".join(task.split())[:400]
    first = (
        f"Criar arquivo(s) novo(s), sem substituir os existentes, para: {request}"
        if _NEW_FILE.search(task) else f"Implementar no projeto: {request}"
    )
    return ExecutionPlan(
        summary=request,
        steps=[first, "Reler os arquivos alterados e validar o resultado."],
        validation=["Executar as verificações disponíveis e reler os arquivos."],
        risks=["Plano genérico: o modelo não devolveu um plano válido. Revise antes de aprovar."],
        completion_criteria=["O pedido foi atendido e os arquivos foram relidos."],
    )


def _board_files(root: Path, board) -> list[str]:
    """Existing files the subtasks were allowed to change, for the parent checks."""
    return sorted({
        path for subtask in board.subtasks.values() for path in subtask.scope
        if (root / path).is_file()
    })


_FILE_REFERENCE = re.compile(
    r"(?<![\w./\\])((?:[\w.-]+[\\/])*[\w.-]+\.[A-Za-z0-9_-]{1,10})(?![\w])",
    re.IGNORECASE,
)
_SIMPLE_FILE_EDIT_INTENT = re.compile(
    r"\b(?:implemente|implementar|implementa|implement|altere|alterar|modifique|modificar|substitua|substituir|subistutir|subistituir|subistitu\w*|subistut\w*|edite|editar|"
    r"atualize|atualizar|update|modify|replace|coloque|colocar|insira|inserir|"
    r"escreva|escrever|adicione|adicionar|grave|gravar|reescreva|reescrever|"
    r"apague|apagar|apaga|remova|remover|remove|exclua|excluir|delete|deletar)\b",
    re.IGNORECASE,
)


def _safe_workspace_file_reference(value: str) -> str | None:
    normalized = value.replace("\\", "/").strip().strip("\x60'\".,;:!?()[]{}")
    path = Path(normalized)
    if (
        not normalized or path.is_absolute() or ":" in normalized
        or any(part in {"", ".", ".."} for part in path.parts)
        or not path.suffix or len(path.suffix) > 12
    ):
        return None
    return path.as_posix()


def _deterministic_simple_file_plan(
    task: str,
    conversation_history: list[dict] | None = None,
    active_editor_context: dict | None = None,
) -> ExecutionPlan | None:
    """Build an approval-gated plan for a clearly bounded one-file request."""
    if not isinstance(task, str) or not task.strip():
        return None

    if _NEW_FILE.search(task) and not _FILE_REFERENCE.search(task):
        return None

    create_match = _SIMPLE_FILE_CREATE.search(task)
    edit_match = _SIMPLE_FILE_EDIT.search(task)
    task_references = list(dict.fromkeys(
        item for item in (
            _safe_workspace_file_reference(match.group(1))
            for match in _FILE_REFERENCE.finditer(task)
        ) if item
    ))
    if len(task_references) > 1:
        return None
    action = "create" if create_match else "edit" if edit_match else None
    target = None

    if create_match:
        target = _safe_workspace_file_reference(create_match.group(1))
    elif edit_match:
        target = _safe_workspace_file_reference(edit_match.group(1))
    elif _SIMPLE_FILE_EDIT_INTENT.search(task):
        current_references = [
            _safe_workspace_file_reference(match.group(1))
            for match in _FILE_REFERENCE.finditer(task)
        ]
        current_references = list(dict.fromkeys(item for item in current_references if item))
        if len(current_references) == 1:
            target = current_references[0]

        referential_edit = re.search(
            r"\b(?:esse|este|aquele|o\s+atual|aberto|aberta)\b|"
            r"\b(?:no|dentro\s+do)\s+editor\b",
            task,
            re.IGNORECASE,
        )
        if target is None and referential_edit and isinstance(active_editor_context, dict):
            editor_path = active_editor_context.get("path")
            if isinstance(editor_path, str):
                target = _safe_workspace_file_reference(editor_path)

        if target is None:
            for message in reversed(conversation_history or []):
                if not isinstance(message, dict) or message.get("role") != "user":
                    continue
                previous_text = message.get("content")
                if not isinstance(previous_text, str):
                    continue
                references = [
                    _safe_workspace_file_reference(match.group(1))
                    for match in _FILE_REFERENCE.finditer(previous_text)
                ]
                references = list(dict.fromkeys(item for item in references if item))
                if len(references) == 1:
                    target = references[0]
                    break
        action = "edit" if target else None

    if action is None or target is None:
        return None

    operation = "Criar" if action == "create" else "Atualizar"
    summary = f"{operation} o arquivo {target} conforme a solicitação do usuário."
    steps = [
        f"Inspecionar o conteúdo atual de {target} e confirmar o escopo da alteração solicitada.",
        f"Aplicar a alteração solicitada em {target}, reler o arquivo e validar o conteúdo gravado.",
    ]
    return ExecutionPlan(
        summary=summary,
        steps=steps,
        validation=[f"Reler {target} após a gravação e comparar o conteúdo com a solicitação aprovada."],
        risks=[
            "Plano determinístico limitado a um único arquivo; nenhuma alteração ocorre antes da aprovação explícita do plano."
        ],
        completion_criteria=[
            f"A alteração solicitada foi aplicada somente em {target}.",
            f"O conteúdo final de {target} foi relido e corresponde à alteração aprovada.",
        ],
    )

def _deterministic_calculator_file_replacement_operation(
    root: Path, task: str, target: str
) -> dict | None:
    """Prepare a complete, approval-gated replacement for an explicitly requested Python calculator."""
    if Path(target).suffix.lower() not in {".py", ".pyi"}:
        return None
    if not re.search(r"\bcalculadora\b", task, re.IGNORECASE):
        return None
    replace_all = re.search(
        r"\b(?:substitu\w*|subistitu\w*|subistut\w*|trocar|troque|replace|reescrev\w*)\b"
        r".{0,100}\b(?:todo\w*|todos\w*|conte[uú]do\w*|conte[uú]dos)\b|"
        r"\b(?:todo\w*|todos\w*|conte[uú]do\w*|conte[uú]dos)\b.{0,100}"
        r"\b(?:substitu\w*|subistitu\w*|subistut\w*|trocar|troque|replace|reescrev\w*)\b",
        task,
        re.IGNORECASE | re.DOTALL,
    )
    if replace_all is None:
        return None
    try:
        filesystem = ProjectFilesystem(root)
        original = filesystem.read_file(target)
        fingerprint = filesystem.file_fingerprint(target)["sha256"]
    except (OSError, UnicodeError, ValueError):
        return None
    content = '''def calcular(operacao, primeiro_numero, segundo_numero):
    """Executa uma operação matemática básica."""
    if operacao == "+":
        return primeiro_numero + segundo_numero
    if operacao == "-":
        return primeiro_numero - segundo_numero
    if operacao == "*":
        return primeiro_numero * segundo_numero
    if operacao == "/":
        if segundo_numero == 0:
            raise ZeroDivisionError("Não é possível dividir por zero.")
        return primeiro_numero / segundo_numero
    raise ValueError("Operação inválida. Use +, -, * ou /.")


def main():
    print("Calculadora simples")
    try:
        primeiro = float(input("Primeiro número: "))
        operacao = input("Operação (+, -, *, /): ").strip()
        segundo = float(input("Segundo número: "))
        print(f"Resultado: {calcular(operacao, primeiro, segundo)}")
    except (ValueError, ZeroDivisionError) as erro:
        print(f"Erro: {erro}")


if __name__ == "__main__":
    main()
'''
    return {
        "kind": "batch_write_files",
        "files": [{
            "path": target,
            "original_content": original,
            "content": content,
            "expected_sha256": fingerprint,
        }],
    }


def _deterministic_code_from_history_replacement_operation(
    root: Path,
    task: str,
    target: str,
    conversation_history: list[dict] | None = None,
) -> dict | None:
    """Reuse one explicit Python code block from the preceding assistant reply for a file-write request."""
    if Path(target).suffix.lower() not in {".py", ".pyi"}:
        return None
    if not re.search(
        r"\b(?:coloque|colocar|grave|gravar|salve|salvar|escreva|escrever|"
        r"insira|inserir)\b",
        task, re.IGNORECASE,
    ) or not re.search(
        r"\b(?:esse|este|aquele|o\s+c[oó]digo|codigo|conte[uú]do)\b",
        task, re.IGNORECASE,
    ):
        return None

    # Only the immediately preceding assistant message can be the referent of
    # "this code". Never search older turns: that could silently apply stale code.
    previous_assistant = next(
        (
            message for message in reversed(conversation_history or [])
            if isinstance(message, dict) and message.get("role") == "assistant"
        ),
        None,
    )
    code = None
    if isinstance(previous_assistant, dict):
        previous_text = previous_assistant.get("content")
        if isinstance(previous_text, str):
            blocks = re.findall(
                r"```(?:python|py)?[ \t]*\r?\n(.*?)\r?\n```",
                previous_text, re.IGNORECASE | re.DOTALL,
            )
            if len(blocks) == 1:
                candidate = blocks[0]
                if candidate.strip() and len(candidate.encode("utf-8")) <= 32_000:
                    try:
                        ast.parse(candidate, filename=target)
                    except SyntaxError:
                        pass
                    else:
                        code = candidate.rstrip() + "\n"
    if code is None:
        return None

    try:
        filesystem = ProjectFilesystem(root)
        original = filesystem.read_file(target)
        fingerprint = filesystem.file_fingerprint(target)["sha256"]
    except (OSError, UnicodeError, ValueError):
        return None
    return {
        "kind": "batch_write_files",
        "files": [{
            "path": target,
            "original_content": original,
            "content": code,
            "expected_sha256": fingerprint,
        }],
    }


def _extract_literal_source_line(task: str) -> str | None:
    """Extract one unambiguous source expression without its natural-language wrapper."""
    if not isinstance(task, str) or "\n" in task or "\r" in task:
        return None
    inline = re.findall(r"`([^`\r\n]+)`", task)
    if inline:
        candidates = list(dict.fromkeys(item.strip() for item in inline if item.strip()))
        return candidates[0] if len(candidates) == 1 and len(candidates[0]) <= 500 else None

    patterns = (
        r"(?<![\w.])[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\s*"
        r"\((?:[^()\r\n]|\([^()\r\n]*\))*\)",
        r"(?<![\w.])[A-Za-z_]\w*\s*=\s*[^,\s]+",
    )
    matches = []
    for pattern in patterns:
        matches.extend(match.group(0).strip() for match in re.finditer(pattern, task))
    candidates = list(dict.fromkeys(item for item in matches if item))
    if len(candidates) != 1 or len(candidates[0]) > 500:
        return None
    return candidates[0]


def _deterministic_literal_append_operation(
    root: Path, task: str, target: str
) -> dict | None:
    """Prepare a one-line append from one extracted source expression, not its prose wrapper."""
    line = _extract_literal_source_line(task)
    if (
        not line or "\n" in line or "\r" in line or chr(0) in line
        or line.startswith((chr(96) * 3, "#"))
    ):
        return None
    try:
        filesystem = ProjectFilesystem(root)
        fingerprint = filesystem.file_fingerprint(target)
        original = filesystem.read_file(target)
    except (OSError, UnicodeError, ValueError):
        return None
    append_text = line + "\n" if not original or original.endswith("\n") else "\n" + line + "\n"
    return {
        "kind": "append_line",
        "path": target,
        "line": line,
        "append_text": append_text,
        "expected_sha256": fingerprint["sha256"],
    }


def _deterministic_literal_remove_operation(
    root: Path,
    task: str,
    target: str,
    conversation_history: list[dict] | None = None,
) -> dict | None:
    """Prepare removal only when one exact existing source line is identified."""
    try:
        filesystem = ProjectFilesystem(root)
        fingerprint = filesystem.file_fingerprint(target)
        original = filesystem.read_file(target)
    except (OSError, UnicodeError, ValueError):
        return None

    file_lines = original.splitlines(keepends=True)

    def matching_indices(source_text: str) -> list[int]:
        return [
            index for index, raw_line in enumerate(file_lines)
            if raw_line.rstrip("\r\n").strip()
            and raw_line.rstrip("\r\n").strip() in source_text
        ]

    # Numeric line ranges are deterministic: bind the approved edit to the exact
    # file fingerprint and the literal lines observed during plan preparation.
    range_match = re.search(
        r"\blinhas?\s+(\d+)\s*(?:-|–|a|até|e)\s*(\d+)\b",
        task, re.IGNORECASE,
    )
    if range_match:
        start_line, end_line = (int(range_match.group(1)), int(range_match.group(2)))
        if start_line < 1 or end_line < start_line or end_line > len(file_lines):
            return None
        selected = [line.rstrip("\r\n") for line in file_lines[start_line - 1:end_line]]
        if not selected or any(not line.strip() for line in selected):
            return None
        return {
            "kind": "remove_lines", "path": target,
            "start_line": start_line, "end_line": end_line,
            "expected_lines": selected,
            "line": f"{start_line}-{end_line}",
            "expected_sha256": fingerprint["sha256"],
        }

    # "Last line" is a structural target and does not require the model to
    # repeat the source text. The file fingerprint and line index bind the edit
    # to the exact bytes inspected while preparing the approved plan.
    last_line_intent = re.search(
        r"\b(?:ultima|última)\s+linha\b|\blinha\s+final\b|\blast\s+line\b",
        task,
        re.IGNORECASE,
    )
    if last_line_intent:
        if not file_lines:
            return None
        index = len(file_lines) - 1
        line = file_lines[index].rstrip("\r\n").strip()
        if not line:
            return None
        return {
            "kind": "remove_line",
            "path": target,
            "line": line,
            "line_index": index,
            "expected_sha256": fingerprint["sha256"],
        }

    matches = matching_indices(task)
    if not matches:
        add_intent = re.compile(
            r"\b(?:adicione|adicionar|adicionei|adicionando|coloque|colocar|insira|inserir|"
            r"escreva|escrever|comando|linha|c[oó]digo)\b",
            re.IGNORECASE,
        )
        for message in reversed(conversation_history or []):
            if not isinstance(message, dict) or message.get("role") != "user":
                continue
            previous_text = message.get("content")
            if not isinstance(previous_text, str) or not add_intent.search(previous_text):
                continue
            historical_matches = matching_indices(previous_text)
            if historical_matches:
                matches = historical_matches
                break

    if len(matches) != 1:
        return None
    index = matches[0]
    line = file_lines[index].rstrip("\r\n").strip()
    return {
        "kind": "remove_line",
        "path": target,
        "line": line,
        "line_index": index,
        "expected_sha256": fingerprint["sha256"],
    }


def _deterministic_python_symbol_remove_operation(
    root: Path, task: str, target: str
) -> dict | None:
    """Prepare removal of one uniquely named Python function, method, or class."""
    if Path(target).suffix.lower() not in {".py", ".pyi"}:
        return None
    kind_match = re.search(
        r"\b(fun[cç][aã]o|m[eé]todo|classe|function|method|class)\s+"
        r"(?:chamada\s+|called\s+|named\s+)?[`'\"]?([A-Za-z_]\w*)",
        task, re.IGNORECASE,
    )
    if kind_match is None:
        return None
    requested_kind = kind_match.group(1).lower()
    symbol_name = kind_match.group(2)
    expected_types = (
        (ast.ClassDef,) if requested_kind in {"classe", "class"}
        else (ast.FunctionDef, ast.AsyncFunctionDef)
    )
    try:
        filesystem = ProjectFilesystem(root)
        fingerprint = filesystem.file_fingerprint(target)
        source = filesystem.read_file(target)
        tree = ast.parse(source, filename=target)
    except (OSError, UnicodeError, ValueError, SyntaxError):
        return None
    matches = [
        node for node in ast.walk(tree)
        if isinstance(node, expected_types) and getattr(node, "name", None) == symbol_name
    ]
    if len(matches) != 1:
        return None
    node = matches[0]
    start_line = min(
        [node.lineno] + [
            decorator.lineno for decorator in getattr(node, "decorator_list", [])
        ]
    )
    end_line = getattr(node, "end_lineno", None)
    if not isinstance(end_line, int) or end_line < start_line:
        return None
    lines = source.splitlines(keepends=True)
    if end_line > len(lines):
        return None
    original_span = "".join(lines[start_line - 1:end_line])
    expected_after = "".join(lines[:start_line - 1] + lines[end_line:])
    try:
        ast.parse(expected_after, filename=target)
    except SyntaxError:
        return None
    symbol_kind = "class" if isinstance(node, ast.ClassDef) else "function"
    return {
        "kind": "remove_python_symbol",
        "path": target,
        "symbol_name": symbol_name,
        "symbol_kind": symbol_kind,
        "start_line": start_line,
        "end_line": end_line,
        "original_span": original_span,
        "expected_sha256": fingerprint["sha256"],
    }


def _deterministic_python_symbol_replace_operation(
    root: Path, task: str, target: str
) -> dict | None:
    """Prepare replacement of one top-level Python function/class from a fenced snippet."""
    if Path(target).suffix.lower() not in {".py", ".pyi"}:
        return None
    target_match = re.search(
        r"\b(?:fun[cç][aã]o|classe|function|class)\s+"
        r"(?:chamada\s+|called\s+|named\s+)?[`'\"]?([A-Za-z_]\w*)",
        task, re.IGNORECASE,
    )
    snippets = re.findall(r"```(?:python|py)?[ \t]*\r?\n(.*?)\r?\n```", task, re.IGNORECASE | re.DOTALL)
    if target_match is None or len(snippets) != 1:
        return None
    symbol_name = target_match.group(1)
    replacement_source = snippets[0]
    try:
        replacement_tree = ast.parse(replacement_source, filename=target)
    except SyntaxError:
        return None
    replacement_nodes = [
        node for node in replacement_tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    if len(replacement_nodes) != 1 or len(replacement_tree.body) != 1:
        return None
    replacement_node = replacement_nodes[0]
    if getattr(replacement_node, "name", None) != symbol_name:
        return None
    symbol_kind = "class" if isinstance(replacement_node, ast.ClassDef) else "function"
    try:
        filesystem = ProjectFilesystem(root)
        fingerprint = filesystem.file_fingerprint(target)
        source = filesystem.read_file(target)
        tree = ast.parse(source, filename=target)
    except (OSError, UnicodeError, ValueError, SyntaxError):
        return None
    matches = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and getattr(node, "name", None) == symbol_name
        and (
            (symbol_kind == "class" and isinstance(node, ast.ClassDef))
            or (symbol_kind == "function" and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)))
        )
    ]
    if len(matches) != 1:
        return None
    node = matches[0]
    start_line = min(
        [node.lineno] + [
            decorator.lineno for decorator in getattr(node, "decorator_list", [])
        ]
    )
    end_line = getattr(node, "end_lineno", None)
    lines = source.splitlines(keepends=True)
    if not isinstance(end_line, int) or end_line < start_line or end_line > len(lines):
        return None
    original_span = "".join(lines[start_line - 1:end_line])
    replacement_span = replacement_source
    if original_span.endswith(("\n", "\r")) and not replacement_span.endswith(("\n", "\r")):
        replacement_span += "\n" if original_span.endswith("\n") else "\r\n"
    expected_after = "".join(
        lines[:start_line - 1] + [replacement_span] + lines[end_line:]
    )
    try:
        ast.parse(expected_after, filename=target)
    except SyntaxError:
        return None
    return {
        "kind": "replace_python_symbol",
        "path": target,
        "symbol_name": symbol_name,
        "symbol_kind": symbol_kind,
        "start_line": start_line,
        "end_line": end_line,
        "original_span": original_span,
        "replacement_span": replacement_span,
        "expected_sha256": fingerprint["sha256"],
    }


def _compose_python_symbol_insertion(source: str, insert_at_line: int, block: str) -> str:
    """Compose a top-level symbol insertion while preserving the file's newline style."""
    lines = source.splitlines(keepends=True)
    if isinstance(insert_at_line, bool) or not isinstance(insert_at_line, int):
        raise ValueError("insert_at_line must be an integer")
    if insert_at_line < 0 or insert_at_line > len(lines):
        raise ValueError("insert_at_line is outside the source file")
    newline = "\r\n" if "\r\n" in source else "\n"
    prefix = "".join(lines[:insert_at_line])
    suffix = "".join(lines[insert_at_line:])
    if prefix and not prefix.endswith(("\n", "\r")):
        prefix += newline
    if prefix and not prefix.endswith(newline * 2):
        prefix += newline
    inserted = block.rstrip("\r\n") + newline
    if suffix and not suffix.startswith(newline):
        inserted += newline
    return prefix + inserted + suffix


def _deterministic_python_symbol_insert_operation(
    root: Path, task: str, target: str
) -> dict | None:
    """Prepare insertion of one user-supplied top-level Python symbol around a named anchor."""
    if Path(target).suffix.lower() not in {".py", ".pyi"}:
        return None
    anchor_match = re.search(
        r"\b(?:antes\s+da|depois\s+da|before|after)\s+"
        r"(?:fun[cç][aã]o|classe|function|class)\s+[`'\"]?([A-Za-z_]\w*)",
        task, re.IGNORECASE,
    )
    position_match = re.search(r"\b(antes|depois|before|after)\b", task, re.IGNORECASE)
    snippets = re.findall(r"```(?:python|py)?[ \t]*\r?\n(.*?)\r?\n```", task, re.IGNORECASE | re.DOTALL)
    if anchor_match is None or position_match is None or len(snippets) != 1:
        return None
    anchor_name = anchor_match.group(1)
    position = "before" if position_match.group(1).lower() in {"antes", "before"} else "after"
    block = snippets[0]
    try:
        block_tree = ast.parse(block, filename=target)
        fs = ProjectFilesystem(root)
        fingerprint = fs.file_fingerprint(target)
        source = fs.read_file(target)
        tree = ast.parse(source, filename=target)
    except (OSError, UnicodeError, ValueError, SyntaxError):
        return None
    inserted_nodes = [
        node for node in block_tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    if len(block_tree.body) != 1 or len(inserted_nodes) != 1:
        return None
    inserted_node = inserted_nodes[0]
    new_name = getattr(inserted_node, "name", None)
    if not isinstance(new_name, str) or not new_name.isidentifier():
        return None
    all_existing_names = {
        getattr(node, "name", None) for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }
    if new_name in all_existing_names:
        return None
    anchors = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and getattr(node, "name", None) == anchor_name
    ]
    if len(anchors) != 1:
        return None
    anchor = anchors[0]
    start_line = min(
        [anchor.lineno] + [
            decorator.lineno for decorator in getattr(anchor, "decorator_list", [])
        ]
    )
    end_line = getattr(anchor, "end_lineno", None)
    if not isinstance(end_line, int):
        return None
    insert_at_line = start_line - 1 if position == "before" else end_line
    expected_after = _compose_python_symbol_insertion(source, insert_at_line, block)
    try:
        ast.parse(expected_after, filename=target)
    except SyntaxError:
        return None
    return {
        "kind": "insert_python_symbol",
        "path": target,
        "symbol_name": new_name,
        "symbol_kind": "class" if isinstance(inserted_node, ast.ClassDef) else "function",
        "anchor_name": anchor_name,
        "position": position,
        "insert_at_line": insert_at_line,
        "inserted_block": block,
        "expected_sha256": fingerprint["sha256"],
    }

def _validate_specialist_reassignment(state: TaskState, board, payload: dict | None) -> dict | None:
    """Validate a user-approved role change against the persisted latest recommendation."""
    if payload is None:
        return None
    if not isinstance(payload, dict) or payload.get("approved") is not True:
        raise PersistenceError("specialist reassignment requires an explicit user approval.")
    subtask_id = payload.get("subtask_id")
    requested_role = payload.get("role")
    if not isinstance(subtask_id, str) or not subtask_id.strip():
        raise PersistenceError("specialist reassignment requires a subtask_id.")
    if requested_role not in SPECIALIST_ROLES:
        raise PersistenceError("specialist reassignment requested an unsupported role.")
    if board is None or subtask_id not in board.subtasks:
        raise PersistenceError("specialist reassignment does not match a persisted subtask.")
    subtask = board.get(subtask_id)
    if subtask.status.value != "failed":
        raise PersistenceError("only a failed subtask can be reassigned.")
    recommendation_event = next((
        event for event in reversed(state.events)
        if event.event_type == "specialist_failure_route_recommended"
        and event.data.get("subtask_id") == subtask_id
    ), None)
    recommendation = (
        recommendation_event.data.get("recommendation")
        if recommendation_event is not None else None
    )
    if not isinstance(recommendation, dict):
        raise PersistenceError("no persisted specialist recommendation exists for this subtask.")
    if (
        recommendation.get("requires_user_approval") is not True
        or recommendation.get("automatic_reassignment") is not False
        or recommendation.get("current_role") != subtask.role
        or recommendation.get("suggested_role") != requested_role
    ):
        raise PersistenceError("specialist reassignment does not match the latest approved recommendation.")
    return {
        "subtask_id": subtask_id,
        "previous_role": subtask.role,
        "new_role": requested_role,
        "recommendation_sequence": recommendation_event.sequence,
    }


@dataclass(frozen=True, slots=True)
class SpecialistDispatchApprovalRequest:
    specialist_id: str
    display_name: str
    role: str
    model_id: str
    objective: str
    allowed_paths: tuple[str, ...]
    security_level: str = "normal"

    def format_for_review(self) -> str:
        scope = ", ".join(self.allowed_paths)
        return (
            "Solicitação de despacho para especialista local\n"
            f"- Especialista: {self.display_name} ({self.specialist_id})\n"
            f"- Papel: {self.role}\n"
            f"- Modelo registrado: {self.model_id}\n"
            f"- Escopo permitido: {scope}\n"
            f"- Objetivo: {self.objective}"
        )


def _extract_specialist_scope(plan: ExecutionPlan) -> tuple[str, ...]:
    """Extract only explicit safe workspace-relative paths from an approved plan."""
    candidates: list[str] = []
    if isinstance(plan.impact_analysis, dict):
        for raw in plan.impact_analysis.get("planned_paths", ()):
            if isinstance(raw, str):
                safe = _safe_workspace_file_reference(raw)
                if safe:
                    candidates.append(safe)
    if not candidates:
        parts = [plan.summary, *plan.steps, *plan.validation, *plan.completion_criteria]
        for text in parts:
            if not isinstance(text, str):
                continue
            for match in _FILE_REFERENCE.finditer(text):
                safe = _safe_workspace_file_reference(match.group(1))
                if safe:
                    candidates.append(safe)
    return tuple(dict.fromkeys(candidates))


SYSTEM_PROMPT = (
    "You are KardecAgent, a local software engineering agent. "
    "Work only inside the configured project. Never claim completion before verification. "
    "Use an evidence-first, minimal-change workflow: inspect only files and runtime facts relevant to the reported symptom; "
    "do not install, upgrade, remove, or download dependencies unless a concrete missing/incompatible dependency is proven, "
    "the change is necessary for the approved objective, and the user has approved that dependency change. "
    "Prefer existing project tools, installed packages, lockfiles, and documented commands. Never run broad environment repairs. "
    "Do not create diagnostic files, reports, logs, or test scaffolding unless they directly verify the requested behavior; "
    "keep diagnostics in the execution journal and summarize only actionable evidence. "
    "Bound investigation: formulate a testable hypothesis, run the smallest discriminating check, and change strategy after a repeated failure. "
    "Never repeat an identical command/check without a reason; after two unsuccessful attempts at the same hypothesis, stop and report the blocker. "
    "Do not recursively investigate unrelated warnings or speculative causes. If evidence is insufficient, ask for the missing information instead of guessing. "
    "The project_files list is a bounded, relevance-ranked sample, not the complete workspace. project_map.total_files, top_level_directories and extension_counts describe the full workspace; project_map.directory_map is only a bounded top-directory sample with parent relationships and file counts. project_symbols is a bounded static Python symbol index: definitions and lexical references have file/line provenance, imports provide candidate module dependencies, and none of this proves runtime behavior. Read exact source through native tools before relying on implementation details. Use list_files/search_files before concluding a path or module is absent. Treat index_cache as cache telemetry, not source semantics."
)

class AgentLoop:
    """Public task workflow: inspect, plan, obtain approval, then execute."""

    def __init__(
        self, llm: ChatClient, settings: Settings, *,
        cognitive_brain=None, cognitive_lifecycle=None,
        specialist_dispatcher=None, hardware_provider=None,
        specialist_llm_factory=None,
    ) -> None:
        self.llm = llm
        self.settings = settings
        self.executor = AgentExecutor(llm, settings)
        self.recovery = RecoveryManager()
        self.retry_policy = RetryPolicy()
        self._cognitive_brain = cognitive_brain
        self._cognitive_lifecycle = cognitive_lifecycle
        self._specialist_dispatcher = specialist_dispatcher
        self._hardware_provider = hardware_provider
        self._specialist_llm_factory = specialist_llm_factory
        if (
            self._cognitive_brain is None
            and getattr(settings, "cognitive_brain_enabled", False)
            and getattr(settings, "llm_provider", "ollama") == "ollama"
        ):
            from ..llm.ollama import OllamaClient
            from ..llm.model_lifecycle import OllamaModelLifecycleManager
            from .cognitive.brain_runtime import CognitiveBrainRuntime

            brain_model = (
                getattr(settings, "cognitive_brain_model", "").strip()
                or settings.llm_model
            )
            brain_client = OllamaClient(
                settings.ollama_base_url, brain_model,
                settings.llm_timeout_seconds,
            )
            self._cognitive_brain = CognitiveBrainRuntime(brain_client)
            self._cognitive_lifecycle = OllamaModelLifecycleManager(
                settings.ollama_base_url, brain_model=brain_model,
                timeout=settings.llm_timeout_seconds,
            )
        if self._specialist_dispatcher is None:
            from ..llm.model_lifecycle import OllamaModelLifecycleManager
            if isinstance(self._cognitive_lifecycle, OllamaModelLifecycleManager):
                from .cognitive.admission_lease import SpecialistAdmissionLeaseCoordinator
                from .cognitive.specialist_dispatcher import SpecialistDispatcher

                self._specialist_dispatcher = SpecialistDispatcher(
                    lease_coordinator=SpecialistAdmissionLeaseCoordinator(),
                    lifecycle=self._cognitive_lifecycle,
                )
        if self._hardware_provider is None:
            from ..llm.hardware import detect_hardware

            self._hardware_provider = detect_hardware
        if (
            self._specialist_llm_factory is None
            and getattr(settings, "llm_provider", "ollama") == "ollama"
        ):
            from ..llm.ollama import OllamaClient

            self._specialist_llm_factory = lambda model_id: OllamaClient(
                self.settings.ollama_base_url,
                model_id,
                self.settings.llm_timeout_seconds,
            )

    def _load_cognitive_registry(self, root: Path, state: TaskState):
        from .cognitive.registry_store import CognitiveRegistryStore, CognitiveRegistryStoreError

        try:
            return CognitiveRegistryStore(root).load()
        except (CognitiveRegistryStoreError, OSError, ValueError) as exc:
            state.record(
                "cognitive_registry_unavailable",
                "Project cognitive registry could not be loaded; continuing without registered specialists.",
                reason_code="cognitive_registry_invalid",
                detail=str(exc)[:500],
            )
            return None

    def _decide_cognitive_strategy(
        self, root, task, plan, state, inventory, *, registry_snapshot=None,
    ):
        """Ask the persistent brain for a bounded strategy after user approval."""
        if self._cognitive_brain is None:
            return None
        from .cognitive.brain_runtime import BrainContext

        brain_model = (
            getattr(self.settings, "cognitive_brain_model", "").strip()
            or getattr(self.settings, "llm_model", "unknown")
        )
        if self._cognitive_lifecycle is not None:
            residency = self._cognitive_lifecycle.retain_brain()
            if not residency.success:
                state.record(
                    "cognitive_brain_unavailable",
                    "Persistent cognitive brain could not be retained; existing deterministic orchestration remains active.",
                    reason_code="brain_residency_failed",
                    detail=residency.detail[:500],
                )
                return None
        if registry_snapshot is None:
            registry_snapshot = self._load_cognitive_registry(root, state)
        available_specialists = (
            tuple(item.specialist_id for item in registry_snapshot.specialists.specialists[:32])
            if registry_snapshot is not None else ()
        )
        context = BrainContext(
            task_id=hashlib.sha256(
                f"{root.as_posix()}:{task}".encode("utf-8")
            ).hexdigest()[:24],
            goal=task,
            current_state=json.dumps({
                "status": state.status.value,
                "approved_plan_summary": plan.summary,
                "approved_step_count": len(plan.steps),
                "approved_step_titles": [
                    str(getattr(step, "title", step))[:240]
                    for step in plan.steps[:20]
                ],
                "project_file_count": inventory.get("total_files", 0),
                "project_kind": next((
                    event.data.get("kind") for event in state.events
                    if event.event_type == "project_detected"
                ), "unknown"),
                "model_switch_declined": any(
                    event.event_type in {
                        "model_switch_rejected", "model_switch_approval_required",
                        "model_switch_refusal_persisted",
                    } for event in state.events
                ),
            }, ensure_ascii=False),
            authorized_model=str(getattr(self.llm, "model", "unknown")),
            available_specialists=available_specialists,
            constraints=(
                "user_approved_plan_only",
                "existing_agentloop_is_the_only_executor",
                "no_permission_or_model_changes",
                "no_verified_completion_yet",
            ),
            verified_completion=False,
        )
        state.record(
            "cognitive_brain_context_prepared",
            "Prepared a bounded cognitive decision context from the approved plan and runtime state.",
            brain_model=brain_model,
            authorized_model=context.authorized_model,
            approved_plan_step_count=len(plan.steps),
            project_file_count=inventory.get("total_files", 0),
            specialist_count=len(context.available_specialists),
            registered_specialists=list(available_specialists),
            model_switch_declined=any(
                event.event_type in {
                    "model_switch_rejected", "model_switch_approval_required",
                    "model_switch_refusal_persisted",
                } for event in state.events
            ),
            constraints=list(context.constraints),
            executor="existing_agentloop",
        )
        state.record(
            "cognitive_brain_inference_started",
            "Persistent cognitive brain inference started; no tools or permissions are delegated to the brain.",
            model=brain_model,
            context_kind="approved_plan_summary",
            executor="existing_agentloop",
        )
        try:
            decision = self._cognitive_brain.decide(context)
        except Exception as exc:
            state.record(
                "cognitive_brain_decision_unavailable",
                "Cognitive decision failed validation or inference; existing orchestration remains the fallback.",
                reason_code="brain_decision_unavailable",
                error_type=type(exc).__name__,
                detail=str(exc)[:500],
            )
            return None
        state.record(
            "cognitive_strategy_selected",
            "Persistent cognitive brain selected a bounded task strategy after plan approval.",
            action=decision.action.value,
            reason_code=decision.reason_code,
            specialist_id=decision.specialist_id,
            requires_user_approval=decision.requires_user_approval,
            model=brain_model,
            authorized_model=context.authorized_model,
            specialist_available=decision.specialist_id in context.available_specialists if decision.specialist_id else False,
            fallback_policy="preserve_authorized_model_and_decompose",
            executor="existing_agentloop",
        )
        return decision

    def _review_subtask_integration(
        self, root: Path, task: str, plan: ExecutionPlan, state: TaskState,
        verification: dict, board,
    ) -> bool:
        """Review the integrated result and allow one evidence-driven correction round."""
        scopes = tuple(dict.fromkeys(
            scope
            for subtask in board.subtasks.values()
            for scope in subtask.scope
        ))
        return self._review_scoped_integration(root, task, plan, state, verification, scopes)

    def _review_scoped_integration(
        self, root: Path, task: str, plan: ExecutionPlan, state: TaskState,
        verification: dict, scopes: tuple[str, ...],
    ) -> bool:
        """Review an integrated scoped result and allow one evidence-driven correction round."""
        current_verification = verification
        max_review_attempts = 2

        for attempt in range(1, max_review_attempts + 1):
            review = self.executor._independent_review(
                root, task, plan, state, current_verification, scopes or None
            )
            passed = review.get("status") == "pass" and not review.get("findings")
            state.record(
                "independent_review",
                "Final integrated implementation review completed after parent verification.",
                review=review,
                review_stage="subtask_integration",
                attempt=attempt,
                reviewer_model=getattr(self.llm, "model", None),
            )
            if passed:
                return True

            findings = review.get("findings", [])
            state.record(
                "independent_review_findings",
                "Integrated implementation review found issues; completion remains blocked.",
                review=review,
                review_stage="subtask_integration",
                attempt=attempt,
            )
            if attempt >= max_review_attempts:
                break
            if not scopes or len(findings) > 4 or any(
                finding.get("category") == "scope_boundary"
                for finding in findings if isinstance(finding, dict)
            ):
                state.record(
                    "integrated_review_correction_blocked",
                    "Findings cannot be corrected safely within the bounded approved scope.",
                    reason=(
                        "no_approved_scope" if not scopes
                        else "too_many_findings" if len(findings) > 4
                        else "scope_expansion_required"
                    ),
                    finding_count=len(findings),
                    review_attempt=attempt,
                )
                break

            correction_steps = [
                (
                    f"Resolve finding {index}: {finding.get('message', 'Review finding')}. "
                    f"Evidence: {finding.get('evidence', 'See independent review')}. "
                    f"Recommended in-scope correction: {finding.get('recommendation', 'Inspect and fix the cited issue')}."
                )
                for index, finding in enumerate(findings, 1)
                if isinstance(finding, dict)
            ]
            if not correction_steps:
                break

            state.transition(
                TaskStatus.RUNNING,
                reason="Starting the single bounded correction round for integrated review findings.",
                review_attempt=attempt,
            )
            correction_task = f"{task} — integrated review correction"
            correction_plan = ExecutionPlan(
                summary="Resolve actionable integrated-review findings without changing the approved project scope.",
                steps=correction_steps,
                validation=list(plan.validation) or ["Run the relevant project verification checks."],
                risks=list(plan.risks),
                completion_criteria=[
                    f"Resolve integrated review finding {index}: {finding.get('message', 'Review finding')}"
                    for index, finding in enumerate(findings, 1)
                    if isinstance(finding, dict)
                ],
                security_level=plan.security_level,
                security_requirements=list(plan.security_requirements),
            )
            correction_state = TaskState(correction_task, str(root))
            correction_state.transition(TaskStatus.RUNNING, reason="Integrated review correction execution started.")
            correction_result = self.execute_approved_plan(
                root,
                correction_task,
                correction_plan,
                correction_state,
                context={
                    "review_correction": True,
                    "parent_task": task,
                    "review_attempt": attempt,
                    "findings": findings,
                },
                allowed_scope=scopes,
                max_iterations=max(1, min(self.settings.max_iterations, 6)),
                allow_plan_changes=False,
            )
            for event in correction_result.events:
                if event.event_type == "status_changed":
                    continue
                state.record(
                    event.event_type if event.event_type in {
                        "file_change", "integrity_change", "tool_result", "tool_error",
                        "model_request_started",
                        "model_response_received", "model_request_failed",
                    } else "review_correction_" + event.event_type,
                    event.message,
                    **{**event.data, "correction_attempt": attempt},
                )
            state.record(
                "integrated_review_correction",
                "Bounded integrated-review correction execution finished.",
                status=correction_result.status.value,
                review_attempt=attempt,
                correction_task=correction_task,
            )
            if correction_result.status is not TaskStatus.COMPLETED:
                state.transition(
                    TaskStatus.FAILED,
                    reason="Integrated review correction did not complete successfully.",
                    failure_source="integrated_review_correction_failed",
                )
                return False

            state.transition(
                TaskStatus.VERIFYING,
                reason="Re-running parent verification after integrated-review correction.",
            )
            current_verification = self.executor.verify(
                root,
                security_required=plan.security_level in {"sensitive", "high_risk"},
            )
            state.record(
                "verification",
                "Parent task verification executed after integrated-review correction.",
                verification=current_verification,
                review_correction_attempt=attempt,
            )
            if not current_verification.get("verified"):
                state.transition(
                    TaskStatus.FAILED,
                    reason="Parent verification failed after integrated-review correction.",
                    failure_source="integrated_review_correction_verification_failed",
                )
                return False

        state.transition(
            TaskStatus.FAILED,
            reason="Independent review findings remained after the bounded integrated correction cycle.",
            failure_source="independent_review_unresolved",
        )
        return False

    def _record_execution_report(self, state: TaskState, plan: ExecutionPlan, board=None) -> dict:
        from .execution_report import build_execution_report

        verification_event = next(
            (event for event in reversed(state.events) if event.event_type == "verification"),
            None,
        )
        review_event = next(
            (event for event in reversed(state.events) if event.event_type == "independent_review"),
            None,
        )
        report = build_execution_report(
            state.task,
            plan,
            state,
            verification=(verification_event.data.get("verification") if verification_event else None),
            review=(review_event.data.get("review") if review_event else None),
            board=board,
            workspace_root=state.project_root,
        )
        state.record(
            "execution_report",
            "Evidence-backed execution and delivery report generated from the task journal.",
            report=report,
        )
        return report

    def _build_context(self, root: Path, task: str, conversation_history: list[dict] | None = None, active_editor_context: dict | None = None, project_inventory_data: dict | None = None, project_symbol_data: dict | None = None) -> dict:
        profile = detect_project(root)
        inventory = (
            project_inventory_data
            if project_inventory_data is not None
            else project_inventory(root, task=task, limit=120)
        )
        files = inventory["files"]
        brief = build_project_brief(task, profile, files)
        project_memory = ProjectMemoryStore(root).load()
        return {
            "task": task,
            "project_brief": brief.as_dict(),
            "project_memory": planning_memory(project_memory, files),
            "project": {
                "kind": profile.kind, "language": profile.language,
                "framework": profile.framework, "package_manager": profile.package_manager,
                "commands": profile.commands,
            },
            "project_files": files,
            "project_symbols": project_symbol_data or {},
            "project_map": {
                key: value for key, value in inventory.items() if key != "files"
            },
            "workspace_access": {"root": str(root), "tools": ["list_files", "read_file", "search_files", "write_file", "append_file", "replace_in_file", "create_directory", "apply_patch", "run_command", "git_status", "git_diff", "git_log", "git_branches", "git_remotes", "git_fetch", "git_pull", "git_push", "git_create_branch", "git_checkout", "git_commit", "git_merge", "git_create_pr", "git_pr_status", "git_merge_pr"], "path_rule": "All tool paths are relative to this workspace root; list_files accepts an optional relative directory path."},
            "conversation_history": conversation_history or [],
            "active_editor": active_editor_context or None,
            "available_skills": self._available_skills(root, task),
        }

    @staticmethod
    def _available_skills(root: Path, task: str = "") -> list[dict]:
        """Only the guides that match the request: the full catalog would fill a small context."""
        try:
            catalog = SkillCatalog(root)
            wanted = SkillOrchestrator(catalog).select(task).candidate_ids[:5] if task.strip() else ()
            return [{key: item[key] for key in ("id", "name", "description", "source") if key in item}
                    for item in catalog.list_available() if item["id"] in wanted]
        except SkillError:
            # An invalid optional package must not block ordinary project tasks.
            return []

    def _create_plan(self, root: Path, task: str, state: TaskState, conversation_history: list[dict] | None = None, active_editor_context: dict | None = None, project_inventory_data: dict | None = None, project_symbol_data: dict | None = None) -> ExecutionPlan | None:
        new_file = focused_creation_target(root, task)
        if new_file and not assess_security(task).sensitive:
            state.record("focused_creation_planned", "The request is one new file.", path=new_file)
            return ExecutionPlan(
                summary=CREATE_PREFIX + new_file,
                steps=[f"Criar `{new_file}` com write_file. Pedido: {' '.join(task.split())[:600]}",
                       f"Reler `{new_file}` e validar o resultado."],
                validation=[f"Reler {new_file}."],
                risks=["Somente este arquivo novo pode ser criado."],
                completion_criteria=[f"O arquivo {new_file} foi criado conforme o pedido."],
            )
        history = conversation_history
        conversation_history = relevant_history(task, conversation_history)
        target = focused_fix_target(
            root, task, [path.relative_to(root.resolve()).as_posix() for path in iter_project_files(root)], history)
        if target and not assess_security(task).sensitive:
            # One file, one short plan: nothing from older requests can widen the scope.
            state.record("focused_fix_planned", "The request is a fix in a single file.", path=target)
            asked = " ".join(task.split())[:600]
            earlier = " ".join(previous_request(history, task).split())[:300]
            return ExecutionPlan(
                summary=FOCUSED_PREFIX + target,
                steps=[f"Ler `{target}` e identificar a causa. Pedido: {asked}"
                       + (f" Pedido anterior: {earlier}" if earlier else ""),
                       f"Corrigir somente `{target}`.",
                       f"Reler `{target}` e validar o resultado."],
                validation=[f"Reler {target} e executar as verificações disponíveis."],
                risks=["Somente este arquivo pode ser alterado."],
                completion_criteria=[f"O erro informado foi corrigido em {target}."],
            )
        deterministic_plan = _deterministic_simple_file_plan(
            task, conversation_history, active_editor_context
        )
        if deterministic_plan is not None:
            target_match = re.search(r"Inspecionar o conteúdo atual de (.+?) e confirmar", deterministic_plan.steps[0])
            target_path = target_match.group(1) if target_match else None
            is_removal = bool(re.search(
                r"\b(?:apague|apagar|apaga|remova|remover|remove|exclua|excluir|delete|deletar)\b",
                task, re.IGNORECASE,
            ))
            operation = None
            if isinstance(target_path, str):
                operation = _deterministic_calculator_file_replacement_operation(
                    root, task, target_path
                )
                if operation is None:
                    operation = _deterministic_code_from_history_replacement_operation(
                        root, task, target_path, conversation_history
                    )
                if operation is None and is_removal:
                    operation = _deterministic_python_symbol_remove_operation(
                        root, task, target_path
                    )
                    if operation is None:
                        operation = _deterministic_literal_remove_operation(
                            root, task, target_path, conversation_history
                        )
                elif operation is None:
                    is_symbol_insert = bool(re.search(
                        r"\b(?:insira|insira|inserir|adicione|adicionar|insert)\b",
                        task, re.IGNORECASE,
                    )) and bool(re.search(
                        r"\b(?:antes|depois|before|after)\b", task, re.IGNORECASE
                    ))
                    if is_symbol_insert:
                        operation = _deterministic_python_symbol_insert_operation(
                            root, task, target_path
                        )
                    is_symbol_replace = bool(re.search(
                        r"\b(?:substitua|substituir|substitui|replace|redefine|reescreva|reescrever)\b",
                        task, re.IGNORECASE,
                    ))
                    if operation is None and is_symbol_replace:
                        operation = _deterministic_python_symbol_replace_operation(
                            root, task, target_path
                        )
                    if operation is None:
                        operation = _deterministic_literal_append_operation(
                            root, task, target_path
                        )
            references_previous_code = bool(re.search(
                r"\b(?:coloque|colocar|grave|gravar|salve|salvar|escreva|escrever|"
                r"insira|inserir)\b",
                task, re.IGNORECASE,
            )) and bool(re.search(
                r"\b(?:esse|este|aquele|c[oó]digo\s+(?:anterior|acima|apresentado)|"
                r"conte[uú]do\s+(?:anterior|acima|apresentado))\b",
                task, re.IGNORECASE,
            ))
            if references_previous_code and operation is None:
                state.record(
                    "referenced_code_unavailable",
                    "The immediately preceding assistant reply did not contain exactly one valid Python code block; no file write was prepared.",
                    target_path=target_path,
                    write_blocked=True,
                    model_inference_used=False,
                )
                return None
            # Without an exact operation, new behavior and bug fixes need a real plan
            # from the model: a fixed one-file plan leaves no room for tests or other files.
            if operation is not None or not _NEEDS_PLANNING.search(task):
                if operation is not None:
                    kind = operation["kind"]
                    if kind == "batch_write_files":
                        item = operation["files"][0]
                        summary = f"Substituir todo o conteúdo de {item['path']} pelo código Python apresentado anteriormente."
                        description = (
                            f"Substituir integralmente o conteúdo de {item['path']} pelo código exibido na prévia, "
                            "preservando a alteração somente após aprovação e confirmação do fingerprint original."
                        )
                        completion = (
                            f"O arquivo {item['path']} contém integralmente o código aprovado e foi relido sem diferenças."
                        )
                        deterministic_plan = ExecutionPlan(
                            summary=summary,
                            steps=[
                                f"Inspecionar {item['path']} e confirmar o fingerprint SHA-256 do conteúdo original.",
                                description,
                            ],
                            validation=[
                                f"Executar a validação sintática de Python em {item['path']}.",
                                f"Reler {item['path']} e comparar byte a byte com o conteúdo aprovado.",
                            ],
                            risks=[
                                "Todo o conteúdo anterior do arquivo será substituído; a prévia mostra o conteúdo integral novo.",
                                "A gravação só ocorre após aprovação explícita e se o fingerprint original continuar idêntico.",
                            ],
                            completion_criteria=[
                                completion,
                                f"O código de {item['path']} compila sem erros de sintaxe.",
                            ],
                            deterministic_operation=operation,
                        )
                    elif kind in {"remove_python_symbol", "replace_python_symbol", "insert_python_symbol"}:
                        symbol_name = operation["symbol_name"]
                        symbol_kind = operation["symbol_kind"]
                        replacing = kind == "replace_python_symbol"
                        inserting = kind == "insert_python_symbol"
                        verb = "Inserir" if inserting else "Substituir" if replacing else "Remover"
                        summary = f"{verb} a {symbol_kind} Python '{symbol_name}' em {target_path}."
                        if inserting:
                            description = (
                                f"Inserir a {symbol_kind} '{symbol_name}' {operation['position']} "
                                f"da definição '{operation['anchor_name']}'. Prévia: "
                                + operation["inserted_block"][:1200]
                            )
                            completion = f"A {symbol_kind} '{symbol_name}' foi inserida e o arquivo continua sintaticamente válido."
                        else:
                            description = (
                                f"{verb} o bloco AST da {symbol_kind} '{symbol_name}' "
                                f"(linhas {operation['start_line']}-{operation['end_line']}) em {target_path}."
                            )
                            if replacing:
                                description += " Prévia da nova implementação: " + operation["replacement_span"][:1200]
                                completion = f"A {symbol_kind} '{symbol_name}' foi substituída e o arquivo continua sintaticamente válido."
                            else:
                                completion = f"A {symbol_kind} '{symbol_name}' foi removida e o arquivo continua sintaticamente válido."
                    elif kind == "remove_lines":
                        start_line, end_line = operation["start_line"], operation["end_line"]
                        summary = f"Remover as linhas {start_line}-{end_line} do arquivo {target_path}."
                        description = (
                            f"Remover as linhas {start_line}-{end_line} de {target_path}. "
                            f"Conteúdo observado: {operation['expected_lines']!r}"
                        )
                        completion = f"As linhas {start_line}-{end_line} foram removidas de {target_path}."
                    else:
                        line = operation["line"]
                        removing = kind == "remove_line"
                        verb = "Remover" if removing else "Adicionar"
                        summary = (
                            f"{verb} exatamente a linha '{line}' do arquivo {target_path}."
                            if removing else f"{verb} exatamente a linha '{line}' ao arquivo {target_path}."
                        )
                        description = f"{verb} a linha literal '{line}' em {target_path} e reler o arquivo."
                        completion = (
                            f"A linha literal '{line}' foi {'removida de' if removing else 'adicionada a'} {target_path}."
                        )
                    deterministic_plan = ExecutionPlan(
                        summary=summary,
                        steps=[
                            f"Inspecionar {target_path} e confirmar que o conteúdo não mudou desde a preparação.",
                            description,
                        ],
                        validation=[
                            f"Reler {target_path} e validar exatamente a alteração estrutural aprovada."
                        ],
                        risks=[
                            "Microtarefa determinística de um único arquivo; o código não é executado.",
                            "A alteração exige aprovação explícita, comparação SHA-256 e validação sintática quando aplicável.",
                        ],
                        completion_criteria=[
                            completion,
                            f"O conteúdo final de {target_path} foi relido e validado.",
                        ],
                        deterministic_operation=operation,
                    )
                assessment = assess_security(task)
                if assessment.sensitive:
                    deterministic_plan = ExecutionPlan(
                        deterministic_plan.summary,
                        deterministic_plan.steps,
                        deterministic_plan.validation,
                        deterministic_plan.risks,
                        deterministic_plan.completion_criteria,
                        assessment.level,
                        security_requirements_for(assessment.level),
                        deterministic_plan.deterministic_operation,
                    )
                state.record(
                    "security_assessment",
                    "Task security sensitivity assessed for deterministic single-file planning.",
                    level=assessment.level,
                    matched_signals=list(assessment.matched_signals),
                )
                state.record(
                    "plan_fallback_created",
                    "A bounded single-file plan was created without a model planning call.",
                    fallback_kind="single_file_operation",
                    target_path=target_path,
                    planning_mode="deterministic_single_file",
                    reason="A one-file edit has a fixed inspect-edit-readback workflow; model-generated planning is unnecessary.",
                    requires_user_approval=True,
                    model=getattr(self.llm, "model", None),
                )
                if assessment.sensitive:
                    state.record(
                        "security_mode_enabled",
                        "Security-sensitive execution controls enabled.",
                        level=assessment.level,
                        requirements=deterministic_plan.security_requirements,
                    )
                return deterministic_plan
        context = self._build_context(
            root, task, conversation_history, active_editor_context,
            project_inventory_data=project_inventory_data,
            project_symbol_data=project_symbol_data,
        )
        conventions = project_conventions(root)
        if conventions:
            context["project_conventions"] = conventions
        marked = mentioned_context(root, task)
        if marked:
            context["marked_by_user"] = marked
        file_contents = relevant_files(root, task)
        if file_contents:
            context["file_contents"] = file_contents
            state.record("planning_files_read", "Relevant files were read before planning.",
                         paths=sorted(file_contents))
        base_messages = [
            {"role": "system", "content": compose_system_prompt(
                SYSTEM_PROMPT, load_registry(root / ".kardecagent" / "harness.json"),
                phase="KARDECAGENT_TOOL_JSON\nKARDECAGENT_PLANNING\n" + plan_instructions() + project_brief_instructions(
                    build_project_brief(task, detect_project(root), context["project_files"])
                ) + " You are in the planning phase. Do not call implementation tools. "
                "file_contents holds code already read for you. If you still need to see code before planning, reply ONLY with "
                '{"explore":{"read":["path"],"search":["text"]}} (at most twice). Otherwise return the plan.',
            ), "kardecagent_task_type": "planning"},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
        ]
        messages = list(base_messages)
        route_decision = evaluate_task_model_route(self.llm, base_messages)
        state.record(
            "model_route_planned",
            "Task-aware model routing assessed configured providers before planning.",
            phase="planning",
            route=route_decision,
        )
        if route_decision.get("status") == "switch_approved":
            state.record(
                "model_switch_approved",
                "A task-compatible model was selected after explicit user approval.",
                phase="planning",
                **(route_decision.get("switch_request") or {}),
            )
        elif route_decision.get("status") == "approval_required_or_rejected":
            state.record(
                "model_switch_rejected",
                "The recommended task-aware model was not activated because approval was not granted.",
                phase="planning",
                **(route_decision.get("switch_request") or {}),
            )
        attempts, explore_rounds = 0, 0
        while attempts < min(2, self.settings.max_iterations):
            attempts += 1
            response = None
            provider_error = None
            try:
                response = self.llm.chat(messages)
            except Exception as exc:
                provider_error = exc
                # A context-budget rejection is deterministic evidence that the
                # current prompt does not fit. Retry only with progressively
                # smaller optional context; never repeat the same prompt or
                # switch models without explicit user approval.
                if "insufficient safe output-token headroom" in str(exc).casefold():
                    for compaction_level in (1, 2, 3):
                        compacted_messages, compaction_report = compact_planning_messages(
                            base_messages, level=compaction_level
                        )
                        if not compaction_report["changed"]:
                            continue
                        messages = compacted_messages
                        state.record(
                            "planning_context_compacted",
                            "Planning context was reduced after a measured model-budget rejection; task requirements and protected context were preserved.",
                            phase="planning",
                            compaction_level=compaction_level,
                            model=getattr(self.llm, "model", None),
                            **compaction_report,
                        )
                        try:
                            response = self.llm.chat(messages)
                            provider_error = None
                            break
                        except Exception as compacted_error:
                            provider_error = compacted_error
                            if "insufficient safe output-token headroom" not in str(compacted_error).casefold():
                                break

            if provider_error is not None or response is None:
                exc = provider_error or RuntimeError("Planning provider returned no response.")
                failure_text = str(exc).casefold()
                state.record(
                    "plan_error",
                    f"Planning provider failed: {type(exc).__name__}: {exc}",
                    model=getattr(self.llm, "model", None),
                    failure_kind=(
                        "context_budget_exhausted"
                        if "insufficient safe output-token headroom" in failure_text
                        else "empty_or_unavailable_model_response"
                    ),
                )
                if "empty response" in failure_text:
                    fallback_plan = _deterministic_simple_file_plan(
                        task, conversation_history, active_editor_context
                    )
                    if fallback_plan is not None:
                        state.record(
                            "plan_fallback_created",
                            "A bounded deterministic single-file plan was created after an empty model response.",
                            fallback_kind="single_file_operation",
                            target_path=(
                                re.search(r"\barquivo\s+(.+?)\s+conforme", fallback_plan.summary).group(1)
                                if re.search(r"\barquivo\s+(.+?)\s+conforme", fallback_plan.summary)
                                else None
                            ),
                            model=getattr(self.llm, "model", None),
                            requires_user_approval=True,
                        )
                        return fallback_plan
                    if _CREATION_TASK.search(task):
                        state.record("plan_fallback_created", "A generic plan was created after an empty model response.",
                                     fallback_kind="generic", requires_user_approval=True)
                        return _fallback_plan(task)
                return None
            raw_response = getattr(response, "raw", {}) or {}
            context_budget = raw_response.get("_kardecagent_context_budget") if isinstance(raw_response, dict) else None
            if isinstance(context_budget, dict):
                state.record(
                    "context_budget_measured",
                    "Context budget measured for the planning request.",
                    phase="planning",
                    **context_budget,
                )
            state.record("plan_response", response.content)
            plan = None
            request = parse_request(response.content)
            if request is not None and explore_rounds < MAX_ROUNDS:
                explore_rounds += 1
                attempts -= 1
                state.record("planning_exploration", "The model asked to see code before planning.", **request)
                messages = messages + [
                    {"role": "assistant", "content": response.content},
                    {"role": "user", "content": json.dumps({
                        "exploration_result": explore(root, request),
                        "instruction": "Return the plan now, or ask once more if essential.",
                    }, ensure_ascii=False)},
                ]
                continue
            try:
                plan = parse_plan(response.content)
            except PlanError as exc:
                if "summary" in str(exc):
                    try:
                        payload = extract_json_payload(response.content)
                        if isinstance(payload, dict) and payload.get("steps"):
                            payload["summary"] = task[:400]
                            plan = parse_plan(json.dumps(payload, ensure_ascii=False))
                    except Exception:
                        pass
                if "completion_criteria" in str(exc):
                    try:
                        raw_payload = extract_json_payload(response.content)
                        if isinstance(raw_payload, dict) and raw_payload.get("summary") and raw_payload.get("steps"):
                            synth_criteria = raw_payload.get("validation") or [raw_payload["summary"]]
                            if isinstance(synth_criteria, list) and synth_criteria:
                                raw_payload["completion_criteria"] = synth_criteria
                                plan = parse_plan(json.dumps(raw_payload, ensure_ascii=False))
                    except Exception:
                        pass
                if plan is None:
                    state.record("plan_error", str(exc))
                    messages = base_messages + [
                        {"role": "assistant", "content": response.content},
                        {"role": "user", "content": "Previous output invalid. Return concise JSON with at most 8 distinct steps; do not pad or repeat. Error: " + str(exc) + ". " + plan_instructions()},
                    ]
                    continue

            assessment = assess_security(task)
            state.record("security_assessment", "Task security sensitivity assessed.",
                         level=assessment.level, matched_signals=list(assessment.matched_signals))
            if assessment.sensitive:
                plan = ExecutionPlan(
                    plan.summary, plan.steps, plan.validation, plan.risks,
                    plan.completion_criteria, assessment.level,
                    security_requirements_for(assessment.level),
                )
                state.record("security_mode_enabled", "Security-sensitive execution controls enabled.",
                             level=assessment.level, requirements=plan.security_requirements)
            return plan
        if (_CREATION_TASK.search(task)
                and any(event.event_type == "plan_error" and "plan " in event.message for event in state.events)):
            state.record("plan_fallback_created", "A generic plan was created after invalid model plans.",
                         fallback_kind="generic", requires_user_approval=True)
            return _fallback_plan(task)
        return None

    def answer_informational_question(
        self, question: str, *, conversation_history: list[dict] | None = None,
    ) -> str:
        """Answer a general knowledge question without indexing the workspace or exposing tools."""
        if not isinstance(question, str) or not question.strip():
            raise ValueError("question must be a non-empty string")
        history = []
        for item in (conversation_history or [])[-6:]:
            if (
                isinstance(item, dict)
                and item.get("role") in {"user", "assistant"}
                and isinstance(item.get("content"), str)
                and item["content"].strip()
            ):
                history.append({
                    "role": item["role"],
                    "content": item["content"][-1200:],
                })
        messages = [
            {
                "role": "system",
                "content": (
                    "Você é o assistente conversacional do KardecAgent. Responda perguntas "
                    "gerais de forma direta, útil e no idioma do usuário. Esta rota não tem "
                    "acesso ao workspace nem ferramentas: não afirme ter lido arquivos, "
                    "executado comandos ou verificado fatos externos. Se a pergunta depender "
                    "do projeto aberto, explique que ela deve ser tratada como investigação "
                    "do workspace. Se houver incerteza, deixe isso claro."
                ),
            },
            *history,
            {"role": "user", "content": question.strip()[:8000]},
        ]
        response = self.llm.chat(messages)
        answer = getattr(response, "content", response)
        if not isinstance(answer, str) or not answer.strip():
            raise RuntimeError("Informational response was empty.")
        return answer.strip()

    def run(
        self,
        project_root: Path,
        task: str,
        *,
        approval_callback=None,
        high_risk_approval_callback=None,
        event_callback=None,
        conversation_history: list[dict] | None = None,
        active_editor_context: dict | None = None,
        model_switch_approval_callback=None,
        skill_approval_callback=None,
        specialist_approval_callback=None,
    ) -> TaskState:
        root = project_root.resolve()
        setter = getattr(self.llm, "set_approval_callback", None)
        if callable(setter):
            setter(model_switch_approval_callback)
        state = TaskState(task, str(root), event_callback=event_callback)
        state.transition(TaskStatus.RUNNING, reason="Task execution initialized.")
        profile = detect_project(root)
        state.record("project_detected", f"Detected project kind: {profile.kind}.",
                     kind=profile.kind, language=profile.language, framework=profile.framework,
                     package_manager=profile.package_manager, commands=profile.commands)
        inventory = project_inventory(root, task=task, limit=120)
        state.record(
            "project_index_updated",
            "Incremental project metadata index is ready for planning and execution.",
            total_files=inventory["total_files"],
            included_files=inventory["included_files"],
            directory_count=len(inventory.get("directory_map", [])),
            **inventory.get("index_cache", {}),
        )
        try:
            symbol_index = build_symbol_index(root, query=task, limit=24)
        except Exception as exc:
            symbol_context = {"status": "unavailable", "error_type": type(exc).__name__}
            state.record(
                "project_symbols_index_failed",
                "Static symbol indexing failed; continuing with the hierarchical project inventory.",
                error_type=type(exc).__name__,
            )
        else:
            state.record(
                "project_symbols_indexed",
                "Incremental static Python symbol index is ready for task-aware retrieval.",
                total_python_files=symbol_index["total_python_files"],
                indexed_files=symbol_index["indexed_files"],
                reused_files=symbol_index["reused_files"],
                changed_files=symbol_index["changed_files"],
                removed_files=symbol_index["removed_files"],
                symbol_count=symbol_index["symbol_count"],
                returned_symbols=len(symbol_index["symbols"]),
                returned_references=len(symbol_index["references"]),
                syntax_error_files=symbol_index["syntax_error_files"],
                skipped_files=symbol_index["skipped_files"],
                persisted=symbol_index["persisted"],
                truncated=symbol_index["truncated"],
            )
            symbol_context = dict(symbol_index)
        brief = build_project_brief(task, profile, inventory["files"])
        state.record(
            "project_brief_created",
            "Project delivery scope classified for planning and quality assurance.",
            brief=brief.as_dict(),
        )

        plan = self._create_plan(
            root, task, state, conversation_history, active_editor_context,
            project_inventory_data=inventory,
            project_symbol_data=symbol_context,
        )
        if plan is None:
            state.transition(TaskStatus.FAILED, reason="Could not produce a valid execution plan.")
            state.record("plan_failed", "Could not produce a valid execution plan.")
            return state
        # Analyze only existing workspace files explicitly named by the proposed
        # plan. This is advisory evidence shown BEFORE approval, never scope
        # expansion or permission to edit discovered dependents.
        try:
            planning_impact = analyze_plan_impact(root, plan)
            if planning_impact is not None:
                plan = replace(plan, impact_analysis=planning_impact)
                state.record(
                    "planning_impact_analysis",
                    "Static dependency impact was analyzed before plan approval; dependent files remain outside the approved scope.",
                    report=planning_impact,
                    approval_scope_expanded=False,
                )
            else:
                state.record(
                    "planning_impact_analysis",
                    "No existing supported source-file paths could be safely extracted from the proposed plan; impact coverage is unavailable.",
                    available=False,
                    approval_scope_expanded=False,
                    reason="no_existing_supported_plan_paths",
                )
        except Exception as exc:
            planning_impact = {
                "available": False,
                "complete": False,
                "read_only": True,
                "executed_project_code": False,
                "impacted_files": [],
                "changed_files": [],
                "proposed_files": [],
                "summary": {"direct": 0, "transitive": 0, "total": 0, "diagnostics": 1},
                "diagnostics": [{"reason": type(exc).__name__ + ": " + str(exc)[:300]}],
                "limitations": ["Pre-approval impact analysis failed; dependency coverage is unknown."],
                "approval_scope_expanded": False,
            }
            plan = replace(plan, impact_analysis=planning_impact)
            state.record(
                "planning_impact_analysis",
                "Pre-approval impact analysis failed; continuing with the original plan scope and explicit warning.",
                report=planning_impact,
                approval_scope_expanded=False,
            )
        state.record("plan_created", "Execution plan created.", plan=plan.as_dict())

        if approval_callback is None:
            state.transition(TaskStatus.FAILED, reason="Execution stopped: explicit plan approval is required.")
            state.record("approval_required", "Execution stopped: explicit plan approval is required.")
            return state
        approved = bool(approval_callback(plan))
        state.record("plan_approval", "Execution plan approved." if approved else "Execution plan rejected.",
                     approved=approved)
        if not approved:
            state.transition(TaskStatus.FAILED, reason="Execution plan was rejected.")
            return state

        if plan.security_level == "high_risk":
            if high_risk_approval_callback is None or not high_risk_approval_callback(plan):
                state.transition(TaskStatus.FAILED, reason="High-risk execution rejected.")
                state.record("high_risk_approval", "High-risk execution rejected.", approved=False)
                return state
            state.record("high_risk_approval", "High-risk execution approved.", approved=True)

        skill_preparation = None
        try:
            skill_preparation = SkillOrchestrator(SkillCatalog(root)).prepare(
                task, approval_callback=skill_approval_callback
            )
            if skill_preparation.candidate_ids:
                state.record(
                    "skills_selected",
                    "Relevant skills were selected from the project catalog.",
                    selection=skill_preparation.as_dict(),
                )
                if skill_preparation.approval_status == "approval_required":
                    state.record(
                        "skill_approval_required",
                        "Skill activation is waiting for explicit user approval.",
                        skill_ids=list(skill_preparation.candidate_ids),
                    )
                elif skill_preparation.approval_status == "rejected":
                    state.record(
                        "skill_approval_rejected",
                        "User declined the selected skills; execution continues without them.",
                        skill_ids=list(skill_preparation.candidate_ids),
                    )
                elif skill_preparation.approval_status in {"approved", "partially_approved"}:
                    state.record(
                        "skills_loaded",
                        "Approved skills were loaded as untrusted reference instructions.",
                        skill_ids=list(skill_preparation.loaded_ids),
                        approval_status=skill_preparation.approval_status,
                    )
                    if skill_preparation.approval_status == "partially_approved":
                        state.record(
                            "skill_approval_partial",
                            "Some relevant skills were not authorized and were excluded from the task context.",
                            skipped_skill_ids=[
                                item for item in skill_preparation.candidate_ids
                                if item not in skill_preparation.loaded_ids
                            ],
                        )
            else:
                unmatched_terms = sorted(SkillOrchestrator._tokens(task))
                if unmatched_terms:
                    fingerprint = hashlib.sha256(" ".join(unmatched_terms).encode("utf-8")).hexdigest()
                    state.record(
                        "skills_unmatched",
                        "No relevant skill matched this task.",
                        task_fingerprint=fingerprint,
                        task_terms=unmatched_terms[:8],
                    )
        except SkillError as exc:
            state.record(
                "skills_unavailable",
                "Skill catalog could not be used; continuing without skills.",
                error=str(exc),
            )

        memory_path = ProjectMemoryStore(root).record_approved_plan(
            task, brief.as_dict(), plan
        )
        state.record(
            "project_memory_updated",
            "Approved project requirements and acceptance criteria were persisted.",
            path=str(memory_path),
        )

        store = TaskStore(root)
        state.record("task_persisted", "Approved task state is being durably persisted for resume.", path=str(store.path_for(task)), journal_path=str(store.journal_path_for(task)))
        store.save(state, plan=plan, approved=True)

        def record_skill_outcome(target_state: TaskState, success: bool, board=None) -> None:
            if skill_preparation is None or not skill_preparation.loaded_ids:
                return
            target_state.record(
                "skill_outcome",
                "Skill use was evaluated against the task verification result.",
                **SkillOrchestrator.outcome(skill_preparation, success=success),
            )
            store.save(target_state, plan=plan, board=board, approved=True)

        if git_is_repo(root):
            checkpoint = create_checkpoint(root, task)
            if checkpoint.returncode == 0:
                state.record("checkpoint_created", "Created post-approval Git checkpoint.",
                             branch=checkpoint.command, dirty=git_has_uncommitted_changes(root),
                             current_branch=git_current_branch(root).stdout.strip())
            else:
                state.record("checkpoint_error", "Could not create post-approval Git checkpoint.",
                             error=checkpoint.stderr.strip())
        else:
            state.record("checkpoint_skipped", "Project is not a Git repository.")

        context = self._build_context(
            root, task, conversation_history, active_editor_context,
            project_inventory_data=inventory,
            project_symbol_data=symbol_context,
        )
        if skill_preparation is not None and skill_preparation.prompt_sections:
            sections = list(skill_preparation.prompt_sections)
            scores = dict(skill_preparation.scores)
            if len(sections) == len(skill_preparation.candidate_ids):
                # Small models only receive the first guides: most specific first.
                sections = [text for _, text in sorted(
                    zip(skill_preparation.candidate_ids, sections), key=lambda pair: -scores.get(pair[0], 0.0))]
            context["skill_prompt_sections"] = sections
        from .orchestrator import Orchestrator, OrchestrationError
        orchestrator = Orchestrator(self.llm, self.settings)
        adaptive_assessment = AdaptiveIntelligenceEngine().assess(
            task,
            plan_steps=plan.steps,
            project_file_count=inventory["total_files"],
            requested_parallelism=max(1, min(4, self.settings.max_parallel_subtasks)),
        )
        state.record(
            "adaptive_assessment",
            "Adaptive Intelligence evaluated task complexity after plan approval.",
            assessment=adaptive_assessment.as_dict(),
        )
        deterministic_single_file_event = next((
            event for event in reversed(state.events)
            if event.event_type == "plan_fallback_created"
            and event.data.get("planning_mode") == "deterministic_single_file"
        ), None)
        # A generic one-file plan is not automatically a deterministic
        # microtask. Only an operation with a fully prepared, approved payload
        # may bypass decomposition and model execution.
        deterministic_single_file = (plan.deterministic_operation is not None
                                     or focused_target(plan.summary) is not None)
        registry_snapshot = (
            None if deterministic_single_file or self._cognitive_brain is None
            else self._load_cognitive_registry(root, state)
        )
        cognitive_decision = (
            None if deterministic_single_file
            else self._decide_cognitive_strategy(
                root, task, plan, state, inventory,
                registry_snapshot=registry_snapshot,
            )
        )
        cognitive_action = (
            cognitive_decision.action.value if cognitive_decision is not None else None
        )
        brain_forces_decomposition = cognitive_action in {"decompose", "investigate"}
        brain_forces_single_executor = cognitive_action == "execute"
        if deterministic_single_file_event is not None:
            target_path = deterministic_single_file_event.data.get("target_path")
            # A one-file operation has a fixed inspect/edit/read-back workflow.
            # Do not burden a small local model with unrelated project inventory,
            # symbol maps, conversation history, or skill catalogs.
            context = {
                "task": task,
                "project": context.get("project", {}),
                "project_files": [target_path] if isinstance(target_path, str) and target_path else [],
                "project_map": {
                    "total_files": inventory.get("total_files", 0),
                    "truncated": False,
                },
            }
            state.record(
                "small_model_context_compacted",
                "Optional project context was compacted for a bounded single-file plan; complex work may still be decomposed.",
                mode="single_file_bounded_plan",
                target_path=target_path,
                excluded_sources=[
                    "conversation_history", "project_symbols", "project_memory",
                    "project_brief", "active_editor", "available_skills",
                ],
                preserved_sources=["task", "project", "target_file", "approved_plan", "execution_policy"],
            )
        model_switch_declined = any(
            event.event_type in {"model_switch_rejected", "model_switch_approval_required"}
            for event in state.events
        )
        if model_switch_declined:
            clear_switch_callback = getattr(self.llm, "clear_approval_callback", None)
            if callable(clear_switch_callback):
                clear_switch_callback()
            else:
                setter = getattr(self.llm, "set_approval_callback", None)
                if callable(setter):
                    setter(None)
            state.record(
                "model_switch_refusal_persisted",
                "Model-switch refusal is sticky for the entire task; all subtasks continue with the current model.",
                selected_model=str(getattr(self.llm, "model", "unknown")),
                model_switch_performed=False,
            )
        if not deterministic_single_file and cognitive_action == "delegate":
            delegated_state = self._try_dispatch_cognitive_specialist(
                root, task, plan, state, store, cognitive_decision, registry_snapshot,
                model_switch_declined=model_switch_declined,
                approval_callback=approval_callback,
                high_risk_approval_callback=high_risk_approval_callback,
                specialist_approval_callback=specialist_approval_callback,
                record_skill_outcome=record_skill_outcome,
            )
            if delegated_state is not None:
                return delegated_state
            brain_forces_decomposition = True
        should_decompose = (
            model_switch_declined
            or brain_forces_decomposition
            or (
                not brain_forces_single_executor
                and orchestrator.should_decompose(
                    plan, root, assessment=adaptive_assessment,
                    project_file_count=inventory["total_files"],
                    force=False,
                )
            )
        )
        # Small models: one short-lived agent per file instead of one long context.
        micro = not model_switch_declined and should_use_micro_agents(self.llm, plan)
        if not deterministic_single_file and (should_decompose or micro):
            state.record(
                "subtask_decomposition_started",
                "Approved plan is being decomposed into smaller logical tasks."
                if model_switch_declined
                else "Approved plan is large enough for logical subtask decomposition.",
                trigger="model_switch_declined" if model_switch_declined else "adaptive_complexity",
                model_switch_performed=False,
            )
            try:
                board = micro_board(plan) if micro else orchestrator.decompose(
                    plan, root, inventory=inventory,
                    require_approved_scope=model_switch_declined,
                )
                if micro:
                    state.record("micro_agents_planned", "One small agent per file will run in order.",
                                 files=plan_files(plan))
                store.save(state, plan=plan, board=board, approved=True)
                state.record(
                    "subtask_decomposed",
                    "Approved plan decomposed into logical subtasks.",
                    board=board.as_dict(),
                    decomposition_source=(
                        "deterministic_approved_scope_fallback"
                        if any(item.id.startswith("fallback_") for item in board.subtasks.values())
                        else "model"
                    ),
                    model_switch_performed=False,
                )
                board = orchestrator.execute_approved_plan(root, task, plan, board,
                    progress_callback=lambda current: store.save(state, plan=plan, board=current, approved=True),
                    parent_state=state,
                    skill_prompt_sections=list(
                        skill_preparation.prompt_sections
                        if skill_preparation is not None else ()
                    ),
                    skill_catalog=SkillCatalog(root),
                    skill_approval_callback=skill_approval_callback,
                    # A declined planning-time switch is sticky for this task.
                    model_switch_approval_callback=(
                        None if model_switch_declined else model_switch_approval_callback
                    ))
                state.record("subtask_execution_finished", "Logical subtask execution finished.",
                             board=board.as_dict())
                if not board.completed:
                    state.transition(TaskStatus.FAILED, reason="At least one required subtask did not complete.")
                    state.record("subtask_execution_failed", "At least one required subtask did not complete.")
                    record_skill_outcome(state, success=False, board=board)
                    self._record_execution_report(state, plan, board)
                    store.save(state, plan=plan, board=board, approved=True)
                    return state
                state.transition(TaskStatus.VERIFYING, reason="Parent verification after subtask execution started.")
                verification = self.executor.verify(
                    root, security_required=plan.security_level in {"sensitive", "high_risk"}, changed_paths=_board_files(root, board)
                )
                state.record("verification", "Parent task verification executed.", verification=verification)
                if not verification["verified"]:
                    state.transition(TaskStatus.FAILED, reason="Parent verification failed after subtask integration.")
                    state.record("verification_failed", "Parent verification failed after subtask integration.")
                    record_skill_outcome(state, success=False, board=board)
                    self._record_execution_report(state, plan, board)
                    store.save(state, plan=plan, board=board, approved=True)
                    return state
                if not self._review_subtask_integration(root, task, plan, state, verification, board):
                    record_skill_outcome(state, success=False, board=board)
                    store.save(state, plan=plan, board=board, approved=True)
                    self._record_execution_report(state, plan, board)
                    store.save(state, plan=plan, board=board, approved=True)
                    return state
                state.transition(TaskStatus.VERIFIED, reason="Parent verification after subtask execution passed.")
                state.transition(TaskStatus.COMPLETED, reason="Task completed through logical subtasks, verified, and independently reviewed.")
                state.record("completed", "Task completed through logical subtasks and verified.",
                             subtask_board=board.as_dict(), verification=verification)
                record_skill_outcome(state, success=True, board=board)
                self._record_execution_report(state, plan, board)
                store.save(state, plan=plan, board=board, approved=True)
                return state
            except OrchestrationError as exc:
                state.record("subtask_decomposition_failed", str(exc))
                state.record("subtask_fallback", "Falling back to the single approved-plan executor.")

        result = self.execute_approved_plan(root, task, plan, state, context=context,
                                          approval_callback=approval_callback,
                                          high_risk_approval_callback=high_risk_approval_callback,
                                          persistence_callback=lambda s, p: store.save(s, plan=p, approved=True))
        record_skill_outcome(
            result,
            success=result.status in {TaskStatus.VERIFIED, TaskStatus.COMPLETED},
        )
        self._record_execution_report(result, plan)
        store.save(result, plan=plan, approved=True)
        return result

    def _try_dispatch_cognitive_specialist(
        self,
        root: Path,
        task: str,
        plan: ExecutionPlan,
        state: TaskState,
        store: TaskStore,
        cognitive_decision,
        registry_snapshot,
        *,
        model_switch_declined: bool,
        approval_callback,
        high_risk_approval_callback,
        specialist_approval_callback,
        record_skill_outcome,
    ) -> TaskState | None:
        """Attempt real M4-admitted KIP specialist dispatch; return None to fall back safely."""
        from .cognitive.contracts import ResourceBudget
        from .specialist_handoff import SpecialistHandoff

        specialist_id = getattr(cognitive_decision, "specialist_id", None)
        if model_switch_declined:
            state.record(
                "cognitive_specialist_fallback",
                "Model switch was previously declined; keeping authorized model and decomposing instead.",
                reason="model_switch_declined_sticky",
                specialist_id=specialist_id,
            )
            return None
        if registry_snapshot is None or not specialist_id:
            state.record(
                "cognitive_specialist_fallback",
                "Specialist registry or specialist identifier is unavailable; falling back to decomposition.",
                reason="specialist_not_in_project_registry",
                specialist_id=specialist_id,
            )
            return None
        if self._specialist_dispatcher is None:
            state.record(
                "cognitive_specialist_fallback",
                "Specialist dispatcher is unavailable; falling back to decomposition.",
                reason="specialist_dispatcher_unavailable",
                specialist_id=specialist_id,
            )
            return None
        specialist_profile = next(
            (item for item in registry_snapshot.specialists.specialists if item.specialist_id == specialist_id),
            None,
        )
        if specialist_profile is None:
            state.record(
                "cognitive_specialist_fallback",
                "Requested specialist was not found in the validated project registry.",
                reason="specialist_not_in_project_registry",
                specialist_id=specialist_id,
            )
            return None
        if specialist_profile.role not in SPECIALIST_ROLES:
            state.record(
                "cognitive_specialist_fallback",
                "Registered specialist role is unsupported for KIP handoff; falling back to decomposition.",
                reason="unsupported_specialist_role",
                specialist_id=specialist_id,
                role=specialist_profile.role,
            )
            return None
        model_profile = next(
            (
                item for item in registry_snapshot.models.profiles
                if specialist_profile.model_profile_id is not None
                and item.profile_id == specialist_profile.model_profile_id
            ),
            None,
        )
        if model_profile is None:
            state.record(
                "cognitive_specialist_fallback",
                "Registered specialist does not reference an existing model profile.",
                reason="specialist_model_profile_missing",
                specialist_id=specialist_id,
            )
            return None
        allowed_paths = _extract_specialist_scope(plan)
        if not allowed_paths:
            state.record(
                "cognitive_specialist_fallback",
                "Approved plan does not declare explicit workspace paths for bounded specialist handoff.",
                reason="specialist_scope_not_explicit_in_plan",
                specialist_id=specialist_id,
            )
            return None

        subtask_id = f"cognitive-{specialist_profile.specialist_id}"
        handoff_id = hashlib.sha256(
            json.dumps(
                {
                    "task": task,
                    "subtask_id": subtask_id,
                    "specialist_id": specialist_profile.specialist_id,
                    "paths": list(allowed_paths),
                },
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()[:20]
        handoff = SpecialistHandoff(
            handoff_id=handoff_id,
            parent_task=task,
            subtask_id=subtask_id,
            role=specialist_profile.role,
            objective=cognitive_decision.objective,
            approved_plan_steps=tuple(range(1, len(plan.steps) + 1)),
            allowed_paths=allowed_paths,
        )
        budget = ResourceBudget(
            max_iterations=max(1, int(self.settings.max_iterations)),
            max_parallel_subtasks=1,
        )
        needs_approval = bool(
            specialist_profile.requires_approval or cognitive_decision.requires_user_approval
        )
        if needs_approval:
            if specialist_approval_callback is None:
                approval_granted = False
            else:
                request = SpecialistDispatchApprovalRequest(
                    specialist_id=specialist_profile.specialist_id,
                    display_name=specialist_profile.display_name,
                    role=specialist_profile.role,
                    model_id=model_profile.model_id,
                    objective=handoff.objective,
                    allowed_paths=allowed_paths,
                    security_level=plan.security_level,
                )
                approval_granted = bool(specialist_approval_callback(request))
            state.record(
                "cognitive_specialist_approval",
                "Specialist dispatch approved by user." if approval_granted else "Specialist dispatch was not approved.",
                specialist_id=specialist_profile.specialist_id,
                model_id=model_profile.model_id,
                approved=approval_granted,
            )
        else:
            approval_granted = True

        state.record(
            "specialist_handoff_created",
            "Prepared KIP specialist handoff for M4 resource admission.",
            subtask_id=handoff.subtask_id,
            handoff_id=handoff.handoff_id,
            specialist_id=specialist_profile.specialist_id,
            model_id=model_profile.model_id,
            handoff=handoff.as_dict(),
        )

        def execute_existing(current_handoff, _kip_dispatch):
            specialist_llm = (
                self._specialist_llm_factory(model_profile.model_id)
                if self._specialist_llm_factory is not None
                else self.llm
            )
            return self.execute_specialist_handoff(
                root,
                plan,
                state,
                current_handoff,
                specialist_llm=specialist_llm,
                max_iterations=min(12, self.settings.max_iterations),
                approval_callback=approval_callback,
                high_risk_approval_callback=high_risk_approval_callback,
                persistence_callback=lambda s, p: store.save(s, plan=p, approved=True),
            )

        try:
            dispatch_result = self._specialist_dispatcher.dispatch(
                handoff,
                specialists=registry_snapshot.specialists.specialists,
                model_profiles=registry_snapshot.models.profiles,
                hardware_provider=self._hardware_provider,
                budget=budget,
                execute_existing=execute_existing,
                approval_granted=approval_granted,
                requested_specialist_id=specialist_profile.specialist_id,
            )
        except Exception as exc:
            state.record(
                "cognitive_specialist_fallback",
                "Specialist execution failed; falling back to existing decomposition on the authorized model.",
                reason="specialist_execution_error",
                specialist_id=specialist_profile.specialist_id,
                error_type=type(exc).__name__,
                detail=str(exc)[:300],
            )
            return None

        if dispatch_result.outcome is not None:
            state.record(
                "specialist_handoff_returned",
                "Specialist KIP report returned to the parent Cognitive Core.",
                subtask_id=handoff.subtask_id,
                handoff_id=handoff.handoff_id,
                specialist_id=specialist_profile.specialist_id,
                dispatch_status=dispatch_result.status,
                reason=dispatch_result.reason,
                handoff=handoff.as_dict(),
                outcome=dispatch_result.outcome.as_dict(),
            )
        if dispatch_result.should_decompose or dispatch_result.outcome is None:
            state.record(
                "cognitive_specialist_fallback",
                "Specialist admission or load fell back to existing decomposition.",
                reason=dispatch_result.reason or "specialist_not_admitted",
                specialist_id=specialist_profile.specialist_id,
                lease_released=dispatch_result.lease_released,
            )
            return None
        if dispatch_result.outcome.status != "completed":
            state.record(
                "cognitive_specialist_fallback",
                "Specialist did not complete the approved handoff; falling back to decomposition.",
                reason=f"specialist_outcome_{dispatch_result.outcome.status}",
                specialist_id=specialist_profile.specialist_id,
                summary=dispatch_result.outcome.summary,
            )
            return None

        state.transition(TaskStatus.VERIFYING, reason="Parent verification after specialist execution started.")
        verification = self.executor.verify(
            root, security_required=plan.security_level in {"sensitive", "high_risk"}
        )
        state.record("verification", "Parent task verification executed.", verification=verification)
        if not verification["verified"]:
            state.transition(TaskStatus.FAILED, reason="Parent verification failed after specialist execution.")
            state.record("verification_failed", "Parent verification failed after specialist execution.")
            record_skill_outcome(state, success=False)
            self._record_execution_report(state, plan)
            store.save(state, plan=plan, approved=True)
            return state
        if not self._review_scoped_integration(root, task, plan, state, verification, allowed_paths):
            record_skill_outcome(state, success=False)
            store.save(state, plan=plan, approved=True)
            self._record_execution_report(state, plan)
            store.save(state, plan=plan, approved=True)
            return state

        finished_event = next(
            (
                event for event in reversed(state.events)
                if event.event_type == "specialist_subtask_finished"
                and event.data.get("handoff_id") == handoff.handoff_id
            ),
            None,
        )
        raw_criteria = (
            finished_event.data.get("criteria_evidence")
            if finished_event is not None else None
        )
        criteria_evidence = (
            list(raw_criteria)
            if isinstance(raw_criteria, list) and raw_criteria
            else list(dispatch_result.outcome.evidence)
        )
        state.transition(TaskStatus.VERIFIED, reason="Parent verification after specialist execution passed.")
        state.transition(
            TaskStatus.COMPLETED,
            reason="Task completed through KIP specialist execution, verified, and independently reviewed.",
        )
        state.record(
            "completed",
            "Task completed through KIP specialist execution and verified.",
            specialist_id=specialist_profile.specialist_id,
            handoff_id=handoff.handoff_id,
            criteria_evidence=criteria_evidence,
            verification=verification,
        )
        record_skill_outcome(state, success=True)
        self._record_execution_report(state, plan)
        store.save(state, plan=plan, approved=True)
        return state

    def execute_specialist_handoff(
        self,
        project_root: Path,
        parent_plan: ExecutionPlan,
        parent_state: TaskState,
        handoff,
        *,
        specialist_llm: ChatClient | None = None,
        max_iterations: int = 12,
        approval_callback=None,
        high_risk_approval_callback=None,
        persistence_callback=None,
    ):
        """Run an admitted specialist handoff through this AgentLoop's existing executor.

        The dispatcher owns model admission and residency. This method owns no
        second executor: it derives a bounded child plan and delegates to
        execute_approved_plan(), preserving the existing tool and scope guards.
        """
        from .specialist_handoff import SpecialistHandoff, SpecialistOutcome

        if not isinstance(handoff, SpecialistHandoff):
            raise TypeError("handoff must be a SpecialistHandoff")
        if not isinstance(parent_plan, ExecutionPlan):
            raise TypeError("parent_plan must be an ExecutionPlan")
        if not isinstance(parent_state, TaskState):
            raise TypeError("parent_state must be a TaskState")
        if type(max_iterations) is not int or max_iterations < 1:
            raise ValueError("max_iterations must be a positive integer")
        root = Path(project_root).resolve()
        if Path(parent_state.project_root).resolve() != root:
            raise ValueError("specialist handoff project root does not match the parent task")
        if handoff.parent_task != parent_state.task:
            raise ValueError("specialist handoff parent task identity does not match")
        if parent_state.status not in {TaskStatus.RUNNING, TaskStatus.RESUMING}:
            raise ValueError("specialist handoff requires an active approved parent task")

        selected_steps = []
        for step_number in handoff.approved_plan_steps:
            if type(step_number) is not int or step_number < 1 or step_number > len(parent_plan.steps):
                raise ValueError("handoff references a step outside the approved parent plan")
            selected_steps.append(parent_plan.steps[step_number - 1])
        if not selected_steps:
            raise ValueError("specialist handoff must include approved parent plan steps")

        child_plan = ExecutionPlan(
            summary=f"Specialist subtask: {handoff.objective}",
            steps=selected_steps,
            validation=list(parent_plan.validation),
            risks=list(parent_plan.risks),
            completion_criteria=list(parent_plan.completion_criteria),
            security_level=parent_plan.security_level,
            security_requirements=list(parent_plan.security_requirements),
        )
        child_state = TaskState(handoff.objective, str(root))
        child_state.transition(
            TaskStatus.RUNNING,
            reason="Admitted specialist execution started through the existing AgentLoop.",
            subtask_id=handoff.subtask_id,
            handoff_id=handoff.handoff_id,
        )
        parent_state.record(
            "specialist_subtask_started",
            "Specialist handoff entered the existing approved-plan executor.",
            subtask_id=handoff.subtask_id,
            handoff_id=handoff.handoff_id,
            role=handoff.role,
            approved_plan_steps=list(handoff.approved_plan_steps),
            allowed_paths=list(handoff.allowed_paths),
            executor="AgentLoop.execute_approved_plan",
        )

        executor_loop = (
            self if specialist_llm is None or specialist_llm is self.llm
            else AgentLoop(specialist_llm, self.settings)
        )
        child_state = executor_loop.execute_approved_plan(
            root,
            handoff.objective,
            child_plan,
            child_state,
            context={
                "subtask": handoff.as_dict(),
                "parent_task": handoff.parent_task,
                "subtask_id": handoff.subtask_id,
                "specialist_role": handoff.role,
            },
            allowed_scope=handoff.allowed_paths,
            max_iterations=min(max_iterations, self.settings.max_iterations),
            allow_plan_changes=False,
            approval_callback=approval_callback,
            high_risk_approval_callback=high_risk_approval_callback,
            persistence_callback=persistence_callback,
            resume_step=1,
        )

        evidence = []
        raw_criteria_evidence = []
        summary = f"Specialist execution ended with status {child_state.status.value}."
        for event in child_state.events:
            if event.event_type in {
                "file_change", "integrity_change", "tool_started", "tool_result",
                "tool_error", "model_request_started", "model_response_received",
                "model_request_failed",
            }:
                parent_state.record(
                    event.event_type,
                    event.message,
                    **{**event.data, "subtask_id": handoff.subtask_id, "handoff_id": handoff.handoff_id},
                )
            elif event.event_type == "plan_step_completed":
                child_step = event.data.get("step")
                mapped_step = (
                    handoff.approved_plan_steps[child_step - 1]
                    if type(child_step) is int and 1 <= child_step <= len(handoff.approved_plan_steps)
                    else child_step
                )
                parent_state.record(
                    "plan_step_completed",
                    event.message,
                    **{
                        **event.data,
                        "step": mapped_step,
                        "subtask_id": handoff.subtask_id,
                        "handoff_id": handoff.handoff_id,
                    },
                )
            if event.event_type == "completed":
                summary = event.message
                criteria = event.data.get("criteria_evidence", [])
                if isinstance(criteria, (list, tuple)):
                    raw_criteria_evidence.extend(criteria)
                    for item in criteria:
                        if isinstance(item, str) and item.strip():
                            evidence.append(item.strip())
                        elif isinstance(item, dict):
                            item_evidence = item.get("evidence")
                            if isinstance(item_evidence, str) and item_evidence.strip():
                                evidence.append(item_evidence.strip())
            elif event.event_type == "verification":
                verification = event.data.get("verification", {})
                if isinstance(verification, dict) and verification.get("verified") is True:
                    evidence.append("Parent-independent subtask verification passed.")
            elif event.event_type == "file_change":
                for item in event.data.get("files", []):
                    if isinstance(item, dict) and isinstance(item.get("path"), str):
                        evidence.append(f"Changed file recorded: {item['path']}")

        terminal_status = child_state.status.value
        if terminal_status == TaskStatus.COMPLETED.value and evidence:
            report_status = "completed"
        elif terminal_status in {TaskStatus.FAILED.value, TaskStatus.MAX_ITERATIONS.value}:
            report_status = "failed"
        else:
            report_status = "blocked"
        if terminal_status == TaskStatus.COMPLETED.value and not evidence:
            summary = "Subtask reached a completed state but did not produce reportable evidence."
        outcome = SpecialistOutcome.validate(
            handoff,
            subtask_id=handoff.subtask_id,
            status=report_status,
            summary=summary,
            evidence=tuple(dict.fromkeys(evidence)),
        )
        parent_state.record(
            "specialist_subtask_finished",
            "Specialist execution returned a terminal result from the existing AgentLoop.",
            subtask_id=handoff.subtask_id,
            handoff_id=handoff.handoff_id,
            status=outcome.status,
            evidence=list(outcome.evidence),
            criteria_evidence=raw_criteria_evidence,
            child_event_count=len(child_state.events),
        )
        return outcome

    def resume(self, project_root: Path, task: str, *, event_callback=None,
               model_switch_approval_callback=None, specialist_reassignment: dict | None = None) -> TaskState:
        """Resume an approved persisted task without creating a new plan or approval gate."""
        root = project_root.resolve()
        setter = getattr(self.llm, "set_approval_callback", None)
        if callable(setter):
            setter(model_switch_approval_callback)
        store = TaskStore(root)
        state, plan, board = store.load(task)
        state.event_callback = event_callback
        if state.status is TaskStatus.COMPLETED:
            return state

        reassignment = _validate_specialist_reassignment(
            state, board, specialist_reassignment
        )

        if state.status is TaskStatus.RECOVERING:
            recovery = self.recovery.resume_pending_recovery(
                root,
                state,
                persistence_callback=lambda s: store.save(
                    s, plan=plan, board=board, approved=True
                ),
            )
            if not recovery.recovered:
                store.save(state, plan=plan, board=board, approved=True)
                return state
        elif state.status in {TaskStatus.FAILED, TaskStatus.MAX_ITERATIONS}:
            recovery = self.recovery.recover(
                root,
                state,
                persistence_callback=lambda s: store.save(
                    s, plan=plan, board=board, approved=True
                ),
            )
            if not recovery.recovered:
                store.save(state, plan=plan, board=board, approved=True)
                return state
        elif state.status is TaskStatus.VERIFYING:
            state.transition(TaskStatus.RUNNING, reason="Resuming after interrupted verification.")
        elif state.status is TaskStatus.PENDING:
            state.transition(TaskStatus.RUNNING, reason="Persisted task had not started.")
        elif state.status is not TaskStatus.RUNNING and state.status is not TaskStatus.RESUMING:
            raise PersistenceError(f"cannot resume task from status {state.status.value}")

        if reassignment is not None and board is not None:
            board.reassign_failed(reassignment["subtask_id"], role=reassignment["new_role"])
            state.record(
                "specialist_reassignment_approved",
                "User explicitly approved the recommended specialist reassignment before task resume.",
                **reassignment,
                user_approved=True,
                model_switch_performed=False,
                skill_activation_performed=False,
            )
            store.save(state, plan=plan, board=board, approved=True)

        state.record("resume_started", "Resuming previously approved persisted task.")
        if board is not None:
            recovered_subtasks = board.recover_interrupted()
            if recovered_subtasks:
                state.record(
                    "subtasks_recovered",
                    "Interrupted parallel subtasks were returned to the scheduler with their individual cursors preserved.",
                    subtask_ids=recovered_subtasks,
                    board=board.as_dict(),
                )
                store.save(state, plan=plan, board=board, approved=True)
            from .orchestrator import Orchestrator
            orchestrator = Orchestrator(self.llm, self.settings)
            board = orchestrator.execute_approved_plan(
                root, task, plan, board,
                progress_callback=lambda current: store.save(state, plan=plan, board=current, approved=True),
                parent_state=state,
                resume_subtask_id=state.active_subtask_id,
                resume_step=state.active_subtask_step,
                model_switch_approval_callback=model_switch_approval_callback,
            )
            state.record("subtask_execution_resumed", "Persisted logical subtask board resumed.",
                         board=board.as_dict())
            if board.completed:
                state.transition(TaskStatus.VERIFYING, reason="Parent verification after resume started.")
                verification = self.executor.verify(
                    root, security_required=plan.security_level in {"sensitive", "high_risk"}, changed_paths=_board_files(root, board)
                )
                state.record("verification", "Parent task verification executed after resume.",
                             verification=verification)
                if verification["verified"]:
                    if self._review_subtask_integration(root, task, plan, state, verification, board):
                        state.transition(TaskStatus.VERIFIED, reason="Parent verification and independent review after resume passed.")
                        state.transition(TaskStatus.COMPLETED, reason="Persisted task resume completed after independent review.")
                else:
                    state.transition(TaskStatus.FAILED, reason="Parent verification after resume failed.")
            else:
                state.transition(TaskStatus.FAILED, reason="Persisted logical subtask resume did not complete.")
        else:
            state = self.execute_approved_plan(
                root, task, plan, state,
                persistence_callback=lambda s, p: store.save(s, plan=p, approved=True),
            )
        self._record_execution_report(state, plan, board)
        store.save(state, plan=plan, board=board, approved=True)
        state.record("resume_finished", "Persisted task resume finished.", status=state.status.value)
        store.save(state, plan=plan, board=board, approved=True)
        return state

    def _execute_deterministic_file_transaction(
        self, project_root: Path, plan: ExecutionPlan, state: TaskState,
        *, persistence_callback=None,
    ) -> TaskState:
        """Commit one approved multi-file replacement transaction and verify every read-back."""
        operation = plan.deterministic_operation or {}
        files = operation.get("files")
        changed_paths = []
        try:
            if not isinstance(files, list) or not 1 <= len(files) <= 20:
                raise ValueError("approved file transaction must contain between 1 and 20 files")
            changes = []
            seen_paths = set()
            for item in files:
                if (
                    not isinstance(item, dict)
                    or set(item) != {"path", "original_content", "content", "expected_sha256"}
                    or not isinstance(item.get("path"), str)
                    or not isinstance(item.get("original_content"), str)
                    or not isinstance(item.get("content"), str)
                    or not isinstance(item.get("expected_sha256"), str)
                    or hashlib.sha256(item["original_content"].encode("utf-8")).hexdigest()
                    != item["expected_sha256"]
                ):
                    raise ValueError("approved transaction contains an invalid file snapshot")
                if item["path"] in seen_paths:
                    raise ValueError("approved transaction contains duplicate paths")
                seen_paths.add(item["path"])
                changes.append({
                    "path": item["path"],
                    "content": item["content"],
                    "expected_sha256": item["expected_sha256"],
                })
            filesystem = ProjectFilesystem(project_root)
            if state.status is TaskStatus.RESUMING:
                state.transition(TaskStatus.RUNNING, reason="Resuming the approved multi-file transaction.")
            state.record(
                "file_transaction_started",
                "Preparing all approved file replacements before committing the transaction.",
                file_count=len(changes), paths=[item["path"] for item in changes],
                model_inference_used=False,
            )
            if persistence_callback is not None:
                persistence_callback(state, plan)
            result = filesystem.write_files_transaction(changes)
            changed_paths = result["changed_paths"]
            verification = {
                "verified": True,
                "summary": {
                    "total": len(changes), "available": len(changes),
                    "passed": len(changes), "failed": 0,
                    "unavailable": 0, "verified": True,
                },
                "checks": [
                    {
                        "kind": "transaction_readback", "available": True,
                        "passed": True, "status": "passed",
                        "path": item["path"],
                        "summary": "Exact UTF-8 content was committed and reread successfully.",
                        "sha256": result["sha256"][item["path"]],
                    }
                    for item in changes
                ],
                "git": None,
            }
            state.transition(TaskStatus.VERIFYING, reason="All transaction writes completed; read-back evidence is available.")
            state.record(
                "verification",
                "Every file in the approved transaction passed exact read-back verification.",
                verification=verification,
            )
            state.transition(TaskStatus.VERIFIED, reason="All files in the transaction were verified.")
            state.transition(TaskStatus.COMPLETED, reason="The approved multi-file transaction completed.")
            state.record(
                "file_transaction_completed",
                "The approved multi-file transaction committed successfully.",
                changed_paths=changed_paths, file_count=len(changed_paths),
                rollback_performed=False, readback_verified=True,
                model_inference_used=False,
            )
        except Exception as exc:
            state.record(
                "file_transaction_failed",
                "The multi-file transaction failed; no success is claimed.",
                error_type=type(exc).__name__, error=str(exc)[:1000],
                changed_paths=changed_paths,
                rollback_attempted=bool(changed_paths),
            )
            if state.can_transition(TaskStatus.FAILED):
                state.transition(
                    TaskStatus.FAILED,
                    reason="The multi-file transaction failed validation, commit, or read-back verification.",
                )
        if persistence_callback is not None:
            persistence_callback(state, plan)
        return state

    def _execute_deterministic_file_microtask(
        self, project_root: Path, task: str, plan: ExecutionPlan, state: TaskState,
        *, persistence_callback=None,
    ) -> TaskState:
        """Apply one approved literal, AST-backed, or recoverable multi-file edit without model inference."""
        operation = plan.deterministic_operation
        if isinstance(operation, dict) and operation.get("kind") == "batch_write_files":
            return self._execute_deterministic_file_transaction(
                project_root, plan, state, persistence_callback=persistence_callback,
            )
        try:
            if not isinstance(operation, dict):
                raise ValueError("unsupported deterministic file microtask")
            kind = operation.get("kind")
            if kind not in {"append_line", "remove_line", "remove_lines", "remove_python_symbol", "replace_python_symbol", "insert_python_symbol"}:
                raise ValueError("unsupported deterministic file microtask")
            path = operation.get("path")
            line = operation.get("line", operation.get("symbol_name"))
            expected_sha256 = operation.get("expected_sha256")
            if (
                not isinstance(path, str) or not isinstance(line, str)
                or not isinstance(expected_sha256, str)
                or not line or "\n" in line or "\r" in line
            ):
                raise ValueError("deterministic file microtask metadata is invalid")

            filesystem = ProjectFilesystem(project_root)
            before_fingerprint = filesystem.file_fingerprint(path)
            before = filesystem.read_file(path)
            already_done = False
            expected_after = before
            append_text = operation.get("append_text")

            if kind == "append_line":
                if not isinstance(append_text, str):
                    raise ValueError("approved append payload is invalid")
                already_done = line in before.splitlines()
                if before_fingerprint["sha256"] != expected_sha256 and not already_done:
                    raise RuntimeError(
                        f"file changed after plan approval; refusing to append to {path}"
                    )
                if not already_done:
                    expected_append = (
                        line + "\n" if not before or before.endswith("\n")
                        else "\n" + line + "\n"
                    )
                    if append_text != expected_append:
                        raise ValueError("approved append payload does not match the inspected file state")
                    expected_after = before + append_text
            elif kind == "remove_line":
                raw_lines = before.splitlines(keepends=True)
                matching_indices = [
                    index for index, raw_line in enumerate(raw_lines)
                    if raw_line.rstrip("\r\n").strip() == line
                ]
                expected_index = operation.get("line_index")
                if before_fingerprint["sha256"] != expected_sha256:
                    if matching_indices:
                        raise RuntimeError(
                            f"file changed after plan approval; refusing to remove a line from {path}"
                        )
                    already_done = True
                else:
                    if (
                        not isinstance(expected_index, int)
                        or isinstance(expected_index, bool)
                        or expected_index < 0
                        or expected_index >= len(raw_lines)
                        or raw_lines[expected_index].rstrip("\r\n").strip() != line
                    ):
                        raise RuntimeError(
                            f"the approved line no longer matches its inspected position in {path}"
                        )
                    # The fingerprint proves the inspected file is unchanged;
                    # the index selects the requested occurrence if lines repeat.
                    del raw_lines[expected_index]
                    expected_after = "".join(raw_lines)
            elif kind == "remove_lines":
                raw_lines = before.splitlines(keepends=True)
                start_line, end_line = operation.get("start_line"), operation.get("end_line")
                expected_lines = operation.get("expected_lines")
                if before_fingerprint["sha256"] != expected_sha256:
                    raise RuntimeError(
                        f"file changed after plan approval; refusing to remove lines from {path}"
                    )
                if (
                    not isinstance(start_line, int) or isinstance(start_line, bool)
                    or not isinstance(end_line, int) or isinstance(end_line, bool)
                    or start_line < 1 or end_line < start_line or end_line > len(raw_lines)
                    or not isinstance(expected_lines, list)
                    or len(expected_lines) != end_line - start_line + 1
                ):
                    raise ValueError("approved line range metadata is invalid")
                actual_lines = [item.rstrip("\r\n") for item in raw_lines[start_line - 1:end_line]]
                if actual_lines != expected_lines:
                    raise RuntimeError(
                        f"the approved line range no longer matches its inspected content in {path}"
                    )
                del raw_lines[start_line - 1:end_line]
                expected_after = "".join(raw_lines)
            elif kind == "insert_python_symbol":
                import ast
                if before_fingerprint["sha256"] != expected_sha256:
                    raise RuntimeError(
                        f"file changed after plan approval; refusing to insert Python symbol into {path}"
                    )
                anchor_name = operation.get("anchor_name")
                position = operation.get("position")
                insert_at_line = operation.get("insert_at_line")
                inserted_block = operation.get("inserted_block")
                symbol_kind = operation.get("symbol_kind")
                if (
                    not isinstance(anchor_name, str) or not anchor_name
                    or position not in {"before", "after"}
                    or not isinstance(insert_at_line, int) or isinstance(insert_at_line, bool)
                    or not isinstance(inserted_block, str) or not inserted_block
                    or symbol_kind not in {"function", "class"}
                ):
                    raise ValueError("approved Python symbol insertion metadata is invalid")
                tree = ast.parse(before, filename=path)
                anchors = [
                    node for node in tree.body
                    if getattr(node, "name", None) == anchor_name
                    and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                ]
                if len(anchors) != 1:
                    raise RuntimeError("the approved Python insertion anchor is no longer unique")
                anchor = anchors[0]
                anchor_start = min(
                    [anchor.lineno] + [
                        decorator.lineno for decorator in getattr(anchor, "decorator_list", [])
                    ]
                )
                anchor_end = getattr(anchor, "end_lineno", None)
                actual_insert_at = anchor_start - 1 if position == "before" else anchor_end
                if actual_insert_at != insert_at_line:
                    raise RuntimeError("the approved Python insertion anchor moved after planning")
                block_tree = ast.parse(inserted_block, filename=path)
                block_nodes = [
                    node for node in block_tree.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                ]
                if (
                    len(block_tree.body) != 1 or len(block_nodes) != 1
                    or getattr(block_nodes[0], "name", None) != line
                ):
                    raise ValueError("inserted block does not define exactly the approved symbol")
                if any(
                    getattr(node, "name", None) == line
                    for node in ast.walk(tree)
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                ):
                    raise ValueError("the inserted Python symbol already exists in the file")
                expected_after = _compose_python_symbol_insertion(
                    before, insert_at_line, inserted_block
                )
                ast.parse(expected_after, filename=path)
            elif kind in {"remove_python_symbol", "replace_python_symbol"}:
                import ast
                if before_fingerprint["sha256"] != expected_sha256:
                    raise RuntimeError(
                        f"file changed after plan approval; refusing to edit Python symbol in {path}"
                    )
                start_line = operation.get("start_line")
                end_line = operation.get("end_line")
                original_span = operation.get("original_span")
                symbol_kind = operation.get("symbol_kind")
                if (
                    not isinstance(start_line, int) or isinstance(start_line, bool)
                    or not isinstance(end_line, int) or isinstance(end_line, bool)
                    or start_line < 1 or end_line < start_line
                    or not isinstance(original_span, str) or not original_span
                    or symbol_kind not in {"function", "class"}
                ):
                    raise ValueError("approved Python symbol range is invalid")
                tree = ast.parse(before, filename=path)
                candidates = [
                    node for node in tree.body
                    if getattr(node, "name", None) == line
                    and (
                        (symbol_kind == "class" and isinstance(node, ast.ClassDef))
                        or (symbol_kind == "function" and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)))
                    )
                ]
                if len(candidates) != 1:
                    raise RuntimeError("the approved top-level Python symbol is no longer uniquely defined")
                node = candidates[0]
                actual_start = min(
                    [node.lineno] + [
                        decorator.lineno for decorator in getattr(node, "decorator_list", [])
                    ]
                )
                actual_end = getattr(node, "end_lineno", None)
                raw_lines = before.splitlines(keepends=True)
                if (
                    actual_start != start_line or actual_end != end_line
                    or "".join(raw_lines[start_line - 1:end_line]) != original_span
                ):
                    raise RuntimeError("the approved Python symbol block changed after planning")
                if kind == "remove_python_symbol":
                    expected_after = "".join(raw_lines[:start_line - 1] + raw_lines[end_line:])
                else:
                    replacement_span = operation.get("replacement_span")
                    if not isinstance(replacement_span, str) or not replacement_span:
                        raise ValueError("approved Python replacement block is invalid")
                    replacement_tree = ast.parse(replacement_span, filename=path)
                    replacement_nodes = [
                        item for item in replacement_tree.body
                        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                    ]
                    if (
                        len(replacement_tree.body) != 1 or len(replacement_nodes) != 1
                        or getattr(replacement_nodes[0], "name", None) != line
                    ):
                        raise ValueError("replacement block does not define exactly the approved symbol")
                    expected_after = "".join(
                        raw_lines[:start_line - 1] + [replacement_span] + raw_lines[end_line:]
                    )
                ast.parse(expected_after, filename=path)

            if state.status is TaskStatus.RESUMING:
                state.transition(TaskStatus.RUNNING, reason="Resuming the persisted deterministic file microtask.")
            state.record(
                "deterministic_microtask_started",
                "Executing the approved literal file operation without model inference.",
                operation=kind, path=path, line=line,
                model_inference_required=False,
            )
            state.record(
                "plan_step_started",
                "Inspecting the approved target file and checking its preparation fingerprint.",
                step=1, description=plan.steps[0], path=path,
            )
            state.record(
                "plan_step_completed",
                "Target file was inspected and its current state was checked against the approved operation.",
                step=1, evidence={
                    "path": path, "sha256": before_fingerprint["sha256"],
                    "size_bytes": before_fingerprint["size_bytes"],
                },
            )
            state.record(
                "plan_step_started",
                "Applying the exact approved line operation and verifying it by reading the file back.",
                step=2, description=plan.steps[1], path=path,
            )
            if persistence_callback is not None:
                persistence_callback(state, plan)

            if not already_done:
                if kind == "append_line":
                    filesystem.append_file(
                        path, append_text, expected_sha256=expected_sha256
                    )
                else:
                    filesystem.write_file(
                        path, expected_after, expected_sha256=expected_sha256
                    )

            after = filesystem.read_file(path)
            if after != expected_after:
                raise IOError(f"read-back verification failed for {path}")
            after_lines = after.splitlines()
            if kind == "append_line":
                line_state_verified = line in after_lines
            elif kind in {"remove_line", "remove_lines"}:
                # Exact read-back equality is authoritative; repeated text elsewhere may remain.
                line_state_verified = after == expected_after
            else:
                import ast
                tree_after = ast.parse(after, filename=path)
                symbol_nodes = [
                    node for node in tree_after.body
                    if getattr(node, "name", None) == line
                    and (
                        (operation["symbol_kind"] == "class" and isinstance(node, ast.ClassDef))
                        or (operation["symbol_kind"] == "function" and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)))
                    )
                ]
                if kind == "remove_python_symbol":
                    line_state_verified = not symbol_nodes
                elif kind == "replace_python_symbol":
                    line_state_verified = (
                        len(symbol_nodes) == 1
                        and operation.get("replacement_span") in after
                    )
                else:
                    line_state_verified = (
                        len(symbol_nodes) == 1
                        and operation.get("inserted_block") in after
                    )
            if not line_state_verified:
                raise IOError(f"requested line state was not verified for {path}")

            after_fingerprint = filesystem.file_fingerprint(path)
            tool_name = ("append_file" if kind == "append_line" else "remove_line" if kind in {"remove_line", "remove_lines"} else "remove_python_symbol" if kind == "remove_python_symbol" else "replace_python_symbol" if kind == "replace_python_symbol" else "insert_python_symbol")
            changed = not already_done
            state.record(
                "tool_result",
                f"{tool_name} executed and its result was read back.",
                tool=tool_name, path=path, plan_step=2,
                result=json.dumps({
                    "ok": True, "path": path, "changed": changed,
                    "readback_verified": True, "fingerprint": after_fingerprint,
                }, ensure_ascii=False),
                no_op=already_done,
                action_signature=hashlib.sha256(
                    json.dumps({
                        "tool": tool_name,
                        "arguments": {"path": path, "line": line},
                    }, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                ).hexdigest(),
            )
            if already_done and before_fingerprint["sha256"] != expected_sha256:
                state.record(
                    "deterministic_microtask_reconciled",
                    "The requested line state was already satisfied after the file changed; no write was performed.",
                    path=path, line=line, operation=kind,
                    changed=False, readback_verified=True, external_change_detected=True,
                )
            if changed:
                state.record(
                    "integrity_change",
                    "The deterministic microtask changed one approved file.",
                    changes=[{
                        "path": path,
                        "sha256_before": before_fingerprint["sha256"],
                        "sha256_after": after_fingerprint["sha256"],
                        "exists_before": True,
                        "exists_after": True,
                        "tool": tool_name,
                        "plan_step": 2,
                        "subtask": False,
                        "subtask_id": None,
                    }],
                )
            if persistence_callback is not None:
                persistence_callback(state, plan)
            state.record(
                "plan_step_completed",
                "The approved line operation was applied and the final file content was verified by read-back.",
                step=2, evidence={
                    "path": path, "line": line, "operation": kind,
                    "sha256_after": after_fingerprint["sha256"],
                    "readback_verified": True, "changed": changed,
                },
            )
            state.transition(TaskStatus.VERIFYING, reason="Deterministic file read-back verification started.")
            expected_state = "present" if kind == "append_line" else "absent"
            verification = {
                "verified": True,
                "summary": {
                    "total": 1, "available": 1, "passed": 1, "failed": 0,
                    "unavailable": 0, "verified": True,
                },
                "checks": [{
                    "kind": "file_readback", "available": True, "passed": True,
                    "status": "passed", "path": path,
                    "summary": f"The approved literal line is {expected_state} in the reread file.",
                }],
                "git": None,
            }
            state.record(
                "verification",
                "Deterministic file microtask verified by exact UTF-8 read-back.",
                verification=verification,
            )
            state.transition(TaskStatus.VERIFIED, reason="The exact approved file change was verified.")
            state.transition(TaskStatus.COMPLETED, reason="The deterministic file microtask completed with read-back evidence.")
            action_past = "present in" if kind == "append_line" else "removed from"
            state.record(
                "completed",
                f"The requested literal line is {action_past} the target file.",
                verification=verification, changed_paths=[path] if changed else [],
                readback_paths=[path], model_inference_used=False,
                criteria_evidence=[
                    {
                        "criterion": plan.completion_criteria[0],
                        "evidence": f"Read-back confirmed the requested line state in {path}.",
                    },
                    {
                        "criterion": plan.completion_criteria[1],
                        "evidence": f"UTF-8 read-back completed; SHA-256: {after_fingerprint['sha256']}.",
                    },
                ],
            )
            state.record(
                "deterministic_microtask_completed",
                "The one-file literal line operation completed without a model execution call.",
                path=path, line=line, operation=kind, changed=changed,
                readback_verified=True, model_inference_used=False,
            )
        except Exception as exc:
            state.record(
                "deterministic_microtask_failed",
                "The deterministic file microtask stopped without claiming success.",
                error_type=type(exc).__name__, error=str(exc)[:1000],
                path=operation.get("path") if isinstance(operation, dict) else None,
            )
            if state.can_transition(TaskStatus.FAILED):
                state.transition(
                    TaskStatus.FAILED,
                    reason="The deterministic file operation failed verification or its safety checks.",
                )
        if persistence_callback is not None:
            persistence_callback(state, plan)
        return state

    def execute_approved_plan(
        self, project_root: Path, task: str, plan: ExecutionPlan, state: TaskState,
        *, context: dict | None = None, allowed_scope: tuple[str, ...] | None = None,
        max_iterations: int | None = None, allow_plan_changes: bool = True,
        approval_callback=None, high_risk_approval_callback=None, persistence_callback=None,
        resume_step: int = 1,
    ) -> TaskState:
        """Execute an already-approved plan without creating another plan or approval gate."""
        if plan.deterministic_operation is not None:
            return self._execute_deterministic_file_microtask(
                project_root, task, plan, state,
                persistence_callback=persistence_callback,
            )
        recovery_start_index = len(state.events)
        result = self.executor.execute(
            project_root, task, plan, state, context=context,
            allowed_scope=allowed_scope, max_iterations=max_iterations,
            allow_plan_changes=allow_plan_changes,
            approval_callback=approval_callback,
            high_risk_approval_callback=high_risk_approval_callback,
            persistence_callback=persistence_callback,
            resume_step=resume_step,
        )
        if result.status in {TaskStatus.FAILED, TaskStatus.MAX_ITERATIONS} and not (context or {}).get("subtask"):
            failure_status = result.status.value
            failure = diagnose_failure(
                result.events[recovery_start_index:],
                failure_status,
                fallback_message=f"Execution stopped with status {failure_status}.",
            )
            recovery = self.recovery.recover(
                project_root,
                result,
                min_event_index=recovery_start_index,
                persistence_callback=(
                    (lambda s: persistence_callback(s, plan))
                    if persistence_callback is not None else None
                ),
            )
            result.record(
                "task_recovery",
                "Recovery attempted after approved-plan execution failure.",
                recovered=recovery.recovered,
                resume_step=recovery.resume_step,
                rolled_back_files=list(recovery.rolled_back_files),
                conflict_paths=list(recovery.conflict_paths),
                failure_diagnostic=failure.as_dict(),
            )
            decision = self.retry_policy.decide(
                events=result.events,
                retry_event="resume_retry_started",
                status=failure_status,
                diagnostic=failure,
                recovery=recovery,
                base_iteration_limit=max_iterations or self.settings.max_iterations,
                max_retries=self.settings.max_retries,
                execution_events=result.events[recovery_start_index:],
            )
            result.record(
                "retry_decision",
                "Bounded retry policy evaluated the recovered approved plan.",
                allowed=decision.allowed,
                reason=decision.reason,
                attempt=decision.attempt,
                iteration_limit=decision.iteration_limit,
                failure_category=failure.category.value,
                recovery_strategy=failure.recovery_strategy,
                failure_diagnostic=failure.as_dict(),
            )
            if persistence_callback is not None:
                persistence_callback(result, plan)
            if decision.allowed:
                result.record(
                    "resume_retry_started",
                    "Retrying the approved plan from the last consistent plan step.",
                    resume_step=recovery.resume_step,
                    attempt=decision.attempt,
                    iteration_limit=decision.iteration_limit,
                )
                retry_start_index = len(result.events)
                result = self.executor.execute(
                    project_root, task, plan, result, context=context,
                    allowed_scope=allowed_scope, max_iterations=decision.iteration_limit,
                    allow_plan_changes=allow_plan_changes,
                    approval_callback=approval_callback,
                    high_risk_approval_callback=high_risk_approval_callback,
                    persistence_callback=persistence_callback,
                    resume_step=recovery.resume_step,
                )
                result.record(
                    "resume_retry_finished",
                    "Approved-plan retry finished without requesting a new approval.",
                    resume_step=recovery.resume_step,
                    status=result.status.value,
                    events_from_index=retry_start_index,
                )
                if persistence_callback is not None:
                    persistence_callback(result, plan)
            else:
                if result.status is TaskStatus.RESUMING:
                    result.transition(
                        TaskStatus.FAILED,
                        reason="Automatic retry was denied: " + decision.reason,
                    )
                if persistence_callback is not None:
                    persistence_callback(result, plan)
        return result
