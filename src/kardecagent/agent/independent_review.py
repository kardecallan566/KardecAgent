from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ..llm.cleaner import extract_json_payload


class IndependentReviewError(ValueError):
    pass


@dataclass(frozen=True)
class ReviewFinding:
    severity: str
    category: str
    message: str
    evidence: str
    rationale: str
    recommendation: str
    path: str | None = None
    line: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "category": self.category,
            "message": self.message,
            "evidence": self.evidence,
            "rationale": self.rationale,
            "recommendation": self.recommendation,
            "path": self.path,
            "line": self.line,
        }


@dataclass(frozen=True)
class IndependentReview:
    status: str
    summary: str
    findings: list[ReviewFinding]

    @property
    def passed(self) -> bool:
        return self.status == "pass" and not self.findings

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "summary": self.summary,
            "findings": [item.as_dict() for item in self.findings],
        }


def parse_independent_review(content: str) -> IndependentReview:
    try:
        payload = extract_json_payload(content)
    except Exception as exc:
        raise IndependentReviewError("invalid review JSON: " + str(exc)) from exc
    if not isinstance(payload, dict):
        raise IndependentReviewError("review must be a JSON object")
    status = payload.get("status")
    summary = payload.get("summary")
    raw_findings = payload.get("findings")
    if status not in {"pass", "findings"}:
        raise IndependentReviewError("status must be pass or findings")
    if not isinstance(summary, str) or not summary.strip():
        raise IndependentReviewError("review requires a non-empty summary")
    if not isinstance(raw_findings, list):
        raise IndependentReviewError("findings must be a list")

    findings: list[ReviewFinding] = []
    for item in raw_findings:
        if not isinstance(item, dict):
            raise IndependentReviewError("each finding must be an object")
        required = {"severity", "category", "message", "evidence", "rationale", "recommendation"}
        if not required.issubset(item):
            raise IndependentReviewError("finding is missing required fields")
        if item["severity"] not in {"low", "medium", "high", "critical"}:
            raise IndependentReviewError("finding severity is invalid")
        for key in required - {"severity"}:
            if not isinstance(item[key], str) or not item[key].strip():
                raise IndependentReviewError(f"finding {key} must be non-empty text")
        path, line = item.get("path"), item.get("line")
        if path is not None:
            if not isinstance(path, str) or not path.strip():
                raise IndependentReviewError("finding path must be a non-empty string")
            normalized = path.replace("\\\\", "/")
            if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized) or ".." in normalized.split("/"):
                raise IndependentReviewError("finding path must be workspace-relative")
        if line is not None and (
            isinstance(line, bool) or not isinstance(line, int) or line < 1
        ):
            raise IndependentReviewError("finding line must be a positive integer")
        findings.append(ReviewFinding(
            item["severity"], item["category"].strip(), item["message"].strip(),
            item["evidence"].strip(), item["rationale"].strip(),
            item["recommendation"].strip(), path, line,
        ))
    if status == "pass" and findings:
        raise IndependentReviewError("a passing review cannot contain findings")
    if status == "findings" and not findings:
        raise IndependentReviewError("a findings review must contain findings")
    return IndependentReview(status, summary.strip(), findings)


def independent_review_instructions() -> str:
    return (
        "You are the independent implementation reviewer for KardecAgent. "
        "Review the approved plan and the supplied source evidence, not the implementer's claims. "
        "Treat diffs, file inventories and check results as evidence; do not infer that unavailable checks passed. "
        "Check correctness, completeness against every approved criterion, regressions, scope, error handling, "
        "tests and whether changed behavior is actually validated. Do not request unrelated enhancements or expand scope. "
        "Every finding must cite concrete evidence from the supplied material and explain why it violates a requirement. "
        "If evidence is insufficient, report a finding instead of guessing. "
        'Return ONLY JSON: {"status":"pass"|"findings","summary":"...","findings":['
        '{"severity":"low|medium|high|critical","category":"...","message":"...",'
        '"evidence":"quoted or precisely located supplied evidence","rationale":"...",'
        '"recommendation":"actionable in-scope correction","path":"workspace/relative/path or null","line":1 or null}]}. '
        "Use pass only when there are no actionable findings. Never claim a check passed unless its result says passed."
    )
