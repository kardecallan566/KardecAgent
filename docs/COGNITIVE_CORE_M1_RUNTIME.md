# Cognitive Core M1 — facade, supervisor and completion authority

## Runtime path

`CognitiveCore` is the stable goal-oriented entry point. It normalizes a
`GoalRequest`, asks the deterministic `DecisionEngine` for the initial execute
decision, delegates exactly once to `AgentLoopAdapter`, and receives the existing
`TaskState`. It then projects a `TaskAggregate` and runs independent completion
verification before producing a final decision.

`AgentLoop` remains the sole executor during this migration. The facade does not
create a parallel plan engine, duplicate task store, or new model-selection path.

## Components

- `GoalManager`: validates project root, normalizes goal and builds a typed
  aggregate projection from TaskState/TaskBoard events.
- `DecisionEngine`: deterministic policy for execute, delegate, decompose,
  investigate, wait, request_approval, recover and finish. Initial M1 routing
  activates execute/recover/investigate/finish; remaining actions are explicit
  extension points for later supervisor cycles.
- `TaskSupervisor`: implements an initial observe → decide → act → verify cycle
  around the legacy runner and returns decisions with the result.
- `CompletionVerifier`: refuses FINISH unless the task reached VERIFIED then
  COMPLETED and the latest structured verification contains available, passing
  checks with no failed summary.
- `ProgressEvaluator`: derives completed steps/subtasks and progress only from
  observed events. Unknown totals and ratios remain null instead of being guessed.
- `AgentLoopAdapter`: forwards the existing execution API without altering
  approvals, callbacks, model-switch policy or recovery behavior.

## Non-negotiable invariants

1. A status string or LLM-generated completion claim cannot authorize FINISH.
2. A completed task without structured verification is returned as unverified.
3. A failed task remains failed and is routed to bounded recovery; this facade
   does not run a second recovery loop.
4. Existing model-switch approval callbacks pass through unchanged.
5. Only one AgentLoop invocation is made per goal in this M1 slice.
6. TaskState, TaskBoard, TaskStore and TaskJournal remain authoritative.

## Follow-up M1 slices

- Integrate the facade into the Conversation Gateway as an adapter, behind a
  compatibility flag and parity tests.
- Expand TaskSupervisor to bounded multi-cycle decisions for resource waits,
  decomposition and recovery, without replaying completed operations.
- Move plan review and progress evaluation behind Core-owned interfaces.
- Promote CompletionVerifier evidence references to persistent journal records.
