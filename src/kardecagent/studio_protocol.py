from __future__ import annotations

import hashlib
import json
import queue
import os
import re
import shutil
import sys
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from . import cancellation, checkpoints, insights
from .cancellation import TaskCancelled, cancellable
from .agent.loop import AgentLoop
from .agent.cognitive.intent_router import classify_intent, conversational_reply
from .agent.diagnostics import diagnose_failure
from .agent.memory_catalog import AgentMemoryCatalog
from .agent.plan import ExecutionPlan
from .agent.skills import SkillCatalog, SkillError, SkillManifest
from .agent.skill_marketplace import (
    SkillMarketplaceError,
    install_github_skill,
    preview_github_skill,
)
from .agent.skill_learning import SkillLearningEngine
from .agent.state import AgentEvent
from .agent.persistence import PersistenceError, TaskStore, task_id
from .studio.language import python_semantic_request
from .studio.code_actions import python_code_actions
from .studio.refactor import RenamePreviewManager
from .tools.workspace import preview_file_change_restore, restore_file_change


MAX_MESSAGE_BYTES = 64 * 1024
MAX_SEMANTIC_MESSAGE_BYTES = 6_200_000
MAX_EVENT_BYTES = 256 * 1024
MAX_INSTRUCTION_LENGTH = 8000
MAX_SEEN_COMMAND_IDS = 1000
RUNTIME_HEARTBEAT_INTERVAL_SECONDS = 5.0
_WRITE_LOCK = threading.Lock()


class StudioProtocolError(ValueError):
    pass


_PT_MONTHS = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)


def _local_date_context() -> dict[str, str]:
    now = datetime.now().astimezone()
    return {
        "iso_datetime": now.isoformat(timespec="seconds"),
        "date_pt_br": f"{now.day:02d} de {_PT_MONTHS[now.month - 1]} de {now.year}",
        "timezone": now.tzname() or "fuso horário local",
    }


def _repair_mojibake(value: str) -> str:
    """Repair repeated UTF-8/Windows-1252 decoding errors, including mixed text."""
    markers = ("Ã", "Â", "â€", "ðŸ", "Æ’", "â‚¬")
    proper_accents = set("áàãéêíóôõúüçÁÀÉÊÍÓÔÕÚÜÇ")
    
    def repair_fragment(fragment: str) -> str:
        current = fragment
        for _ in range(6):
            score = sum(current.count(marker) for marker in markers)
            if not score:
                break
            try:
                candidate = current.encode("cp1252").decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                fragments: list[str] = []
                pending: list[str] = []
                for char in current:
                    if char in proper_accents:
                        if pending:
                            fragments.append(repair_fragment("".join(pending)))
                            pending = []
                        fragments.append(char)
                    else:
                        pending.append(char)
                if pending:
                    fragments.append(repair_fragment("".join(pending)))
                return "".join(fragments)
            if sum(candidate.count(marker) for marker in markers) >= score:
                break
            current = candidate
        return current

    # Preserve correctly decoded Portuguese accents as boundaries so one
    # already-correct character cannot block repair of adjacent corrupted text.
    pieces: list[str] = []
    fragment = []
    for char in value:
        if char in proper_accents:
            if fragment:
                pieces.append(repair_fragment("".join(fragment)))
                fragment = []
            pieces.append(char)
        else:
            fragment.append(char)
    if fragment:
        pieces.append(repair_fragment("".join(fragment)))
    return "".join(pieces)


def _is_date_question(message: str) -> bool:
    normalized = " ".join(message.casefold().split())
    return bool(re.search(r"\b(?:que dia [eé] hoje|qual [eé] a data de hoje|data de hoje|dia de hoje|que data [eé] hoje)\b", normalized))

def _is_simple_greeting(message: str) -> bool:
    """Recognize standalone greetings that should not depend on model inference."""
    normalized = " ".join(message.casefold().strip().split())
    return bool(re.fullmatch(
        r"(?:oi|olá|ola|e aí|eai|bom dia|boa tarde|boa noite|tudo bem)[!?.]*",
        normalized,
    ))


def _bounded_chat_history(
    history: list,
    *,
    max_messages: int = 8,
    max_total_chars: int = 700,
    max_message_chars: int = 350,
) -> list[dict[str, str]]:
    """Keep only recent, valid turns within a strict character budget."""
    if not isinstance(history, list):
        return []
    selected: list[dict[str, str]] = []
    remaining = max_total_chars
    for item in reversed(history):
        if len(selected) >= max_messages or remaining <= 0:
            break
        if not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}:
            continue
        content = item.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        bounded = content[:max_message_chars]
        bounded = bounded[:remaining]
        if not bounded.strip():
            continue
        selected.append({"role": item["role"], "content": bounded})
        remaining -= len(bounded)
    selected.reverse()
    return selected


def _is_explicit_file_mutation_request(message: str) -> bool:
    """Route explicit file-edit commands to the approval-gated task pipeline."""
    if not isinstance(message, str) or not message.strip():
        return False
    normalized = message.casefold()
    if re.search(r"^\s*(?:como|por que|porque|qual|o que|me explique|explique|me diga|quero saber)\b", normalized):
        return False
    action = re.search(
        r"\b(?:implemente|implementar|implementa|implement|coloque|colocar|adicione|adicionar|insira|inserir|modifique|modificar|"
        r"altere|alterar|edite|editar|substitua|substituir|escreva|escrever|"
        r"crie|criar|remova|remover|apague|apagar|append|write|modify|update|replace|create|delete)\b",
        normalized,
    )
    file_reference = re.search(
        r"(?<![\w])(?:[\w.-]+[\\/])*[\w.-]+\.[a-z0-9_-]{1,10}(?![\w])",
        message,
        re.IGNORECASE,
    )
    return bool(action and file_reference)


def _task_confirmation_reply(message: str, outcomes: list[dict]) -> str | None:
    """Answer completion checks from task execution evidence, never from chat prose."""
    normalized = " ".join(message.casefold().split())
    is_confirmation = bool(
        re.search(r"(?:\bent[aã]o\s+)?\bconseguiu\s*[?!.,]*$", normalized)
        or re.search(
            r"\b(?:foi feito|foi conclu[ií]do|deu certo|terminou|"
            r"alterou|modificou|salvou|gravou|colocou)\b",
            normalized,
        )
    )
    if not is_confirmation:
        return None
    if not outcomes:
        return (
            "Não consigo confirmar a conclusão apenas pelo texto da conversa. "
            "Só considero uma edição concluída quando a tarefa termina com sucesso "
            "e o arquivo alterado é relido para comprovar o conteúdo gravado."
        )

    latest = outcomes[-1]
    status = str(latest.get("status", "unknown"))
    title = str(latest.get("instruction", "A última tarefa"))[:180]
    changed_paths = sorted(set(latest.get("changed_paths", [])))
    readback_paths = set(latest.get("readback_paths", []))
    verified_paths = [path for path in changed_paths if path in readback_paths]

    if status != "completed":
        changed_note = (
            " O journal registra alterações em: " + ", ".join(changed_paths[:8]) + "."
            if changed_paths else
            " Não há alteração de arquivo confirmada no journal."
        )
        return (
            f"Não. A última tarefa ({title}) terminou com status '{status}', "
            "portanto não foi concluída com sucesso e não posso afirmar que a edição foi aplicada."
            + changed_note
        )
    if verified_paths:
        return (
            "Sim. A tarefa terminou com sucesso e o journal registra alteração seguida de leitura "
            "de verificação para: " + ", ".join(verified_paths[:8]) + "."
        )
    if changed_paths:
        return (
            "A tarefa terminou com status 'completed', mas não encontrei leitura posterior "
            "comprovando o conteúdo dos arquivos alterados: " + ", ".join(changed_paths[:8]) +
            ". Portanto, não vou afirmar que a edição foi verificada."
        )
    return (
        "A última tarefa terminou com status 'completed', mas o journal não registra alteração "
        "de arquivo. Posso confirmar a conclusão da tarefa, não uma edição de arquivo."
    )


def _task_outcome_from_state(instruction: str, state) -> dict:
    changed_paths: set[str] = set()
    last_change_sequence: dict[str, int] = {}
    readback_paths: set[str] = set()
    for event in getattr(state, "events", []):
        sequence = getattr(event, "sequence", 0)
        if event.event_type == "file_change":
            for item in event.data.get("files", []):
                path = item.get("path") if isinstance(item, dict) else None
                if isinstance(path, str) and path.strip():
                    normalized_path = path.replace("\\", "/")
                    changed_paths.add(normalized_path)
                    last_change_sequence[normalized_path] = sequence
        elif event.event_type == "tool_result" and event.data.get("tool") == "read_file":
            path = event.data.get("path")
            if isinstance(path, str) and path.strip():
                normalized_path = path.replace("\\", "/")
                if normalized_path in last_change_sequence and sequence > last_change_sequence[normalized_path]:
                    readback_paths.add(normalized_path)
    return {
        "instruction": instruction[:180],
        "status": getattr(getattr(state, "status", None), "value", "unknown"),
        "changed_paths": sorted(changed_paths),
        "readback_paths": sorted(readback_paths),
    }

def _requires_workspace_context(message: str) -> bool:
    """Only inspect and attach the project when the user asks about workspace data."""
    normalized = " ".join(message.casefold().split())
    file_reference = re.search(
        r"(?<![\w])(?:[\w.-]+[\\/])*[\w.-]+\.[a-z0-9_-]{1,10}",
        normalized,
    )
    workspace_intent = re.search(
        r"\b(?:arquivo|arquivos|ficheiro|ficheiros|projeto|workspace|pasta|diret[oó]rio|"
        r"c[oó]digo|implementa[cç][aã]o|fun[cç][aã]o|classe|m[oó]dulo|script|"
        r"estrutura|reposit[oó]rio|editor|aba aberta|conte[uú]do|ler|leia|abrir|"
        r"modificar|alterar|editar|substituir|criar|apagar|excluir|renomear|"
        r"corrigir|depurar|debugar|compilar|testar)\b",
        normalized,
    )
    return bool(file_reference or workspace_intent)


def _project_inventory_reply(project_files: list[str], inspected: list[dict]) -> str:
    if not project_files:
        return "A pasta do workspace está acessível, mas não encontrei arquivos nela."
    top_dirs = sorted({path.split("/", 1)[0] for path in project_files if "/" in path})
    root_files = [path for path in project_files if "/" not in path]
    extensions: dict[str, int] = {}
    for path in project_files:
        suffix = Path(path).suffix.lower() or "(sem extensão)"
        extensions[suffix] = extensions.get(suffix, 0) + 1
    common = sorted(extensions.items(), key=lambda item: (-item[1], item[0]))[:8]
    lines = [f"Consegui acessar o workspace. Encontrei {len(project_files)} arquivos na listagem do projeto."]
    if top_dirs:
        lines.append("Pastas principais: " + ", ".join(top_dirs[:20]) + ".")
    if root_files:
        lines.append("Arquivos na raiz: " + ", ".join(root_files[:20]) + ".")
    if common:
        lines.append("Tipos de arquivo mais comuns: " + ", ".join(f"{ext}: {count}" for ext, count in common) + ".")
    readme = next((item for item in inspected if item.get("path", "").lower() == "readme.md" and isinstance(item.get("content"), str)), None)
    if readme:
        excerpt = " ".join(readme["content"].split())[:900]
        if excerpt:
            lines.append("Resumo do README: " + excerpt)
    lines.append("Esse inventário foi obtido diretamente da pasta aberta no Studio.")
    return "\n".join(lines)


