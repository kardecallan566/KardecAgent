# Static impact analysis

KardecAgent now provides a read-only Python impact-analysis primitive through
`kardecagent.project.impact_analysis.analyze_python_impact(project_root, changed_paths)`.

## What it does

- Builds a local module index from regular `.py` files under the supplied root.
- Parses imports with Python's AST without importing or executing project code.
- Resolves local absolute imports and package-relative imports.
- Walks the reverse dependency graph to identify direct and transitive dependents.
- Reports each affected path, dependency depth, chain, confidence and evidence.
- Reports syntax/source diagnostics separately instead of silently treating those
  files as successfully analyzed.

## Safety and bounds

- The supplied project root is the hard analysis boundary.
- Changed paths must be workspace-relative regular Python files.
- Symlinks are rejected for changed paths and excluded from traversal.
- Generated, vendor and environment directories are ignored.
- At most 5,000 Python files are scanned; source files larger than 2 MB are skipped.
- Analysis is read-only and never executes project code.

## Limitations

This first increment intentionally covers Python imports only. Dynamic imports,
reflection, runtime plugin registries, generated modules and references encoded
outside import statements are not inferred. External dependencies are not
reported as missing local files. The output is evidence of statically resolved
import relationships, not a guarantee that every runtime impact has been found.

The primitive is not yet wired to automatic edit approval or the Studio UI. A
subsequent integration should display the report before coordinated edits and
preserve explicit user approval for high-impact operations.


## JavaScript and TypeScript

The analyzer also exposes
`kardecagent.project.impact_analysis.analyze_javascript_impact(project_root, changed_paths)`.
It scans `.js`, `.jsx`, `.ts`, `.tsx`, `.mjs`, `.cjs`, `.mts` and
`.cts` files and recognizes static relative imports, re-exports, CommonJS
`require()` and literal dynamic `import()`. Extensionless imports and common
`index.*` resolution are supported.

Bare package imports, TypeScript path aliases, computed dynamic imports and
runtime-generated references are intentionally not guessed. This lightweight
parser is lexical rather than a full JavaScript/TypeScript compiler, so complex
syntax should be treated as potentially incomplete evidence. As with Python,
the analyzer is read-only, bounded, and restricted to the supplied root.
