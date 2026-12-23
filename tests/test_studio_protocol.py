import io
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from kardecagent import studio_protocol
from kardecagent.agent.state import AgentEvent, TaskStatus


def test_read_message_rejects_oversized_line_and_recovers(monkeypatch):
    monkeypatch.setattr(
        studio_protocol.sys,
        "stdin",
        io.StringIO("x" * (studio_protocol.MAX_MESSAGE_BYTES + 10) + "\n{}\n"),
    )
    with pytest.raises(studio_protocol.StudioProtocolError, match="64 KiB"):
        studio_protocol._read_message()
    assert studio_protocol._read_message() == {}


def test_read_message_allows_bounded_large_rename_preview(monkeypatch):
    command = {
        "type": "editor.rename.preview",
        "schema_version": 1,
        "command_id": "rename-preview",
        "payload": {"source": "x" * (studio_protocol.MAX_MESSAGE_BYTES + 100)},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + chr(10)))
    message = studio_protocol._read_message()
    assert message["type"] == "editor.rename.preview"
    assert len(message["payload"]["source"]) == studio_protocol.MAX_MESSAGE_BYTES + 100


def test_write_compacts_oversized_event(monkeypatch):
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)
    studio_protocol._write({
        "type": "core.event",
        "payload": {"data": {"large": "x" * studio_protocol.MAX_EVENT_BYTES}},
    })
    encoded = output.getvalue().strip()
    message = json.loads(encoded)
    assert len(encoded.encode("utf-8")) <= studio_protocol.MAX_EVENT_BYTES
    assert message["payload"]["data"] == {"truncated": True}


