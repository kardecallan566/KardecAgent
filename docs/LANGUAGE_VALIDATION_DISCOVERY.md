# Language-aware validation discovery

The completion verifier supplements project-defined scripts with a bounded set
of language-specific checks when the corresponding tool is already installed.

## Discovery rules

- TypeScript: use `tsc --noEmit` only when `tsconfig.json` exists, `tsc` is
  available on PATH, and the project does not define its own typecheck script.
- JavaScript: use `eslint .` only when an ESLint configuration and executable
  are both present and the project does not define its own lint script.
- Python: use Ruff or mypy only when the corresponding project configuration
  and executable are both present; project-defined checks take precedence.
- Rust: use `cargo check --offline` and `cargo test --offline` when Cargo.toml
  and Cargo are present. Add `cargo fmt --all -- --check` only when rustfmt is
  installed.

Commands are fixed templates and execute through the existing argv-only
terminal policy (`shell=False`). Discovery never installs packages, invokes
network access, or evaluates arbitrary project scripts. Cargo checks use
`--offline` to prevent dependency downloads.

Every discovered command is reported as a distinct language check. Missing
tools are omitted and remain unavailable rather than being reported as passed.
Existing package scripts are not repeated by the fallback discovery layer.

## Boundaries

This initial registry discovers root-level manifests and configuration files.
Nested package workspaces and per-directory monorepo orchestration remain a
future extension; this pass does not claim that every nested language project
has been checked.

## Monorepos e workspaces aninhados

A descoberta percorre o workspace principal e projetos aninhados com manifests `package.json`, `pyproject.toml`, `requirements.txt` ou `Cargo.toml`. Cada validador é executado com o diretório de trabalho do projeto correspondente, e o relatório inclui `working_directory` para identificar a origem do check.

A varredura é limitada a cinco níveis e 2.000 diretórios, não segue symlinks e ignora diretórios gerados ou de dependências (por exemplo `node_modules`, `.venv`, `target`, `dist` e `build`). O diretório raiz continua sendo considerado mesmo sem manifest. Scripts existentes do projeto têm prioridade para evitar duplicação de validações. Não há instalação de dependências nem acesso à rede; checks Cargo permanecem em modo offline.
