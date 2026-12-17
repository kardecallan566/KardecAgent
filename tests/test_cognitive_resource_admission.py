from kardecagent.agent.cognitive import (
    ModelProfile,
    ResourceBudget,
    ResourceRequirements,
    SpecialistProfile,
)
from kardecagent.agent.cognitive.resource_admission import SpecialistResourceAdmission
from kardecagent.llm.hardware import GPUDevice, HardwareSnapshot


def specialist(
    identifier="python",
    *,
    role="developer",
    capabilities=("python", "testing"),
    resources=None,
    model_profile_id=None,
    max_concurrency=4,
    requires_approval=True,
):
    return SpecialistProfile(
        specialist_id=identifier,
        display_name=identifier.title(),
        version="1.0.0",
        role=role,
        capabilities=capabilities,
        input_schema_versions=(1,),
        output_schema_versions=(1,),
        resource_requirements=resources if resources is not None else ResourceRequirements(ram_bytes=1_000_000_000),
        model_profile_id=model_profile_id,
        max_concurrency=max_concurrency,
        requires_approval=requires_approval,
    )


def hardware(
    *,
    ram=16_000_000_000,
    vram=8_000_000_000,
    cores=8,
):
    return HardwareSnapshot(
        cpu_model="test-cpu",
        logical_cores=cores,
        physical_memory_total_bytes=32_000_000_000,
        physical_memory_available_bytes=ram,
        disk_free_bytes=None,
        gpus=(GPUDevice("test-gpu", "NVIDIA", vram, vram, "test"),) if vram is not None else (),
    )


def test_selects_lowest_resource_eligible_specialist_deterministically():
    large = specialist("large", resources=ResourceRequirements(ram_bytes=8_000_000_000))
    small = specialist("small", resources=ResourceRequirements(ram_bytes=2_000_000_000))

    result = SpecialistResourceAdmission().select(
        (large, small), hardware=hardware(), budget=ResourceBudget()
    )

    assert result.selected_specialist_id == "small"
    assert result.approval_required is True
    assert result.effective_concurrency == 1
    assert result.fallback_action is None


def test_rejects_specialist_that_exceeds_safety_adjusted_ram():
    candidate = specialist(
        resources=ResourceRequirements(ram_bytes=15_000_000_000)
    )

    result = SpecialistResourceAdmission().select(
        (candidate,), hardware=hardware(ram=16_000_000_000),
        budget=ResourceBudget(),
    )

    assert result.selected_specialist_id is None
    assert result.candidates[0].status == "incompatible"
    assert "safe available RAM" in result.candidates[0].reasons[0]


def test_unknown_required_vram_fails_closed():
    candidate = specialist(resources=ResourceRequirements(vram_bytes=2_000_000_000))

    result = SpecialistResourceAdmission().select(
        (candidate,), hardware=hardware(vram=None), budget=ResourceBudget()
    )

    assert result.selected_specialist_id is None
    assert result.candidates[0].status == "insufficient_data"
    assert result.fallback_action == "decompose_with_current_authorized_model"


def test_unknown_required_ram_fails_closed():
    candidate = specialist(resources=ResourceRequirements(ram_bytes=2_000_000_000))

    result = SpecialistResourceAdmission().select(
        (candidate,), hardware=hardware(ram=None), budget=ResourceBudget()
    )

    assert result.selected_specialist_id is None
    assert result.candidates[0].status == "insufficient_data"


def test_rejects_wrong_role_or_missing_capability():
    candidate = specialist(role="reviewer", capabilities=("security",))

    result = SpecialistResourceAdmission().select(
        (candidate,), hardware=hardware(), budget=ResourceBudget(),
        required_role="developer", required_capabilities=("python",),
    )

    assert result.selected_specialist_id is None
    assert result.candidates[0].status == "incompatible"
    assert any("role mismatch" in reason for reason in result.candidates[0].reasons)
    assert any("missing specialist capabilities" in reason for reason in result.candidates[0].reasons)


