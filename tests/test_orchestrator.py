from pathlib import Path

import pytest

from kardecagent.agent.orchestrator import Orchestrator, OrchestrationError, SubtaskExecutionResult
from kardecagent.agent.recovery import RecoveryResult
from kardecagent.agent.state import TaskStatus
from kardecagent.config import Settings
from kardecagent.agent.plan import ExecutionPlan
from kardecagent.tasks import Subtask, SubtaskStatus, TaskBoard


class FakeLLM:
    def __init__(self, response: str):
        self.response = response

    def chat(self, messages):
        from kardecagent.llm.client import LLMResponse
        return LLMResponse(self.response, {})


def make_plan(steps=4):
    return ExecutionPlan(
        "Large task",
        [f"step {i}" for i in range(1, steps + 1)],
        ["tests"],
        [],
        ["all done"],
    )


def test_decompose_stays_inside_approved_plan(tmp_path: Path):
    response = '{"subtasks":['         '{"id":"1","title":"Core","objective":"Core","scope":["src"],"dependencies":[],"completion_criteria":["core"],"plan_steps":[1,2]},'         '{"id":"2","title":"Tests","objective":"Tests","scope":["tests"],"dependencies":["1"],"completion_criteria":["tests"],"plan_steps":[3,4]}'         ']}'
    orchestrator = Orchestrator(FakeLLM(response), Settings())
    board = orchestrator.decompose(make_plan(), tmp_path)
    assert list(board.subtasks) == ["1", "2"]
    assert board.get("2").dependencies == ("1",)


def test_decompose_rejects_unapproved_plan_step(tmp_path: Path):
    response = '{"subtasks":['         '{"id":"1","title":"Core","objective":"Core","dependencies":[],"completion_criteria":["core"],"plan_steps":[99]},'         '{"id":"2","title":"Tests","objective":"Tests","dependencies":[],"completion_criteria":["tests"],"plan_steps":[1]}'         ']}'
    orchestrator = Orchestrator(FakeLLM(response), Settings())
    with pytest.raises(OrchestrationError, match="approved plan_steps"):
        orchestrator.decompose(make_plan(), tmp_path)


def test_sequential_execution_obeys_dependencies(tmp_path: Path):
    response = '{"subtasks":['         '{"id":"1","title":"Core","objective":"Core","scope":["src"],"dependencies":[],"completion_criteria":["core"],"plan_steps":[1,2]},'         '{"id":"2","title":"Tests","objective":"Tests","scope":["tests"],"dependencies":["1"],"completion_criteria":["tests"],"plan_steps":[3,4]}'         ']}'
    orchestrator = Orchestrator(FakeLLM(response), Settings())
    board = orchestrator.decompose(make_plan(), tmp_path)
    order = []

    def execute(subtask):
        order.append(subtask.id)
        return SubtaskExecutionResult(subtask.id, "completed", "ok", ["verified"])

    result = orchestrator.execute_sequentially(board, execute)
    assert order == ["1", "2"]
    assert result.completed
    assert all(t.status is SubtaskStatus.COMPLETED for t in result.subtasks.values())


def test_failed_subtask_blocks_dependents(tmp_path: Path):
    response = '{"subtasks":['         '{"id":"1","title":"Core","objective":"Core","dependencies":[],"completion_criteria":["core"],"plan_steps":[1,2]},'         '{"id":"2","title":"Tests","objective":"Tests","dependencies":["1"],"completion_criteria":["tests"],"plan_steps":[3,4]}'         ']}'
    orchestrator = Orchestrator(FakeLLM(response), Settings())
    board = orchestrator.decompose(make_plan(), tmp_path)

    def execute(subtask):
        return SubtaskExecutionResult(subtask.id, "failed", "broken", [])

    result = orchestrator.execute_sequentially(board, execute)
    assert result.get("1").status is SubtaskStatus.FAILED
    assert result.get("2").status is SubtaskStatus.BLOCKED


def test_sequential_resume_prioritizes_active_subtask_and_step(tmp_path: Path):
    orchestrator = Orchestrator(FakeLLM("{}"), Settings())
    from kardecagent.tasks import Subtask, TaskBoard
    board = TaskBoard()
    board.add(Subtask("1", "First", "First", scope=("src",), plan_steps=(1,)))
    board.add(Subtask("2", "Second", "Second", scope=("tests",), plan_steps=(2,)))
    calls = []

    def execute(subtask, resume_step=1):
        calls.append((subtask.id, resume_step))
        return SubtaskExecutionResult(subtask.id, "completed", "ok", ["verified"], resume_step)

    result = orchestrator.execute_sequentially(
        board,
        execute,
        resume_subtask_id="2",
        resume_step=2,
    )
    assert result.completed
    assert calls[0] == ("2", 2)
