# Evidence-based Per-task Model Recommendations

The recommendation layer consumes per-task evaluation profiles and produces an advisory suggestion. It does not change the active model or bypass the existing model-switch approval callback.

A recommendation is emitted only when:
- The current model has at least five samples for the exact task and suite, with high confidence.
- A candidate also has at least five samples and high confidence for that same task and suite.
- The candidate reaches at least the configured minimum success rate (default 80%).
- The candidate improves observed success rate over the current model by at least ten percentage points.

Success rate is the primary comparison. Latency is only a tie-breaker between equally successful candidates; speed cannot compensate for weaker correctness. Results from planning cannot be used to justify a coding recommendation, and behavioral evidence is kept distinct from capability and agentic suites.

The result includes both sample counts, observed rates, confidence, rationale, and `requires_approval=true`. No recommendation is produced when the current model lacks a reliable baseline. Callers must present the suggestion and obtain explicit user approval before requesting a model switch.
