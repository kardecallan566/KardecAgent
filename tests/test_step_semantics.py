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
        ("Create parser.ts", "implementation"),
        ("Run tests/test_parser.py", "validation"),
        ("Run tests for the parser", "validation"),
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


def test_validation_requires_an_executed_check_for_the_active_step():
    missing = evaluate_step_evidence(2, "Run tests and validate the build", [], "Tests passed.")
    assert missing["valid"] is False

    checked = evaluate_step_evidence(
        2, "Run tests and validate the build",
        [event("tool_result", tool="run_checks", plan_step=2, result='{"passed": true}')],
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
