"""Cognitive Core contracts and stable public interfaces."""

from .contracts import (
    CONTRACT_VERSION,
    ContractError,
    DecisionAction,
    DecisionRecord,
    EvidenceRef,
    GoalRequest,
    KIPEnvelope,
    KIPMessageType,
    ResourceBudget,
    TaskAggregate,
    ModelProfile,
    ModelRegistrySnapshot,
    ResourceRequirements,
    SpecialistProfile,
    SpecialistRegistrySnapshot,
)
from .admission_lease import (
    AdmissionLeaseResult,
    SpecialistAdmissionLease,
    SpecialistAdmissionLeaseCoordinator,
)
from .kip_adapter import KIPAdapterError, KIPSpecialistAdapter
from .coordinator import CognitiveCoordinationResult, CognitiveCoordinator
from .specialist_dispatcher import SpecialistDispatcher, SpecialistDispatchResult
from .resource_admission import (
    SpecialistCandidateAssessment,
    SpecialistResourceAdmission,
    SpecialistSelection,
)

__all__ = [
    "CONTRACT_VERSION",
    "ContractError",
    "DecisionAction",
    "DecisionRecord",
    "EvidenceRef",
    "GoalRequest",
    "KIPEnvelope",
    "KIPMessageType",
    "ResourceBudget",
    "TaskAggregate",
    "ModelProfile",
    "ModelRegistrySnapshot",
    "ResourceRequirements",
    "SpecialistProfile",
    "SpecialistRegistrySnapshot",
    "SpecialistCandidateAssessment",
    "SpecialistResourceAdmission",
    "SpecialistSelection",
    "AdmissionLeaseResult",
    "SpecialistAdmissionLease",
    "SpecialistAdmissionLeaseCoordinator",
    "KIPAdapterError",
    "KIPSpecialistAdapter",
    "SpecialistDispatcher",
    "SpecialistDispatchResult",
    "CognitiveCoordinationResult",
    "CognitiveCoordinator",
]
