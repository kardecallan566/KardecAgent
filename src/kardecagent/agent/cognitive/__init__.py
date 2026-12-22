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
from .completion_verifier import CompletionVerifier
from .core import AgentLoopAdapter, CognitiveCore
from .decision_engine import DecisionEngine
from .goal_manager import GoalManager
from .progress import ProgressEvaluator, ProgressSnapshot
from .supervisor import CognitiveRunResult, TaskSupervisor
from .persistence import CognitiveSnapshotError, CognitiveSnapshotStore
from .persistence_adapter import CognitivePersistenceAdapter

__all__ = [
    "CONTRACT_VERSION", "ContractError", "DecisionAction", "DecisionRecord",
    "EvidenceRef", "GoalRequest", "KIPEnvelope", "KIPMessageType",
    "ResourceBudget", "TaskAggregate", "ModelProfile", "ModelRegistrySnapshot",
    "ResourceRequirements", "SpecialistProfile", "SpecialistRegistrySnapshot",
    "SpecialistCandidateAssessment", "SpecialistResourceAdmission", "SpecialistSelection",
    "AdmissionLeaseResult", "SpecialistAdmissionLease", "SpecialistAdmissionLeaseCoordinator",
    "KIPAdapterError", "KIPSpecialistAdapter", "SpecialistDispatcher", "SpecialistDispatchResult",
    "CognitiveCoordinationResult", "CognitiveCoordinator",
    "CompletionVerifier", "AgentLoopAdapter", "CognitiveCore", "DecisionEngine",
    "GoalManager", "ProgressEvaluator", "ProgressSnapshot", "CognitiveRunResult",
    "TaskSupervisor", "CognitiveSnapshotError", "CognitiveSnapshotStore",
    "CognitivePersistenceAdapter",
]
