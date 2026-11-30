import pytest

from types import SimpleNamespace

from kardecagent.agent.step_semantics import (
    classify_step, classify_steps, evaluate_step_evidence,
)


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("Read and understand src/main.py", "inspection"),
        ("Inspecionar os arquivos existentes", "inspection"),
        ("Analyze the architecture and compare options", "analysis"),
        ("Investigar a causa da falha", "analysis"),
        ("Implement the authentication module", "implementation"),
        ("Corrigir o fluxo de login", "implementation"),
        ("Run tests and validate the build", "validation"),
        ("Executar testes e verificar a compilação", "validation"),
        ("Implement tests for the parser", "validation"),
        ("Create teste.py if missing", "implementation"),
        ("Create tests/test_parser.py", "implementation"),
        ("Criar tests/test_parser.py", "implementation"),
        ("Inspect whether teste.py exists", "inspection"),
        ("Run tests/test_example.py", "validation"),
    ],
)
def test_classifies_plan_step_intent(description, expected):
    result = classify_step(description)
    assert result["intent"] == expected
    assert result["expected_evidence"]
    assert result["completion_signal"]


def test_classification_is_deterministic_and_keeps_order():
    steps = ["Read config.py", "Analyze the result", "Implement the fix", "Run tests"]
    first = classify_steps(steps)
    second = classify_steps(steps)
    assert first == second
    assert [item["intent"] for item in first] == [
        "inspection", "analysis", "implementation", "validation"
    ]


def test_only_implementation_requires_workspace_change():
    assert classify_step("Read config.py")["requires_workspace_change"] is False
    assert classify_step("Implement the fix")["requires_workspace_change"] is True



def event(event_type, **data):
    return SimpleNamespace(event_type=event_type, data=data)


def test_inspection_cannot_complete_without_successful_scoped_read():
    missing = evaluate_step_evidence(1, "Read config.py", [], "The file was inspected.")
    assert missing["valid"] is False
    assert "read_file" in missing["reason"]

    observed = evaluate_step_evidence(
        1, "Read config.py",
        [event("tool_result", tool="read_file", plan_step=1, result="DEBUG = True")],
        "config.py defines DEBUG as true.",
    )
    assert observed["valid"] is True
    assert observed["inspection_results"] == [
        {"passed": True, "summary": "file contents were read"}
    ]


@pytest.mark.parametrize(
    ("tool", "result", "reason"),
    [
        ("list_files", "not-json", "unreadable"),
        ("search_files", '{"error": "permission denied"}', "explicit inspection error"),
        ("list_files", '{"ok": false, "error": "outside workspace"}', "explicit inspection error"),
    ],
)
def test_inspection_rejects_missing_or_error_results(tool, result, reason):
    checked = evaluate_step_evidence(
        1,
        "Inspect the project files",
        [event("tool_result", tool=tool, plan_step=1, result=result)],
        "The project files were inspected successfully.",
    )

    assert checked["valid"] is False
    assert reason in checked["reason"]


def test_inspection_accepts_empty_file_as_a_successful_read():
    checked = evaluate_step_evidence(
        1,
        "Read empty.txt",
        [event("tool_result", tool="read_file", plan_step=1, result="")],
        "empty.txt exists and contains no text.",
    )

    assert checked["valid"] is True


def test_inspection_ignores_results_from_other_plan_steps():
    checked = evaluate_step_evidence(
        2,
        "Inspect the project files",
        [event("tool_result", tool="list_files", plan_step=1, result='["main.py"]')],
        "The project contains main.py.",
    )

    assert checked["valid"] is False


def test_validation_requires_an_executed_check_for_the_active_step():
    missing = evaluate_step_evidence(2, "Run tests and validate the build", [], "Tests passed.")
    assert missing["valid"] is False

    checked = evaluate_step_evidence(
        2, "Run tests and validate the build",
        [event("tool_result", tool="run_checks", plan_step=2, result='{"available": true, "passed": true}')],
        "The test suite passed with no failures.",
    )
    assert checked["valid"] is True


def test_implementation_requires_a_recorded_change_for_the_active_step():
    missing = evaluate_step_evidence(1, "Implement the feature", [], "Feature implemented.")
    assert missing["valid"] is False

    changed = evaluate_step_evidence(
        1, "Implement the feature",
        [event("integrity_change", changes=[{"path": "src/app.py", "plan_step": 1}])],
        "Implemented the feature in src/app.py and verified its contents.",
    )
    assert changed["valid"] is True


def test_analysis_rejects_generic_completion_claims():
    missing = evaluate_step_evidence(1, "Analyze the failure cause", [], "Done")
    assert missing["valid"] is False
    valid = evaluate_step_evidence(
        1, "Analyze the failure cause", [],
        "The failure is caused by a missing configuration value read during startup.",
    )
    assert valid["valid"] is True



@pytest.mark.parametrize(
    ("tool", "result", "reason"),
    [
        ("run_checks", {"available": True, "passed": False}, "did not pass"),
        ("run_checks", {"available": False}, "unavailable"),
        ("run_command", {"returncode": 1, "timed_out": False}, "exited with code"),
        ("run_command", {"returncode": -1, "timed_out": True}, "timed out"),
        ("run_command", {"returncode": 0}, "no explicit timeout status"),
        ("run_command", {"returncode": False, "timed_out": False}, "exited with code"),
        ("run_browser_qa", {"passed": False}, "did not pass"),
    ],
)
def test_validation_rejects_failed_or_unavailable_results(tool, result, reason):
    import json

    checked = evaluate_step_evidence(
        1,
        "Run tests and validate the build",
        [event("tool_result", tool=tool, plan_step=1, result=json.dumps(result))],
        "The validation command was executed.",
    )

    assert checked["valid"] is False
    assert reason in checked["reason"]


@pytest.mark.parametrize(
    ("tool", "result"),
    [
        ("run_checks", {"available": True, "passed": True}),
        ("run_command", {"returncode": 0, "timed_out": False}),
        ("run_browser_qa", {"passed": True}),
    ],
)
def test_validation_accepts_only_successful_structured_results(tool, result):
    import json

    checked = evaluate_step_evidence(
        1,
        "Run tests and validate the build",
        [event("tool_result", tool=tool, plan_step=1, result=json.dumps(result))],
        "The validation completed successfully.",
    )

    assert checked["valid"] is True
    assert checked["reason"] is None
    assert checked["validation_results"] == [
        {"passed": True, "summary": {
            "run_checks": "validation check passed",
            "run_command": "validation command exited successfully",
            "run_browser_qa": "browser QA passed",
        }[tool]}
    ]


def test_validation_rejects_unstructured_or_unreadable_results():
    checked = evaluate_step_evidence(
        1,
        "Run tests",
        [event("tool_result", tool="run_checks", plan_step=1, result="not-json")],
        "The tests passed.",
    )

    assert checked["valid"] is False
    assert "unreadable" in checked["reason"]


def test_validation_ignores_results_from_other_plan_steps():
    checked = evaluate_step_evidence(
        2,
        "Run tests",
        [event(
            "tool_result",
            tool="run_checks",
            plan_step=1,
            result='{"available": true, "passed": true}',
        )],
        "The tests passed.",
    )

    assert checked["valid"] is False
