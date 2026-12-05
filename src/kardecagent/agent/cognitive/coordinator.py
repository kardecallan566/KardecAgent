"""Decision-to-dispatch bridge for the persistent cognitive brain."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from kardecagent.llm.hardware import HardwareSnapshot
from kardecagent.llm.model_lifecycle import ModelResidencyResult, OllamaModelLifecycleManager
from ..specialist_handoff import SpecialistHandoff, SpecialistOutcome
from .brain_runtime import BrainAction, BrainContext, BrainDecision, CognitiveBrainRuntime
from .contracts import ModelProfile, ResourceBudget, SpecialistProfile
from .specialist_dispatcher import SpecialistDispatcher, SpecialistDispatchResult


@dataclass(frozen=True, slots=True)
class CognitiveCoordinationResult:
    status: str
    decision: BrainDecision | None
    dispatch: SpecialistDispatchResult | None
    brain_residency: ModelResidencyResult
    reason: str | None = None


class CognitiveCoordinator:
    """Keep the small brain resident and route its delegate decision to one specialist."""

    def __init__(
        self,
        *,
        brain: CognitiveBrainRuntime,
        lifecycle: OllamaModelLifecycleManager,
        dispatcher: SpecialistDispatcher,
    ) -> None:
        if not isinstance(brain, CognitiveBrainRuntime):
            raise TypeError("brain must be a CognitiveBrainRuntime")
        if not isinstance(lifecycle, OllamaModelLifecycleManager):
            raise TypeError("lifecycle must be an OllamaModelLifecycleManager")
        if not isinstance(dispatcher, SpecialistDispatcher):
            raise TypeError("dispatcher must be a SpecialistDispatcher")
        self._brain = brain
        self._lifecycle = lifecycle
        self._dispatcher = dispatcher

    def coordinate(
        self,
        context: BrainContext,
        *,
        handoff: SpecialistHandoff | None = None,
        specialists: Iterable[SpecialistProfile] = (),
        model_profiles: Iterable[ModelProfile] = (),
        hardware_provider: Callable[[], HardwareSnapshot] | None = None,
        budget: ResourceBudget | None = None,
        execute_existing: Callable[[SpecialistHandoff, object], SpecialistOutcome] | None = None,
        approval_granted: bool = False,
        required_capabilities: Iterable[str] = (),
        required_model_capabilities: Iterable[str] = (),
        minimum_context_tokens: int | None = None,
    ) -> CognitiveCoordinationResult:
        """Return a brain decision or dispatch exactly the specialist it selected.

        Non-delegation decisions are returned to the caller; this class never
        executes tools or changes task state for execute/decompose/recover actions.
        """
        residency = self._lifecycle.retain_brain()
        if not residency.success:
            return CognitiveCoordinationResult(
                "brain_unavailable", None, None, residency, "persistent_brain_unavailable"
            )

        decision = self._brain.decide(context)
        if decision.action is not BrainAction.DELEGATE:
            return CognitiveCoordinationResult(
                "decision_ready", decision, None, residency, None
            )
        if handoff is None:
            return CognitiveCoordinationResult(
                "handoff_required", decision, None, residency, "delegate_decision_requires_handoff"
            )
        if hardware_provider is None or budget is None or execute_existing is None:
            return CognitiveCoordinationResult(
                "dispatch_configuration_missing", decision, None, residency,
                "delegate_decision_requires_admission_and_existing_executor",
            )

        result = self._dispatcher.dispatch(
            handoff,
            specialists=specialists,
            model_profiles=model_profiles,
            hardware_provider=hardware_provider,
            budget=budget,
            execute_existing=execute_existing,
            approval_granted=approval_granted,
            requested_specialist_id=decision.specialist_id,
            required_capabilities=required_capabilities,
            required_model_capabilities=required_model_capabilities,
            minimum_context_tokens=minimum_context_tokens,
        )
        return CognitiveCoordinationResult(
            (
                "dispatched" if result.status == "reported"
                else "dispatched_cleanup_warning" if result.status == "reported_cleanup_warning"
                else "fallback"
            ),
            decision,
            result,
            residency,
            result.reason,
        )
