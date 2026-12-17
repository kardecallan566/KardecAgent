from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx


@dataclass(frozen=True)
class OllamaRecoveryResult:
    started: bool
    already_running: bool
    executable_found: bool
    detail: str


class OllamaServiceManager:
    """Starts a local Ollama daemon only after a connection-refused failure."""

    def __init__(self, base_url: str, *, startup_timeout: float = 12.0,
                 poll_interval: float = 0.25, popen=None) -> None:
        self.base_url = base_url.rstrip("/")
        self.startup_timeout = max(0.5, float(startup_timeout))
        self.poll_interval = max(0.05, float(poll_interval))
        self._popen = popen or subprocess.Popen
        self._process = None

    def _is_local(self) -> bool:
        parsed = urlparse(self.base_url)
        return parsed.scheme in {"http", "https"} and parsed.hostname in {
            "127.0.0.1", "localhost", "::1"
        }

    @staticmethod
    def _find_executable() -> str | None:
        located = shutil.which("ollama")
        if located:
            return located
        if os.name == "nt":
            candidates = []
            local_app_data = os.environ.get("LOCALAPPDATA")
            program_files = os.environ.get("ProgramFiles")
            program_files_x86 = os.environ.get("ProgramFiles(x86)")
            if local_app_data:
                candidates.append(Path(local_app_data) / "Programs" / "Ollama" / "ollama.exe")
            if program_files:
                candidates.append(Path(program_files) / "Ollama" / "ollama.exe")
            if program_files_x86:
                candidates.append(Path(program_files_x86) / "Ollama" / "ollama.exe")
            for candidate in candidates:
                if candidate.is_file():
                    return str(candidate)
        return None

    def _healthy(self, timeout: float = 0.5) -> bool:
        try:
            response = httpx.get(f"{self.base_url}/api/tags", timeout=timeout)
            response.raise_for_status()
            return True
        except (httpx.HTTPError, OSError):
            return False

    def ensure_running(self) -> OllamaRecoveryResult:
        if not self._is_local():
            return OllamaRecoveryResult(False, False, False,
                                        "Automatic startup is restricted to localhost Ollama endpoints.")
        if self._healthy():
            return OllamaRecoveryResult(False, True, True, "Ollama API is already responding.")
        executable = self._find_executable()
        if not executable:
            return OllamaRecoveryResult(False, False, False,
                                        "Ollama executable was not found in PATH.")
        if self._process is None or self._process.poll() is not None:
            options = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "close_fds": True,
            }
            if os.name == "nt":
                options["creationflags"] = (
                    getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                )
            try:
                self._process = self._popen([executable, "serve"], **options)
            except OSError as exc:
                return OllamaRecoveryResult(False, False, True,
                                            f"Could not start Ollama: {type(exc).__name__}: {exc}")
        deadline = time.monotonic() + self.startup_timeout
        while time.monotonic() < deadline:
            if self._healthy():
                return OllamaRecoveryResult(True, False, True,
                                            "Ollama started and its API became ready.")
            if self._process is not None and self._process.poll() is not None:
                return OllamaRecoveryResult(False, False, True,
                                            "Ollama process exited before the API became ready.")
            time.sleep(self.poll_interval)
        return OllamaRecoveryResult(False, False, True,
                                    f"Ollama did not become ready within {self.startup_timeout:g} seconds.")