def test_linked_model_must_exist_and_satisfy_capabilities_and_context():
    candidate = specialist(model_profile_id="model-1")
    model = ModelProfile(
        profile_id="model-1", provider="ollama", model_id="coder:7b",
        display_name="Coder", metadata_source="ollama_show",
        context_length=4096, capabilities=("tools",),
    )
    selector = SpecialistResourceAdmission()

    accepted = selector.select(
        (candidate,), hardware=hardware(), budget=ResourceBudget(),
        model_profiles=(model,), required_model_capabilities=("tools",),
        minimum_context_tokens=2048,
    )
    rejected = selector.select(
        (candidate,), hardware=hardware(), budget=ResourceBudget(),
        model_profiles=(model,), required_model_capabilities=("vision",),
        minimum_context_tokens=8192,
    )
    missing = selector.select(
        (candidate,), hardware=hardware(), budget=ResourceBudget(),
        model_profiles=(),
    )

    assert accepted.selected_specialist_id == "python"
    assert rejected.selected_specialist_id is None
    assert missing.candidates[0].status == "insufficient_data"


def test_model_context_unknown_is_not_assumed_sufficient():
    candidate = specialist(model_profile_id="model-1")
    model = ModelProfile(
        profile_id="model-1", provider="ollama", model_id="unknown",
        display_name="Unknown", metadata_source="unknown",
    )

    result = SpecialistResourceAdmission().select(
        (candidate,), hardware=hardware(), budget=ResourceBudget(),
        model_profiles=(model,), minimum_context_tokens=2048,
    )

    assert result.selected_specialist_id is None
    assert result.candidates[0].status == "insufficient_data"


def test_no_candidate_returns_decompose_fallback_not_abandonment():
    candidate = specialist(
        resources=ResourceRequirements(ram_bytes=100_000_000_000)
    )

    result = SpecialistResourceAdmission().select(
        (candidate,), hardware=hardware(), budget=ResourceBudget()
    )

    assert result.selected_specialist_id is None
    assert result.fallback_action == "decompose_with_current_authorized_model"


def test_approval_is_not_granted_by_resource_admission():
    candidate = specialist(requires_approval=True)

    result = SpecialistResourceAdmission().select(
        (candidate,), hardware=hardware(), budget=ResourceBudget()
    )

    assert result.selected_specialist_id == "python"
    assert result.approval_required is True


def test_registry_selection_rejects_duplicate_ids_and_bad_budget():
    candidate = specialist()
    selector = SpecialistResourceAdmission()

    import pytest
    with pytest.raises(ValueError, match="unique"):
        selector.select(
            (candidate, candidate), hardware=hardware(), budget=ResourceBudget()
        )
    with pytest.raises(TypeError, match="budget"):
        selector.select((candidate,), hardware=hardware(), budget={})



def test_undeclared_memory_requirements_are_not_treated_as_zero():
    candidate = specialist(resources=ResourceRequirements())

    result = SpecialistResourceAdmission().select(
        (candidate,), hardware=hardware(), budget=ResourceBudget()
    )

    assert result.selected_specialist_id is None
    assert result.candidates[0].status == "insufficient_data"
    assert "RAM/VRAM requirements are not declared" in result.candidates[0].reasons[0]


def test_duplicate_model_profile_ids_are_rejected():
    candidate = specialist(model_profile_id="model-1")
    model = ModelProfile(
        profile_id="model-1", provider="ollama", model_id="coder",
        display_name="Coder", metadata_source="test",
    )
    import pytest
    with pytest.raises(ValueError, match="model profile identifiers"):
        SpecialistResourceAdmission().select(
            (candidate,), hardware=hardware(), budget=ResourceBudget(),
            model_profiles=(model, model),
        )


