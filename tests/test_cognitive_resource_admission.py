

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

    # A fresh measurement is taken for each admission attempt; the second
    # attempt must reject the now-insufficient RAM rather than reuse old data.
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
    kwargs = {
        "hardware_provider": hardware,
        "budget": ResourceBudget(),
    }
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

    # A fresh measurement is taken for each admission attempt; the second
    # attempt must reject the now-insufficient RAM rather than reuse old data.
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
    kwargs = {
        "hardware_provider": hardware,
        "budget": ResourceBudget(),
    }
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
