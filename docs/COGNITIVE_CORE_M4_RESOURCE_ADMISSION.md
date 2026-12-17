# Cognitive Core M4 — Specialist Resource Admission

## Purpose

Turn the M0 Specialist Registry contracts and existing local hardware inventory
into an explainable admission decision. This is the first M4 decision layer,
not a model loader or specialist executor.

## Implemented in this slice

- Filter candidates by role, declared specialist capabilities and KIP v1 input
  and output schema compatibility.
- Resolve an optional exact ModelProfile reference and check declared model
  capabilities and context length.
- Compare declared RAM, VRAM and CPU requirements with the current hardware
  snapshot, preserving unknown measurements as unknown.
- Apply safety reserves (15% RAM, 10% VRAM) before admitting a candidate.
- Select deterministically by lowest declared resource requirement, then stable
  specialist ID.
- Preserve specialist approval requirements; admission does not approve work.
- Cap effective concurrency at one, even if a profile or task budget permits
  more. The Cognitive Core remains the only executor.
- If no candidate is eligible, return
  `decompose_with_current_authorized_model` rather than abandoning the task.

## Authority boundaries

This component does not load/unload models, reserve memory, change providers,
start specialists, grant tools, approve actions, or mutate task state. Hardware
snapshots can become stale immediately; the future dispatcher must re-check
resources immediately before model load and execution.

Unknown required RAM/VRAM/CPU or model context makes the candidate
`insufficient_data`, not eligible. A specialist with no declared RAM or VRAM
requirement is also `insufficient_data`; null is not interpreted as zero.
A known over-budget requirement makes the candidate `incompatible`. Unknown
fields that are not required by the candidate do not block selection.

## Acceptance

- [x] Resource requirements are checked against live measurements.
- [x] Safety reserves are applied before admission.
- [x] Unknown required measurements fail closed.
- [x] Role, specialist capability, model capability and context requirements
  are checked.
- [x] Approval requirements are surfaced and never granted.
- [x] Effective concurrency remains one.
- [x] No eligible specialist produces a decomposition fallback.
- [ ] Runtime dispatcher revalidates resource headroom immediately before load.
- [ ] Model load/unload lifecycle is integrated with the shared resource budget.


## Hardening complementar — admissão multi-GPU

- A VRAM disponível para um especialista é limitada à maior GPU individual, não à soma das GPUs. A soma pode admitir incorretamente um modelo cujo footprint precisa caber em um único dispositivo. Estratégias de sharding só poderão relaxar esse limite quando forem declaradas e verificadas por contrato explícito.
- Os parâmetros de capacidades rejeitam strings/bytes diretamente, evitando que um erro de chamada transforme cada caractere em uma capacidade independente.
- Testes cobrem os dois cenários para manter a admissão conservadora e previsível.


## Fresh admission lease — M4 follow-up

A new in-process `SpecialistAdmissionLeaseCoordinator` provides a serialized admission boundary for the future dispatcher:

- Every acquisition calls the hardware provider again and re-runs deterministic admission; an earlier snapshot is never reused.
- At most one specialist lease can be active in this process, matching the one-executor policy.
- A specialist marked `requires_approval` cannot receive a lease until the caller supplies an explicit approval result. The coordinator never obtains or fabricates that approval.
- Only the exact active lease token can release the slot; stale or foreign tokens cannot release another operation.
- The lease reserves only an in-process dispatch slot. It is not an OS/VRAM reservation and does not load/unload models or execute work. A future loader must still measure provider runtime memory immediately before loading and reconcile it after load/failure.
