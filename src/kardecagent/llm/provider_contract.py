from __future__ import annotations

"""Small provider response contracts shared by every chat adapter."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


class ProviderContractError(RuntimeError):
    """A provider returned a response that violates KardecAgent's chat contract."""


@dataclass(frozen=True, slots=True)
class ProviderContractReport:
    provider: str
    model: str
    passed: bool
    checks: tuple[str, ...]
    failures: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "passed": self.passed,
            "checks": list(self.checks),
            "failures": list(self.failures),
        }


def inspect_chat_response(response: Any, *, provider: str, model: str) -> ProviderContractReport:
    """Inspect the normalized response shape without depending on provider SDK types."""
    checks: list[str] = []
    failures: list[str] = []
    content = getattr(response, "content", None)
    if isinstance(content, str):
        checks.append("content_is_text")
        if content.strip():
            checks.append("content_is_non_empty")
        else:
            failures.append("content_is_empty")
    else:
        failures.append("content_is_not_text")

    raw = getattr(response, "raw", None)
    if raw is None or isinstance(raw, Mapping):
        checks.append("raw_metadata_is_mapping_or_absent")
    else:
        failures.append("raw_metadata_is_not_mapping")

    return ProviderContractReport(
        provider=provider,
        model=model,
        passed=not failures,
        checks=tuple(checks),
        failures=tuple(failures),
    )


def validate_chat_response(response: Any, *, provider: str, model: str) -> Any:
    """Return a valid response unchanged, otherwise raise a diagnostic contract error."""
    report = inspect_chat_response(response, provider=provider, model=model)
    if not report.passed:
        raise ProviderContractError(
            f"{provider} model {model!r} violated the chat response contract: "
            + ", ".join(report.failures)
        )
    return response
