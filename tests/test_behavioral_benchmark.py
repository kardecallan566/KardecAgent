from kardecagent.llm.benchmark import (
    BehavioralBenchmarkCache,
    BehavioralProbe,
    behavioral_probes,
    run_behavioral_benchmark,
)


class FakeResponse:
    def __init__(self, content):
        self.content = content
        self.raw = {"eval_count": 12, "eval_duration": 2_000_000_000}


class FakeClient:
    model = "fake-local:1b"
    model_digest = "sha256:abc123"

    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.calls = 0

    def server_version(self):
        return "0.6.2"

    def chat(self, messages, *, temperature=0.0):
        self.calls += 1
        if self.responses:
            value = self.responses.pop(0)
            if isinstance(value, Exception):
                raise value
            return FakeResponse(value)
        return FakeResponse('{"ok": true, "count": 3}')


def test_behavioral_probe_suite_is_non_mutating_and_covers_core_skills():
    probes = behavioral_probes()
    names = {probe.name for probe in probes}

    assert {
        "structured_json",
        "instruction_following",
        "tool_envelope_schema",
        "planning_decomposition",
        "context_retention",
    } <= names
    assert all(callable(probe.validator) for probe in probes)


def test_behavioral_benchmark_records_observed_results_and_metrics():
    client = FakeClient([
        '{"ok": true, "count": 3}',
        "KARDEC_OK_731",
        '{"tool": "read_file", "arguments": {"path": "src/example.py"}}',
        "1. Inspect inputs\n2. Validate values\n3. Add tests",
        "KARDEC_CONTEXT_SENTINEL_7F3A",
    ])

    report = run_behavioral_benchmark(client)

    assert len(report.results) == 5
    assert all(result.passed for result in report.results)
    assert report.success_rate == 1.0
    assert report.model_digest == "sha256:abc123"
    assert report.runtime_version == "0.6.2"
    assert report.cache_hit is False
    assert all(result.eval_tokens == 12 for result in report.results)
    assert all(result.tokens_per_second == 6.0 for result in report.results)
    assert client.calls == 5


def test_behavioral_benchmark_tool_probe_only_checks_format_and_never_executes():
    client = FakeClient([
        '{"tool": "read_file", "arguments": {"path": "src/example.py"}}'
    ])
    probe = tuple(p for p in behavioral_probes() if p.name == "tool_envelope_schema")

    report = run_behavioral_benchmark(client, probes=probe)

    assert report.results[0].passed is True
    assert client.calls == 1


def test_behavioral_benchmark_captures_invalid_output_and_model_errors():
    probes = (
        BehavioralProbe(
            name="valid_json",
            task_type="structured_output",
            system_prompt="Return JSON.",
            prompt="Return an object.",
            validator=lambda text: text.startswith("{"),
        ),
        BehavioralProbe(
            name="model_error",
            task_type="coding",
            system_prompt="Return code.",
            prompt="Write code.",
            validator=bool,
        ),
    )
    client = FakeClient(["not-json", RuntimeError("model unavailable")])

    report = run_behavioral_benchmark(client, probes=probes)

    assert report.results[0].passed is False
    assert report.results[0].error == ""
    assert report.results[1].passed is False
    assert "model unavailable" in report.results[1].error


def test_behavioral_cache_reuses_evidence_until_ttl_expires():
    cache = BehavioralBenchmarkCache()
    probe = (
        BehavioralProbe(
            name="single",
            task_type="instruction_following",
            system_prompt="Exact.",
            prompt="Say yes.",
            validator=lambda text: text == "yes",
        ),
    )
    client = FakeClient(["yes"])
    first = run_behavioral_benchmark(
        client, probes=probe, cache=cache, ttl_seconds=60, now=100
    )
    cached = run_behavioral_benchmark(
        client, probes=probe, cache=cache, ttl_seconds=60, now=120
    )
    expired = run_behavioral_benchmark(
        client, probes=probe, cache=cache, ttl_seconds=60, now=161
    )

    assert first.cache_hit is False
    assert cached.cache_hit is True
    assert expired.cache_hit is False
    assert client.calls == 2


def test_behavioral_cache_key_changes_when_model_digest_or_runtime_changes():
    probe = (
        BehavioralProbe(
            name="single",
            task_type="instruction_following",
            system_prompt="Exact.",
            prompt="Say yes.",
            validator=lambda text: text == "yes",
        ),
    )
    cache = BehavioralBenchmarkCache()
    client = FakeClient(["yes", "yes", "yes"])
    run_behavioral_benchmark(
        client, probes=probe, cache=cache, model_digest="digest-a",
        runtime_version="0.6.2", now=10,
    )
    digest_changed = run_behavioral_benchmark(
        client, probes=probe, cache=cache, model_digest="digest-b",
        runtime_version="0.6.2", now=11,
    )
    runtime_changed = run_behavioral_benchmark(
        client, probes=probe, cache=cache, model_digest="digest-b",
        runtime_version="0.6.3", now=12,
    )

    assert digest_changed.cache_hit is False
    assert runtime_changed.cache_hit is False
    assert client.calls == 3


def test_behavioral_benchmark_unknown_digest_stays_unknown():
    class NoDigestClient(FakeClient):
        model_digest = None

    client = NoDigestClient(["yes"])
    probe = (
        BehavioralProbe(
            name="single",
            task_type="instruction_following",
            system_prompt="Exact.",
            prompt="Say yes.",
            validator=lambda text: text == "yes",
        ),
    )

    report = run_behavioral_benchmark(client, probes=probe)

    assert report.model_digest is None


def test_behavioral_benchmark_discovers_digest_from_ollama_client():
    class ManifestClient(FakeClient):
        model_digest = None

        def get_model_digest(self):
            return "sha256:from-manifest"

    client = ManifestClient(["yes"])
    probe = (
        BehavioralProbe(
            name="single",
            task_type="instruction_following",
            system_prompt="Exact.",
            prompt="Say yes.",
            validator=lambda text: text == "yes",
        ),
    )

    report = run_behavioral_benchmark(client, probes=probe)

    assert report.model_digest == "sha256:from-manifest"
