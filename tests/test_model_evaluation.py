from types import SimpleNamespace

from kardecagent.llm.evaluation import build_model_evaluation_profiles


def test_profiles_keep_task_scores_separate_and_do_not_create_global_ranking():
    results = [
        SimpleNamespace(model="qwen-small", case="planning", passed=True, elapsed_seconds=2.0, tokens_per_second=20),
        SimpleNamespace(model="qwen-small", case="planning", passed=False, elapsed_seconds=4.0, tokens_per_second=10),
        SimpleNamespace(model="qwen-small", case="coding", passed=True, elapsed_seconds=5.0, tokens_per_second=8),
        SimpleNamespace(model="deepseek", case="planning", passed=True, elapsed_seconds=1.0, tokens_per_second=30),
    ]

    profiles = build_model_evaluation_profiles(results)
    small = next(item for item in profiles if item.model == "qwen-small")

    planning = small.for_task("planning", suite="capability")
    coding = small.for_task("coding", suite="capability")

    assert planning.samples == 2
    assert planning.successes == 1
    assert planning.success_rate == 0.5
    assert planning.confidence == "medium"
    assert planning.mean_latency_seconds == 3.0
    assert coding.success_rate == 1.0
    assert coding.confidence == "low"
    assert small.as_dict()["overall_score"] is None


def test_agentic_profile_tracks_recovery_and_protocol_quality_separately():
    result = SimpleNamespace(
        model="qwen-coder",
        case="multi_file_feature",
        passed=True,
        elapsed_seconds=12.0,
        tokens_per_second=15.0,
        attempts=2,
        recovery_attempts=1,
        invalid_actions=1,
        tool_calls=5,
        first_attempt_passed=False,
    )

    profile = build_model_evaluation_profiles([result])[0]
    item = profile.for_task("multi_file_feature", suite="agentic")

    assert item.success_rate == 1.0
    assert item.recovery_rate == 1.0
    assert item.invalid_action_rate == 0.2
    assert item.first_attempt_success_rate == 0.0


def test_invalid_metrics_are_ignored_and_empty_input_is_safe():
    bad = SimpleNamespace(
        model="m",
        case="task",
        passed=True,
        elapsed_seconds=float("nan"),
        tokens_per_second=-1,
    )
    profile = build_model_evaluation_profiles([bad])[0]
    item = profile.for_task("task")

    assert item.mean_latency_seconds is None
    assert item.mean_tokens_per_second is None
    assert build_model_evaluation_profiles([]) == ()


def test_results_without_model_or_case_are_ignored():
    result = SimpleNamespace(model="", case="task", passed=True)
    assert build_model_evaluation_profiles([result]) == ()

def test_behavioral_probe_results_are_aggregated_as_separate_task_evidence():
    from kardecagent.llm.benchmark import BehavioralProbeResult

    results = [
        BehavioralProbeResult(
            model="local-model",
            probe="structured_json",
            task_type="structured_output",
            passed=True,
            elapsed_seconds=1.2,
            eval_tokens=24,
            tokens_per_second=20.0,
            response='{"ok": true}',
        ),
        BehavioralProbeResult(
            model="local-model",
            probe="tool_envelope_schema",
            task_type="tool_protocol",
            passed=False,
            elapsed_seconds=0.8,
            eval_tokens=12,
            tokens_per_second=15.0,
            response="invalid",
        ),
    ]

    profiles = build_model_evaluation_profiles(results)

    assert len(profiles) == 1
    assert profiles[0].for_task("structured_json", suite="behavioral").success_rate == 1.0
    assert profiles[0].for_task("tool_envelope_schema", suite="behavioral").success_rate == 0.0
    assert profiles[0].as_dict()["overall_score"] is None
