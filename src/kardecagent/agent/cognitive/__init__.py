"""Cognitive Core public contracts and runtime facade."""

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
)
from .completion_verifier import CompletionVerifier
from .core import AgentLoopAdapter, CognitiveCore
from .decision_engine import DecisionEngine
from .goal_manager import GoalManager
from .persistence import CognitiveSnapshotError, CognitiveSnapshotStore
from .progress import ProgressEvaluator, ProgressSnapshot
from .supervisor import CognitiveRunResult, TaskSupervisor

__all__ = [
    "CONTRACT_VERSION", "ContractError", "DecisionAction", "DecisionRecord",
    "EvidenceRef", "GoalRequest", "KIPEnvelope", "KIPMessageType",
    "ResourceBudget", "TaskAggregate", "AgentLoopAdapter", "CognitiveCore",
    "CompletionVerifier", "DecisionEngine", "GoalManager",
    "CognitiveSnapshotError", "CognitiveSnapshotStore",
    "CognitiveRunResult", "TaskSupervisor", "ProgressEvaluator", "ProgressSnapshot",
]
