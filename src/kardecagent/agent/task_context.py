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
_FIX = re.compile(r"\b(corrij\w*|corrig\w*|arrum\w*|resolv\w*|consert\w*|fix)\b", re.IGNORECASE)
_NAMED_FILE = re.compile(r"(?<![\w.])([\w-]+\.(?:py|jsx?|tsx?|rs|go|java|cs|html|css))(?!\w)")
_OTHER_WORK = re.compile(r"\b(cri\w+|adicion\w*|implement\w*|novos?|novas?|testes?|refator\w*|add|create)\b", re.IGNORECASE)


def focused_fix_target(root: Path, task: str, files: list[str]) -> str | None:
    """The single project file a bug-fix request is about, if there is exactly one."""
    request = task.split("Traceback")[0]
    if not (_FIX.search(request) or _TRACEBACK.search(task)) or _OTHER_WORK.search(request):
        return None
    names = {match.lower() for match in _NAMED_FILE.findall(task.replace("\\", "/"))}
    # A traceback also names library files: only files of this project count.
    found = [path for path in files if path.replace("\\", "/").rsplit("/", 1)[-1].lower() in names]
    return found[0] if len(found) == 1 else None
