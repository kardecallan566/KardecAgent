"""Minimal MCP (Model Context Protocol) client for apps configured by the user.

Apps live in ~/.kardecagent/mcp.json, never inside a project: a repository must
not be able to choose which programs run on this machine.

    {"mcpServers": {"name": {"command": "npx", "args": ["..."], "env": {}}}}
"""
from __future__ import annotations

import atexit
import json
import os
import queue
import shutil
import subprocess
import threading
from pathlib import Path

from .terminal import command_environment


class AppError(RuntimeError):
    pass


def config_path() -> Path:
    return Path(os.getenv("KARDECAGENT_MCP_CONFIG") or Path.home() / ".kardecagent" / "mcp.json")


def configured_apps() -> dict[str, dict]:
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
        servers = data.get("mcpServers", {})
        return {name: item for name, item in servers.items()
                if isinstance(item, dict) and isinstance(item.get("command"), str)}
    except (OSError, ValueError, AttributeError):
        return {}


class _Connection:
    """One running app. Kept alive so stateful apps (a browser, a memory) keep their state."""

    def __init__(self, app: str, server: dict, timeout: float) -> None:
        self.app, self.signature, self.counter = app, json.dumps(server, sort_keys=True), 0
        command = shutil.which(server["command"]) or server["command"]
        env = {**command_environment(), **{k: str(v) for k, v in (server.get("env") or {}).items()}}
        try:
            self.process = subprocess.Popen(
                [command, *map(str, server.get("args") or [])], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", env=env)
        except OSError as exc:
            raise AppError(f"Could not start app {app!r}: {exc}") from exc
        self.lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "kardecagent", "version": "1"}}, timeout)
        self.send({"method": "notifications/initialized"})

    def _read(self) -> None:
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def send(self, message: dict) -> None:
        try:
            self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            self.process.stdin.flush()
        except (OSError, ValueError) as exc:
            raise AppError(f"App {self.app!r} closed the connection: {exc}") from exc

    def request(self, method: str, params: dict, timeout: float) -> dict:
        self.counter += 1
        identifier = self.counter
        self.send({"id": identifier, "method": method, "params": params})
        while True:
            try:
                line = self.lines.get(timeout=timeout)
            except queue.Empty:
                raise AppError(f"App {self.app!r} did not answer in {timeout:.0f}s.") from None
            if line is None:
                raise AppError(f"App {self.app!r} exited without answering.")
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") == identifier and "method" not in message:
                if "error" in message:
                    raise AppError(str(message["error"])[:500])
                return message.get("result") or {}

    def close(self) -> None:
        if self.process.poll() is not None:
            return
        if os.name == "nt":  # npx starts a child process that kill() would leave behind
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.process.pid)],
                           capture_output=True, stdin=subprocess.DEVNULL)
        else:
            self.process.kill()
        self.process.wait()


_connections: dict[str, _Connection] = {}


def close_apps() -> None:
    for connection in list(_connections.values()):
        connection.close()
    _connections.clear()


atexit.register(close_apps)


def _session(app: str, method: str, params: dict, timeout: float) -> dict:
    server = configured_apps().get(app)
    if server is None:
        raise AppError(f"Unknown app {app!r}. Configure it in {config_path()}.")
    connection = _connections.get(app)
    if connection and (connection.process.poll() is not None
                       or connection.signature != json.dumps(server, sort_keys=True)):
        connection.close()
        connection = None
    try:
        if connection is None:
            connection = _connections[app] = _Connection(app, server, timeout)
        return connection.request(method, params, timeout)
    except BaseException:
        # Also on cancel: a half-read answer must not reach the next call.
        broken = _connections.pop(app, None)
        if broken:
            broken.close()
        raise


def list_app_tools(app: str | None = None, timeout: float = 30.0) -> dict:
    """Without an app: the configured names. With one: its tools and parameters."""
    if not app:
        return {"apps": sorted(configured_apps())}
    tools = _session(app, "tools/list", {}, timeout).get("tools", [])
    return {"app": app, "tools": [
        {"name": item.get("name"), "description": str(item.get("description", ""))[:200],
         "parameters": sorted(((item.get("inputSchema") or {}).get("properties") or {}))}
        for item in tools[:30] if isinstance(item, dict)
    ]}


def call_app_tool(app: str, tool: str, arguments: dict | None = None, timeout: float = 60.0) -> dict:
    result = _session(app, "tools/call", {"name": tool, "arguments": arguments or {}}, timeout)
    text = "\n".join(str(item.get("text", "")) for item in result.get("content", [])
                     if isinstance(item, dict) and item.get("type") == "text")
    return {"app": app, "tool": tool, "is_error": bool(result.get("isError")),
            "untrusted_output": text[:4000]}