def _write(message: dict) -> None:
    encoded = json.dumps(message, ensure_ascii=True, separators=(",", ":"), default=str)
    if len(encoded.encode("utf-8")) > MAX_EVENT_BYTES:
        bounded = dict(message)
        payload = bounded.get("payload")
        if isinstance(payload, dict):
            payload = dict(payload)
            if "data" in payload:
                payload["data"] = {"truncated": True}
            for key in ("message", "summary", "result_summary"):
                if isinstance(payload.get(key), str):
                    payload[key] = payload[key][:4000]
            if isinstance(payload.get("skills"), list):
                payload["skills"] = [
                    {
                        "id": item.get("id", ""),
                        "name": item.get("name", "")[:120],
                        "description": item.get("description", "")[:180],
                        "version": item.get("version", "")[:40],
                        "tags": item.get("tags", [])[:8],
                        "dependencies": item.get("dependencies", [])[:8],
                        "requires_approval": True,
                    }
                    for item in payload["skills"] if isinstance(item, dict)
                ]
            bounded["payload"] = payload
        if isinstance(bounded.get("message"), str):
            bounded["message"] = bounded["message"][:4000]
        encoded = json.dumps(bounded, ensure_ascii=True, separators=(",", ":"), default=str)
    # Heartbeats are emitted from a daemon thread while the main thread may be
    # blocked in an LLM request. Serialize writes so JSONL frames never interleave.
    with _WRITE_LOCK:
        sys.stdout.write(encoded + "\n")
        sys.stdout.flush()


class _Inbox:
    """Read commands on their own thread so a cancel arrives while a task runs."""

    def __init__(self, stream) -> None:
        self.stream = stream
        self.items: queue.Queue = queue.Queue()
        self.closed: BaseException | None = None
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        while True:
            try:
                message = _parse_message(self.stream)
            except StudioProtocolError as exc:
                self.items.put(exc)
                continue
            except BaseException as exc:  # EOF or a broken pipe ends the session
                cancellation.request_cancel()
                self.items.put(exc)
                return
            if isinstance(message, dict) and message.get("type") == "task.cancel":
                if cancellation.request_cancel():
                    self.items.put(TaskCancelled())  # wakes a pending approval
                continue
            self.items.put(message)

    def read(self) -> dict:
        while True:
            if self.closed is not None:
                raise self.closed
            item = self.items.get()
            if isinstance(item, TaskCancelled):
                if cancellation.requested():
                    raise item
                continue  # left over from a task that already ended
            if isinstance(item, StudioProtocolError):
                raise item
            if isinstance(item, BaseException):
                self.closed = item
                raise item
            return item


_inbox: _Inbox | None = None


def _read_message() -> dict:
    global _inbox
    if _inbox is None or _inbox.stream is not sys.stdin:
        _inbox = _Inbox(sys.stdin)
    return _inbox.read()


def _detach_command_pipe() -> None:
    """Keep the protocol pipe private: subprocesses get an empty stdin instead."""
    try:
        private = os.fdopen(os.dup(0), "r", encoding=sys.stdin.encoding, errors=sys.stdin.errors)
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.close(null)
        _repoint_windows_stdin()
    except (OSError, ValueError, AttributeError):
        return
    sys.stdin = private


def _repoint_windows_stdin() -> None:
    """dup2 closes the old handle but Windows may still point at it (WinError 6)."""
    if os.name != "nt":
        return
    import ctypes
    import msvcrt

    std_input_handle = -10
    ctypes.windll.kernel32.SetStdHandle(std_input_handle, ctypes.c_void_p(msvcrt.get_osfhandle(0)))


def _checkpoint_command(root: Path, message: dict) -> dict:
    try:
        text = ""
        if message.get("type") == "checkpoint.restore":
            identifier = (message.get("payload") or {}).get("id")
            files = checkpoints.restore(root, identifier if isinstance(identifier, str) else "")
            text = "Restaurado: " + ", ".join(files[:8])
        return {"points": checkpoints.available(root), "message": text}
    except (OSError, checkpoints.CheckpointError) as exc:
        return {"message": str(exc)[:500]}


def _cancelled_event(identifier: str, execution_id: str) -> dict:
    message = "Tarefa cancelada por você. Alterações já feitas continuam nos arquivos."
    return {
        "type": "task.failed", "schema_version": 1,
        "event_id": f"{identifier}:{execution_id}:terminal",
        "execution_id": execution_id, "task_id": identifier,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "payload": {"result_summary": message, "message": message, "recoverable": False, "cancelled": True},
    }


def _parse_message(stream) -> dict:
    line = stream.readline(MAX_SEMANTIC_MESSAGE_BYTES + 1)
    if not line:
        raise EOFError("Studio disconnected while waiting for a command or approval.")
    encoded_size = len(line.encode("utf-8"))
    if encoded_size > MAX_SEMANTIC_MESSAGE_BYTES:
        while line and not line.endswith("\n"):
            line = stream.readline(MAX_SEMANTIC_MESSAGE_BYTES + 1)
        raise StudioProtocolError("Command exceeds the bounded 6 MiB protocol limit.")
    try:
        message = json.loads(line)
    except json.JSONDecodeError as exc:
        if encoded_size > MAX_MESSAGE_BYTES:
            raise StudioProtocolError("Command exceeds the 64 KiB protocol limit.") from exc
        raise StudioProtocolError("Command must be a valid JSON object.") from exc
    if not isinstance(message, dict):
        raise StudioProtocolError("Command must be a JSON object.")
    limit = MAX_SEMANTIC_MESSAGE_BYTES if message.get("type") in {"editor.semantic", "editor.rename.preview", "editor.code_actions", "files.restore.preview"} else (2 * 1024 * 1024 + 64 * 1024 if message.get("type") == "cognitive.registry.save" else (256 * 1024 if message.get("type") == "skills.save" else MAX_MESSAGE_BYTES))
    if encoded_size > limit:
        raise StudioProtocolError("Command exceeds the 64 KiB protocol limit.")
    return message



def _approval(
    task_identifier: str,
    execution_identifier: str,
    plan: ExecutionPlan,
    *,
    kind: str,
) -> bool:
    approval_identifier = str(uuid.uuid4())
    risk = "high" if plan.security_level == "high_risk" else (
        "medium" if plan.security_level == "sensitive" else "low"
    )
    _write({
        "type": "approval.requested",
        "schema_version": 1,
        "event_id": f"{task_identifier}:{execution_identifier}:approval:{uuid.uuid4()}",
        "execution_id": execution_identifier,
        "task_id": task_identifier,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "payload": {
            "approval_id": approval_identifier,
            "kind": kind,
            "summary": plan.format_for_review(),
            "risk": risk,
        },
    })

    while True:
        try:
            message = _read_message()
        except StudioProtocolError as exc:
            _write({"type": "command.rejected", "schema_version": 1, "reason": str(exc)})
            continue
        if message.get("schema_version") != 1 or message.get("type") != "approval.respond":
            _write({
                "type": "command.rejected",
                "schema_version": 1,
                "command_id": message.get("command_id"),
                "reason": "Only the matching approval response is accepted while approval is pending.",
            })
            continue
        command_identifier = message.get("command_id")
        if not isinstance(command_identifier, str) or not command_identifier.strip():
            _write({"type": "command.rejected", "schema_version": 1, "reason": "command_id is required."})
            continue
        payload = message.get("payload")
        payload = payload if isinstance(payload, dict) else {}
        if payload.get("approval_id") != approval_identifier:
            _write({
                "type": "command.rejected",
                "schema_version": 1,
                "command_id": command_identifier,
                "reason": "Approval identifier does not match the pending request.",
            })
            continue
        decision = payload.get("decision")
        if decision not in {"approve", "reject"}:
            _write({
                "type": "command.rejected",
                "schema_version": 1,
                "command_id": command_identifier,
                "reason": "Decision must be approve or reject.",
            })
            continue
        _write({
            "type": "command.accepted",
            "schema_version": 1,
            "command_id": command_identifier,
            "accepted": True,
        })
        return decision == "approve"



def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".skills-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try: os.unlink(temporary)
        except OSError: pass
        raise


def _atomic_text(path: Path, value: str) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=".skill-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try: os.unlink(temporary)
        except OSError: pass
        raise


def _skill_fingerprint(catalog: SkillCatalog, skill_id: str) -> str:
    manifests = {item.id for item in catalog.discover()}
    if skill_id not in manifests:
        raise SkillError(f"unknown skill: {skill_id}")
    directory = catalog.directory_for(skill_id)
    manifest_path = catalog._safe_file(directory, catalog.MANIFEST, catalog.MAX_MANIFEST_BYTES)
    instructions_path = catalog._safe_file(directory, catalog.INSTRUCTIONS, catalog.MAX_INSTRUCTIONS_BYTES)
    digest = hashlib.sha256()
    digest.update(manifest_path.read_bytes())
    digest.update(b"\0")
    digest.update(instructions_path.read_bytes())
    return digest.hexdigest()


def _builtin_skill_ids(catalog: SkillCatalog) -> set[str]:
    if os.getenv("KARDECAGENT_AUTO_BUILTIN_SKILLS", "1").strip().lower() in {"0", "false", "no"}:
        return set()
    return {item.id for item in catalog.discover() if item.source == "builtin"}


def _valid_skill_approvals(catalog: SkillCatalog, approvals: dict[str, str]) -> list[str]:
    manifests = {item.id: item for item in catalog.discover()}
    cache: dict[str, bool] = {}

    def is_valid(skill_id: str, visiting: set[str] | None = None) -> bool:
        if skill_id in cache:
            return cache[skill_id]
        visiting = set() if visiting is None else visiting
        if skill_id in visiting or skill_id not in manifests or skill_id not in approvals:
            return False
        visiting.add(skill_id)
        try:
            valid = _skill_fingerprint(catalog, skill_id) == approvals[skill_id]
            if valid:
                valid = all(is_valid(dependency, visiting) for dependency in manifests[skill_id].dependencies)
        except (OSError, SkillError):
            valid = False
        visiting.remove(skill_id)
        cache[skill_id] = valid
        return valid

    return sorted(skill_id for skill_id in approvals if is_valid(skill_id))


def _skill_approval_valid(root: Path, approvals: dict[str, str], skill_ids: list[str]) -> bool:
    try:
        catalog = SkillCatalog(root)
        trusted = _builtin_skill_ids(catalog)
        return all(
            skill_id in trusted or approvals.get(skill_id) == _skill_fingerprint(catalog, skill_id)
            for skill_id in skill_ids
        )
    except (OSError, SkillError):
        return False


