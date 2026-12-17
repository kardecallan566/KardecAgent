"""Versioned, framework-independent contracts for the KardecAgent Cognitive Core.

These DTOs deliberately do not execute work or own runtime state. Existing
AgentLoop/TaskState/TaskBoard remain the execution implementation while adapters
are introduced incrementally.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import re
from typing import Any, ClassVar
from uuid import uuid4


CONTRACT_VERSION = 1


class ContractError(ValueError):
    """Raised when a versioned cognitive contract is invalid."""


def _text(value: Any, field_name: str, *, maximum: int = 4096) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f"{field_name} must be non-empty text")
    value = value.strip()
    if len(value) > maximum:
        raise ContractError(f"{field_name} exceeds {maximum} characters")
    return value


def _strings(value: Any, field_name: str, *, maximum_items: int = 128) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)) or len(value) > maximum_items:
        raise ContractError(f"{field_name} must be a list with at most {maximum_items} items")
    result = tuple(_text(item, field_name) for item in value)
    if len(set(result)) != len(result):
        raise ContractError(f"{field_name} must not contain duplicates")
    return result


def _positive_int(value: Any, field_name: str, *, allow_none: bool = False) -> int | None:
    if value is None and allow_none:
        return None
    if type(value) is not int or value <= 0:
        raise ContractError(f"{field_name} must be a positive integer")
    return value


def _timestamp(value: Any, field_name: str = "created_at") -> str:
    raw = _text(value, field_name, maximum=64)
    try:
        datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ContractError(f"{field_name} must be an ISO-8601 timestamp") from exc
    return raw


def _version(value: Any) -> int:
    if type(value) is not int or value != CONTRACT_VERSION:
        raise ContractError(f"unsupported contract version: {value!r}")
    return value


class DecisionAction(str, Enum):
    EXECUTE = "execute"
    DELEGATE = "delegate"
    DECOMPOSE = "decompose"
    INVESTIGATE = "investigate"
    WAIT = "wait"
    REQUEST_APPROVAL = "request_approval"
    RECOVER = "recover"
    FINISH = "finish"


@dataclass(frozen=True, slots=True)
class GoalRequest:
    goal: str
    project_root: str
    request_id: str = field(default_factory=lambda: uuid4().hex)
    constraints: tuple[str, ...] = ()
    requested_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    schema_version: int = CONTRACT_VERSION

    def __post_init__(self) -> None:
        _text(self.goal, "goal", maximum=12000)
        _text(self.project_root, "project_root", maximum=2048)
        _text(self.request_id, "request_id", maximum=128)
        object.__setattr__(self, "constraints", _strings(self.constraints, "constraints"))
        _timestamp(self.requested_at, "requested_at")
        _version(self.schema_version)

    def as_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["constraints"] = list(self.constraints)
        return value

    @classmethod
    def from_dict(cls, payload: Any) -> "GoalRequest":
        if not isinstance(payload, dict):
            raise ContractError("GoalRequest payload must be an object")
        allowed = {"goal", "project_root", "request_id", "constraints", "requested_at", "schema_version"}
        if set(payload) - allowed:
            raise ContractError("GoalRequest contains unknown fields")
        return cls(**payload)


@dataclass(frozen=True, slots=True)
class ResourceBudget:
    max_iterations: int = 40
    max_subtasks: int = 6
    max_depth: int = 5
    max_parallel_subtasks: int = 1
    max_runtime_seconds: int | None = None
    max_context_tokens: int | None = None
    max_memory_bytes: int | None = None

    def __post_init__(self) -> None:
        for name in ("max_iterations", "max_subtasks", "max_depth", "max_parallel_subtasks"):
            _positive_int(getattr(self, name), name)
        for name in ("max_runtime_seconds", "max_context_tokens", "max_memory_bytes"):
            _positive_int(getattr(self, name), name, allow_none=True)
        if self.max_subtasks > 64 or self.max_depth > 16 or self.max_parallel_subtasks > 16:
            raise ContractError("resource budget exceeds the supported safety ceiling")

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Any) -> "ResourceBudget":
        if not isinstance(payload, dict):
            raise ContractError("ResourceBudget payload must be an object")
        allowed = set(cls.__dataclass_fields__)
        if set(payload) - allowed:
            raise ContractError("ResourceBudget contains unknown fields")
        return cls(**payload)


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    kind: str
    uri: str
    description: str
    source: str
    sha256: str | None = None
    observed_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def __post_init__(self) -> None:
        _text(self.kind, "kind", maximum=64)
        _text(self.uri, "uri", maximum=4096)
        _text(self.description, "description", maximum=2000)
        _text(self.source, "source", maximum=128)
        _timestamp(self.observed_at, "observed_at")
        if self.sha256 is not None and not re.fullmatch(r"[a-fA-F0-9]{64}", self.sha256):
            raise ContractError("sha256 must contain exactly 64 hexadecimal characters")

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Any) -> "EvidenceRef":
        if not isinstance(payload, dict):
            raise ContractError("EvidenceRef payload must be an object")
        allowed = set(cls.__dataclass_fields__)
        if set(payload) - allowed:
            raise ContractError("EvidenceRef contains unknown fields")
        return cls(**payload)


@dataclass(frozen=True, slots=True)
class DecisionRecord:
    action: DecisionAction
    rationale: str
    task_id: str
    decision_id: str = field(default_factory=lambda: uuid4().hex)
    subtask_id: str | None = None
    evidence: tuple[EvidenceRef, ...] = ()
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    schema_version: int = CONTRACT_VERSION

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "action", DecisionAction(self.action))
        except ValueError as exc:
            raise ContractError(f"unsupported decision action: {self.action!r}") from exc
        _text(self.rationale, "rationale", maximum=4000)
        _text(self.task_id, "task_id", maximum=128)
        _text(self.decision_id, "decision_id", maximum=128)
        if self.subtask_id is not None:
            _text(self.subtask_id, "subtask_id", maximum=128)
        if not isinstance(self.evidence, (tuple, list)) or any(
            not isinstance(item, EvidenceRef) for item in self.evidence
        ):
            raise ContractError("evidence must contain EvidenceRef values")
        _timestamp(self.created_at)
        _version(self.schema_version)

    def as_dict(self) -> dict[str, Any]:
        return {
            "action": self.action.value,
            "rationale": self.rationale,
            "task_id": self.task_id,
            "decision_id": self.decision_id,
            "subtask_id": self.subtask_id,
            "evidence": [item.as_dict() for item in self.evidence],
            "created_at": self.created_at,
            "schema_version": self.schema_version,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "DecisionRecord":
        if not isinstance(payload, dict):
            raise ContractError("DecisionRecord payload must be an object")
        allowed = {"action", "rationale", "task_id", "decision_id", "subtask_id", "evidence", "created_at", "schema_version"}
        if set(payload) - allowed:
            raise ContractError("DecisionRecord contains unknown fields")
        data = dict(payload)
        data["evidence"] = tuple(EvidenceRef.from_dict(item) for item in data.get("evidence", []))
        return cls(**data)


@dataclass(frozen=True, slots=True)
class TaskAggregate:
    """Versioned task envelope; TaskState/TaskBoard remain the runtime authorities."""
    task_id: str
    goal: GoalRequest
    project_root: str
    status: str
    resource_budget: ResourceBudget = field(default_factory=ResourceBudget)
    subtask_ids: tuple[str, ...] = ()
    active_subtask_id: str | None = None
    active_plan_step: int = 1
    revision: int = 0
    schema_version: int = CONTRACT_VERSION

    def __post_init__(self) -> None:
        _text(self.task_id, "task_id", maximum=128)
        if not isinstance(self.goal, GoalRequest):
            raise ContractError("goal must be a GoalRequest")
        _text(self.project_root, "project_root", maximum=2048)
        _text(self.status, "status", maximum=64)
        if not isinstance(self.resource_budget, ResourceBudget):
            raise ContractError("resource_budget must be a ResourceBudget")
        _strings(self.subtask_ids, "subtask_ids")
        if self.active_subtask_id is not None:
            _text(self.active_subtask_id, "active_subtask_id", maximum=128)
            if self.subtask_ids and self.active_subtask_id not in self.subtask_ids:
                raise ContractError("active_subtask_id must belong to subtask_ids")
        _positive_int(self.active_plan_step, "active_plan_step")
        if type(self.revision) is not int or self.revision < 0:
            raise ContractError("revision must be a non-negative integer")
        _version(self.schema_version)

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "goal": self.goal.as_dict(),
            "project_root": self.project_root,
            "status": self.status,
            "resource_budget": self.resource_budget.as_dict(),
            "subtask_ids": list(self.subtask_ids),
            "active_subtask_id": self.active_subtask_id,
            "active_plan_step": self.active_plan_step,
            "revision": self.revision,
            "schema_version": self.schema_version,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "TaskAggregate":
        if not isinstance(payload, dict):
            raise ContractError("TaskAggregate payload must be an object")
        allowed = {"task_id", "goal", "project_root", "status", "resource_budget", "subtask_ids", "active_subtask_id", "active_plan_step", "revision", "schema_version"}
        if set(payload) - allowed:
            raise ContractError("TaskAggregate contains unknown fields")
        data = dict(payload)
        data["goal"] = GoalRequest.from_dict(data["goal"])
        data["resource_budget"] = ResourceBudget.from_dict(data.get("resource_budget", {}))
        data["subtask_ids"] = tuple(data.get("subtask_ids", ()))
        return cls(**data)


class KIPMessageType(str, Enum):
    DISPATCH = "dispatch"
    REPORT = "report"
    REQUEST_RESOURCE = "request_resource"
    REQUEST_APPROVAL = "request_approval"


_KIP_REQUIRED_FIELDS: dict[KIPMessageType, frozenset[str]] = {
    KIPMessageType.DISPATCH: frozenset({"subtask_id", "role", "objective", "allowed_paths", "approved_plan_steps"}),
    KIPMessageType.REPORT: frozenset({"subtask_id", "status", "summary", "evidence"}),
    KIPMessageType.REQUEST_RESOURCE: frozenset({"subtask_id", "resource", "amount", "unit", "reason"}),
    KIPMessageType.REQUEST_APPROVAL: frozenset({"subtask_id", "action", "reason"}),
}


@dataclass(frozen=True, slots=True)
class KIPEnvelope:
    message_type: KIPMessageType
    correlation_id: str
    payload: dict[str, Any]
    message_id: str = field(default_factory=lambda: uuid4().hex)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    schema_version: int = CONTRACT_VERSION
    protocol: ClassVar[str] = "KIP"

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "message_type", KIPMessageType(self.message_type))
        except ValueError as exc:
            raise ContractError(f"unsupported KIP message type: {self.message_type!r}") from exc
        _text(self.correlation_id, "correlation_id", maximum=128)
        _text(self.message_id, "message_id", maximum=128)
        _timestamp(self.created_at)
        _version(self.schema_version)
        if not isinstance(self.payload, dict):
            raise ContractError("KIP payload must be an object")
        missing = _KIP_REQUIRED_FIELDS[self.message_type] - set(self.payload)
        if missing:
            raise ContractError(
                f"KIP {self.message_type.value} payload missing fields: {', '.join(sorted(missing))}"
            )
        if self.message_type is KIPMessageType.DISPATCH:
            _text(self.payload["subtask_id"], "subtask_id")
            _text(self.payload["role"], "role")
            _text(self.payload["objective"], "objective")
            _strings(self.payload["allowed_paths"], "allowed_paths")
            steps = self.payload["approved_plan_steps"]
            if not isinstance(steps, (list, tuple)) or not steps or any(type(x) is not int or x <= 0 for x in steps):
                raise ContractError("approved_plan_steps must contain positive integers")
        elif self.message_type is KIPMessageType.REPORT:
            _text(self.payload["subtask_id"], "subtask_id")
            if self.payload["status"] not in {"completed", "failed", "blocked"}:
                raise ContractError("KIP report status must be completed, failed or blocked")
            _text(self.payload["summary"], "summary")
            evidence = _strings(self.payload["evidence"], "evidence")
            if self.payload["status"] == "completed" and not evidence:
                raise ContractError("completed KIP report requires evidence")
        elif self.message_type is KIPMessageType.REQUEST_RESOURCE:
            _text(self.payload["subtask_id"], "subtask_id")
            _text(self.payload["resource"], "resource", maximum=64)
            _positive_int(self.payload["amount"], "amount")
            _text(self.payload["unit"], "unit", maximum=32)
            _text(self.payload["reason"], "reason", maximum=2000)
        elif self.message_type is KIPMessageType.REQUEST_APPROVAL:
            _text(self.payload["subtask_id"], "subtask_id")
            _text(self.payload["action"], "action", maximum=256)
            _text(self.payload["reason"], "reason", maximum=2000)

    def as_dict(self) -> dict[str, Any]:
        return {
            "protocol": self.protocol,
            "schema_version": self.schema_version,
            "message_id": self.message_id,
            "correlation_id": self.correlation_id,
            "message_type": self.message_type.value,
            "created_at": self.created_at,
            "payload": self.payload,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "KIPEnvelope":
        if not isinstance(payload, dict):
            raise ContractError("KIP envelope must be an object")
        if payload.get("protocol") != cls.protocol:
            raise ContractError("unsupported KIP protocol identifier")
        allowed = {"protocol", "schema_version", "message_id", "correlation_id", "message_type", "created_at", "payload"}
        if set(payload) - allowed:
            raise ContractError("KIP envelope contains unknown fields")
        return cls(
            message_type=payload["message_type"],
            correlation_id=payload["correlation_id"],
            payload=payload["payload"],
            message_id=payload.get("message_id", uuid4().hex),
            created_at=payload.get("created_at", datetime.now(timezone.utc).isoformat()),
            schema_version=payload.get("schema_version", CONTRACT_VERSION),
        )


@dataclass(frozen=True, slots=True)
class ResourceRequirements:
    """Declared specialist resource needs; absent measurements remain unknown."""

    ram_bytes: int | None = None
    vram_bytes: int | None = None
    cpu_threads: int | None = None

    def __post_init__(self) -> None:
        for name in ("ram_bytes", "vram_bytes", "cpu_threads"):
            _positive_int(getattr(self, name), name, allow_none=True)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Any) -> "ResourceRequirements":
        if not isinstance(payload, dict):
            raise ContractError("ResourceRequirements payload must be an object")
        if set(payload) - set(cls.__dataclass_fields__):
            raise ContractError("ResourceRequirements contains unknown fields")
        return cls(**payload)


@dataclass(frozen=True, slots=True)
class ModelProfile:
    """Exact model identity and observed capabilities, separate from provider clients."""

    profile_id: str
    provider: str
    model_id: str
    display_name: str
    metadata_source: str
    digest: str | None = None
    quantization: str | None = None
    context_length: int | None = None
    capabilities: tuple[str, ...] = ()
    observed_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    schema_version: int = CONTRACT_VERSION

    def __post_init__(self) -> None:
        for name in ("profile_id", "provider", "model_id", "display_name", "metadata_source"):
            _text(getattr(self, name), name, maximum=256)
        for name in ("digest", "quantization"):
            value = getattr(self, name)
            if value is not None:
                _text(value, name, maximum=256)
        _positive_int(self.context_length, "context_length", allow_none=True)
        object.__setattr__(self, "capabilities", _strings(self.capabilities, "capabilities"))
        _timestamp(self.observed_at, "observed_at")
        _version(self.schema_version)

    def as_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["capabilities"] = list(self.capabilities)
        return value

    @classmethod
    def from_dict(cls, payload: Any) -> "ModelProfile":
        if not isinstance(payload, dict):
            raise ContractError("ModelProfile payload must be an object")
        allowed = set(cls.__dataclass_fields__)
        if set(payload) - allowed:
            raise ContractError("ModelProfile contains unknown fields")
        data = dict(payload)
        data["capabilities"] = tuple(data.get("capabilities", ()))
        return cls(**data)


@dataclass(frozen=True, slots=True)
class ModelRegistrySnapshot:
    profiles: tuple[ModelProfile, ...]
    observed_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    schema_version: int = CONTRACT_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.profiles, (list, tuple)) or any(
            not isinstance(item, ModelProfile) for item in self.profiles
        ):
            raise ContractError("profiles must contain ModelProfile values")
        ids = [item.profile_id for item in self.profiles]
        if len(ids) != len(set(ids)):
            raise ContractError("model profile identifiers must be unique")
        object.__setattr__(self, "profiles", tuple(self.profiles))
        _timestamp(self.observed_at)
        _version(self.schema_version)

    def as_dict(self) -> dict[str, Any]:
        return {
            "profiles": [item.as_dict() for item in self.profiles],
            "observed_at": self.observed_at,
            "schema_version": self.schema_version,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "ModelRegistrySnapshot":
        if not isinstance(payload, dict):
            raise ContractError("ModelRegistrySnapshot payload must be an object")
        allowed = {"profiles", "observed_at", "schema_version"}
        if set(payload) - allowed:
            raise ContractError("ModelRegistrySnapshot contains unknown fields")
        profiles = payload.get("profiles", [])
        if not isinstance(profiles, list):
            raise ContractError("profiles must be a list")
        return cls(
            profiles=tuple(ModelProfile.from_dict(item) for item in profiles),
            observed_at=payload.get("observed_at", datetime.now(timezone.utc).isoformat()),
            schema_version=payload.get("schema_version", CONTRACT_VERSION),
        )


@dataclass(frozen=True, slots=True)
class SpecialistProfile:
    """Capability and safety contract for an on-demand specialist."""

    specialist_id: str
    display_name: str
    version: str
    role: str
    capabilities: tuple[str, ...]
    input_schema_versions: tuple[int, ...]
    output_schema_versions: tuple[int, ...]
    resource_requirements: ResourceRequirements = field(default_factory=ResourceRequirements)
    model_profile_id: str | None = None
    max_concurrency: int = 1
    requires_approval: bool = True
    schema_version: int = CONTRACT_VERSION

    def __post_init__(self) -> None:
        for name in ("specialist_id", "display_name", "version", "role"):
            _text(getattr(self, name), name, maximum=256)
        object.__setattr__(self, "capabilities", _strings(self.capabilities, "capabilities"))
        for name in ("input_schema_versions", "output_schema_versions"):
            values = getattr(self, name)
            if not isinstance(values, (list, tuple)) or not values or any(
                type(item) is not int or item != CONTRACT_VERSION for item in values
            ):
                raise ContractError(f"{name} must contain supported positive schema versions")
            object.__setattr__(self, name, tuple(values))
        if not isinstance(self.resource_requirements, ResourceRequirements):
            raise ContractError("resource_requirements must be ResourceRequirements")
        if self.model_profile_id is not None:
            _text(self.model_profile_id, "model_profile_id", maximum=256)
        _positive_int(self.max_concurrency, "max_concurrency")
        if self.max_concurrency > 16:
            raise ContractError("max_concurrency exceeds the supported safety ceiling")
        if type(self.requires_approval) is not bool:
            raise ContractError("requires_approval must be a boolean")
        _version(self.schema_version)

    def as_dict(self) -> dict[str, Any]:
        return {
            "specialist_id": self.specialist_id,
            "display_name": self.display_name,
            "version": self.version,
            "role": self.role,
            "capabilities": list(self.capabilities),
            "input_schema_versions": list(self.input_schema_versions),
            "output_schema_versions": list(self.output_schema_versions),
            "resource_requirements": self.resource_requirements.as_dict(),
            "model_profile_id": self.model_profile_id,
            "max_concurrency": self.max_concurrency,
            "requires_approval": self.requires_approval,
            "schema_version": self.schema_version,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "SpecialistProfile":
        if not isinstance(payload, dict):
            raise ContractError("SpecialistProfile payload must be an object")
        allowed = set(cls.__dataclass_fields__)
        if set(payload) - allowed:
            raise ContractError("SpecialistProfile contains unknown fields")
        data = dict(payload)
        data["capabilities"] = tuple(data.get("capabilities", ()))
        data["input_schema_versions"] = tuple(data.get("input_schema_versions", ()))
        data["output_schema_versions"] = tuple(data.get("output_schema_versions", ()))
        data["resource_requirements"] = ResourceRequirements.from_dict(
            data.get("resource_requirements", {})
        )
        return cls(**data)


@dataclass(frozen=True, slots=True)
class SpecialistRegistrySnapshot:
    specialists: tuple[SpecialistProfile, ...]
    observed_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    schema_version: int = CONTRACT_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.specialists, (list, tuple)) or any(
            not isinstance(item, SpecialistProfile) for item in self.specialists
        ):
            raise ContractError("specialists must contain SpecialistProfile values")
        ids = [item.specialist_id for item in self.specialists]
        if len(ids) != len(set(ids)):
            raise ContractError("specialist identifiers must be unique")
        object.__setattr__(self, "specialists", tuple(self.specialists))
        _timestamp(self.observed_at)
        _version(self.schema_version)

    def as_dict(self) -> dict[str, Any]:
        return {
            "specialists": [item.as_dict() for item in self.specialists],
            "observed_at": self.observed_at,
            "schema_version": self.schema_version,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "SpecialistRegistrySnapshot":
        if not isinstance(payload, dict):
            raise ContractError("SpecialistRegistrySnapshot payload must be an object")
        allowed = {"specialists", "observed_at", "schema_version"}
        if set(payload) - allowed:
            raise ContractError("SpecialistRegistrySnapshot contains unknown fields")
        specialists = payload.get("specialists", [])
        if not isinstance(specialists, list):
            raise ContractError("specialists must be a list")
        return cls(
            specialists=tuple(SpecialistProfile.from_dict(item) for item in specialists),
            observed_at=payload.get("observed_at", datetime.now(timezone.utc).isoformat()),
            schema_version=payload.get("schema_version", CONTRACT_VERSION),
        )
