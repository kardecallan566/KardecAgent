from kardecagent.llm.model_capabilities import ModelCapabilityProfile
from kardecagent.llm.model_registry import ModelCapabilityRegistry
from dataclasses import replace

from kardecagent.llm.context_budget import ContextBudgetManager
from kardecagent.llm.model_selection import ModelSelectionPlanner


class FakeProvider:
    provider_name = "ollama"

    def __init__(self, model, context_window, capabilities=()):
        self.model = model
        self.context_window = context_window
        self.capabilities = capabilities
        self.profile_calls = 0

    def get_model_capability_profile(self, *, refresh=False):
        self.profile_calls += 1
        return ModelCapabilityProfile.from_ollama_show(self.model, {
            "capabilities": list(self.capabilities),
            "model_info": {"fixture.context_length": self.context_window},
        })


def test_planner_prefers_larger_eligible_context_without_switching_any_client():
    registry = ModelCapabilityRegistry()
    planner = ModelSelectionPlanner(registry)
    small = FakeProvider("small", 4096, ["tools"])
    large = FakeProvider("large", 32768, ["tools"])
    messages = [{"role": "user", "content": "Leia os arquivos e implemente a correção."}]
    tools = [{"type": "function", "function": {"name": "read_file"}}]

    plan = planner.plan(messages, [small, large], tools=tools)

    assert plan.has_eligible_candidate is True
    assert plan.recommended_model == "large"
    assert [item.eligible for item in plan.candidates] == [True, True]
    assert small.model == "small"
    assert large.model == "large"
    assert plan.analysis.requirements.tool_calling is True


def test_planner_fails_closed_when_capability_or_context_is_unknown():
    registry = ModelCapabilityRegistry()
    planner = ModelSelectionPlanner(registry)

    class UnknownProvider:
        provider_name = "unknown"

        def __init__(self, model):
            self.model = model

        def get_model_capability_profile(self, *, refresh=False):
            return ModelCapabilityProfile.unknown(self.model)

    plan = planner.plan(
        [{"role": "user", "content": "inspect the image"}],
        [UnknownProvider("unknown-model")],
    )

    assert plan.has_eligible_candidate is False
    assert plan.recommended_model is None
    assert "context_window: unknown" in plan.candidates[0].reasons


def test_planner_reports_context_overflow_instead_of_claiming_candidate_is_eligible():
    registry = ModelCapabilityRegistry()
    planner = ModelSelectionPlanner(registry)
    small = FakeProvider("tiny", 512, [])
    messages = [{"role": "user", "content": "x " * 5000}]

    plan = planner.plan(messages, [small], output_reserve=256)

    assert plan.has_eligible_candidate is False
    assert plan.candidates[0].overflow_tokens > 0
    assert any("context_overflow" in reason for reason in plan.candidates[0].reasons)


def test_planner_preserves_provider_and_model_identity_separately():
    registry = ModelCapabilityRegistry()
    planner = ModelSelectionPlanner(registry)

    class ProviderA(FakeProvider):
        provider_name = "provider-a"

    class ProviderB(FakeProvider):
        provider_name = "provider-b"

    a = ProviderA("same-model", 32768)
    b = ProviderB("same-model", 32768)
    plan = planner.plan([{"role": "user", "content": "hello"}], [a, b])

    assert [item.provider for item in plan.candidates] == ["provider-a", "provider-b"]
    assert plan.recommended_provider in {"provider-a", "provider-b"}
    assert plan.recommended_model == "same-model"



def test_planner_compiles_optional_context_for_explicit_task_type_without_mutating_input():
    import json

    registry = ModelCapabilityRegistry()
    planner = ModelSelectionPlanner(registry)
    provider = FakeProvider("context-aware", 4096)
    project_files = [f"src/module_{index:02d}_{'x' * 70}.py" for index in range(30)]
    original_messages = [
        {
            "role": "system",
            "content": "Planning system metadata.",
            "kardecagent_task_type": "coding",
        },
        {
            "role": "user",
            "content": json.dumps({
                "task": "Implement a focused change",
                "project_files": project_files,
                "conversation_history": [],
                "available_skills": [],
            }),
        },
    ]
    original_user_content = original_messages[1]["content"]

    plan = planner.plan(original_messages, [provider])

    candidate = plan.candidates[0]
    assert plan.analysis.task_type == "coding"
    assert "project_files" in candidate.trimmed_sources
    assert candidate.ephemeral_messages_removed == 0
    assert original_messages[1]["content"] == original_user_content



def test_planner_prefers_exact_token_measurements_over_estimated_ties():
    class MixedCountBudgetManager(ContextBudgetManager):
        def measure_for_profile(self, messages, profile, *, output_reserve=None):
            measurement = super().measure_for_profile(
                messages, profile, output_reserve=output_reserve
            )
            if profile.model == "exact":
                return replace(measurement, count_kind="exact")
            return measurement

    registry = ModelCapabilityRegistry()
    planner = ModelSelectionPlanner(registry, MixedCountBudgetManager())
    estimated = FakeProvider("estimated", 32768, ["tools"])
    exact = FakeProvider("exact", 32768, ["tools"])

    plan = planner.plan(
        [{"role": "user", "content": "Read the file and implement the fix."}],
        [estimated, exact],
        tools=[{"type": "function", "function": {"name": "read_file"}}],
    )

    assert plan.candidates[0].context_count_kind == "estimated"
    assert plan.candidates[1].context_count_kind == "exact"
    assert plan.recommended_model == "exact"



def test_planner_does_not_reject_tool_capable_model_for_unknown_json_schema_mode():
    registry = ModelCapabilityRegistry()
    planner = ModelSelectionPlanner(registry)
    provider = FakeProvider("tool-capable", 32768, ["tools"])
    messages = [
        {"role": "system", "content": "KARDECAGENT_TOOL_JSON Return one JSON tool action."},
        {"role": "user", "content": "Create a calculator."},
    ]
    tools = [{"type": "function", "function": {"name": "write_file"}}]

    plan = planner.plan(messages, [provider], tools=tools)

    assert plan.analysis.requirements.tool_calling is True
    assert plan.analysis.requirements.structured_output is None
    assert plan.candidates[0].eligible is True
    assert plan.recommended_model == "tool-capable"