def _cognitive_registry_command(root: Path, message: dict) -> dict:
    """Read or replace declarative cognitive profiles for the active project only."""
    from .agent.cognitive.registry_store import (
        CognitiveRegistrySnapshot,
        CognitiveRegistryStore,
    )

    command = message.get("type")
    payload = message.get("payload")
    if not isinstance(payload, dict):
        raise StudioProtocolError("payload must be an object.")
    requested_root = payload.get("project_root")
    try:
        matches = (
            isinstance(requested_root, str)
            and os.path.normcase(str(Path(requested_root).expanduser().resolve(strict=True)))
            == os.path.normcase(str(root.resolve(strict=True)))
        )
    except (OSError, RuntimeError):
        matches = False
    if not matches:
        raise StudioProtocolError("project_root does not match the active runtime workspace.")

    store = CognitiveRegistryStore(root)
    if command == "cognitive.registry.get":
        snapshot = store.load()
    elif command == "cognitive.registry.save":
        snapshot = CognitiveRegistrySnapshot.from_dict(payload.get("snapshot"))
        store.save(snapshot)
        snapshot = store.load()
    else:
        raise StudioProtocolError("Unknown cognitive registry command.")
    return {"snapshot": snapshot.as_dict(), "project_path": str(root)}


def _skill_command(root: Path, message: dict, approved_skill_fingerprints: dict[str, str]) -> dict:
    command = message.get("type")
    payload = message.get("payload")
    payload = payload if isinstance(payload, dict) else {}
    if (root / ".kardecagent").is_symlink():
        raise SkillError("A pasta .kardecagent não pode ser um link simbólico.")
    catalog = SkillCatalog(root)
    if command == "skills.list":
        return {"skills": catalog.list_available(), "approved_ids": _valid_skill_approvals(catalog, approved_skill_fingerprints)}
    if command == "skills.learning.report":
        return {"learning_report": SkillLearningEngine(root).analyze()}
    if command == "skills.import.preview":
        source_url = payload.get("source_url")
        if not isinstance(source_url, str):
            raise SkillMarketplaceError("source_url é obrigatório.")
        preview = preview_github_skill(root, source_url)
        return {"preview": preview.as_dict()}
    if command == "skills.import.install":
        source_url = payload.get("source_url")
        expected_fingerprint = payload.get("fingerprint")
        approved = payload.get("approved")
        replace_existing = payload.get("replace_existing", False)
        if not isinstance(source_url, str) or not isinstance(expected_fingerprint, str):
            raise SkillMarketplaceError("Origem e fingerprint da prévia são obrigatórios.")
        if not isinstance(replace_existing, bool):
            raise SkillMarketplaceError("replace_existing deve ser booleano.")
        result = install_github_skill(
            root, source_url, expected_fingerprint=expected_fingerprint,
            approved=approved, replace_existing=replace_existing,
        )
        approved_skill_fingerprints.pop(result["installed_id"], None)
        return {
            "skills": catalog.list_available(),
            "approved_ids": _valid_skill_approvals(catalog, approved_skill_fingerprints),
            **result,
        }
    if command == "skills.body":
        skill_id = payload.get("id")
        if not isinstance(skill_id, str):
            raise SkillError("Skill inválida.")
        manifests = {item.id for item in catalog.discover()}
        if skill_id not in manifests:
            raise SkillError("Skill não encontrada.")
        path = catalog._safe_file(catalog.directory_for(skill_id), catalog.INSTRUCTIONS, catalog.MAX_INSTRUCTIONS_BYTES)
        return {"skill_id": skill_id, "instructions": path.read_text(encoding="utf-8")}
    if command == "skills.save":
        skill_id = payload.get("id")
        manifest = {
            "id": skill_id, "name": payload.get("name"),
            "description": payload.get("description", ""),
            "version": payload.get("version", "1.0.0"),
            "tags": payload.get("tags", []),
            "dependencies": payload.get("dependencies", []),
        }
        parsed = SkillManifest.from_dict(manifest, directory_name=skill_id if isinstance(skill_id, str) else "")
        instructions = payload.get("instructions")
        if not isinstance(instructions, str) or not instructions.strip() or len(instructions.encode("utf-8")) > SkillCatalog.MAX_INSTRUCTIONS_BYTES:
            raise SkillError("SKILL.md deve conter texto de até 64 KiB.")
        if any(ord(character) < 32 and character not in "\n\r\t" for character in instructions):
            raise SkillError("SKILL.md contém caracteres de controle não permitidos.")
        existing = {item.id: item for item in catalog.discover()}
        if parsed.id in existing and existing[parsed.id].source == "builtin":
            raise SkillError("Skills nativas são somente leitura e não podem ser substituídas.")
        candidate = dict(existing)
        candidate[parsed.id] = parsed
        missing = set(parsed.dependencies) - set(candidate)
        if missing:
            raise SkillError("Dependências não encontradas: " + ", ".join(sorted(missing)))
        SkillCatalog._validate_dependency_graph(candidate)
        if catalog.root.is_symlink():
            raise SkillError("A raiz do catálogo não pode ser um link simbólico.")
        catalog.root.mkdir(parents=True, exist_ok=True)
        directory = catalog.root / parsed.id
        if directory.is_symlink():
            raise SkillError("O pacote da Skill não pode ser um link simbólico.")
        directory.mkdir(parents=True, exist_ok=True)
        if (directory / SkillCatalog.INSTRUCTIONS).is_symlink() or (directory / SkillCatalog.MANIFEST).is_symlink():
            raise SkillError("Arquivos de uma Skill não podem ser links simbólicos.")
        _atomic_text(directory / SkillCatalog.INSTRUCTIONS, instructions)
        _atomic_json(directory / SkillCatalog.MANIFEST, manifest)
        # Editing any approved skill invalidates its previous consent.
        approved_skill_fingerprints.pop(parsed.id, None)
        return {"skills": catalog.list_available(), "approved_ids": _valid_skill_approvals(catalog, approved_skill_fingerprints), "saved_id": parsed.id}
    if command == "skills.delete":
        skill_id = payload.get("id")
        manifests = {item.id: item for item in catalog.discover()}
        if not isinstance(skill_id, str) or skill_id not in manifests:
            raise SkillError("Skill não encontrada.")
        if manifests[skill_id].source == "builtin":
            raise SkillError("Skills nativas são somente leitura e não podem ser excluídas.")
        directory = catalog.root / skill_id
        if directory.is_symlink() or not directory.resolve().is_relative_to(catalog.root.resolve()):
            raise SkillError("Caminho do pacote inválido.")
        dependents = [item.id for item in manifests.values() if skill_id in item.dependencies]
        if dependents:
            raise SkillError("Não é possível excluir: outras Skills dependem dela (" + ", ".join(dependents) + ").")
        shutil.rmtree(directory)
        approved_skill_fingerprints.pop(skill_id, None)
        return {"skills": catalog.list_available(), "approved_ids": _valid_skill_approvals(catalog, approved_skill_fingerprints), "deleted_id": skill_id}
    if command == "skills.activation.set":
        skill_id = payload.get("id")
        enabled = payload.get("enabled")
        if not isinstance(skill_id, str) or not isinstance(enabled, bool):
            raise SkillError("id e enabled são obrigatórios.")
        loaded = catalog.load(skill_id, approved=True)
        closure = {item.manifest.id for item in loaded}
        if enabled:
            for item in loaded:
                approved_skill_fingerprints[item.manifest.id] = _skill_fingerprint(catalog, item.manifest.id)
        else:
            for dependency_id in closure:
                approved_skill_fingerprints.pop(dependency_id, None)
        return {"skills": catalog.list_available(), "approved_ids": _valid_skill_approvals(catalog, approved_skill_fingerprints), "updated_id": skill_id}
    raise SkillError("Comando de Skills desconhecido.")


def serve_studio(project_root: Path, make_agent) -> int:
    """Run the Studio protocol, reopening it in place when the workspace changes."""
    _detach_command_pipe()
    result = run_stdio(project_root, make_agent())
    while isinstance(result, Path):
        result = run_stdio(result, make_agent())
    return result


