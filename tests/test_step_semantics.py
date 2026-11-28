import pytest

from kardecagent.agent.step_semantics import classify_step, classify_steps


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
