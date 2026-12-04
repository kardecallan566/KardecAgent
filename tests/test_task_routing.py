from types import SimpleNamespace

from kardecagent.llm.task_routing import evaluate_task_model_route


class FakePlan:
    recommended_provider = "ollama"
    recommended_model = "large-model"

    def as_dict(self):
        return {
            "recommended_provider": self.recommended_provider,
            "recommended_model": self.recommended_model,
            "has_eligible_candidate": True,
            "candidates": [],
        }


class FakeRouter:
    model = "small-model"

    def __init__(self, approved=True):
        self.approved = approved
        self.planner_calls = []
        self.escalation_calls = []

    def plan_task_route(self, messages, *, tools=None, output_reserve=512):
        self.planner_calls.append((messages, tools, output_reserve))
        return FakePlan()

    def request_task_capability_escalation(
        self, messages, reason, *, tools=None, output_reserve=512
    ):
        self.escalation_calls.append((messages, reason, tools, output_reserve))
        request = SimpleNamespace(
            current_model=self.model,
            target_model="large-model",
            reason=reason,
            trigger="task_capability",
        )
        if self.approved:
            self.model = "large-model"
        return self.approved, request


def test_runtime_routing_plans_and_requires_approval_before_switching():
    router = FakeRouter(approved=True)
    messages = [{"role": "user", "content": "Implement a feature"}]
    tools = [{"type": "function", "function": {"name": "read_file"}}]

    result = evaluate_task_model_route(router, messages, tools=tools, output_reserve=256)

    assert result["status"] == "switch_approved"
    assert result["current_model"] == "small-model"
    assert result["active_model_after_decision"] == "large-model"
    assert result["switch_request"]["target_model"] == "large-model"
    assert router.planner_calls[0][1] == tools
    assert router.planner_calls[0][2] == 256
    assert len(router.escalation_calls) == 1


def test_runtime_routing_keeps_current_model_when_approval_is_rejected():
    router = FakeRouter(approved=False)

    result = evaluate_task_model_route(
        router, [{"role": "user", "content": "Fix a bug"}]
    )

    assert result["status"] == "approval_required_or_rejected"
    assert result["active_model_after_decision"] == "small-model"
    assert router.model == "small-model"


def test_runtime_routing_is_advisory_when_client_has_no_capability_planner():
    result = evaluate_task_model_route(object(), [{"role": "user", "content": "hello"}])

    assert result == {"available": False, "status": "unsupported_client"}


def test_runtime_routing_reports_planner_failure_without_blocking_task():
    class BrokenRouter:
        model = "small-model"

        def plan_task_route(self, *_args, **_kwargs):
            raise RuntimeError("inventory unavailable")

    result = evaluate_task_model_route(
        BrokenRouter(), [{"role": "user", "content": "Fix a bug"}]
    )

    assert result["available"] is False
    assert result["status"] == "planning_failed"
    assert "inventory unavailable" in result["error"]



def test_runtime_routing_does_not_switch_when_active_model_is_eligible():
    router = FakeRouter(approved=True)

    class EligibleCurrentPlan(FakePlan):
        candidates = (
            SimpleNamespace(model="small-model", provider="ollama", eligible=True),
            SimpleNamespace(model="large-model", provider="ollama", eligible=True),
        )

    router.plan_task_route = lambda *_args, **_kwargs: EligibleCurrentPlan()

    result = evaluate_task_model_route(
        router, [{"role": "user", "content": "Implement a feature"}]
    )

    assert result["status"] == "current_model_eligible"
    assert result["current_model_eligible"] is True
    assert router.model == "small-model"
    assert router.escalation_calls == []
