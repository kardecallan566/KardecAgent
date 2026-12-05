"""Fresh-snapshot, single-slot admission leases for specialist dispatch.

The lease serializes admission inside this process. It is not a physical-memory
reservation and does not load models, execute specialists, or grant authority.
"""
from __future__ import annotations

from dataclasses import dataclass
from threading import RLock
from time import monotonic
from typing import Callable, Iterable
from uuid import uuid4

from kardecagent.llm.hardware import HardwareSnapshot

from .contracts import ModelProfile, ResourceBudget, SpecialistProfile
from .resource_admission import SpecialistResourceAdmission, SpecialistSelection


@dataclass(frozen=True, slots=True)
class SpecialistAdmissionLease:
    lease_id: str
    specialist_id: str
    acquired_monotonic: float


@dataclass(frozen=True, slots=True)
class AdmissionLeaseResult:
    selection: SpecialistSelection
    lease: SpecialistAdmissionLease | None
    reason: str | None


class SpecialistAdmissionLeaseCoordinator:
    """Revalidate hardware and grant at most one in-process specialist permit."""

    def __init__(self, admission: SpecialistResourceAdmission | None = None) -> None:
        self._admission = admission or SpecialistResourceAdmission()
        self._lock = RLock()
        self._active: SpecialistAdmissionLease | None = None

    def acquire(
        self,
        specialists: Iterable[SpecialistProfile],
        *,
        hardware_provider: Callable[[], HardwareSnapshot],
        budget: ResourceBudget,
        model_profiles: Iterable[ModelProfile] = (),
        specialist_id: str | None = None,
        required_role: str | None = None,
        required_capabilities: Iterable[str] = (),
        required_model_capabilities: Iterable[str] = (),
        minimum_context_tokens: int | None = None,
        approval_granted: bool = False,
    ) -> AdmissionLeaseResult:
        if not callable(hardware_provider):
            raise TypeError("hardware_provider must be callable")
        if type(approval_granted) is not bool:
            raise TypeError("approval_granted must be a bool")

        # Keep the critical section across measurement, admission and lease
        # creation so two callers cannot both pass the single-slot check.
        with self._lock:
            hardware = hardware_provider()
            selection = self._admission.select(
                specialists,
                hardware=hardware,
                budget=budget,
                model_profiles=model_profiles,
                required_role=required_role,
                required_capabilities=required_capabilities,
                required_model_capabilities=required_model_capabilities,
                minimum_context_tokens=minimum_context_tokens,
            )
            if self._active is not None:
                return AdmissionLeaseResult(selection, None, "another_specialist_lease_is_active")
            selected_id = selection.selected_specialist_id
            if selected_id is None:
                return AdmissionLeaseResult(
                    selection, None, selection.fallback_action or "no_eligible_specialist"
                )
            if specialist_id is not None and specialist_id != selected_id:
                return AdmissionLeaseResult(selection, None, "requested_specialist_is_not_the_admitted_candidate")
            if selection.approval_required and not approval_granted:
                return AdmissionLeaseResult(selection, None, "explicit_approval_required")

            lease = SpecialistAdmissionLease(
                lease_id=uuid4().hex,
                specialist_id=selected_id,
                acquired_monotonic=monotonic(),
            )
            self._active = lease
            return AdmissionLeaseResult(selection, lease, None)

    def release(self, lease: SpecialistAdmissionLease) -> bool:
        """Release only the exact active lease; stale or foreign tokens are harmless."""
        if not isinstance(lease, SpecialistAdmissionLease):
            raise TypeError("lease must be a SpecialistAdmissionLease")
        with self._lock:
            if self._active is None or self._active.lease_id != lease.lease_id:
                return False
            self._active = None
            return True

    @property
    def active_lease(self) -> SpecialistAdmissionLease | None:
        with self._lock:
            return self._active
