"""Cognitive Core contracts and stable public interfaces."""

from .kip_adapter import KIPAdapterError, KIPSpecialistAdapter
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

__all__ = [
    "CONTRACT_VERSION",
    "ContractError",
    "DecisionAction",
    "DecisionRecord",
    "EvidenceRef",
    "GoalRequest",
    "KIPEnvelope",
    "KIPAdapterError",
    "KIPSpecialistAdapter",
    "KIPMessageType",
    "ResourceBudget",
    "TaskAggregate",
]