def run_stdio(project_root: Path, agent: AgentLoop) -> int | Path:
    """Serve a bounded JSONL command/event stream for the desktop Studio."""
    root = project_root.resolve()
    seen_command_ids: dict[str, None] = {}
    recent_task_outcomes: list[dict] = []
    # Activation consent is held only in memory: project files/skills cannot self-authorize.
    approved_skill_fingerprints: dict[str, str] = {}
    from .tools.connector_authorization import ConnectorAuthorizationManager
    connector_authorizations = ConnectorAuthorizationManager()
    restore_previews: dict[str, dict] = {}
    restore_undo_records: dict[str, dict] = {}
    parallel_limit = max(1, min(4, int(getattr(agent.settings, "max_parallel_subtasks", 1))))
    heartbeat_stop = threading.Event()

    def emit_heartbeats() -> None:
        while not heartbeat_stop.wait(RUNTIME_HEARTBEAT_INTERVAL_SECONDS):
            try:
                _write({
                    "type": "runtime.heartbeat",
                    "schema_version": 1,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                })
            except (BrokenPipeError, OSError, ValueError):
                heartbeat_stop.set()
                return

    heartbeat_thread = threading.Thread(
        target=emit_heartbeats,
        name="kardecagent-studio-heartbeat",
        daemon=True,
    )
    heartbeat_thread.start()

    # Restore a bounded view of persisted work before accepting new commands.
    # Restored executions are historical UI records; they are never resumed
    # automatically and therefore cannot unexpectedly modify project files.
    try:
        persisted_tasks = TaskStore(root).list_recent(limit=20)
    except Exception as exc:
        persisted_tasks = []
        _write({"type": "runtime.warning", "schema_version": 1,
                "message": f"Could not restore task history: {exc}"})

    for persisted_id, persisted_state, _plan, _board in reversed(persisted_tasks):
        last_sequence = persisted_state.events[-1].sequence if persisted_state.events else 0
        restored_execution_id = f"restored:{persisted_id}:{last_sequence}"
        _write({
            "type": "task.created",
            "schema_version": 1,
            "event_id": f"{restored_execution_id}:created",
            "execution_id": restored_execution_id,
            "task_id": persisted_id,
            "timestamp": persisted_state.events[0].timestamp if persisted_state.events else datetime.now(timezone.utc).isoformat(),
            "payload": {"title": persisted_state.task, "status": "restored", "restored": True},
        })
        for event in persisted_state.events[-100:]:
            _write({
                "type": "core.event",
                "schema_version": 1,
                "event_id": f"{restored_execution_id}:{event.sequence}",
                "execution_id": restored_execution_id,
                "task_id": persisted_id,
                "timestamp": event.timestamp,
                "payload": {
                    "event_type": event.event_type,
                    "message": event.message,
                    "data": event.data,
                    "sequence": event.sequence,
                    "iteration": event.iteration,
                    "restored": True,
                },
            })

        if persisted_state.status.value == "completed":
            _write({
                "type": "task.completed",
                "schema_version": 1,
                "event_id": f"{restored_execution_id}:terminal",
                "execution_id": restored_execution_id,
                "task_id": persisted_id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "payload": {"result_summary": "Tarefa concluída e restaurada do histórico.", "restored": True},
            })
        else:
            interrupted = persisted_state.status.value in {"running", "verifying", "resuming", "recovering"}
            _write({
                "type": "task.failed",
                "schema_version": 1,
                "event_id": f"{restored_execution_id}:terminal",
                "execution_id": restored_execution_id,
                "task_id": persisted_id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "payload": {
                    "message": "Esta é uma tarefa anterior que foi pausada quando o KardecAgent foi encerrado. Ela permanece disponível para recuperação; esta conversa não foi interrompida." if interrupted else f"Tarefa encerrada com estado {persisted_state.status.value}.",
                    "recoverable": persisted_state.status.value in {"running", "verifying", "resuming", "recovering", "failed", "max_iterations"},
                    "restored": True,
                },
            })

    parallel_limit = max(1, min(4, int(getattr(agent.settings, "max_parallel_subtasks", 1))))
    _write({
        "type": "runtime.ready",
        "schema_version": 1,
        "project_root": str(root),
        "limits": {
            "max_concurrent_tasks": 1,
            "max_subtasks": 6,
            "max_concurrent_subtasks": parallel_limit,
            "max_llm_iterations": agent.settings.max_iterations,
            "max_command_output_chars": agent.settings.max_command_output_chars,
            "max_project_snapshot_files": 500,
            "max_llm_timeout_seconds": agent.settings.llm_timeout_seconds,
            "max_command_timeout_seconds": agent.settings.command_timeout_seconds,
            "max_instruction_chars": MAX_INSTRUCTION_LENGTH,
            "max_event_bytes": MAX_EVENT_BYTES,
            "execution_mode": "bounded_parallel" if parallel_limit > 1 else "sequential",
        },
    })

    def check_model_availability() -> None:
        """Check Ollama reachability and model installation without running inference."""
        llm = getattr(agent, "llm", None)
        configured_model = (
            getattr(llm, "model", None)
            or getattr(agent.settings, "llm_model", None)
            or ""
        )
        if heartbeat_stop.is_set():
            return
        if not configured_model:
            _write({
                "type": "runtime.model_status",
                "schema_version": 1,
                "status": "unavailable",
                "server_available": False,
                "model_available": False,
                "model": "",
                "message": "Nenhum modelo local está configurado para este runtime.",
            })
            return
        try:
            from .llm.ollama import OllamaClient
            available_models = OllamaClient(
                base_url=getattr(agent.settings, "ollama_base_url", "http://127.0.0.1:11434"),
                model=str(configured_model),
                timeout=min(8.0, float(getattr(agent.settings, "llm_timeout_seconds", 30.0))),
            ).list_models()
            names = [
                item.get("name") or item.get("model")
                for item in available_models
                if isinstance(item, dict)
            ]
            installed = any(
                isinstance(name, str) and name.casefold() == str(configured_model).casefold()
                for name in names
            )
            detail = (
                "Ollama acessível e modelo configurado encontrado."
                if installed else
                f"Ollama acessível, mas o modelo configurado {configured_model!r} não foi encontrado."
            )
            if heartbeat_stop.is_set():
                return
            _write({
                "type": "runtime.model_status",
                "schema_version": 1,
                "status": "available" if installed else "unavailable",
                "server_available": True,
                "model_available": installed,
                "model": str(configured_model),
                "message": detail,
            })
        except Exception as exc:
            if heartbeat_stop.is_set():
                return
            _write({
                "type": "runtime.model_status",
                "schema_version": 1,
                "status": "unavailable",
                "server_available": False,
                "model_available": False,
                "model": str(configured_model),
                "message": f"Não foi possível verificar o Ollama: {str(exc)[:400]}",
            })

    model_check_thread = threading.Thread(
        target=check_model_availability,
        name="kardecagent-ollama-readiness",
        daemon=True,
    )
    model_check_thread.start()

    while True:
        try:
            message = _read_message()
        except EOFError:
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=1.0)
            return 0
        except StudioProtocolError as exc:
            _write({"type": "runtime.error", "schema_version": 1, "message": str(exc)})
            continue

        if message.get("schema_version") == 1 and message.get("type") == "workspace.change":
            requested = (message.get("payload") or {}).get("project_root")
            target = Path(requested).resolve() if isinstance(requested, str) and requested.strip() else None
            if target is None or not target.is_dir():
                _write({"type": "command.rejected", "schema_version": 1,
                        "command_id": message.get("command_id"), "reason": "project_root must be an existing folder."})
                continue
            # Leaving this loop drops all per-project state; the process, the
            # model client and Ollama's loaded model stay alive.
            heartbeat_stop.set()
            _write({"type": "workspace.changed", "schema_version": 1, "project_root": str(target)})
            return target
        if message.get("schema_version") == 1 and message.get("type") in {"cognitive.registry.get", "cognitive.registry.save"}:
            command_identifier = message.get("command_id")
            if (
                not isinstance(command_identifier, str)
                or not command_identifier.strip()
                or command_identifier in seen_command_ids
            ):
                _write({
                    "type": "cognitive.registry.error",
                    "schema_version": 1,
                    "command_id": command_identifier,
                    "payload": {"message": "command_id inválido ou repetido."},
                })
                continue
            seen_command_ids[command_identifier] = None
            if len(seen_command_ids) > MAX_SEEN_COMMAND_IDS:
                del seen_command_ids[next(iter(seen_command_ids))]
            try:
                result = _cognitive_registry_command(root, message)
                _write({
                    "type": "command.accepted",
                    "schema_version": 1,
                    "command_id": command_identifier,
                    "accepted": True,
                })
                _write({
                    "type": "cognitive.registry.snapshot",
                    "schema_version": 1,
                    "command_id": command_identifier,
                    "payload": result,
                })
            except Exception as exc:
                _write({
                    "type": "cognitive.registry.error",
                    "schema_version": 1,
                    "command_id": command_identifier,
                    "payload": {"message": str(exc)[:1000]},
                })
            continue

        if message.get("schema_version") == 1 and message.get("type") == "apps.permission.set":
            command_identifier = message.get("command_id")
            payload = message.get("payload")
            payload = payload if isinstance(payload, dict) else {}
            if not isinstance(command_identifier, str) or not command_identifier.strip() or command_identifier in seen_command_ids:
                _write({"type": "apps.permission.response", "schema_version": 1, "command_id": command_identifier, "payload": {"available": False, "message": "command_id inválido ou repetido."}})
                continue
            seen_command_ids[command_identifier] = None
            if len(seen_command_ids) > MAX_SEEN_COMMAND_IDS:
                del seen_command_ids[next(iter(seen_command_ids))]
            try:
                requested_root = payload.get("project_root")
                try:
                    workspace_matches = isinstance(requested_root, str) and Path(requested_root).resolve() == root
                except (OSError, RuntimeError):
                    workspace_matches = False
                if not workspace_matches:
                    raise ValueError("project_root does not match the active runtime workspace.")
                provider = payload.get("provider")
                capability = payload.get("capability")
                enabled = payload.get("enabled")
                if not isinstance(enabled, bool):
                    raise ValueError("enabled deve ser booleano.")
                if enabled:
                    connector_authorizations.grant(provider, capability)
                else:
                    connector_authorizations.revoke(provider, capability)
                _write({"type": "apps.permission.response", "schema_version": 1, "command_id": command_identifier, "payload": {"available": True, "provider": provider, "capability": capability, "enabled": enabled}})
            except Exception as exc:
                _write({"type": "apps.permission.response", "schema_version": 1, "command_id": command_identifier, "payload": {"available": False, "message": str(exc)[:1000]}})
            continue

        if message.get("schema_version") == 1 and message.get("type") == "apps.search":
            command_identifier = message.get("command_id")
            payload = message.get("payload")
            payload = payload if isinstance(payload, dict) else {}
            if not isinstance(command_identifier, str) or not command_identifier.strip() or command_identifier in seen_command_ids:
                _write({"type": "apps.search.response", "schema_version": 1, "command_id": command_identifier, "payload": {"available": False, "results": [], "message": "command_id inválido ou repetido."}})
                continue
            seen_command_ids[command_identifier] = None
            if len(seen_command_ids) > MAX_SEEN_COMMAND_IDS:
                del seen_command_ids[next(iter(seen_command_ids))]
            try:
                requested_root = payload.get("project_root")
                try:
                    workspace_matches = isinstance(requested_root, str) and Path(requested_root).resolve() == root
                except (OSError, RuntimeError):
                    workspace_matches = False
                if not workspace_matches:
                    raise ValueError("project_root does not match the active runtime workspace.")
                provider = payload.get("provider")
                query = payload.get("query")
                connector_authorizations.require(provider, "search")
                if not isinstance(query, str) or not query.strip() or len(query) > 500:
                    raise ValueError("A pesquisa deve conter entre 1 e 500 caracteres.")
                from .tools.web import search_web
                from .tools.web_search import obscura_available, search_github_repositories
                if provider == "web":
                    results = search_web(
                        query, max_results=8,
                        allow_domains=agent.settings.web_allow_domains,
                        deny_domains=agent.settings.web_deny_domains,
                    )
                elif provider == "github":
                    results = search_github_repositories(
                        query, limit=8,
                        allow_domains=agent.settings.web_allow_domains,
                        deny_domains=agent.settings.web_deny_domains,
                    )
                else:
                    raise ValueError("Provedor de pesquisa desconhecido.")
                bounded_results = [
                    {
                        "title": str(item.get("title", ""))[:300],
                        "url": str(item.get("url", ""))[:2048],
                        "snippet": str(item.get("snippet", ""))[:1000],
                    }
                    for item in results[:8] if isinstance(item, dict)
                ]
                _write({"type": "apps.search.response", "schema_version": 1, "command_id": command_identifier, "payload": {"available": True, "provider": provider, "query": query, "results": bounded_results, "obscura_available": obscura_available()}})
            except Exception as exc:
                _write({"type": "apps.search.response", "schema_version": 1, "command_id": command_identifier, "payload": {"available": False, "results": [], "message": str(exc)[:1000]}})
            continue

        if message.get("schema_version") == 1 and message.get("type") == "apps.page.read":
            command_identifier = message.get("command_id")
            payload = message.get("payload")
            payload = payload if isinstance(payload, dict) else {}
            if not isinstance(command_identifier, str) or not command_identifier.strip() or command_identifier in seen_command_ids:
                _write({"type": "apps.page.response", "schema_version": 1, "command_id": command_identifier, "payload": {"available": False, "message": "command_id inválido ou repetido."}})
                continue
            seen_command_ids[command_identifier] = None
            if len(seen_command_ids) > MAX_SEEN_COMMAND_IDS:
                del seen_command_ids[next(iter(seen_command_ids))]
            try:
                requested_root = payload.get("project_root")
                try:
                    workspace_matches = isinstance(requested_root, str) and Path(requested_root).resolve() == root
                except (OSError, RuntimeError):
                    workspace_matches = False
                if not workspace_matches:
                    raise ValueError("project_root does not match the active runtime workspace.")
                connector_authorizations.require("obscura", "read_page")
                url = payload.get("url")
                if not isinstance(url, str):
                    raise ValueError("url é obrigatória.")
                from .tools.web_search import fetch_page_with_obscura
                result = fetch_page_with_obscura(
                    url, allow_domains=agent.settings.web_allow_domains,
                    deny_domains=agent.settings.web_deny_domains,
                )
                _write({"type": "apps.page.response", "schema_version": 1, "command_id": command_identifier, "payload": {"available": True, **result}})
            except Exception as exc:
                _write({"type": "apps.page.response", "schema_version": 1, "command_id": command_identifier, "payload": {"available": False, "message": str(exc)[:1000]}})
            continue

        if message.get("schema_version") == 1 and str(message.get("type", "")).startswith("insights."):
            _write({"type": "insights.response", "schema_version": 1, "command_id": message.get("command_id"),
                    "payload": insights.handle(root, message["type"], message.get("payload") or {})})
            continue

        if message.get("schema_version") == 1 and message.get("type") in {"checkpoint.list", "checkpoint.restore"}:
            _write({"type": "checkpoint.response", "schema_version": 1, "command_id": message.get("command_id"),
                    "payload": _checkpoint_command(root, message)})
            continue

        if message.get("schema_version") == 1 and message.get("type") in {"skills.list", "skills.body", "skills.save", "skills.delete", "skills.activation.set", "skills.import.preview", "skills.import.install", "skills.learning.report"}:
            command_identifier = message.get("command_id")
            if not isinstance(command_identifier, str) or not command_identifier.strip() or command_identifier in seen_command_ids:
                _write({"type": "skills.response", "schema_version": 1, "command_id": command_identifier, "payload": {"ok": False, "message": "command_id inválido ou repetido."}})
                continue
            seen_command_ids[command_identifier] = None
            if len(seen_command_ids) > MAX_SEEN_COMMAND_IDS:
                del seen_command_ids[next(iter(seen_command_ids))]
            try:
                result = _skill_command(root, message, approved_skill_fingerprints)
                _write({"type": "skills.response", "schema_version": 1, "command_id": command_identifier, "payload": {"ok": True, **result}})
            except Exception as exc:
                _write({"type": "skills.response", "schema_version": 1, "command_id": command_identifier, "payload": {"ok": False, "message": str(exc)[:1000]}})
            continue

        if message.get("schema_version") == 1 and message.get("type") in {"memory.list", "memory.forget"}:
            command_identifier = message.get("command_id")
            payload = message.get("payload")
            payload = payload if isinstance(payload, dict) else {}
            command_type = message.get("type")
            response_type = "memory.snapshot" if command_type == "memory.list" else "memory.updated"
            if not isinstance(command_identifier, str) or not command_identifier.strip():
                _write({
                    "type": "memory.error", "schema_version": 1,
                    "payload": {"message": "command_id is required."},
                })
                continue
            if command_identifier in seen_command_ids:
                _write({
                    "type": "memory.error", "schema_version": 1,
                    "command_id": command_identifier,
                    "payload": {"message": "command_id has already been processed."},
                })
                continue
            requested_root = payload.get("project_root")
            try:
                workspace_matches = (
                    isinstance(requested_root, str)
                    and os.path.normcase(str(Path(requested_root).expanduser().resolve(strict=False)))
                    == os.path.normcase(str(root.resolve(strict=False)))
                )
            except (OSError, RuntimeError):
                workspace_matches = False
            if not workspace_matches:
                _write({
                    "type": "memory.error", "schema_version": 1,
                    "command_id": command_identifier,
                    "payload": {"message": "project_root does not match the active runtime workspace."},
                })
                continue
            if command_type == "memory.forget":
                memory_identifier = payload.get("memory_id")
                if not isinstance(memory_identifier, str) or not memory_identifier.strip():
                    _write({
                        "type": "memory.error", "schema_version": 1,
                        "command_id": command_identifier,
                        "payload": {"message": "memory_id is required."},
                    })
                    continue
            seen_command_ids[command_identifier] = None
            if len(seen_command_ids) > MAX_SEEN_COMMAND_IDS:
                del seen_command_ids[next(iter(seen_command_ids))]
            try:
                catalog = AgentMemoryCatalog(root)
                items = (
                    catalog.list_items()
                    if command_type == "memory.list"
                    else catalog.forget(memory_identifier)
                )
                _write({
                    "type": "command.accepted",
                    "schema_version": 1,
                    "command_id": command_identifier,
                    "accepted": True,
                })
                _write({
                    "type": response_type,
                    "schema_version": 1,
                    "command_id": command_identifier,
                    "payload": {
                        "items": items,
                        "project_path": str(catalog.project.path),
                        "user_path": str(catalog.user_path),
                    },
                })
            except Exception as exc:
                _write({
                    "type": "memory.error",
                    "schema_version": 1,
                    "command_id": command_identifier,
                    "payload": {"message": str(exc)[:1000]},
                })
            continue

        if message.get("schema_version") == 1 and message.get("type") == "chat.message":
            command_identifier = message.get("command_id")
            payload = message.get("payload")
            payload = payload if isinstance(payload, dict) else {}
            text = payload.get("message")
            if not isinstance(command_identifier, str) or not command_identifier.strip():
                _write({"type": "command.rejected", "schema_version": 1, "reason": "command_id is required."})
                continue
            # Conversational messages are handled by this already workspace-bound
            # runtime process. The client path is not an authority for chat and may
            # differ in representation (case, separators, symlinks) on Windows.
            # Keep workspace validation on task/resume commands that can access files.
            if not isinstance(text, str) or not text.strip() or len(text) > 8000:
                _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "message must contain 1-8000 characters."})
                continue
            if command_identifier in seen_command_ids:
                _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "command_id has already been processed."})
                continue
            seen_command_ids[command_identifier] = None
            if len(seen_command_ids) > MAX_SEEN_COMMAND_IDS:
                del seen_command_ids[next(iter(seen_command_ids))]
            history = payload.get("history", [])
            # Studio may resend the whole visible conversation on every turn.
            # Bound it here as well as in Ollama's token budget: otherwise long
            # sessions can exhaust small models before they produce a greeting.
            safe_history = _bounded_chat_history(history)
            raw_editor = payload.get("active_editor")
            active_editor = None
            if isinstance(raw_editor, dict):
                editor_path = raw_editor.get("path")
                editor_content = raw_editor.get("content", "")
                if (
                    isinstance(editor_path, str) and editor_path.strip()
                    and not Path(editor_path).is_absolute()
                    and ".." not in Path(editor_path).parts
                    and isinstance(editor_content, str)
                ):
                    active_editor = {
                        "path": editor_path.replace(chr(92), "/")[:500],
                        "content": editor_content[:16000],
                        "dirty": bool(raw_editor.get("dirty", False)),
                    }
            _write({"type": "command.accepted", "schema_version": 1, "command_id": command_identifier, "accepted": True})
            confirmation_reply = _task_confirmation_reply(text, recent_task_outcomes)
            if confirmation_reply is not None:
                _write({"type": "assistant.response", "schema_version": 1, "command_id": command_identifier, "payload": {"message": confirmation_reply}})
                continue
            if _is_explicit_file_mutation_request(text):
                # File mutations are tasks, not ordinary chat: use deterministic
                # single-file planning where possible and retain the normal approval gates.
                identifier = task_id(text, root)
                execution_id = str(uuid.uuid4())
                _write({
                    "type": "task.created",
                    "schema_version": 1,
                    "event_id": f"{identifier}:{execution_id}:created",
                    "execution_id": execution_id,
                    "task_id": identifier,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "payload": {"title": text.strip(), "status": "running", "routed_from_chat": True},
                })

                def forward_chat_task_event(event: AgentEvent) -> None:
                    _write({
                        "type": "core.event",
                        "schema_version": 1,
                        "event_id": f"{identifier}:{execution_id}:{event.sequence}",
                        "execution_id": execution_id,
                        "task_id": identifier,
                        "timestamp": event.timestamp,
                        "payload": {
                            "event_type": event.event_type,
                            "message": event.message,
                            "data": event.data,
                            "sequence": event.sequence,
                            "iteration": event.iteration,
                            "routed_from_chat": True,
                        },
                    })

                try:
                    with cancellable(), checkpoints.session(root, text) as restore_point:
                        state = agent.run(
                            root,
                            text.strip(),
                            event_callback=forward_chat_task_event,
                            conversation_history=safe_history,
                            active_editor_context=active_editor,
                            approval_callback=lambda plan: _approval(identifier, execution_id, plan, kind="plan"),
                            high_risk_approval_callback=lambda plan: _approval(identifier, execution_id, plan, kind="high_risk"),
                            model_switch_approval_callback=lambda request: _approval(
                                identifier, execution_id, request, kind="model_switch"
                            ),
                            skill_approval_callback=lambda skill_ids: _skill_approval_valid(
                                root, approved_skill_fingerprints, list(skill_ids)
                            ),
                            specialist_approval_callback=lambda request: _approval(
                                identifier, execution_id, request, kind="specialist_dispatch"
                            ),
                        )
                        restore_point.status = state.status.value
                    recent_task_outcomes.append(_task_outcome_from_state(text.strip(), state))
                    del recent_task_outcomes[:-20]
                    summary = state.events[-1].message if state.events else f"Task ended with status {state.status.value}."
                    completed = state.status.value == "completed"
                    _write({
                        "type": "task.completed" if completed else "task.failed",
                        "schema_version": 1,
                        "event_id": f"{identifier}:{execution_id}:terminal",
                        "execution_id": execution_id,
                        "task_id": identifier,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "payload": {
                            "result_summary": summary,
                            "message": summary,
                            "recoverable": state.status.value in {"failed", "max_iterations"},
                            "routed_from_chat": True,
                        },
                    })
                except TaskCancelled:
                    _write(_cancelled_event(identifier, execution_id))
                except (BrokenPipeError, EOFError):
                    return 0
                except Exception as exc:
                    recent_task_outcomes.append({
                        "instruction": text.strip()[:180], "status": "failed",
                        "changed_paths": [], "readback_paths": [],
                    })
                    del recent_task_outcomes[:-20]
                    _write({
                        "type": "task.failed",
                        "schema_version": 1,
                        "event_id": f"{identifier}:{execution_id}:terminal-error",
                        "execution_id": execution_id,
                        "task_id": identifier,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "payload": {"message": str(exc), "recoverable": True, "routed_from_chat": True},
                    })
                    _write({
                        "type": "runtime.error",
                        "schema_version": 1,
                        "task_id": identifier,
                        "message": str(exc),
                    })
                continue
            try:
                # Conversational answers are workspace-aware too: inspect the actual
                # project tree and explicitly requested files before asking the model.
                from .tools.filesystem import ProjectFilesystem
                from .project.context import project_snapshot
                needs_workspace_context = _requires_workspace_context(text)
                fs = ProjectFilesystem(root) if needs_workspace_context else None
                # Greetings and ordinary conversation must not serialize the
                # project tree into the prompt or exhaust the model context.
                project_files = project_snapshot(root, limit=60) if needs_workspace_context else []
                if _is_date_question(text):
                    answer = "Hoje é " + _local_date_context()["date_pt_br"] + "."
                    _write({"type": "assistant.response", "schema_version": 1, "command_id": command_identifier, "payload": {"message": answer}})
                    continue
                if _is_simple_greeting(text):
                    answer = "Oi! 👋 Estou aqui como o KardecAgent. Como posso ajudar?"
                    _write({"type": "assistant.response", "schema_version": 1, "command_id": command_identifier, "payload": {"message": answer}})
                    continue

                identity_question = re.search(
                    r"\b(?:que|qual)\s+modelo\s+(?:(?:voce|você)\s+(?:e|é|usa|est[aá]\s+usando)|(?:e|é)\s+(?:voce|você))\b",
                    text,
                    re.IGNORECASE,
                )
                available_models_question = re.search(
                    r"\bmodelos?\b.*\b(?:locais?|dispon[ií]veis?|instalados?)\b|\b(?:locais?|dispon[ií]veis?|instalados?)\b.*\bmodelos?\b",
                    text,
                    re.IGNORECASE,
                )
                configured_model = (
                    getattr(agent.llm, "model", None)
                    or getattr(agent.settings, "llm_model", None)
                    or "modelo local configurado"
                )
                if identity_question:
                    answer = (
                        f"Sou o KardecAgent. Minha inteligência está sendo executada pelo modelo local "
                        f"{configured_model} por meio do Ollama. O KardecAgent é o agente da IDE; "
                        "não sou um assistente da Anthropic."
                    )
                    _write({"type": "assistant.response", "schema_version": 1, "command_id": command_identifier, "payload": {"message": answer}})
                    continue
                if available_models_question:
                    try:
                        model_lister = getattr(agent.llm, "list_models", None)
                        if not callable(model_lister):
                            from .llm.ollama import OllamaClient
                            model_lister = OllamaClient(
                                base_url=getattr(agent.settings, "ollama_base_url", "http://127.0.0.1:11434"),
                                model=str(configured_model),
                                timeout=float(getattr(agent.settings, "llm_timeout_seconds", 30.0)),
                            ).list_models
                        available_models = model_lister()
                        model_names = []
                        for item in available_models:
                            if not isinstance(item, dict):
                                continue
                            name = item.get("name") or item.get("model")
                            if not isinstance(name, str) or not name.strip():
                                continue
                            details = item.get("details") if isinstance(item.get("details"), dict) else {}
                            parameter_size = details.get("parameter_size")
                            quantization = details.get("quantization_level")
                            suffix = " · ".join(
                                value for value in (parameter_size, quantization)
                                if isinstance(value, str) and value.strip()
                            )
                            model_names.append(f"- {name}" + (f" ({suffix})" if suffix else ""))
                        answer = (
                            "Modelos locais encontrados no Ollama:\n" + "\n".join(model_names[:30])
                            if model_names else "O Ollama respondeu, mas não há modelos locais instalados no momento."
                        )
                    except Exception as exc:
                        answer = f"Não consegui consultar a lista local do Ollama: {str(exc)[:400]}"
                    _write({"type": "assistant.response", "schema_version": 1, "command_id": command_identifier, "payload": {"message": answer}})
                    continue
                requested_paths = re.findall(r"(?<![\w])(?:[\w.-]+[\\/])*[\w.-]+\.[A-Za-z0-9_-]{1,10}", text.strip())
                inspect_paths = list(dict.fromkeys(requested_paths))
                analysis_request = re.search(
                    r"\b(an[aá]lise|analisar|vis[aã]o geral|estrutura do projeto|como o projeto está organizado|o que tem (?:nesse|neste|no) projeto|oque tem (?:nesse|neste|no) projeto|me fale sobre (?:o )?projeto|resuma (?:o )?projeto)\b",
                    text,
                    re.IGNORECASE,
                )
                if analysis_request:
                    # A tree alone is insufficient to explain an application.
                    # Read metadata and likely entry points as evidence.
                    candidates = (
                        "README.md", "pyproject.toml", "package.json", "Cargo.toml",
                        "requirements.txt", "main.py", "app.py", "manage.py",
                        "src/main.py", "src/app.py", "src/__main__.py",
                        "src/kardecagent/__init__.py", "frontend/src/App.tsx",
                        "frontend/package.json", "index.js", "src/index.ts",
                    )
                    for candidate in candidates:
                        if candidate in project_files and candidate not in inspect_paths:
                            inspect_paths.append(candidate)
                inspected = []
                for relative in inspect_paths[:8]:
                    try:
                        if fs is None:
                            raise ValueError("Workspace context was not requested.")
                        content = fs.read_file(relative)
                        inspected.append({"path": relative, "content": content[:12000], "truncated": len(content) > 12000})
                    except (OSError, ValueError):
                        inspected.append({"path": relative, "error": "Arquivo não encontrado ou não pode ser lido dentro do workspace."})
                clock_context = _local_date_context()
                workspace_context = {
                    "current_local_datetime": clock_context,
                    "runtime_identity": {
                        "assistant": "KardecAgent",
                        "inference": "local",
                        "provider": "Ollama",
                        "active_model": str(configured_model),
                    },
                    "workspace_context_included": needs_workspace_context,
                    **({
                        "workspace_root": str(root),
                        "project_files": project_files,
                        "inspected_files": inspected,
                        "active_editor": active_editor,
                        "instruction": "Estes dados foram lidos diretamente do workspace ativo. Use-os como evidência; nunca diga que não tem acesso aos arquivos. Se um arquivo não estiver listado ou não puder ser lido, informe isso com precisão.",
                    } if needs_workspace_context else {}),
                }
                if analysis_request:
                    answer = _project_inventory_reply(project_files, inspected)
                    _write({"type": "assistant.response", "schema_version": 1, "command_id": command_identifier, "payload": {"message": answer}})
                    continue

                access_only = (
                    re.search(r"\b(?:consegue|pode|tem como)\s+(?:acessar|ver|ler|abrir)\b", text, re.IGNORECASE)
                    and not re.search(r"\b(?:o que|explique|resuma|analise|mostre|conteúdo|conteudo)\b", text, re.IGNORECASE)
                )
                if access_only and inspected:
                    target = inspected[0]
                    if "error" in target:
                        answer = f"Não consegui ler o arquivo {target['path']} dentro do workspace ativo."
                    else:
                        answer = f"Sim. Consegui acessar {target['path']} no workspace ativo e ler seu conteúdo."
                    _write({"type": "assistant.response", "schema_version": 1, "command_id": command_identifier, "payload": {"message": answer}})
                    continue

                chat_messages = [
                    {"role": "system", "content": "Você é o KardecAgent, assistente técnico da IDE, conectado ao workspace local e executado por um modelo local configurado no Ollama. O produto é o KardecAgent; o modelo subjacente é identificado em runtime_identity. Nunca diga que foi desenvolvido pela Anthropic, OpenAI ou outro fornecedor sem evidência explícita; não confunda a identidade do agente com o fornecedor do modelo. Nunca negue acesso aos modelos locais: para listá-los, use os dados de runtime_identity.local_models fornecidos no contexto ou responda com precisão se a consulta ao Ollama falhou. Quando houver dados de workspace no contexto, use-os como evidência para perguntas sobre o projeto. Se pedirem para ver um arquivo específico, baseie a resposta em inspected_files. Se perguntarem sobre o arquivo aberto no editor, use active_editor, que pode conter alterações ainda não salvas e tem precedência sobre a cópia em disco. Se pedirem análise do projeto, analise a árvore e os arquivos de configuração/README fornecidos; não invente conteúdo não inspecionado. Em conversas comuns sem contexto de workspace, responda diretamente sem inventar detalhes do projeto. Para perguntas sobre a data atual, use obrigatoriamente current_local_datetime.date_pt_br presente no contexto; nunca use datas de treinamento ou invente uma data. Responda em português quando o usuário usar português. Seja objetivo: no máximo 8 itens em listas, sem etapas repetidas. Não repita palavras ou frases por acidente e não acrescente uma oferta genérica de ajuda ao final de toda resposta. Esta é uma conversa, não execute alterações nem comandos e não invente ações. Nunca afirme que um arquivo foi modificado apenas porque um trecho de código foi exibido no chat: a conclusão exige tarefa concluída e evidência no journal de leitura do arquivo após a mutação. Se essa evidência não estiver disponível, diga que não pode confirmar. Para modificar arquivos, o usuário deve pedir a tarefa de implementação."},
                    {"role": "system", "content": "CONTEXTO REAL DO WORKSPACE (JSON): " + json.dumps(workspace_context, ensure_ascii=False)[:50000]},
                    *[
                        {**item, "kardecagent_ephemeral": True}
                        for item in safe_history
                    ],
                    {"role": "user", "content": text.strip()},
                ]
                response = agent.llm.chat(chat_messages, temperature=0.3)
                raw_response = getattr(response, "raw", {}) or {}
                if isinstance(raw_response, dict) and raw_response.get("done_reason") == "length":
                    continuation = agent.llm.chat(
                        chat_messages + [
                            {"role": "assistant", "content": response.content},
                            {"role": "user", "content": "Continue exatamente do ponto em que a resposta foi interrompida. Não repita o conteúdo anterior; conclua a resposta de forma objetiva."},
                        ],
                        temperature=0.2,
                    )
                    continuation_raw = getattr(continuation, "raw", {}) or {}
                    if isinstance(continuation_raw, dict) and continuation_raw.get("done_reason") == "length":
                        raise RuntimeError("A resposta continuou atingindo o limite de geração; reduza o pedido ou solicite uma resposta mais curta.")
                    if not continuation.content.strip():
                        raise RuntimeError("O modelo não conseguiu concluir a resposta interrompida.")
                    response.content = response.content.rstrip() + "\n" + continuation.content.lstrip()
                answer = _repair_mojibake(response.content.strip())
                if not answer:
                    raise RuntimeError("O modelo retornou uma resposta vazia.")
                _write({"type": "assistant.response", "schema_version": 1, "command_id": command_identifier, "payload": {"message": answer[:12000]}})
            except Exception as exc:
                failure_event = SimpleNamespace(
                    event_type="model_request_failed",
                    message=str(exc),
                    data={"error": str(exc)},
                    iteration=0,
                )
                diagnostic = diagnose_failure([failure_event], "failed")
                reason = diagnostic.category.value
                failure_message = (
                    f"Falha na conversa ({reason}): {exc}\n\n"
                    f"Orientação de recuperação: {diagnostic.recovery_guidance}"
                )
                _write({
                    "type": "chat.failed",
                    "schema_version": 1,
                    "command_id": command_identifier,
                    "payload": {
                        "reason": reason,
                        "message": failure_message,
                        "retryable": diagnostic.retryable,
                        "failure_diagnostic": diagnostic.as_dict(),
                    },
                })
            continue
        if message.get("schema_version") == 1 and message.get("type") in {"files.restore.preview", "files.restore.apply", "files.restore.cancel", "files.restore.undo", "files.transaction.recovery.status"}:
            command_identifier = message.get("command_id")
            payload = message.get("payload")
            payload = payload if isinstance(payload, dict) else {}
            command_type = message.get("type")
            response_type = {
                "files.restore.preview": "files.restore.preview.response",
                "files.restore.apply": "files.restore.apply.response",
                "files.restore.cancel": "files.restore.cancel.response",
                "files.restore.undo": "files.restore.undo.response",
                "files.transaction.recovery.status": "files.transaction.recovery.status.response",
            }[command_type]
            if not isinstance(command_identifier, str) or not command_identifier.strip():
                _write({"type": response_type, "schema_version": 1, "payload": {"available": False, "message": "command_id is required."}})
                continue
            if command_identifier in seen_command_ids:
                _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "command_id has already been processed."})
                continue
            seen_command_ids[command_identifier] = None
            if len(seen_command_ids) > MAX_SEEN_COMMAND_IDS:
                del seen_command_ids[next(iter(seen_command_ids))]
            try:
                requested_root = payload.get("project_root")
                try:
                    workspace_matches = isinstance(requested_root, str) and Path(requested_root).resolve() == root
                except (OSError, RuntimeError):
                    workspace_matches = False
                if not workspace_matches:
                    raise ValueError("project_root does not match the active runtime workspace.")
                if command_type == "files.transaction.recovery.status":
                    # Constructing the workspace filesystem runs fail-closed
                    # startup recovery and returns only unresolved conflicts.
                    from .tools.filesystem import ProjectFilesystem
                    filesystem = ProjectFilesystem(root)
                    result = {
                        "conflicts": filesystem.recovery_conflicts,
                        "conflict_count": len(filesystem.recovery_conflicts),
                    }
                elif command_type == "files.restore.preview":
                    change = payload.get("change")
                    if not isinstance(change, dict):
                        raise ValueError("A recorded file change is required.")
                    result = preview_file_change_restore(root, change)
                    preview_identifier = str(uuid.uuid4())
                    restore_previews[preview_identifier] = {"change": change, "preview": result}
                    if len(restore_previews) > 100:
                        del restore_previews[next(iter(restore_previews))]
                    result = {"preview_id": preview_identifier, **result}
                elif command_type == "files.restore.apply":
                    preview_identifier = payload.get("preview_id")
                    pending = restore_previews.pop(preview_identifier, None) if isinstance(preview_identifier, str) else None
                    if not pending:
                        raise ValueError("Restore preview expired or was already used. Generate a new preview.")
                    if pending["preview"].get("conflict"):
                        raise RuntimeError("Restore blocked because the file has an external modification.")
                    undo_record = restore_file_change(root, pending["change"], approved=payload.get("approved") is True)
                    undo_identifier = str(uuid.uuid4())
                    restore_undo_records[undo_identifier] = undo_record
                    if len(restore_undo_records) > 100:
                        del restore_undo_records[next(iter(restore_undo_records))]
                    result = {"restored": True, "path": undo_record["path"], "undo_id": undo_identifier,
                              "exists_after": undo_record["exists_after"], "sha256_after": undo_record["sha256_after"]}
                elif command_type == "files.restore.undo":
                    undo_identifier = payload.get("undo_id")
                    undo_record = restore_undo_records.get(undo_identifier) if isinstance(undo_identifier, str) else None
                    if not undo_record:
                        raise ValueError("Undo expired or already used.")
                    restored = restore_file_change(root, undo_record, approved=payload.get("approved") is True)
                    restore_undo_records.pop(undo_identifier, None)
                    result = {"restored": True, "path": restored["path"],
                              "exists_after": restored["exists_after"], "sha256_after": restored["sha256_after"]}
                else:
                    preview_identifier = payload.get("preview_id")
                    removed = restore_previews.pop(preview_identifier, None) if isinstance(preview_identifier, str) else None
                    result = {"cancelled": bool(removed)}
                _write({"type": response_type, "schema_version": 1, "command_id": command_identifier,
                        "payload": {"available": True, **result}})
            except Exception as exc:
                _write({"type": response_type, "schema_version": 1, "command_id": command_identifier,
                        "payload": {"available": False, "message": str(exc)[:1000]}})
            continue
        if message.get("schema_version") == 1 and message.get("type") in {"editor.rename.preview", "editor.rename.apply", "editor.rename.cancel"}:
            command_identifier = message.get("command_id")
            payload = message.get("payload")
            payload = payload if isinstance(payload, dict) else {}
            command_type = message.get("type")
            response_type = {
                "editor.rename.preview": "editor.rename.preview.response",
                "editor.rename.apply": "editor.rename.apply.response",
                "editor.rename.cancel": "editor.rename.cancel.response",
            }[command_type]
            if not isinstance(command_identifier, str) or not command_identifier.strip():
                _write({"type": response_type, "schema_version": 1, "payload": {"available": False, "message": "command_id is required."}})
                continue
            if command_identifier in seen_command_ids:
                _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "command_id has already been processed."})
                continue
            seen_command_ids[command_identifier] = None
            if len(seen_command_ids) > MAX_SEEN_COMMAND_IDS:
                del seen_command_ids[next(iter(seen_command_ids))]
            try:
                if command_type == "editor.rename.preview":
                    requested_root = payload.get("project_root")
                    try:
                        workspace_matches = isinstance(requested_root, str) and Path(requested_root).resolve() == root
                    except (OSError, RuntimeError):
                        workspace_matches = False
                    if not workspace_matches:
                        raise ValueError("project_root does not match the active runtime workspace.")
                    result = rename_previews.preview(
                        str(root), payload.get("file_path"), payload.get("source"),
                        payload.get("line"), payload.get("column"), payload.get("new_name"),
                    )
                elif command_type == "editor.rename.apply":
                    result = rename_previews.apply(str(root), payload.get("preview_id", ""))
                else:
                    result = rename_previews.cancel(payload.get("preview_id", ""))
                _write({
                    "type": response_type,
                    "schema_version": 1,
                    "command_id": command_identifier,
                    "payload": {"available": True, **result},
                })
            except Exception as exc:
                _write({
                    "type": response_type,
                    "schema_version": 1,
                    "command_id": command_identifier,
                    "payload": {"available": False, "message": str(exc)[:1000]},
                })
            continue
        if message.get("schema_version") == 1 and message.get("type") == "editor.code_actions":
            command_identifier = message.get("command_id")
            payload = message.get("payload")
            payload = payload if isinstance(payload, dict) else {}
            if not isinstance(command_identifier, str) or not command_identifier.strip():
                _write({"type": "editor.code_actions.response", "schema_version": 1, "payload": {"available": False, "actions": [], "message": "command_id is required."}})
                continue
            if command_identifier in seen_command_ids:
                _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "command_id has already been processed."})
                continue
            seen_command_ids[command_identifier] = None
            if len(seen_command_ids) > MAX_SEEN_COMMAND_IDS:
                del seen_command_ids[next(iter(seen_command_ids))]
            try:
                requested_root = payload.get("project_root")
                try:
                    workspace_matches = isinstance(requested_root, str) and Path(requested_root).resolve() == root
                except (OSError, RuntimeError):
                    workspace_matches = False
                if not workspace_matches:
                    raise ValueError("project_root does not match the active runtime workspace.")
                result = python_code_actions(
                    payload.get("source"), payload.get("file_path"), str(root),
                    payload.get("line"), payload.get("column"),
                )
                _write({
                    "type": "editor.code_actions.response",
                    "schema_version": 1,
                    "command_id": command_identifier,
                    "payload": result,
                })
            except Exception as exc:
                _write({
                    "type": "editor.code_actions.response",
                    "schema_version": 1,
                    "command_id": command_identifier,
                    "payload": {"available": False, "actions": [], "message": str(exc)[:500]},
                })
            continue
        if message.get("schema_version") == 1 and message.get("type") == "editor.semantic":
            command_identifier = message.get("command_id")
            payload = message.get("payload")
            payload = payload if isinstance(payload, dict) else {}
            if not isinstance(command_identifier, str) or not command_identifier.strip():
                _write({"type": "command.rejected", "schema_version": 1, "reason": "command_id is required."})
                continue
            if command_identifier in seen_command_ids:
                _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "command_id has already been processed."})
                continue
            seen_command_ids[command_identifier] = None
            if len(seen_command_ids) > MAX_SEEN_COMMAND_IDS:
                del seen_command_ids[next(iter(seen_command_ids))]
            try:
                requested_root = payload.get("project_root")
                requested_file = payload.get("file_path")
                source = payload.get("source")
                action = payload.get("action")
                line = payload.get("line")
                column = payload.get("column")
                try:
                    workspace_matches = isinstance(requested_root, str) and Path(requested_root).resolve() == root
                except (OSError, RuntimeError):
                    workspace_matches = False
                if not workspace_matches:
                    raise ValueError("project_root does not match the active runtime workspace.")
                if not isinstance(requested_file, str) or not requested_file.strip():
                    raise ValueError("file_path is required.")
                if not isinstance(source, str):
                    raise ValueError("source must be text.")
                if len(source.encode("utf-8")) > 1_000_000:
                    raise ValueError("Source exceeds the 1 MB semantic-analysis limit.")
                if isinstance(line, bool) or not isinstance(line, int):
                    raise ValueError("line must be an integer.")
                if isinstance(column, bool) or not isinstance(column, int):
                    raise ValueError("column must be an integer.")
                result = python_semantic_request(
                    action, source, requested_file, str(root), line, column
                )
                _write({
                    "type": "editor.semantic.response",
                    "schema_version": 1,
                    "command_id": command_identifier,
                    "payload": result,
                })
            except Exception as exc:
                _write({
                    "type": "editor.semantic.response",
                    "schema_version": 1,
                    "command_id": command_identifier,
                    "payload": {
                        "available": False,
                        "action": action if isinstance(action, str) else "",
                        "items": [],
                        "message": str(exc)[:500],
                    },
                })
            continue
        if message.get("schema_version") == 1 and message.get("type") == "task.delete":
            command_identifier = message.get("command_id")
            payload = message.get("payload")
            payload = payload if isinstance(payload, dict) else {}
            requested_root = payload.get("project_root")
            requested_task_id = payload.get("task_id")
            if not isinstance(command_identifier, str) or not command_identifier.strip():
                _write({"type": "command.rejected", "schema_version": 1, "reason": "command_id is required."})
                continue
            if command_identifier in seen_command_ids:
                _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "command_id has already been processed."})
                continue
            try:
                workspace_matches = isinstance(requested_root, str) and Path(requested_root).resolve() == root
            except (OSError, RuntimeError):
                workspace_matches = False
            if not workspace_matches:
                _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "project_root does not match the active runtime workspace."})
                continue
            if not isinstance(requested_task_id, str) or not requested_task_id.strip():
                _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "task_id is required."})
                continue
            seen_command_ids[command_identifier] = None
            if len(seen_command_ids) > MAX_SEEN_COMMAND_IDS:
                del seen_command_ids[next(iter(seen_command_ids))]
            try:
                deleted = TaskStore(root).delete_by_id(requested_task_id)
                if not deleted:
                    raise PersistenceError("Persisted task was not found in the workspace history.")
                _write({"type": "command.accepted", "schema_version": 1, "command_id": command_identifier, "accepted": True})
                _write({
                    "type": "task.deleted",
                    "schema_version": 1,
                    "event_id": f"{requested_task_id}:deleted:{command_identifier}",
                    "command_id": command_identifier,
                    "task_id": requested_task_id,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                })
            except Exception as exc:
                _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": str(exc)[:500]})
            continue
        if message.get("schema_version") == 1 and message.get("type") == "task.resume":
            command_identifier = message.get("command_id")
            payload = message.get("payload")
            payload = payload if isinstance(payload, dict) else {}
            requested_root = payload.get("project_root")
            requested_task_id = payload.get("task_id")
            if not isinstance(command_identifier, str) or not command_identifier.strip():
                _write({"type": "command.rejected", "schema_version": 1, "reason": "command_id is required."})
                continue
            if command_identifier in seen_command_ids:
                _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "command_id has already been processed."})
                continue
            try:
                workspace_matches = isinstance(requested_root, str) and Path(requested_root).resolve() == root
            except (OSError, RuntimeError):
                workspace_matches = False
            if not workspace_matches:
                _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "project_root does not match the active runtime workspace."})
                continue
            if not isinstance(requested_task_id, str) or not requested_task_id.strip():
                _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "task_id is required."})
                continue
            seen_command_ids[command_identifier] = None
            if len(seen_command_ids) > MAX_SEEN_COMMAND_IDS:
                del seen_command_ids[next(iter(seen_command_ids))]

            execution_id = None
            command_accepted = False
            identifier = requested_task_id
            try:
                persisted = next(
                    (item for item in TaskStore(root).list_recent(limit=100) if item[0] == requested_task_id),
                    None,
                )
                if persisted is None:
                    raise PersistenceError("Persisted task was not found in the recent resumable history.")
                _, persisted_state, _, _ = persisted
                if persisted_state.status.value == "completed":
                    raise PersistenceError("Completed tasks cannot be resumed.")
                execution_id = str(uuid.uuid4())
                _write({
                    "type": "command.accepted",
                    "schema_version": 1,
                    "command_id": command_identifier,
                    "accepted": True,
                    "task_id": identifier,
                })
                command_accepted = True
                _write({
                    "type": "task.created",
                    "schema_version": 1,
                    "event_id": f"{identifier}:{execution_id}:resumed",
                    "execution_id": execution_id,
                    "task_id": identifier,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "payload": {"title": persisted_state.task, "status": "running", "resumed": True},
                })
                for previous_event in persisted_state.events[-100:]:
                    _write({
                        "type": "core.event",
                        "schema_version": 1,
                        "event_id": f"{identifier}:{execution_id}:history:{previous_event.sequence}",
                        "execution_id": execution_id,
                        "task_id": identifier,
                        "timestamp": previous_event.timestamp,
                        "payload": {
                            "event_type": previous_event.event_type,
                            "message": previous_event.message,
                            "data": previous_event.data,
                            "sequence": previous_event.sequence,
                            "iteration": previous_event.iteration,
                            "restored": True,
                        },
                    })

                def forward_resumed_event(event: AgentEvent) -> None:
                    _write({
                        "type": "core.event",
                        "schema_version": 1,
                        "event_id": f"{identifier}:{execution_id}:{event.sequence}",
                        "execution_id": execution_id,
                        "task_id": identifier,
                        "timestamp": event.timestamp,
                        "payload": {
                            "event_type": event.event_type,
                            "message": event.message,
                            "data": event.data,
                            "sequence": event.sequence,
                            "iteration": event.iteration,
                            "resumed": True,
                        },
                    })

                resume_kwargs = {
                    "event_callback": forward_resumed_event,
                    "model_switch_approval_callback": lambda request: _approval(
                        identifier, execution_id, request, kind="model_switch"
                    ),
                }
                if payload.get("specialist_reassignment") is not None:
                    resume_kwargs["specialist_reassignment"] = payload["specialist_reassignment"]
                with cancellable(), checkpoints.session(root, persisted_state.task) as restore_point:
                    state = agent.resume(root, persisted_state.task, **resume_kwargs)
                    restore_point.status = state.status.value
                summary = state.events[-1].message if state.events else f"Task ended with status {state.status.value}."
                completed = state.status.value == "completed"
                _write({
                    "type": "task.completed" if completed else "task.failed",
                    "schema_version": 1,
                    "event_id": f"{identifier}:{execution_id}:terminal",
                    "execution_id": execution_id,
                    "task_id": identifier,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "payload": {
                        "result_summary": summary,
                        "message": summary,
                        "recoverable": state.status.value in {"failed", "max_iterations", "recovering", "running", "verifying", "resuming"},
                        "resumed": True,
                    },
                })
            except TaskCancelled:
                _write(_cancelled_event(identifier, execution_id))
            except (BrokenPipeError, EOFError):
                return 0
            except Exception as exc:
                if not command_accepted:
                    _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": str(exc)})
                if execution_id is not None:
                    _write({
                        "type": "task.failed",
                        "schema_version": 1,
                        "event_id": f"{identifier}:{execution_id}:resume-error",
                        "execution_id": execution_id,
                        "task_id": identifier,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "payload": {"message": str(exc), "recoverable": True, "resumed": True},
                    })
                _write({"type": "runtime.error", "schema_version": 1, "task_id": requested_task_id, "message": str(exc)})
            continue

        if message.get("schema_version") != 1 or message.get("type") != "task.submit":
            _write({
                "type": "command.rejected",
                "schema_version": 1,
                "command_id": message.get("command_id"),
                "reason": "Unsupported command. Expected task.submit.",
            })
            continue

        command_identifier = message.get("command_id")
        payload = message.get("payload")
        payload = payload if isinstance(payload, dict) else {}
        instruction = payload.get("instruction")
        requested_root = payload.get("project_root")
        if not isinstance(command_identifier, str) or not command_identifier.strip():
            _write({"type": "command.rejected", "schema_version": 1, "reason": "command_id is required."})
            continue
        try:
            workspace_matches = isinstance(requested_root, str) and Path(requested_root).resolve() == root
        except (OSError, RuntimeError):
            workspace_matches = False
        if not workspace_matches:
            _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "project_root does not match the active runtime workspace."})
            continue
        if not isinstance(instruction, str) or not instruction.strip():
            _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "instruction is required."})
            continue
        instruction = instruction.strip()
        raw_history = payload.get("history", [])
        if not isinstance(raw_history, list):
            raw_history = []
        conversation_history = [
            {"role": item["role"], "content": item["content"][:4000]}
            for item in raw_history[-16:]
            if isinstance(item, dict)
            and item.get("role") in {"user", "assistant"}
            and isinstance(item.get("content"), str)
        ]
        raw_editor = payload.get("active_editor")
        active_editor = None
        if isinstance(raw_editor, dict):
            editor_path = raw_editor.get("path")
            editor_content = raw_editor.get("content", "")
            if (isinstance(editor_path, str) and editor_path.strip()
                    and not Path(editor_path).is_absolute()
                    and ".." not in Path(editor_path).parts
                    and isinstance(editor_content, str)):
                active_editor = {
                    "path": editor_path.replace("\\", "/")[:500],
                    "content": editor_content[:16000],
                    "dirty": bool(raw_editor.get("dirty", False)),
                }
        if len(instruction) > MAX_INSTRUCTION_LENGTH:
            _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "instruction exceeds 8000 characters."})
            continue
        if command_identifier in seen_command_ids:
            _write({"type": "command.rejected", "schema_version": 1, "command_id": command_identifier, "reason": "command_id has already been processed."})
            continue
        seen_command_ids[command_identifier] = None
        if len(seen_command_ids) > MAX_SEEN_COMMAND_IDS:
            del seen_command_ids[next(iter(seen_command_ids))]

        identifier = task_id(instruction, root)
        execution_id = str(uuid.uuid4())
        _write({
            "type": "command.accepted",
            "schema_version": 1,
            "command_id": command_identifier,
            "accepted": True,
            "task_id": identifier,
        })
        _write({
            "type": "task.created",
            "schema_version": 1,
            "event_id": f"{identifier}:{execution_id}:created",
            "execution_id": execution_id,
            "task_id": identifier,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "payload": {"title": instruction, "status": "running"},
        })

        # Classify before project indexing. Only general informational questions
        # use the no-tools chat route; all workspace and action requests retain
        # the existing AgentLoop, plan approval, and single AgentExecutor.
        intent = classify_intent(instruction)
        _write({
            "type": "core.event",
            "schema_version": 1,
            "event_id": f"{identifier}:{execution_id}:intent",
            "execution_id": execution_id,
            "task_id": identifier,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "payload": {
                "event_type": "intent_classified",
                "message": "Cognitive router classified the incoming request.",
                "data": {
                    "category": intent.category,
                    "confidence": intent.confidence,
                    "reason": intent.reason,
                    "requires_workspace": intent.requires_workspace,
                    "requires_approval": intent.requires_approval,
                },
            },
        })
        reply = conversational_reply(instruction) if intent.category == "conversation" else None
        if intent.category == "informational":
            try:
                reply = agent.answer_informational_question(
                    instruction, conversation_history=conversation_history
                )
            except Exception as exc:
                _write({
                    "type": "task.failed",
                    "schema_version": 1,
                    "event_id": f"{identifier}:{execution_id}:terminal-error",
                    "execution_id": execution_id,
                    "task_id": identifier,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "payload": {
                        "message": f"Não foi possível responder pela rota informacional: {type(exc).__name__}: {exc}",
                        "recoverable": True,
                        "intent": intent.category,
                    },
                })
                continue
        if reply is not None:
            recent_task_outcomes.append({
                "task": instruction,
                "status": "completed",
                "summary": reply,
                "kind": intent.category,
            })
            del recent_task_outcomes[:-20]
            _write({
                "type": "task.completed",
                "schema_version": 1,
                "event_id": f"{identifier}:{execution_id}:terminal",
                "execution_id": execution_id,
                "task_id": identifier,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "payload": {
                    "result_summary": reply,
                    "message": reply,
                    "conversation_only": intent.category == "conversation",
                    "informational_only": intent.category == "informational",
                    "intent": intent.category,
                    "planning_skipped": True,
                },
            })
            continue

        def forward_event(event: AgentEvent) -> None:
            _write({
                "type": "core.event",
                "schema_version": 1,
                "event_id": f"{identifier}:{execution_id}:{event.sequence}",
                "execution_id": execution_id,
                "task_id": identifier,
                "timestamp": event.timestamp,
                "payload": {
                    "event_type": event.event_type,
                    "message": event.message,
                    "data": event.data,
                    "sequence": event.sequence,
                    "iteration": event.iteration,
                },
            })

        try:
            with cancellable(), checkpoints.session(root, instruction) as restore_point:
                state = agent.run(
                    root,
                    instruction,
                    event_callback=forward_event,
                    conversation_history=conversation_history,
                    active_editor_context=active_editor,
                    approval_callback=lambda plan: _approval(identifier, execution_id, plan, kind="plan"),
                    high_risk_approval_callback=lambda plan: _approval(identifier, execution_id, plan, kind="high_risk"),
                    model_switch_approval_callback=lambda request: _approval(
                        identifier, execution_id, request, kind="model_switch"
                    ),
                    skill_approval_callback=lambda skill_ids: _skill_approval_valid(
                        root, approved_skill_fingerprints, list(skill_ids)
                    ),
                    specialist_approval_callback=lambda request: _approval(
                        identifier, execution_id, request, kind="specialist_dispatch"
                    ),
                )
                restore_point.status = state.status.value
            recent_task_outcomes.append(_task_outcome_from_state(instruction, state))
            del recent_task_outcomes[:-20]
            reported = [event for event in state.events
                        if event.event_type not in {"execution_report", "skill_outcome"}]
            causes = [event for event in reported
                      if re.search(r"fail|error|reject|denied|blocked|violation|stall", event.event_type)]
            result_summary = (
                reported[-1].message + (f" Causa: {causes[-1].message}" if causes and causes[-1] is not reported[-1] else "")
                if reported
                else f"Task ended with status {state.status.value}."
            )
            _write({
                "type": "task.completed" if state.status.value == "completed" else "task.failed",
                "schema_version": 1,
                "event_id": f"{identifier}:{execution_id}:terminal",
                "execution_id": execution_id,
                "task_id": identifier,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "payload": {
                    "result_summary": result_summary,
                    "message": result_summary,
                    "recoverable": state.status.value in {"failed", "max_iterations"},
                },
            })
        except TaskCancelled:
            _write(_cancelled_event(identifier, execution_id))
        except (BrokenPipeError, EOFError):
            return 0
        except Exception as exc:
            recent_task_outcomes.append({
                "instruction": instruction[:180], "status": "failed",
                "changed_paths": [], "readback_paths": [],
            })
            del recent_task_outcomes[:-20]
            _write({
                "type": "task.failed",
                "schema_version": 1,
                "event_id": f"{identifier}:{execution_id}:terminal-error",
                "execution_id": execution_id,
                "task_id": identifier,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "payload": {"message": str(exc), "recoverable": True},
            })
            _write({
                "type": "runtime.error",
                "schema_version": 1,
                "task_id": identifier,
                "message": str(exc),
            })
