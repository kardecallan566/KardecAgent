from __future__ import annotations

import json
import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath
from threading import RLock
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .micro_agents import is_small_model
from ..config import Settings
from ..llm.router import ChatClient, EscalatingLLMClient, ModelSwitchRequest
from ..llm.cleaner import extract_json_payload
from ..project import project_inventory, project_snapshot
from .diagnostics import diagnose_failure
from .adaptive_intelligence import AdaptiveIntelligenceEngine
from .skills import SkillCatalog, SkillError
from .skill_orchestrator import SkillOrchestrator
from .model_intelligence import ModelCapabilityCatalog
from .loop import AgentLoop
from .plan import ExecutionPlan
from .recovery import RecoveryManager
from .retry_policy import RetryPolicy
from .specialist_handoff import SpecialistHandoff, SpecialistOutcome
from .failure_routing import SpecialistFailureRouter
from .state import TaskStatus
from ..tasks import Subtask, SubtaskManager, TaskBoard, SubtaskStatus

DECOMPOSITION_PROMPT = """You are the KardecAgent task decomposer.
The main execution plan has already been explicitly approved by the user.
Decompose it into 2-6 logical subtasks only when useful.

Rules:
- Never expand the approved scope.
- Every subtask must map to one or more approved plan steps.
- Every implementation subtask must declare a non-empty project-relative scope.
- project_files is a bounded, relevance-ranked path sample. project_map.total_files, top_level_directories and extension_counts describe the full workspace; directory_map is a bounded top-directory sample with parent relationships and file counts. Never assume omitted paths do not exist; use native list/search tools during execution. Treat index_cache as cache telemetry, not source semantics.
- Dependencies must be explicit.
- role must be one of: architect, developer, debugger, tester, reviewer, security_reviewer, documenter, planner.
- Independent subtasks may run in parallel only when dependencies and file scopes do not overlap.
- Return ONLY JSON:
{"subtasks":[{"id":"1","title":"...","objective":"...","scope":["src/..."],"dependencies":[],"completion_criteria":["..."],"plan_steps":[1]}]}
"""

class OrchestrationError(ValueError):
    pass

@dataclass(frozen=True)
class SubtaskExecutionResult:
    subtask_id: str
    status: str
    summary: str
    evidence: list[str]
    resume_step: int = 1
    diagnostic: dict | None = None
    specialist_outcome: dict | None = None

