# Per-task local model evaluation

The evaluation layer consumes results from KardecAgent's existing local capability and agentic coding benchmarks. It aggregates trials by exact model identity, suite and task, and deliberately does not produce a single global score.

Each task observation records sample count, successes, success rate, confidence tier, mean latency and mean generation throughput. Agentic runs additionally report whether recovery was needed, invalid-action rate and first-attempt success. An agentic execution with several repair attempts remains one benchmark sample; internal retries are diagnostics, not extra successful samples.

Confidence is low for one sample, medium for two to four samples, and high for five or more. These thresholds are descriptive rather than statistical confidence intervals. Consumers must retain sample counts and must not treat low-sample results as reliable model guarantees.

Use `build_model_evaluation_profiles(results)` to aggregate benchmark result objects. Profiles serialize to JSON-friendly dictionaries and explicitly return `overall_score: null` to discourage misleading cross-task rankings.

This layer only summarizes local benchmark evidence. It does not run models, select providers, switch models, infer untested abilities, or bypass user approval.