def test_run_stdio_forwards_real_state_events_and_execution_identity(monkeypatch, tmp_path):
    command = {
        "type": "task.submit",
        "schema_version": 1,
        "command_id": "command-1",
        "payload": {"instruction": "inspect this project", "project_root": str(tmp_path)},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n" + json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)
    monkeypatch.setattr(studio_protocol, "_approval", lambda *args, **kwargs: True)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

        def __init__(self):
            self.calls = 0

        def run(self, root, instruction, *, event_callback, approval_callback, high_risk_approval_callback, **kwargs):
            self.calls += 1
            event_callback(AgentEvent(1, "plan_created", "Plan created", {"steps": 2}, sequence=1))
            return SimpleNamespace(status=TaskStatus.COMPLETED, events=[])

    fake_agent = FakeAgent()
    assert studio_protocol.run_stdio(Path(tmp_path), fake_agent) == 0
    assert fake_agent.calls == 1
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    ready = next(item for item in messages if item["type"] == "runtime.ready")
    created = next(item for item in messages if item["type"] == "task.created")
    core_event = next(item for item in messages if item["type"] == "core.event" and item.get("payload", {}).get("event_type") == "plan_created")
    terminal = next(item for item in messages if item["type"] == "task.completed")
    rejected = next(item for item in messages if item["type"] == "command.rejected")

    assert rejected["reason"] == "command_id has already been processed."
    assert ready["limits"]["max_concurrent_tasks"] == 1
    assert ready["limits"]["max_concurrent_subtasks"] == 1
    assert created["execution_id"]
    assert core_event["execution_id"] == created["execution_id"]
    assert terminal["execution_id"] == created["execution_id"]
    assert core_event["payload"]["event_type"] == "plan_created"


def test_run_stdio_restores_persisted_task_history_without_resuming(monkeypatch, tmp_path):
    persisted_state = SimpleNamespace(
        task="continue implementing the feature",
        status=TaskStatus.RUNNING,
        events=[AgentEvent(2, "plan_created", "Approved plan", {"plan": {"steps": ["Implement"]}}, sequence=1)],
    )
    fake_store = SimpleNamespace(
        list_recent=lambda limit: [("persisted-task-id", persisted_state, None, None)]
    )
    monkeypatch.setattr(studio_protocol, "TaskStore", lambda root: fake_store)
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(""))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(Path(tmp_path), FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    restored = next(item for item in messages if item["type"] == "task.created")
    restored_event = next(item for item in messages if item["type"] == "core.event")
    terminal = next(item for item in messages if item["type"] == "task.failed")

    assert restored["task_id"] == "persisted-task-id"
    assert restored["payload"]["restored"] is True
    ready = next(index for index, item in enumerate(messages) if item["type"] == "runtime.ready")
    restored_index = next(index for index, item in enumerate(messages) if item["type"] == "task.created")
    assert ready > restored_index, "runtime.ready must be emitted only after persisted task restoration"
    assert restored_event["payload"]["event_type"] == "plan_created"
    assert restored_event["payload"]["restored"] is True
    assert terminal["payload"]["recoverable"] is True
    assert "interrompida" in terminal["payload"]["message"].lower()


def test_run_stdio_resumes_a_persisted_task_and_streams_new_events(monkeypatch, tmp_path):
    persisted_state = SimpleNamespace(
        task="resume this task",
        status=TaskStatus.RUNNING,
        events=[AgentEvent(1, "plan_created", "Previously approved plan", {}, sequence=1)],
    )
    fake_store = SimpleNamespace(
        list_recent=lambda limit: [("persisted-task-id", persisted_state, None, None)]
    )
    monkeypatch.setattr(studio_protocol, "TaskStore", lambda root: fake_store)
    command = {
        "type": "task.resume",
        "schema_version": 1,
        "command_id": "resume-command",
        "payload": {"task_id": "persisted-task-id", "project_root": str(tmp_path)},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

        def resume(self, root, task, *, event_callback=None, model_switch_approval_callback=None):
            assert task == "resume this task"
            event = AgentEvent(2, "resume_started", "Resume started", {}, sequence=2)
            event_callback(event)
            return SimpleNamespace(
                status=TaskStatus.COMPLETED,
                events=[persisted_state.events[0], event],
            )

    assert studio_protocol.run_stdio(Path(tmp_path), FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    resumed = [item for item in messages if item["type"] == "task.created" and item.get("payload", {}).get("resumed")]
    assert len(resumed) == 1
    execution_id = resumed[0]["execution_id"]
    accepted = next(item for item in messages if item.get("command_id") == "resume-command")
    history_event = next(item for item in messages if item["type"] == "core.event" and item.get("execution_id") == execution_id and item["payload"].get("restored"))
    streamed = next(item for item in messages if item["type"] == "core.event" and item["payload"].get("resumed"))
    terminal = next(item for item in messages if item["type"] == "task.completed" and item.get("execution_id") == execution_id)

    assert accepted["type"] == "command.accepted"
    assert history_event["execution_id"] == execution_id
    assert history_event["payload"]["event_type"] == "plan_created"
    assert streamed["execution_id"] == execution_id
    assert streamed["payload"]["event_type"] == "resume_started"
    assert terminal["payload"]["resumed"] is True


def test_run_stdio_rejects_resume_for_unknown_persisted_task(monkeypatch, tmp_path):
    monkeypatch.setattr(
        studio_protocol,
        "TaskStore",
        lambda root: SimpleNamespace(list_recent=lambda limit: []),
    )
    command = {
        "type": "task.resume",
        "schema_version": 1,
        "command_id": "resume-missing",
        "payload": {"task_id": "missing-task", "project_root": str(tmp_path)},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(Path(tmp_path), FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    rejected = next(item for item in messages if item.get("command_id") == "resume-missing")

    assert rejected["type"] == "command.rejected"
    assert "not found" in rejected["reason"].lower()
    assert not any(item["type"] == "task.created" for item in messages)


def test_write_uses_ascii_safe_jsonl_while_preserving_unicode(monkeypatch):
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)
    studio_protocol._write({"type": "assistant.response", "payload": {"message": "ação concluída — café ☕"}})
    encoded = output.getvalue().strip()
    assert encoded.isascii()
    assert json.loads(encoded)["payload"]["message"] == "ação concluída — café ☕"




def test_repair_mojibake_preserves_unicode_and_fixes_corrupted_portuguese():
    assert studio_protocol._repair_mojibake("Hoje Ã© dia de aÃ§Ã£o.") == "Hoje é dia de ação."
    assert studio_protocol._repair_mojibake("Olá, você!") == "Olá, você!"


def test_local_date_context_uses_current_local_calendar_date():
    context = studio_protocol._local_date_context()
    now = studio_protocol.datetime.now().astimezone()
    assert context["date_pt_br"] == (
        f"{now.day:02d} de {studio_protocol._PT_MONTHS[now.month - 1]} de {now.year}"
    )
    assert context["iso_datetime"].endswith(("+00:00",)) or "T" in context["iso_datetime"]
    assert context["timezone"]



def test_chat_confirms_file_access_only_after_successful_workspace_read(monkeypatch, tmp_path):
    (tmp_path / "loucura.py").write_text("print('olá')\n", encoding="utf-8")
    command = {
        "type": "chat.message", "schema_version": 1, "command_id": "file-access-check",
        "payload": {"message": "Você consegue acessar o arquivo loucura.py?"},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeLLM:
        def chat(self, *args, **kwargs):
            raise AssertionError("A confirmação simples deve usar a leitura real, sem depender do modelo.")

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)
        llm = FakeLLM()

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    answer = next(item for item in messages if item["type"] == "assistant.response")
    assert "Sim. Consegui acessar loucura.py" in answer["payload"]["message"]



def test_repair_mojibake_handles_repeated_windows_1252_corruption():
    assert studio_protocol._repair_mojibake("Hoje ÃƒÂ© dia 01 de janeiro.") == "Hoje é dia 01 de janeiro."
    assert studio_protocol._repair_mojibake("nÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â£o tenho") == "não tenho"
    corrupted = "ExecuÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â§ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â£o"
    assert studio_protocol._repair_mojibake(corrupted) == "Execução"


def test_date_question_uses_local_clock_without_calling_model(monkeypatch, tmp_path):
    command = {
        "type": "chat.message", "schema_version": 1, "command_id": "date-question",
        "payload": {"message": "que dia é hoje?"},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeLLM:
        def chat(self, *args, **kwargs):
            raise AssertionError("A data deve vir do relógio local, não do modelo.")

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)
        llm = FakeLLM()

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    answer = next(item for item in messages if item["type"] == "assistant.response")
    assert answer["payload"]["message"] == "Hoje é " + studio_protocol._local_date_context()["date_pt_br"] + "."


def test_project_overview_returns_real_workspace_inventory(monkeypatch, tmp_path):
    (tmp_path / "README.md").write_text("# Projeto de teste\nUm app local.", encoding="utf-8")
    (tmp_path / "loucura.py").write_text("print('olá')\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("def main(): pass\n", encoding="utf-8")
    command = {
        "type": "chat.message", "schema_version": 1, "command_id": "project-overview",
        "payload": {"message": "oque tem nesse projeto?"},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeLLM:
        def chat(self, *args, **kwargs):
            raise AssertionError("O inventário do workspace deve ser respondido com dados reais.")

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)
        llm = FakeLLM()

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    answer = next(item for item in messages if item["type"] == "assistant.response")
    assert "Consegui acessar o workspace" in answer["payload"]["message"]
    assert "README.md" in answer["payload"]["message"]
    assert "src" in answer["payload"]["message"]
    assert "Resumo do README" in answer["payload"]["message"]


def test_chat_message_includes_real_workspace_tree_and_requested_file(monkeypatch, tmp_path):
    target = tmp_path / "loucura.py"
    target.write_text("def soma(a, b):\n    return a + b\n", encoding="utf-8")
    command = {
        "type": "chat.message",
        "schema_version": 1,
        "command_id": "chat-inspect-file",
        "payload": {
            "message": "Você consegue ver o que tem no arquivo loucura.py?",
            "active_editor": {"path": "loucura.py", "content": "def soma(a, b):\n    return a + b\n", "dirty": True},
        },
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeLLM:
        def chat(self, messages, temperature=0.3):
            context = json.loads(messages[1]["content"].split("JSON): ", 1)[1])
            assert "loucura.py" in context["project_files"]
            assert context["inspected_files"][0]["path"] == "loucura.py"
            assert "def soma" in context["inspected_files"][0]["content"]
            assert context["current_local_datetime"]["date_pt_br"]
            assert context["runtime_identity"]["assistant"] == "KardecAgent"
            assert context["runtime_identity"]["inference"] == "local"
            assert context["runtime_identity"]["active_model"] == "qwen3.5:4b"
            assert context["active_editor"]["path"] == "loucura.py"
            assert context["active_editor"]["dirty"] is True
            assert "def soma" in context["active_editor"]["content"]
            return SimpleNamespace(content="O arquivo define a função soma.")

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0, llm_model="qwen3.5:4b")
        llm = FakeLLM()

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    answer = next(item for item in messages if item["type"] == "assistant.response")
    assert "função soma" in answer["payload"]["message"]


def test_run_stdio_emits_heartbeat_while_agent_execution_is_blocked(monkeypatch, tmp_path):
    monkeypatch.setattr(studio_protocol, "RUNTIME_HEARTBEAT_INTERVAL_SECONDS", 0.005)
    command = {
        "type": "task.submit",
        "schema_version": 1,
        "command_id": "heartbeat-command",
        "payload": {"instruction": "do work", "project_root": str(tmp_path)},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)
    monkeypatch.setattr(studio_protocol, "_approval", lambda *args, **kwargs: True)

    class FakeAgent:
        settings = SimpleNamespace(
            max_iterations=4, max_command_output_chars=1200,
            llm_timeout_seconds=30.0, command_timeout_seconds=15.0,
        )

        def run(self, root, instruction, **kwargs):
            time.sleep(0.04)
            return SimpleNamespace(status=TaskStatus.COMPLETED, events=[])

    assert studio_protocol.run_stdio(Path(tmp_path), FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    assert any(item["type"] == "runtime.heartbeat" for item in messages)
    assert all(item.get("schema_version") == 1 for item in messages)



def test_run_stdio_routes_semantic_editor_request_to_provider(monkeypatch, tmp_path):
    source = tmp_path / "main.py"
    source.write_text("value = 1", encoding="utf-8")
    command = {
        "type": "editor.semantic",
        "schema_version": 1,
        "command_id": "semantic-1",
        "payload": {
            "project_root": str(tmp_path),
            "file_path": str(source),
            "source": "value = 1",
            "action": "complete",
            "line": 1,
            "column": 5,
        },
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)
    monkeypatch.setattr(
        studio_protocol,
        "python_semantic_request",
        lambda action, source, file_path, project_root, line, column: {
            "available": True,
            "action": action,
            "items": [{"name": "value", "insert_text": "value"}],
            "message": None,
        },
    )

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    response = next(item for item in messages if item["type"] == "editor.semantic.response")
    assert response["command_id"] == "semantic-1"
    assert response["payload"]["items"][0]["name"] == "value"


def test_run_stdio_rejects_semantic_request_for_another_workspace(monkeypatch, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    source = other / "main.py"
    source.write_text("value = 1", encoding="utf-8")
    command = {
        "type": "editor.semantic",
        "schema_version": 1,
        "command_id": "semantic-outside",
        "payload": {
            "project_root": str(other),
            "file_path": str(source),
            "source": "value = 1",
            "action": "complete",
            "line": 1,
            "column": 5,
        },
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    response = next(item for item in messages if item["type"] == "editor.semantic.response")
    assert response["payload"]["available"] is False
    assert "active runtime workspace" in response["payload"]["message"]



def test_run_stdio_routes_python_code_actions(monkeypatch, tmp_path):
    source = tmp_path / "main.py"
    source.write_text("import os\n", encoding="utf-8")
    command = {
        "type": "editor.code_actions",
        "schema_version": 1,
        "command_id": "code-actions-1",
        "payload": {
            "project_root": str(tmp_path),
            "file_path": "main.py",
            "source": "import os\n",
            "line": 1,
            "column": 0,
        },
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)
    monkeypatch.setattr(studio_protocol, "python_code_actions", lambda source, file_path, project_root, line, column: {
        "available": True,
        "actions": [{"id": "F401-0", "title": "Remover import não utilizado", "edits": [{"start": 0, "end": 10, "content": ""}]}],
        "message": None,
    })

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    response = next(item for item in messages if item["type"] == "editor.code_actions.response")
    assert response["command_id"] == "code-actions-1"
    assert response["payload"]["actions"][0]["id"] == "F401-0"


def test_run_stdio_rejects_code_actions_for_another_workspace(monkeypatch, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    source = other / "main.py"
    source.write_text("value = 1\n", encoding="utf-8")
    command = {
        "type": "editor.code_actions",
        "schema_version": 1,
        "command_id": "code-actions-outside",
        "payload": {
            "project_root": str(other),
            "file_path": str(source),
            "source": "value = 1\n",
            "line": 1,
            "column": 0,
        },
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    response = next(item for item in messages if item["type"] == "editor.code_actions.response")
    assert response["payload"]["available"] is False
    assert "active runtime workspace" in response["payload"]["message"]


def test_read_message_allows_bounded_large_code_action_source(monkeypatch):
    command = {
        "type": "editor.code_actions",
        "schema_version": 1,
        "command_id": "large-code-actions",
        "payload": {"source": "x" * (studio_protocol.MAX_MESSAGE_BYTES + 100)},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + chr(10)))
    message = studio_protocol._read_message()
    assert message["type"] == "editor.code_actions"
    assert len(message["payload"]["source"]) > studio_protocol.MAX_MESSAGE_BYTES


def test_read_message_allows_bounded_large_semantic_source(monkeypatch):
    command = {
        "type": "editor.semantic",
        "schema_version": 1,
        "command_id": "large-semantic",
        "payload": {"source": "x" * (studio_protocol.MAX_MESSAGE_BYTES + 100)},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    parsed = studio_protocol._read_message()
    assert parsed["type"] == "editor.semantic"
    assert len(parsed["payload"]["source"]) > studio_protocol.MAX_MESSAGE_BYTES


def test_read_message_keeps_regular_commands_at_64_kib(monkeypatch):
    command = {
        "type": "chat.message",
        "schema_version": 1,
        "command_id": "oversized-chat",
        "payload": {"message": "x" * (studio_protocol.MAX_MESSAGE_BYTES + 100)},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    with pytest.raises(studio_protocol.StudioProtocolError, match="64 KiB"):
        studio_protocol._read_message()


def test_run_stdio_deletes_persisted_task(monkeypatch, tmp_path):
    deleted = []
    store = SimpleNamespace(delete_by_id=lambda identifier: deleted.append(identifier) or True)
    monkeypatch.setattr(studio_protocol, "TaskStore", lambda root: store)
    command = {
        "type": "task.delete",
        "schema_version": 1,
        "command_id": "delete-task-command",
        "payload": {"task_id": "persisted-task-id", "project_root": str(tmp_path)},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(Path(tmp_path), FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    assert deleted == ["persisted-task-id"]
    assert any(item["type"] == "task.deleted" and item["task_id"] == "persisted-task-id" for item in messages)


def test_run_stdio_rejects_task_delete_outside_active_workspace(monkeypatch, tmp_path):
    command = {
        "type": "task.delete",
        "schema_version": 1,
        "command_id": "delete-outside",
        "payload": {"task_id": "persisted-task-id", "project_root": str(tmp_path / "other")},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(Path(tmp_path), FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    rejected = next(item for item in messages if item.get("command_id") == "delete-outside")
    assert rejected["type"] == "command.rejected"
    assert "active runtime workspace" in rejected["reason"]



def _restore_protocol_record(before: bytes | None, after: bytes | None) -> dict:
    import base64
    import hashlib

    return {
        "path": "sample.py",
        "exists_before": before is not None,
        "exists_after": after is not None,
        "before_data_b64": base64.b64encode(before).decode("ascii") if before is not None else None,
        "sha256_before": hashlib.sha256(before).hexdigest() if before is not None else None,
        "sha256_after": hashlib.sha256(after).hexdigest() if after is not None else None,
    }


def test_studio_restore_preview_is_read_only_and_returns_diff(monkeypatch, tmp_path):
    target = tmp_path / "sample.py"
    target.write_bytes(b"value = 2\n")
    command = {
        "type": "files.restore.preview",
        "schema_version": 1,
        "command_id": "restore-preview-command",
        "payload": {"project_root": str(tmp_path), "change": _restore_protocol_record(b"value = 1\n", b"value = 2\n")},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    response = next(item for item in messages if item["type"] == "files.restore.preview.response")
    assert response["payload"]["available"] is True
    assert response["payload"]["can_restore"] is True
    assert "+value = 1" in response["payload"]["diff"]
    assert target.read_bytes() == b"value = 2\n"


def test_studio_restore_apply_requires_valid_preview_and_updates_file(monkeypatch, tmp_path):
    target = tmp_path / "sample.py"
    target.write_bytes(b"value = 2\n")
    record = _restore_protocol_record(b"value = 1\n", b"value = 2\n")
    commands = [
        {"type": "files.restore.preview", "schema_version": 1, "command_id": "restore-preview", "payload": {"project_root": str(tmp_path), "change": record}},
        {"type": "files.restore.apply", "schema_version": 1, "command_id": "restore-apply", "payload": {"project_root": str(tmp_path), "preview_id": "restore-preview-token", "approved": True}},
    ]
    monkeypatch.setattr(studio_protocol.uuid, "uuid4", lambda: "restore-preview-token")
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO("".join(json.dumps(item) + "\n" for item in commands)))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    response = next(item for item in messages if item["type"] == "files.restore.apply.response")
    assert response["payload"]["available"] is True
    assert response["payload"]["restored"] is True
    assert response["payload"]["undo_id"]
    assert target.read_bytes() == b"value = 1\n"


def test_studio_restore_rejects_external_modification(monkeypatch, tmp_path):
    target = tmp_path / "sample.py"
    target.write_bytes(b"user edit\n")
    command = {
        "type": "files.restore.preview",
        "schema_version": 1,
        "command_id": "restore-conflict",
        "payload": {"project_root": str(tmp_path), "change": _restore_protocol_record(b"old\n", b"agent version\n")},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    response = next(item for item in messages if item["type"] == "files.restore.preview.response")
    assert response["payload"]["conflict"] is True
    assert response["payload"]["can_restore"] is False
    assert target.read_bytes() == b"user edit\n"


def test_studio_restore_rejects_workspace_mismatch(monkeypatch, tmp_path):
    command = {
        "type": "files.restore.preview",
        "schema_version": 1,
        "command_id": "restore-outside",
        "payload": {"project_root": str(tmp_path / "other"), "change": _restore_protocol_record(b"old", b"new")},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    response = next(item for item in messages if item["type"] == "files.restore.preview.response")
    assert response["payload"]["available"] is False
    assert "active runtime workspace" in response["payload"]["message"]



def test_studio_restore_undo_is_guarded_and_one_use(monkeypatch, tmp_path):
    target = tmp_path / "sample.py"
    target.write_bytes(b"value = 2\n")
    commands = [
        {"type": "files.restore.preview", "schema_version": 1, "command_id": "preview-cmd", "payload": {"project_root": str(tmp_path), "change": _restore_protocol_record(b"value = 1\n", b"value = 2\n")}},
        {"type": "files.restore.apply", "schema_version": 1, "command_id": "apply-cmd", "payload": {"project_root": str(tmp_path), "preview_id": "preview-token", "approved": True}},
        {"type": "files.restore.undo", "schema_version": 1, "command_id": "undo-cmd", "payload": {"project_root": str(tmp_path), "undo_id": "undo-token", "approved": True}},
    ]
    tokens = iter(["preview-token", "undo-token"])
    monkeypatch.setattr(studio_protocol.uuid, "uuid4", lambda: next(tokens))
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO("".join(json.dumps(item) + "\n" for item in commands)))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    response = next(item for item in messages if item["type"] == "files.restore.undo.response")
    assert response["payload"]["available"] is True
    assert response["payload"]["restored"] is True
    assert target.read_bytes() == b"value = 2\n"


def test_studio_restore_apply_revalidates_after_preview(monkeypatch, tmp_path):
    target = tmp_path / "sample.py"
    target.write_bytes(b"value = 2\n")
    record = _restore_protocol_record(b"value = 1\n", b"value = 2\n")
    commands = [
        {"type": "files.restore.preview", "schema_version": 1, "command_id": "preview-race", "payload": {"project_root": str(tmp_path), "change": record}},
        {"type": "files.restore.apply", "schema_version": 1, "command_id": "apply-race", "payload": {"project_root": str(tmp_path), "preview_id": "race-token", "approved": True}},
    ]
    original_preview = studio_protocol.preview_file_change_restore

    def preview_then_external_edit(root, change):
        result = original_preview(root, change)
        target.write_bytes(b"external edit after preview\n")
        return result

    monkeypatch.setattr(studio_protocol, "preview_file_change_restore", preview_then_external_edit)
    monkeypatch.setattr(studio_protocol.uuid, "uuid4", lambda: "race-token")
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO("".join(json.dumps(item) + "\n" for item in commands)))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    response = next(item for item in messages if item["type"] == "files.restore.apply.response")
    assert response["payload"]["available"] is False
    assert "conflict" in response["payload"]["message"].lower()
    assert target.read_bytes() == b"external edit after preview\n"


def test_chat_model_identity_uses_configured_local_model_without_llm_guessing(monkeypatch, tmp_path):
    command = {
        "type": "chat.message", "schema_version": 1, "command_id": "model-identity",
        "payload": {"message": "que modelo é voce?"},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeLLM:
        model = "qwen3.5:4b"

        def chat(self, *args, **kwargs):
            raise AssertionError("A identidade deve ser respondida com os metadados do runtime.")

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)
        llm = FakeLLM()

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    answer = next(item for item in messages if item["type"] == "assistant.response")
    assert "KardecAgent" in answer["payload"]["message"]
    assert "qwen3.5:4b" in answer["payload"]["message"]
    assert "Anthropic" in answer["payload"]["message"]


def test_chat_lists_installed_ollama_models_from_local_runtime(monkeypatch, tmp_path):
    command = {
        "type": "chat.message", "schema_version": 1, "command_id": "local-model-list",
        "payload": {"message": "quais modelos locais tem disponivel?"},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeLLM:
        model = "qwen3.5:4b"

        def list_models(self):
            return [
                {"name": "qwen3.5:4b", "details": {"parameter_size": "4.0B", "quantization_level": "Q4_K_M"}},
                {"name": "qwen3.5:2b", "details": {"parameter_size": "2.0B"}},
            ]

        def chat(self, *args, **kwargs):
            raise AssertionError("A lista de modelos vem da API local do Ollama.")

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)
        llm = FakeLLM()

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    answer = next(item for item in messages if item["type"] == "assistant.response")
    assert "qwen3.5:4b" in answer["payload"]["message"]
    assert "qwen3.5:2b" in answer["payload"]["message"]
    assert "4.0B" in answer["payload"]["message"]


def test_run_stdio_lists_and_forgets_persistent_memory(monkeypatch, tmp_path):
    from kardecagent.agent.memory_catalog import AgentMemoryCatalog

    project_root = tmp_path / "workspace"
    project_root.mkdir()
    profile_root = tmp_path / "profile"
    catalog = AgentMemoryCatalog(project_root, profile_root=profile_root)
    catalog.project.record_approved_plan(
        "Approved task",
        {"delivery_requirements": ["Preserve existing API"]},
        SimpleNamespace(steps=("Implement change",), completion_criteria=("Tests pass",)),
    )
    project_item = next(item for item in catalog.list_items() if item["scope"] == "project")
    monkeypatch.setattr(studio_protocol, "AgentMemoryCatalog", lambda root: catalog)
    commands = [
        {"type": "memory.list", "schema_version": 1, "command_id": "memory-list",
         "payload": {"project_root": str(project_root)}},
        {"type": "memory.forget", "schema_version": 1, "command_id": "memory-forget",
         "payload": {"project_root": str(project_root), "memory_id": project_item["id"]}},
    ]
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO("".join(json.dumps(item) + "\n" for item in commands)))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(project_root, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    snapshot = next(item for item in messages if item["type"] == "memory.snapshot")
    updated = next(item for item in messages if item["type"] == "memory.updated")
    assert snapshot["command_id"] == "memory-list"
    assert any(item["id"] == project_item["id"] for item in snapshot["payload"]["items"])
    assert updated["command_id"] == "memory-forget"
    assert all(item["id"] != project_item["id"] for item in updated["payload"]["items"])


def test_workspace_context_classifier_skips_greetings_and_general_conversation():
    assert studio_protocol._requires_workspace_context("oi") is False
    assert studio_protocol._requires_workspace_context("tudo bem?") is False
    assert studio_protocol._requires_workspace_context("me explique recursão") is False
    assert studio_protocol._requires_workspace_context("leia loucura.py") is True
    assert studio_protocol._requires_workspace_context("analise a estrutura do projeto") is True
    assert studio_protocol._requires_workspace_context("substituir o conteúdo de app.py") is True


def test_simple_chat_does_not_scan_or_attach_workspace_snapshot(monkeypatch, tmp_path):
    command = {
        "type": "chat.message", "schema_version": 1, "command_id": "small-chat",
        "payload": {"message": "me explique recursão"},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + chr(10)))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    def forbidden_snapshot(*args, **kwargs):
        raise AssertionError("A conversa simples não deve percorrer o workspace.")

    monkeypatch.setattr("kardecagent.project.context.project_snapshot", forbidden_snapshot)

    class FakeLLM:
        def chat(self, messages, **kwargs):
            encoded = json.dumps(messages, ensure_ascii=False)
            workspace_message = next(
                item["content"] for item in messages
                if item["role"] == "system" and "CONTEXTO REAL DO WORKSPACE (JSON): " in item["content"]
            )
            workspace_payload = json.loads(workspace_message.split("CONTEXTO REAL DO WORKSPACE (JSON): ", 1)[1])
            assert workspace_payload["workspace_context_included"] is False
            assert "project_files" not in workspace_payload
            assert "inspected_files" not in workspace_payload
            assert len(encoded) < 12000
            return SimpleNamespace(content="Olá! Como posso ajudar?", raw={})

    class FakeAgent:
        settings = SimpleNamespace(
            max_iterations=4, max_command_output_chars=1200,
            llm_timeout_seconds=30.0, command_timeout_seconds=15.0,
            llm_model="lfm3:latest",
        )
        llm = FakeLLM()

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    failures = [item for item in messages if item["type"] == "chat.failed"]
    assert not failures, f"Chat falhou inesperadamente: {failures}"
    answer = next(item for item in messages if item["type"] == "assistant.response")
    assert answer["payload"]["message"] == "Olá! Como posso ajudar?"


def test_bounded_chat_history_limits_messages_and_total_characters():
    history = []
    for index in range(30):
        history.append({"role": "user" if index % 2 == 0 else "assistant", "content": f"{index}:" + ("x" * 4000)})
    bounded = studio_protocol._bounded_chat_history(history)
    assert len(bounded) <= 8
    assert sum(len(item["content"]) for item in bounded) <= 700
    assert all(len(item["content"]) <= 350 for item in bounded)
    assert bounded[-1]["content"].startswith("29:")
    assert bounded[0]["role"] in {"user", "assistant"}


def test_bounded_chat_history_ignores_invalid_items_and_preserves_recent_turns():
    bounded = studio_protocol._bounded_chat_history([
        {"role": "user", "content": "old"},
        None,
        {"role": "system", "content": "not a chat turn"},
        {"role": "assistant", "content": "latest"},
    ])
    assert bounded == [
        {"role": "user", "content": "old"},
        {"role": "assistant", "content": "latest"},
    ]


def test_chat_failed_includes_classified_recovery_guidance_for_empty_model_response(monkeypatch, tmp_path):
    command = {
        "type": "chat.message",
        "schema_version": 1,
        "command_id": "chat-empty-model",
        "payload": {"message": "me explique por que a conversa falhou"},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + chr(10)))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeLLM:
        def chat(self, *args, **kwargs):
            raise RuntimeError(
                "Ollama model 'lfm3:latest' returned an empty response (done_reason=length)."
            )

    class FakeAgent:
        settings = SimpleNamespace(
            max_iterations=4, max_command_output_chars=1200,
            llm_timeout_seconds=30.0, command_timeout_seconds=15.0,
            llm_model="lfm3:latest",
        )
        llm = FakeLLM()

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    failure = next(item for item in messages if item["type"] == "chat.failed")
    assert failure["payload"]["reason"] == "model_empty_response"
    assert failure["payload"]["retryable"] is False
    assert failure["payload"]["failure_diagnostic"]["recovery_strategy"] == "stop_and_report_empty_model_output"
    assert "não repita o mesmo pedido indefinidamente" in failure["payload"]["failure_diagnostic"]["recovery_guidance"]
    assert "Orientação de recuperação" in failure["payload"]["message"]


def test_chat_completion_confirmation_reports_failed_task_without_claiming_success():
    reply = studio_protocol._task_confirmation_reply(
        "então conseguiu?",
        [{
            "instruction": "alterar loucura.py para calculadora",
            "status": "failed",
            "changed_paths": [],
            "readback_paths": [],
        }],
    )
    assert reply is not None
    assert reply.startswith("Não.")
    assert "failed" in reply
    assert "não posso afirmar" in reply


def test_chat_completion_confirmation_requires_post_write_readback():
    completed_without_readback = studio_protocol._task_confirmation_reply(
        "então conseguiu?",
        [{
            "instruction": "alterar loucura.py",
            "status": "completed",
            "changed_paths": ["loucura.py"],
            "readback_paths": [],
        }],
    )
    assert completed_without_readback is not None
    assert "não encontrei leitura posterior" in completed_without_readback

    completed_with_readback = studio_protocol._task_confirmation_reply(
        "então conseguiu?",
        [{
            "instruction": "alterar loucura.py",
            "status": "completed",
            "changed_paths": ["loucura.py"],
            "readback_paths": ["loucura.py"],
        }],
    )
    assert completed_with_readback is not None
    assert completed_with_readback.startswith("Sim.")
    assert "loucura.py" in completed_with_readback


def test_task_outcome_ignores_readback_that_happened_before_write():
    state = SimpleNamespace(
        status=SimpleNamespace(value="completed"),
        events=[
            SimpleNamespace(
                event_type="tool_result", sequence=1,
                data={"tool": "read_file", "path": "loucura.py"},
            ),
            SimpleNamespace(
                event_type="file_change", sequence=2,
                data={"files": [{"path": "loucura.py"}]},
            ),
        ],
    )
    outcome = studio_protocol._task_outcome_from_state("alterar loucura.py", state)
    assert outcome["changed_paths"] == ["loucura.py"]
    assert outcome["readback_paths"] == []


def test_task_outcome_accepts_readback_only_after_file_change():
    state = SimpleNamespace(
        status=SimpleNamespace(value="completed"),
        events=[
            SimpleNamespace(
                event_type="file_change", sequence=4,
                data={"files": [{"path": "loucura.py"}]},
            ),
            SimpleNamespace(
                event_type="tool_result", sequence=5,
                data={"tool": "read_file", "path": "loucura.py"},
            ),
        ],
    )
    outcome = studio_protocol._task_outcome_from_state("alterar loucura.py", state)
    assert outcome["changed_paths"] == ["loucura.py"]
    assert outcome["readback_paths"] == ["loucura.py"]



@pytest.mark.parametrize(
    "message",
    [
        'eu quero que voce coloque dentro do arquivo loucura.py o seguinte comando print("kardec")',
        "adicione uma linha em src/main.py",
        "modifique o arquivo app.ts",
    ],
)
def test_explicit_file_mutation_request_is_detected(message):
    assert studio_protocol._is_explicit_file_mutation_request(message) is True


@pytest.mark.parametrize(
    "message",
    [
        "oi",
        "o que tem dentro do arquivo loucura.py?",
        "me explique como modificar o arquivo loucura.py",
        "voce consegue ler o arquivo loucura.py?",
    ],
)
def test_non_mutating_file_conversation_is_not_routed_as_task(message):
    assert studio_protocol._is_explicit_file_mutation_request(message) is False


def test_chat_file_mutation_uses_approval_gated_task_pipeline(monkeypatch, tmp_path):
    command = {
        "type": "chat.message",
        "schema_version": 1,
        "command_id": "chat-file-mutation",
        "payload": {
            "message": 'eu quero que voce coloque dentro do arquivo loucura.py o seguinte comando print("kardec")',
        },
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)
    monkeypatch.setattr(studio_protocol, "_approval", lambda *args, **kwargs: True)

    class FakeLLM:
        def chat(self, *args, **kwargs):
            raise AssertionError("File mutation must use task execution, not ordinary chat inference.")

    class FakeAgent:
        settings = SimpleNamespace(
            max_iterations=4, max_command_output_chars=1200,
            llm_timeout_seconds=30.0, command_timeout_seconds=15.0,
            llm_model="lfm3:latest",
        )
        llm = FakeLLM()

        def __init__(self):
            self.calls = []

        def run(self, root, instruction, **kwargs):
            self.calls.append((root, instruction, kwargs))
            kwargs["event_callback"](AgentEvent(
                1, "plan_fallback_created", "Deterministic one-file plan created.",
                {"planning_mode": "deterministic_single_file"}, sequence=1,
            ))
            return SimpleNamespace(status=TaskStatus.COMPLETED, events=[])

    fake_agent = FakeAgent()
    assert studio_protocol.run_stdio(tmp_path, fake_agent) == 0
    assert len(fake_agent.calls) == 1
    assert fake_agent.calls[0][1] == command["payload"]["message"]
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    assert any(item["type"] == "task.created" and item["payload"].get("routed_from_chat") for item in messages)
    assert any(
        item["type"] == "core.event"
        and item["payload"]["event_type"] == "plan_fallback_created"
        for item in messages
    )
    assert any(item["type"] == "task.completed" for item in messages)
    assert not any(item["type"] == "assistant.response" for item in messages)


def test_implemente_file_request_is_routed_to_approval_gated_task_pipeline(monkeypatch, tmp_path):
    command = {
        "type": "chat.message",
        "schema_version": 1,
        "command_id": "chat-implemente-file",
        "payload": {
            "message": 'eu preciso que voce faça implemente no arquiov loucura.py o seguinte comando print("kardec")',
        },
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + chr(10)))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)
    monkeypatch.setattr(studio_protocol, "_approval", lambda *args, **kwargs: True)

    class FakeLLM:
        def chat(self, *args, **kwargs):
            raise AssertionError("A edição de arquivo deve entrar no pipeline de tarefas.")

    class FakeAgent:
        settings = SimpleNamespace(
            max_iterations=4, max_command_output_chars=1200,
            llm_timeout_seconds=30.0, command_timeout_seconds=15.0,
            llm_model="lfm3:latest",
        )
        llm = FakeLLM()

        def run(self, root, instruction, **kwargs):
            assert instruction == command["payload"]["message"]
            return SimpleNamespace(
                status=TaskStatus.FAILED,
                events=[AgentEvent(1, "plan_failed", "Could not produce a valid execution plan.", {}, sequence=1)],
            )

    assert studio_protocol._is_explicit_file_mutation_request(command["payload"]["message"])
    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    assert any(item["type"] == "task.created" for item in messages)
    assert any(item["type"] == "task.failed" for item in messages)


@pytest.mark.parametrize("greeting", ["oi", "olá!", "bom dia", "boa tarde", "boa noite", "tudo bem?"])
def test_simple_greeting_does_not_depend_on_model_inference(monkeypatch, tmp_path, greeting):
    command = {
        "type": "chat.message",
        "schema_version": 1,
        "command_id": "simple-greeting",
        "payload": {"message": greeting},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + chr(10)))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeLLM:
        def chat(self, *args, **kwargs):
            raise AssertionError("Saudações simples não devem consumir contexto do modelo.")

    class FakeAgent:
        settings = SimpleNamespace(
            max_iterations=4, max_command_output_chars=1200,
            llm_timeout_seconds=30.0, command_timeout_seconds=15.0,
            llm_model="lfm3:latest",
        )
        llm = FakeLLM()

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    answer = next(item for item in messages if item["type"] == "assistant.response")
    assert "KardecAgent" in answer["payload"]["message"]



def test_studio_reports_pending_transaction_recovery_conflicts(monkeypatch, tmp_path):
    from kardecagent.tools.transaction_journal import FileTransactionJournal

    target = tmp_path / "shared.py"
    target.write_bytes(b"value = 1\n")
    staged = tmp_path / ".shared.py.pending.kardecagent-tmp"
    journal = FileTransactionJournal(tmp_path)
    transaction_id = journal.prepare([{
        "path": target,
        "temporary": staged,
        "original": b"value = 1\n",
        "replacement": b"value = 2\n",
        "mode": target.stat().st_mode,
    }])
    # The destination no longer matches either journal snapshot: preserve it.
    target.write_bytes(b"# external user edit\n")

    command = {
        "type": "files.transaction.recovery.status",
        "schema_version": 1,
        "command_id": "transaction-recovery-status",
        "payload": {"project_root": str(tmp_path)},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(tmp_path, FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    response = next(item for item in messages if item["type"] == "files.transaction.recovery.status.response")

    assert response["payload"]["available"] is True
    assert response["payload"]["conflict_count"] == 1
    assert response["payload"]["conflicts"] == [{
        "transaction_id": transaction_id,
        "paths": ["shared.py"],
        "status": "conflict",
    }]
    assert target.read_bytes() == b"# external user edit\n"
    assert journal._journal_path(transaction_id).is_file()


def test_run_stdio_forwards_specialist_dispatch_approval(monkeypatch, tmp_path):
    from kardecagent.agent.loop import SpecialistDispatchApprovalRequest

    command = {
        "type": "task.submit",
        "schema_version": 1,
        "command_id": "specialist-approval-task",
        "payload": {"instruction": "update app.py", "project_root": str(tmp_path)},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    captured_kinds = []

    def fake_approval(task_id, execution_id, request, *, kind):
        captured_kinds.append((kind, request.format_for_review()))
        return True

    monkeypatch.setattr(studio_protocol, "_approval", fake_approval)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

        def run(self, root, instruction, *, specialist_approval_callback=None, **kwargs):
            assert callable(specialist_approval_callback)
            approved = specialist_approval_callback(
                SpecialistDispatchApprovalRequest(
                    specialist_id="coding-specialist",
                    display_name="Coding Specialist",
                    role="developer",
                    model_id="coder:7b",
                    objective="Update app.py",
                    allowed_paths=("app.py",),
                )
            )
            assert approved is True
            return SimpleNamespace(status=TaskStatus.COMPLETED, events=[])

    assert studio_protocol.run_stdio(Path(tmp_path), FakeAgent()) == 0
    assert len(captured_kinds) == 1
    assert captured_kinds[0][0] == "specialist_dispatch"
    assert "coding-specialist" in captured_kinds[0][1]


def test_run_stdio_searches_shared_project_symbol_index(monkeypatch, tmp_path):
    command = {
        "type": "project.symbols.search",
        "schema_version": 1,
        "command_id": "symbols-1",
        "payload": {"project_root": str(tmp_path), "query": "invoice", "limit": 12},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)
    expected = {
        "symbols": [{"path": "src/billing.py", "name": "create_invoice", "qualified_name": "Billing.create_invoice", "kind": "method", "line": 8, "end_line": 12, "signature": "create_invoice(self)", "dependencies": []}],
        "symbol_count": 1, "indexed_files": 3, "reused_files": 0,
        "changed_files": 3, "truncated": False, "persisted": True,
    }
    monkeypatch.setattr(studio_protocol, "build_symbol_index", lambda root, **kwargs: expected)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(Path(tmp_path), FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    response = next(item for item in messages if item["type"] == "project.symbols.response")
    assert response["command_id"] == "symbols-1"
    assert response["payload"]["source_of_truth"] == "core_project_symbol_index"
    assert response["payload"]["symbols"] == expected["symbols"]


def test_run_stdio_rejects_symbol_search_for_another_workspace(monkeypatch, tmp_path):
    command = {
        "type": "project.symbols.search",
        "schema_version": 1,
        "command_id": "symbols-outside",
        "payload": {"project_root": str(tmp_path / "elsewhere"), "query": "invoice"},
    }
    monkeypatch.setattr(studio_protocol.sys, "stdin", io.StringIO(json.dumps(command) + "\n"))
    output = io.StringIO()
    monkeypatch.setattr(studio_protocol.sys, "stdout", output)

    class FakeAgent:
        settings = SimpleNamespace(max_iterations=4, max_command_output_chars=1200, llm_timeout_seconds=30.0, command_timeout_seconds=15.0)

    assert studio_protocol.run_stdio(Path(tmp_path), FakeAgent()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    response = next(item for item in messages if item["type"] == "project.symbols.response")
    assert response["payload"]["available"] is False
    assert "does not match" in response["payload"]["message"]
