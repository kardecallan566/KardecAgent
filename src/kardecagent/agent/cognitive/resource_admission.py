"""Conservative, explainable admission for on-demand specialists.

This module selects candidates only. It never loads a model, starts a specialist,
reserves resources, grants permissions, or changes the single-executor policy.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from kardecagent.llm.hardware import HardwareSnapshot

from .contracts import (
    CONTRACT_VERSION,
    ModelProfile,
    ResourceBudget,
    SpecialistProfile,
)


@dataclass(frozen=True, slots=True)
class SpecialistCandidateAssessment:
    specialist_id: str
    eligible: bool
    status: str
    reasons: tuple[str, ...]
    estimated_ram_bytes: int | None
    estimated_vram_bytes: int | None
    estimated_cpu_threads: int | None


@dataclass(frozen=True, slots=True)
class SpecialistSelection:
    selected_specialist_id: str | None
    candidates: tuple[SpecialistCandidateAssessment, ...]
    approval_required: bool
    effective_concurrency: int
    fallback_action: str | None
    policy: str = "single_executor_fail_closed"
    schema_version: int = CONTRACT_VERSION


class SpecialistResourceAdmission:
    """Select the least resource-intensive eligible specialist deterministically."""

    def __init__(
        self,
        *,
        ram_reserve_fraction: float = 0.15,
        vram_reserve_fraction: float = 0.10,
        reserved_cpu_threads: int = 1,
    ) -> None:
        if not 0 <= ram_reserve_fraction < 1:
            raise ValueError("ram_reserve_fraction must be in [0, 1)")
        if not 0 <= vram_reserve_fraction < 1:
            raise ValueError("vram_reserve_fraction must be in [0, 1)")
        if type(reserved_cpu_threads) is not int or reserved_cpu_threads < 0:
            raise ValueError("reserved_cpu_threads must be a non-negative integer")
        self.ram_reserve_fraction = ram_reserve_fraction
        self.vram_reserve_fraction = vram_reserve_fraction
        self.reserved_cpu_threads = reserved_cpu_threads

    def assess(
        self,
        specialist: SpecialistProfile,
        *,
        hardware: HardwareSnapshot,
        model_profiles: Iterable[ModelProfile] = (),
        required_role: str | None = None,
        required_capabilities: Iterable[str] = (),
        required_model_capabilities: Iterable[str] = (),
        minimum_context_tokens: int | None = None,
    ) -> SpecialistCandidateAssessment:
        if not isinstance(specialist, SpecialistProfile):
            raise TypeError("specialist must be a SpecialistProfile")
        if not isinstance(hardware, HardwareSnapshot):
            raise TypeError("hardware must be a HardwareSnapshot")
        models = tuple(model_profiles)
        if any(not isinstance(model, ModelProfile) for model in models):
            raise TypeError("model_profiles must contain ModelProfile values")
        for name, values in (("required_capabilities", required_capabilities), ("required_model_capabilities", required_model_capabilities)):
            if isinstance(values, (str, bytes)):
                raise TypeError(f"{name} must be an iterable of capability names, not a string")
        required = frozenset(required_capabilities)
        required_model = frozenset(required_model_capabilities)
        if any(not isinstance(value, str) or not value.strip() for value in required | required_model):
            raise ValueError("required capabilities must be non-empty strings")
        if minimum_context_tokens is not None and (
            type(minimum_context_tokens) is not int or minimum_context_tokens <= 0
        ):
            raise ValueError("minimum_context_tokens must be a positive integer or None")

        reasons: list[str] = []
        unknown = False
        if required_role is not None and specialist.role != required_role:
            reasons.append(f"role mismatch: {specialist.role!r} != {required_role!r}")
        missing = sorted(required - set(specialist.capabilities))
        if missing:
            reasons.append("missing specialist capabilities: " + ", ".join(missing))
        if CONTRACT_VERSION not in specialist.input_schema_versions:
            reasons.append("specialist does not accept the current KIP input schema")
        if CONTRACT_VERSION not in specialist.output_schema_versions:
            reasons.append("specialist does not emit the current KIP output schema")

        model = None
        if specialist.model_profile_id is not None:
            model = next(
                (item for item in models if item.profile_id == specialist.model_profile_id),
                None,
            )
            if model is None:
                unknown = True
                reasons.append("referenced model profile is not present in the registry snapshot")
        if required_model or minimum_context_tokens is not None:
            if model is None:
                unknown = True
                reasons.append("model capability requirements cannot be verified without a linked model profile")
            else:
                absent = sorted(required_model - set(model.capabilities))
                if absent:
                    reasons.append("model lacks required capabilities: " + ", ".join(absent))
                if minimum_context_tokens is not None:
                    if model.context_length is None:
                        unknown = True
                        reasons.append("model context length is unknown")
                    elif model.context_length < minimum_context_tokens:
                        reasons.append(
                            f"model context length {model.context_length} is below required {minimum_context_tokens}"
                        )

        requirements = specialist.resource_requirements
        raw_ram = hardware.physical_memory_available_bytes
        ram_available = (
            raw_ram if isinstance(raw_ram, int) and not isinstance(raw_ram, bool) and raw_ram >= 0
            else None
        )
        vram_values = [
            gpu.memory_free_bytes for gpu in hardware.gpus
            if isinstance(gpu.memory_free_bytes, int)
            and not isinstance(gpu.memory_free_bytes, bool)
            and gpu.memory_free_bytes >= 0
        ]
        # A model's declared VRAM footprint must fit on one device unless a
        # future profile explicitly describes a supported sharding strategy.
        # Summing unrelated GPU pools can admit a model that cannot be loaded.
        vram_available = max(vram_values) if vram_values else None
        raw_cpu = hardware.logical_cores
        cpu_available = (
            raw_cpu if isinstance(raw_cpu, int) and not isinstance(raw_cpu, bool) and raw_cpu > 0
            else None
        )

        # No RAM/VRAM estimate means there is no basis for a memory admission
        # decision. Do not interpret an all-null requirements record as zero.
        if requirements.ram_bytes is None and requirements.vram_bytes is None:
            unknown = True
            reasons.append("specialist RAM/VRAM requirements are not declared")
        if requirements.ram_bytes is not None:
            if ram_available is None:
                unknown = True
                reasons.append("available RAM is unknown")
            else:
                safe_ram = int(ram_available * (1 - self.ram_reserve_fraction))
                if requirements.ram_bytes > safe_ram:
                    reasons.append(
                        f"RAM requirement {requirements.ram_bytes} exceeds safe available RAM {safe_ram}"
                    )
        if requirements.vram_bytes is not None:
            if vram_available is None:
                unknown = True
                reasons.append("free VRAM on a single device is unknown")
            else:
                safe_vram = int(vram_available * (1 - self.vram_reserve_fraction))
                if requirements.vram_bytes > safe_vram:
                    reasons.append(
                        f"VRAM requirement {requirements.vram_bytes} exceeds safe single-device VRAM {safe_vram}"
                    )
        if requirements.cpu_threads is not None:
            if cpu_available is None:
                unknown = True
                reasons.append("logical CPU count is unknown")
            else:
                usable_cpu = max(0, cpu_available - self.reserved_cpu_threads)
                if requirements.cpu_threads > usable_cpu:
                    reasons.append(
                        f"CPU requirement {requirements.cpu_threads} exceeds usable threads {usable_cpu}"
                    )

        eligible = not reasons
        status = "eligible" if eligible else ("insufficient_data" if unknown else "incompatible")
        return SpecialistCandidateAssessment(
            specialist_id=specialist.specialist_id,
            eligible=eligible,
            status=status,
            reasons=tuple(reasons),
            estimated_ram_bytes=requirements.ram_bytes,
            estimated_vram_bytes=requirements.vram_bytes,
            estimated_cpu_threads=requirements.cpu_threads,
        )

    def select(
        self,
        specialists: Iterable[SpecialistProfile],
        *,
        hardware: HardwareSnapshot,
        budget: ResourceBudget,
        model_profiles: Iterable[ModelProfile] = (),
        required_role: str | None = None,
        required_capabilities: Iterable[str] = (),
        required_model_capabilities: Iterable[str] = (),
        minimum_context_tokens: int | None = None,
    ) -> SpecialistSelection:
        if not isinstance(budget, ResourceBudget):
            raise TypeError("budget must be a ResourceBudget")
        profiles = tuple(specialists)
        if any(not isinstance(item, SpecialistProfile) for item in profiles):
            raise TypeError("specialists must contain SpecialistProfile values")
        if len({item.specialist_id for item in profiles}) != len(profiles):
            raise ValueError("specialist identifiers must be unique")
        models = tuple(model_profiles)
        model_ids = [item.profile_id for item in models]
        if len(model_ids) != len(set(model_ids)):
            raise ValueError("model profile identifiers must be unique")
        assessments = tuple(
            self.assess(
                specialist,
                hardware=hardware,
                model_profiles=models,
                required_role=required_role,
                required_capabilities=required_capabilities,
                required_model_capabilities=required_model_capabilities,
                minimum_context_tokens=minimum_context_tokens,
            )
            for specialist in profiles
        )
        by_id = {item.specialist_id: item for item in profiles}
        eligible = [item for item in assessments if item.eligible]

        def cost(item: SpecialistCandidateAssessment) -> tuple[int, int, int, str]:
            # Missing requirements cost zero only because no capacity is claimed;
            # actual measured requirements are checked before reaching this sort.
            return (
                item.estimated_ram_bytes or 0,
                item.estimated_vram_bytes or 0,
                item.estimated_cpu_threads or 0,
                item.specialist_id,
            )

        selected = min(eligible, key=cost) if eligible else None
        selected_profile = by_id[selected.specialist_id] if selected else None
        # The Cognitive Core remains the only executor; this is an admission cap,
        # not permission to launch concurrent specialist processes.
        effective_concurrency = (
            min(1, budget.max_parallel_subtasks, selected_profile.max_concurrency)
            if selected_profile else 1
        )
        return SpecialistSelection(
            selected_specialist_id=selected.specialist_id if selected else None,
            candidates=assessments,
            approval_required=selected_profile.requires_approval if selected_profile else False,
            effective_concurrency=effective_concurrency,
            fallback_action=None if selected else "decompose_with_current_authorized_model",
        )
