from types import SimpleNamespace

from kardecagent.agent.quality_intelligence import assess_validation_quality


def _event(checks, timestamp="2026-12-01T12:00:00+00:00"):
    return SimpleNamespace(
        event_type="verification",
        timestamp=timestamp,
        data={"verification": {"checks": checks}},
    )


def _check(kind="python_test", passed=True, **extra):
    return {
        "kind": kind,
        "working_directory": ".",
        "command": "python -m pytest",
        "available": True,
        "passed": passed,
        "status": "passed" if passed else "failed",
        **extra,
    }


def test_first_validation_has_no_baseline_and_reports_current_failure():
    result = assess_validation_quality([], {"checks": [_check(passed=False)]})

    assert result["baseline_available"] is False
    assert result["risk_level"] == "medium"
    assert result["new_failures"][0]["kind"] == "python_test"


def test_detects_regression_from_previous_pass():
    result = assess_validation_quality(
        [_event([_check(passed=True)])],
        {"checks": [_check(passed=False)]},
    )

    assert result["baseline_available"] is True
    assert result["risk_level"] == "high"
    assert len(result["regressions"]) == 1
    assert result["regressions"][0]["previous_status"] == "passed"
    assert result["regressions"][0]["current_status"] == "failed"


def test_detects_recovery_from_previous_failure():
    result = assess_validation_quality(
        [_event([_check(passed=False)])],
        {"checks": [_check(passed=True)]},
    )

    assert result["recoveries"][0]["kind"] == "python_test"
    assert result["regressions"] == []
    assert result["risk_level"] == "low"


def test_skipped_checks_are_not_counted_as_passes_or_regressions():
    previous = [_event([_check(passed=True)])]
    current = _check(passed=None, available=False, status="skipped")
    result = assess_validation_quality(previous, {"checks": [current]})

    assert result["regressions"] == []
    assert result["risk_level"] == "low"


def test_checks_are_compared_by_workspace_and_command():
    previous = [_event([_check(passed=True, working_directory="packages/api")])]
    current = _check(passed=False, working_directory="apps/web")
    result = assess_validation_quality(previous, {"checks": [current]})

    assert result["regressions"] == []
    assert len(result["new_failures"]) == 1
    assert len(result["removed_checks"]) == 1


def test_removed_validation_check_is_reported_as_coverage_risk():
    previous = [_event([_check(passed=True)])]
    result = assess_validation_quality(previous, {"checks": []})

    assert len(result["removed_checks"]) == 1
    assert result["risk_level"] == "medium"
    assert "coverage" in result["recommendation"]
