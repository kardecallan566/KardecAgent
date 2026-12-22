export type CompletionKind = "keyword" | "symbol" | "file" | "import";

export interface EditorCompletion {
  label: string;
  insertText: string;
  detail: string;
  kind: CompletionKind;
}

export interface EditorDiagnostic {
  file: string;
  line: number;
  column: number;
  severity: "error" | "warning" | "info";
  code?: string;
  message: string;
  source: "json" | "ruff" | "eslint" | "jedi";
}

const KEYWORDS: Record<string, string[]> = {
  py: ["and", "as", "assert", "async", "await", "break", "class", "continue", "def", "del", "elif", "else", "except", "False", "finally", "for", "from", "global", "if", "import", "in", "is", "lambda", "None", "nonlocal", "not", "or", "pass", "raise", "return", "self", "True", "try", "while", "with", "yield", "print"],
  pyi: ["and", "as", "assert", "async", "await", "class", "def", "else", "False", "from", "if", "import", "None", "pass", "raise", "return", "self", "True", "try", "while", "with", "yield"],
  js: ["async", "await", "break", "case", "catch", "class", "const", "continue", "default", "else", "export", "extends", "false", "finally", "for", "from", "function", "if", "import", "let", "new", "null", "return", "super", "switch", "this", "throw", "true", "try", "typeof", "undefined", "var", "while", "console", "log"],
  jsx: ["async", "await", "class", "const", "export", "extends", "false", "function", "import", "let", "null", "return", "this", "true", "undefined", "useState", "useEffect", "useMemo", "useCallback", "console", "log"],
  ts: ["any", "async", "await", "boolean", "class", "const", "enum", "export", "extends", "false", "function", "implements", "import", "interface", "let", "never", "null", "number", "private", "protected", "public", "readonly", "return", "string", "true", "type", "undefined", "unknown", "useState", "useEffect", "Promise"],
  tsx: ["any", "async", "await", "boolean", "class", "const", "enum", "export", "extends", "false", "function", "implements", "import", "interface", "let", "never", "null", "number", "private", "protected", "public", "readonly", "return", "string", "true", "type", "undefined", "unknown", "useState", "useEffect", "useMemo", "Promise"],
  rs: ["as", "async", "await", "const", "crate", "else", "enum", "false", "fn", "for", "if", "impl", "let", "loop", "match", "mod", "mut", "pub", "return", "self", "Self", "static", "struct", "trait", "true", "type", "use", "where", "while"],
  go: ["break", "case", "chan", "const", "continue", "defer", "else", "fallthrough", "for", "func", "go", "if", "import", "interface", "map", "package", "range", "return", "select", "struct", "switch", "type", "var"],
};

const LANGUAGE_LABEL: Record<string, string> = {
  py: "Python", pyi: "Python", js: "JavaScript", jsx: "JavaScript/React",
  ts: "TypeScript", tsx: "TypeScript/React", rs: "Rust", go: "Go",
};

