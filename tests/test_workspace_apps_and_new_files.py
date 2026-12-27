import json
import sys
from pathlib import Path

from kardecagent import studio_protocol
from kardecagent.agent.loop import AgentLoop, _deterministic_simple_file_plan
from kardecagent.agent.persistence import TaskState
from kardecagent.config import Settings
from kardecagent.llm.client import LLMResponse
from kardecagent.tools import mcp
from kardecagent.tools.mcp import call_app_tool, list_app_tools

HISTORY = [{"role": "user", "content": "coloque uma calculadora no loucura.py"}]

SERVER = """
import json, sys
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    method = message["method"]
    result = {}
    if method == "tools/list":
        result = {"tools": [{"name": "eco", "inputSchema": {"properties": {"texto": {}}}}]}
    if method == "tools/call":
        result = {"content": [{"type": "text", "text": message["params"]["arguments"]["texto"]}]}
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
"""


def test_new_file_request_never_targets_a_file_from_history():
    task = "quero que voce crie um novo arquivo e coloque o codigo da calculadora dentro dele"
    assert _deterministic_simple_file_plan(task, HISTORY) is None


class Unformatted:
    def chat(self, messages):
        return LLMResponse('{"task": "x", "current_state": "need to look"}', {})


def test_creation_survives_a_model_that_cannot_format_a_plan(tmp_path: Path):
    task = "crie um novo arquivo com uma calculadora em python"
    plan = AgentLoop(Unformatted(), Settings())._create_plan(tmp_path, task, TaskState(task, str(tmp_path)))
    assert "arquivo(s) novo(s)" in plan.steps[0]


def test_configured_app_can_be_listed_and_called(tmp_path: Path, monkeypatch):
    (tmp_path / "server.py").write_text(SERVER, encoding="utf-8")
    config = tmp_path / "mcp.json"
    config.write_text(json.dumps({"mcpServers": {"demo": {
        "command": sys.executable, "args": [str(tmp_path / "server.py")]}}}), encoding="utf-8")
    monkeypatch.setenv("KARDECAGENT_MCP_CONFIG", str(config))
    assert list_app_tools("demo")["tools"][0]["name"] == "eco"
    assert call_app_tool("demo", "eco", {"texto": "ola"})["untrusted_output"] == "ola"


def test_builtin_skills_need_no_manual_activation(tmp_path: Path):
    assert studio_protocol._skill_approval_valid(tmp_path, {}, ["python-engineering"])


def test_app_stays_connected_between_calls(tmp_path: Path, monkeypatch):
    (tmp_path / "server.py").write_text(SERVER.replace('message["params"]["arguments"]["texto"]', 'str(os.getpid())')
                                        .replace("import json, sys", "import json, os, sys"), encoding="utf-8")
    config = tmp_path / "mcp.json"
    config.write_text(json.dumps({"mcpServers": {"pid": {
        "command": sys.executable, "args": [str(tmp_path / "server.py")]}}}), encoding="utf-8")
    monkeypatch.setenv("KARDECAGENT_MCP_CONFIG", str(config))
    first = call_app_tool("pid", "eco", {})["untrusted_output"]
    assert call_app_tool("pid", "eco", {})["untrusted_output"] == first
    mcp.close_apps()
    assert call_app_tool("pid", "eco", {})["untrusted_output"] != first
    mcp.close_apps()
