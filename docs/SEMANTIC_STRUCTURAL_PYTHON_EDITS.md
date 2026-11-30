# Semantic and structural Python edits

## Scope

This milestone extends the safe file-editing microtask path beyond literal line operations:

- Remove one uniquely named Python function, async function, method or class using AST-derived source ranges.\n- Insert one new top-level function/class before or after a uniquely named top-level AST anchor, using one user-supplied fenced definition.
- Replace one uniquely named top-level Python function or class using exactly one fenced Python source block supplied by the user.
- Include decorators in the selected source span.
- Parse the source before preparing an operation and parse the complete resulting file before approval.
- Re-check the SHA-256 snapshot, symbol identity, source span and insertion anchor after approval.
- Read the final file back and parse it again before recording completion.

## Safety boundary

Every operation remains one-file, deterministic, and approval-gated. No inserted or replacement code is executed. The implementation rejects ambiguous duplicate symbol names, mismatched replacement names, malformed snippets, unsupported nested replacements, syntax-invalid results, and any concurrent file change. Existing unrelated source is retained by replacing only the AST-derived line span.

## Current limitations

This is an incremental semantic editing foundation, not a complete refactoring engine. Structural replacement and insertion are currently limited to one top-level function/class and a single fenced Python block. Multi-file symbol rename, imports-aware refactors, arbitrary block movement, and multiple simultaneous edits remain separate roadmap items. The Studio's Jedi rename preview remains the appropriate existing workflow for cross-file symbol renames.

## Verification

The regression suite covers decorated function removal, duplicate-name rejection, explicit approval, concurrent edits, syntax validation, valid replacement snippets, mismatched names, invalid syntax, insertion before/after anchors, duplicate symbol rejection, and deterministic plan persistence.
