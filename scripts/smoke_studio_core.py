"""Smoke-test the packaged Studio Core JSONL handshake on the build host."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class _FakeOllama(BaseHTTPRequestHandler):
    """Just enough of Ollama for one small task."""

    def log_message(self, *args) -> None:
        pass

    def _send(self, data: dict) -> None:
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self._send({"models": [{"name": "qwen3.5:2b"}]})

    def do_POST(self) -> None:
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        if self.path != "/api/chat":
            return self._send({"model_info": {}})
        if "findings" in request["messages"][0]["content"]:
            content = json.dumps({"status": "pass", "summary": "ok", "findings": []})
        else:
            content = json.dumps({"tool": "write_file", "plan_step": 1, "arguments": {
                "path": "soma.py", "content": "def soma(a, b):\n    return a + b\n"}})
        self._send({"message": {"role": "assistant", "content": content}, "done": True, "done_reason": "stop"})


def check_evaluation(command: list[str], folder: str) -> None:
    """Run a real task the way the Studio does, with its stdin pipe held open.

    Subprocesses once failed on Windows with "WinError 6" only in this mode.
    """
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOllama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    report = Path(folder) / "report.md"
    process = subprocess.Popen(
        [*command, "evaluate", "--json", "--only", "criar-funcao", "--model", "qwen3.5:2b",
         "--timeout", "120", "--output", str(report)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        encoding="utf-8", errors="replace",
        env={**os.environ, "KARDECAGENT_OLLAMA_BASE_URL": f"http://127.0.0.1:{server.server_port}",
             "PYTHONUTF8": "1"},
    )
    events: list[dict] = []

    def read() -> None:
        for line in process.stdout:
            events.append(json.loads(line))

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        reader.join(timeout=180)
        finished = [item for item in events if item.get("type") == "task_finished"]
        if not finished or not finished[0]["passed"]:
            detail = report.read_text(encoding="utf-8") if report.is_file() else process.stderr.read()
            raise SystemExit(f"Evaluation smoke test failed:\n{detail[-6000:]}")
        print("Evaluation smoke test OK:", finished[0]["verdict"].encode("ascii", "replace").decode())
    finally:
        process.kill()
        process.wait(timeout=10)
        server.shutdown()


def main() -> int:
    if sys.argv[1] == "--module":
        with tempfile.TemporaryDirectory() as folder:
            check_evaluation([sys.executable, "-m", "kardecagent.cli"], folder)
        return 0
    executable = Path(sys.argv[1]).resolve()
    if not executable.is_file():
        raise SystemExit(f"Core executable not found: {executable}")

    with tempfile.TemporaryDirectory(prefix="kardecagent-studio-smoke-") as project:
        process = subprocess.Popen(
            [str(executable), "studio", "--project", project],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        messages: queue.Queue[str | None] = queue.Queue()

        def read_first_line() -> None:
            assert process.stdout is not None
            messages.put(process.stdout.readline())

        reader = threading.Thread(target=read_first_line, daemon=True)
        reader.start()
        try:
            try:
                line = messages.get(timeout=45)
            except queue.Empty:
                stderr = ""
                if process.poll() is not None and process.stderr is not None:
                    stderr = process.stderr.read()
                raise SystemExit(f"Core did not emit runtime.ready within 45 seconds. {stderr}")
            if not line:
                stderr = process.stderr.read() if process.stderr is not None else ""
                raise SystemExit(f"Core exited before the handshake. {stderr}")
            message = json.loads(line)
            if message.get("type") != "runtime.ready" or message.get("schema_version") != 1:
                raise SystemExit(f"Unexpected Core handshake: {message!r}")
            print("Packaged Core handshake OK:", json.dumps(message, ensure_ascii=False))
        finally:
            if process.stdin is not None:
                process.stdin.close()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            if process.stdout is not None:
                process.stdout.close()
            if process.stderr is not None:
                process.stderr.close()
    with tempfile.TemporaryDirectory() as folder:
        check_evaluation([str(executable)], folder)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
