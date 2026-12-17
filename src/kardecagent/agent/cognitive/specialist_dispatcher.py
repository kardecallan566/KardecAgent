"""Serial coordinator for KIP specialist dispatch through the existing executor.

This layer owns orchestration only. The supplied execute_existing callback must
adapt the handoff to the existing AgentLoop/AgentExecutor approved-plan path.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from kardecagent.llm.hardware import HardwareSnapshot
from .admission_lease import (
    AdmissionLeaseResult,
    SpecialistAdmissionLeaseCoordinator,
)
from .contracts import ModelProfile, ResourceBudget
from .kip_adapter import KIPSpecialistAdapter
from .resource_admission import SpecialistSelection
from kardecagent.llm.model_lifecycle import ModelResidencyResult, OllamaModelLifecycleManager
from ..specialist_handoff import SpecialistHandoff, SpecialistOutcome
from .contracts import SpecialistProfile


@dataclass(frozen=True, slots=True)
class SpecialistDispatchResult:
    status: str
    reason: str | None
    selection: SpecialistSelection | None
    dispatch_message: object | None
    report_message: object | None
    outcome: SpecialistOutcome | None
    residency: tuple[ModelResidencyResult, ...] = ()
    lease_released: bool = False

    @property
    def should_decompose(self) -> bool:
        return self.status == "fallback"


class SpecialistDispatcher:
    """Admit, load, hand off, report, unload and release one specialist at a time."""

    def __init__(
        self,
        *,
        lease_coordinator: SpecialistAdmissionLeaseCoordinator,
        lifecycle: OllamaModelLifecycleManager,
        kip: type[KIPSpecialistAdapter] = KIPSpecialistAdapter,
    ) -> None:
        if not isinstance(lease_coordinator, SpecialistAdmissionLeaseCoordinator):
            raise TypeError("lease_coordinator must be a SpecialistAdmissionLeaseCoordinator")
        if not isinstance(lifecycle, OllamaModelLifecycleManager):
            raise TypeError("lifecycle must be an OllamaModelLifecycleManager")
        self._leases = lease_coordinator
        self._lifecycle = lifecycle
        self._kip = kip

    def dispatch(
        self,
        handoff: SpecialistHandoff,
        *,
        specialists: Iterable[SpecialistProfile],
        model_profiles: Iterable[ModelProfile],
        hardware_provider: Callable[[], HardwareSnapshot],
        budget: ResourceBudget,
        execute_existing: Callable[[SpecialistHandoff, object], SpecialistOutcome],
        approval_granted: bool = False,
        requested_specialist_id: str | None = None,
        required_capabilities: Iterable[str] = (),
        required_model_capabilities: Iterable[str] = (),
        minimum_context_tokens: int | None = None,
    ) -> SpecialistDispatchResult:
        if not isinstance(handoff, SpecialistHandoff):
            raise TypeError("handoff must be a SpecialistHandoff")
        if not callable(execute_existing):
            raise TypeError("execute_existing must call the existing approved-plan executor")
        specialist_snapshot = tuple(specialists)
        model_snapshot = tuple(model_profiles)
        dispatch_message = self._kip.dispatch(handoff)
        acquired: AdmissionLeaseResult = self._leases.acquire(
            specialist_snapshot,
            hardware_provider=hardware_provider,
            budget=budget,
            model_profiles=model_snapshot,
            specialist_id=requested_specialist_id,
            required_role=handoff.role,
            required_capabilities=required_capabilities,
            required_model_capabilities=required_model_capabilities,
            minimum_context_tokens=minimum_context_tokens,
            approval_granted=approval_granted,
        )
        if acquired.lease is None:
            return SpecialistDispatchResult(
                "fallback", acquired.reason or "specialist_not_admitted",
                acquired.selection, dispatch_message, None, None,
            )

        lease = acquired.lease
        residency: list[ModelResidencyResult] = []
        report_message = None
        outcome = None
        status = "fallback"
        reason: str | None = None
        lease_released = False
        model_id: str | None = None
        model_loaded = False
        try:
            selected_profile = next(
                (item for item in specialist_snapshot if item.specialist_id == lease.specialist_id),
                None,
            )
            profile = next(
                (item for item in model_snapshot
                 if selected_profile is not None
                 and selected_profile.model_profile_id is not None
                 and item.profile_id == selected_profile.model_profile_id),
                None,
            )
            if profile is None:
                reason = "admitted_specialist_has_no_registered_model_profile"
            elif profile.provider.strip().casefold() != "ollama":
                reason = "specialist_provider_is_not_supported_by_ollama_lifecycle"
            elif profile.model_id == self._lifecycle.brain_model:
                reason = "specialist_model_cannot_alias_the_persistent_brain"
            else:
                model_id = profile.model_id
                loaded = self._lifecycle.load(model_id)
                residency.append(loaded)
                if not loaded.success:
                    reason = "specialist_model_load_failed"
                else:
                    model_loaded = True
                    outcome = execute_existing(handoff, dispatch_message)
                    if not isinstance(outcome, SpecialistOutcome):
                        raise TypeError(
                            "existing executor callback must return a SpecialistOutcome"
                        )
                    report_message = self._kip.report(handoff, outcome)
                    outcome = self._kip.read_report(handoff, report_message)
                    status = "reported"
        finally:
            if model_loaded and model_id is not None:
                unload_result = self._lifecycle.unload(model_id)
                residency.append(unload_result)
                if not unload_result.success:
                    status = "reported_cleanup_warning" if status == "reported" else status
                    reason = "specialist_model_unload_failed"
            lease_released = self._leases.release(lease)
            if not lease_released:
                status = "reported_cleanup_warning" if status == "reported" else status
                reason = "specialist_admission_lease_release_failed"

        return SpecialistDispatchResult(
            status, reason, acquired.selection, dispatch_message, report_message,
            outcome, tuple(residency), lease_released,
        )
