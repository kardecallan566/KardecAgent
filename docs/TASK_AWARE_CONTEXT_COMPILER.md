# Task-aware Context Compiler

## Purpose

The Context Compiler turns explicit Core task metadata into deterministic source budgets before an Ollama request. It complements the model capability profile and context-window budget; it does not replace either.

## Supported task classes

- `conversation`: retain more recent conversational context.
- `planning`: allocate more space to project structure and native skill metadata.
- `coding`: prioritize ranked project files and implementation guidance.
- `debugging`: prioritize project files and enough recent history to preserve the failure sequence.
- `testing`: prioritize relevant project files and testing guidance.
- `review`: prioritize changed-project context and evidence.
- `security_review`: prioritize project context while keeping history and optional skills tightly bounded.

Task classes are supplied by internal message metadata (`kardecagent_task_type`). The compiler deliberately does not guess task type from natural-language prompt text, model names, file extensions, or model size. Missing or invalid metadata selects the conservative `conversation` policy.

## Preservation guarantees

Task shares apply only to optional `project_files`, `conversation_history`, and `available_skills` lists. The compiler does not trim system policy, the latest user request, approved plans, completion criteria, tool evidence, project memory, project brief, project map, or active-editor context. Existing ephemeral-message trimming remains separately constrained to explicitly marked non-canonical messages.

The metadata key is removed before the request is sent to Ollama. Telemetry records the selected task type, metadata provenance, source shares, and compiled source budgets.

## Current integration

Planning, decomposition, implementation execution, independent review, and security review requests are explicitly annotated at their Core call sites. The compiler is deterministic and model-agnostic; Ollama applies the resulting source budgets using the existing token measurement and preservation rules.

## Validation and limitations

Unit tests cover explicit metadata normalization, invalid/missing metadata fallback, per-task allocation differences, bounded budgets, telemetry, and metadata stripping. These tests do not prove that the allocation weights are optimal for Qwen, LFM, DeepSeek, or other local models. Those weights must be calibrated with the local behavioral benchmark suite and real task outcomes before adaptive routing relies on them.
