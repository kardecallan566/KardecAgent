import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const source = await readFile(new URL("../src/editor/intelligence.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const moduleUrl = "data:text/javascript;base64," + Buffer.from(compiled, "utf8").toString("base64");
const { getEditorCompletions } = await import(moduleUrl);

test("keeps ordinary one-character keyword completion", () => {
  const result = getEditorCompletions("c", "ts", 1);
  assert.ok(result.items.some(item => item.label === "const" && item.kind === "keyword"));
  assert.equal(result.start, 0);
  assert.equal(result.end, 1);
});

test("offers extensionless JavaScript/TypeScript imports relative to the open file", () => {
  const files = [
    "C:/workspace/src/utils.ts",
    "C:/workspace/src/index.ts",
    "C:/workspace/src/nested/index.ts",
    "C:/workspace/src/config.json",
    "C:/workspace/src/README.md",
  ];
  const sourceText = 'import "./';
  const result = getEditorCompletions(sourceText, "ts", sourceText.length, files, false, "C:/workspace", "C:/workspace/src/app.ts");
  assert.ok(result.items.some(item => item.label === "./utils" && item.kind === "import"));
  assert.ok(result.items.some(item => item.label === "./nested" && item.kind === "import"));
  assert.ok(!result.items.some(item => item.label.toLowerCase().includes("readme")));
  assert.ok(result.items.some(item => item.label === "./config.json"));
});

test("resolves a workspace-root index from a nested file", () => {
  const sourceText = 'import "../';
  const result = getEditorCompletions(sourceText, "ts", sourceText.length, ["C:/workspace/index.ts"], false, "C:/workspace", "C:/workspace/src/app.ts");
  assert.ok(result.items.some(item => item.label === "../" && item.kind === "import"));
});

test("offers Python modules in dotted notation and hides __init__.py", () => {
  const files = [
    "/workspace/pkg/__init__.py",
    "/workspace/pkg/models.py",
    "/workspace/pkg/tools.pyi",
    "/workspace/pkg/notes.md",
  ];
  const sourceText = "from pkg.";
  const result = getEditorCompletions(sourceText, "py", sourceText.length, files, false, "/workspace", "/workspace/main.py");
  assert.ok(result.items.some(item => item.label === "pkg.models" && item.kind === "import"));
  assert.ok(result.items.some(item => item.label === "pkg.tools" && item.kind === "import"));
  assert.ok(!result.items.some(item => item.label.includes("__init__")));
  assert.ok(!result.items.some(item => item.label.includes("notes")));
});

test("preserves explicit Ctrl+Space completion when the prefix is empty", () => {
  const result = getEditorCompletions("", "py", 0, [], true);
  assert.ok(result.items.some(item => item.label === "def"));
});
