# Post-edit validation

The agent performs a read-only, changed-file validation pass during completion
verification. The pass consumes the file paths recorded by the task journal;
it does not trust paths supplied by model prose and does not execute changed
programs.

## Built-in checks

- Python source (.py, .pyi): UTF-8 decoding and Python AST parsing.
- JSON (.json): standard-library JSON parsing.
- TOML (.toml): standard-library TOML parsing.

A parser error is a verification failure and blocks successful completion.
Unsupported file types are reported as skipped with an explanation. A skipped
check is never represented as passed and does not count as available evidence.
When no built-in parser applies, the normal project test/type/lint/build checks
remain responsible for the available validation evidence.

Deleted files are excluded from syntax parsing; their deletion remains covered
by the existing workspace fingerprint and transaction verification.

## Safety boundaries

- No changed program is imported, evaluated, or executed.
- No dependency is installed and no shell command is constructed from a file path.
- Workspace traversal, symlinks, non-regular files, invalid UTF-8, and parse
  errors fail closed.
- Results are attached to the execution verification report per file, including
  passed, failed, and skipped counts.
- This pass complements rather than replaces project tests, type checks, lint,
  builds, security checks, and independent review.