def test_subtask_retry_normalizes_max_iterations_state(tmp_path: Path, monkeypatch):
    orchestrator = Orchestrator(FakeLLM("{}"), Settings(max_iterations=1))
    parent_plan = ExecutionPlan("Large task", ["Implement"], ["tests"], [], ["done"])
    board = TaskBoard()
    board.add(Subtask("1", "Implementation", "Implement", scope=("src",), plan_steps=(1,)))
    statuses = []
    limits = []

    def execute(*args, **kwargs):
        state = args[3]
        statuses.append(state.status)
        limits.append(kwargs.get("max_iterations"))
        if len(statuses) == 1:
            state.transition(TaskStatus.MAX_ITERATIONS, reason="Test limit reached.")
            state.record("max_iterations", "Maximum execution iterations reached.")
            return state
        assert state.status is TaskStatus.RESUMING
        state.transition(TaskStatus.RUNNING, reason="Retry started.")
        state.transition(TaskStatus.VERIFYING, reason="Retry verification started.")
        state.transition(TaskStatus.VERIFIED, reason="Retry verification passed.")
        state.transition(TaskStatus.COMPLETED, reason="Retry completed.")
        return state

    monkeypatch.setattr(orchestrator.agent_loop, "execute_approved_plan", execute)
    monkeypatch.setattr(
        orchestrator.recovery,
        "recover",
        lambda *args, **kwargs: RecoveryResult(True, resume_step=1),
    )

    result = orchestrator.execute_approved_plan(
        tmp_path,
        "parent",
        parent_plan,
        board,
    )

    assert statuses == [TaskStatus.RUNNING, TaskStatus.RESUMING]
    assert limits == [1, 2]
    assert result.completed




def test_subtask_does_not_retry_non_transient_command_failure(tmp_path: Path, monkeypatch):
    orchestrator = Orchestrator(FakeLLM("{}"), Settings(max_iterations=2))
    parent_plan = ExecutionPlan("Large task", ["Implement"], ["tests"], [], ["done"])
    board = TaskBoard()
    board.add(Subtask("1", "Implementation", "Implement", scope=("src",), plan_steps=(1,)))
    calls = []

    def execute(*args, **kwargs):
        state = args[3]
        calls.append(state.status)
        state.record(
            "tool_error",
            "run_command failed: command exited with status 1",
            tool="run_command",
            error="command exited with status 1",
        )
        state.transition(TaskStatus.FAILED, reason="Command failed.")
        return state

    monkeypatch.setattr(orchestrator.agent_loop, "execute_approved_plan", execute)
    monkeypatch.setattr(
        orchestrator.recovery,
        "recover",
        lambda *args, **kwargs: RecoveryResult(True, resume_step=1),
    )

    result = orchestrator.execute_approved_plan(tmp_path, "parent", parent_plan, board)

    assert calls == [TaskStatus.RUNNING]
    assert not result.completed
    assert result.get("1").status is SubtaskStatus.FAILED
    assert "external side effects" in result.get("1").result