def test_vram_is_not_aggregated_across_independent_gpus():
    candidate = specialist(resources=ResourceRequirements(vram_bytes=7_000_000_000))
    two_gpus = HardwareSnapshot(
        cpu_model="test-cpu",
        logical_cores=8,
        physical_memory_total_bytes=32_000_000_000,
        physical_memory_available_bytes=16_000_000_000,
        disk_free_bytes=None,
        gpus=(
            GPUDevice("gpu-a", "NVIDIA", 8_000_000_000, 4_000_000_000, "test"),
            GPUDevice("gpu-b", "NVIDIA", 8_000_000_000, 4_000_000_000, "test"),
        ),
    )

    result = SpecialistResourceAdmission().select(
        (candidate,), hardware=two_gpus, budget=ResourceBudget()
    )

    assert result.selected_specialist_id is None
    assert result.candidates[0].status == "incompatible"
    assert any("single-device VRAM" in reason for reason in result.candidates[0].reasons)


def test_capability_arguments_reject_accidental_string_iterables():
    import pytest

    candidate = specialist()
    selector = SpecialistResourceAdmission()
    with pytest.raises(TypeError, match="not a string"):
        selector.select(
            (candidate,), hardware=hardware(), budget=ResourceBudget(),
            required_capabilities="python",
        )
    with pytest.raises(TypeError, match="not a string"):
        selector.select(
            (candidate,), hardware=hardware(), budget=ResourceBudget(),
            required_model_capabilities="tools",
        )


from kardecagent.agent.cognitive.admission_lease import (
    SpecialistAdmissionLease,
    SpecialistAdmissionLeaseCoordinator,
)


def test_lease_revalidates_hardware_and_requires_explicit_approval():
    candidate = specialist(requires_approval=True)
    snapshots = iter((hardware(ram=16_000_000_000), hardware(ram=500_000_000)))
    calls = []

    def provide_hardware():
        calls.append(True)
        return next(snapshots)

    coordinator = SpecialistAdmissionLeaseCoordinator()
    denied = coordinator.acquire(
        (candidate,), hardware_provider=provide_hardware, budget=ResourceBudget()
    )
    assert denied.lease is None
    assert denied.reason == "explicit_approval_required"
    rejected = coordinator.acquire(
        (candidate,), hardware_provider=provide_hardware, budget=ResourceBudget(),
        approval_granted=True,
    )
    assert rejected.lease is None
    assert rejected.selection.selected_specialist_id is None
    assert len(calls) == 2


def test_lease_is_exclusive_and_release_requires_exact_token():
    candidate = specialist(requires_approval=False)
    coordinator = SpecialistAdmissionLeaseCoordinator()
    kwargs = {"hardware_provider": hardware, "budget": ResourceBudget()}
    acquired = coordinator.acquire((candidate,), **kwargs)
    assert acquired.lease is not None
    assert coordinator.active_lease == acquired.lease
    blocked = coordinator.acquire((candidate,), **kwargs)
    assert blocked.lease is None
    assert blocked.reason == "another_specialist_lease_is_active"
    foreign = SpecialistAdmissionLease("foreign", candidate.specialist_id, 0.0)
    assert coordinator.release(foreign) is False
    assert coordinator.active_lease == acquired.lease
    assert coordinator.release(acquired.lease) is True
    assert coordinator.release(acquired.lease) is False
    assert coordinator.active_lease is None


def test_lease_refuses_a_candidate_other_than_the_deterministic_selection():
    small = specialist("small", requires_approval=False)
    large = specialist(
        "large", requires_approval=False,
        resources=ResourceRequirements(ram_bytes=4_000_000_000),
    )
    result = SpecialistAdmissionLeaseCoordinator().acquire(
        (small, large), hardware_provider=hardware, budget=ResourceBudget(),
        specialist_id="large",
    )
    assert result.lease is None
    assert result.reason == "requested_specialist_is_not_the_admitted_candidate"
