"""Minimal MCP (Model Context Protocol) client for apps configured by the user.

Apps live in ~/.kardecagent/mcp.json, never inside a project: a repository must
not be able to choose which programs run on this machine.

    {"mcpServers": {"name": {"command": "npx", "args": ["..."], "env": {}}}}
"""
from __future__ import annotations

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


def _session(app: str, method: str, params: dict, timeout: float) -> dict:
    server = configured_apps().get(app)
    if server is None:
        raise AppError(f"Unknown app {app!r}. Configure it in {config_path()}.")
    command = shutil.which(server["command"]) or server["command"]
    env = {**command_environment(), **{k: str(v) for k, v in (server.get("env") or {}).items()}}
    try:
        process = subprocess.Popen(
            [command, *map(str, server.get("args") or [])], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", env=env,
        )
    except OSError as exc:
        raise AppError(f"Could not start app {app!r}: {exc}") from exc
    lines: queue.Queue = queue.Queue()

    def read() -> None:
        for line in process.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=read, daemon=True).start()

    def send(message: dict) -> None:
        process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        process.stdin.flush()

    def receive(identifier: int) -> dict:
        while True:
            try:
                line = lines.get(timeout=timeout)
            except queue.Empty:
                raise AppError(f"App {app!r} did not answer in {timeout:.0f}s.") from None
            if line is None:
                raise AppError(f"App {app!r} exited without answering.")
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") == identifier:
                if "error" in message:
                    raise AppError(str(message["error"])[:500])
                return message.get("result") or {}

    try:
        send({"id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "kardecagent", "version": "1"}}})
        receive(1)
        send({"method": "notifications/initialized"})
        send({"id": 2, "method": method, "params": params})
        return receive(2)
    except (BrokenPipeError, OSError) as exc:
        raise AppError(f"App {app!r} closed the connection: {exc}") from exc
    finally:
        process.kill()
        process.wait()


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
