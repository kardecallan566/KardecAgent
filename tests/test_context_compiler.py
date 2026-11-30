from kardecagent.llm.context_compiler import ContextCompiler, TASK_TYPES


def test_task_type_is_read_only_explicit_metadata():
    messages = [
        {"role": "system", "content": "You are a planner."},
        {"role": "user", "content": "Please implement and test this."},
    ]

    task_type, source = ContextCompiler.task_type_from_messages(messages)

    assert task_type == "conversation"
    assert source == "conservative_default"


def test_explicit_task_metadata_is_normalized():
    messages = [
        {"role": "system", "content": "Policy.", "kardecagent_task_type": "SECURITY-REVIEW"},
        {"role": "user", "content": "Inspect the change."},
    ]

    assert ContextCompiler.task_type_from_messages(messages) == (
        "security_review",
        "message_metadata",
    )


def test_latest_explicit_task_metadata_wins():
    messages = [
        {"role": "system", "kardecagent_task_type": "planning"},
        {"role": "assistant", "kardecagent_task_type": "coding"},
    ]

    assert ContextCompiler.task_type_from_messages(messages)[0] == "coding"


def test_unknown_task_type_falls_back_to_conversation():
    compilation = ContextCompiler.compile(
        input_limit=1000,
        configured_budgets={"project_files": 800, "conversation_history": 900, "available_skills": 400},
        task_type="invented-task",
    )

    assert compilation.task_type == "conversation"
    assert compilation.source_budgets == (("available_skills", 100), ("conversation_history", 250), ("project_files", 150))


def test_coding_and_planning_receive_different_context_allocations():
    configured = {
        "project_files": 1200,
        "conversation_history": 900,
        "available_skills": 400,
    }
    coding = ContextCompiler.compile(
        input_limit=2000, configured_budgets=configured, task_type="coding"
    )
    planning = ContextCompiler.compile(
        input_limit=2000, configured_budgets=configured, task_type="planning"
    )

    assert dict(coding.source_shares)["project_files"] > dict(planning.source_shares)["project_files"]
    assert dict(planning.source_shares)["available_skills"] > dict(coding.source_shares)["available_skills"]
    assert dict(planning.source_shares)["conversation_history"] > dict(coding.source_shares)["conversation_history"]


def test_compiler_keeps_every_supported_task_type_bounded():
    configured = {
        "project_files": 1200,
        "conversation_history": 900,
        "available_skills": 400,
    }
    for task_type in TASK_TYPES:
        compilation = ContextCompiler.compile(
            input_limit=1000, configured_budgets=configured, task_type=task_type
        )
        assert compilation.task_type == task_type
        assert all(0 < value <= configured[key] for key, value in dict(compilation.source_budgets).items())
        assert set(compilation.as_dict()["protected_sources"]) >= {
            "approved_plan", "completion_criteria", "tool_evidence",
            "latest_user_request", "system_policy",
        }