def test_independent_subtasks_run_in_parallel_with_disjoint_scopes(tmp_path: Path):
    import threading
    import time

    orchestrator = Orchestrator(FakeLLM("{}"), Settings(max_parallel_subtasks=2))
    board = TaskBoard()
    board.add(Subtask("1", "Core", "Core", scope=("src/core",), plan_steps=(1,)))
    board.add(Subtask("2", "Tests", "Tests", scope=("tests",), plan_steps=(2,)))
    active = 0
    maximum = 0
    lock = threading.Lock()

    def execute(subtask):
        nonlocal active, maximum
        with lock:
            active += 1
            maximum = max(maximum, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return SubtaskExecutionResult(subtask.id, "completed", "ok", ["verified"])

    result = orchestrator.execute_sequentially(board, execute)

    assert result.completed
    assert maximum == 2


def test_overlapping_subtask_scopes_are_never_run_in_parallel(tmp_path: Path):
    import threading
    import time

    orchestrator = Orchestrator(FakeLLM("{}"), Settings(max_parallel_subtasks=4))
    board = TaskBoard()
    board.add(Subtask("1", "Parent scope", "Parent", scope=("src",), plan_steps=(1,)))
    board.add(Subtask("2", "Nested scope", "Nested", scope=("src/module",), plan_steps=(2,)))
    active = 0
    maximum = 0
    lock = threading.Lock()

    def execute(subtask):
        nonlocal active, maximum
        with lock:
            active += 1
            maximum = max(maximum, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        return SubtaskExecutionResult(subtask.id, "completed", "ok", ["verified"])

    result = orchestrator.execute_sequentially(board, execute)

    assert result.completed
    assert maximum == 1



def test_parallel_resume_uses_each_subtasks_persisted_cursor(tmp_path: Path):
    orchestrator = Orchestrator(FakeLLM("{}"), Settings(max_parallel_subtasks=2))
    board = TaskBoard()
    first = Subtask("1", "Core", "Core", scope=("src/core",), plan_steps=(1, 2, 3))
    second = Subtask("2", "UI", "UI", scope=("src/ui",), plan_steps=(4, 5, 6))
    first.current_step = 2
    second.current_step = 3
    board.add(first)
    board.add(second)
    received_steps = {}

    def execute(subtask, resume_step=1):
        received_steps[subtask.id] = resume_step
        return SubtaskExecutionResult(subtask.id, "completed", "ok", ["evidence"])

    result = orchestrator.execute_sequentially(board, execute)

    assert result.completed
    assert received_steps == {"1": 2, "2": 3}



def test_adaptive_parallelism_limit_caps_independent_subtasks(tmp_path: Path):
    import threading
    import time

    orchestrator = Orchestrator(FakeLLM("{}"), Settings(max_parallel_subtasks=4))
    board = TaskBoard()
    board.add(Subtask("1", "Core", "Core", scope=("src/core",), plan_steps=(1,)))
    board.add(Subtask("2", "Tests", "Tests", scope=("tests",), plan_steps=(2,)))
    active = 0
    maximum = 0
    lock = threading.Lock()

    def execute(subtask):
        nonlocal active, maximum
        with lock:
            active += 1
            maximum = max(maximum, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        return SubtaskExecutionResult(subtask.id, "completed", "ok", ["verified"])

    result = orchestrator.execute_sequentially(board, execute, parallelism_limit=1)
    assert result.completed
    assert maximum == 1


def test_adaptive_assessment_can_trigger_decomposition(tmp_path: Path):
    from kardecagent.agent.adaptive_intelligence import AdaptiveIntelligenceEngine

    orchestrator = Orchestrator(FakeLLM("{}"), Settings())
    plan = make_plan(steps=4)
    assessment = AdaptiveIntelligenceEngine().assess(
        "Implement secure backend architecture and database migration",
        plan_steps=plan.steps,
        project_file_count=0,
    )
    assert assessment.recommend_decomposition
    assert orchestrator.should_decompose(plan, tmp_path, assessment=assessment)


def test_subtask_skills_are_selected_and_loaded_only_after_explicit_approval(tmp_path: Path, monkeypatch):
    import json
    from kardecagent.agent.skills import SkillCatalog
    from kardecagent.agent.state import TaskState, TaskStatus

    package = tmp_path / ".kardecagent" / "skills" / "python-tests"
    package.mkdir(parents=True)
    (package / "manifest.json").write_text(json.dumps({
        "id": "python-tests",
        "name": "Python Testing",
        "description": "Create and validate Python tests with pytest",
        "tags": ["python", "pytest", "testing"],
        "dependencies": [],
    }), encoding="utf-8")
    (package / "SKILL.md").write_text("Prefer focused pytest tests.", encoding="utf-8")

    orchestrator = Orchestrator(FakeLLM("{}"), Settings())
    board = TaskBoard()
    board.add(Subtask(
        "tests", "Write Python tests", "Implement Python tests using pytest",
        scope=("tests",), plan_steps=(1,),
    ))
    approvals = []
    observed_contexts = []

    def approve(skill_ids):
        approvals.append(skill_ids)
        return skill_ids == ("python-tests",)

    def execute(root, task, plan, state, **kwargs):
        observed_contexts.append(kwargs["context"]["skill_prompt_sections"])
        state.transition(TaskStatus.VERIFYING, reason="Fixture verification.")
        state.transition(TaskStatus.VERIFIED, reason="Fixture verified.")
        state.record("completed", "Fixture completion evidence.", result="fixture verification passed")
        state.transition(TaskStatus.COMPLETED, reason="Fixture completed.")
        return state

    monkeypatch.setattr(orchestrator.agent_loop, "execute_approved_plan", execute)
    result = orchestrator.execute_approved_plan(
        tmp_path, "Implement Python tests", make_plan(steps=1), board,
        skill_catalog=SkillCatalog(tmp_path),
        skill_approval_callback=approve,
    )

    assert result.completed
    assert ("python-tests",) in approvals
    assert len(approvals) > 1
    assert len(observed_contexts) == 1
    assert "REFERENCE SKILL: Python Testing" in observed_contexts[0][0]


def test_subtask_skill_refusal_keeps_skill_instructions_unloaded(tmp_path: Path, monkeypatch):
    import json
    from kardecagent.agent.skills import SkillCatalog
    from kardecagent.agent.state import TaskStatus

    package = tmp_path / ".kardecagent" / "skills" / "python-tests"
    package.mkdir(parents=True)
    (package / "manifest.json").write_text(json.dumps({
        "id": "python-tests", "name": "Python Testing",
        "description": "Python pytest testing", "tags": ["python", "pytest"],
        "dependencies": [],
    }), encoding="utf-8")
    (package / "SKILL.md").write_text("Sensitive instructions should not load.", encoding="utf-8")

    orchestrator = Orchestrator(FakeLLM("{}"), Settings())
    board = TaskBoard()
    board.add(Subtask(
        "tests", "Write Python tests", "Implement Python tests using pytest",
        scope=("tests",), plan_steps=(1,),
    ))
    observed = []

    def execute(root, task, plan, state, **kwargs):
        observed.extend(kwargs["context"]["skill_prompt_sections"])
        state.transition(TaskStatus.VERIFYING, reason="Fixture verification.")
        state.transition(TaskStatus.VERIFIED, reason="Fixture verified.")
        state.record("completed", "Fixture completion evidence.", result="fixture verification passed")
        state.transition(TaskStatus.COMPLETED, reason="Fixture completed.")
        return state

    monkeypatch.setattr(orchestrator.agent_loop, "execute_approved_plan", execute)
    result = orchestrator.execute_approved_plan(
        tmp_path, "Implement Python tests", make_plan(steps=1), board,
        skill_catalog=SkillCatalog(tmp_path),
        skill_approval_callback=lambda skill_ids: False,
    )

    assert result.completed
    assert observed == []


def test_specialist_model_executes_only_after_explicit_subtask_approval(tmp_path: Path, monkeypatch):
    from kardecagent.agent.loop import AgentLoop
    from kardecagent.llm.router import EscalatingLLMClient

    class ModelClient:
        def __init__(self, model, strengths):
            self.model = model
            self.model_capabilities = {"strengths": strengths}

        def chat(self, messages, *, temperature=0.2):
            raise AssertionError("test execution is intercepted before inference")

    primary = ModelClient("primary", ["reasoning"])
    specialist = ModelClient("coder", ["coding"])
    llm = EscalatingLLMClient(primary, [specialist])
    orchestrator = Orchestrator(llm, Settings())
    board = TaskBoard()
    board.add(Subtask(
        "1", "Implementation", "Implement the Python module",
        scope=("src",), plan_steps=(1,), role="developer",
    ))
    seen_models = []
    handoff_contexts = []
    approvals = []

    def fake_execute(self, *args, **kwargs):
        seen_models.append(self.llm.model)
        handoff_contexts.append(kwargs.get("context", {}).get("specialist_handoff"))
        state = args[3]
        state.transition(TaskStatus.VERIFYING, reason="fixture verification")
        state.transition(TaskStatus.VERIFIED, reason="fixture verified")
        state.record("completed", "Fixture completion evidence.", result="fixture verification passed")
        state.transition(TaskStatus.COMPLETED, reason="fixture completed")
        return state

    monkeypatch.setattr(AgentLoop, "execute_approved_plan", fake_execute)
    result = orchestrator.execute_approved_plan(
        tmp_path, "Implement module", make_plan(1), board,
        model_switch_approval_callback=lambda request: approvals.append(request) or True,
    )

    assert result.completed
    assert seen_models == ["coder"]
    assert handoff_contexts[0]["role"] == "developer"
    assert handoff_contexts[0]["allowed_paths"] == ["src"]
    assert handoff_contexts[0]["permissions_granted"] == []
    assert len(approvals) == 1
    assert approvals[0].target_model == "coder"
    assert approvals[0].trigger == "subtask_assignment"


def test_specialist_model_is_not_used_without_approval_callback(tmp_path: Path, monkeypatch):
    from kardecagent.agent.loop import AgentLoop
    from kardecagent.llm.router import EscalatingLLMClient

    class ModelClient:
        def __init__(self, model, strengths):
            self.model = model
            self.model_capabilities = {"strengths": strengths}

        def chat(self, messages, *, temperature=0.2):
            raise AssertionError("test execution is intercepted before inference")

    primary = ModelClient("primary", ["reasoning"])
    specialist = ModelClient("coder", ["coding"])
    orchestrator = Orchestrator(EscalatingLLMClient(primary, [specialist]), Settings())
    board = TaskBoard()
    board.add(Subtask(
        "1", "Implementation", "Implement the Python module",
        scope=("src",), plan_steps=(1,), role="developer",
    ))
    seen_models = []

    def fake_execute(self, *args, **kwargs):
        seen_models.append(self.llm.model)
        state = args[3]
        state.transition(TaskStatus.VERIFYING, reason="fixture verification")
        state.transition(TaskStatus.VERIFIED, reason="fixture verified")
        state.record("completed", "Fixture completion evidence.", result="fixture verification passed")
        state.transition(TaskStatus.COMPLETED, reason="fixture completed")
        return state

    monkeypatch.setattr(AgentLoop, "execute_approved_plan", fake_execute)
    result = orchestrator.execute_approved_plan(
        tmp_path, "Implement module", make_plan(1), board,
    )

    assert result.completed
    assert seen_models == ["primary"]


def test_rejected_specialist_model_keeps_primary_for_subtask(tmp_path: Path, monkeypatch):
    from kardecagent.agent.loop import AgentLoop
    from kardecagent.llm.router import EscalatingLLMClient

    class ModelClient:
        def __init__(self, model, strengths):
            self.model = model
            self.model_capabilities = {"strengths": strengths}

        def chat(self, messages, *, temperature=0.2):
            raise AssertionError("test execution is intercepted before inference")

    primary = ModelClient("primary", ["reasoning"])
    specialist = ModelClient("coder", ["coding"])
    orchestrator = Orchestrator(EscalatingLLMClient(primary, [specialist]), Settings())
    board = TaskBoard()
    board.add(Subtask(
        "1", "Implementation", "Implement the Python module",
        scope=("src",), plan_steps=(1,), role="developer",
    ))
    seen_models = []

    def fake_execute(self, *args, **kwargs):
        seen_models.append(self.llm.model)
        state = args[3]
        state.transition(TaskStatus.VERIFYING, reason="fixture verification")
        state.transition(TaskStatus.VERIFIED, reason="fixture verified")
        state.record("completed", "Fixture completion evidence.", result="fixture verification passed")
        state.transition(TaskStatus.COMPLETED, reason="fixture completed")
        return state

    monkeypatch.setattr(AgentLoop, "execute_approved_plan", fake_execute)
    result = orchestrator.execute_approved_plan(
        tmp_path, "Implement module", make_plan(1), board,
        model_switch_approval_callback=lambda request: False,
    )

    assert result.completed
    assert seen_models == ["primary"]


def test_resume_rejects_unknown_subtask_instead_of_running_another(tmp_path):
    orchestrator = Orchestrator(FakeLLM("{}"), Settings())
    board = TaskBoard()
    board.add(Subtask("available", "Available", "Work", scope=("src",), plan_steps=(1,)))
    calls = []

    with pytest.raises(OrchestrationError, match="unknown subtask"):
        orchestrator.execute_sequentially(
            board,
            lambda subtask: calls.append(subtask.id),
            resume_subtask_id="missing",
        )
    assert calls == []
    assert board.get("available").status is SubtaskStatus.PENDING


def test_resume_rejects_target_with_unfinished_dependencies(tmp_path):
    orchestrator = Orchestrator(FakeLLM("{}"), Settings())
    board = TaskBoard()
    board.add(Subtask("dependency", "Dependency", "Work", scope=("src",), plan_steps=(1,)))
    board.add(Subtask(
        "target", "Target", "Work", scope=("tests",),
        dependencies=("dependency",), plan_steps=(2,),
    ))
    calls = []

    with pytest.raises(OrchestrationError, match="dependencies must be completed"):
        orchestrator.execute_sequentially(
            board,
            lambda subtask: calls.append(subtask.id),
            resume_subtask_id="target",
        )
    assert calls == []
    assert board.get("dependency").status is SubtaskStatus.PENDING


def test_executor_result_for_wrong_subtask_is_rejected(tmp_path):
    orchestrator = Orchestrator(FakeLLM("{}"), Settings())
    board = TaskBoard()
    board.add(Subtask("expected", "Expected", "Work", scope=("src",), plan_steps=(1,)))

    result = orchestrator.execute_sequentially(
        board,
        lambda subtask: SubtaskExecutionResult(
            "different", "completed", "wrong result", ["some evidence"]
        ),
    )

    assert not result.completed
    assert result.get("expected").status is SubtaskStatus.FAILED
    assert "expected 'expected'" in result.get("expected").result


def test_completed_executor_result_requires_nonempty_evidence(tmp_path):
    orchestrator = Orchestrator(FakeLLM("{}"), Settings())
    board = TaskBoard()
    board.add(Subtask("1", "Work", "Work", scope=("src",), plan_steps=(1,)))

    result = orchestrator.execute_sequentially(
        board,
        lambda subtask: SubtaskExecutionResult(subtask.id, "completed", "done", []),
    )

    assert not result.completed
    assert result.get("1").status is SubtaskStatus.FAILED
    assert "requires at least one evidence item" in result.get("1").result


@pytest.mark.parametrize("value", [0, -1, True, "2"])
def test_parallelism_limit_requires_positive_integer(tmp_path, value):
    orchestrator = Orchestrator(FakeLLM("{}"), Settings())
    board = TaskBoard()
    board.add(Subtask("1", "Work", "Work", scope=("src",), plan_steps=(1,)))

    with pytest.raises(OrchestrationError, match="parallelism_limit"):
        orchestrator.execute_sequentially(
            board,
            lambda subtask: SubtaskExecutionResult(subtask.id, "completed", "done", ["verified"]),
            parallelism_limit=value,
        )


@pytest.mark.parametrize("value", [0, -1, True, "2"])
def test_resume_step_requires_positive_integer(tmp_path, value):
    orchestrator = Orchestrator(FakeLLM("{}"), Settings())
    board = TaskBoard()
    board.add(Subtask("1", "Work", "Work", scope=("src",), plan_steps=(1,)))

    with pytest.raises(OrchestrationError, match="resume_step"):
        orchestrator.execute_sequentially(
            board,
            lambda subtask: SubtaskExecutionResult(subtask.id, "completed", "done", ["verified"]),
            resume_step=value,
        )


def test_typed_specialist_handoff_contains_only_approved_scope_and_context(tmp_path):
    from kardecagent.agent.specialist_handoff import SpecialistHandoff, SpecialistHandoffError

    board = TaskBoard()
    dependency = Subtask("base", "Base", "Build base", scope=("src/base",), plan_steps=(1,))
    dependency.status = SubtaskStatus.COMPLETED
    dependency.result = "Base implemented"
    dependency.evidence = ["base tests passed"]
    board.add(dependency)
    target = Subtask("tests", "Test base", "Validate base", role="tester", scope=("tests/base",), dependencies=("base",), plan_steps=(2,))
    board.add(target)
    handoff = SpecialistHandoff.build("Project task", make_plan(2), target, board)
    payload = handoff.as_dict()
    assert payload["role"] == "tester"
    assert payload["approved_plan_steps"] == [2]
    assert payload["allowed_paths"] == ["tests/base"]
    assert payload["dependencies"] == [{"subtask_id": "base", "summary": "Base implemented", "evidence": ["base tests passed"]}]
    assert payload["permissions_granted"] == []
    assert payload["authority"] == "approved_plan_and_declared_scope_only"
    dependency.status = SubtaskStatus.FAILED
    with pytest.raises(SpecialistHandoffError, match="not completed"):
        SpecialistHandoff.build("Project task", make_plan(2), target, board)


def test_specialist_outcome_rejects_wrong_subtask_and_unsubstantiated_success(tmp_path):
    from kardecagent.agent.specialist_handoff import SpecialistHandoff, SpecialistOutcome, SpecialistHandoffError
    board = TaskBoard()
    subtask = Subtask("one", "Work", "Do work", role="developer", scope=("src",), plan_steps=(1,))
    board.add(subtask)
    handoff = SpecialistHandoff.build("Project", make_plan(1), subtask, board)
    with pytest.raises(SpecialistHandoffError, match="does not match"):
        SpecialistOutcome.validate(handoff, subtask_id="other", status="completed", summary="done", evidence=["verified"])
    with pytest.raises(SpecialistHandoffError, match="requires evidence"):
        SpecialistOutcome.validate(handoff, subtask_id="one", status="completed", summary="done", evidence=[])
    outcome = SpecialistOutcome.validate(handoff, subtask_id="one", status="completed", summary="done", evidence=["tests passed"])
    assert outcome.handoff_id == handoff.handoff_id
    assert outcome.as_dict()["role"] == "developer"


def test_decomposition_accepts_security_and_documentation_specialists(tmp_path):
    response = '{"subtasks":['
    response += '{"id":"1","title":"Security review","objective":"Review security","role":"security_reviewer","scope":["src"],"dependencies":[],"completion_criteria":["review"],"plan_steps":[1]},'
    response += '{"id":"2","title":"Docs","objective":"Document API","role":"documenter","scope":["docs"],"dependencies":[],"completion_criteria":["docs"],"plan_steps":[2]}]}'
    board = Orchestrator(FakeLLM(response), Settings()).decompose(make_plan(2), tmp_path)
    assert board.get("1").role == "security_reviewer"
    assert board.get("2").role == "documenter"


def test_failure_router_recommends_specialist_without_automatic_reassignment():
    from kardecagent.agent.failure_routing import SpecialistFailureRouter

    recommendation = SpecialistFailureRouter.recommend(
        {"category": "verification", "recovery_guidance": "Inspect failed assertions."},
        current_role="developer",
    )
    payload = recommendation.as_dict()
    assert payload["suggested_role"] == "tester"
    assert payload["requires_user_approval"] is True
    assert payload["automatic_reassignment"] is False
    assert payload["model_switch_performed"] is False
    assert payload["skill_activation_performed"] is False
    assert "Inspect failed assertions." in payload["reason"]


def test_failure_router_unknown_category_uses_safe_review_fallback():
    from kardecagent.agent.failure_routing import SpecialistFailureRouter

    recommendation = SpecialistFailureRouter.recommend(
        {"category": "untrusted-invented-category"}, current_role="developer"
    )
    assert recommendation.failure_category == "unknown"
    assert recommendation.suggested_role == "reviewer"
    assert recommendation.automatic_reassignment is False


def test_orchestrator_records_failure_route_without_changing_role(tmp_path):
    from kardecagent.agent.state import TaskState

    orchestrator = Orchestrator(FakeLLM("{}"), Settings())
    board = TaskBoard()
    board.add(Subtask("one", "Implement", "Implement feature", role="developer", scope=("src",), plan_steps=(1,)))
    parent = TaskState("parent task", str(tmp_path))
    parent.transition(TaskStatus.RUNNING)

    result = orchestrator.execute_sequentially(
        board,
        lambda subtask: SubtaskExecutionResult(
            subtask.id, "failed", "verification failed", [],
            diagnostic={"category": "verification", "recovery_guidance": "Run focused tests."},
        ),
        parent_state=parent,
    )
    route_events = [event for event in parent.events if event.event_type == "specialist_failure_route_recommended"]
    assert result.get("one").status is SubtaskStatus.FAILED
    assert result.get("one").role == "developer"
    assert len(route_events) == 1
    recommendation = route_events[0].data["recommendation"]
    assert recommendation["suggested_role"] == "tester"
    assert recommendation["automatic_reassignment"] is False



def test_rejected_model_switch_recursively_splits_failed_subtask_on_primary_model(
    tmp_path: Path, monkeypatch
):
    from types import SimpleNamespace
    from kardecagent.agent.loop import AgentLoop
    from kardecagent.agent.state import TaskState
    from kardecagent.llm.router import EscalatingLLMClient

    class ModelClient:
        def __init__(self, model, strengths):
            self.model = model
            self.model_capabilities = {"strengths": strengths}

        def chat(self, messages, *, temperature=0.2):
            raise AssertionError("recursive fallback test must not call model planning")

    primary = ModelClient("small-local-model", ["reasoning"])
    specialist = ModelClient("large-coder-model", ["coding"])
    orchestrator = Orchestrator(
        EscalatingLLMClient(primary, [specialist]),
        Settings(max_iterations=1, max_parallel_subtasks=1),
    )
    board = TaskBoard()
    board.add(Subtask(
        "root-work", "Implement feature", "Implement the Python module",
        role="developer", scope=("src",), plan_steps=(1,),
    ))
    parent_state = TaskState("Implement feature", str(tmp_path))
    parent_state.transition(TaskStatus.RUNNING)
    approvals = []
    executions = []
    persisted_board_ids = []

    def deny_switch(request):
        approvals.append(request)
        return False

    orchestrator.llm.set_approval_callback(deny_switch)

    def fake_execute(self, *args, **kwargs):
        state = args[3]
        subtask = kwargs["context"]["subtask"]
        executions.append({
            "model": self.llm.model,
            "depth": subtask["depth"],
            "steps": list(args[2].steps),
            "scope": kwargs["allowed_scope"],
        })
        if subtask["depth"] < 2:
            state.record(
                "model_request_failed",
                "The current model lacks the capability required for this approved step.",
                error="Insufficient safe output-token headroom for the current context window.",
            )
            state.transition(TaskStatus.MAX_ITERATIONS, reason="The current model could not complete the step after capability escalation was declined.")
            state.record("max_iterations", "Maximum execution iterations reached.")
            return state
        state.transition(TaskStatus.VERIFYING, reason="Focused child task verification.")
        state.transition(TaskStatus.VERIFIED, reason="Focused child task verified.")
        state.record("completed", "Focused child task completed.", result="child read-back verified")
        state.transition(TaskStatus.COMPLETED, reason="Focused child task completed.")
        return state

    monkeypatch.setattr(AgentLoop, "execute_approved_plan", fake_execute)
    monkeypatch.setattr(
        orchestrator.recovery,
        "recover",
        lambda *args, **kwargs: RecoveryResult(True, resume_step=1),
    )
    monkeypatch.setattr(
        orchestrator.retry_policy,
        "decide",
        lambda **kwargs: SimpleNamespace(
            allowed=False, reason="test disables retries", attempt=1, iteration_limit=1
        ),
    )

    result = orchestrator.execute_approved_plan(
        tmp_path,
        "Implement feature",
        make_plan(1),
        board,
        parent_state=parent_state,
        model_switch_approval_callback=deny_switch,
        progress_callback=lambda current: persisted_board_ids.append(tuple(current.subtasks)),
    )

    assert result.completed
    assert len(approvals) == 1
    assert orchestrator.llm.approval_callback is None
    assert approvals[0].target_model == "large-coder-model"
    assert len(executions) == 13  # root + 3 children + 9 grandchildren
    assert all(item["model"] == "small-local-model" for item in executions)
    assert all(item["scope"] == ("src",) for item in executions)
    assert persisted_board_ids and all(ids == ("root-work",) for ids in persisted_board_ids)
    assert any(event.event_type == "subtask_recursive_progress" for event in parent_state.events)
    assert [item["depth"] for item in executions].count(0) == 1
    assert [item["depth"] for item in executions].count(1) == 3
    assert [item["depth"] for item in executions].count(2) == 9
    assert [item["depth"] for item in executions] == [
        0, 1, 2, 2, 2, 1, 2, 2, 2, 1, 2, 2, 2
    ]
    assert len({tuple(item["steps"]) for item in executions if item["depth"] == 1}) == 3
    assert any(
        event.event_type == "subtask_recursive_decomposition_started"
        and event.data["model_switch_performed"] is False
        for event in parent_state.events
    )
    assert any(
        event.event_type == "subtask_recursive_decomposition_finished"
        and event.data["completed"] is True
        for event in parent_state.events
    )



def test_decomposer_falls_back_to_approved_file_scope_when_model_json_fails(tmp_path: Path):
    from dataclasses import replace

    plan = replace(
        make_plan(steps=3),
        impact_analysis={"planned_paths": ["src/approved.py"]},
    )
    orchestrator = Orchestrator(FakeLLM("not valid decomposition JSON"), Settings())

    board = orchestrator.decompose(plan, tmp_path)

    assert list(board.subtasks) == ["fallback_inspect", "fallback_implement", "fallback_verify"]
    assert all(item.scope == ("src/approved.py",) for item in board.subtasks.values())
    assert board.get("fallback_inspect").execution_steps
    assert board.get("fallback_implement").dependencies == ("fallback_inspect",)
    assert board.get("fallback_verify").dependencies == ("fallback_implement",)
    assert all(item.plan_steps == (1, 2, 3) for item in board.subtasks.values())


def test_should_decompose_can_be_forced_after_model_switch_decline(tmp_path: Path):
    orchestrator = Orchestrator(FakeLLM("{}"), Settings())
    assert orchestrator.should_decompose(
        make_plan(steps=1), tmp_path, project_file_count=1, force=True
    )



def test_decomposer_rejects_scope_wider_than_approved_paths_and_uses_safe_fallback(tmp_path: Path):
    from dataclasses import replace

    broad_scope = '{"subtasks":['
    broad_scope += '{"id":"1","title":"Edit","objective":"Edit module","scope":["src"],"plan_steps":[1]},'
    broad_scope += '{"id":"2","title":"Verify","objective":"Verify module","scope":["src"],"plan_steps":[1]}]}'
    plan = replace(
        make_plan(steps=1),
        impact_analysis={"planned_paths": ["src/approved.py"]},
    )
    board = Orchestrator(FakeLLM(broad_scope), Settings()).decompose(plan, tmp_path)

    assert all(item.scope == ("src/approved.py",) for item in board.subtasks.values())
    assert all(item.id.startswith("fallback_") for item in board.subtasks.values())



def test_refusal_decomposition_does_not_invent_scope_without_approved_paths(tmp_path: Path):
    orchestrator = Orchestrator(FakeLLM("not valid JSON"), Settings())
    with pytest.raises(OrchestrationError, match="approved impact_analysis.planned_paths"):
        orchestrator.decompose(
            make_plan(steps=1), tmp_path, require_approved_scope=True
        )



def test_clearing_switch_consent_preserves_an_already_approved_model():
    from kardecagent.llm.router import EscalatingLLMClient

    class ModelClient:
        def __init__(self, model):
            self.model = model

        def chat(self, messages, *, temperature=0.2):
            raise AssertionError("model inference is not part of this state test")

    primary = ModelClient("primary")
    approved = ModelClient("previously-approved")
    llm = EscalatingLLMClient(primary, [approved])
    llm.set_approval_callback(lambda _request: True)
    llm.active_index = 1
    llm._switch_used = True

    llm.clear_approval_callback()

    assert llm.model == "previously-approved"
    assert llm._switch_used is True
    assert llm.approval_callback is None