class Orchestrator:
    """Decomposes approved plans and runs scoped subtasks on consented model clients."""

    def __init__(self, llm: ChatClient, settings: Settings) -> None:
        self.llm = llm
        self.settings = settings
        self.agent_loop = AgentLoop(llm, settings)
        self.recovery = RecoveryManager()
        self.retry_policy = RetryPolicy()
        self._progress_lock = RLock()

    def model_catalog(self) -> ModelCapabilityCatalog:
        refresh = getattr(self.llm, "refresh_inventory", None)
        if callable(refresh):
            refresh()
        clients = list(getattr(self.llm, "clients", [self.llm]))
        return ModelCapabilityCatalog.from_clients(clients)

    def model_recommendations(
        self, subtasks: list[Subtask], *, catalog: ModelCapabilityCatalog | None = None
    ) -> list[dict]:
        """Return deterministic model assignments from the current capability catalog."""
        catalog = catalog or self.model_catalog()
        return [
            {"subtask_id": subtask.id, **catalog.recommend(
                objective=subtask.objective, role=getattr(subtask, "role", "general")
            ).as_dict()}
            for subtask in subtasks
        ]

    def should_decompose(
        self, plan: ExecutionPlan, project_root: Path, *, assessment=None,
        project_file_count: int | None = None,
        force: bool = False,
    ) -> bool:
        if force:
            return True
        manager = SubtaskManager(project_root)
        file_count = (
            project_file_count if project_file_count is not None
            else len(project_snapshot(project_root))
        )
        return bool(
            (assessment is not None and assessment.recommend_decomposition)
            or manager.should_decompose(plan.steps, file_count)
        )

    def decompose(
        self, plan: ExecutionPlan, project_root: Path, *,
        inventory: dict | None = None,
        require_approved_scope: bool = False,
    ) -> TaskBoard:
        manager = SubtaskManager(project_root)
        inventory = (
            inventory if inventory is not None
            else project_inventory(project_root, limit=120)
        )
        impact = plan.impact_analysis if isinstance(plan.impact_analysis, dict) else {}
        approved_paths = impact.get("planned_paths", [])
        if not isinstance(approved_paths, list):
            approved_paths = []
        approved_paths = [
            item for item in approved_paths
            if isinstance(item, str) and item.strip()
        ][:40]
        # Decomposition is a planning call too: keep its prompt proportional to
        # the approved scope instead of forwarding the entire workspace inventory.
        context = {
            "approved_plan": plan.as_dict(),
            "approved_scope": approved_paths,
            "project_files": approved_paths,
            "project_map": {"total_files": inventory.get("total_files", 0)},
            "constraints": {"max_subtasks": manager.max_subtasks, "max_depth": manager.max_depth},
        }
        messages = [
            {"role": "system", "content": DECOMPOSITION_PROMPT,
             "kardecagent_task_type": "planning"},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
        ]
        last_error = None
        for _ in range(3):
            try:
                response = self.llm.chat(messages)
            except Exception as exc:
                last_error = f"decomposition provider failed: {type(exc).__name__}: {exc}"
                break
            try:
                data = extract_json_payload(response.content)
                if not isinstance(data, dict):
                    raise OrchestrationError("decomposition must be a JSON object")
                board = manager.parse_decomposition(data)
                self._validate_plan_steps(data, plan)
                self._validate_approved_scope(
                    board, plan, required=require_approved_scope
                )
                return board
            except (OrchestrationError, ValueError) as exc:
                last_error = str(exc)
                messages += [
                    {"role": "assistant", "content": response.content},
                    {"role": "user", "content": "Invalid decomposition: " + last_error +
                     ". Return valid JSON only and remain inside the approved plan."},
                ]
        try:
            fallback = self.decompose_deterministically(plan, project_root)
        except OrchestrationError as fallback_error:
            raise OrchestrationError(
                (last_error or "could not create subtask decomposition")
                + "; deterministic fallback unavailable: " + str(fallback_error)
            ) from fallback_error
        return fallback

    def decompose_deterministically(
        self, plan: ExecutionPlan, project_root: Path
    ) -> TaskBoard:
        """Build a safe fallback only from paths explicitly approved in the plan."""
        manager = SubtaskManager(project_root)
        impact = plan.impact_analysis if isinstance(plan.impact_analysis, dict) else {}
        raw_paths = impact.get("planned_paths", [])
        if not isinstance(raw_paths, list):
            raise OrchestrationError("approved plan has no usable planned_paths")
        paths = []
        for raw in raw_paths:
            if not isinstance(raw, str) or not raw.strip():
                continue
            normalized = Path(raw).as_posix()
            parts = Path(normalized).parts
            if (
                normalized in {"", "."}
                or any("*" in part or "?" in part for part in parts)
            ):
                continue
            if normalized not in paths:
                paths.append(normalized)
        if not paths:
            raise OrchestrationError(
                "deterministic decomposition requires explicit approved impact_analysis.planned_paths; workspace inventory is not an authorization scope"
            )
        try:
            paths = manager._paths(paths)
        except Exception as exc:
            raise OrchestrationError("approved file scope is invalid: " + str(exc)) from exc

        board = TaskBoard()
        plan_steps = tuple(range(1, len(plan.steps) + 1))
        if len(paths) == 1:
            path = paths[0]
            phases = [
                (
                    "inspect",
                    "Inspecionar",
                    f"Inspecione somente {path}, identifique as mudanças exatas previstas no plano aprovado e registre evidências. Não altere arquivos nesta etapa.",
                ),
                (
                    "implement",
                    "Implementar",
                    f"Implemente em {path} somente as mudanças previstas no plano aprovado: {plan.summary}. Preserve todo conteúdo não relacionado e não amplie o escopo.",
                ),
                (
                    "verify",
                    "Verificar",
                    f"Leia novamente {path} e execute validações direcionadas para confirmar os critérios: {'; '.join(plan.completion_criteria)}. Corrija apenas problemas dentro de {path}.",
                ),
            ]
            previous_id = None
            for index, (suffix, label, step) in enumerate(phases, start=1):
                sid = f"fallback_{suffix}"
                board.add(Subtask(
                    id=sid,
                    title=f"{label}: {path}",
                    objective=f"{label} somente o arquivo aprovado {path}.",
                    scope=(path,),
                    dependencies=(previous_id,) if previous_id else (),
                    completion_criteria=tuple(plan.completion_criteria),
                    plan_steps=plan_steps,
                    execution_steps=(step,),
                    depth=0,
                ))
                previous_id = sid
        else:
            group_count = min(manager.max_subtasks, len(paths))
            group_size = (len(paths) + group_count - 1) // group_count
            groups = [paths[index:index + group_size] for index in range(0, len(paths), group_size)]
            for index, scope in enumerate(groups, start=1):
                board.add(Subtask(
                    id=f"fallback_files_{index}",
                    title=f"Implementação do grupo {index}",
                    objective=(
                        "Execute o plano aprovado somente nestes arquivos: "
                        + ", ".join(scope)
                    ),
                    scope=tuple(scope),
                    completion_criteria=tuple(plan.completion_criteria),
                    plan_steps=plan_steps,
                    depth=0,
                ))
        self._validate_scopes(board)
        return board

    @staticmethod
    def _validate_approved_scope(
        board: TaskBoard, plan: ExecutionPlan, *, required: bool = False
    ) -> None:
        impact = plan.impact_analysis if isinstance(plan.impact_analysis, dict) else {}
        approved_paths = impact.get("planned_paths", [])
        if not isinstance(approved_paths, list) or not approved_paths:
            if required:
                raise OrchestrationError(
                    "decomposition requires explicit approved impact_analysis.planned_paths"
                )
            return  # Legacy plans without impact metadata retain their existing scope flow.
        approved = []
        for raw in approved_paths:
            if isinstance(raw, str) and raw.strip():
                parts = tuple(part.casefold() for part in Path(raw.replace("\\", "/")).parts if part not in {"", ".", "/"})
                if parts:
                    approved.append(parts)
        for subtask in board.subtasks.values():
            for raw_scope in subtask.scope:
                scope = tuple(part.casefold() for part in Path(raw_scope.replace("\\", "/")).parts if part not in {"", ".", "/"})
                if not scope or not any(len(scope) >= len(path) and scope[:len(path)] == path for path in approved):
                    raise OrchestrationError(f"subtask {subtask.id} scope {raw_scope!r} is outside the approved file paths")
    @staticmethod
    def _validate_plan_steps(data: dict, plan: ExecutionPlan) -> None:
        known = set(range(1, len(plan.steps) + 1))
        for item in data["subtasks"]:
            steps = item.get("plan_steps")
            if not isinstance(steps, list) or not steps or any(
                isinstance(step, bool) or not isinstance(step, int) or step not in known
                for step in steps
            ):
                raise OrchestrationError(
                    f"subtask {item.get('id', '<unknown>')} must reference valid approved plan_steps"
                )

    @staticmethod
    def _validate_scopes(board: TaskBoard) -> None:
        for subtask in board.subtasks.values():
            if not subtask.scope:
                raise OrchestrationError(f"subtask {subtask.id} must declare a non-empty scope")

    def _subtask_plan(self, parent: ExecutionPlan, subtask: Subtask) -> ExecutionPlan:
        selected = [parent.steps[i - 1] for i in subtask.plan_steps]
        execution_steps = list(getattr(subtask, "execution_steps", ()) or selected)
        return ExecutionPlan(
            summary=f"{subtask.title}: {subtask.objective}",
            steps=execution_steps,
            validation=list(parent.validation),
            risks=list(parent.risks),
            completion_criteria=list(subtask.completion_criteria) or list(parent.completion_criteria),
            security_level=parent.security_level,
            security_requirements=list(parent.security_requirements),
        )

    @staticmethod
    def _scope_paths_conflict(left: Subtask, right: Subtask) -> bool:
        def normalized(scope: str) -> tuple[str, ...]:
            value = str(scope).replace("\\", "/").strip("/")
            if not value or value == ".":
                return ()
            return tuple(part.casefold() for part in PurePosixPath(value).parts if part not in {"", "."})

        for left_scope in left.scope:
            left_parts = normalized(left_scope)
            if not left_parts or any(
                part == ".." or "*" in part or "?" in part for part in left_parts
            ):
                return True
            for right_scope in right.scope:
                right_parts = normalized(right_scope)
                if not right_parts or any(
                    part == ".." or "*" in part or "?" in part for part in right_parts
                ):
                    return True
                common = min(len(left_parts), len(right_parts))
                if left_parts[:common] == right_parts[:common]:
                    return True
        return False

    def _parallel_batch(self, ready: list[Subtask], *, limit: int) -> list[Subtask]:
        if limit <= 1 or len(ready) <= 1:
            return ready[:1]
        batch: list[Subtask] = []
        for candidate in ready:
            if not candidate.scope:
                if not batch:
                    return [candidate]
                continue
            if any(
                self._scope_paths_conflict(candidate, selected)
                or bool(set(candidate.plan_steps) & set(selected.plan_steps))
                for selected in batch
            ):
                continue
            batch.append(candidate)
            if len(batch) >= limit:
                break
        return batch or ready[:1]

    def execute_sequentially(
        self,
        board: TaskBoard,
        executor: Callable[[Subtask], SubtaskExecutionResult],
        progress_callback: Callable[[TaskBoard], None] | None = None,
        parent_state=None,
        resume_subtask_id: str | None = None,
        resume_step: int = 1,
        skill_prompt_sections: list[str] | None = None,
        parallelism_limit: int | None = None,
        model_switch_approval_callback: Callable[[ModelSwitchRequest], bool] | None = None,
    ) -> TaskBoard:
        if parallelism_limit is not None and (
            type(parallelism_limit) is not int or parallelism_limit < 1
        ):
            raise OrchestrationError("parallelism_limit must be a positive integer")
        if type(resume_step) is not int or resume_step < 1:
            raise OrchestrationError("resume_step must be a positive integer")
        if resume_subtask_id is not None and resume_subtask_id not in board.subtasks:
            raise OrchestrationError(
                f"cannot resume unknown subtask {resume_subtask_id!r}"
            )
        configured_parallelism = self.settings.max_parallel_subtasks
        if type(configured_parallelism) is not int or configured_parallelism < 1:
            configured_parallelism = 1
        requested_parallelism = (
            parallelism_limit if parallelism_limit is not None else configured_parallelism
        )
        effective_parallelism = max(1, min(4, requested_parallelism))
        while not board.completed:
            ready = board.ready()
            if not ready:
                unfinished = [
                    task.id for task in board.subtasks.values()
                    if task.status in {SubtaskStatus.PENDING, SubtaskStatus.RUNNING}
                ]
                if unfinished:
                    self._mark_blocked(board)
                    raise OrchestrationError(
                        "no runnable subtasks remain; dependency graph may be blocked: " +
                        ", ".join(unfinished)
                    )
                break

            if resume_subtask_id is not None:
                resume_target = next(
                    (item for item in ready if item.id == resume_subtask_id),
                    None,
                )
                if resume_target is None:
                    target = board.get(resume_subtask_id)
                    raise OrchestrationError(
                        f"cannot resume subtask {resume_subtask_id!r}: "
                        f"status={target.status.value}; dependencies must be completed "
                        "and the subtask must be pending"
                    )
                batch = [resume_target]
            else:
                batch = self._parallel_batch(
                    ready, limit=effective_parallelism
                )

            for subtask in batch:
                board.mark_running(subtask.id)
                if parent_state is not None:
                    parent_state.record(
                        "subtask_started",
                        "Logical subtask execution started.",
                        subtask_id=subtask.id,
                        plan_steps=list(subtask.plan_steps),
                        parallel_batch=[item.id for item in batch],
                        board=board.as_dict(),
                    )
            if progress_callback is not None:
                progress_callback(board)

            def run_one(subtask: Subtask) -> SubtaskExecutionResult:
                try:
                    requested_step = (
                        resume_step if subtask.id == resume_subtask_id
                        else max(1, int(subtask.current_step))
                    )
                    raw_result = (
                        executor(subtask, requested_step)
                        if requested_step > 1
                        else executor(subtask)
                    )
                    if not isinstance(raw_result, SubtaskExecutionResult):
                        raise OrchestrationError(
                            "subtask executor must return SubtaskExecutionResult"
                        )
                    if raw_result.subtask_id != subtask.id:
                        raise OrchestrationError(
                            f"executor returned result for subtask {raw_result.subtask_id!r}; "
                            f"expected {subtask.id!r}"
                        )
                    if not isinstance(raw_result.status, str) or not raw_result.status.strip():
                        raise OrchestrationError("subtask result status must be non-empty text")
                    if not isinstance(raw_result.summary, str) or not raw_result.summary.strip():
                        raise OrchestrationError("subtask result summary must be non-empty text")
                    if not isinstance(raw_result.evidence, list) or any(
                        not isinstance(item, str) or not item.strip()
                        for item in raw_result.evidence
                    ):
                        raise OrchestrationError("subtask result evidence must be a list of non-empty strings")
                    if raw_result.status == "completed" and not raw_result.evidence:
                        raise OrchestrationError(
                            "completed subtask result requires at least one evidence item"
                        )
                    return raw_result
                except Exception as exc:
                    return SubtaskExecutionResult(
                        subtask.id, "failed",
                        f"Subtask executor contract failed: {type(exc).__name__}: {exc}", [],
                        diagnostic={
                            "category": "orchestration_contract",
                            "message": str(exc),
                            "exception": type(exc).__name__,
                        },
                    )

            if len(batch) == 1:
                results = [run_one(batch[0])]
            else:
                with ThreadPoolExecutor(
                    max_workers=len(batch), thread_name_prefix="kardecagent-subtask"
                ) as pool:
                    futures = [pool.submit(run_one, item) for item in batch]
                    results = [future.result() for future in futures]

            resume_subtask_id = None
            resume_step = 1
            failed = False
            for subtask, result in zip(batch, results):
                subtask.iterations += 1
                if result.status == "completed":
                    board.complete(subtask.id, result=result.summary, evidence=result.evidence)
                    if parent_state is not None:
                        parent_state.record(
                            "subtask_completed",
                            "Logical subtask completed.",
                            subtask_id=subtask.id,
                            plan_steps=list(subtask.plan_steps),
                            result=result.summary,
                            evidence=list(result.evidence),
                            resume_step=result.resume_step,
                            board=board.as_dict(),
                        )
                else:
                    failed = True
                    board.fail(subtask.id, result=result.summary)
                    if parent_state is not None:
                        parent_state.record(
                            "subtask_failed",
                            "Logical subtask failed.",
                            subtask_id=subtask.id,
                            plan_steps=list(subtask.plan_steps),
                            result=result.summary,
                            diagnostic=result.diagnostic,
                            resume_step=result.resume_step,
                            board=board.as_dict(),
                        )
                        route = SpecialistFailureRouter.recommend(
                            result.diagnostic, current_role=subtask.role
                        )
                        parent_state.record(
                            "specialist_failure_route_recommended",
                            "A specialist role was recommended for triage; no reassignment or model change was performed.",
                            subtask_id=subtask.id,
                            recommendation=route.as_dict(),
                        )
                        prior_retries = sum(
                            1 for event in parent_state.events
                            if event.event_type == "subtask_retry_started"
                            and event.data.get("subtask_id") == subtask.id
                        )
                        recovery_advice = AdaptiveIntelligenceEngine.recommend_after_failure(
                            failure_kind="tool_error",
                            attempts=1 + prior_retries,
                            same_hypothesis_repeated=prior_retries > 0,
                        )
                        parent_state.record(
                            "adaptive_recovery_recommendation",
                            "Adaptive execution evaluated a failed subtask; no automatic scope change was made.",
                            subtask_id=subtask.id,
                            action=recovery_advice.action,
                            reason=recovery_advice.reason,
                            requires_user_approval=recovery_advice.requires_user_approval,
                            automatic_action_taken=False,
                        )
            if failed:
                self._mark_blocked(board)
                if parent_state is not None:
                    for blocked in board.subtasks.values():
                        if blocked.status is SubtaskStatus.BLOCKED:
                            parent_state.record(
                                "subtask_blocked",
                                "Logical subtask blocked by a failed dependency.",
                                subtask_id=blocked.id,
                                board=board.as_dict(),
                            )
            if progress_callback is not None:
                progress_callback(board)
            if failed:
                break
        return board

    @staticmethod
    def _mark_blocked(board: TaskBoard) -> None:
        for task in board.subtasks.values():
            if task.status not in {SubtaskStatus.PENDING, SubtaskStatus.BLOCKED}:
                continue
            if any(board.get(dep).status in {SubtaskStatus.FAILED, SubtaskStatus.BLOCKED}
                   for dep in task.dependencies):
                task.status = SubtaskStatus.BLOCKED

    def execute_approved_plan(
        self, project_root: Path, parent_task: str, parent_plan: ExecutionPlan,
        board: TaskBoard,
        progress_callback: Callable[[TaskBoard], None] | None = None,
        parent_state=None,
        resume_subtask_id: str | None = None,
        resume_step: int = 1,
        skill_prompt_sections: list[str] | None = None,
        skill_catalog: SkillCatalog | None = None,
        skill_approval_callback: Callable[[tuple[str, ...]], bool] | None = None,
        model_switch_approval_callback: Callable[[ModelSwitchRequest], bool] | None = None,
        parallelism_limit: int | None = None,
        _decomposition_depth: int = 0,
        _decomposition_budget: list[int] | None = None,
        _max_decomposition_depth: int = 5,
    ) -> TaskBoard:
        """Execute approved subtasks with bounded adaptive scheduling and recursive fallback."""
        if type(_decomposition_depth) is not int or _decomposition_depth < 0:
            raise OrchestrationError("decomposition depth must be a non-negative integer")
        if type(_max_decomposition_depth) is not int or _max_decomposition_depth < 0:
            raise OrchestrationError("maximum decomposition depth must be a non-negative integer")
        if _decomposition_budget is None:
            saved_budget = board.execution_metadata.get("remaining_decomposition_budget", 32)
            if type(saved_budget) is not int or saved_budget < 0:
                raise OrchestrationError("persisted decomposition budget is invalid")
            _decomposition_budget = [saved_budget]
        saved_depth = board.execution_metadata.get("max_decomposition_depth")
        if saved_depth is not None:
            if type(saved_depth) is not int or saved_depth < 0:
                raise OrchestrationError("persisted maximum decomposition depth is invalid")
            _max_decomposition_depth = saved_depth
        # Each extra level adds context. A small local model that failed once
        # does not do better with five nested retries.
        if is_small_model(self.llm):
            _max_decomposition_depth = min(_max_decomposition_depth, 1)
        if (
            not isinstance(_decomposition_budget, list)
            or len(_decomposition_budget) != 1
            or type(_decomposition_budget[0]) is not int
            or _decomposition_budget[0] < 0
        ):
            raise OrchestrationError("decomposition budget must be a one-item non-negative integer list")
        board.execution_metadata.update({
            "depth": _decomposition_depth,
            "max_decomposition_depth": _max_decomposition_depth,
            "remaining_decomposition_budget": _decomposition_budget[0],
        })
        assessment = AdaptiveIntelligenceEngine().assess(
            parent_task,
            plan_steps=parent_plan.steps,
            project_file_count=len(project_snapshot(project_root, limit=500)),
            requested_parallelism=max(1, min(4, self.settings.max_parallel_subtasks)),
        )
        selected_parallelism = min(
            assessment.recommended_parallelism,
            max(1, min(4, int(parallelism_limit or assessment.recommended_parallelism))),
        )
        if parent_state is not None:
            parent_state.record(
                "adaptive_execution_assessed",
                "Adaptive execution policy assessed the approved task before scheduling subtasks.",
                assessment=assessment.as_dict(),
                effective_parallelism=selected_parallelism,
                configured_parallelism=max(1, min(4, self.settings.max_parallel_subtasks)),
            )

        model_catalog = self.model_catalog()
        model_recommendations = self.model_recommendations(
            list(board.subtasks.values()), catalog=model_catalog
        )
        if parent_state is not None:
            parent_state.record(
                "multi_model_recommendations",
                "Model capabilities were evaluated for each subtask; specialist execution is gated by explicit approval.",
                recommendations=model_recommendations,
                model_inventory=model_catalog.inventory(),
                execution_model=str(getattr(self.llm, "model", "unknown")),
                automatic_switch=False,
                approval_required_for_switch=True,
            )

        model_clients = list(getattr(self.llm, "clients", [self.llm]))
        primary_model = str(getattr(self.llm, "model", "unknown"))
        clients_by_name: dict[str, object] = {}
        for client in model_clients:
            clients_by_name.setdefault(
                str(getattr(client, "model", "unknown")), client
            )
        approved_subtask_clients: dict[str, object] = {}
        refusal_events = {
            "model_switch_rejected",
            "model_switch_approval_required",
            "model_switch_refusal_persisted",
            "subtask_model_switch_rejected",
            "subtask_model_approval_required",
            "subtask_model_switch_refusal_persisted",
        }
        model_switch_declined = bool(
            board.execution_metadata.get("model_switch_declined", False)
            or (
                parent_state is not None
                and any(event.event_type in refusal_events for event in parent_state.events)
            )
        )
        board.execution_metadata["model_switch_declined"] = model_switch_declined
        for recommendation in model_recommendations:
            subtask_id = recommendation["subtask_id"]
            target_model = str(recommendation.get("model", primary_model))
            reason = str(recommendation.get("reason", "Model capability recommendation."))
            saved_child = board.child_boards.get(subtask_id)
            saved_model = (
                saved_child.execution_metadata.get("selected_model")
                if saved_child is not None else None
            )
            if isinstance(saved_model, str) and saved_model.strip():
                if saved_model == primary_model:
                    approved_subtask_clients[subtask_id] = self.llm
                elif saved_model in clients_by_name:
                    selected_client = clients_by_name[saved_model]
                    alternatives = [client for client in model_clients if client is not selected_client]
                    restored_client = EscalatingLLMClient(selected_client, alternatives)
                    restored_client.set_approval_callback(model_switch_approval_callback)
                    approved_subtask_clients[subtask_id] = restored_client
                else:
                    raise OrchestrationError(
                        f"persisted approved model {saved_model!r} for subtask "
                        f"{subtask_id!r} is unavailable; refusing to silently change models"
                    )
                continue
            if target_model == primary_model or target_model not in clients_by_name:
                approved_subtask_clients[subtask_id] = self.llm
                continue
            if model_switch_declined:
                approved_subtask_clients[subtask_id] = self.llm
                if parent_state is not None:
                    parent_state.record(
                        "subtask_model_switch_refusal_persisted",
                        "A previous model-switch refusal remains in force for the whole task; this subtask stays on the current model.",
                        subtask_id=subtask_id,
                        current_model=primary_model,
                        recommended_model=target_model,
                        selected_model=primary_model,
                        approved=False,
                        model_switch_performed=False,
                    )
                continue
            request = ModelSwitchRequest(
                current_model=primary_model,
                target_model=target_model,
                reason=reason,
                trigger="subtask_assignment",
            )
            if model_switch_approval_callback is None:
                model_switch_declined = True
                board.execution_metadata["model_switch_declined"] = True
                approved_subtask_clients[subtask_id] = self.llm
                clearer = getattr(self.llm, "clear_approval_callback", None)
                if callable(clearer):
                    clearer()
                else:
                    setter = getattr(self.llm, "set_approval_callback", None)
                    if callable(setter):
                        setter(None)
                if parent_state is not None:
                    parent_state.record(
                        "subtask_model_approval_required",
                        "A specialist model was recommended but remains unused without explicit user approval.",
                        subtask_id=subtask_id,
                        request=request.format_for_review(),
                        recommended_model=target_model,
                        selected_model=primary_model,
                        approved=False,
                    )
                continue
            try:
                approved = bool(model_switch_approval_callback(request))
            except Exception as exc:
                approved = False
                approval_error = f"{type(exc).__name__}: {exc}"
            else:
                approval_error = None
            if approved:
                selected_client = clients_by_name[target_model]
                alternatives = [client for client in model_clients if client is not selected_client]
                selected_llm = EscalatingLLMClient(selected_client, alternatives)
                selected_llm.set_approval_callback(model_switch_approval_callback)
                approved_subtask_clients[subtask_id] = selected_llm
            else:
                model_switch_declined = True
                board.execution_metadata["model_switch_declined"] = True
                approved_subtask_clients[subtask_id] = self.llm
                setter = getattr(self.llm, "set_approval_callback", None)
                if callable(setter):
                    setter(None)
            if parent_state is not None:
                parent_state.record(
                    "subtask_model_selected" if approved else "subtask_model_switch_rejected",
                    "Explicit approval selected a specialist model." if approved
                    else "Specialist model was not approved; the configured primary model remains selected.",
                    subtask_id=subtask_id,
                    current_model=primary_model,
                    recommended_model=target_model,
                    selected_model=target_model if approved else primary_model,
                    approved=approved,
                    reason=reason,
                    approval_error=approval_error,
                )

        subtask_skill_sections: dict[str, list[str]] = {}
        if skill_catalog is not None:
            skill_selector = SkillOrchestrator(skill_catalog)
            for candidate in board.subtasks.values():
                try:
                    preparation = skill_selector.prepare(
                        candidate.objective,
                        approval_callback=skill_approval_callback,
                    )
                except SkillError as exc:
                    if parent_state is not None:
                        parent_state.record(
                            "subtask_skills_unavailable",
                            "Subtask Skill selection was unavailable; execution continues without additional Skills.",
                            subtask_id=candidate.id,
                            error=str(exc),
                        )
                    continue
                if parent_state is not None and preparation.candidate_ids:
                    parent_state.record(
                        "subtask_skills_selected",
                        "Skills were ranked specifically for this subtask.",
                        subtask_id=candidate.id,
                        selection=preparation.as_dict(),
                    )
                    if preparation.approval_status == "approval_required":
                        parent_state.record(
                            "subtask_skill_approval_required",
                            "Subtask Skills remain unloaded because explicit approval was not supplied.",
                            subtask_id=candidate.id,
                            skill_ids=list(preparation.candidate_ids),
                        )
                    elif preparation.approval_status == "rejected":
                        parent_state.record(
                            "subtask_skill_approval_rejected",
                            "User declined the Skills selected for this subtask.",
                            subtask_id=candidate.id,
                            skill_ids=list(preparation.candidate_ids),
                        )
                    elif preparation.approval_status == "approved":
                        parent_state.record(
                            "subtask_skills_loaded",
                            "Explicitly approved subtask Skills were loaded as untrusted reference instructions.",
                            subtask_id=candidate.id,
                            skill_ids=list(preparation.loaded_ids),
                        )
                subtask_skill_sections[candidate.id] = list(preparation.prompt_sections)

        def execute(subtask: Subtask, requested_resume_step: int = 1) -> SubtaskExecutionResult:
            # If this subtask already owns a persisted child board, resume that
            # exact descendant tree instead of replaying the parent operation.
            saved_child_board = board.child_boards.get(subtask.id)
            if saved_child_board is not None:
                selected_llm = approved_subtask_clients.get(subtask.id, self.llm)
                recursive_orchestrator = (
                    self if selected_llm is self.llm
                    else Orchestrator(selected_llm, self.settings)
                )
                saved_depth = saved_child_board.execution_metadata.get(
                    "depth", subtask.depth + 1
                )
                saved_budget = saved_child_board.execution_metadata.get(
                    "remaining_decomposition_budget",
                    board.execution_metadata.get("remaining_decomposition_budget", 32),
                )
                if type(saved_depth) is not int or saved_depth < 1:
                    raise OrchestrationError("persisted nested task depth is invalid")
                if type(saved_budget) is not int or saved_budget < 0:
                    raise OrchestrationError("persisted nested task budget is invalid")

                def persist_resumed_child(current_child_board: TaskBoard) -> None:
                    board.execution_metadata["remaining_decomposition_budget"] = (
                        _decomposition_budget[0]
                    )
                    if progress_callback is not None:
                        progress_callback(board)

                resumed_child = recursive_orchestrator.execute_approved_plan(
                    project_root,
                    parent_task,
                    parent_plan,
                    saved_child_board,
                    progress_callback=persist_resumed_child,
                    parent_state=parent_state,
                    skill_prompt_sections=skill_prompt_sections,
                    skill_catalog=skill_catalog,
                    skill_approval_callback=skill_approval_callback,
                    model_switch_approval_callback=None,
                    parallelism_limit=1,
                    _decomposition_depth=saved_depth,
                    _decomposition_budget=_decomposition_budget,
                    _max_decomposition_depth=_max_decomposition_depth,
                )
                evidence = [
                    f"{child.id}: {child.result or child.title}"
                    for child in resumed_child.subtasks.values()
                    if child.status is SubtaskStatus.COMPLETED
                ]
                if resumed_child.completed:
                    return SubtaskExecutionResult(
                        subtask.id, "completed",
                        "Nested subtasks resumed from their persisted cursors and completed.",
                        evidence or ["Persisted nested task tree completed."],
                    )
                return SubtaskExecutionResult(
                    subtask.id, "failed",
                    "Nested subtasks were resumed but did not all complete.",
                    evidence or ["Nested task tree remains incomplete."],
                )
            if not subtask.scope:
                message = "Implementation subtasks require an explicit scope."
                diagnostic = diagnose_failure([], "failed", fallback_message=message).as_dict()
                return SubtaskExecutionResult(
                    subtask.id, "failed", message, [], diagnostic=diagnostic
                )
            handoff = SpecialistHandoff.build(parent_task, parent_plan, subtask, board)
            if parent_state is not None:
                with self._progress_lock:
                    parent_state.record(
                        "specialist_handoff_created",
                        "Typed specialist handoff created within the approved plan and declared scope.",
                        handoff=handoff.as_dict(),
                    )
            subplan = self._subtask_plan(parent_plan, subtask)
            from .state import TaskState
            state = TaskState(
                task=f"{parent_task} :: {subtask.title}",
                project_root=str(project_root.resolve()),
            )
            state.transition(TaskStatus.RUNNING, reason="Subtask execution initialized.")
            combined_skill_sections = list(dict.fromkeys(
                list(skill_prompt_sections or []) + subtask_skill_sections.get(subtask.id, [])
            ))
            propagated_model_events = 0

            def persist_subtask_progress(current_state, current_plan):
                nonlocal propagated_model_events
                if parent_state is not None:
                    with self._progress_lock:
                        subtask.current_step = max(1, int(current_state.active_plan_step))
                        for event in current_state.events[propagated_model_events:]:
                            if event.event_type in {
                                "model_switch_approved", "model_switch_rejected",
                                "model_escalated", "model_escalation_unavailable",
                            }:
                                parent_state.record(
                                    "subtask_" + event.event_type,
                                    event.message,
                                    **{**event.data, "subtask_id": subtask.id},
                                )
                            elif event.event_type in {
                                "model_request_started", "model_response_received",
                                "model_request_failed", "tool_started", "tool_result",
                                "tool_error", "file_change", "integrity_change",
                                "plan_step_completed", "verification", "verification_failed",
                            }:
                                parent_state.record(
                                    event.event_type,
                                    event.message,
                                    **{**event.data, "subtask_id": subtask.id},
                                )
                        propagated_model_events = len(current_state.events)
                        parent_state.record(
                            "subtask_progress",
                            "Logical subtask execution cursor persisted.",
                            subtask_id=subtask.id,
                            plan_step=current_state.active_plan_step,
                            parent_plan_step=(
                                subtask.plan_steps[current_state.active_plan_step - 1]
                                if 1 <= current_state.active_plan_step <= len(subtask.plan_steps)
                                else subtask.plan_steps[-1]
                            ),
                            status=current_state.status.value,
                            board=board.as_dict(),
                        )
                        if progress_callback is not None:
                            progress_callback(board)

            selected_llm = approved_subtask_clients.get(subtask.id, self.llm)
            subtask_loop = (
                self.agent_loop if selected_llm is self.llm
                else AgentLoop(selected_llm, self.settings)
            )
            result_state = subtask_loop.execute_approved_plan(
                project_root,
                f"{parent_task} :: {subtask.objective}",
                subplan,
                state,
                context={
                    "parent_task": parent_task,
                    "parent_plan": parent_plan.as_dict(),
                    "subtask": subtask.as_dict(),
                    "specialist_role": subtask.role,
                    "specialist_handoff": handoff.as_dict(),
                    "skill_prompt_sections": combined_skill_sections,
                },
                allowed_scope=subtask.scope,
                max_iterations=self.settings.max_iterations,
                allow_plan_changes=False,
                persistence_callback=persist_subtask_progress,
                resume_step=max(1, requested_resume_step),
            )
            persist_subtask_progress(result_state, subplan)
            if result_state.status.value != "completed":
                failure_status = result_state.status.value
                failure = diagnose_failure(
                    result_state.events,
                    failure_status,
                    fallback_message=f"Subtask stopped with status {failure_status}.",
                )
                recovery = self.recovery.recover(
                    project_root,
                    result_state,
                    subtask_id=subtask.id,
                )
                result_state.record(
                    "subtask_recovery",
                    "Recovery attempted after subtask failure.",
                    recovered=recovery.recovered,
                    rolled_back_files=list(recovery.rolled_back_files),
                    conflict_paths=list(recovery.conflict_paths),
                )
                retry_history = parent_state.events if parent_state is not None else result_state.events
                retry_event = "subtask_retry_started" if parent_state is not None else "subtask_resume_retry_started"
                decision = self.retry_policy.decide(
                    events=retry_history,
                    retry_event=retry_event,
                    status=failure_status,
                    diagnostic=failure,
                    recovery=recovery,
                    base_iteration_limit=self.settings.max_iterations,
                    max_retries=self.settings.max_retries,
                    subtask_id=subtask.id if parent_state is not None else None,
                    execution_events=result_state.events,
                )
                result_state.record(
                    "subtask_retry_decision",
                    "Bounded retry policy evaluated the recovered subtask.",
                    allowed=decision.allowed,
                    reason=decision.reason,
                    attempt=decision.attempt,
                    iteration_limit=decision.iteration_limit,
                    failure_category=failure.category.value,
                )
                if parent_state is not None:
                    parent_state.record(
                        "subtask_retry_decision",
                        "Bounded retry policy evaluated the logical subtask.",
                        subtask_id=subtask.id,
                        allowed=decision.allowed,
                        reason=decision.reason,
                        attempt=decision.attempt,
                        iteration_limit=decision.iteration_limit,
                        failure_category=failure.category.value,
                    )
                if decision.allowed:
                    # Recovery must finish before the approved plan can resume.
                    if result_state.status in {
                        TaskStatus.FAILED,
                        TaskStatus.MAX_ITERATIONS,
                        TaskStatus.RECOVERING,
                    }:
                        result_state.transition(
                            TaskStatus.RESUMING,
                            reason="Preparing the recovered subtask for retry.",
                            resume_step=recovery.resume_step,
                        )
                    result_state.record(
                        "subtask_resume_retry_started",
                        "Retrying the approved subtask plan from the last consistent step.",
                        resume_step=recovery.resume_step,
                        attempt=decision.attempt,
                        iteration_limit=decision.iteration_limit,
                    )
                    if parent_state is not None:
                        parent_state.record(
                            "subtask_retry_started",
                            "Logical subtask retry started from the last consistent plan step.",
                            subtask_id=subtask.id,
                            resume_step=recovery.resume_step,
                            attempt=decision.attempt,
                            iteration_limit=decision.iteration_limit,
                            parent_plan_step=(
                                subtask.plan_steps[recovery.resume_step - 1]
                                if 1 <= recovery.resume_step <= len(subtask.plan_steps)
                                else subtask.plan_steps[-1]
                            ),
                            board=board.as_dict(),
                        )
                        if progress_callback is not None:
                            progress_callback(board)
                    result_state = subtask_loop.execute_approved_plan(
                        project_root,
                        f"{parent_task} :: {subtask.objective}",
                        subplan,
                        result_state,
                        context={
                            "parent_task": parent_task,
                            "parent_plan": parent_plan.as_dict(),
                            "subtask": subtask.as_dict(),
                            "specialist_role": subtask.role,
                            "skill_prompt_sections": combined_skill_sections,
                        },
                        allowed_scope=subtask.scope,
                        max_iterations=decision.iteration_limit,
                        allow_plan_changes=False,
                        persistence_callback=persist_subtask_progress,
                        resume_step=recovery.resume_step,
                    )
                    persist_subtask_progress(result_state, subplan)
                    summary = (
                        "Subtask retry completed and verified."
                        if result_state.status is TaskStatus.COMPLETED
                        else f"Subtask retry stopped with status {result_state.status.value}."
                    )
                else:
                    if result_state.status is TaskStatus.RESUMING:
                        result_state.transition(
                            TaskStatus.FAILED,
                            reason="Automatic retry was denied: " + decision.reason,
                        )
                    summary = (
                        f"Subtask stopped with status {result_state.status.value}; "
                        f"retry not performed: {decision.reason}."
                    )
            else:
                summary = "Subtask completed with evidence; final project verification is deferred to the parent plan."
            recursive_completed = False
            recursive_evidence: list[str] = []
            if result_state.status is not TaskStatus.COMPLETED:
                final_failure = diagnose_failure(
                    result_state.events,
                    result_state.status.value,
                    fallback_message=f"Subtask stopped with status {result_state.status.value}.",
                )
                splittable_failures = {
                    "model_context_exhausted",
                    "model_output_truncated",
                    "iteration_limit",
                    "model_protocol",
                    "tool_protocol",
                    "model_empty_response",
                }
                # A declined capability escalation must not turn into task abandonment.
                # Non-transient provider/capability failures are also eligible for bounded
                # decomposition, but transient outages remain on the provider recovery path.
                decomposable_failure = (
                    final_failure.category.value in splittable_failures
                    or (
                        model_switch_declined
                        and final_failure.category.value == "model_provider"
                        and not final_failure.retryable
                    )
                )
                if (
                    decomposable_failure
                    and _decomposition_depth < _max_decomposition_depth
                    and _decomposition_budget[0] >= 2
                ):
                    # Split the approved objective, never its scope or permissions.
                    # Multi-step plans are divided into balanced contiguous chunks.
                    # A single oversized step becomes inspect / smallest-change / verify.
                    if len(subplan.steps) > 1:
                        midpoint = max(1, len(subplan.steps) // 2)
                        chunks = [subplan.steps[:midpoint], subplan.steps[midpoint:]]
                        phases = [
                            ("slice_a", "Parte 1", chunks[0]),
                            ("slice_b", "Parte 2", chunks[1]),
                        ]
                    else:
                        phases = [
                            (
                                "inspect",
                                "Inspecionar e isolar",
                                ["Inspecione o escopo autorizado e identifique a próxima menor unidade segura do objetivo aprovado. Não modifique arquivos nesta etapa."],
                            ),
                            (
                                "implement",
                                "Executar a menor alteração",
                                ["Implemente somente uma unidade mínima do objetivo aprovado dentro do escopo autorizado. Pare após essa unidade e não amplie o escopo."],
                            ),
                            (
                                "verify",
                                "Verificar a alteração",
                                ["Leia novamente o resultado da última unidade e execute a verificação mais específica possível. Corrija apenas problemas dentro do mesmo escopo autorizado."],
                            ),
                        ]
                    child_board = TaskBoard()
                    child_ids: list[str] = []
                    for index, (suffix, label, steps) in enumerate(phases, start=1):
                        if not steps:
                            continue
                        digest = hashlib.sha256(
                            f"{subtask.id}:{_decomposition_depth + 1}:{suffix}".encode("utf-8")
                        ).hexdigest()[:6]
                        child_id = f"r{_decomposition_depth + 1}_{index}_{digest}"
                        child_ids.append(child_id)
                        child_board.add(Subtask(
                            id=child_id,
                            title=f"{label} — nível {_decomposition_depth + 1}",
                            objective=(
                                f"{label} uma parte pequena do objetivo aprovado. "
                                "Esta é uma divisão interna; mantenha exatamente "
                                "o escopo e os critérios já aprovados."
                            ),
                            role=subtask.role,
                            scope=tuple(subtask.scope),
                            dependencies=(child_ids[-2],) if len(child_ids) > 1 else (),
                            completion_criteria=tuple(subtask.completion_criteria),
                            plan_steps=tuple(subtask.plan_steps),
                            execution_steps=tuple(steps),
                            parent_id=subtask.id,
                            depth=_decomposition_depth + 1,
                        ))
                    if len(child_board.subtasks) >= 2:
                        _decomposition_budget[0] -= len(child_board.subtasks)
                        child_board.execution_metadata.update({
                            "depth": _decomposition_depth + 1,
                            "max_decomposition_depth": _max_decomposition_depth,
                            "remaining_decomposition_budget": _decomposition_budget[0],
                            "selected_model": str(getattr(selected_llm, "model", primary_model)),
                            "model_switch_performed": (
                                str(getattr(selected_llm, "model", primary_model)) != primary_model
                            ),
                            "model_switch_declined": model_switch_declined,
                        })
                        board.execution_metadata.update({
                            "remaining_decomposition_budget": _decomposition_budget[0],
                            "max_decomposition_depth": _max_decomposition_depth,
                            "model_switch_declined": model_switch_declined,
                        })
                        board.attach_child_board(subtask.id, child_board)
                        if parent_state is not None:
                            parent_state.record(
                                "subtask_recursive_decomposition_started",
                                "A subtask exceeded the current model's execution budget; it was recursively divided without changing model, approved scope, or permissions.",
                                subtask_id=subtask.id,
                                depth=_decomposition_depth + 1,
                                max_depth=_max_decomposition_depth,
                                remaining_decomposition_budget=_decomposition_budget[0],
                                failure_category=final_failure.category.value,
                                failure_message=final_failure.message,
                                model=str(getattr(selected_llm, "model", primary_model)),
                                model_switch_performed=False,
                                child_board=child_board.as_dict(),
                                # The journal must contain the complete parent snapshot
                                # before the first nested child starts, closing the crash window.
                                board=board.as_dict(),
                            )
                        def persist_recursive_progress(current_child_board: TaskBoard) -> None:
                            current_child_board.execution_metadata[
                                "remaining_decomposition_budget"
                            ] = _decomposition_budget[0]
                            board.execution_metadata[
                                "remaining_decomposition_budget"
                            ] = _decomposition_budget[0]
                            board.child_boards[subtask.id] = current_child_board
                            if parent_state is not None:
                                with self._progress_lock:
                                    parent_state.record(
                                        "subtask_recursive_progress",
                                        "Nested child task progress was journaled without replacing the parent task board.",
                                        subtask_id=subtask.id,
                                        depth=_decomposition_depth + 1,
                                        child_board=current_child_board.as_dict(),
                                        model_switch_performed=False,
                                        board=board.as_dict(),
                                    )
                            # Persist the containing board, never overwrite it with a child board.
                            if progress_callback is not None:
                                progress_callback(board)

                        try:
                            recursive_orchestrator = (
                                self if selected_llm is self.llm
                                else Orchestrator(selected_llm, self.settings)
                            )
                            child_result = recursive_orchestrator.execute_approved_plan(
                                project_root,
                                parent_task,
                                parent_plan,
                                child_board,
                                progress_callback=persist_recursive_progress,
                                parent_state=parent_state,
                                skill_prompt_sections=combined_skill_sections,
                                skill_catalog=skill_catalog,
                                skill_approval_callback=skill_approval_callback,
                                # A declined switch stays declined for every descendant.
                                model_switch_approval_callback=None,
                                parallelism_limit=1,
                                _decomposition_depth=_decomposition_depth + 1,
                                _decomposition_budget=_decomposition_budget,
                                _max_decomposition_depth=_max_decomposition_depth,
                            )
                            recursive_completed = child_result.completed
                            if recursive_completed:
                                recursive_evidence = [
                                    f"{child.id}: {child.result or child.title}"
                                    for child in child_result.subtasks.values()
                                ]
                            if parent_state is not None:
                                parent_state.record(
                                    "subtask_recursive_decomposition_finished",
                                    "Recursive child tasks completed." if recursive_completed
                                    else "Recursive child tasks did not all complete; the parent subtask remains failed.",
                                    subtask_id=subtask.id,
                                    depth=_decomposition_depth + 1,
                                    completed=recursive_completed,
                                    child_board=child_result.as_dict(),
                                    model_switch_performed=False,
                                )
                        except Exception as exc:
                            if parent_state is not None:
                                parent_state.record(
                                    "subtask_recursive_decomposition_failed",
                                    "Recursive decomposition failed safely; the original subtask remains incomplete.",
                                    subtask_id=subtask.id,
                                    depth=_decomposition_depth + 1,
                                    error=f"{type(exc).__name__}: {exc}",
                                    model_switch_performed=False,
                                )

            evidence = [
                event.data.get("result") or event.message
                for event in result_state.events
                if event.event_type in {
                    "completed", "verification", "plan_step_completed",
                    "recovery_started", "recovery_completed", "recovery_failed",
                    "subtask_recovery",
                }
            ]
            evidence.extend(recursive_evidence)
            diagnostic = None
            if result_state.status is not TaskStatus.COMPLETED and not recursive_completed:
                diagnostic = diagnose_failure(
                    result_state.events,
                    result_state.status.value,
                    fallback_message=summary,
                ).as_dict()
                summary = summary + " Diagnostic: " + diagnostic["message"]
            final_status = "completed" if recursive_completed else result_state.status.value
            if recursive_completed:
                summary = "Subtask completed through recursively decomposed child tasks; all child evidence was collected."
            outcome = SpecialistOutcome.validate(
                handoff, subtask_id=subtask.id, status=final_status,
                summary=summary, evidence=evidence[-10:],
            )
            if parent_state is not None:
                with self._progress_lock:
                    parent_state.record(
                        "specialist_handoff_returned",
                        "Specialist returned a typed outcome for coordinator reconciliation.",
                        outcome=outcome.as_dict(),
                    )
            return SubtaskExecutionResult(
                subtask.id, final_status, summary, evidence[-10:],
                resume_step=result_state.active_plan_step,
                diagnostic=diagnostic,
                specialist_outcome=outcome.as_dict(),
            )

        return self.execute_sequentially(
            board,
            execute,
            progress_callback=progress_callback,
            parent_state=parent_state,
            resume_subtask_id=resume_subtask_id,
            resume_step=max(1, resume_step),
            parallelism_limit=selected_parallelism,
        )
