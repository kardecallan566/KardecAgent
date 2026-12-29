"""Keep planning focused on the current request and on what it points at."""
from __future__ import annotations

import re
from pathlib import Path

_REFERENTIAL = re.compile(
    r"\b(isso|isto|aquilo|ess[ea]s?|est[ea]s?|anterior|acima|mesm[oa]|continu\w+|de novo|novamente|"
    r"o plano|that|this|it|previous|again)\b", re.IGNORECASE)
_TRACEBACK = re.compile(r"Traceback \(most recent call last\)|File \"[^\"]+\", line \d+")
_MENTION = re.compile(r"(?<![\w@])@((?:[\w.-]+/)*[\w.-]+/?)(?:#([A-Za-z_]\w*))?")


def relevant_history(task: str, history: list[dict] | None) -> list[dict]:
    """Old turns help only when the request points back at them.

    A pasted traceback carries its own context, so old turns are dropped.
    """
    if not history or _TRACEBACK.search(task) or not _REFERENTIAL.search(task):
        return []
    return history


def _definition(text: str, name: str) -> str:
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if re.search(
        rf"\b(def|class|function|fn|const|let|func|interface|type)\s+{re.escape(name)}\b", line)), None)
    if start is None:
        return text[:2500]
    indent = len(lines[start]) - len(lines[start].lstrip())
    end = start + 1
    while end < len(lines) and end - start < 80:
        line = lines[end]
        if line.strip() and len(line) - len(line.lstrip()) <= indent and not line.lstrip().startswith(("}", ")")):
            break
        end += 1
    return "\n".join(lines[start:end])


def mentioned_context(root: Path, task: str) -> dict[str, str]:
    """Contents of what the user marked with @file, @folder/ or @file#function."""
    result: dict[str, str] = {}
    base = root.resolve()
    for relative, symbol in _MENTION.findall(task)[:6]:
        path = (base / relative.rstrip(".")).resolve()
        if base not in path.parents or re.search(r"^\.env|\.(pem|key)$|^id_", path.name):
            continue
        key = relative + (f"#{symbol}" if symbol else "")
        try:
            if path.is_dir():
                result[key] = "\n".join(sorted(p.name + ("/" if p.is_dir() else "") for p in path.iterdir())[:60])
            elif path.is_file() and path.stat().st_size <= 200_000:
                text = path.read_text(encoding="utf-8")
                result[key] = (_definition(text, symbol) if symbol else text)[:2500]
        except (OSError, UnicodeError):
            continue
    return result


FOCUSED_PREFIX = "Correção focada em "
_FIX = re.compile(
    r"\b(corrij\w*|corrig\w*|corre[cç][aã]o|arrum\w*|resolv\w*|consert\w*|fix)\b|n[aã]o (?:est[aá] )?funciona\w*",
    re.IGNORECASE)
_NAMED_FILE = re.compile(r"(?<![\w.])([\w-]+\.(?:py|jsx?|tsx?|rs|go|java|cs|html|css))(?!\w)")
_OTHER_WORK = re.compile(r"\b(cri\w+|adicion\w*|implement\w*|novos?|novas?|testes?|refator\w*|add|create)\b", re.IGNORECASE)


def _project_files_named(text: str, files: list[str]) -> list[str]:
    names = {match.lower() for match in _NAMED_FILE.findall(text.replace("\\", "/"))}
    return [path for path in files if path.replace("\\", "/").rsplit("/", 1)[-1].lower() in names]


def focused_fix_target(root: Path, task: str, files: list[str], history: list[dict] | None = None) -> str | None:
    """The single project file a bug-fix request is about, if there is exactly one."""
    request = task.split("Traceback")[0]
    if not (_FIX.search(request) or _TRACEBACK.search(task)) or _OTHER_WORK.search(request):
        return None
    # A traceback also names library files: only files of this project count.
    found = _project_files_named(task, files)
    if not found and not _NAMED_FILE.search(task) and _REFERENTIAL.search(request):
        found = _project_files_named(previous_request(history, task), files)
    return found[0] if len(found) == 1 else None


def previous_request(history: list[dict] | None, task: str, files: list[str] | None = None) -> str:
    """The latest earlier user message that names a file."""
    for item in reversed(history or []):
        content = str(item.get("content", ""))
        if item.get("role") == "user" and content.strip() != task.strip() and _NAMED_FILE.search(content):
            return content
    return ""


def planning_memory(memory: dict, files: list[str]) -> dict:
    """Project decisions without the unfinished work of earlier requests.

    Old pending milestones made small models keep editing files from old tasks.
    """
    names = {str(path).replace("\\", "/").rsplit("/", 1)[-1].lower() for path in files}
    # Same shape as the stored memory, so consumers keep working.
    def text_of(item) -> str:
        return str(item.get("text", item) if isinstance(item, dict) else item)

    result = dict(memory)
    result["milestones"] = []
    # A criterion tied to a file belongs to the request that created it.
    result["acceptance_criteria"] = [
        item for item in memory.get("acceptance_criteria", []) or []
        if not _NAMED_FILE.search(text_of(item))
    ][-5:]
    for key in ("requirements", "decisions"):
        result[key] = [
            item for item in memory.get(key, []) or []
            if all(name.lower() in names for name in _NAMED_FILE.findall(text_of(item)))
        ][-5:]
    return result


def project_conventions(root: Path) -> str:
    """Short rules the team keeps in KARDEC.md (or AGENTS.md) at the project root."""
    for name in ("KARDEC.md", "AGENTS.md"):
        path = root / name
        try:
            if path.is_file() and not path.is_symlink() and path.stat().st_size <= 100_000:
                return path.read_text(encoding="utf-8")[:2000]
        except (OSError, UnicodeError):
            continue
    return ""


CREATE_PREFIX = "Criação focada em "
_CREATE_FILE = re.compile(
    r"\b(?:crie|criar|cria|create)\s+(?:o\s+|um\s+|a\s+|the\s+)?(?:nov[oa]\s+|new\s+)?(?:arquivo|file)\s+[`'\"]?"
    r"((?:[\w-]+/)*[\w-]+\.\w+)", re.IGNORECASE)


def focused_target(summary: str) -> str | None:
    for prefix in (FOCUSED_PREFIX, CREATE_PREFIX):
        if summary.startswith(prefix):
            return summary[len(prefix):]
    return None


def focused_creation_target(root: Path, task: str) -> str | None:
    """One new file that only refers to existing ones: "crie README.md explicando calc.py"."""
    match = _CREATE_FILE.search(task)
    if not match or (root / match[1]).exists():
        return None
    others = [name for name in re.findall(r"(?<![\w./])((?:[\w-]+/)*[\w-]+\.(?:py|jsx?|tsx?|md|json|html|css))(?!\w)", task)
              if name != match[1]]
    # A second file that does not exist yet is a second deliverable.
    return match[1] if others and all((root / name).is_file() for name in others) else None