function normalizeProjectPath(file: string, projectRoot?: string): string {
  let normalized = file.replace(/\\/g, "/");
  if (projectRoot) {
    const root = projectRoot.replace(/\\/g, "/").replace(/\/$/, "");
    if (normalized.toLowerCase().startsWith((root + "/").toLowerCase())) {
      normalized = normalized.slice(root.length + 1);
    }
  }
  return normalized.replace(/^\.\//, "").replace(/^\/+/, "");
}

function pathContext(beforeCursor: string, extension: string): { prefix: string; start: number; pythonDotted: boolean } | null {
  const quoted = beforeCursor.match(/(?:\bfrom\s*|\bimport\s*|\brequire\s*\(\s*|\bimport\s*\(\s*)["']([^"']*)$/);
  if (quoted) {
    const prefix = quoted[1] || "";
    return { prefix, start: beforeCursor.length - prefix.length, pythonDotted: false };
  }
  if (extension === "py" || extension === "pyi") {
    const currentLine = beforeCursor.slice(beforeCursor.lastIndexOf("\n") + 1);
    const fromModule = currentLine.match(/^\s*from\s+([A-Za-z_][\w.]*)$/);
    const importedModule = currentLine.match(/^\s*import\s+([A-Za-z_][\w.]*)$/);
    const python = fromModule || importedModule;
    if (python && python[1]) {
      return { prefix: python[1], start: beforeCursor.length - python[1].length, pythonDotted: true };
    }
  }
  const path = beforeCursor.match(/[A-Za-z0-9_.$@-]*(?:[\\/][A-Za-z0-9_.$@-]*)+$/);
  if (path) {
    const prefix = path[0].replace(/\\/g, "/");
    return { prefix, start: beforeCursor.length - path[0].length, pythonDotted: false };
  }
  return null;
}

export function getEditorCompletions(
  source: string,
  extension: string,
  cursor: number,
  projectFiles: string[] = [],
  force = false,
  projectRoot?: string,
  currentFilePath?: string,
): { items: EditorCompletion[]; start: number; end: number } {
  const beforeCursor = source.slice(0, cursor);
  const ext = extension.toLowerCase();
  const context = pathContext(beforeCursor, ext);
  const identifierMatch = beforeCursor.match(/[A-Za-z_$][\w$]*$/);
  const prefix = context?.prefix ?? identifierMatch?.[0] ?? "";
  const start = context?.start ?? cursor - prefix.length;
  if (!force && prefix.length < 1) return { items: [], start, end: cursor };

  const language = LANGUAGE_LABEL[ext] || "Linguagem";
  const candidates = new Map<string, EditorCompletion>();
  const add = (item: EditorCompletion) => {
    if (!candidates.has(item.label)) candidates.set(item.label, item);
  };

  if (!context) {
    for (const keyword of KEYWORDS[ext] || []) {
      add({ label: keyword, insertText: keyword, detail: language + " · palavra-chave", kind: "keyword" });
    }
    const declarations = /\b(?:def|class|function|const|let|var|type|interface|enum|struct|fn|func)\s+([A-Za-z_$][\w$]*)/g;
    for (const match of source.matchAll(declarations)) {
      const name = match[1];
      if (name) add({ label: name, insertText: name, detail: "Símbolo declarado neste arquivo", kind: "symbol" });
    }
    for (const file of projectFiles) {
      if (/[\\/]$/.test(file)) continue;
      const relative = normalizeProjectPath(file, projectRoot);
      const name = relative.split("/").pop() || relative;
      const stem = name.replace(/\.[^.]+$/, "");
      if (stem) add({ label: stem, insertText: stem, detail: "Arquivo do projeto · " + relative, kind: "file" });
    }
  } else {
    const currentRelative = currentFilePath ? normalizeProjectPath(currentFilePath, projectRoot) : "";
    const currentDirectory = currentRelative.includes("/") ? currentRelative.slice(0, currentRelative.lastIndexOf("/")) : "";
    const relativeToCurrentFile = (target: string) => {
      if (!currentDirectory) return "./" + target;
      const from = currentDirectory.split("/").filter(Boolean);
      const to = target.split("/").filter(Boolean);
      let common = 0;
      while (common < from.length && common < to.length && from[common] === to[common]) common += 1;
      const parts = [...Array(from.length - common).fill(".."), ...to.slice(common)];
      return (parts.length && parts[0] === ".." ? "" : "./") + parts.join("/");
    };

    for (const entry of projectFiles) {
      const isDirectory = /[\\/]$/.test(entry);
      const relative = normalizeProjectPath(entry, projectRoot).replace(/\/$/, "");
      if (!relative || relative === currentRelative) continue;
      if (isDirectory) {
        const target = context.pythonDotted ? relative.replace(/\//g, ".") + "." : relativeToCurrentFile(relative) + "/";
        add({ label: target, insertText: target, detail: "Pasta do projeto · " + relative, kind: "file" });
        continue;
      }
      const basename = relative.split("/").pop() || relative;
      if (context.pythonDotted) {
        if (!/\.(?:py|pyi)$/i.test(basename) || basename.toLowerCase() === "__init__.py") continue;
      } else if (!/\.(?:[cm]?[jt]sx?|json)$/i.test(basename)) {
        continue;
      }
      const withoutExtension = context.pythonDotted
        ? relative.replace(/\.(?:py|pyi)$/i, "")
        : relative.replace(/\.(?:[cm]?[jt]sx?)$/i, "");
      const moduleFile = withoutExtension.split("/").pop() || withoutExtension;
      const moduleTarget = moduleFile.toLowerCase() === "index"
        ? withoutExtension.slice(0, Math.max(0, withoutExtension.lastIndexOf("/")))
        : withoutExtension;
      const resolvedModulePath = context.pythonDotted ? "" : relativeToCurrentFile(moduleTarget);
      const modulePath = context.pythonDotted
        ? moduleTarget.replace(/\//g, ".")
        : !moduleTarget && !resolvedModulePath.endsWith("/")
          ? resolvedModulePath + "/"
          : resolvedModulePath;
      if (!modulePath || modulePath === "./.") continue;
      add({ label: modulePath, insertText: modulePath, detail: "Módulo do projeto · " + relative, kind: "import" });
      const parts = relative.split("/");
      for (let index = 1; index < parts.length; index += 1) {
        const directory = parts.slice(0, index).join("/");
        const target = context.pythonDotted ? directory.replace(/\//g, ".") + "." : relativeToCurrentFile(directory) + "/";
        add({ label: target, insertText: target, detail: "Pasta do projeto · " + directory, kind: "file" });
      }
    }
  }

  const normalized = prefix.toLocaleLowerCase();
  const kindRank: Record<CompletionKind, number> = { symbol: 0, keyword: 1, file: 2, import: 3 };
  const items = [...candidates.values()]
    .filter(item => item.label.toLocaleLowerCase().startsWith(normalized) && (item.label.toLocaleLowerCase() !== normalized || item.kind === "import"))
    .sort((a, b) => kindRank[a.kind] - kindRank[b.kind] || a.label.localeCompare(b.label))
    .slice(0, 15);
  return { items, start, end: cursor };
}

export function getLiveEditorDiagnostics(
  source: string,
  extension: string,
  file: string,
): EditorDiagnostic[] {
  if (extension.toLowerCase() !== "json") return [];
  try {
    JSON.parse(source);
    return [];
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    const position = Number(message.match(/position\s+(\d+)/i)?.[1] ?? 0);
    const bounded = Math.max(0, Math.min(source.length, position));
    const before = source.slice(0, bounded);
    return [{
      file,
      line: before.split("\n").length,
      column: (before.length - before.lastIndexOf("\n")),
      severity: "error",
      code: "JSON",
      message,
      source: "json",
    }];
  }
}

export function parseToolDiagnostics(output: string, file: string): EditorDiagnostic[] {
  const diagnostics: EditorDiagnostic[] = [];
  const ruff = /^(.+?):(\d+):(\d+):\s+([A-Z]\d+)\s+(.+)$/gm;
  for (const match of output.matchAll(ruff)) {
    diagnostics.push({
      file: match[1] || file,
      line: Number(match[2]),
      column: Number(match[3]),
      severity: "warning",
      code: match[4],
      message: match[5],
      source: "ruff",
    });
  }
  const eslint = /^\s*(\d+):(\d+)\s+(error|warning)\s+(.+?)(?:\s{2,}([@\w./-]+))?\s*$/gm;
  for (const match of output.matchAll(eslint)) {
    diagnostics.push({
      file,
      line: Number(match[1]),
      column: Number(match[2]),
      severity: match[3] === "error" ? "error" : "warning",
      code: match[5],
      message: match[4],
      source: "eslint",
    });
  }
  return diagnostics.sort((a, b) => a.line - b.line || a.column - b.column);
}
