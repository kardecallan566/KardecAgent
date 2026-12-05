from __future__ import annotations

from typing import Any, Iterable


def _check_key(check: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(check.get("kind") or "unknown"),
        str(check.get("working_directory") or "."),
        str(check.get("command") or ""),
    )


def _status(check: dict[str, Any]) -> str:
    if check.get("available") is False or check.get("status") == "skipped":
        return "skipped"
    if check.get("passed") is True or check.get("status") == "passed":
        return "passed"
    if check.get("passed") is False or check.get("status") == "failed":
        return "failed"
    return "unknown"


def assess_validation_quality(
    previous_events: Iterable[Any],
    current_report: dict[str, Any],
) -> dict[str, Any]:
    """Compare the current validation report with the latest earlier run.

    This is deterministic evidence analysis: it does not infer root causes,
    execute checks, or treat skipped/unknown checks as successful.
    """
    baseline = None
    baseline_timestamp = None
    for event in reversed(list(previous_events)[-500:]):
        if getattr(event, "event_type", None) != "verification":
            continue
        data = getattr(event, "data", {})
        report = data.get("verification") if isinstance(data, dict) else None
        if isinstance(report, dict) and isinstance(report.get("checks"), list):
            baseline = report
            baseline_timestamp = getattr(event, "timestamp", None)
            break

    current_checks = current_report.get("checks", [])
    if not isinstance(current_checks, list):
        current_checks = []
    current = {
        _check_key(item): item
        for item in current_checks
        if isinstance(item, dict)
    }

    if baseline is None:
        failed = [
            {"kind": key[0], "working_directory": key[1], "command": key[2]}
            for key, check in current.items() if _status(check) == "failed"
        ]
        return {
            "available": True,
            "baseline_available": False,
            "baseline_timestamp": None,
            "regressions": [],
            "recoveries": [],
            "new_failures": failed,
            "removed_checks": [],
            "risk_level": "medium" if failed else "unknown",
            "recommendation": (
                "Inspect failed checks before accepting this result."
                if failed else "Run another validation to establish a comparable baseline."
            ),
        }

    old_checks = baseline.get("checks", [])
    old = {
        _check_key(item): item
        for item in old_checks
        if isinstance(item, dict)
    }
    regressions = []
    recoveries = []
    new_failures = []
    for key, check in current.items():
        now = _status(check)
        before = _status(old[key]) if key in old else "unknown"
        item = {
            "kind": key[0],
            "working_directory": key[1],
            "command": key[2],
            "previous_status": before,
            "current_status": now,
        }
        if before == "passed" and now == "failed":
            regressions.append(item)
        elif before == "failed" and now == "passed":
            recoveries.append(item)
        elif before in {"unknown", "skipped"} and now == "failed":
            new_failures.append(item)

    removed = [
        {"kind": key[0], "working_directory": key[1], "command": key[2]}
        for key in old.keys() - current.keys()
    ]
    regressions.sort(key=lambda item: (item["working_directory"], item["kind"], item["command"]))
    recoveries.sort(key=lambda item: (item["working_directory"], item["kind"], item["command"]))
    new_failures.sort(key=lambda item: (item["working_directory"], item["kind"], item["command"]))
    removed.sort(key=lambda item: (item["working_directory"], item["kind"], item["command"]))

    if regressions:
        risk = "high"
        recommendation = "Resolve validation regressions before accepting the change."
    elif new_failures:
        risk = "medium"
        recommendation = "Investigate newly failing checks; no previous passing baseline exists for them."
    elif removed:
        risk = "medium"
        recommendation = "Review removed checks to confirm validation coverage was not unintentionally reduced."
    elif any(_status(item) == "failed" for item in current.values()):
        risk = "medium"
        recommendation = "Review current failed checks; the previous run does not prove these are regressions."
    else:
        risk = "low"
        recommendation = "No validation regression was detected against the latest recorded baseline."

    return {
        "available": True,
        "baseline_available": True,
        "baseline_timestamp": baseline_timestamp,
        "regressions": regressions,
        "recoveries": recoveries,
        "new_failures": new_failures,
        "removed_checks": removed,
        "risk_level": risk,
        "recommendation": recommendation,
    }
