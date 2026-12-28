from __future__ import annotations

import contextlib
import os
import re
import shlex
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CommandResult:
    command: str
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False


@dataclass(frozen=True)
class ParsedCommand:
    argv: tuple[str, ...]
    executable: str

from .. import cancellation

_SECRET_ENV_NAME = re.compile(
    r"(?:^|_)(?:TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_KEY|PRIVATE_KEY|CREDENTIALS?)(?:_|$)",
    re.IGNORECASE,
)


def command_environment() -> dict[str, str]:
    """Environment for agent commands, without variables that look like secrets.

    KARDECAGENT_ENV_PASSTHROUGH is a comma-separated list of names to keep.
    """
    keep = {name.strip().upper() for name in os.getenv("KARDECAGENT_ENV_PASSTHROUGH", "").split(",")}
    return {
        name: value for name, value in os.environ.items()
        if name.upper() in keep or not _SECRET_ENV_NAME.search(name)
    }


MAX_OUTPUT_BYTES = 20_000_000


DEFAULT_ALLOWED_COMMANDS = {
    "python", "python3", "py", "pip", "pip3",
    "pytest", "ruff", "mypy",
    "node", "npm", "pnpm", "yarn", "npx",
    "tsc", "eslint", "prettier", "cargo", "git", "go", "dotnet", "mvn",
}

# These executables would turn the terminal into a general-purpose shell.
# They are intentionally not part of the development-command allowlist.
SHELL_EXECUTABLES = {
    "cmd", "command", "powershell", "pwsh", "bash", "sh", "zsh",
    "fish", "wsl", "busybox",
}

# Shell syntax is rejected even when it appears after an otherwise allowed
# executable. This prevents the old "first token is allowed" bypass.
SHELL_OPERATORS = {
    ";", "&", "|", "||", "&&", ">", ">>", "<", "<<",
}

MAX_COMMAND_CHARS = 4_000


def _scan_shell_syntax(command: str) -> bool:
    """Return True when shell operators are present outside quoted strings."""
    quote: str | None = None
    escaped = False
    i = 0
    while i < len(command):
        char = command[i]
        if escaped:
            escaped = False
            i += 1
            continue
        if char == "^" and quote is None:
            # Windows cmd escaping is itself shell syntax; reject it rather
            # than attempting to emulate cmd.exe parsing.
            return True
        if char in {'"', "'"}:
            if quote is None:
                quote = char
            elif quote == char:
                quote = None
            i += 1
            continue
        if quote is None:
            if command.startswith("&&", i) or command.startswith("||", i):
                return True
            if char in {";", "&", "|", ">", "<"}:
                return True
        i += 1
    return quote is not None


def _command_executable(command: str) -> str | None:
    parsed = parse_command(command)
    return parsed.executable if parsed else None


def parse_command(command: str) -> ParsedCommand | None:
    """Parse one argv-only command without invoking a shell.

    The parser deliberately rejects shell operators, unclosed quotes, and
    empty commands. Quoted arguments remain ordinary argv values.
    """
    if not isinstance(command, str):
        return None
    command = command.strip()
    if not command or len(command) > MAX_COMMAND_CHARS:
        return None
    if _scan_shell_syntax(command):
        return None
    try:
        parts = shlex.split(command, posix=False)
    except ValueError:
        return None
    if not parts:
        return None

    executable = parts[0].strip('"').strip("'").lower()
    executable = executable.rsplit("\\", 1)[-1].rsplit("/", 1)[-1]
    if executable.endswith(".exe"):
        executable = executable[:-4]
    argv = tuple(_strip_outer_quotes(part) for part in parts)
    return ParsedCommand(argv, executable)


def _strip_outer_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1]
    return value


BLOCKED_COMMANDS = {
    "format", "rmdir", "del", "rd", "erase", "shutdown", "reboot",
    "diskpart", "mkfs", "dd", "rm", "kill", "pkill",
}


def is_command_blocked(command: str) -> bool:
    parsed = parse_command(command)
    if parsed is None:
        return True
    return parsed.executable in (SHELL_EXECUTABLES | BLOCKED_COMMANDS)


def is_command_allowed(command: str, allowed_commands: set[str] | None = None) -> bool:
    parsed = parse_command(command)
    if parsed is None or is_command_blocked(command):
        return False
    allowed = allowed_commands or DEFAULT_ALLOWED_COMMANDS
    return parsed.executable in {item.lower().removesuffix(".exe") for item in allowed}


def run_command(
    root: Path,
    command: str,
    *,
    timeout: float = 120.0,
    max_output_chars: int = 20_000,
    allowed_commands: set[str] | None = None,
) -> CommandResult:
    parsed = parse_command(command)
    if parsed is None or not is_command_allowed(command, allowed_commands):
        raise PermissionError(
            "Command rejected by terminal policy. "
            "Only approved development commands without shell syntax are allowed."
        )

    # Output goes to files so a chatty program cannot exhaust memory.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        process = subprocess.Popen(
            list(parsed.argv), cwd=root, shell=False, env=command_environment(),
            stdin=subprocess.DEVNULL, stdout=out, stderr=err,
            start_new_session=os.name != "nt",
        )
        deadline = time.monotonic() + timeout
        stopped = ""
        try:
            while process.poll() is None:
                cancellation.raise_if_cancelled()
                if time.monotonic() > deadline:
                    stopped = "timeout"
                elif os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size > MAX_OUTPUT_BYTES:
                    stopped = "output"
                if stopped:
                    break
                time.sleep(0.05)
        finally:
            _stop_tree(process)

        def tail(handle) -> str:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - max_output_chars * 4))
            return handle.read().decode("utf-8", errors="replace").replace("\r\n", "\n")[-max_output_chars:]

        stdout, stderr = tail(out), tail(err)
    if stopped == "output":
        stderr = (stderr + "\nComando interrompido: saída grande demais.")[-max_output_chars:]
    return CommandResult(
        command, -1 if stopped else process.returncode, stdout, stderr, stopped == "timeout")


def _stop_tree(process: subprocess.Popen) -> None:
    """Stop the command and whatever it started."""
    if os.name == "nt":
        if process.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)],
                           capture_output=True, stdin=subprocess.DEVNULL)
    else:
        # The group may outlive the parent, so signal it even after exit.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
    process.wait()
