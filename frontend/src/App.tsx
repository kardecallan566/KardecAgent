import { type ReactNode, useEffect, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";
import type { RuntimeLimits, RuntimePlanStep, RuntimeSubtask } from "./types/runtime";
import { getEditorCompletions, getLiveEditorDiagnostics, parseToolDiagnostics, type EditorCompletion, type EditorDiagnostic } from "./editor/intelligence";
import {
  Activity, Bot, CheckCircle2, ChevronDown, ChevronRight, CircleDot, WandSparkles, Copy, Github, Plug,
  Clock3, FileCode2, Files, Folder, FolderOpen, GitBranch,
  ListTodo, Plus, Search, ShieldCheck, Workflow, Save,
  Zap, GitFork, Circle, AlertCircle, Settings, Wifi, RefreshCw, X, CheckCircle, Play, FilePlus2, FolderPlus, Terminal, Send, Square, IndentIncrease
} from "lucide-react";
import { Mentions, Suggestions, toRelative } from "./studio/mentions";
import { DashboardLauncher, DatabaseLauncher } from "./studio/insights";
import { EvaluationLauncher } from "./studio/evaluation";
import { UndoPanel } from "./studio/undo";
import { LiveChangeBar, firstChangedLine, type LiveChange } from "./studio/live";
import { buildErrorReport, isErrorEvent, redact } from "./studio/report";
import { FileFilter, GitHubConnect, McpEditor, SearchBox, matches } from "./studio/ui";

type NavItem = "explorer" | "projects" | "agent" | "tasks" | "approvals" | "activity" | "skills" | "github" | "apps";
type SkillLearningProposal = {
  proposal_id: string;
  kind: "improve_skill" | "create_skill";
  skill_id: string;
  title: string;
  reason: string;
  attempts: number;
  not_verified: number;
  evidence_task_ids: string[];
  draft_manifest: { id: string; name: string; description: string; version: string; tags: string[]; dependencies: string[] };
  draft_instructions: string | null;
};
type SkillLearningReport = {
  tasks_analyzed: number;
  analysis_limit: number;
  metrics: Array<{ skill_id: string; attempts: number; verified_successes: number; not_verified: number; verified_success_rate: number | null; last_used_at: string | null }>;
  proposals: SkillLearningProposal[];
  proposals_are_drafts: boolean;
  auto_changes: boolean;
};
type StudioSettings = {
  ollamaUrl: string; model: string; fastModel: string; modelRoutingEnabled: boolean; cognitiveBrainEnabled: boolean; cognitiveBrainModel: string; timeout: number; pythonPath: string; autoStartCore: boolean;
  editorFontSize: number; editorFontFamily: string; lineHeight: number; tabSize: number; wordWrap: boolean; showLineNumbers: boolean;
  shell: "powershell" | "cmd"; terminalFontSize: number;
  uiTheme: "dark" | "midnight" | "light"; uiFontFamily: string; uiFontSize: number; accentColor: "violet" | "cyan" | "blue" | "green";
  confirmBeforeTaskRemoval: boolean; showWorkspaceOverview: boolean;
  contextWindow: number; maxIterations: number; requireTests: "plan" | "strict" | "0"; strictSteps: boolean; autoBuiltinSkills: boolean; autoSave: boolean; smokeRun: boolean;
};
type SettingsSection = "agent" | "core" | "intelligence" | "apps" | "editor" | "appearance" | "terminal" | "memory" | "diagnostics" | "workspace";
type AppSearchResult = { title: string; url: string; snippet: string };
type CoreDiagnostics = { running: boolean; pid: number | null; python_executable: string | null; launch_mode: string | null; project_root: string | null; last_exit_code: number | null };
type TerminalDiagnostics = { running: boolean; pid: number | null; last_exit_code: number | null };
type GitFileChange = { path: string; status: string; staged: boolean; unstaged: boolean; untracked: boolean };
type GitStatus = { is_repo: boolean; branch: string; ahead: number; behind: number; files: GitFileChange[]; truncated: boolean };
type GitDiff = { staged: string; working: string };
type RuntimeEventItem = { id: string; type: string; message: string; timestamp?: string; taskId?: string; executionId?: string; data?: Record<string, unknown> };
type RuntimeValidationFile = { path: string; language?: string; check?: string; status: string; message?: string };
type RuntimeValidationCheck = { kind: string; status: string; available?: boolean; passed?: boolean | null; summary?: string; command?: string; duration_seconds?: number; returncode?: number; files: RuntimeValidationFile[] };
type RuntimeValidationReport = { verified?: boolean; summary?: Record<string, unknown>; checks: RuntimeValidationCheck[] };

type RuntimeImpactFile = { path: string; depth: number; chain?: string[]; confidence?: string; evidence?: string[]; languages?: string[]; reason?: string };
type RuntimeImpactReport = {
  available: boolean; complete: boolean; analysis?: string; read_only?: boolean;
  executed_project_code?: boolean; files_scanned?: number; file_scan_truncated?: boolean;
  impacted_files: RuntimeImpactFile[]; changed_files: string[];
  summary: { direct: number; transitive: number; total: number; diagnostics: number; skipped_changed_files?: number };
  diagnostics: Array<{ path?: string; reason?: string; language?: string }>;
  limitations: string[];
};
function runtimeImpactReport(event: RuntimeEventItem): RuntimeImpactReport | null {
  if (event.type !== "impact_analysis") return null;
  const raw = event.data?.report;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const value = raw as Record<string, unknown>;
  const summary = value.summary && typeof value.summary === "object" ? value.summary as Record<string, unknown> : {};
  const impacted = Array.isArray(value.impacted_files) ? value.impacted_files.filter((item): item is Record<string, unknown> =>
    Boolean(item) && typeof item === "object" && !Array.isArray(item)
  ).map(item => ({
    path: typeof item.path === "string" ? item.path : "Caminho não informado",
    depth: typeof item.depth === "number" && Number.isFinite(item.depth) ? item.depth : 0,
    chain: Array.isArray(item.dependency_chain) ? item.dependency_chain.filter((part): part is string => typeof part === "string") : Array.isArray(item.chain) ? item.chain.filter((part): part is string => typeof part === "string") : [],
    confidence: typeof item.confidence === "string" ? item.confidence : undefined,
    evidence: typeof item.evidence === "string" ? [item.evidence] : Array.isArray(item.evidence) ? item.evidence.filter((part): part is string => typeof part === "string") : [],
    languages: Array.isArray(item.languages) ? item.languages.filter((part): part is string => typeof part === "string") : [],
    reason: typeof item.reason === "string" ? item.reason : undefined,
  })) : [];
  const diagnostics = Array.isArray(value.diagnostics) ? value.diagnostics.filter((item): item is Record<string, unknown> =>
    Boolean(item) && typeof item === "object" && !Array.isArray(item)
  ).map(item => ({
    path: typeof item.path === "string" ? item.path : undefined,
    reason: typeof item.reason === "string" ? item.reason : undefined,
    language: typeof item.language === "string" ? item.language : undefined,
  })) : [];
  return {
    available: value.available === true,
    complete: value.complete === true,
    analysis: typeof value.analysis === "string" ? value.analysis : undefined,
    read_only: value.read_only === true,
    executed_project_code: value.executed_project_code === true,
    files_scanned: typeof value.files_scanned === "number" ? value.files_scanned : undefined,
    file_scan_truncated: value.file_scan_truncated === true,
    impacted_files: impacted,
    changed_files: Array.isArray(value.changed_files) ? value.changed_files.filter((item): item is string => typeof item === "string") : [],
    summary: {
      direct: typeof summary.direct === "number" ? summary.direct : 0,
      transitive: typeof summary.transitive === "number" ? summary.transitive : 0,
      total: typeof summary.total === "number" ? summary.total : impacted.length,
      diagnostics: typeof summary.diagnostics === "number" ? summary.diagnostics : diagnostics.length,
      skipped_changed_files: typeof summary.skipped_changed_files === "number" ? summary.skipped_changed_files : 0,
    },
    diagnostics,
    limitations: Array.isArray(value.limitations) ? value.limitations.filter((item): item is string => typeof item === "string") : [],
  };
}

function runtimeValidationReport(event: RuntimeEventItem | null): RuntimeValidationReport | null {
  const raw = event?.data?.verification;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const report = raw as Record<string, unknown>;
  if (!Array.isArray(report.checks)) return null;
  const checks = report.checks.filter((entry): entry is Record<string, unknown> =>
    Boolean(entry) && typeof entry === "object" && !Array.isArray(entry)
  ).map(entry => {
    const files = Array.isArray(entry.files) ? entry.files.filter((file): file is Record<string, unknown> =>
      Boolean(file) && typeof file === "object" && !Array.isArray(file)
    ).map(file => ({
      path: typeof file.path === "string" ? file.path : "Caminho não informado",
      language: typeof file.language === "string" ? file.language : undefined,
      check: typeof file.check === "string" ? file.check : undefined,
      status: typeof file.status === "string" ? file.status : "unknown",
      message: typeof file.message === "string" ? file.message : undefined,
    })) : [];
    return {
      kind: typeof entry.kind === "string" ? entry.kind : "validation",
      status: typeof entry.status === "string" ? entry.status : entry.passed === true ? "passed" : entry.passed === false ? "failed" : "skipped",
      available: typeof entry.available === "boolean" ? entry.available : undefined,
      passed: typeof entry.passed === "boolean" ? entry.passed : null,
      summary: typeof entry.summary === "string" ? entry.summary : undefined,
      command: typeof entry.command === "string" ? entry.command : undefined,
      duration_seconds: typeof entry.duration_seconds === "number" && Number.isFinite(entry.duration_seconds) ? entry.duration_seconds : undefined,
      returncode: typeof entry.returncode === "number" ? entry.returncode : undefined,
      files,
    };
  });
  return {
    verified: typeof report.verified === "boolean" ? report.verified : undefined,
    summary: report.summary && typeof report.summary === "object" && !Array.isArray(report.summary) ? report.summary as Record<string, unknown> : undefined,
    checks,
  };
}

type TransactionRecoveryConflict = { transaction_id: string; paths: string[]; status: string };
type RuntimeFailureDiagnostic = { category: string; strategy: string; guidance: string };
const FAILURE_CATEGORY_LABELS: Record<string, string> = {
  model_context_exhausted: "Contexto insuficiente",
  model_empty_response: "Resposta vazia do modelo",
  model_output_truncated: "Geração interrompida",
  tool_protocol: "Contrato de ferramenta inválido",
  model_provider: "Falha do provedor",
  model_protocol: "Falha de protocolo",
  tool_execution: "Falha de ferramenta",
  verification: "Falha na verificação",
  recovery_conflict: "Conflito no workspace",
  iteration_limit: "Limite de iterações",
  plan: "Falha no planejamento",
};
function runtimeFailureDiagnostic(event: RuntimeEventItem): RuntimeFailureDiagnostic | null {
  const raw = event.data?.failure_diagnostic;
  if (!raw || typeof raw !== "object") return null;
  const value = raw as Record<string, unknown>;
  if (typeof value.category !== "string" || typeof value.recovery_strategy !== "string" || typeof value.recovery_guidance !== "string") return null;
  return {
    category: FAILURE_CATEGORY_LABELS[value.category] || value.category,
    strategy: value.recovery_strategy,
    guidance: value.recovery_guidance,
  };
}

type RuntimeFileChange = {
  path: string; operation: string; status: string; change_kind: string;
  added_lines: number; removed_lines: number; diff: string | null;
  diff_available: boolean; diff_truncated: boolean; sha256_before?: string | null;
  sha256_after?: string | null; plan_step?: number; subtask_id?: string | null;
};
function runtimeFileChanges(event: RuntimeEventItem): RuntimeFileChange[] {
  if (event.type !== "file_change" || !event.data || !Array.isArray(event.data.files)) return [];
  return event.data.files.filter((item): item is RuntimeFileChange => {
    if (!item || typeof item !== "object") return false;
    const change = item as Record<string, unknown>;
    return typeof change.path === "string"
      && typeof change.operation === "string"
      && typeof change.status === "string"
      && typeof change.change_kind === "string"
      && typeof change.added_lines === "number"
      && typeof change.removed_lines === "number"
      && typeof change.diff_available === "boolean"
      && typeof change.diff_truncated === "boolean"
      && (change.diff === null || typeof change.diff === "string");
  });
}

function runtimeRestoreRecord(events: RuntimeEventItem[], path: string, afterSha: string | null | undefined): Record<string, unknown> | null {
  for (const event of [...events].reverse()) {
    const changes = event.data?.changes;
    if (event.type !== "integrity_change" || !Array.isArray(changes)) continue;
    const record = changes.find((item): item is Record<string, unknown> => {
      if (!item || typeof item !== "object") return false;
      const candidate = item as Record<string, unknown>;
      return candidate.path === path
        && (candidate.sha256_after ?? null) === (afterSha ?? null)
        && typeof candidate.exists_before === "boolean"
        && typeof candidate.exists_after === "boolean"
        && (candidate.exists_before === false || typeof candidate.before_data_b64 === "string");
    });
    if (record) return record;
  }
  return null;
}

type SpecialistActivityItem = {
  subtaskId: string;
  taskId?: string;
  role: string;
  objective: string;
  scope: string[];
  status: string;
  summary: string;
  evidence: string[];
  recommendation?: { suggested_role: string; reason: string; failure_category: string; requires_user_approval: boolean };
  timestamp?: string;
};

function runtimeSpecialistActivity(events: RuntimeEventItem[]): SpecialistActivityItem[] {
  const items = new Map<string, SpecialistActivityItem>();
  for (const event of events) {
    if (!["specialist_handoff_created", "specialist_handoff_returned", "specialist_failure_route_recommended"].includes(event.type)) continue;
    const data = event.data || {};
    const handoff = data.handoff && typeof data.handoff === "object" ? data.handoff as Record<string, unknown> : null;
    const outcome = data.outcome && typeof data.outcome === "object" ? data.outcome as Record<string, unknown> : null;
    const recommendation = data.recommendation && typeof data.recommendation === "object" ? data.recommendation as Record<string, unknown> : null;
    const subtaskId = String(handoff?.subtask_id || outcome?.subtask_id || data.subtask_id || "");
    if (!subtaskId) continue;
    const current = items.get(subtaskId) || {
      subtaskId, taskId: event.taskId, role: "Especialista", objective: "", scope: [], status: "Preparando",
      summary: "", evidence: []
    };
    if (event.taskId) current.taskId = event.taskId;
    if (handoff) {
      current.role = String(handoff.role || current.role);
      current.objective = String(handoff.objective || current.objective);
      current.scope = Array.isArray(handoff.allowed_paths) ? handoff.allowed_paths.filter((value): value is string => typeof value === "string") : current.scope;
      current.status = "Handoff criado";
    }
    if (outcome) {
      current.role = String(outcome.role || current.role);
      current.status = String(outcome.status || current.status);
      current.summary = String(outcome.summary || "");
      current.evidence = Array.isArray(outcome.evidence) ? outcome.evidence.filter((value): value is string => typeof value === "string") : [];
    }
    if (recommendation) {
      current.recommendation = {
        suggested_role: String(recommendation.suggested_role || "reviewer"),
        reason: String(recommendation.reason || ""),
        failure_category: String(recommendation.failure_category || "unknown"),
        requires_user_approval: recommendation.requires_user_approval === true
      };
      current.status = "Falha · aguardando decisão";
    }
    current.timestamp = event.timestamp || current.timestamp;
    items.set(subtaskId, current);
  }
  return [...items.values()].reverse();
}

type RuntimeActivityGroup = { id: string; taskId?: string; executionId?: string; title: string; status: string; events: RuntimeEventItem[] };
function runtimeActivityGroups(events: RuntimeEventItem[], tasks: Array<{ id: string; executionId: string; title: string; status: string }>): RuntimeActivityGroup[] {
  const grouped = new Map<string, RuntimeEventItem[]>();
  for (const event of events) {
    const taskId = event.taskId?.trim();
    const executionId = event.executionId?.trim();
    const id = taskId ? taskId + "::" + (executionId || "legacy") : "__session__";
    const current = grouped.get(id) || [];
    current.push(event);
    grouped.set(id, current);
  }
  return [...grouped.entries()].map(([id, items]) => {
    const taskId = items.find(item => item.taskId)?.taskId;
    const executionId = items.find(item => item.executionId)?.executionId;
    const task = tasks.find(item => item.id === taskId && (!executionId || item.executionId === executionId))
      || tasks.find(item => item.id === taskId);
    const latest = items.reduce((value, event) => Math.max(value, Date.parse(event.timestamp || "") || 0), 0);
    return {
      id, taskId, executionId,
      title: task?.title || (taskId ? "Tarefa " + taskId.slice(0, 10) : "Eventos gerais da sessão"),
      status: task?.status || "Histórico da sessão",
      events: items.slice().sort((a,b) => (Date.parse(b.timestamp || "") || 0) - (Date.parse(a.timestamp || "") || 0)),
      latest
    };
  }).sort((a,b) => b.latest - a.latest).map(({latest, ...group}) => group);
}

function runtimeDecisionTrace(event: RuntimeEventItem): { title: string; decision: string; reason: string; model: string; specialist: string; approval: string; evidence: string[] } | null {
  const data = event.data || {};
  if (!/cognitive|strategy|decision|plan|specialist|model_route/i.test(event.type)) return null;
  const nested = data.decision && typeof data.decision === "object" ? data.decision as Record<string, unknown> : {};
  const pick = (...keys: string[]) => { for (const key of keys) { const value = data[key]; if (typeof value === "string" && value.trim()) return value.trim(); } return ""; };
  const reason = pick("reason", "reason_code", "rationale", "summary") || (typeof nested.reason === "string" ? nested.reason : "");
  const evidence = ["goal", "objective", "constraints", "signals", "evidence", "selected_strategy", "action"].flatMap(key => {
    const value = data[key] ?? nested[key];
    if (typeof value === "string" && value.trim()) return [key.replaceAll("_", " ") + ": " + value.trim()];
    if (Array.isArray(value)) return value.filter((item): item is string => typeof item === "string").slice(0, 6).map(item => key.replaceAll("_", " ") + ": " + item);
    return [];
  }).slice(0, 8);
  return { title: event.message || event.type, decision: pick("action", "strategy", "selected_strategy", "decision") || (typeof nested.action === "string" ? nested.action : event.type), reason, model: pick("model", "brain_model", "authorized_model"), specialist: pick("specialist_id", "specialist", "role"), approval: data.requires_user_approval === true || data.approval_required === true ? "Aprovação necessária" : data.approved === true ? "Aprovado explicitamente" : "", evidence };
}

async function copyActivityText(value: string): Promise<void> {
  try { await navigator.clipboard.writeText(value); }
  catch { const area = document.createElement("textarea"); area.value = value; area.style.position = "fixed"; area.style.opacity = "0"; document.body.appendChild(area); area.select(); document.execCommand("copy"); area.remove(); }
}
function runtimeEventDetails(data?: Record<string, unknown>): string[] {
  if (!data) return [];
  const visibleKeys = ["tool", "path", "reason_code", "action", "strategy", "brain_model", "authorized_model", "specialist_id", "approved_plan_step_count", "project_file_count", "specialist_count", "constraints", "context_kind", "fallback_policy", "changed_files", "changed_paths", "command", "kind", "step", "description", "evidence", "error", "returncode", "approved", "branch", "subtask_id", "resume_step", "from_status", "to_status", "summary", "reason", "iterations", "plan_steps", "scope", "details", "changes", "verification", "result", "model", "duration_seconds", "timeout_seconds", "plan_step", "iteration", "response_chars", "input_tokens", "output_tokens", "total_tokens", "provider_duration_seconds", "process_cpu_seconds", "process_memory_bytes", "process_memory_kind", "output_bytes", "tool_cpu_seconds", "ollama_template_status"];
  const details: string[] = [];
  for (const key of visibleKeys) {
    const value = data[key];
    if (value === undefined || value === null || value === "") continue;
    if (key === "verification" && value && typeof value === "object") {
      const verification = value as Record<string, unknown>;
      if (verification.verified !== undefined) details.push("verificação aprovada: " + String(verification.verified));
      const checks = verification.checks;
      if (Array.isArray(checks)) {
        for (const check of checks.slice(0, 8)) {
          if (!check || typeof check !== "object") continue;
          const item = check as Record<string, unknown>;
          details.push("check " + String(item.kind || "validação") + ": " + String(item.passed ?? item.status ?? item.available ?? "executado"));
        }
      }
      if (verification.summary && typeof verification.summary === "object") details.push("resumo: " + JSON.stringify(verification.summary).slice(0, 360));
      continue;
    }
    if (key === "changes" && Array.isArray(value)) {
      const paths = value.map(item => item && typeof item === "object" ? (item as Record<string, unknown>).path : null).filter(Boolean);
      if (paths.length) details.push("arquivos afetados: " + paths.join(", ").slice(0, 360));
      continue;
    }
    if (key === "details" && value && typeof value === "object") {
      const detail = value as Record<string, unknown>;
      for (const [name, item] of Object.entries(detail)) {
        if (item === undefined || item === null) continue;
        details.push(name + ": " + (Array.isArray(item) ? item.join(", ") : String(item)).slice(0, 240));
      }
      continue;
    }
    if (key === "result") {
      try {
        const parsed = typeof value === "string" ? JSON.parse(value) : value;
        if (parsed && typeof parsed === "object") {
          const result = parsed as Record<string, unknown>;
          const safe = ["command", "returncode", "path", "changed_files", "changed_paths", "scope_verified", "method", "replacements", "kind", "available", "passed", "summary", "failures", "tests", "errors", "warnings"];
          for (const field of safe) if (result[field] !== undefined) details.push(field + ": " + JSON.stringify(result[field]));
        } else details.push("resultado: " + String(value).slice(0, 240));
      } catch { details.push("resultado: " + String(value).slice(0, 240)); }
      continue;
    }
    const rendered = Array.isArray(value) ? value.join(", ") : typeof value === "object" ? JSON.stringify(value) : String(value);
    details.push(key + ": " + rendered.slice(0, 360));
  }
  return details.slice(0, 12);
}
const DEFAULT_SETTINGS: StudioSettings = {
  ollamaUrl: "http://127.0.0.1:11434", model: "qwen3.5:4b", fastModel: "", modelRoutingEnabled: false, cognitiveBrainEnabled: false, cognitiveBrainModel: "", timeout: 180, pythonPath: "", autoStartCore: true,
  editorFontSize: 13, editorFontFamily: "Shantell Sans", lineHeight: 1.6, tabSize: 2, wordWrap: false, showLineNumbers: true,
  shell: "powershell", terminalFontSize: 12,
  uiTheme: "dark", uiFontFamily: "Shantell Sans", uiFontSize: 13, accentColor: "violet", confirmBeforeTaskRemoval: true, showWorkspaceOverview: true,
  contextWindow: 16384, maxIterations: 20, requireTests: "plan", strictSteps: false, autoBuiltinSkills: true, autoSave: false, smokeRun: true
};
function agentEnvironment(settings: StudioSettings): Record<string, string> {
  return {
    KARDECAGENT_SMALL_CTX: String(settings.contextWindow),
    KARDECAGENT_MAX_ITERATIONS: String(settings.maxIterations),
    KARDECAGENT_REQUIRE_TESTS: settings.requireTests,
    KARDECAGENT_STRICT_STEPS: settings.strictSteps ? "1" : "0",
    KARDECAGENT_AUTO_BUILTIN_SKILLS: settings.autoBuiltinSkills ? "1" : "0",
    KARDECAGENT_SMOKE_RUN: settings.smokeRun ? "1" : "0",
  };
}
type ProjectEntry = { name: string; path: string; is_dir: boolean };
async function collectProjectCompletionPaths(projectRoot: string, initialEntries?: ProjectEntry[]): Promise<string[]> {
  const ignored = new Set([".git", ".hg", ".svn", ".venv", "venv", "node_modules", "dist", "build", ".next", "__pycache__", ".pytest_cache", ".mypy_cache", ".kardecagent", "target"]);
  const pending: Array<{ path: string; entries?: ProjectEntry[] }> = [{ path: projectRoot, entries: initialEntries }];
  const paths: string[] = [];
  let visitedDirectories = 0;
  while (pending.length && visitedDirectories < 300 && paths.length < 2000) {
    const current = pending.shift()!;
    let entries: ProjectEntry[];
    try {
      entries = current.entries ?? await invoke<ProjectEntry[]>("read_project_entries", { projectRoot, projectPath: current.path });
    } catch {
      continue;
    }
    visitedDirectories += 1;
    for (const entry of entries) {
      if (entry.is_dir) {
        if (!ignored.has(entry.name.toLowerCase())) {
          paths.push(entry.path + "/");
          pending.push({ path: entry.path });
        }
      } else {
        paths.push(entry.path);
      }
      if (paths.length >= 2000) break;
    }
  }
  return paths;
}

type RecentProject = { path: string; name: string; lastOpenedAt: string };
type SemanticAction = "complete" | "definition" | "references" | "diagnostics" | "signature";
type SemanticItem = { name?: string; insert_text?: string; kind?: string; detail?: string; doc?: string; path?: string | null; line?: number | null; column?: number | null; description?: string; parameters?: string[]; active_parameter?: number | null };
type SemanticResponse = { available: boolean; action: SemanticAction; items: SemanticItem[]; message?: string | null };
type PythonCodeAction = { id: string; title: string; code: string; applicability: "safe"; edits: Array<{ start: number; end: number; content: string }> };
type PythonCodeActionsResponse = { available: boolean; actions: PythonCodeAction[]; message?: string | null };

function ExplorerEntry({ entry, projectRoot, onOpenFile, refreshKey }: { entry: ProjectEntry; projectRoot: string; onOpenFile: (entry: ProjectEntry) => void; refreshKey: number }) {
  const [expanded, setExpanded] = useState(false);
  const lastRefreshKey = useRef(refreshKey);
  const [children, setChildren] = useState<ProjectEntry[]>([]);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (lastRefreshKey.current === refreshKey) return;
    lastRefreshKey.current = refreshKey;
    if (!expanded || !entry.is_dir) return;
    let active = true;
    setLoading(true);
    void invoke<ProjectEntry[]>("read_project_entries", { projectRoot, projectPath: entry.path })
      .then(result => { if (active) setChildren(result); })
      .catch(error => { if (active) console.error("Falha ao atualizar pasta", error); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [refreshKey, expanded, entry.is_dir, entry.path, projectRoot]);
  async function toggleFolder() {
    if (!entry.is_dir) { onOpenFile(entry); return; }
    if (expanded) { setExpanded(false); return; }
    setLoading(true);
    try {
      const result = await invoke<ProjectEntry[]>("read_project_entries", { projectRoot, projectPath: entry.path });
      setChildren(result); setExpanded(true);
    } catch (error) { console.error("Falha ao expandir pasta", error); }
    finally { setLoading(false); }
  }
  return <><button className={entry.is_dir ? "tree-row folder-entry" : "tree-row file"} onClick={toggleFolder} title={entry.path}>
    {entry.is_dir ? (expanded ? <ChevronDown/> : <ChevronRight/>) : <span className="tree-spacer"/>}
    {entry.is_dir ? (expanded ? <FolderOpen/> : <Folder/>) : <FileCode2/>}<span>{entry.name}</span>{loading && <small className="tree-loading">...</small>}
  </button>{expanded && <div className="tree-children">{children.map(child => <ExplorerEntry key={child.path} entry={child} projectRoot={projectRoot} onOpenFile={onOpenFile} refreshKey={refreshKey}/>)}</div>}</>;
}


function highlightSource(source: string, extension: string) {
  const language = extension.toLowerCase();
  const patterns = language === "json"
    ? /(\/\/.*$|\/\*[\s\S]*?\*\/|"(?:\\.|[^"\\])*"(?=\s*:)|"(?:\\.|[^"\\])*"|\b(?:true|false|null)\b|-?\b\d+(?:\.\d+)?\b)/gm
    : /(#[^\n]*|\/\/.*$|\/\*[\s\S]*?\*\/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`[^`]*`|\b(?:const|let|var|function|return|if|else|for|while|class|import|from|export|default|async|await|try|catch|throw|new|this|type|interface|extends|implements|def|pass|in|is|not|and|or|None|True|False|lambda|with|as|yield|pub|fn|mut|struct|enum|impl|use|mod|match|Some|Ok|Err|package|func|go|defer|chan|select|map|range|static|final|public|private|protected|void|int|string|bool|char|namespace|using|include|define|ifdef|endif|typedef|sizeof|const|val|fun|when|nil|self|super|override|sealed|record|trait|crate|extern|unsafe|dyn|move|ref|union|guard|throws|yield|switch|case|break|continue|true|false|null)\b|\b\d+(?:\.\d+)?\b)/gm;
  const nodes: ReactNode[] = [];
  let cursor = 0, match: RegExpExecArray | null;
  while ((match = patterns.exec(source)) !== null) {
    if (match.index > cursor) nodes.push(source.slice(cursor, match.index));
    const token = match[0];
    const kind = token.startsWith("#") || token.startsWith("//") || token.startsWith("/*") ? "comment"
      : token.startsWith('"') || token.startsWith("'") || token.startsWith("`") ? (language === "json" && source.slice(match.index + token.length).trimStart().startsWith(":") ? "property" : "string")
      : /^\d/.test(token) ? "number" : "keyword";
    nodes.push(<span className={"syntax-" + kind} key={match.index}>{token}</span>);
    cursor = match.index + token.length;
  }
  if (cursor < source.length) nodes.push(source.slice(cursor));
  return nodes.length ? nodes : source;
}

function importedGoogleFontNames(): string[] {
  try {
    const fonts = JSON.parse(localStorage.getItem("kardecagent.studio.googleFonts") || "{}");
    return fonts && typeof fonts === "object" ? Object.keys(fonts) : [];
  } catch { return []; }
}

function decodeChatEntities(value: string): string {
  return value
    .replace(/&#(x[0-9a-f]+|[0-9]+);/gi, (_match, code: string) => {
      const point = code[0].toLowerCase() === "x" ? Number.parseInt(code.slice(1), 16) : Number.parseInt(code, 10);
      return Number.isFinite(point) && point >= 0 && point <= 0x10ffff ? String.fromCodePoint(point) : _match;
    })
    .replace(/&(amp|lt|gt|quot|apos|nbsp);/gi, (_match, name: string) => {
      const entities: Record<string, string> = {
        amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " "
      };
      return entities[name.toLowerCase()] || _match;
    });
}

function renderInlineMarkdown(value: string): ReactNode {
  const nodes: ReactNode[] = [];
  const pattern = /`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*/g;
  let cursor = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(value)) !== null) {
    if (match.index > cursor) nodes.push(value.slice(cursor, match.index));
    const token = match[0];
    if (token.startsWith("`")) nodes.push(<code className="chat-inline-code" key={match.index}>{token.slice(1, -1)}</code>);
    else if (token.startsWith("**")) nodes.push(<strong key={match.index}>{token.slice(2, -2)}</strong>);
    else nodes.push(<em key={match.index}>{token.slice(1, -1)}</em>);
    cursor = match.index + token.length;
  }
  if (cursor < value.length) nodes.push(value.slice(cursor));
  return <>{nodes}</>;
}

function renderChatMessage(value: string): ReactNode {
  const source = decodeChatEntities(value);
  const nodes: ReactNode[] = [];
  const pattern = /```([^\n`]*)\n([\s\S]*?)```/g;
  let cursor = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(source)) !== null) {
    if (match.index > cursor) {
      const prose = source.slice(cursor, match.index);
      nodes.push(<p key={"text-" + cursor}>{renderInlineMarkdown(prose)}</p>);
    }
    nodes.push(<pre className="chat-code-block" key={"code-" + match.index}><code>{match[2].replace(/\n$/, "")}</code></pre>);
    cursor = match.index + match[0].length;
  }
  if (cursor < source.length || nodes.length === 0) {
    nodes.push(<p key={"text-" + cursor}>{renderInlineMarkdown(source.slice(cursor))}</p>);
  }
  return <div className="agent-chat-message-body">{nodes}</div>;
}

function taskStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    pending: "Pendente",
    running: "Em execução",
    verifying: "Validando",
    verified: "Verificada",
    completed: "Concluída",
    failed: "Falhou",
    max_iterations: "Limite de iterações",
    recovering: "Recuperando",
    resuming: "Retomando",
  };
  return labels[status] || status;
}

function App() {
  const [activeNav, setActiveNav] = useState<NavItem>("explorer");
  const [leftPaneCollapsed, setLeftPaneCollapsed] = useState(false);
  const [agentPaneCollapsed, setAgentPaneCollapsed] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsSection, setSettingsSection] = useState<SettingsSection>("core");
  const [settings, setSettings] = useState<StudioSettings>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem("kardecagent.studio.settings") || "{}");
      return {
        ...DEFAULT_SETTINGS, ...saved,
        model: saved.model === "qwen2.5-coder:3b" ? DEFAULT_SETTINGS.model : saved.model || DEFAULT_SETTINGS.model,
        uiFontFamily: saved.uiFontFamily === "Inter" ? "Shantell Sans" : saved.uiFontFamily || DEFAULT_SETTINGS.uiFontFamily,
        editorFontFamily: saved.editorFontFamily === "Cascadia Code" ? "Shantell Sans" : saved.editorFontFamily || DEFAULT_SETTINGS.editorFontFamily
      };
    } catch { return DEFAULT_SETTINGS; }
  });
  const settingsImportInput = useRef<HTMLInputElement | null>(null);
  const [settingsTransferNotice, setSettingsTransferNotice] = useState<string | null>(null);
  function exportStudioSettings() {
    const payload = { schemaVersion: 1, exportedAt: new Date().toISOString(), settings };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "kardecagent-settings.json";
    link.click();
    URL.revokeObjectURL(url);
    setSettingsTransferNotice("Configurações exportadas. Guarde o arquivo em um local seguro.");
  }

  async function importStudioSettings(file: File) {
    try {
      if (file.size > 1024 * 1024) throw new Error("O arquivo excede o limite de 1 MB.");
      const parsed: unknown = JSON.parse(await file.text());
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("Estrutura JSON inválida.");
      const payload = parsed as Record<string, unknown>;
      if (payload.schemaVersion !== 1 || !payload.settings || typeof payload.settings !== "object" || Array.isArray(payload.settings)) {
        throw new Error("Arquivo incompatível. Selecione uma exportação de configurações do KardecAgent (versão 1).");
      }
      const source = payload.settings as Record<string, unknown>;
      const next = { ...DEFAULT_SETTINGS };
      const booleanKeys: Array<keyof StudioSettings> = ["modelRoutingEnabled", "cognitiveBrainEnabled", "autoStartCore", "wordWrap", "showLineNumbers", "confirmBeforeTaskRemoval", "showWorkspaceOverview"];
      const numberKeys: Array<keyof StudioSettings> = ["timeout", "editorFontSize", "lineHeight", "tabSize", "terminalFontSize", "uiFontSize"];
      const enumValues: Partial<Record<keyof StudioSettings, string[]>> = {
        shell: ["powershell", "cmd"], uiTheme: ["dark", "midnight", "light"], accentColor: ["violet", "cyan", "blue", "green"]
      };
      for (const key of Object.keys(DEFAULT_SETTINGS) as Array<keyof StudioSettings>) {
        if (!(key in source)) continue;
        const value = source[key];
        if (booleanKeys.includes(key)) {
          if (typeof value !== "boolean") throw new Error("Valor inválido para " + key + ".");
        } else if (numberKeys.includes(key)) {
          if (typeof value !== "number" || !Number.isFinite(value)) throw new Error("Valor inválido para " + key + ".");
        } else {
          if (typeof value !== "string" || value.length > 2048) throw new Error("Valor inválido para " + key + ".");
          const allowed = enumValues[key];
          if (allowed && !allowed.includes(value)) throw new Error("Opção inválida para " + key + ".");
        }
        (next as Record<string, unknown>)[key] = value;
      }
      setSettings(next);
      setSettingsTransferNotice("Configurações importadas para revisão. Clique em “Salvar preferências” para aplicá-las.");
    } catch (error) {
      setSettingsTransferNotice("Não foi possível importar: " + (error instanceof Error ? error.message : String(error)));
    }
  }

  const [coreDiagnostics, setCoreDiagnostics] = useState<CoreDiagnostics | null>(null);
  const startupTimer = useRef<ReturnType<typeof window.setTimeout> | null>(null);
  const lastRuntimeHeartbeatAt = useRef<number | null>(null);
  const [googleFontUrl, setGoogleFontUrl] = useState("https://fonts.google.com/specimen/Shantell+Sans");
  const [googleFontStatus, setGoogleFontStatus] = useState<string | null>(null);
  const [googleFontBusy, setGoogleFontBusy] = useState(false);
  const [googleFontRevision, setGoogleFontRevision] = useState(0);
  const [coreDiagnosticsError, setCoreDiagnosticsError] = useState<string | null>(null);
  const [memoryItems, setMemoryItems] = useState<Array<{ id: string; scope: "user" | "project"; category: string; content: string; updated_at: string }>>([]);
  const [memoryLoading, setMemoryLoading] = useState(false);
  const [memoryLoaded, setMemoryLoaded] = useState(false);
  const [memoryError, setMemoryError] = useState<string | null>(null);
  const [cognitiveRegistryDraft, setCognitiveRegistryDraft] = useState("");
  const [cognitiveRegistryLoading, setCognitiveRegistryLoading] = useState(false);
  const [cognitiveRegistrySaving, setCognitiveRegistrySaving] = useState(false);
  const [cognitiveRegistryError, setCognitiveRegistryError] = useState<string | null>(null);
  const [cognitiveRegistryNotice, setCognitiveRegistryNotice] = useState<string | null>(null);
  const [appsProvider, setAppsProvider] = useState<"web" | "github">("web");
  const [appsSearchQuery, setAppsSearchQuery] = useState("");
  const [appsSearchResults, setAppsSearchResults] = useState<AppSearchResult[]>([]);
  const [appsSearchLoading, setAppsSearchLoading] = useState(false);
  const [appsSearchError, setAppsSearchError] = useState<string | null>(null);
  const [appsSearchEnabled, setAppsSearchEnabled] = useState(false);
  const [obscuraEnabled, setObscuraEnabled] = useState(false);
  const [obscuraAvailable, setObscuraAvailable] = useState(false);
  const [appsPageMarkdown, setAppsPageMarkdown] = useState<string | null>(null);
  const [appsPageLoading, setAppsPageLoading] = useState(false);
  const [ollamaTest, setOllamaTest] = useState<{ ok: boolean; message: string; version?: string; models?: string[]; fastModel?: string | null; routingEnabled?: boolean } | null>(null);
  const [ollamaTesting, setOllamaTesting] = useState(false);
  const [terminalReady, setTerminalReady] = useState(false);
  const [terminalDiagnostics, setTerminalDiagnostics] = useState<TerminalDiagnostics | null>(null);
  const [terminalInput, setTerminalInput] = useState("");
  const [terminalOutput, setTerminalOutput] = useState<string[]>([]);
  const [gitStatus, setGitStatus] = useState<GitStatus | null>(null);
  const [gitSelectedFile, setGitSelectedFile] = useState<string | null>(null);
  const [gitDiff, setGitDiff] = useState<GitDiff | null>(null);
  const [gitLoading, setGitLoading] = useState(false);
  const [gitError, setGitError] = useState<string | null>(null);
  const [gitCommitMessage, setGitCommitMessage] = useState("");
  const [gitCommitBusy, setGitCommitBusy] = useState(false);
  const [selectedFile, setSelectedFile] = useState("App.tsx");
  const [bottomPanel, setBottomPanel] = useState("Atividades");
  const [projectRoot, setProjectRoot] = useState<string | null>(null);
  const [recentProjects, setRecentProjects] = useState<RecentProject[]>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem("kardecagent.studio.recentProjects") || "[]");
      return Array.isArray(saved) ? saved.filter((item): item is RecentProject => item && typeof item.path === "string" && typeof item.name === "string" && typeof item.lastOpenedAt === "string").slice(0, 10) : [];
    } catch { return []; }
  });
  const [projectEntries, setProjectEntries] = useState<ProjectEntry[]>([]);
  const [projectCompletionFiles, setProjectCompletionFiles] = useState<string[]>([]);
  const projectCompletionRequest = useRef(0);
  async function refreshProjectCompletionIndex(root: string, entries: ProjectEntry[]) {
    const request = ++projectCompletionRequest.current;
    const paths = await collectProjectCompletionPaths(root, entries);
    if (request === projectCompletionRequest.current) setProjectCompletionFiles(paths);
  }
  const [projectTreeRevision, setProjectTreeRevision] = useState(0);
  const [projectError, setProjectError] = useState<string | null>(null);
  const [fileSearchOpen, setFileSearchOpen] = useState(false);
  const [fileSearchQuery, setFileSearchQuery] = useState("");
  const [fileSearchResults, setFileSearchResults] = useState<Array<{ path: string; name: string; line: number; preview: string }>>([]);
  const [fileSearchLoading, setFileSearchLoading] = useState(false);
  const [fileSearchError, setFileSearchError] = useState<string | null>(null);

  const [openedPath, setOpenedPath] = useState<string | null>(null);
  const openedPathRef = useRef<string | null>(null);
  openedPathRef.current = openedPath;
  const [fileContent, setFileContent] = useState<string>("");
  const editorRef = useRef<HTMLTextAreaElement | null>(null);
  const completionRange = useRef<{ start: number; end: number }>({ start: 0, end: 0 });
  const [editorCompletions, setEditorCompletions] = useState<EditorCompletion[]>([]);
  const [activeCompletionIndex, setActiveCompletionIndex] = useState(0);
  const [toolEditorDiagnostics, setToolEditorDiagnostics] = useState<EditorDiagnostic[]>([]);
  const [codeActions, setCodeActions] = useState<PythonCodeAction[]>([]);
  const [codeActionsBusy, setCodeActionsBusy] = useState(false);
  const codeActionRequest = useRef<{ commandId: string; source: string; path: string; cursor: number } | null>(null);
  const codeActionSource = useRef<string | null>(null);
  const semanticRequests = useRef(new Map<string, { action: SemanticAction; source: string; path: string; cursor: number }>());
  const latestSemanticRequest = useRef<Partial<Record<SemanticAction, string>>>({});
  const semanticCompletionTimer = useRef<number | null>(null);
  const [semanticNotice, setSemanticNotice] = useState<string | null>(null);
  const [signatureHelp, setSignatureHelp] = useState<SemanticItem | null>(null);
  const signatureTimer = useRef<number | null>(null);
  const [pendingSemanticJump, setPendingSemanticJump] = useState<{ path: string; line: number; column: number } | null>(null);
  const [fileDirty, setFileDirty] = useState(false);
  const [fileSaving, setFileSaving] = useState(false);
  const [runningFile, setRunningFile] = useState(false);
  const [runOutput, setRunOutput] = useState<{ file: string; language: string; exit_code: number; stdout: string; stderr: string; timed_out: boolean } | null>(null);
  const [qualityBusy, setQualityBusy] = useState(false);
  const [qualityOutput, setQualityOutput] = useState<{ file: string; language: string; tool: string; available: boolean; exit_code: number; output: string; fixed: boolean } | null>(null);
  const [openTabs, setOpenTabs] = useState<Array<{ path: string; name: string; content: string; dirty: boolean }>>([]);
  const [instructionDraft, setInstructionDraft] = useState("");
  const [chatMessages, setChatMessages] = useState<Array<{ id: string; commandId?: string; role: "user" | "assistant"; text: string; createdAt?: string; status?: "sending" | "sent" | "rejected" | "failed" }>>([]);
  const chatHistoryRef = useRef<HTMLDivElement | null>(null);
  const [collapsedChatDates, setCollapsedChatDates] = useState<Record<string, boolean>>({});
  const pendingInstructionCommandId = useRef<string | null>(null);
  const memoryCommandId = useRef<string | null>(null);
  const cognitiveRegistryCommandId = useRef<string | null>(null);
  const appsSearchCommandId = useRef<string | null>(null);
  const appsPageCommandId = useRef<string | null>(null);
  const memoryRequestTimer = useRef<ReturnType<typeof window.setTimeout> | null>(null);
  const pendingTaskDeleteCommands = useRef(new Map<string, string>());
  const [skillItems, setSkillItems] = useState<Array<{ id: string; name: string; description: string; version: string; tags: string[]; dependencies: string[]; requires_approval: boolean; source?: "builtin" | "project"; editable?: boolean }>>([]);
  const [skillLearningReport, setSkillLearningReport] = useState<SkillLearningReport | null>(null);
  const [skillImportUrl, setSkillImportUrl] = useState("");
  const [skillImportPreview, setSkillImportPreview] = useState<{ source_url: string; id: string; name: string; description: string; version: string; tags: string[]; dependencies: string[]; instructions_preview: string; fingerprint: string; already_installed: boolean } | null>(null);
  const [skillsNotice, setSkillsNotice] = useState<string | null>(null);
  const [skillApprovedIds, setSkillApprovedIds] = useState<string[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(false);
  const [skillsError, setSkillsError] = useState<string | null>(null);
  const [skillFormOpen, setSkillFormOpen] = useState(false);
  const [skillEditingId, setSkillEditingId] = useState<string | null>(null);
  const [skillEditingReadOnly, setSkillEditingReadOnly] = useState(false);
  const [skillForm, setSkillForm] = useState({ id: "", name: "", description: "", tags: "", dependencies: "", instructions: "" });
  const [runtimeStatus, setRuntimeStatus] = useState<"offline" | "connecting" | "online">("offline");
  const [modelAvailability, setModelAvailability] = useState<"unknown" | "checking" | "available" | "unavailable">("unknown");
  const [runtimeBusy, setRuntimeBusy] = useState(false);
  const [runtimeActivity, setRuntimeActivity] = useState("");
  const [runtimeError, setRuntimeError] = useState<string | null>(null);
  const [runtimeEvents, setRuntimeEvents] = useState<RuntimeEventItem[]>([]);
  const [restorePreview, setRestorePreview] = useState<{ preview_id: string; path: string; conflict: boolean; can_restore: boolean; diff_available: boolean; diff_truncated?: boolean; diff: string | null; current_exists: boolean; restore_exists: boolean; actual_current_sha256: string | null; restore_sha256: string | null } | null>(null);
  const [restoreBusyPath, setRestoreBusyPath] = useState<string | null>(null);
  const [restoreNotice, setRestoreNotice] = useState<string | null>(null);
  const [restoreUndo, setRestoreUndo] = useState<{ undo_id: string; path: string } | null>(null);
  const [recoveryConflicts, setRecoveryConflicts] = useState<TransactionRecoveryConflict[]>([]);
  const [recoveryStatusLoading, setRecoveryStatusLoading] = useState(false);
  const [recoveryStatusError, setRecoveryStatusError] = useState<string | null>(null);
  const [fileChangeSearch, setFileChangeSearch] = useState("");
  const [fileChangeFilter, setFileChangeFilter] = useState<"all" | "verified" | "pending" | "unavailable">("all");
  useEffect(() => {
    setRestorePreview(null);
    setRestoreUndo(null);
    setRestoreBusyPath(null);
    setRestoreNotice(null);
    setRecoveryConflicts([]);
    setRecoveryStatusError(null);
    setRecoveryStatusLoading(false);
    setMemoryItems([]);
    setMemoryLoaded(false);
    setMemoryError(null);
    memoryCommandId.current = null;
    if (memoryRequestTimer.current) window.clearTimeout(memoryRequestTimer.current);
    memoryRequestTimer.current = null;
    setMemoryLoading(false);
  }, [projectRoot, runtimeStatus]);


  const [eventSearch, setEventSearch] = useState("");
  const [projectQuery, setProjectQuery] = useState("");
  const [liveChange, setLiveChange] = useState<LiveChange | null>(null);
  const seenChanges = useRef(new Set<string>());
  const [skillQuery, setSkillQuery] = useState("");
  const [taskQuery, setTaskQuery] = useState("");
  const [copiedActivityId, setCopiedActivityId] = useState<string | null>(null);
  const [activityFilter, setActivityFilter] = useState<"all" | "brain" | "model" | "tools" | "files" | "tasks" | "alerts">("all");
  const filteredEvents = runtimeEvents.filter(event => (event.type + " " + event.message + " " + runtimeEventDetails(event.data).join(" ")).toLowerCase().includes(eventSearch.trim().toLowerCase()));
  const activityCategory = (type: string): "brain" | "model" | "tools" | "files" | "tasks" | "alerts" => {
    const value = type.toLowerCase();
    if (value.includes("error") || value.includes("fail") || value.includes("warning") || value.includes("rejected") || value.includes("unavailable")) return "alerts";
    if (value.includes("cognitive") || value.includes("strategy") || value.includes("decision") || value.includes("specialist")) return "brain";
    if (value.includes("model") || value.includes("llm") || value.includes("context_budget")) return "model";
    if (value.includes("tool") || value.includes("command")) return "tools";
    if (value.includes("file") || value.includes("resource") || value.includes("workspace")) return "files";
    return "tasks";
  };
  const activityFilteredEvents = runtimeEvents.filter(event => {
    const matchesSearch = (event.type + " " + event.message + " " + runtimeEventDetails(event.data).join(" ")).toLowerCase().includes(eventSearch.trim().toLowerCase());
    return matchesSearch && (activityFilter === "all" || activityCategory(event.type) === activityFilter);
  });
  const activityFailureCount = runtimeEvents.filter(event => activityCategory(event.type) === "alerts").length;
  const latestValidationEvent = [...runtimeEvents].reverse().find(event => event.type === "verification" && event.data?.verification && typeof event.data.verification === "object") || null;
  const latestValidationReport = runtimeValidationReport(latestValidationEvent);
  const impactAnalysisEvents = runtimeEvents.filter(event => event.type === "impact_analysis" && runtimeImpactReport(event) !== null);
  const latestImpactEvent = impactAnalysisEvents[impactAnalysisEvents.length - 1] || null;
  const latestImpactReport = latestImpactEvent ? runtimeImpactReport(latestImpactEvent) : null;
  const latestModelRouteEvent = [...runtimeEvents].reverse().find(event =>
    event.type === "model_route_planned" && event.data?.route && typeof event.data.route === "object"
  ) || null;
  const latestModelRoute = latestModelRouteEvent?.data?.route && typeof latestModelRouteEvent.data.route === "object"
    ? latestModelRouteEvent.data.route as Record<string, unknown> : null;
  const modelRoutePlan = latestModelRoute?.selection_plan && typeof latestModelRoute.selection_plan === "object"
    ? latestModelRoute.selection_plan as Record<string, unknown> : null;
  const modelRouteAnalysis = modelRoutePlan?.analysis && typeof modelRoutePlan.analysis === "object"
    ? modelRoutePlan.analysis as Record<string, unknown> : null;
  const modelRouteCandidates = Array.isArray(modelRoutePlan?.candidates)
    ? modelRoutePlan.candidates.filter((candidate): candidate is Record<string, unknown> =>
      Boolean(candidate) && typeof candidate === "object" && !Array.isArray(candidate)
    ) : [];
  const latestContextBudgetEvent = [...runtimeEvents].reverse().find(event =>
    event.type === "context_budget_measured" && typeof event.data?.ollama_template_status === "string"
  ) || null;
  const ollamaTemplateStatus = latestContextBudgetEvent?.data?.ollama_template_status;
  const activityFileCount = runtimeEvents.filter(event => activityCategory(event.type) === "files").length;
  const activityApprovalCount = runtimeEvents.filter(event => event.type.includes("approval")).length;
  const modelResponseEvents = runtimeEvents.filter(event => event.type === "model_response_received");
  const modelFailureEvents = runtimeEvents.filter(event => event.type === "model_request_failed");
  const modelTelemetryEvents = [...modelResponseEvents, ...modelFailureEvents];
  const toolFinishedEvents = runtimeEvents.filter(event => event.type === "tool_result" || event.type === "tool_error");
  const sumTelemetry = (events: RuntimeEventItem[], key: string): number | null => {
    const values = events.map(event => event.data?.[key]).filter((value): value is number => typeof value === "number" && Number.isFinite(value) && value >= 0);
    return values.length ? values.reduce((total, value) => total + value, 0) : null;
  };
  const modelFailureLatencySeconds = sumTelemetry(modelFailureEvents, "duration_seconds");
  const modelInputTokens = sumTelemetry(modelResponseEvents, "input_tokens");
  const modelOutputTokens = sumTelemetry(modelResponseEvents, "output_tokens");
  const knownInputTokenResponses = modelResponseEvents.filter(event => typeof event.data?.input_tokens === "number").length;
  const knownOutputTokenResponses = modelResponseEvents.filter(event => typeof event.data?.output_tokens === "number").length;
  const modelLatencyEvents = runtimeEvents.filter(event => event.type === "model_response_received" || event.type === "model_request_failed");
  const modelLatencySeconds = sumTelemetry(modelLatencyEvents, "duration_seconds");
  const providerLatencySeconds = sumTelemetry(modelResponseEvents, "provider_duration_seconds");
  const toolLatencySeconds = sumTelemetry(toolFinishedEvents, "duration_seconds");
  const toolCpuSeconds = sumTelemetry(toolFinishedEvents, "tool_cpu_seconds");
  const toolOutputBytes = sumTelemetry(toolFinishedEvents, "output_bytes");
  const latestProcessEvent = [...runtimeEvents].reverse().find(event => typeof event.data?.process_cpu_seconds === "number");
  const latestMemoryEvent = [...runtimeEvents].reverse().find(event => typeof event.data?.process_memory_bytes === "number");
  const processCpuSeconds = typeof latestProcessEvent?.data?.process_cpu_seconds === "number" ? latestProcessEvent.data.process_cpu_seconds : null;
  const processMemoryBytes = typeof latestMemoryEvent?.data?.process_memory_bytes === "number" ? latestMemoryEvent.data.process_memory_bytes : null;
  const processMemoryKind = typeof latestMemoryEvent?.data?.process_memory_kind === "string" ? latestMemoryEvent.data.process_memory_kind : null;
  const modelTelemetry = Object.values(modelTelemetryEvents.reduce<Record<string, { model: string; calls: number; failures: number; inputTokens: number; outputTokens: number; knownInput: number; knownOutput: number; latencySeconds: number; providerLatencySeconds: number; knownLatency: number; knownProviderLatency: number }>>((groups, event) => {
    const model = typeof event.data?.model === "string" ? event.data.model : "modelo não identificado";
    const group = groups[model] || (groups[model] = { model, calls: 0, failures: 0, inputTokens: 0, outputTokens: 0, knownInput: 0, knownOutput: 0, latencySeconds: 0, providerLatencySeconds: 0, knownLatency: 0, knownProviderLatency: 0 });
    if (event.type === "model_request_failed") group.failures += 1;
    else group.calls += 1;
    if (typeof event.data?.input_tokens === "number") { group.inputTokens += event.data.input_tokens; group.knownInput += 1; }
    if (typeof event.data?.output_tokens === "number") { group.outputTokens += event.data.output_tokens; group.knownOutput += 1; }
    if (typeof event.data?.duration_seconds === "number") { group.latencySeconds += event.data.duration_seconds; group.knownLatency += 1; }
    if (typeof event.data?.provider_duration_seconds === "number") { group.providerLatencySeconds += event.data.provider_duration_seconds; group.knownProviderLatency += 1; }
    return groups;
  }, {}));
  const formatTelemetryDuration = (value: number | null): string => value === null ? "—" : value < 1 ? Math.round(value * 1000) + " ms" : value.toFixed(2) + " s";
  const formatTelemetryBytes = (value: number | null): string => value === null ? "—" : value >= 1024 * 1024 * 1024 ? (value / (1024 * 1024 * 1024)).toFixed(2) + " GB" : (value / (1024 * 1024)).toFixed(1) + " MB";
  const formatTelemetryCount = (value: number | null): string => value === null ? "—" : value.toLocaleString("pt-BR");
  const liveEditorDiagnostics = openedPath ? getLiveEditorDiagnostics(fileContent, openedPath.split(".").pop() || "", openedPath) : [];
  const editorDiagnostics = [...liveEditorDiagnostics, ...toolEditorDiagnostics];
  const [runtimeTasks, setRuntimeTasks] = useState<Array<{ id: string; executionId: string; title: string; status: string; recoverable?: boolean }>>([]);
  const [deletingTaskIds, setDeletingTaskIds] = useState<string[]>([]);
  const [runtimeSubtasks, setRuntimeSubtasks] = useState<RuntimeSubtask[]>([]);
  const [runtimePlanSteps, setRuntimePlanSteps] = useState<RuntimePlanStep[]>([]);
  const runtimeCompletedSteps = runtimePlanSteps.filter(step => step.status === "completed").length;
  const runtimeProgressPercent = runtimePlanSteps.length ? Math.round(runtimeCompletedSteps / runtimePlanSteps.length * 100) : 0;
  const runtimeNextSteps = runtimePlanSteps.filter(step => step.status === "pending").slice(0, 3);
  const recoverableTaskCount = runtimeTasks.filter(task => task.recoverable).length;
  const [activeRuntimeSubtask, setActiveRuntimeSubtask] = useState<string | null>(null);
  const [activeRuntimeStep, setActiveRuntimeStep] = useState<number | null>(null);
  const [runtimeLimits, setRuntimeLimits] = useState<RuntimeLimits | null>(null);
  const [pendingApproval, setPendingApproval] = useState<{ approvalId: string; kind: "plan" | "high_risk" | "model_switch" | "specialist_dispatch"; summary: string; risk: string } | null>(null);
  const [approvalSubmitting, setApprovalSubmitting] = useState(false);
  const [approvalHistory, setApprovalHistory] = useState<Array<{ approvalId: string; kind: "plan" | "high_risk" | "model_switch" | "specialist_dispatch"; summary: string; risk: string; status: string }>>([]);
  const seenEventIds = useRef(new Set<string>());
  const approvalCommandId = useRef<string | null>(null);
  const runtimeListenersReady = useRef<Promise<void>>(Promise.resolve());


  useEffect(() => {
    if (runtimeStatus !== "online" || !projectRoot) return;
    const commandId = "transaction-recovery-status-" + crypto.randomUUID();
    setRecoveryStatusLoading(true);
    setRecoveryStatusError(null);
    void invoke("send_runtime_command", {
      message: {
        type: "files.transaction.recovery.status",
        schema_version: 1,
        command_id: commandId,
        payload: { project_root: projectRoot },
      },
    }).catch(error => {
      setRecoveryStatusLoading(false);
      setRecoveryStatusError("Falha ao consultar a recuperação de arquivos: " + String(error));
    });
  }, [runtimeStatus, projectRoot]);

  useEffect(() => {
    if (activeNav !== "skills" || runtimeStatus !== "online" || !projectRoot) return;
    const commandId = "skills-list-" + crypto.randomUUID();
    setSkillsLoading(true);
    setSkillsError(null);
    void invoke("send_runtime_command", {
      message: { type: "skills.list", schema_version: 1, command_id: commandId, payload: { project_root: projectRoot } },
    }).catch(error => {
      setSkillsLoading(false);
      setSkillsError("Falha ao consultar o catálogo de Skills: " + String(error));
    });
  }, [activeNav, runtimeStatus, projectRoot]);

  useEffect(() => {
    if (!importedGoogleFontNames().includes("Shantell Sans")) {
      setGoogleFontUrl("https://fonts.google.com/specimen/Shantell+Sans");
      void importGoogleFont(false);
    }
  }, []);

  useEffect(() => {
    const savedFonts = (() => { try { return JSON.parse(localStorage.getItem("kardecagent.studio.googleFonts") || "{}") as Record<string, string>; } catch { return {}; } })();
    const style = document.createElement("style");
    style.id = "kardecagent-google-fonts";
    style.textContent = Object.values(savedFonts).join("\n");
    document.head.appendChild(style);
    return () => style.remove();
  }, [googleFontRevision]);

  useEffect(() => () => { if (startupTimer.current) window.clearTimeout(startupTimer.current); }, []);
  useEffect(() => {
    const history = chatHistoryRef.current;
    if (history) history.scrollTo({ top: history.scrollHeight, behavior: "auto" });
  }, [chatMessages, activeNav, agentPaneCollapsed]);
  useEffect(() => {
    function handleWorkspaceSearchShortcut(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "p") {
        event.preventDefault();
        if (projectRoot) {
          setFileSearchOpen(true);
          setFileSearchError(null);
        }
      } else if (event.key === "Escape") {
        setFileSearchOpen(false);
      }
    }
    window.addEventListener("keydown", handleWorkspaceSearchShortcut);
    return () => window.removeEventListener("keydown", handleWorkspaceSearchShortcut);
  }, [projectRoot]);


  useEffect(() => {
    let active = true;
    const output = listen<string>("terminal-output", event => {
      if (active) setTerminalOutput(items => [...items, event.payload].slice(-1000));
    });
    const exited = listen("terminal-exited", () => {
      if (active) {
        void invoke<TerminalDiagnostics>("terminal_diagnostics").then(diagnostics => {
          if (!active) return;
          setTerminalDiagnostics(diagnostics);
          setTerminalReady(false);
          setTerminalOutput(items => [...items, diagnostics.running
            ? "[A saída do terminal foi fechada; o processo ainda está ativo. Encerre-o antes de iniciar outro.]"
            : "[Terminal encerrado · código " + (diagnostics.last_exit_code ?? "desconhecido") + "]"
          ].slice(-1000));
        }).catch(error => {
          if (active) {
            setTerminalReady(false);
            setTerminalOutput(items => [...items, "[Falha ao consultar o terminal: " + String(error) + "]"].slice(-1000));
          }
        });
      }
    });
    return () => {
      active = false;
      output.then(stop => stop());
      exited.then(stop => stop());
      void invoke("stop_integrated_terminal").catch(() => undefined);
    };
  }, []);

  useEffect(() => {
    let active = true;
    const unlisten = listen<Record<string, any>>("runtime-message", event => {
      if (!active) return;
      const message = event.payload;
      if (typeof message.event_id === "string") {
        if (seenEventIds.current.has(message.event_id)) return;
        seenEventIds.current.add(message.event_id);
        if (seenEventIds.current.size > 500) {
          const oldest = seenEventIds.current.values().next().value;
          if (oldest) seenEventIds.current.delete(oldest);
        }
      }
      if (message.type === "files.transaction.recovery.status.response") {
        setRecoveryStatusLoading(false);
        const result = message.payload as { available?: boolean; conflicts?: TransactionRecoveryConflict[]; message?: string } | undefined;
        if (!result?.available || !Array.isArray(result.conflicts)) {
          setRecoveryStatusError(result?.message || "Não foi possível consultar as transações pendentes.");
          return;
        }
        setRecoveryConflicts(result.conflicts);
        setRecoveryStatusError(null);
        return;
      }
      if (message.type === "files.restore.preview.response") {
        setRestoreBusyPath(null);
        const result = message.payload as { available?: boolean; preview_id?: string; path?: string; conflict?: boolean; can_restore?: boolean; diff_available?: boolean; diff_truncated?: boolean; diff?: string | null; current_exists?: boolean; restore_exists?: boolean; actual_current_sha256?: string | null; restore_sha256?: string | null; message?: string } | undefined;
        if (!result?.available || !result.preview_id) {
          setRestoreNotice(result?.message || "Não foi possível preparar a restauração.");
          return;
        }
        setRestorePreview(result as NonNullable<typeof restorePreview>);
        return;
      }
      if (message.type === "files.restore.apply.response") {
        setRestoreBusyPath(null);
        const result = message.payload as { available?: boolean; restored?: boolean; path?: string; undo_id?: string; exists_after?: boolean; message?: string } | undefined;
        if (!result?.available || !result.restored || !result.undo_id || !result.path) {
          setRestoreNotice(result?.message || "A restauração não foi aplicada.");
          return;
        }
        setRestorePreview(null);
        setRestoreUndo({ undo_id: result.undo_id, path: result.path });
        setRestoreNotice("Versão anterior restaurada com sucesso: " + result.path);
        setProjectTreeRevision(value => value + 1);
        if (result.exists_after === false) {
          setOpenTabs(tabs => tabs.filter(tab => tab.path !== result.path));
          if (openedPath === result.path) { setOpenedPath(null); setFileContent(""); setFileDirty(false); }
        } else if (openTabs.some(tab => tab.path === result.path)) {
          void invoke<string>("read_project_file", { projectRoot, filePath: result.path }).then(content => {
            setOpenTabs(tabs => tabs.map(tab => tab.path === result.path ? { ...tab, content, dirty: false } : tab));
            if (openedPath === result.path) { setFileContent(content); setFileDirty(false); }
          }).catch(error => setRestoreNotice("Arquivo restaurado; falha ao atualizar o editor: " + String(error)));
        }
        return;
      }
      if (message.type === "files.restore.undo.response") {
        setRestoreBusyPath(null);
        const result = message.payload as { available?: boolean; restored?: boolean; path?: string; exists_after?: boolean; message?: string } | undefined;
        if (!result?.available || !result.restored || !result.path) {
          setRestoreNotice(result?.message || "Não foi possível desfazer a restauração.");
          return;
        }
        setRestoreUndo(null);
        setRestoreNotice("Restauração desfeita: " + result.path);
        setProjectTreeRevision(value => value + 1);
        if (result.exists_after === false) {
          setOpenTabs(tabs => tabs.filter(tab => tab.path !== result.path));
          if (openedPath === result.path) { setOpenedPath(null); setFileContent(""); setFileDirty(false); }
        } else if (openTabs.some(tab => tab.path === result.path)) {
          void invoke<string>("read_project_file", { projectRoot, filePath: result.path }).then(content => {
            setOpenTabs(tabs => tabs.map(tab => tab.path === result.path ? { ...tab, content, dirty: false } : tab));
            if (openedPath === result.path) { setFileContent(content); setFileDirty(false); }
          }).catch(error => setRestoreNotice("Alteração desfeita; falha ao atualizar o editor: " + String(error)));
        }
        return;
      }
      if (message.type === "editor.rename.preview.response") {
        const result = message.payload as { available?: boolean; preview_id?: string; old_name?: string; new_name?: string; changes?: Array<{ path: string }>; diff?: string; message?: string } | undefined;
        if (!result?.available || !result.preview_id) {
          setSemanticNotice(result?.message || "Não foi possível preparar a renomeação.");
          return;
        }
        const files = (result.changes || []).map(change => change.path);
        const diff = result.diff || "(Jedi não retornou um diff textual.)";
        const excerpt = diff.length > 12000 ? diff.slice(0, 12000) + "\n\n[Diff truncado na prévia]" : diff;
        const approved = window.confirm(
          "Renomear símbolo " + (result.old_name || "selecionado") + " para " + (result.new_name || "") +
          "?\n\nArquivos afetados (" + files.length + "):\n" + files.join("\n") +
          "\n\nPRÉVIA DAS ALTERAÇÕES\n" + excerpt +
          "\n\nSomente confirme se deseja aplicar estas alterações."
        );
        const commandId = "rename-" + crypto.randomUUID();
        void invoke("send_runtime_command", {
          message: {
            type: approved ? "editor.rename.apply" : "editor.rename.cancel",
            schema_version: 1,
            command_id: commandId,
            payload: { preview_id: result.preview_id },
          },
        }).catch(error => setSemanticNotice("Falha ao responder à prévia de renomeação: " + String(error)));
        setSemanticNotice(approved ? "Aplicando renomeação semântica..." : "Renomeação cancelada.");
        return;
      }
      if (message.type === "editor.rename.apply.response") {
        const result = message.payload as { available?: boolean; applied?: boolean; files?: string[]; message?: string } | undefined;
        if (!result?.available || !result.applied) {
          setSemanticNotice(result?.message || "Não foi possível aplicar a renomeação.");
          return;
        }
        const changed = new Set(result.files || []);
        void Promise.all([...changed].map(async path => [path, await invoke<string>("read_project_file", { projectRoot, filePath: path })] as const))
          .then(entries => {
            const contentByPath = new Map(entries);
            setOpenTabs(tabs => tabs.map(tab => contentByPath.has(tab.path)
              ? { ...tab, content: contentByPath.get(tab.path)!, dirty: false }
              : tab));
            if (openedPath && contentByPath.has(openedPath)) {
              setFileContent(contentByPath.get(openedPath)!);
              setFileDirty(false);
            }
            return invoke<ProjectEntry[]>("read_project_entries", { projectRoot, projectPath: projectRoot });
          })
          .then(entries => { setProjectEntries(entries); if (projectRoot) void refreshProjectCompletionIndex(projectRoot, entries); })
          .catch(error => setSemanticNotice("Renomeação aplicada, mas falhou a atualização dos arquivos abertos: " + String(error)));
        setToolEditorDiagnostics([]);
        setSemanticNotice("Símbolo renomeado em " + (result.files || []).length + " arquivo(s).");
        return;
      }
      if (message.type === "editor.rename.cancel.response") return;
      if (message.type === "editor.code_actions.response") {
        const commandId = typeof message.command_id === "string" ? message.command_id : "";
        const request = codeActionRequest.current;
        if (!request || request.commandId !== commandId) return;
        codeActionRequest.current = null;
        setCodeActionsBusy(false);
        if (openedPathRef.current !== request.path || editorRef.current?.value !== request.source) {
          setSemanticNotice("O arquivo mudou durante a análise. Solicite as ações rápidas novamente.");
          return;
        }
        const result = message.payload as PythonCodeActionsResponse | undefined;
        if (!result?.available) {
          setCodeActions([]);
          codeActionSource.current = null;
          setSemanticNotice(result?.message || "Não foi possível obter ações rápidas.");
          return;
        }
        codeActionSource.current = request.source;
        setCodeActions(result.actions || []);
        setSemanticNotice(result.message || ((result.actions || []).length + " ação(ões) rápida(s) disponível(is)."));
        return;
      }
      if (message.type === "editor.semantic.response") {
        const commandId = typeof message.command_id === "string" ? message.command_id : "";
        const request = semanticRequests.current.get(commandId);
        if (!request) return;
        semanticRequests.current.delete(commandId);
        if (latestSemanticRequest.current[request.action] !== commandId) return;
        const result = message.payload as SemanticResponse | undefined;
        if (!result) return;
        if (!result.available) {
          if (result.message) setSemanticNotice(result.message);
          return;
        }
        setSemanticNotice(result.message || null);
        if (request.action === "signature") {
          if (editorRef.current?.value !== request.source) return;
          setSignatureHelp(result.items[0] || null);
        } else if (request.action === "complete") {
          if (editorRef.current?.value !== request.source) return;
          const prefix = request.source.slice(0, request.cursor).match(/[A-Za-z_$][\w$]*$/)?.[0] || "";
          const semanticItems: EditorCompletion[] = result.items
            .filter(item => typeof item.name === "string" && item.name && item.name.toLocaleLowerCase().startsWith(prefix.toLocaleLowerCase()) && item.name !== prefix)
            .map(item => ({
              label: item.name || "",
              insertText: item.insert_text || item.name || "",
              detail: item.detail || item.doc || item.kind || "Símbolo Python",
              kind: "symbol" as const,
            }));
          const lexical = getEditorCompletions(request.source, "py", request.cursor, [], true);
          completionRange.current = { start: lexical.start, end: lexical.end };
          const merged = new Map<string, EditorCompletion>();
          for (const item of [...semanticItems, ...lexical.items]) if (!merged.has(item.label)) merged.set(item.label, item);
          setEditorCompletions([...merged.values()].slice(0, 20));
          setActiveCompletionIndex(0);
        } else if (request.action === "diagnostics") {
          const diagnostics: EditorDiagnostic[] = result.items.map(item => ({
            file: item.path || request.path,
            line: Math.max(1, item.line || 1),
            column: Math.max(1, (item.column ?? 0) + 1),
            severity: "error",
            code: "PY",
            message: item.description || "Erro de sintaxe Python",
            source: "jedi",
          }));
          setToolEditorDiagnostics(items => [...items.filter(item => item.source !== "jedi"), ...diagnostics]);
        } else if (request.action === "definition") {
          const target = result.items.find(item => item.path && item.line);
          if (!target?.path || !target.line) {
            setSemanticNotice("Nenhuma definição encontrada no workspace.");
          } else {
            setPendingSemanticJump({ path: target.path, line: target.line, column: Math.max(1, (target.column ?? 0) + 1) });
          }
        } else if (request.action === "references") {
          const references: EditorDiagnostic[] = result.items.filter(item => item.path && item.line).map(item => ({
            file: item.path || request.path,
            line: Math.max(1, item.line || 1),
            column: Math.max(1, (item.column ?? 0) + 1),
            severity: "info",
            code: "REF",
            message: item.description || ("Referência: " + (item.name || "símbolo")),
            source: "jedi",
          }));
          setToolEditorDiagnostics(items => [...items.filter(item => !(item.source === "jedi" && item.code === "REF")), ...references]);
          setBottomPanel("Problemas");
          setSemanticNotice(references.length + " referência(s) encontrada(s).");
        }
        return;
      }
      if (message.type === "skills.response") {
        const result = message.payload as { ok?: boolean; skills?: typeof skillItems; approved_ids?: string[]; skill_id?: string; saved_id?: string; installed_id?: string; instructions?: string; preview?: NonNullable<typeof skillImportPreview>; learning_report?: SkillLearningReport; message?: string } | undefined;
        setSkillsLoading(false);
        if (!result?.ok) {
          setSkillsError(result?.message || "Não foi possível atualizar o catálogo de Skills.");
          return;
        }
        if (result.skill_id && typeof result.instructions === "string") {
          setSkillForm(value => ({ ...value, instructions: result.instructions || "" }));
          return;
        }
        if (result.preview) {
          setSkillImportPreview(result.preview);
          return;
        }
        if (result.learning_report) {
          setSkillLearningReport(result.learning_report);
          return;
        }
        if (result.installed_id) {
          setSkillImportPreview(null);
          setSkillsNotice("Skill " + result.installed_id + " importada. Autorize-a na lista para permitir seu uso.");
        }
        if (result.skills) setSkillItems(result.skills);
        if (result.approved_ids) setSkillApprovedIds(result.approved_ids);
        if (result.saved_id) setSkillFormOpen(false);
        setSkillsError(null);
        return;
      }
      if (message.type === "runtime.heartbeat") {
        lastRuntimeHeartbeatAt.current = Date.now();
        return;
      }
      if (message.type === "runtime.model_status") {
        setModelAvailability(message.status === "available" ? "available" : "unavailable");
        return;
      }
      if (message.type === "runtime.ready") {
        setAppsSearchEnabled(false);
        setObscuraEnabled(false);
        setModelAvailability("checking");
        if (typeof message.project_root === "string" && message.project_root.trim()) {
          // Use the canonical workspace path reported by the Core for memory and file commands.
          setProjectRoot(message.project_root);
        }
        lastRuntimeHeartbeatAt.current = Date.now();
        if (startupTimer.current) window.clearTimeout(startupTimer.current);
        startupTimer.current = null;
        setRuntimeStatus("online");
        setRuntimeLimits(message.limits || null);
        setRuntimeError(null);
      } else if (message.type === "workspace.changed") {
        if (startupTimer.current) window.clearTimeout(startupTimer.current);
        startupTimer.current = null;
        setRuntimeStatus("online");
        setRuntimeError(null);
        void refreshCoreDiagnostics();
      } else if (message.type === "approval.requested") {
        setRuntimeTasks(items => items.map(task => (message.execution_id ? task.executionId === message.execution_id : task.id === message.task_id) ? { ...task, status: "Aguardando aprovação" } : task));
        const approval = { approvalId: message.payload.approval_id, kind: message.payload.kind, summary: message.payload.summary, risk: message.payload.risk };
        setPendingApproval(approval);
        setApprovalHistory(items => [...items.filter(item => item.approvalId !== approval.approvalId), { ...approval, status: "Pendente" }].slice(-30));
        setRuntimeEvents(items => [...items, { id: message.event_id, type: message.type, message: approval.kind === "model_switch" ? "Troca de modelo aguardando sua aprovação." : approval.kind === "specialist_dispatch" ? "Despacho de especialista aguardando sua aprovação." : "Plano aguardando sua aprovação.", taskId: message.task_id, executionId: message.execution_id }].slice(-250));
      } else if (message.type === "core.event") {
        const coreType = message.payload?.event_type || "core.event";
        const eventData = message.payload?.data || {};
        const board = eventData.board;
        if (coreType === "editor.open_file_requested" && typeof eventData.path === "string") {
          const requestedPath = eventData.path.split(String.fromCharCode(92)).join("/");
          const entry = projectEntries.find(item => !item.is_dir && item.path.split(String.fromCharCode(92)).join("/") === requestedPath)
            || { name: requestedPath.split("/").pop() || requestedPath, path: requestedPath, is_dir: false };
          void openEntry(entry);
        }
        if (coreType === "model_request_started") setRuntimeActivity("Aguardando resposta do modelo");
        if (coreType === "model_response_received") setRuntimeActivity("Interpretando resposta do modelo");
        if (coreType === "tool_started") setRuntimeActivity("Executando ferramenta: " + String(eventData.tool || "ação"));
        if (["tool_result", "tool_error", "model_request_failed"].includes(coreType)) setRuntimeActivity("Atualizando estado da execução");
        if (coreType === "plan_created" && Array.isArray(eventData.plan?.steps)) {
          setRuntimePlanSteps(eventData.plan.steps.map((title: string, index: number) => ({ step: index + 1, title, status: "pending" })));
        }
        if ((coreType === "plan_step_started" || coreType === "subtask_started") && message.execution_id) {
          if (message.type === "task.failed") {
          setRuntimePlanSteps(items => items.map(step => step.status === "running"
            ? { ...step, status: message.payload?.recoverable ? "interrupted" : "failed" }
            : step));
        }
        setRuntimeTasks(items => items.map(task => task.executionId === message.execution_id ? { ...task, status: "Em execução" } : task));
        }
        if (coreType === "plan_step_started" && Number.isInteger(eventData.step)) {
          setActiveRuntimeStep(eventData.step);
          setRuntimePlanSteps(items => items.map(item => item.step === eventData.step ? { ...item, status: "running", updated_at: message.timestamp } : item));
        }
        if (coreType === "plan_step_completed" && Number.isInteger(eventData.step)) {
          setRuntimePlanSteps(items => items.map(item => item.step === eventData.step ? { ...item, status: "completed", evidence: typeof eventData.evidence === "string" ? eventData.evidence : undefined, updated_at: message.timestamp } : item));
          setActiveRuntimeStep(null);
        }
        if (board && Array.isArray(board.subtasks)) {
          setRuntimeSubtasks(board.subtasks);
          const running = board.subtasks.find((item: RuntimeSubtask) => item.status === "running");
          setActiveRuntimeSubtask(running?.id || null);
          setActiveRuntimeStep(running?.plan_steps?.[0] || null);
        }
        if (coreType === "status_changed" && eventData.to_status) {
          setRuntimeTasks(items => items.map(task => (message.execution_id ? task.executionId === message.execution_id : task.id === message.task_id) ? { ...task, status: taskStatusLabel(String(eventData.to_status)) } : task));
        }
        if (coreType === "subtask_started") {
          setActiveRuntimeSubtask(eventData.subtask_id || null);
          setActiveRuntimeStep(eventData.plan_steps?.[0] || null);
        }
        if (coreType === "subtask_progress") {
          setActiveRuntimeSubtask(eventData.subtask_id || null);
          setActiveRuntimeStep(eventData.parent_plan_step || eventData.plan_step || null);
        }
        if (["subtask_completed", "subtask_failed", "subtask_blocked"].includes(coreType)) {
          setActiveRuntimeSubtask(null);
          setActiveRuntimeStep(null);
        }
        setRuntimeEvents(items => [...items, {
          id: message.event_id, type: coreType, message: message.payload.message,
          timestamp: message.timestamp || new Date().toISOString(), taskId: message.task_id, executionId: message.execution_id, data: eventData
        }].slice(-250));
      } else if (message.type === "task.deleted") {
        pendingTaskDeleteCommands.current.delete(message.task_id);
        setDeletingTaskIds(items => items.filter(id => id !== message.task_id));
        setRuntimeTasks(items => items.filter(task => task.id !== message.task_id));
        setRuntimeEvents(items => [...items, { id: message.event_id || crypto.randomUUID(), type: message.type, message: "Tarefa removida permanentemente do histórico local." }].slice(-100));
      } else if (message.type === "task.created") {
        // Restored records are history only; they are not live executions.
        setRuntimeBusy(!message.payload?.restored);
        setRuntimeActivity(message.payload?.restored ? "Histórico restaurado; aguardando retomada explícita" : "Iniciando execução");
        setRuntimeSubtasks([]);
        setRuntimePlanSteps([]);
        setActiveRuntimeSubtask(null);
        setActiveRuntimeStep(null);
        setRuntimeTasks(items => [...items, { id: message.task_id, executionId: message.execution_id, title: message.payload.title, status: message.payload?.resumed ? "Retomando" : message.payload?.restored ? "Restaurada" : "Recebida", recoverable: false }].slice(-50));
        setRuntimeEvents(items => [...items, { id: message.event_id, type: message.type, message: message.payload.title, timestamp: message.timestamp, taskId: message.task_id, executionId: message.execution_id }].slice(-250));
      } else if (message.type === "task.completed" || message.type === "task.failed") {
        // Startup history replay is informational; it must not look like a new
        // assistant answer or alter the state of a task currently running.
        const restoredExecution = Boolean(message.payload?.restored)
          || String(message.execution_id || "").startsWith("restored:");
        if (!restoredExecution) {
          setRuntimeBusy(false);
          setRuntimeActivity("");
          // Live task results are useful conversation output. Historical terminal
          // events (including older runtimes without payload.restored) stay in Tasks.
          const summary = message.payload?.result_summary || message.payload?.message
            || (message.type === "task.completed" ? "Tarefa concluída." : "A tarefa falhou.");
          setChatMessages(items => [...items, {
            id: message.event_id || crypto.randomUUID(),
            role: "assistant" as const,
            text: summary,
            createdAt: message.timestamp || new Date().toISOString(),
            status: message.type === "task.failed" ? "failed" as const : undefined
          }].slice(-100));
          setPendingApproval(null);
          setApprovalSubmitting(false);
        }
        setRuntimeTasks(items => items.map(task => task.executionId === message.execution_id ? {
          ...task,
          status: message.type === "task.completed" ? "Concluída" : message.payload?.recoverable ? "Recuperável" : "Falhou",
          recoverable: message.type === "task.failed" && Boolean(message.payload?.recoverable)
        } : task));
        setActiveRuntimeSubtask(null);
        setActiveRuntimeStep(null);
        const terminalSummary = message.payload?.result_summary || message.payload?.message ||
          (message.type === "task.completed" ? "Tarefa concluída." : "A tarefa falhou.");
        setRuntimeEvents(items => [...items, { id: message.event_id, type: message.type, message: terminalSummary, timestamp: message.timestamp, taskId: message.task_id, executionId: message.execution_id }].slice(-250));
      } else if (message.type === "command.accepted" && message.command_id === pendingInstructionCommandId.current) {
        const acceptedId = pendingInstructionCommandId.current;
        pendingInstructionCommandId.current = null;
        setChatMessages(items => items.map(item => item.commandId === acceptedId ? { ...item, status: "sent" } : item));
      } else if (message.type === "cognitive.registry.snapshot") {
        if (!message.command_id || message.command_id !== cognitiveRegistryCommandId.current) return;
        cognitiveRegistryCommandId.current = null;
        setCognitiveRegistryLoading(false);
        setCognitiveRegistrySaving(false);
        const snapshot = message.payload?.snapshot;
        if (!snapshot || typeof snapshot !== "object") {
          setCognitiveRegistryError("O Core retornou um registro cognitivo inválido.");
          return;
        }
        setCognitiveRegistryDraft(JSON.stringify(snapshot, null, 2));
        setCognitiveRegistryError(null);
        setCognitiveRegistryNotice("Registros do projeto carregados e validados pelo Core.");
      } else if (message.type === "cognitive.registry.error") {
        if (message.command_id && message.command_id !== cognitiveRegistryCommandId.current) return;
        cognitiveRegistryCommandId.current = null;
        setCognitiveRegistryLoading(false);
        setCognitiveRegistrySaving(false);
        setCognitiveRegistryError(message.payload?.message || "Não foi possível acessar os registros cognitivos.");
        setCognitiveRegistryNotice(null);
      } else if (message.type === "apps.permission.response") {
        if (message.payload?.available !== true) setAppsSearchError(message.payload?.message || "Não foi possível atualizar a autorização do aplicativo.");
      } else if (message.type === "apps.search.response") {
        if (message.command_id !== appsSearchCommandId.current) return;
        appsSearchCommandId.current = null;
        setAppsSearchLoading(false);
        setObscuraAvailable(message.payload?.obscura_available === true);
        if (message.payload?.available !== true) {
          setAppsSearchError(message.payload?.message || "A pesquisa não está disponível.");
          setAppsSearchResults([]);
        } else {
          setAppsSearchResults(Array.isArray(message.payload?.results) ? message.payload.results : []);
          setAppsSearchError(null);
        }
      } else if (message.type === "apps.page.response") {
        if (message.command_id !== appsPageCommandId.current) return;
        appsPageCommandId.current = null;
        setAppsPageLoading(false);
        if (message.payload?.available === true && typeof message.payload?.markdown === "string") setAppsPageMarkdown(message.payload.markdown);
        else setAppsSearchError(message.payload?.message || "Obscura não conseguiu ler a página.");
      } else if (message.type === "memory.snapshot" || message.type === "memory.updated") {
        if (!finishMemoryRequest(message.command_id)) return;
        setMemoryItems(Array.isArray(message.payload?.items) ? message.payload.items : []);
        setMemoryLoaded(true);
        setMemoryError(null);
      } else if (message.type === "memory.error") {
        finishMemoryRequest(message.command_id);
        setMemoryError(message.payload?.message || "Não foi possível consultar a memória.");
      } else if (message.type === "chat.failed") {
        setRuntimeBusy(false);
        const failure = message.payload?.message || "Falha ao responder. Tente novamente.";
        const failureId = "chat-error-" + (message.command_id || crypto.randomUUID());
        setChatMessages(items => [...items, { id: failureId, role: "assistant" as const, text: failure, createdAt: new Date().toISOString(), status: "failed" as const }].slice(-100));
        setRuntimeError(null);
        setRuntimeEvents(items => [...items, { id: failureId, type: "chat.failed", message: failure, data: { failure_diagnostic: message.payload?.failure_diagnostic } }].slice(-100));
      } else if (message.type === "assistant.response") {
        const responseText = message.payload?.message || "Não consegui formular uma resposta para essa mensagem.";
        const responseId = "chat-" + (message.command_id || crypto.randomUUID());
        setChatMessages(items => [...items, { id: responseId, role: "assistant" as const, text: responseText, createdAt: new Date().toISOString() }].slice(-100));
        setRuntimeBusy(false);
        setRuntimeError(null);
        setRuntimeEvents(items => [...items, { id: responseId, type: message.intent === "clarify" ? "intent.clarification" : "chat.response", message: responseText }].slice(-100));
      } else if (message.type === "command.accepted" && message.command_id === approvalCommandId.current) {
        approvalCommandId.current = null;
        setApprovalSubmitting(false);
        setApprovalHistory(items => items.map(item => item.approvalId === pendingApproval?.approvalId ? { ...item, status: "Decisão confirmada" } : item));
        setPendingApproval(null);
        setRuntimeTasks(items => items.map(task => task.status === "Aguardando aprovação" ? { ...task, status: "Decisão enviada" } : task));
      } else if (message.type === "runtime.error" || message.type === "command.rejected") {
        const rejection = message.message || message.reason || "Falha de comunicação com o runtime.";
        if (message.type === "command.rejected") {
          if (message.command_id === approvalCommandId.current) {
            approvalCommandId.current = null;
            setApprovalSubmitting(false);
          } else if (message.command_id === memoryCommandId.current) {
            finishMemoryRequest(message.command_id);
            setMemoryError(rejection);
          } else {
            const deletedTask = [...pendingTaskDeleteCommands.current.entries()].find(([, id]) => id === message.command_id);
            if (deletedTask) {
              pendingTaskDeleteCommands.current.delete(deletedTask[0]);
              setDeletingTaskIds(items => items.filter(id => id !== deletedTask[0]));
              setRuntimeError("A exclusão da tarefa foi rejeitada: " + rejection);
            } else setRuntimeBusy(false);
          }
        }
        if (message.type === "command.rejected" && message.command_id === pendingInstructionCommandId.current) {
          const rejectedId = pendingInstructionCommandId.current;
          pendingInstructionCommandId.current = null;
          setChatMessages(items => items.map(item => item.commandId === rejectedId ? { ...item, status: "rejected", text: item.text + "\n\nNão enviada pelo Core: " + rejection } : item));
          setRuntimeBusy(false);
        }
        setRuntimeError(rejection);
      }
    });
    const streamClosed = listen("runtime-stream-closed", () => {
      if (active) {
        if (startupTimer.current) window.clearTimeout(startupTimer.current);
        startupTimer.current = null;
        void invoke<CoreDiagnostics>("runtime_diagnostics").then(diagnostics => {
          setCoreDiagnostics(diagnostics);
          lastRuntimeHeartbeatAt.current = null;
          setRuntimeStatus("offline");
          if (!diagnostics.running) {
            setRuntimeBusy(false);
            setRuntimeSubtasks([]);
            setRuntimePlanSteps([]);
            setActiveRuntimeSubtask(null);
            setActiveRuntimeStep(null);
            setPendingApproval(null);
            setApprovalSubmitting(false);
            approvalCommandId.current = null;
          }
          setRuntimeError(current => current || (diagnostics.running
            ? "O canal de saída do Core foi fechado, mas o processo ainda está ativo. A tarefa não foi reiniciada; feche o Studio para encerrar o processo com segurança e recupere a tarefa ao reabrir."
            : diagnostics.last_exit_code === null
              ? "O processo Python encerrou a conexão."
              : "O processo Python encerrou com código " + diagnostics.last_exit_code + "."));
        }).catch(error => {
          setRuntimeStatus("offline");
          setRuntimeError("Não foi possível consultar o estado do Core: " + String(error));
        });
      }
    });
    const stderr = listen<string>("runtime-stderr", event => {
      if (!active || !event.payload.trim()) return;
      const line = event.payload.slice(0, 2000);
      setRuntimeEvents(items => [...items, { id: crypto.randomUUID(), type: "runtime.log", message: line }].slice(-100));
      if (/\b(ERROR|CRITICAL|Traceback|Exception)\b/.test(line)) setRuntimeError(line);
    });
    const protocolError = listen<string>("runtime-protocol-error", event => {
      if (active) setRuntimeError("Falha no protocolo do runtime: " + event.payload.slice(0, 1000));
    });
    runtimeListenersReady.current = Promise.all([unlisten, streamClosed, stderr, protocolError]).then(() => undefined);
    return () => {
      active = false;
      unlisten.then(stop => stop());
      streamClosed.then(stop => stop());
      stderr.then(stop => stop());
      protocolError.then(stop => stop());
      // Listener lifecycle is independent from the Core process lifecycle.
      // The runtime is stopped explicitly when changing workspace or exiting the app.
    };
  }, []);


  // A live child process must keep sending heartbeats even while an LLM call blocks
  // the command loop. A stale stream is marked offline, never restarted automatically.
  useEffect(() => {
    if (runtimeStatus !== "online") return;
    const watchdog = window.setInterval(() => {
      const last = lastRuntimeHeartbeatAt.current;
      if (last === null || Date.now() - last <= 20000) return;
      lastRuntimeHeartbeatAt.current = null;
      void invoke<CoreDiagnostics>("runtime_diagnostics").then(diagnostics => {
        setCoreDiagnostics(diagnostics);
        setRuntimeStatus("offline");
        if (!diagnostics.running) {
          setRuntimeBusy(false);
          setRuntimeSubtasks([]);
          setRuntimePlanSteps([]);
          setActiveRuntimeSubtask(null);
          setActiveRuntimeStep(null);
          setPendingApproval(null);
          setApprovalSubmitting(false);
          approvalCommandId.current = null;
        }
        setRuntimeError(diagnostics.running
          ? "O Core continua ativo, mas não envia heartbeats há mais de 20 segundos. Nenhuma reinicialização automática foi feita para não interromper uma possível gravação. Feche o Studio para encerrar o processo com segurança; a tarefa persistida poderá ser recuperada."
          : "O Core parou de responder e o processo foi encerrado. Consulte Configurações → Diagnóstico.");
      }).catch(error => {
        setRuntimeStatus("offline");
        setRuntimeError("O heartbeat do Core expirou e o diagnóstico falhou: " + String(error));
      });
    }, 5000);
    return () => window.clearInterval(watchdog);
  }, [runtimeStatus]);

  useEffect(() => {
    setToolEditorDiagnostics([]);
    setCodeActions([]);
    setCodeActionsBusy(false);
    codeActionSource.current = null;
    codeActionRequest.current = null;
    setEditorCompletions([]);
    setActiveCompletionIndex(0);
    setSemanticNotice(null);
    semanticRequests.current.clear();
    latestSemanticRequest.current = {};
    if (semanticCompletionTimer.current !== null) window.clearTimeout(semanticCompletionTimer.current);
    semanticCompletionTimer.current = null;
  }, [openedPath]);

  useEffect(() => {
    setToolEditorDiagnostics([]);
  }, [fileContent]);

  useEffect(() => {
    setGitStatus(null);
    setGitSelectedFile(null);
    setGitDiff(null);
    setGitError(null);
    if (bottomPanel === "Alterações" && projectRoot) void refreshGitStatus();
  }, [projectRoot]);

  useEffect(() => {
    if (bottomPanel === "Alterações" && projectRoot && !runtimeBusy) void refreshGitStatus();
  }, [runtimeBusy, bottomPanel, projectRoot]);

  // Persist the current workspace transcript independently from startup restoration.
  useEffect(() => {
    if (!projectRoot) return;
    try {
      const key = "kardecagent.studio.workspace." + projectRoot;
      localStorage.setItem(key, JSON.stringify({
        version: 1, savedAt: new Date().toISOString(),
        chatMessages: chatMessages.slice(-100), runtimeTasks: runtimeTasks.slice(-50),
        runtimeEvents: runtimeEvents.slice(-100), runtimePlanSteps: runtimePlanSteps.slice(0, 100),
        runtimeSubtasks: runtimeSubtasks.slice(0, 100)
      }));
    } catch (error) {
      console.warn("Não foi possível persistir o histórico local do workspace.", error);
    }
  }, [projectRoot, chatMessages, runtimeTasks, runtimeEvents, runtimePlanSteps, runtimeSubtasks]);

  // Restore the last opened project once, after the component has mounted.
  useEffect(() => {
    let active = true;
    const lastProject = localStorage.getItem("kardecagent.studio.lastProject");
    if (!lastProject) return;
    void (async () => {
      const restored = await activateProject(lastProject);
      if (!active || !restored) return;
      setRuntimeEvents(items => [
        ...items,
        { id: crypto.randomUUID(), type: "workspace.restored", message: "Último projeto restaurado: " + lastProject }
      ].slice(-100));
    })();
    return () => { active = false; };
  }, []);

  async function startTerminal() {
    if (!projectRoot) { setProjectError("Abra um projeto antes de iniciar o terminal."); return; }
    try {
      await invoke("start_integrated_terminal", { projectPath: projectRoot, shellName: settings.shell });
      const diagnostics = await invoke<TerminalDiagnostics>("terminal_diagnostics");
      setTerminalDiagnostics(diagnostics);
      setTerminalReady(diagnostics.running);
      setTerminalOutput(items => [...items, "[Terminal iniciado em " + projectRoot + " · PID " + (diagnostics.pid ?? "—") + "]"].slice(-1000));
      setBottomPanel("Terminal");
    } catch (error) { setProjectError("Não foi possível iniciar o terminal: " + String(error)); }
  }
  async function sendTerminalCommand() {
    const command = terminalInput;
    if (!command.trim() || !terminalReady) return;
    setTerminalOutput(items => [...items, (settings.shell === "cmd" ? ">" : "PS>") + " " + command]);
    setTerminalInput("");
    try { await invoke("write_integrated_terminal", { input: command }); }
    catch (error) { setTerminalOutput(items => [...items, "Erro: " + String(error)]); }
  }
  async function stopTerminal() {
    try {
      await invoke("stop_integrated_terminal");
      const diagnostics = await invoke<TerminalDiagnostics>("terminal_diagnostics");
      setTerminalDiagnostics(diagnostics);
      setTerminalOutput(items => [...items, "[Terminal encerrado · código " + (diagnostics.last_exit_code ?? "desconhecido") + "]"].slice(-1000));
    } catch (error) {
      setTerminalOutput(items => [...items, "[Falha ao encerrar terminal: " + String(error) + "]"].slice(-1000));
    }
    setTerminalReady(false);
  }

  function requestFileRestore(change: RuntimeFileChange) {
    if (!projectRoot || runtimeStatus !== "online" || restoreBusyPath) return;
    if (openTabs.some(tab => tab.path === change.path && tab.dirty) || (openedPath === change.path && fileDirty)) {
      setRestoreNotice("Salve ou descarte as alterações locais deste arquivo antes de solicitar a restauração.");
      return;
    }
    const record = runtimeRestoreRecord(runtimeEvents, change.path, change.sha256_after);
    if (!record || typeof record.before_data_b64 !== "string" && record.exists_before === true) {
      setRestoreNotice("O snapshot original desta alteração não está disponível para restauração.");
      return;
    }
    const commandId = "restore-preview-" + crypto.randomUUID();
    setRestoreBusyPath(change.path);
    setRestoreNotice(null);
    setRestorePreview(null);
    void invoke("send_runtime_command", {
      message: {
        type: "files.restore.preview",
        schema_version: 1,
        command_id: commandId,
        payload: { project_root: projectRoot, change: record },
      },
    }).catch(error => {
      setRestoreBusyPath(null);
      setRestoreNotice("Falha ao preparar a restauração: " + String(error));
    });
  }

  function cancelFileRestorePreview() {
    const previewId = restorePreview?.preview_id;
    setRestorePreview(null);
    if (!previewId || !projectRoot || runtimeStatus !== "online") return;
    void invoke("send_runtime_command", {
      message: {
        type: "files.restore.cancel",
        schema_version: 1,
        command_id: "restore-cancel-" + crypto.randomUUID(),
        payload: { project_root: projectRoot, preview_id: previewId },
      },
    }).catch(error => setRestoreNotice("Falha ao descartar a prévia: " + String(error)));
  }

  function confirmFileRestore() {
    if (!restorePreview || !projectRoot || restorePreview.conflict || !restorePreview.can_restore) return;
    if (openTabs.some(tab => tab.path === restorePreview.path && tab.dirty) || (openedPath === restorePreview.path && fileDirty)) {
      setRestoreNotice("O arquivo recebeu alterações locais enquanto a prévia estava aberta. Salve ou descarte essas alterações e gere uma nova prévia.");
      return;
    }
    const commandId = "restore-apply-" + crypto.randomUUID();
    setRestoreBusyPath(restorePreview.path);
    void invoke("send_runtime_command", {
      message: {
        type: "files.restore.apply",
        schema_version: 1,
        command_id: commandId,
        payload: { project_root: projectRoot, preview_id: restorePreview.preview_id, approved: true },
      },
    }).catch(error => {
      setRestoreBusyPath(null);
      setRestoreNotice("Falha ao restaurar o arquivo: " + String(error));
    });
  }

  function undoFileRestore() {
    if (!restoreUndo || !projectRoot || !window.confirm("Desfazer a restauração de " + restoreUndo.path + "? O arquivo será revalidado antes da alteração.")) return;
    const commandId = "restore-undo-" + crypto.randomUUID();
    setRestoreBusyPath(restoreUndo.path);
    void invoke("send_runtime_command", {
      message: {
        type: "files.restore.undo",
        schema_version: 1,
        command_id: commandId,
        payload: { project_root: projectRoot, undo_id: restoreUndo.undo_id, approved: true },
      },
    }).catch(error => {
      setRestoreBusyPath(null);
      setRestoreNotice("Falha ao desfazer a restauração: " + String(error));
    });
  }

  function sendSkillCommand(type: "skills.list" | "skills.body" | "skills.save" | "skills.delete" | "skills.activation.set" | "skills.import.preview" | "skills.import.install" | "skills.learning.report", payload: Record<string, unknown> = {}) {
    if (!projectRoot || runtimeStatus !== "online") {
      setSkillsError("Abra um projeto e conecte o Core para gerenciar Skills.");
      return;
    }
    const commandId = "skills-" + crypto.randomUUID();
    setSkillsLoading(true);
    setSkillsError(null);
    setSkillsNotice(null);
    if (type === "skills.import.preview") setSkillImportPreview(null);
    void invoke("send_runtime_command", {
      message: { type, schema_version: 1, command_id: commandId, payload: { ...payload, project_root: projectRoot } },
    }).catch(error => {
      setSkillsLoading(false);
      setSkillsError("Falha ao enviar comando de Skills: " + String(error));
    });
  }

  function openNewSkillForm() {
    setSkillEditingId(null);
    setSkillEditingReadOnly(false);
    setSkillForm({ id: "", name: "", description: "", tags: "", dependencies: "", instructions: "" });
    setSkillFormOpen(true);
  }

  function openEditSkillForm(skill: typeof skillItems[number]) {
    setSkillEditingId(skill.id);
    setSkillEditingReadOnly(skill.editable === false || skill.source === "builtin");
    setSkillForm({ id: skill.id, name: skill.name, description: skill.description, tags: skill.tags.join(", "), dependencies: skill.dependencies.join(", "), instructions: "" });
    setSkillFormOpen(true);
    sendSkillCommand("skills.body", { id: skill.id });
  }

  function saveSkillForm() {
    if (skillEditingReadOnly) {
      setSkillsError("Skills nativas são somente leitura.");
      return;
    }
    const id = skillEditingId || skillForm.id.trim();
    if (!id || !skillForm.name.trim() || !skillForm.instructions.trim()) {
      setSkillsError("Preencha o identificador, nome e instruções da Skill.");
      return;
    }
    sendSkillCommand("skills.save", {
      id, name: skillForm.name, description: skillForm.description,
      tags: skillForm.tags.split(",").map(value => value.trim()).filter(Boolean),
      dependencies: skillForm.dependencies.split(",").map(value => value.trim()).filter(Boolean),
      instructions: skillForm.instructions,
    });
  }

  function requestPythonSemantic(action: SemanticAction, source: string, cursor: number) {
    if (!projectRoot || !openedPath || runtimeStatus !== "online") return;
    const extension = openedPath.split(".").pop()?.toLowerCase() || "";
    if (extension !== "py" && extension !== "pyi") return;
    const before = source.slice(0, cursor);
    const line = before.split("\n").length;
    const column = before.length - before.lastIndexOf("\n") - 1;
    const previousRequest = latestSemanticRequest.current[action];
    if (previousRequest) semanticRequests.current.delete(previousRequest);
    const commandId = "semantic-" + crypto.randomUUID();
    semanticRequests.current.set(commandId, { action, source, path: openedPath, cursor });
    latestSemanticRequest.current[action] = commandId;
    void invoke("send_runtime_command", {
      message: {
        type: "editor.semantic",
        schema_version: 1,
        command_id: commandId,
        payload: { file_path: openedPath, source, action, line, column },
      },
    }).catch(error => {
      semanticRequests.current.delete(commandId);
      if (latestSemanticRequest.current[action] === commandId) {
        setSemanticNotice("Não foi possível solicitar inteligência Python: " + String(error));
      }
    });
  }

  function requestPythonCodeActions(source: string, cursor: number) {
    if (!projectRoot || !openedPath || runtimeStatus !== "online" || codeActionsBusy) return;
    const extension = openedPath.split(".").pop()?.toLowerCase() || "";
    if (extension !== "py" && extension !== "pyi") {
      setSemanticNotice("Code Actions estão disponíveis para arquivos Python.");
      return;
    }
    const before = source.slice(0, cursor);
    const line = before.split("\n").length;
    const column = before.length - before.lastIndexOf("\n") - 1;
    const commandId = "code-actions-" + crypto.randomUUID();
    codeActionRequest.current = { commandId, source, path: openedPath, cursor };
    codeActionSource.current = source;
    setCodeActions([]);
    setCodeActionsBusy(true);
    setSemanticNotice("Analisando correções rápidas seguras...");
    void invoke("send_runtime_command", {
      message: {
        type: "editor.code_actions",
        schema_version: 1,
        command_id: commandId,
        payload: { project_root: projectRoot, file_path: openedPath, source, line, column },
      },
    }).catch(error => {
      if (codeActionRequest.current?.commandId === commandId) {
        codeActionRequest.current = null;
        setCodeActionsBusy(false);
        setSemanticNotice("Não foi possível solicitar Code Actions: " + String(error));
      }
    });
  }

  function applyPythonCodeAction(action: PythonCodeAction) {
    const source = codeActionSource.current;
    if (source === null || !openedPath || editorRef.current?.value !== source || fileContent !== source) {
      setCodeActions([]);
      codeActionSource.current = null;
      setSemanticNotice("O conteúdo do arquivo mudou. Solicite as ações rápidas novamente.");
      return;
    }
    let next = source;
    for (const edit of action.edits) {
      if (!Number.isInteger(edit.start) || !Number.isInteger(edit.end) || edit.start < 0 || edit.end < edit.start || edit.end > source.length) {
        setSemanticNotice("A ação retornou uma edição inválida e foi descartada.");
        return;
      }
      next = next.slice(0, edit.start) + edit.content + next.slice(edit.end);
    }
    const oldLines = source.split("\n");
    const newLines = next.split("\n");
    let prefix = 0;
    while (prefix < oldLines.length && prefix < newLines.length && oldLines[prefix] === newLines[prefix]) prefix++;
    let suffix = 0;
    while (suffix < oldLines.length - prefix && suffix < newLines.length - prefix &&
      oldLines[oldLines.length - 1 - suffix] === newLines[newLines.length - 1 - suffix]) suffix++;
    const oldPreview = oldLines.slice(Math.max(0, prefix - 2), Math.min(oldLines.length - suffix, prefix + 8)).join("\n").slice(0, 1200);
    const newPreview = newLines.slice(Math.max(0, prefix - 2), Math.min(newLines.length - suffix, prefix + 8)).join("\n").slice(0, 1200);
    const approved = window.confirm(
      action.title + "\n\nPrévia da alteração (apenas no buffer do editor):\n\nANTES:\n" +
      (oldPreview || "(vazio)") + "\n\nDEPOIS:\n" + (newPreview || "(vazio)") +
      "\n\n" + action.edits.length + " edição(ões). Aplicar ao editor? O arquivo em disco só será alterado quando você salvar."
    );
    if (!approved) return;
    setFileContent(next);
    setFileDirty(true);
    setToolEditorDiagnostics([]);
    setOpenTabs(tabs => tabs.map(tab => tab.path === openedPath ? { ...tab, content: next, dirty: true } : tab));
    setCodeActions([]);
    codeActionSource.current = null;
    setSemanticNotice("Correção aplicada ao buffer. Revise e salve com Ctrl+S.");
    requestAnimationFrame(() => editorRef.current?.focus());
  }

  function requestSymbolRename(source: string, cursor: number) {
    if (!projectRoot || !openedPath || runtimeStatus !== "online") return;
    const extension = openedPath.split(".").pop()?.toLowerCase() || "";
    if (extension !== "py" && extension !== "pyi") {
      setSemanticNotice("Rename Symbol semântico está disponível apenas para Python.");
      return;
    }
    if (openTabs.some(tab => tab.dirty)) {
      setSemanticNotice("Salve todos os arquivos abertos antes de renomear símbolos (Ctrl+S).");
      return;
    }
    const before = source.slice(0, cursor);
    const match = before.match(/[A-Za-z_]\w*$/);
    const symbol = match?.[0] || source.slice(cursor).match(/^[A-Za-z_]\w*/)?.[0] || "";
    if (!symbol) {
      setSemanticNotice("Posicione o cursor sobre um símbolo Python para renomeá-lo.");
      return;
    }
    const newName = window.prompt("Novo nome para '" + symbol + "':", symbol);
    if (!newName || newName === symbol) return;
    const symbolStart = match ? cursor - symbol.length : cursor;
    const position = source.slice(0, symbolStart);
    const line = position.split("\n").length;
    const column = position.length - position.lastIndexOf("\n") - 1;
    const commandId = "rename-preview-" + crypto.randomUUID();
    void invoke("send_runtime_command", {
      message: {
        type: "editor.rename.preview",
        schema_version: 1,
        command_id: commandId,
        payload: { project_root: projectRoot, file_path: openedPath, source, line, column, new_name: newName.trim() },
      },
    }).catch(error => setSemanticNotice("Não foi possível preparar a renomeação: " + String(error)));
    setSemanticNotice("Analisando referências e preparando a prévia...");
  }

  function refreshEditorCompletions(source: string, cursor: number, force = false) {
    if (!openedPath) { setEditorCompletions([]); return; }
    const result = getEditorCompletions(
      source,
      openedPath.split(".").pop() || "",
      cursor,
      projectCompletionFiles.length ? projectCompletionFiles : projectEntries.map(entry => entry.path + (entry.is_dir ? "/" : "")),
      force,
      projectRoot || undefined,
      openedPath,
    );
    completionRange.current = { start: result.start, end: result.end };
    setEditorCompletions(result.items);
    setActiveCompletionIndex(0);
    const extension = openedPath.split(".").pop()?.toLowerCase() || "";
    const prefix = source.slice(0, cursor).match(/[A-Za-z_$][\w$]*$/)?.[0] || "";
    if ((extension === "py" || extension === "pyi") && (force || prefix.length >= 2)) {
      const previous = latestSemanticRequest.current.complete;
      if (previous) semanticRequests.current.delete(previous);
      if (semanticCompletionTimer.current !== null) window.clearTimeout(semanticCompletionTimer.current);
      semanticCompletionTimer.current = window.setTimeout(() => {
        semanticCompletionTimer.current = null;
        requestPythonSemantic("complete", source, cursor);
      }, force ? 0 : 140);
    }
  }

  function applyEditorCompletion(item: EditorCompletion) {
    const start = completionRange.current.start;
    const end = completionRange.current.end;
    const next = fileContent.slice(0, start) + item.insertText + fileContent.slice(end);
    const cursor = start + item.insertText.length;
    setFileContent(next);
    setFileDirty(true);
    setToolEditorDiagnostics([]);
    setOpenTabs(tabs => tabs.map(tab => tab.path === openedPath ? { ...tab, content: next, dirty: true } : tab));
    setEditorCompletions([]);
    requestAnimationFrame(() => {
      const editor = editorRef.current;
      if (!editor) return;
      editor.focus();
      editor.setSelectionRange(cursor, cursor);
    });
  }

  function jumpToEditorDiagnostic(diagnostic: EditorDiagnostic) {
    if (diagnostic.file && diagnostic.file !== openedPath) {
      setPendingSemanticJump({ path: diagnostic.file, line: diagnostic.line, column: diagnostic.column });
      return;
    }
    if (!editorRef.current) return;
    const lines = fileContent.split("\n");
    const lineOffset = lines.slice(0, Math.max(0, diagnostic.line - 1)).reduce((total, line) => total + line.length + 1, 0);
    const cursor = Math.min(fileContent.length, lineOffset + Math.max(0, diagnostic.column - 1));
    editorRef.current.focus();
    editorRef.current.setSelectionRange(cursor, cursor);
  }

  useEffect(() => {
    const previousDiagnosticsRequest = latestSemanticRequest.current.diagnostics;
    if (previousDiagnosticsRequest) semanticRequests.current.delete(previousDiagnosticsRequest);
    if (!openedPath || runtimeStatus !== "online") return;
    const extension = openedPath.split(".").pop()?.toLowerCase() || "";
    if (extension !== "py" && extension !== "pyi") {
      setToolEditorDiagnostics(items => items.filter(item => item.source !== "jedi"));
      setSemanticNotice(null);
      return;
    }
    const timer = window.setTimeout(() => requestPythonSemantic("diagnostics", fileContent, 0), 350);
    return () => window.clearTimeout(timer);
  }, [fileContent, openedPath, runtimeStatus, projectRoot]);

  useEffect(() => {
    if (!pendingSemanticJump) return;
    if (openedPath !== pendingSemanticJump.path) {
      const target = projectEntries.find(entry => !entry.is_dir && entry.path.toLocaleLowerCase() === pendingSemanticJump.path.toLocaleLowerCase())
        || { name: pendingSemanticJump.path.split(/[\\/]/).pop() || pendingSemanticJump.path, path: pendingSemanticJump.path, is_dir: false };
      void openEntry(target);
      return;
    }
    if (!editorRef.current) return;
    const lines = fileContent.split("\n");
    const offset = lines.slice(0, Math.max(0, pendingSemanticJump.line - 1)).reduce((total, line) => total + line.length + 1, 0);
    const cursor = Math.min(fileContent.length, offset + Math.max(0, pendingSemanticJump.column - 1));
    requestAnimationFrame(() => {
      editorRef.current?.focus();
      editorRef.current?.setSelectionRange(cursor, cursor);
    });
    setPendingSemanticJump(null);
  }, [pendingSemanticJump, openedPath, fileContent, projectEntries]);

  async function loadGitDiff(filePath: string) {
    if (!projectRoot) return;
    try {
      const diff = await invoke<GitDiff>("git_diff", { projectRoot, filePath });
      setGitSelectedFile(filePath);
      setGitDiff(diff);
    } catch (error) {
      setGitSelectedFile(filePath);
      setGitDiff(null);
      setGitError(String(error));
    }
  }

  async function refreshGitStatus() {
    if (!projectRoot) {
      setGitStatus(null);
      setGitError("Abra um projeto para consultar as alterações Git.");
      return;
    }
    setGitLoading(true);
    setGitError(null);
    try {
      const status = await invoke<GitStatus>("git_status", { projectRoot });
      setGitStatus(status);
      if (gitSelectedFile && status.files.some(file => file.path === gitSelectedFile)) {
        const diff = await invoke<GitDiff>("git_diff", { projectRoot, filePath: gitSelectedFile });
        setGitDiff(diff);
      } else {
        setGitSelectedFile(status.files[0]?.path || null);
        setGitDiff(status.files[0]
          ? await invoke<GitDiff>("git_diff", { projectRoot, filePath: status.files[0].path })
          : null);
      }
    } catch (error) {
      setGitStatus(null);
      setGitDiff(null);
      setGitError(String(error));
    } finally {
      setGitLoading(false);
    }
  }

  async function stageGitFile(filePath: string) {
    if (!projectRoot || gitLoading) return;
    setGitLoading(true);
    setGitError(null);
    try {
      const status = await invoke<GitStatus>("git_stage", { projectRoot, filePath });
      setGitStatus(status);
      const diff = await invoke<GitDiff>("git_diff", { projectRoot, filePath });
      setGitSelectedFile(filePath);
      setGitDiff(diff);
    } catch (error) { setGitError(String(error)); }
    finally { setGitLoading(false); }
  }

  async function unstageGitFile(filePath: string) {
    if (!projectRoot || gitLoading) return;
    setGitLoading(true);
    setGitError(null);
    try {
      const status = await invoke<GitStatus>("git_unstage", { projectRoot, filePath });
      setGitStatus(status);
      const diff = await invoke<GitDiff>("git_diff", { projectRoot, filePath });
      setGitSelectedFile(filePath);
      setGitDiff(diff);
    } catch (error) { setGitError(String(error)); }
    finally { setGitLoading(false); }
  }

  async function commitGitChanges() {
    if (!projectRoot || !gitCommitMessage.trim() || gitCommitBusy) return;
    setGitCommitBusy(true);
    setGitError(null);
    try {
      const status = await invoke<GitStatus>("git_commit", { projectRoot, message: gitCommitMessage });
      setGitStatus(status);
      setGitCommitMessage("");
      setGitSelectedFile(status.files[0]?.path || null);
      setGitDiff(status.files[0]
        ? await invoke<GitDiff>("git_diff", { projectRoot, filePath: status.files[0].path })
        : null);
    } catch (error) { setGitError(String(error)); }
    finally { setGitCommitBusy(false); }
  }

  async function openEntry(entry: ProjectEntry) {
    if (entry.is_dir) return;
    try {
      const existing = openTabs.find(tab => tab.path === entry.path);
      if (existing) { setOpenedPath(existing.path); setSelectedFile(existing.name); setFileContent(existing.content); setFileDirty(existing.dirty); setProjectError(null); setActiveNav("explorer"); return; }
      const content = await invoke<string>("read_project_file", { projectRoot: projectRoot!, filePath: entry.path });
      setOpenTabs(tabs => [...tabs, { path: entry.path, name: entry.name, content, dirty: false }]);
      setFileContent(content); setOpenedPath(entry.path); setSelectedFile(entry.name); setFileDirty(false); setProjectError(null); setActiveNav("explorer");
    }
    catch (error) { setProjectError(String(error)); }
  }

  async function refreshCoreDiagnostics() {
    try {
      const diagnostics = await invoke<CoreDiagnostics>("runtime_diagnostics");
      setCoreDiagnostics(diagnostics);
      setCoreDiagnosticsError(null);
    } catch (error) {
      setCoreDiagnosticsError(String(error));
    }
  }

  function armCoreStartupTimeout() {
    if (startupTimer.current) window.clearTimeout(startupTimer.current);
    startupTimer.current = window.setTimeout(() => {
      void invoke<CoreDiagnostics>("runtime_diagnostics").then(diagnostics => {
        setCoreDiagnostics(diagnostics);
        if (!diagnostics.running || runtimeStatus !== "online") {
          setRuntimeStatus("offline");
          setRuntimeError("O Core não respondeu ao handshake em 45 segundos. Consulte os logs e o modo de inicialização em Configurações → Diagnóstico.");
        }
      }).catch(error => { setRuntimeStatus("offline"); setRuntimeError("Tempo limite ao iniciar o Core: " + String(error)); });
    }, 45000);
  }

  async function restartCore() {
    if (!projectRoot) { setRuntimeError("Abra um projeto antes de iniciar o Core."); return; }
    if (settings.modelRoutingEnabled && !settings.fastModel.trim()) { setRuntimeError("Informe o modelo rápido ou desative o roteamento adaptativo."); return; }
    if (runtimeBusy) { setRuntimeError("Aguarde a tarefa atual terminar antes de reiniciar o Core."); return; }
    try {
      setRuntimeStatus("connecting");
      setRuntimeError(null);
      await invoke("stop_runtime");
      lastRuntimeHeartbeatAt.current = null;
      await runtimeListenersReady.current;
      armCoreStartupTimeout();
      await invoke("start_runtime", {
        projectPath: projectRoot, ollamaBaseUrl: settings.ollamaUrl, llmModel: settings.model,
        fastModel: settings.fastModel, modelRoutingEnabled: settings.modelRoutingEnabled,
        cognitiveBrainEnabled: settings.cognitiveBrainEnabled, cognitiveBrainModel: settings.cognitiveBrainModel.trim(),
        llmTimeoutSeconds: settings.timeout, pythonExecutable: settings.pythonPath.trim() || null,
        agentEnv: agentEnvironment(settings)
      });
      await refreshCoreDiagnostics();
    } catch (error) {
      if (startupTimer.current) window.clearTimeout(startupTimer.current);
      startupTimer.current = null;
      setRuntimeStatus("offline");
      setRuntimeError(String(error));
    }
  }

  useEffect(() => {
    if (!settings.autoSave || liveChange?.conflict || !openTabs.some(tab => tab.dirty)) return;
    const timer = window.setTimeout(() => void saveAllFiles(), 1000);
    return () => window.clearTimeout(timer);
  }, [settings.autoSave, openTabs, fileContent, liveChange]);

  useEffect(() => {
    if (!projectRoot) return;
    for (const event of runtimeEvents) {
      if (seenChanges.current.has(event.id)) continue;
      seenChanges.current.add(event.id);
      // Eventos antigos restaurados do histórico não mexem no editor.
      if (event.id.includes(":history:")) continue;
      for (const change of runtimeFileChanges(event)) {
        const tab = openTabs.find(item => toRelative(projectRoot, item.path) === change.path.replace(/\\/g, "/"));
        if (tab) void showAgentChange(tab.path, { path: change.path, added: change.added_lines, removed: change.removed_lines, diff: change.diff || "", conflict: tab.dirty });
      }
    }
  }, [runtimeEvents]);

  async function showAgentChange(path: string, change: LiveChange) {
    setLiveChange(change);
    if (change.conflict) return;
    try {
      const content = await invoke<string>("read_project_file", { projectRoot: projectRoot!, filePath: path });
      setOpenTabs(tabs => tabs.map(tab => tab.path === path && !tab.dirty ? { ...tab, content } : tab));
      if (path === openedPath && !fileDirty) {
        setFileContent(content);
        requestAnimationFrame(() => {
          const editor = document.querySelector<HTMLTextAreaElement>("textarea.code-editor");
          if (editor) editor.scrollTop = Math.max(0, firstChangedLine(change.diff) - 4) * (parseFloat(getComputedStyle(editor).lineHeight) || 18);
        });
      }
    } catch (error) { setProjectError(String(error)); }
  }

  async function saveAllFiles() {
    if (!projectRoot) return;
    const dirtyTabs = openTabs.filter(tab => tab.dirty);
    if (!dirtyTabs.length) return;
    try {
      for (const tab of dirtyTabs) await invoke("write_project_file", { projectRoot, filePath: tab.path, content: tab.path === openedPath ? fileContent : tab.content });
      setOpenTabs(tabs => tabs.map(tab => ({ ...tab, dirty: false, content: tab.path === openedPath ? fileContent : tab.content })));
      setFileDirty(false); setProjectError(null);
      setRuntimeEvents(items => [...items, { id: crypto.randomUUID(), type: "files.saved", message: dirtyTabs.length + " arquivo(s) salvo(s)." }].slice(-100));
    } catch (error) { setProjectError("Falha ao salvar os arquivos: " + String(error)); }
  }

  function rememberProject(path: string) {
    const name = path.replaceAll("\\", "/").split("/").filter(Boolean).pop() || path;
    const next = [
      { path, name, lastOpenedAt: new Date().toISOString() },
      ...recentProjects.filter(project => project.path !== path),
    ].slice(0, 10);
    setRecentProjects(next);
    try { localStorage.setItem("kardecagent.studio.recentProjects", JSON.stringify(next)); } catch { /* local storage may be unavailable */ }
  }

  function removeRecentProject(path: string) {
    const next = recentProjects.filter(project => project.path !== path);
    setRecentProjects(next);
    try {
      localStorage.setItem("kardecagent.studio.recentProjects", JSON.stringify(next));
      if (localStorage.getItem("kardecagent.studio.lastProject") === path) {
        localStorage.removeItem("kardecagent.studio.lastProject");
      }
    } catch { /* local storage may be unavailable */ }
  }

  async function activateProject(selected: string): Promise<boolean> {
    if (projectRoot === selected) return true;
    if (runtimeBusy) { setRuntimeError("Aguarde a tarefa atual terminar antes de trocar de workspace."); return false; }
    if (projectRoot && projectRoot !== selected && openTabs.some(tab => tab.dirty)) {
      const discard = window.confirm("Existem alterações não salvas. Deseja descartar essas alterações e abrir outro projeto? (Use Salvar tudo antes, se quiser preservá-las.)");
      if (!discard) return false;
    }
    try {
      const entries = await invoke<ProjectEntry[]>("read_project_entries", { projectRoot: selected, projectPath: selected });
      setProjectRoot(selected); setProjectEntries(entries); setProjectError(null);
      setProjectCompletionFiles([]);
      void refreshProjectCompletionIndex(selected, entries);
      try { localStorage.setItem("kardecagent.studio.lastProject", selected); } catch { /* local preference storage may be unavailable */ }
      rememberProject(selected);
      setOpenedPath(null); setSelectedFile(""); setFileContent(""); setFileDirty(false); setOpenTabs([]); setRunOutput(null);
      const workspaceSnapshot = (() => {
        try {
          const saved = JSON.parse(localStorage.getItem("kardecagent.studio.workspace." + selected) || "null");
          return saved && saved.version === 1 ? saved : null;
        } catch { return null; }
      })();
      setRuntimeEvents(Array.isArray(workspaceSnapshot?.runtimeEvents) ? workspaceSnapshot.runtimeEvents.slice(-100) : []); setApprovalHistory([]);
      setRuntimeTasks(Array.isArray(workspaceSnapshot?.runtimeTasks) ? workspaceSnapshot.runtimeTasks.slice(-50) : []);
      setRuntimeSubtasks(Array.isArray(workspaceSnapshot?.runtimeSubtasks) ? workspaceSnapshot.runtimeSubtasks.slice(-100) : []);
      setRuntimePlanSteps(Array.isArray(workspaceSnapshot?.runtimePlanSteps) ? workspaceSnapshot.runtimePlanSteps.slice(0, 100) : []);
      setChatMessages(Array.isArray(workspaceSnapshot?.chatMessages) ? workspaceSnapshot.chatMessages.slice(-100) : []); pendingInstructionCommandId.current = null;
      setMemoryItems([]); setMemoryError(null); setMemoryLoading(false);
      setActiveRuntimeSubtask(null); setActiveRuntimeStep(null); setRuntimeLimits(null);
      setRuntimeBusy(false); setPendingApproval(null); setApprovalSubmitting(false);
      seenEventIds.current.clear(); approvalCommandId.current = null; setRuntimeError(null);
      const diagnostics = await invoke<CoreDiagnostics>("runtime_diagnostics");
      setCoreDiagnostics(diagnostics);
      if (diagnostics.running) {
        setRuntimeStatus("connecting"); armCoreStartupTimeout();
        await invoke("switch_runtime_workspace", { projectPath: selected });
      } else if (settings.autoStartCore) {
        setRuntimeStatus("connecting");
        lastRuntimeHeartbeatAt.current = null;
        await runtimeListenersReady.current;
        armCoreStartupTimeout();
        await invoke("start_runtime", {
          projectPath: selected, ollamaBaseUrl: settings.ollamaUrl, llmModel: settings.model,
          fastModel: settings.fastModel, modelRoutingEnabled: settings.modelRoutingEnabled,
          cognitiveBrainEnabled: settings.cognitiveBrainEnabled, cognitiveBrainModel: settings.cognitiveBrainModel.trim(),
          agentEnv: agentEnvironment(settings),
          llmTimeoutSeconds: settings.timeout, pythonExecutable: settings.pythonPath.trim() || null
        });
      } else setRuntimeStatus("offline");
      return true;
    } catch (error) {
      if (startupTimer.current) window.clearTimeout(startupTimer.current);
      startupTimer.current = null;
      setProjectError(String(error)); setRuntimeStatus("offline"); setRuntimeError(String(error));
      return false;
    }
  }

  async function openProject() {
    let selected: string | string[] | null;
    try { selected = await open({ directory: true, multiple: false, title: "Abrir projeto existente" }); }
    catch (error) { setProjectError("Não foi possível abrir o seletor de pastas: " + String(error)); return; }
    if (typeof selected === "string") await activateProject(selected);
  }

  async function createNewProject() {
    let parent: string | string[] | null;
    try { parent = await open({ directory: true, multiple: false, title: "Escolha onde criar o novo projeto" }); }
    catch (error) { setProjectError("Não foi possível escolher a pasta de destino: " + String(error)); return; }
    if (typeof parent !== "string") return;
    const name = window.prompt("Nome da nova pasta do projeto:");
    if (!name?.trim()) return;
    const folderName = name.trim();
    if (folderName === "." || folderName === ".." || /[\\\\/<>:"|?*]/.test(folderName)) {
      setProjectError("Informe um nome de pasta válido, sem barras ou caracteres reservados."); return;
    }
    try {
      await invoke("create_project_directory", { projectRoot: parent, relativePath: folderName });
      const separator = parent.endsWith("/") || parent.endsWith("\\") ? "" : "/";
      await activateProject(parent + separator + folderName);
    } catch (error) { setProjectError("Não foi possível criar o projeto: " + String(error)); }
  }

  async function importGoogleFont(applyToCurrent = true) {
    if (googleFontBusy) return;
    setGoogleFontBusy(true); setGoogleFontStatus(null);
    try {
      const url = new URL(googleFontUrl.trim());
      if (url.hostname !== "fonts.google.com") throw new Error("Use um link de fonts.google.com.");
      const match = url.pathname.match(/\/specimen\/([^/]+)/);
      const family = decodeURIComponent((match?.[1] || "").replace(/\+/g, " ")).trim();
      if (!family || family.length > 80) throw new Error("Não foi possível identificar a família da fonte no link.");
      const cssUrl = "https://fonts.googleapis.com/css2?family=" + encodeURIComponent(family).replace(/%20/g, "+") + ":wght@300..800&display=swap";
      const cssResponse = await fetch(cssUrl);
      if (!cssResponse.ok) throw new Error("Google Fonts respondeu com HTTP " + cssResponse.status + ".");
      let css = await cssResponse.text();
      const urls = [...new Set([...css.matchAll(/url\((https:\/\/[^)]+)\)/g)].map(match => match[1]))];
      if (!urls.length) throw new Error("O Google Fonts não retornou arquivos WOFF2 para esta fonte.");
      for (const fontUrl of urls) {
        const response = await fetch(fontUrl);
        if (!response.ok) throw new Error("Falha ao baixar um arquivo da fonte (HTTP " + response.status + ").");
        const bytes = new Uint8Array(await response.arrayBuffer());
        let binary = "";
        for (let offset = 0; offset < bytes.length; offset += 0x8000) binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
        css = css.split(fontUrl).join("data:font/woff2;base64," + btoa(binary));
      }
      const saved = (() => { try { return JSON.parse(localStorage.getItem("kardecagent.studio.googleFonts") || "{}") as Record<string, string>; } catch { return {}; } })();
      saved[family] = css;
      localStorage.setItem("kardecagent.studio.googleFonts", JSON.stringify(saved));
      setGoogleFontRevision(value => value + 1);
      if (applyToCurrent) setSettings(current => ({ ...current, uiFontFamily: family, editorFontFamily: family }));
      setGoogleFontStatus(family + " foi baixada e adicionada à biblioteca local de fontes.");
    } catch (error) { setGoogleFontStatus(String(error)); }
    finally { setGoogleFontBusy(false); }
  }

  async function refreshProjectEntries() {
    if (!projectRoot) return;
    const root = projectRoot;
    const entries = await invoke<ProjectEntry[]>("read_project_entries", { projectRoot: root, projectPath: root });
    setProjectEntries(entries);
    await refreshProjectCompletionIndex(root, entries);
    setProjectTreeRevision(revision => revision + 1);
  }

  async function searchWorkspaceFiles() {
    if (!projectRoot || !fileSearchQuery.trim() || fileSearchLoading) return;
    setFileSearchLoading(true);
    setFileSearchError(null);
    try {
      const results = await invoke<Array<{ path: string; name: string; line: number; preview: string }>>(
        "search_project_files", { projectRoot, query: fileSearchQuery.trim() }
      );
      setFileSearchResults(results);
    } catch (error) {
      setFileSearchError(String(error));
      setFileSearchResults([]);
    } finally {
      setFileSearchLoading(false);
    }
  }


  async function createProjectItem(kind: "file" | "directory") {
    if (!projectRoot) { setProjectError("Abra um projeto antes de criar arquivos ou pastas."); return; }
    const relativePath = window.prompt(kind === "file" ? "Caminho do novo arquivo (relativo ao projeto):" : "Caminho da nova pasta (relativo ao projeto):");
    if (!relativePath?.trim()) return;
    try {
      if (kind === "file") {
        await invoke("create_project_file", { projectRoot, relativePath: relativePath.trim(), content: "" });
        await refreshProjectEntries();
        const name = relativePath.trim().split(/[\\\\/]/).pop() || relativePath.trim();
        await openEntry({ name, path: projectRoot + (projectRoot.endsWith("\\\\") || projectRoot.endsWith("/") ? "" : "/") + relativePath.trim(), is_dir: false });
      } else {
        await invoke("create_project_directory", { projectRoot, relativePath: relativePath.trim() });
        await refreshProjectEntries();
      }
      setProjectError(null);
    } catch (error) { setProjectError("Não foi possível criar: " + String(error)); }
  }

  async function runCurrentFile() {
    if (!projectRoot || !openedPath || runningFile) return;
    const extension = openedPath.split(".").pop()?.toLowerCase() || "";
    const supported = ["py","js","mjs","cjs","jsx","ts","mts","cts","tsx","java","go","rs","php","rb","c","cpp","cc","cxx","kt","kts","swift","dart","lua","sh","bash","pl","r","scala","ex","exs","ps1"];
    if (!supported.includes(extension)) { setProjectError("Este tipo de arquivo ainda não possui executor integrado."); return; }
    const approved = window.confirm("Autorizar a execução deste arquivo?\n\n" + openedPath + "\n\nO código poderá ler e alterar arquivos do projeto e acessar recursos disponíveis ao seu usuário. Execute apenas código confiável.");
    if (!approved) return;
    try {
      if (fileDirty) await saveCurrentFile();
      setRunningFile(true);
      setRunOutput(null);
      setQualityOutput(null);
      const result = await invoke<{ file: string; language: string; exit_code: number; stdout: string; stderr: string; timed_out: boolean }>("run_project_file", { projectRoot, filePath: openedPath, approved: true });
      setRunOutput(result);
      setBottomPanel("Output");
    } catch (error) { setProjectError("Falha ao executar arquivo: " + String(error)); }
    finally { setRunningFile(false); }
  }

  async function runQuality(fix: boolean) {
    if (!projectRoot || !openedPath || qualityBusy) return;
    if (fix && !window.confirm("Autorizar correções automáticas neste arquivo?\n\n" + openedPath + "\n\nO formatador/linter poderá modificar o conteúdo do arquivo. Salve uma cópia se necessário.")) return;
    setQualityBusy(true);
    setQualityOutput(null);
    setProjectError(null);
    try {
      if (fileDirty) {
        await invoke("write_project_file", { projectRoot, filePath: openedPath, content: fileContent });
        setFileDirty(false);
        setOpenTabs(tabs => tabs.map(tab => tab.path === openedPath ? { ...tab, content: fileContent, dirty: false } : tab));
      }
      const result = await invoke<{ file: string; language: string; tool: string; available: boolean; exit_code: number; output: string; fixed: boolean }>(
        "quality_project_file", { projectRoot, filePath: openedPath, fix, approved: fix }
      );
      setQualityOutput(result);
      setToolEditorDiagnostics(parseToolDiagnostics(result.output, openedPath));
      setBottomPanel("Problemas");
      if (fix && result.fixed) {
        const updated = await invoke<string>("read_project_file", { projectRoot, filePath: openedPath });
        setFileContent(updated);
        setFileDirty(false);
        setOpenTabs(tabs => tabs.map(tab => tab.path === openedPath ? { ...tab, content: updated, dirty: false } : tab));
      }
    } catch (error) {
      setProjectError("Falha na análise/correção de código: " + String(error));
    } finally {
      setQualityBusy(false);
    }
  }

  async function formatCurrentFile() {
    if (!projectRoot || !openedPath || qualityBusy) return;
    if (!window.confirm("Formatar e corrigir a indentação deste arquivo?\n\n" + openedPath + "\n\nA IDE usará o formatador já disponível no projeto. Nenhuma dependência será instalada.")) return;
    setQualityBusy(true);
    setQualityOutput(null);
    setProjectError(null);
    try {
      if (fileDirty) {
        await invoke("write_project_file", { projectRoot, filePath: openedPath, content: fileContent });
        setFileDirty(false);
        setOpenTabs(tabs => tabs.map(tab => tab.path === openedPath ? { ...tab, content: fileContent, dirty: false } : tab));
      }
      const result = await invoke<{ file: string; language: string; tool: string; available: boolean; exit_code: number; output: string; fixed: boolean }>(
        "format_project_file", { projectRoot, filePath: openedPath, approved: true }
      );
      setQualityOutput(result);
      setBottomPanel("Output");
      if (result.fixed) {
        const updated = await invoke<string>("read_project_file", { projectRoot, filePath: openedPath });
        setFileContent(updated);
        setFileDirty(false);
        setOpenTabs(tabs => tabs.map(tab => tab.path === openedPath ? { ...tab, content: updated, dirty: false } : tab));
      }
    } catch (error) {
      setProjectError("Falha ao formatar arquivo: " + String(error));
    } finally {
      setQualityBusy(false);
    }
  }

  async function saveCurrentFile() {
    if (!projectRoot || !openedPath || !fileDirty || fileSaving) return;
    setFileSaving(true);
    try {
      await invoke("write_project_file", { projectRoot, filePath: openedPath, content: fileContent });
      setFileDirty(false);
      setOpenTabs(tabs => tabs.map(tab => tab.path === openedPath ? { ...tab, content: fileContent, dirty: false } : tab));
      setRuntimeEvents(items => [...items, { id: crypto.randomUUID(), type: "file.saved", message: "Arquivo salvo: " + openedPath }].slice(-100));
      setProjectError(null);
    } catch (error) { setProjectError("Falha ao salvar arquivo: " + String(error)); }
    finally { setFileSaving(false); }
  }

  function askAgentAboutSelection(target: HTMLTextAreaElement) {
    if (!openedPath) return;
    const { selectionStart: start, selectionEnd: end, value } = target;
    const firstLine = value.slice(0, start).split("\n").length;
    const selected = value.slice(start, end).replace(/\n$/, "");
    const lastLine = firstLine + Math.max(0, selected.split("\n").length - 1);
    const path = projectRoot && openedPath.startsWith(projectRoot) ? openedPath.slice(projectRoot.length).replace(/^[/\\]+/, "") : openedPath;
    const reference = selected
      ? `Em ${path}, linhas ${firstLine}-${lastLine}:\n\`\`\`\n${selected.slice(0, 4000)}\n\`\`\`\n`
      : `Em ${path}, linha ${firstLine}: `;
    setInstructionDraft(draft => (draft ? draft + "\n" + reference : reference).slice(0, 8000));
    setActiveNav("agent");
    setAgentPaneCollapsed(false);
    requestAnimationFrame(() => document.getElementById("manager-instruction")?.focus());
  }

  function toggleLineComment(target: HTMLTextAreaElement) {
    if (!openedPath) return;
    const extension = (openedPath.split(".").pop() || "").toLowerCase();
    const marker = ["py", "pyi", "sh", "yml", "yaml", "toml"].includes(extension) ? "#"
      : ["js", "jsx", "ts", "tsx", "rs", "go", "java", "c", "cpp", "cs"].includes(extension) ? "//" : null;
    if (!marker) return;
    const { selectionStart, selectionEnd, value } = target;
    const start = value.lastIndexOf("\n", selectionStart - 1) + 1;
    const anchor = selectionEnd > selectionStart && value[selectionEnd - 1] === "\n" ? selectionEnd - 1 : selectionEnd;
    const next = value.indexOf("\n", anchor);
    const end = next === -1 ? value.length : next;
    const lines = value.slice(start, end).split("\n");
    const uncomment = lines.every(line => !line.trim() || line.trimStart().startsWith(marker));
    const block = lines.map(line => {
      if (!line.trim()) return line;
      const indent = line.length - line.trimStart().length;
      const rest = line.slice(indent);
      return line.slice(0, indent) + (uncomment ? rest.slice(marker.length).replace(/^ /, "") : marker + " " + rest);
    }).join("\n");
    const content = value.slice(0, start) + block + value.slice(end);
    setFileContent(content);
    setFileDirty(true);
    setToolEditorDiagnostics([]);
    setOpenTabs(tabs => tabs.map(tab => tab.path === openedPath ? { ...tab, content, dirty: true } : tab));
    requestAnimationFrame(() => { target.selectionStart = start; target.selectionEnd = start + block.length; });
  }

  async function submitInstruction() {
    const instruction = instructionDraft.trim();
    if (!projectRoot || !instruction || runtimeStatus !== "online" || runtimeBusy) return;
    const commandId = crypto.randomUUID();
    pendingInstructionCommandId.current = commandId;
    setChatMessages(items => [...items, { id: commandId, commandId, role: "user" as const, text: instruction, createdAt: new Date().toISOString(), status: "sending" as const }].slice(-100));
    setRuntimeBusy(true);
    setRuntimeError(null);
    try {
      const normalizedInstruction = instruction.toLocaleLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
      // Opening a file is a navigation request, not a code-generation task.
      // Resolve and read it through the same workspace-constrained Tauri API
      // used by the explorer, then select it in the editor immediately.
      const openRequest = instruction.match(/\b(?:abra|abrir|abre|open)\s+(?:o\s+)?arquivo\s+["'\`]?([^"' \`\n]+)["'\`]?/i);
      if (openRequest?.[1]) {
        const requestedPath = openRequest[1].replace(/[.,;:!?]+$/, "").replaceAll("\\", "/");
        const targetPath = requestedPath.includes(":") || requestedPath.startsWith("/")
          ? requestedPath
          : projectRoot.replaceAll("\\", "/").replace(/\/$/, "") + "/" + requestedPath;
        const content = await invoke<string>("read_project_file", { projectRoot, filePath: targetPath });
        const name = requestedPath.split("/").pop() || requestedPath;
        const existingTab = openTabs.find(tab => tab.path === targetPath);
        setOpenTabs(tabs => existingTab
          ? tabs.map(tab => tab.path === targetPath ? { ...tab, content: existingTab.dirty ? existingTab.content : content } : tab)
          : [...tabs, { path: targetPath, name, content, dirty: false }]);
        setFileContent(existingTab?.dirty ? existingTab.content : content);
        setOpenedPath(targetPath);
        setSelectedFile(name);
        setFileDirty(Boolean(existingTab?.dirty));
        setActiveNav("explorer");
        pendingInstructionCommandId.current = null;
        setChatMessages(items => [...items, { id: "opened-" + commandId, role: "assistant" as const, text: "Abri **" + requestedPath + "** no editor.", createdAt: new Date().toISOString() }].slice(-100));
        setInstructionDraft("");
        setRuntimeBusy(false);
        setRuntimeError(null);
        return;
      }
      const explicitAction = /\b(crie|criar|implemente|implementar|corrija|corrigir|altere|alterar|modifique|modificar|substitua|substituir|substituicao|edite|editar|reescreva|reescrever|troque|trocar|faca|fazer|execute|executar|rode|rodar|instale|instalar|remova|remover|adicione|adicionar|atualize|atualizar|refatore|refatorar|gere|gerar|escreva|escrever|construa|construir|desenvolva|desenvolver|configure|configurar|delete|build|run|implement|fix|create|update|revise|revisar|commit|commitar|comite|push|envie|enviar|suba|subir|publique|publicar|merge|mescle|pesquise|pesquisar|busque|buscar|teste|testar|conserte|consertar|resolva|resolver|arrume|arrumar|melhore|melhorar|abra um (?:pr|pull request))\b/.test(normalizedInstruction);
      const explicitPlanExecution = /\b(use|siga|continue|implemente|execute|comece|inicie|fa[cç]a a cria[cç][aã]o|construa|desenvolva)\b/.test(normalizedInstruction) && /\b(plano|planejamento|jogo|projeto|implementa[cç][aã]o)\b/.test(normalizedInstruction);
      const asksHow = /^(como|por que|porque|o\s+que|oque|qual|quais|explique|me explique|analise|analisa|me diga|me fale|posso|consigo|quero saber)\b/.test(normalizedInstruction);
      const actionRequest = explicitPlanExecution || (explicitAction && !asksHow && !/\b(fazer|montar|criar) um plano\b/.test(normalizedInstruction));
      const history = chatMessages.filter(item => item.status !== "failed" && !item.id.startsWith("chat-error-")).slice(-16).map(item => ({ role: item.role, content: item.text.slice(0, 4000) }));
      const taskHistory = [...history.slice(-15), { role: "user" as const, content: instruction.slice(0, 4000) }];
      await invoke("send_runtime_command", { message: actionRequest ? {
        type: "task.submit", schema_version: 1, command_id: commandId,
        payload: { instruction, project_root: projectRoot, history: taskHistory, active_editor: openedPath ? { path: openedPath, content: fileContent.slice(0, 16000), dirty: fileDirty } : null }
      } : {
        type: "chat.message", schema_version: 1, command_id: commandId,
        payload: {
          message: instruction,
          project_root: projectRoot,
          history,
          active_editor: openedPath ? { path: openedPath.startsWith(projectRoot) ? openedPath.slice(projectRoot.length).replace(/^[/\\\\]+/, "") : openedPath, content: fileContent.slice(0, 16000), dirty: fileDirty } : null
        }
      }});
      setInstructionDraft("");
    } catch (error) {
      pendingInstructionCommandId.current = null;
      setRuntimeBusy(false);
      const reason = String(error);
      setChatMessages(items => items.map(item => item.commandId === commandId ? { ...item, status: "rejected", text: item.text + "\n\nFalha ao enviar: " + reason } : item));
      setRuntimeError(reason);
    }
  }

  function startMemoryRequest(commandId: string) {
    memoryCommandId.current = commandId;
    if (memoryRequestTimer.current) window.clearTimeout(memoryRequestTimer.current);
    memoryRequestTimer.current = window.setTimeout(() => {
      if (memoryCommandId.current !== commandId) return;
      memoryCommandId.current = null;
      memoryRequestTimer.current = null;
      setMemoryLoading(false);
      setMemoryError("O Core não respondeu à solicitação de memória em 12 segundos. Verifique a conexão e tente atualizar.");
    }, 12000);
    setMemoryLoading(true);
    setMemoryError(null);
  }

  function finishMemoryRequest(commandId?: string) {
    if (commandId && memoryCommandId.current && commandId !== memoryCommandId.current) return false;
    memoryCommandId.current = null;
    if (memoryRequestTimer.current) window.clearTimeout(memoryRequestTimer.current);
    memoryRequestTimer.current = null;
    setMemoryLoading(false);
    return true;
  }

  async function loadCognitiveRegistry() {
    if (!projectRoot || runtimeStatus !== "online" || runtimeBusy) {
      setCognitiveRegistryError("Abra um projeto e aguarde o Core ficar ocioso para consultar os registros.");
      return;
    }
    const commandId = "cognitive-registry-" + crypto.randomUUID();
    cognitiveRegistryCommandId.current = commandId;
    setCognitiveRegistryLoading(true);
    setCognitiveRegistryError(null);
    setCognitiveRegistryNotice(null);
    try {
      await invoke("send_runtime_command", {
        message: {
          type: "cognitive.registry.get", schema_version: 1, command_id: commandId,
          payload: { project_root: projectRoot }
        }
      });
    } catch (error) {
      cognitiveRegistryCommandId.current = null;
      setCognitiveRegistryLoading(false);
      setCognitiveRegistryError(String(error));
    }
  }

  async function saveCognitiveRegistry() {
    if (!projectRoot || runtimeStatus !== "online" || runtimeBusy) {
      setCognitiveRegistryError("Abra um projeto e aguarde o Core ficar ocioso para salvar os registros.");
      return;
    }
    let snapshot: unknown;
    try {
      snapshot = JSON.parse(cognitiveRegistryDraft);
    } catch (error) {
      setCognitiveRegistryError("JSON inválido: " + String(error));
      return;
    }
    const commandId = "cognitive-registry-" + crypto.randomUUID();
    cognitiveRegistryCommandId.current = commandId;
    setCognitiveRegistrySaving(true);
    setCognitiveRegistryError(null);
    setCognitiveRegistryNotice(null);
    try {
      await invoke("send_runtime_command", {
        message: {
          type: "cognitive.registry.save", schema_version: 1, command_id: commandId,
          payload: { project_root: projectRoot, snapshot }
        }
      });
    } catch (error) {
      cognitiveRegistryCommandId.current = null;
      setCognitiveRegistrySaving(false);
      setCognitiveRegistryError(String(error));
    }
  }

  async function updateAppPermission(provider: "web" | "github" | "obscura", capability: "search" | "read_page", enabled: boolean) {
    if (!projectRoot || runtimeStatus !== "online") {
      setAppsSearchError("Conecte o Core antes de alterar permissões de aplicativos.");
      if (provider === "obscura") setObscuraEnabled(false);
      else setAppsSearchEnabled(false);
      return;
    }
    if (provider === "obscura") setObscuraEnabled(enabled);
    else setAppsSearchEnabled(enabled);
    try {
      await invoke("send_runtime_command", { message: {
        type: "apps.permission.set", schema_version: 1, command_id: "apps-permission-" + crypto.randomUUID(),
        payload: { project_root: projectRoot, provider, capability, enabled }
      }});
      setAppsSearchError(null);
    } catch (error) {
      if (provider === "obscura") setObscuraEnabled(!enabled);
      else setAppsSearchEnabled(!enabled);
      setAppsSearchError("Não foi possível atualizar a autorização: " + String(error));
    }
  }

  function selectAppsProvider(provider: "web" | "github") {
    if (appsProvider === provider) return;
    if (appsSearchEnabled) void updateAppPermission(appsProvider, "search", false);
    setAppsProvider(provider);
    setAppsSearchEnabled(false);
    setAppsSearchResults([]);
    setAppsSearchError(null);
    setAppsPageMarkdown(null);
  }

  async function searchApps() {
    if (!projectRoot || runtimeStatus !== "online" || runtimeBusy) {
      setAppsSearchError("Abra um projeto e aguarde o Core ficar ocioso para pesquisar.");
      return;
    }
    if (!appsSearchEnabled) {
      setAppsSearchError("Ative explicitamente o aplicativo antes de pesquisar.");
      return;
    }
    if (!appsSearchQuery.trim()) return;
    const commandId = "apps-search-" + crypto.randomUUID();
    appsSearchCommandId.current = commandId;
    setAppsSearchLoading(true);
    setAppsSearchError(null);
    setAppsSearchResults([]);
    setAppsPageMarkdown(null);
    try {
      await invoke("send_runtime_command", { message: {
        type: "apps.search", schema_version: 1, command_id: commandId,
        payload: { project_root: projectRoot, provider: appsProvider, query: appsSearchQuery.trim() }
      }});
    } catch (error) {
      appsSearchCommandId.current = null;
      setAppsSearchLoading(false);
      setAppsSearchError(String(error));
    }
  }

  async function readAppPage(url: string) {
    if (!projectRoot || runtimeStatus !== "online" || runtimeBusy || !obscuraEnabled) return;
    const commandId = "apps-page-" + crypto.randomUUID();
    appsPageCommandId.current = commandId;
    setAppsPageLoading(true);
    setAppsSearchError(null);
    try {
      await invoke("send_runtime_command", { message: {
        type: "apps.page.read", schema_version: 1, command_id: commandId,
        payload: { project_root: projectRoot, url }
      }});
    } catch (error) {
      appsPageCommandId.current = null;
      setAppsPageLoading(false);
      setAppsSearchError(String(error));
    }
  }

  async function loadMemory() {
    if (!projectRoot || runtimeStatus !== "online" || runtimeBusy) {
      setMemoryError("Conecte o Core e aguarde ocioso para consultar a memória.");
      return;
    }
    const commandId = crypto.randomUUID();
    startMemoryRequest(commandId);
    try {
      await invoke("send_runtime_command", { message: {
        type: "memory.list", schema_version: 1, command_id: commandId,
        payload: { project_root: projectRoot }
      }});
    } catch (error) {
      finishMemoryRequest(commandId);
      setMemoryError(String(error));
    }
  }

  async function forgetMemory(memoryId: string) {
    if (!projectRoot || runtimeStatus !== "online" || runtimeBusy) return;
    const commandId = crypto.randomUUID();
    startMemoryRequest(commandId);
    try {
      await invoke("send_runtime_command", { message: {
        type: "memory.forget", schema_version: 1, command_id: commandId,
        payload: { project_root: projectRoot, memory_id: memoryId }
      }});
    } catch (error) {
      finishMemoryRequest(commandId);
      setMemoryError(String(error));
    }
  }

  async function removeTask(task: { id: string; executionId: string; title: string }) {
    if (!projectRoot || runtimeStatus !== "online" || pendingTaskDeleteCommands.current.has(task.id) || ["Em execução", "Validando", "Retomando", "Recebida", "Aguardando aprovação", "Decisão enviada"].includes(
      runtimeTasks.find(item => item.executionId === task.executionId)?.status || ""
    )) return;
    if (settings.confirmBeforeTaskRemoval && !window.confirm("Remover esta tarefa do histórico do KardecAgent? Os arquivos do projeto não serão apagados.")) return;
    const commandId = crypto.randomUUID();
    pendingTaskDeleteCommands.current.set(task.id, commandId);
    setDeletingTaskIds(items => items.includes(task.id) ? items : [...items, task.id]);
    try {
      await invoke("send_runtime_command", { message: {
        type: "task.delete", schema_version: 1, command_id: commandId,
        payload: { task_id: task.id, project_root: projectRoot }
      }});
    } catch (error) {
      pendingTaskDeleteCommands.current.delete(task.id);
      setDeletingTaskIds(items => items.filter(id => id !== task.id));
      setRuntimeError("Não foi possível solicitar a exclusão da tarefa: " + String(error));
    }
  }

  async function resumeTask(task: { id: string; title: string }, specialistReassignment?: { subtask_id: string; role: string; approved: true }) {
    if (!projectRoot || runtimeStatus !== "online" || runtimeBusy) return;
    try {
      await invoke("send_runtime_command", { message: {
        type: "task.resume", schema_version: 1, command_id: crypto.randomUUID(),
        payload: { task_id: task.id, project_root: projectRoot, ...(specialistReassignment ? { specialist_reassignment: specialistReassignment } : {}) }
      }});
      setRuntimeBusy(true);
      setRuntimeError(null);
      setRuntimeEvents(items => [...items, { id: crypto.randomUUID(), type: "task.resume.requested", message: `Solicitada retomada: ${task.title}` }].slice(-100));
    } catch (error) {
      setRuntimeError(String(error));
    }
  }

  async function respondToApproval(decision: "approve" | "reject") {
    if (!pendingApproval) return;
    try {
      const commandId = crypto.randomUUID();
      approvalCommandId.current = commandId;
      setApprovalHistory(items => items.map(item => item.approvalId === pendingApproval.approvalId ? { ...item, status: decision === "approve" ? "Aprovação enviada" : "Rejeição enviada" } : item));
      setApprovalSubmitting(true);
      await invoke("send_runtime_command", { message: {
        type: "approval.respond", schema_version: 1, command_id: commandId,
        payload: { approval_id: pendingApproval.approvalId, decision }
      }});
    } catch (error) {
      approvalCommandId.current = null;
      setApprovalSubmitting(false);
      setRuntimeError(String(error));
    }
  }

  return (
    <main className="app-shell" data-theme={settings.uiTheme} data-accent={settings.accentColor} style={{ fontFamily: settings.uiFontFamily, fontSize: settings.uiFontSize + "px" }}>
      <header className="titlebar">
        <div className="brand"><div className="brand-mark"><Zap size={15} /></div><span>KARDEC<span className="brand-light">AGENT</span></span></div>
        <span className="workspace-label">Studio <span className="muted">/</span> {projectRoot ? projectRoot.split(/[\\\\/]/).filter(Boolean).pop() : "Workspace"}</span>
        <div className="titlebar-actions"><button onClick={() => void openProject()} title="Abrir outro projeto"><FolderOpen size={14}/> Abrir</button><button onClick={() => void createNewProject()} title="Criar novo projeto"><FolderPlus size={14}/> Novo projeto</button><button onClick={() => void saveAllFiles()} disabled={!projectRoot || !openTabs.some(tab => tab.dirty)} title="Salvar todos os arquivos"><Save size={14}/> Salvar tudo</button></div><div className="titlebar-right"><button className="pane-toggle" onClick={() => setLeftPaneCollapsed(value => !value)}>{leftPaneCollapsed ? "Mostrar navegação" : "Recolher navegação"}</button><button className="pane-toggle" onClick={() => setAgentPaneCollapsed(value => !value)}>{agentPaneCollapsed ? "Mostrar agente" : "Recolher agente"}</button><span className="connection"><span /> {runtimeStatus === "online" ? (modelAvailability === "checking" ? "Core conectado · verificando modelo" : modelAvailability === "available" ? "Core conectado · modelo instalado" : modelAvailability === "unavailable" ? "Core conectado · Ollama/modelo indisponível" : "Core conectado") : runtimeStatus === "connecting" ? "Conectando ao core..." : "Core desconectado"}</span><span className="avatar">KA</span></div>
      </header>

      <div className={`work-area ${leftPaneCollapsed ? "left-pane-collapsed" : ""} ${agentPaneCollapsed ? "agent-pane-collapsed" : ""}`}>
        <nav className="activity-rail" aria-label="Navegação">
          <button className={activeNav === "explorer" ? "rail-button selected" : "rail-button"} onClick={() => setActiveNav("explorer")} title="Explorer"><Files /></button>
          <button className={activeNav === "projects" ? "rail-button selected" : "rail-button"} onClick={() => setActiveNav("projects")} title="Projetos"><FolderOpen /></button>
          <button className={activeNav === "agent" ? "rail-button selected" : "rail-button"} onClick={() => setActiveNav("agent")} title="Agent"><Bot /></button>
          <button className={activeNav === "tasks" ? "rail-button selected" : "rail-button"} onClick={() => setActiveNav("tasks")} title="Tarefas"><Workflow /></button>
          <DashboardLauncher online={runtimeStatus === "online"} tasks={runtimeTasks}/>
          <DatabaseLauncher online={runtimeStatus === "online"} onAsk={text => { setInstructionDraft(text); setActiveNav("agent"); setAgentPaneCollapsed(false); }}/>
          <EvaluationLauncher config={{ pythonExecutable: settings.pythonPath.trim() || null, ollamaBaseUrl: settings.ollamaUrl, agentEnv: agentEnvironment(settings) }}/>
          <button className={activeNav === "approvals" ? "rail-button selected" : "rail-button"} onClick={() => setActiveNav("approvals")} title="Aprovações"><ShieldCheck /></button>
          <button className={activeNav === "skills" ? "rail-button selected" : "rail-button"} onClick={() => setActiveNav("skills")} title="Skills"><WandSparkles /></button>
          <div className="rail-section-divider" />
          <button className={activeNav === "github" ? "rail-button selected" : "rail-button"} onClick={() => { setActiveNav("github"); selectAppsProvider("github"); }} title="GitHub"><Github /></button>
          <button className={activeNav === "apps" ? "rail-button selected" : "rail-button"} onClick={() => setActiveNav("apps")} title="Aplicativos"><Plug /></button>
          <div className="rail-spacer" />
          <button className={activeNav === "activity" ? "rail-button selected" : "rail-button"} onClick={() => setActiveNav("activity")} title="Atividade"><Activity /></button>
          <button className="rail-button" title="Configurações" onClick={() => setSettingsOpen(true)}><Settings /></button>
        </nav>

        {!leftPaneCollapsed && <aside className="sidebar">
          <div className="sidebar-heading"><span>{activeNav === "explorer" ? "EXPLORER" : activeNav === "github" ? "GITHUB" : activeNav === "apps" ? "APLICATIVOS" : activeNav.toUpperCase()}</span>{activeNav === "explorer" && projectRoot ? <div className="sidebar-actions"><button className="icon-button" title="Novo arquivo" onClick={() => void createProjectItem("file")}><FilePlus2 size={14}/></button><button className="icon-button" title="Nova pasta" onClick={() => void createProjectItem("directory")}><FolderPlus size={14}/></button></div> : (activeNav === "github" || activeNav === "apps") ? <button className="icon-button" title="Configurar aplicativos" onClick={() => { setSettingsSection("apps"); setSettingsOpen(true); }}><Settings size={14}/></button> : <button className="icon-button" title="Nova ação"><Plus size={15}/></button>}</div>
          {activeNav === "explorer" ? (
            <>
              <div className="project-heading"><ChevronDown size={14}/><Folder size={15} className="folder-icon"/> {projectRoot ? projectRoot.replaceAll("\\\\", "/").split("/").filter(Boolean).pop() : "KARDECAGENT"}</div>
              {projectRoot && <FileFilter root={projectRoot} paths={projectCompletionFiles} onOpen={path => void openEntry({ name: path.split(/[\\/]/).pop() || path, path, is_dir: false })}/>}
              <div className="tree">
                {!projectRoot && <>
                  <div className="tree-row"><ChevronDown/><Folder/><span>frontend</span></div>
                  <div className="tree-row indent"><ChevronDown/><Folder/><span>src</span></div>
                  <button className={selectedFile === "App.tsx" ? "tree-row file selected-file indent2" : "tree-row file indent2"} onClick={() => setSelectedFile("App.tsx")}><FileCode2/><span>App.tsx</span></button>
                  <button className={selectedFile === "main.tsx" ? "tree-row file selected-file indent2" : "tree-row file indent2"} onClick={() => setSelectedFile("main.tsx")}><FileCode2/><span>main.tsx</span></button>
                  <button className={selectedFile === "styles.css" ? "tree-row file selected-file indent2" : "tree-row file indent2"} onClick={() => setSelectedFile("styles.css")}><FileCode2/><span>styles.css</span></button>
                </>}
                {projectEntries.map(entry => <ExplorerEntry key={entry.path} entry={entry} projectRoot={projectRoot!} onOpenFile={openEntry} refreshKey={projectTreeRevision}/>) }
                {projectError && <div className="sidebar-error" role="alert"><AlertCircle size={13}/><span>{projectError}</span><button type="button" onClick={() => setProjectError(null)} aria-label="Dispensar erro" title="Dispensar erro"><X size={12}/></button></div>}
              </div>
              <button className="sidebar-bottom workspace-search-trigger" onClick={() => { setFileSearchOpen(true); setFileSearchError(null); }} disabled={!projectRoot}><Search size={14}/> Buscar nos arquivos <span className="shortcut">Ctrl+P</span></button>
            </>
          ) : activeNav === "projects" ? (
            <div className="project-sidebar-list">
              <button className="project-sidebar-action" onClick={() => void openProject()}><FolderOpen size={14}/> Abrir pasta existente</button>
              <button className="project-sidebar-action" onClick={() => void createNewProject()}><FolderPlus size={14}/> Criar projeto</button>
              <div className="project-sidebar-heading">Recentes · {recentProjects.length}/10</div>
              <SearchBox value={projectQuery} onChange={setProjectQuery} label="Buscar projeto"/>
              {recentProjects.length ? recentProjects.filter(project => matches(projectQuery, project.name, project.path)).map(project => <button key={project.path} className={projectRoot === project.path ? "project-recent-item selected" : "project-recent-item"} onClick={() => void activateProject(project.path)}><Folder size={14}/><span><strong>{project.name}</strong><small>{project.path}</small></span></button>) : <div className="empty-state"><FolderOpen/><strong>Nenhum projeto recente</strong><small>Abra ou crie um projeto para começar.</small></div>}
            </div>
          ) : activeNav === "github" ? (<><GitHubConnect onAsk={text => { setInstructionDraft(text); setActiveNav("agent"); setAgentPaneCollapsed(false); }}/>
            <div className="integration-sidebar">
              <div className="integration-intro"><Github size={24}/><strong>GitHub</strong><p>Pesquise repositórios e projetos públicos sem sair do Studio.</p></div>
              <div className="integration-status-row"><span>Pesquisa pública</span><strong className="integration-status-ready">Disponível</strong></div>
              <label className="integration-search-label">Pesquisar no GitHub
                <input value={appsSearchQuery} maxLength={500} onChange={event => setAppsSearchQuery(event.target.value)} onKeyDown={event => { if (event.key === "Enter") void searchApps(); }} placeholder="Repositórios, bibliotecas, issues..."/>
              </label>
              <label className="settings-toggle integration-permission"><input type="checkbox" checked={appsProvider === "github" && appsSearchEnabled} onChange={event => { setAppsProvider("github"); void updateAppPermission("github", "search", event.target.checked); }}/> Autorizar pesquisa nesta sessão</label>
              <button className="integration-primary" disabled={!appsSearchEnabled || !appsSearchQuery.trim() || appsSearchLoading || runtimeStatus !== "online" || runtimeBusy} onClick={() => void searchApps()}>{appsSearchLoading ? "Pesquisando..." : "Pesquisar no GitHub"}</button>
              {appsSearchError && <div className="integration-error" role="alert">{appsSearchError}</div>}
              {appsSearchResults.map((result,index) => <article className="integration-result" key={result.url+index}><strong>{result.title}</strong><p>{result.snippet || result.url}</p><a href={result.url} target="_blank" rel="noreferrer">Abrir resultado ↗</a></article>)}
              <div className="integration-note">A pesquisa abaixo usa apenas repositórios públicos. Para publicar, criar PRs e comentar, conecte sua conta acima. Toda ação que altera algo pede aprovação.</div>
              <button className="project-sidebar-action" onClick={() => { setSettingsSection("apps"); setSettingsOpen(true); }}>Gerenciar permissões e conectores</button>
            </div></>
          ) : activeNav === "apps" ? (
            <div className="integration-sidebar">
              <div className="integration-intro"><Plug size={24}/><strong>Central de aplicativos</strong><p>Serviços que o KardecAgent pode utilizar, com permissões explícitas e estado de disponibilidade.</p></div>
              <div className="integration-card"><div><strong>Internet</strong><span className="integration-status-ready">Pesquisa disponível</span></div><p>Busca pública e leitura de páginas com autorização por capacidade.</p><button onClick={() => { selectAppsProvider("web"); setSettingsSection("apps"); setSettingsOpen(true); }}>Configurar Internet</button></div>
              <div className="integration-card"><div><strong>GitHub</strong><span className="integration-status-ready">Pesquisa pública</span></div><p>Consulta de repositórios públicos. Operações autenticadas ainda em desenvolvimento.</p><button onClick={() => { selectAppsProvider("github"); setSettingsSection("apps"); setSettingsOpen(true); }}>Configurar GitHub</button></div>
              <div className="integration-card"><div><strong>Obscura</strong><span className={obscuraAvailable ? "integration-status-ready" : "integration-status-pending"}>{obscuraAvailable ? "Instalado" : "Não detectado"}</span></div><p>Leitura de páginas em navegador headless, quando instalado e autorizado.</p><button onClick={() => { setSettingsSection("apps"); setSettingsOpen(true); }}>Configurar Obscura</button></div>
              <div className="integration-card integration-planned"><div><strong>Google Drive · Slack · Discord · Notion · Jira</strong><span>Roadmap</span></div><p>Conectores futuros permanecem indisponíveis até implementação e validação.</p></div>
              <button className="project-sidebar-action" onClick={() => { setSettingsSection("apps"); setSettingsOpen(true); }}>Abrir central de permissões</button>
            </div>
          ) : activeNav === "tasks" ? (
            <div className="task-sidebar"><UndoPanel busy={runtimeBusy} online={runtimeStatus === "online"}/><SearchBox value={taskQuery} onChange={setTaskQuery} label="Filtrar por pedido ou estado"/>{runtimeTasks.length ? runtimeTasks.slice().reverse().filter(task => matches(taskQuery, task.title, task.status)).map(task => { const removable = !["Em execução", "Validando", "Retomando", "Recebida", "Aguardando aprovação", "Decisão enviada"].includes(task.status); return <div className="task-mini" key={task.executionId}><CircleDot className={task.status === "Em execução" || task.status === "Validando" || task.status === "Retomando" ? "active" : task.status === "Concluída" || task.status === "Verificada" ? "done" : task.status === "Falhou" || task.status === "Recuperável" ? "failed" : "queued"}/><div className="task-mini-content"><strong>{task.title}</strong><small>{task.id.slice(0, 8)} · {task.status}</small>{task.recoverable && <button className="task-resume-button" disabled={runtimeBusy || runtimeStatus !== "online"} onClick={() => resumeTask(task)}><GitBranch size={12}/> Retomar tarefa</button>}</div>{removable && <button className="task-remove-button" disabled={deletingTaskIds.includes(task.id)} title={deletingTaskIds.includes(task.id) ? "Aguardando confirmação do Core" : "Remover do histórico (não apaga arquivos)"} aria-label={"Remover tarefa " + task.title + " do histórico"} onClick={() => void removeTask(task)}>{deletingTaskIds.includes(task.id) ? <RefreshCw size={13} className="spin"/> : <X size={13}/>}</button>}<div className="studio-actions"><button type="button" title="Colocar o pedido de novo no chat" onClick={() => { setInstructionDraft(task.title); setActiveNav("agent"); setAgentPaneCollapsed(false); }}>Repetir</button><button type="button" title="Copiar os erros desta tarefa" onClick={() => void copyActivityText(buildErrorReport(runtimeEvents.filter(event => event.executionId === task.executionId || event.taskId === task.id), { project: projectRoot, model: settings.model, tasks: [task.title] }))}>Copiar erros</button></div></div>; }) : <div className="empty-state"><ListTodo/><strong>Nenhuma tarefa recebida</strong><small>Envie uma instrução ao gestor na área Agent.</small></div>}</div>
          ) : activeNav === "skills" ? (
            <div className="skill-sidebar"><button className="project-sidebar-action" onClick={openNewSkillForm}><Plus size={14}/> Nova Skill</button><div className="project-sidebar-heading">Catálogo · {skillItems.length}</div><SearchBox value={skillQuery} onChange={setSkillQuery} label="Buscar Skill"/>{skillItems.filter(skill => matches(skillQuery, skill.name, skill.id, skill.description)).map(skill => <button key={skill.id} className="skill-sidebar-item" onClick={() => openEditSkillForm(skill)}><WandSparkles size={14}/><span><strong>{skill.name}</strong><small>{skill.source === "builtin" ? (settings.autoBuiltinSkills ? "Nativa · automática · " : "Nativa · ") : "Projeto · "}{skill.id}</small></span><i className={skillApprovedIds.includes(skill.id) ? "enabled" : ""}/></button>)}</div>
          ) : activeNav === "approvals" ? (<>
            <section className={"transaction-recovery-card" + (recoveryConflicts.length ? " has-conflicts" : "")}>
              <div className="transaction-recovery-heading"><ShieldCheck size={15}/><strong>Integridade das transações</strong><span>{recoveryStatusLoading ? "Verificando" : recoveryStatusError ? "Indisponível" : recoveryConflicts.length ? recoveryConflicts.length + " conflito(s)" : "Sem conflitos"}</span></div>
              {recoveryStatusError
                ? <p>{recoveryStatusError}</p>
                : recoveryStatusLoading
                  ? <p>Verificando se alguma edição multi-arquivo precisa de recuperação.</p>
                  : recoveryConflicts.length
                    ? <>
                        <p>Alguns arquivos foram alterados externamente durante uma transação interrompida. O KardecAgent preservou essas alterações e manteve os dados de recuperação para inspeção.</p>
                        {recoveryConflicts.map(conflict => <article key={conflict.transaction_id}>
                          <small>Transação {conflict.transaction_id.slice(0, 12)} · conflito preservado</small>
                          {conflict.paths.map(path => <code key={path}>{path}</code>)}
                        </article>)}
                      </>
                    : <p>Nenhuma transação interrompida ou conflito de recuperação foi encontrado neste workspace.</p>}
            </section>
            {pendingApproval ? <div className="approval-sidebar-card"><ShieldCheck/><strong>Aprovação pendente</strong><small>{pendingApproval.kind === "high_risk" ? "Confirmação adicional de alto risco" : pendingApproval.kind === "model_switch" ? "Troca de modelo aguardando sua decisão" : pendingApproval.kind === "specialist_dispatch" ? "Especialista aguardando sua decisão" : "Plano aguardando sua decisão"}</small><span>Risco: {pendingApproval.risk}</span></div> : null}{approvalHistory.length ? <div className="approval-history"><strong>Histórico de aprovações</strong><div className="studio-actions"><button type="button" onClick={() => void copyActivityText(redact(approvalHistory.map(item => `${item.status} · ${item.kind} · risco ${item.risk}\n${item.summary}`).join("\n\n")))}>Copiar histórico</button></div>{approvalHistory.slice().reverse().map(item => <article key={item.approvalId}><span>{item.kind === "high_risk" ? "Alto risco" : item.kind === "model_switch" ? "Troca de modelo" : item.kind === "specialist_dispatch" ? "Especialista" : "Plano"}</span><small>{item.status} · risco {item.risk}</small><p>{item.summary}</p></article>)}</div> : !pendingApproval ? <div className="empty-state"><ShieldCheck/><strong>Nenhuma aprovação registrada</strong><small>Solicitações do gestor aparecerão aqui.</small></div> : null}</>) :
          <div className="empty-state"><Bot/><strong>Agent Workspace</strong><small>Conecte o core para iniciar tarefas.</small></div>}
        </aside>}

        <section className="center-pane">
          {activeNav === "projects" ? (
            <div className="project-manager">
              <div className="process-toolbar"><div><span className="eyebrow">WORKSPACES</span><h2>Gerenciador de projetos</h2><p>Abra projetos recentes, alterne entre workspaces e mantenha seus caminhos favoritos organizados.</p></div><span className="runtime-offline">{recentProjects.length} RECENTE(S)</span></div>
              {projectRoot && <section className="project-current-card"><div className="project-current-icon"><FolderOpen size={20}/></div><div><span className="eyebrow">PROJETO ATUAL</span><strong>{projectRoot.replaceAll("\\", "/").split("/").filter(Boolean).pop() || projectRoot}</strong><small>{projectRoot}</small></div><span className="project-current-status">{runtimeStatus === "online" ? "Core online" : runtimeStatus === "connecting" ? "Conectando" : "Core offline"}</span></section>}
              <div className="project-manager-actions"><button onClick={() => void openProject()}><FolderOpen size={15}/> Abrir projeto existente</button><button onClick={() => void createNewProject()}><FolderPlus size={15}/> Criar novo projeto</button></div>
              <section className="project-recent-grid"><div className="process-section-title"><strong>Projetos recentes</strong><span>Até 10 workspaces neste computador</span></div>
                {recentProjects.length ? recentProjects.filter(project => matches(projectQuery, project.name, project.path)).map(project => <article className={projectRoot === project.path ? "project-card current" : "project-card"} key={project.path}>
                  <div className="project-card-icon"><Folder size={18}/></div><div className="project-card-content"><strong>{project.name}</strong><small>{project.path}</small><span>Última abertura: {new Date(project.lastOpenedAt).toLocaleString("pt-BR")}</span></div>
                  <div className="project-card-actions"><button onClick={() => void activateProject(project.path)}>{projectRoot === project.path ? "Atual" : "Abrir"}</button><button title="Copiar caminho" onClick={() => void copyActivityText(project.path)}>Copiar caminho</button><button className="project-remove" title="Remover da lista de recentes" onClick={() => removeRecentProject(project.path)}>Remover</button></div>
                </article>) : <div className="runtime-graph-empty"><FolderOpen size={22}/><strong>Nenhum projeto recente</strong><p>Abra uma pasta existente ou crie um projeto para que ele apareça nesta lista.</p></div>}
              </section>
            </div>
          ) : activeNav === "skills" ? (
            <div className="skills-manager">
              <div className="process-toolbar"><div><span className="eyebrow">BIBLIOTECA NATIVA + PROJETO</span><h2>Gerenciador de Skills</h2><p>Explore Skills nativas incluídas na IDE e crie Skills do projeto. Skills do projeto exigem sua autorização; nenhuma Skill concede permissões.</p></div><div className="skills-toolbar-actions"><button onClick={() => sendSkillCommand("skills.list")} disabled={skillsLoading || runtimeStatus !== "online"}><RefreshCw size={14}/> Atualizar</button><button onClick={() => sendSkillCommand("skills.learning.report")} disabled={skillsLoading || runtimeStatus !== "online"}><Activity size={14}/> Analisar uso</button><button onClick={openNewSkillForm} disabled={!projectRoot}><Plus size={14}/> Nova Skill</button></div></div>
              <section className="skill-marketplace">
                <div className="skill-marketplace-heading"><div><span className="eyebrow">CATÁLOGO EXTERNO</span><h3>Marketplace de Skills</h3><p>Visualize uma Skill pública do GitHub antes de importar. Nenhum código do repositório é executado.</p></div><WandSparkles size={22}/></div>
                <div className="skill-marketplace-search"><input aria-label="URL pública da Skill no GitHub" value={skillImportUrl} onChange={event => setSkillImportUrl(event.target.value)} placeholder="https://github.com/owner/repo/tree/main/skills/python-testing"/><button onClick={() => sendSkillCommand("skills.import.preview", { source_url: skillImportUrl.trim() })} disabled={skillsLoading || !skillImportUrl.trim() || runtimeStatus !== "online"}><Search size={14}/> Visualizar</button></div>
                {skillImportPreview && <article className="skill-import-preview">
                  <div className="skill-card-heading"><div><span className="eyebrow">PRÉ-VISUALIZAÇÃO</span><h4>{skillImportPreview.name}</h4></div><span className={skillImportPreview.already_installed ? "skill-state" : "skill-state active"}>{skillImportPreview.already_installed ? "JÁ INSTALADA" : "PRONTA PARA IMPORTAR"}</span></div>
                  <p>{skillImportPreview.description || "Sem descrição."}</p>
                  <div className="skill-card-meta"><span>/{skillImportPreview.id}</span><span>v{skillImportPreview.version}</span><span>{skillImportPreview.dependencies.length} dependência(s)</span></div>
                  <div className="skill-tags">{skillImportPreview.tags.map(tag => <span key={tag}>{tag}</span>)}</div>
                  {skillImportPreview.dependencies.length > 0 && <small className="skill-import-dependencies">Dependências locais: {skillImportPreview.dependencies.join(", ")}</small>}
                  <pre>{skillImportPreview.instructions_preview}</pre>
                  <small className="skill-import-source">{skillImportPreview.source_url}</small>
                  <button className="skill-import-install" disabled={skillsLoading || runtimeStatus !== "online"} onClick={() => {
                    const action = skillImportPreview.already_installed ? "Substituir" : "Instalar";
                    if (window.confirm(action + " a Skill " + skillImportPreview.name + " no projeto? A instalação não a autoriza para uso pelo agente.")) {
                      sendSkillCommand("skills.import.install", {
                        source_url: skillImportPreview.source_url,
                        fingerprint: skillImportPreview.fingerprint,
                        approved: true,
                        replace_existing: skillImportPreview.already_installed,
                      });
                    }
                  }}>{skillImportPreview.already_installed ? "Confirmar substituição" : "Aprovar e instalar"}</button>
                </article>}
              </section>
              {!projectRoot && <div className="manager-runtime-error">Abra um projeto para acessar o catálogo de Skills.</div>}
              {runtimeStatus !== "online" && projectRoot && <div className="manager-runtime-error">O Core precisa estar conectado para gerenciar as Skills.</div>}
              {skillsError && <div className="manager-runtime-error" role="alert">{skillsError}</div>}
              {skillsNotice && <div className="skills-notice" role="status">{skillsNotice}</div>}
              {skillsLoading && <div className="skills-loading"><RefreshCw size={14}/> Processando catálogo...</div>}
              {skillLearningReport && <section className="skill-learning-panel">
                <div className="skill-learning-heading"><div><span className="eyebrow">APRENDIZADO BASEADO EM EVIDÊNCIAS</span><h3>Análise de desempenho das Skills</h3><p>{skillLearningReport.tasks_analyzed} tarefas persistidas analisadas (janela máxima: {skillLearningReport.analysis_limit}). Nenhuma Skill foi alterada automaticamente.</p></div><span className="skill-learning-count">{skillLearningReport.proposals.length} proposta(s)</span></div>
                <div className="skill-learning-metrics">
                  {skillLearningReport.metrics.map(metric => <article key={metric.skill_id}><strong>{metric.skill_id}</strong><span>{metric.attempts} uso(s)</span><b>{metric.verified_success_rate === null ? "—" : metric.verified_success_rate + "%"} verificado</b><small>{metric.not_verified} sem verificação · {metric.verified_successes} com sucesso</small></article>)}
                  {!skillLearningReport.metrics.length && <p>Ainda não há resultados de Skills persistidos. Autorize e utilize Skills em tarefas para gerar métricas reais.</p>}
                </div>
                <div className="skill-learning-proposals">
                  <h4>Propostas para revisão humana</h4>
                  {skillLearningReport.proposals.map(proposal => <article key={proposal.proposal_id}>
                    <div><span className="skill-state">{proposal.kind === "improve_skill" ? "MELHORIA" : "NOVA SKILL"}</span><h5>{proposal.title}</h5><p>{proposal.reason}</p><small>{proposal.attempts} ocorrência(s) · evidências: {proposal.evidence_task_ids.join(", ") || "não disponíveis"}</small></div>
                    <button disabled={!proposal.draft_instructions} onClick={() => {
                      const manifest = proposal.draft_manifest;
                      setSkillEditingId(proposal.kind === "improve_skill" ? proposal.skill_id : null);
                      setSkillForm({
                        id: manifest.id, name: manifest.name, description: manifest.description,
                        tags: manifest.tags.join(", "), dependencies: manifest.dependencies.join(", "),
                        instructions: proposal.draft_instructions || "",
                      });
                      setSkillFormOpen(true);
                    }}>Abrir rascunho</button>
                  </article>)}
                  {!skillLearningReport.proposals.length && <p>Sem propostas no momento. O mecanismo só sugere mudanças após amostras repetidas e observáveis.</p>}
                </div>
                <small className="skill-learning-disclaimer">Indicadores descrevem tarefas que usaram cada Skill; não provam causalidade. Toda proposta precisa ser revisada e salva manualmente.</small>
              </section>}
              <div className="skills-manager-grid">
                {skillItems.map(skill => <article className="skill-card" key={skill.id}>
                  <div className="skill-card-heading"><div className="skill-card-icon"><WandSparkles size={17}/></div><span className={skill.source === "builtin" ? "skill-state" : (skillApprovedIds.includes(skill.id) ? "skill-state active" : "skill-state")}>{skill.source === "builtin" ? "SKILL NATIVA" : (skillApprovedIds.includes(skill.id) ? "AUTORIZADA NESTA SESSÃO" : "NÃO AUTORIZADA")}</span></div>
                  <h3>{skill.name}</h3><p>{skill.description || "Sem descrição."}</p>
                  <div className="skill-card-meta"><span>v{skill.version}</span><span>{skill.tags.length} tags</span><span>{skill.dependencies.length} dependências</span></div>
                  <div className="skill-tags">{skill.tags.map(tag => <span key={tag}>{tag}</span>)}</div>
                  <div className="skill-card-actions">
                    <button onClick={() => openEditSkillForm(skill)}>{skill.editable === false || skill.source === "builtin" ? "Visualizar" : "Editar"}</button>
                    <button onClick={() => { const enabled = !skillApprovedIds.includes(skill.id); if (window.confirm((enabled ? "Autorizar" : "Revogar autorização de") + " " + skill.name + (enabled ? " e suas dependências para uso nas tarefas desta sessão?" : " e suas dependências?"))) sendSkillCommand("skills.activation.set", { id: skill.id, enabled }); }}>{skillApprovedIds.includes(skill.id) ? "Revogar" : "Autorizar"}</button>
                    {skill.editable === false || skill.source === "builtin" ? null : <button className="danger" onClick={() => { if (window.confirm("Excluir permanentemente a Skill " + skill.name + "?")) sendSkillCommand("skills.delete", { id: skill.id }); }}>Excluir</button>}
                  </div>
                </article>)}
                {!skillItems.length && !skillsLoading && <div className="skills-empty"><WandSparkles size={26}/><strong>Nenhuma Skill cadastrada</strong><p>Crie a primeira habilidade para ensinar ao agente um fluxo especializado.</p><button onClick={openNewSkillForm} disabled={!projectRoot}>Criar primeira Skill</button></div>}
              </div>
              {skillFormOpen && <section className="skill-editor">
                <div className="process-section-title"><strong>{skillEditingReadOnly ? "Visualizar Skill nativa" : skillEditingId ? "Editar Skill" : "Criar Skill"}</strong><button onClick={() => setSkillFormOpen(false)}><X size={14}/> Fechar</button></div>
                <div className="skill-form-grid">
                  <label>Identificador<input value={skillForm.id} disabled={!!skillEditingId || skillEditingReadOnly} placeholder="python-testing" onChange={event => setSkillForm(value => ({ ...value, id: event.target.value }))}/></label>
                  <label>Nome<input value={skillForm.name} disabled={skillEditingReadOnly} placeholder="Testes Python" onChange={event => setSkillForm(value => ({ ...value, name: event.target.value }))}/></label>
                  <label className="wide">Descrição<input value={skillForm.description} disabled={skillEditingReadOnly} placeholder="Quando esta Skill deve ser utilizada" onChange={event => setSkillForm(value => ({ ...value, description: event.target.value }))}/></label>
                  <label>Tags<input value={skillForm.tags} disabled={skillEditingReadOnly} placeholder="python, testes, pytest" onChange={event => setSkillForm(value => ({ ...value, tags: event.target.value }))}/></label>
                  <label>Dependências<input value={skillForm.dependencies} disabled={skillEditingReadOnly} placeholder="base-python, qa" onChange={event => setSkillForm(value => ({ ...value, dependencies: event.target.value }))}/></label>
                  <label className="wide">Instruções (SKILL.md)<textarea rows={10} value={skillForm.instructions} readOnly={skillEditingReadOnly} placeholder="Descreva o fluxo, boas práticas, critérios de qualidade e limitações..." onChange={event => setSkillForm(value => ({ ...value, instructions: event.target.value }))}/></label>
                </div>
                <div className="skill-editor-actions"><small>{skillEditingReadOnly ? "Skill incluída na IDE · somente leitura · requer autorização explícita para uso." : "A autorização vale apenas nesta sessão do Core. O conteúdo é referência não confiável."}</small>{skillEditingReadOnly ? null : <button onClick={saveSkillForm} disabled={skillsLoading}>Salvar Skill</button>}</div>
              </section>}
            </div>
          ) : activeNav === "agent" ? (
            <div className="manager-inbox">
              <div className="process-toolbar"><div><span className="eyebrow">CENTRAL DE COMANDO</span><h2>Gestor de tarefas</h2><p>Converse, tire dúvidas sobre o projeto ou solicite mudanças. O agente identifica a intenção e só cria um plano quando você pede uma ação.</p></div><span className="runtime-offline">{runtimeStatus === "online" ? "CORE ONLINE" : runtimeStatus === "connecting" ? "CONECTANDO" : "CORE OFFLINE"}</span></div>
              <section className="manager-inbox-card">
                <div className="manager-inbox-icon"><Bot size={22}/></div>
                <div><strong>{runtimeTasks.length ? `${runtimeTasks.length} tarefa(s) recebida(s) nesta sessão` : "Aguardando a primeira instrução"}</strong><p>As solicitações aparecem com seu estado e os eventos reais enviados pelo gestor Python. O histórico desta sessão é mantido limitado em memória.</p></div>
              </section>
              <div className="manager-flow">
                <div><span>01</span><strong>Receber</strong><small>O agente interpreta se é conversa, dúvida ou pedido de ação.</small></div>
                <div><span>02</span><strong>Planejar</strong><small>Somente pedidos de ação geram um plano para sua aprovação.</small></div>
                <div><span>03</span><strong>Distribuir</strong><small>Após a aprovação, o agente executa as etapas; dúvidas seguem direto pelo chat.</small></div>
                <div><span>04</span><strong>Entregar</strong><small>Respostas aparecem no chat; tarefas mostram progresso, resultados e bloqueios.</small></div>
              </div>
              {runtimeError && <div className="manager-runtime-error" role="alert">{runtimeError}</div>}
              <section className="manager-event-list">
                <div className="process-section-title"><strong>Atividade do gestor</strong><span>{filteredEvents.length}/{runtimeEvents.length} eventos</span></div><input className="event-search" aria-label="Filtrar eventos" placeholder="Filtrar por tipo ou mensagem..." value={eventSearch} onChange={event => setEventSearch(event.target.value)} />
                {runtimeEvents.length === 0 ? <p className="manager-no-events">As instruções recebidas e as atualizações do core aparecerão aqui.</p> : filteredEvents.slice().reverse().map(item => <div className="manager-event" key={item.id}><span>{item.type}</span><p>{item.message}</p>{runtimeFailureDiagnostic(item) && <div className="manager-event-recovery"><strong>{runtimeFailureDiagnostic(item)!.category}</strong><small>{runtimeFailureDiagnostic(item)!.strategy}</small><p>{runtimeFailureDiagnostic(item)!.guidance}</p></div>}</div>)}
              </section>
              <div className="manager-inbox-note"><ShieldCheck size={15}/> Conversas são somente leitura; alterações no projeto exigem aprovação do plano.</div>
            </div>
          ) : activeNav === "activity" ? (
            <div className="activity-dashboard">
              <div className="process-toolbar"><div><span className="eyebrow">MONITORAMENTO AO VIVO</span><h2>Central de atividade</h2><p>Acompanhe o que o KardecAgent está fazendo e veja as operações reais do Core.</p></div><span className={"activity-live-state " + (runtimeBusy ? "is-running" : "is-idle")}><i />{runtimeBusy ? "EXECUTANDO" : runtimeStatus === "online" ? "CORE OCIOSO" : "CORE OFFLINE"}</span></div>
              <section className="activity-hero"><div className={"activity-orb " + (runtimeBusy ? "is-running" : "")}><Activity size={27}/><span/></div><div className="activity-hero-copy"><span className="eyebrow">AÇÃO ATUAL</span><strong>{runtimeBusy ? (runtimeActivity || "Processando tarefa") : runtimeStatus === "online" ? "Aguardando uma nova instrução" : "Conecte o Core para iniciar"}</strong><small>{runtimeTasks.filter(task => ["Em execução","Validando","Retomando","Aguardando aprovação"].includes(task.status)).length} tarefa(s) ativa(s) · {runtimeEvents.length} eventos registrados nesta sessão</small></div></section>
              {runtimeSpecialistActivity(runtimeEvents).length > 0 && <section className="specialist-activity-panel">
                <div className="process-section-title"><strong><GitFork size={15}/> Equipe de especialistas</strong><span>{runtimeSpecialistActivity(runtimeEvents).length} handoff(s) observados · somente leitura</span></div>
                <p className="task-telemetry-intro">Acompanhe os handoffs registrados pelo Core. Recomendações de reatribuição são consultivas e não alteram a execução automaticamente.</p>
                <div className="specialist-activity-grid">
                  {runtimeSpecialistActivity(runtimeEvents).map(item => <article className="specialist-activity-card" key={item.subtaskId}>
                    <div className="specialist-activity-heading"><strong>{item.role.replaceAll("_", " ")}</strong><span>{item.status}</span></div>
                    <small>Subtarefa {item.subtaskId}</small>
                    {item.objective && <p>{item.objective}</p>}
                    {item.scope.length > 0 && <div className="specialist-scope"><span>ESCOPO</span>{item.scope.map(path => <code key={path}>{path}</code>)}</div>}
                    {item.summary && <p>{item.summary}</p>}
                    {item.evidence.length > 0 && <details><summary>Evidências ({item.evidence.length})</summary><ul>{item.evidence.map((evidence, index) => <li key={index}>{evidence}</li>)}</ul></details>}
                    {item.recommendation && <div className="specialist-recommendation"><strong>Especialista sugerido: {item.recommendation.suggested_role}</strong><small>Categoria: {item.recommendation.failure_category} · aprovação necessária: {item.recommendation.requires_user_approval ? "sim" : "não"}</small><p>{item.recommendation.reason}</p></div>}
                    {item.recommendation && item.recommendation.requires_user_approval && item.taskId && runtimeTasks.some(task => task.id === item.taskId && task.recoverable) && <button className="specialist-reassign-button" disabled={runtimeBusy || runtimeStatus !== "online"} onClick={() => {
                      const task = runtimeTasks.find(candidate => candidate.id === item.taskId);
                      if (task) void resumeTask(
                        { id: task.id, title: task.title },
                        { subtask_id: item.subtaskId, role: item.recommendation!.suggested_role, approved: true }
                      );
                    }}>Aprovar reatribuição para {item.recommendation.suggested_role} e retomar</button>}
                    {item.timestamp && <time>{new Date(item.timestamp).toLocaleString("pt-BR")}</time>}
                  </article>)}
                </div>
              </section>}
              <div className="activity-metric-grid"><article><span>CHAMADAS AO MODELO</span><strong>{runtimeEvents.filter(event => event.type === "model_request_started").length}</strong><small>{modelResponseEvents.length} respostas observadas</small></article><article><span>TOKENS (ENTRADA / SAÍDA)</span><strong>{formatTelemetryCount(modelInputTokens)} / {formatTelemetryCount(modelOutputTokens)}</strong><small>Entrada em {knownInputTokenResponses}/{modelResponseEvents.length} respostas · saída em {knownOutputTokenResponses}/{modelResponseEvents.length}</small></article><article><span>LATÊNCIA LLM</span><strong>{formatTelemetryDuration(modelLatencySeconds)}</strong><small>Tempo medido no executor</small></article><article><span>LATÊNCIA DO PROVEDOR</span><strong>{formatTelemetryDuration(providerLatencySeconds)}</strong><small>Informada pelo provedor</small></article><article><span>FERRAMENTAS</span><strong>{toolFinishedEvents.length}</strong><small>{formatTelemetryDuration(toolLatencySeconds)} de execução</small></article><article><span>CPU / MEMÓRIA</span><strong>{formatTelemetryDuration(processCpuSeconds)} / {formatTelemetryBytes(processMemoryBytes)}</strong><small>{processMemoryKind === "peak_rss" ? "Pico RSS do processo" : processMemoryKind === "working_set" ? "Working set atual" : "Memória indisponível"}</small></article><article><span>ETAPAS CONCLUÍDAS</span><strong>{runtimePlanSteps.filter(step => step.status === "completed").length}/{runtimePlanSteps.length}</strong><small>Plano atual</small></article><article><span>ALERTAS / FALHAS</span><strong>{activityFailureCount}</strong><small>Eventos de erro e bloqueio observados</small></article><article><span>EVENTOS DE ARQUIVOS</span><strong>{activityFileCount}</strong><small>Operações e alterações registradas</small></article><article><span>APROVAÇÕES</span><strong>{activityApprovalCount}</strong><small>Solicitações e decisões observadas</small></article></div>
              <section className="activity-timeline activity-log-console">
                <div className="activity-console-heading"><div><span className="eyebrow">RASTRO OPERACIONAL</span><h3>Decisões e eventos do agente</h3><p>Registros observáveis de planejamento, estratégia, modelos, ferramentas e verificações.</p></div><button type="button" className="activity-copy-all" disabled={!activityFilteredEvents.length} onClick={() => void copyActivityText(activityFilteredEvents.slice().reverse().map(event => { const trace = runtimeDecisionTrace(event); return [event.timestamp || "", event.type, event.message, trace ? "Decisão: " + trace.decision : "", trace && trace.reason ? "Motivo: " + trace.reason : "", trace && trace.model ? "Modelo: " + trace.model : "", ...(trace ? trace.evidence : []), ...runtimeEventDetails(event.data)].filter(Boolean).join("\n"); }).join("\n\n"))}><Copy size={14}/> Copiar atividade</button></div>
                <div className="studio-actions">
                  <button type="button" disabled={!runtimeEvents.some(isErrorEvent)} onClick={() => void copyActivityText(buildErrorReport(runtimeEvents, { project: projectRoot, model: settings.model, tasks: runtimeTasks.map(task => task.title) }))}>Copiar erros para IA ({runtimeEvents.filter(isErrorEvent).length})</button>
                  <button type="button" disabled={!runtimeEvents.some(isErrorEvent)} onClick={() => { setInstructionDraft(buildErrorReport(runtimeEvents, { project: projectRoot, model: settings.model }).slice(0, 8000)); setActiveNav("agent"); setAgentPaneCollapsed(false); }}>Pedir ao agente para corrigir</button>
                </div>
                <div className="activity-log-toolbar"><input className="event-search" aria-label="Filtrar atividade" placeholder="Buscar decisão, modelo, ferramenta, arquivo..." value={eventSearch} onChange={event => setEventSearch(event.target.value)} />
                  <div className="activity-filter-bar" role="group" aria-label="Filtrar categoria de atividade">
                    {([{id:"all",label:"Tudo"},{id:"brain",label:"Cérebro"},{id:"model",label:"Modelos"},{id:"tools",label:"Ferramentas"},{id:"files",label:"Arquivos"},{id:"tasks",label:"Tarefas"},{id:"alerts",label:"Alertas"}] as const).map(filter => <button key={filter.id} type="button" className={activityFilter === filter.id ? "activity-filter active" : "activity-filter"} onClick={() => setActivityFilter(filter.id)}>{filter.label}{filter.id === "alerts" && activityFailureCount > 0 ? <i>{activityFailureCount}</i> : null}</button>)}
                  </div>
                </div>
                {activityFilteredEvents.length ? runtimeActivityGroups(activityFilteredEvents, runtimeTasks).map(group => <details className="activity-task-group" key={group.id} open><summary className="activity-task-group-summary"><span className="activity-task-group-main"><strong>{group.title}</strong><small>{group.status} · {group.events.length} eventos · {!group.taskId ? "sem vínculo a tarefa" : "Tarefa " + group.taskId.slice(0, 10) + (group.executionId ? " · execução " + group.executionId.slice(0, 10) : "")}</small></span><span className="activity-task-group-count">{group.events.length} eventos</span></summary><div className="activity-task-group-toolbar"><span>{!group.taskId ? "Eventos sem vínculo a uma tarefa" : "ID da tarefa: " + group.taskId + (group.executionId ? " · execução: " + group.executionId : "")}</span><button type="button" className="activity-copy-button" onClick={() => void copyActivityText(group.events.slice().reverse().map(item => { const trace = runtimeDecisionTrace(item); return [item.timestamp || "", item.type, item.message, trace ? "Decisão: " + trace.decision : "", trace?.reason ? "Motivo: " + trace.reason : "", trace?.model ? "Modelo: " + trace.model : "", ...(trace?.evidence || []), ...runtimeEventDetails(item.data)].filter(Boolean).join("\n"); }).join("\n\n"))}><Copy size={13}/> Copiar tarefa</button></div><div className="activity-task-group-events">{group.events.slice(0,120).map((item,index) => {
                  const trace = runtimeDecisionTrace(item); const details = runtimeEventDetails(item.data); const copied = copiedActivityId === item.id;
                  return <article className={"activity-timeline-item activity-log-card " + (trace ? "has-decision-trace" : "")} key={item.id}>
                    <span className={"activity-event-marker " + (index === 0 && runtimeBusy ? "pulse" : "")}><i/></span>
                    <div className="activity-event-body"><div className="activity-log-card-heading"><div><strong>{item.message || item.type.replaceAll("_", " ")}</strong><time>{item.timestamp && !Number.isNaN(Date.parse(item.timestamp)) ? new Date(item.timestamp).toLocaleString("pt-BR") : "Agora"}</time></div>
                      <button type="button" className="activity-copy-button" title="Copiar registro" aria-label="Copiar registro" onClick={() => { void copyActivityText([item.type, item.message, item.timestamp || "", ...(trace ? ["Decisão: " + trace.decision, trace.reason ? "Motivo: " + trace.reason : "", trace.model ? "Modelo: " + trace.model : "", trace.specialist ? "Especialista: " + trace.specialist : "", trace.approval, ...trace.evidence] : []), ...details].filter(Boolean).join("\n")); setCopiedActivityId(item.id); }}><Copy size={13}/>{copied ? "Copiado" : "Copiar"}</button></div>
                      <small className="activity-event-type">{item.type.replaceAll("_"," ")}</small>
                      {trace && <div className="activity-decision-trace"><div className="activity-decision-label"><Bot size={13}/> Registro de decisão</div><div className="activity-decision-grid"><div><span>ESTRATÉGIA / AÇÃO</span><strong>{trace.decision.replaceAll("_", " ")}</strong></div>{trace.model && <div><span>MODELO</span><strong>{trace.model}</strong></div>}{trace.specialist && <div><span>ESPECIALISTA</span><strong>{trace.specialist}</strong></div>}{trace.approval && <div><span>AUTORIZAÇÃO</span><strong>{trace.approval}</strong></div>}</div>{trace.reason && <p><b>Justificativa registrada:</b> {trace.reason}</p>}{trace.evidence.length > 0 && <ul>{trace.evidence.map((line,i) => <li key={i}>{line}</li>)}</ul>}</div>}
                      {details.length > 0 && <details className="process-event-details"><summary>Dados do evento ({details.length})</summary><ul>{details.map((detail, detailIndex) => <li key={detailIndex}>{detail}</li>)}</ul><button type="button" className="activity-copy-details" onClick={() => void copyActivityText(details.join("\n"))}><Copy size={12}/> Copiar detalhes</button></details>}
                    </div></article>;
                })}</div></details>) : <div className="activity-empty"><Activity size={25}/><strong>Nenhuma atividade registrada</strong><p>As etapas e operações aparecerão aqui quando o Core receber uma instrução.</p></div>}
              </section>
            </div>
          ) : activeNav === "tasks" ? (
            <div className="process-dashboard">
              <div className="process-toolbar"><div><span className="eyebrow">ORQUESTRAÇÃO</span><h2>Fluxo de execução</h2><p>Mapa de dependências e estados recebido por eventos do core Python</p></div><button className="process-filter"><Circle size={9}/> Todas as etapas <ChevronDown size={13}/></button></div>
              <div className="process-summary"><div><span>ESTADO DO CORE</span><strong>{runtimeStatus === "online" ? "Online" : runtimeStatus === "connecting" ? "Conectando" : "Offline"}</strong><small>{runtimeBusy ? "Uma tarefa está em execução" : "Aguardando instrução"}</small></div><div><span>TAREFAS RECEBIDAS</span><strong>{String(runtimeTasks.length).padStart(2, "0")}</strong><small>Histórico recente nesta sessão</small></div><div><span>EVENTOS</span><strong>{String(runtimeEvents.length).padStart(2, "0")}</strong><small>Buffer limitado a 250 eventos</small></div></div>
              <section className="task-telemetry-panel model-routing-panel">
                <div className="process-section-title">
                  <strong><Bot size={15}/> Seleção inteligente de modelo</strong>
                  <span>{latestModelRouteEvent?.timestamp ? new Date(latestModelRouteEvent.timestamp).toLocaleString("pt-BR") : "Aguardando avaliação"}</span>
                </div>
                <p className="task-telemetry-intro">A decisão considera capacidades comprovadas pelo provedor e orçamento de contexto. O modelo atual é preservado quando já atende aos requisitos; qualquer troca exige aprovação explícita.</p>
                {!latestModelRoute ? (
                  <div className="validation-evidence-empty"><Activity size={18}/><span><strong>Nenhuma avaliação de roteamento registrada</strong><small>A análise aparecerá antes do planejamento e da primeira ação da execução.</small></span></div>
                ) : <>
                  <div className="task-telemetry-grid">
                    <article><span>FASE AVALIADA</span><strong>{String(latestModelRouteEvent?.data?.phase || "—").replaceAll("_", " ")}</strong><small>Planejamento ou execução</small></article>
                    <article><span>MODELO ATUAL</span><strong>{String(latestModelRoute.current_model || "—")}</strong><small>{latestModelRoute.current_model_eligible === true ? "Elegível para esta tarefa" : latestModelRoute.current_model_eligible === false ? "Não atende aos requisitos" : "Elegibilidade não determinada"}</small></article>
                    <article><span>MODELO RECOMENDADO</span><strong>{String(latestModelRoute.recommended_model || "Nenhum")}</strong><small>{String(latestModelRoute.recommended_provider || "Provedor não identificado")}</small></article>
                    <article><span>TIPO DE TAREFA</span><strong>{String(modelRouteAnalysis?.task_type || "—").replaceAll("_", " ")}</strong><small>Confiança: {String(modelRouteAnalysis?.confidence || "—")}</small></article>
                    <article><span>TOKENS ESTIMADOS</span><strong>{typeof modelRouteAnalysis?.estimated_prompt_tokens === "number" ? formatTelemetryCount(modelRouteAnalysis.estimated_prompt_tokens) : "—"}</strong><small>Reserva de saída: {typeof modelRouteAnalysis?.output_reserve === "number" ? formatTelemetryCount(modelRouteAnalysis.output_reserve) : "—"}</small></article>
                    <article><span>RESULTADO</span><strong>{latestModelRoute.status === "current_model_eligible" ? "Modelo mantido" : latestModelRoute.status === "switch_approved" ? "Troca aprovada" : latestModelRoute.status === "approval_required_or_rejected" ? "Aprovação não concedida" : latestModelRoute.status === "no_eligible_candidate" ? "Sem candidato elegível" : String(latestModelRoute.status || "Avaliado").replaceAll("_", " ")}</strong><small>{latestModelRoute.active_model_after_decision ? "Ativo após decisão: " + String(latestModelRoute.active_model_after_decision) : "Nenhuma troca automática"}</small></article>
                    <article><span>TEMPLATE DO OLLAMA</span><strong>{ollamaTemplateStatus === "available" ? "Disponível" : ollamaTemplateStatus === "missing" ? "Não informado" : "Desconhecido"}</strong><small>Metadado de /api/show; não confirma tokenizer.chat_template nem o suporte Go TEMPLATE do daemon</small></article>
                  </div>
                  {modelRouteAnalysis && Array.isArray(modelRouteAnalysis.signals) && modelRouteAnalysis.signals.length > 0 && <div className="task-telemetry-breakdown"><strong>Sinais usados na classificação</strong><small>{modelRouteAnalysis.signals.filter((item): item is string => typeof item === "string").join(" · ")}</small></div>}
                  {modelRouteCandidates.length > 0 && <details className="task-telemetry-breakdown" open>
                    <summary>Candidatos avaliados ({modelRouteCandidates.length})</summary>
                    {modelRouteCandidates.map((candidate, index) => {
                      const reasons = Array.isArray(candidate.reasons) ? candidate.reasons.filter((item): item is string => typeof item === "string") : [];
                      const trimmed = Array.isArray(candidate.trimmed_sources) ? candidate.trimmed_sources.filter((item): item is string => typeof item === "string") : [];
                      return <div key={String(candidate.provider || "provider") + ":" + String(candidate.model || index)}>
                        <span>{String(candidate.model || "Modelo desconhecido")} · {String(candidate.provider || "provedor desconhecido")}</span>
                        <small>{candidate.eligible === true ? "Elegível" : "Não elegível"} · prompt {typeof candidate.prompt_tokens === "number" ? formatTelemetryCount(candidate.prompt_tokens) : "—"} / limite {typeof candidate.input_limit === "number" ? formatTelemetryCount(candidate.input_limit) : "—"} · overflow {typeof candidate.overflow_tokens === "number" ? formatTelemetryCount(candidate.overflow_tokens) : "—"} · contagem {String(candidate.context_count_kind || "—")}</small>
                        {reasons.length > 0 && <small>Motivos: {reasons.join(" · ")}</small>}
                        {trimmed.length > 0 && <small>Contexto compactado: {trimmed.join(", ")}</small>}
                      </div>;
                    })}
                  </details>}
                </>}
              </section>
              <section className="task-telemetry-panel">
                <div className="process-section-title"><strong><Activity size={15}/> Telemetria real da execução</strong><span>{runtimeEvents.length} eventos recentes · buffer da sessão</span></div>
                <p className="task-telemetry-intro">Métricas calculadas a partir das respostas dos provedores e das operações reais do Core. Tokens só são contabilizados quando o provedor informa o uso; valores ausentes não são estimados.</p>
                <div className="task-telemetry-grid">
                  <article><span>CHAMADAS AO MODELO</span><strong>{runtimeEvents.filter(event => event.type === "model_request_started").length}</strong><small>{modelResponseEvents.length} respostas · {modelFailureEvents.length} falhas</small></article>
                  <article><span>TOKENS DE ENTRADA</span><strong>{formatTelemetryCount(modelInputTokens)}</strong><small>Saída: {formatTelemetryCount(modelOutputTokens)} tokens · cobertura parcial quando aplicável</small></article>
                  <article><span>LATÊNCIA LLM</span><strong>{formatTelemetryDuration(modelLatencySeconds)}</strong><small>Tempo total de respostas e requisições que falharam</small></article>
                  <article><span>FALHAS DE MODELO</span><strong>{modelFailureEvents.length}</strong><small>{formatTelemetryDuration(modelFailureLatencySeconds)} acumulados em falhas</small></article>
                  <article><span>LATÊNCIA DO PROVEDOR</span><strong>{formatTelemetryDuration(providerLatencySeconds)}</strong><small>Disponível quando a API informa</small></article>
                  <article><span>FERRAMENTAS EXECUTADAS</span><strong>{toolFinishedEvents.length}</strong><small>{formatTelemetryDuration(toolLatencySeconds)} wall · {formatTelemetryDuration(toolCpuSeconds)} CPU · {formatTelemetryBytes(toolOutputBytes)} de saída</small></article>
                  <article><span>TEMPO DE CPU DO PROCESSO</span><strong>{formatTelemetryDuration(processCpuSeconds)}</strong><small>CPU acumulada desde o início da tarefa</small></article>
                  <article><span>MEMÓRIA DO PROCESSO</span><strong>{formatTelemetryBytes(processMemoryBytes)}</strong><small>{processMemoryKind === "peak_rss" ? "Pico RSS do processo" : processMemoryKind === "working_set" ? "Working set atual" : "Medição indisponível nesta plataforma"}</small></article>
                  <article><span>ENERGIA / CUSTO</span><strong>Não estimado</strong><small>Sem medição de energia ou preço confiável configurado</small></article>
                </div>
                {modelTelemetry.length > 0 && <div className="task-telemetry-breakdown">
                  <strong>Uso por modelo</strong>
                  {modelTelemetry.map(item => <div key={item.model}><span>{item.model}</span><small>{item.calls} respostas · {item.failures} falhas · entrada {item.knownInput ? item.inputTokens.toLocaleString("pt-BR") : "—"} · saída {item.knownOutput ? item.outputTokens.toLocaleString("pt-BR") : "—"} · latência {item.knownLatency ? formatTelemetryDuration(item.latencySeconds) : "—"} · provedor {item.knownProviderLatency ? formatTelemetryDuration(item.providerLatencySeconds) : "—"}</small></div>)}
                </div>}
              </section>

              {impactAnalysisEvents.length > 0 && <section className="impact-analysis-panel">
                <div className="process-section-title">
                  <strong><GitFork size={15}/> Análise de impacto</strong>
                  <span>{impactAnalysisEvents.length} análise(s) · pré-alteração</span>
                </div>
                {!latestImpactReport ? <div className="impact-analysis-empty">A análise de impacto ainda não produziu um relatório utilizável.</div> : <>
                  <div className="impact-analysis-summary">
                    <article><small>DEPENDENTES DIRETOS</small><strong>{latestImpactReport.summary.direct}</strong></article>
                    <article><small>TRANSITIVOS</small><strong>{latestImpactReport.summary.transitive}</strong></article>
                    <article><small>TOTAL AFETADO</small><strong>{latestImpactReport.summary.total}</strong></article>
                    <article><small>ARQUIVOS VARRIDOS</small><strong>{latestImpactReport.files_scanned ?? "—"}</strong></article>
                  </div>
                  <div className="impact-analysis-status">
                    <span className={"validation-state " + (latestImpactReport.complete ? "passed" : "skipped")}>{latestImpactReport.complete ? "Análise completa" : latestImpactReport.available ? "Análise parcial" : "Análise indisponível"}</span>
                    <small>{latestImpactReport.read_only ? "Somente leitura" : "Modo de análise não confirmado"} · {latestImpactReport.executed_project_code === false ? "nenhum código do projeto executado" : "execução não confirmada"}</small>
                  </div>
                  <div className="impact-analysis-files">
                    <strong>Arquivos potencialmente afetados</strong>
                    {latestImpactReport.impacted_files.length === 0 ? <p>Nenhum dependente foi identificado nesta análise.</p> : latestImpactReport.impacted_files.map(item => <article key={item.path}>
                      <div><code>{item.path}</code><small>{item.depth === 1 ? "Direto" : item.depth > 1 ? "Transitivo · nível " + item.depth : "Impacto"}</small></div>
                      {item.chain && item.chain.length > 0 && <p>Cadeia: {item.chain.join(" → ")}</p>}{item.reason && <p>{item.reason}</p>}{item.evidence && item.evidence.length > 0 && <p>Evidência: {item.evidence.join(", ")}</p>}
                      <div className="impact-analysis-file-meta">
                        {item.confidence && <span>Confiança: {item.confidence}</span>}
                        {item.languages && item.languages.length > 0 && <span>{item.languages.join(" / ")}</span>}
                        <button type="button" onClick={() => void openEntry({name: item.path.split(/[\\/]/).pop() || item.path,path: item.path,is_dir: false})}>Abrir no editor</button>
                      </div>
                    </article>)}
                  </div>
                  {latestImpactReport.diagnostics.length > 0 && <details className="impact-analysis-diagnostics">
                    <summary>Limitações e diagnósticos ({latestImpactReport.diagnostics.length})</summary>
                    <ul>{latestImpactReport.diagnostics.slice(0, 30).map((item, index) => <li key={item.path + String(index)}>{item.path ? item.path + ": " : ""}{item.reason || "Diagnóstico"}{item.language ? " · " + item.language : ""}</li>)}</ul>
                  </details>}
                  {latestImpactReport.limitations.length > 0 && <details className="impact-analysis-diagnostics">
                    <summary>Limitações conhecidas ({latestImpactReport.limitations.length})</summary>
                    <ul>{latestImpactReport.limitations.map((item, index) => <li key={index}>{item}</li>)}</ul>
                  </details>}
                  {latestImpactReport.file_scan_truncated && <small className="impact-analysis-warning">A varredura atingiu o limite configurado; o grafo pode estar incompleto.</small>}
                </>}
              </section>}
              <section className="validation-evidence-panel">
                <div className="process-section-title">
                  <strong><ShieldCheck size={15}/> Evidências de validação</strong>
                  <span>{latestValidationEvent?.timestamp ? new Date(latestValidationEvent.timestamp).toLocaleString("pt-BR") : "Aguardando verificação"}</span>
                </div>
                {!latestValidationReport ? (
                  <div className="validation-evidence-empty"><Activity size={18}/><span><strong>Nenhuma verificação registrada nesta sessão</strong><small>Os resultados aparecerão aqui quando o Core concluir uma etapa de validação.</small></span></div>
                ) : <>
                  <div className="validation-evidence-summary">
                    <span className={latestValidationReport.verified === true ? "validation-state passed" : latestValidationReport.verified === false ? "validation-state failed" : "validation-state unknown"}>
                      {latestValidationReport.verified === true ? "Verificação aprovada" : latestValidationReport.verified === false ? "Verificação reprovada" : "Resultado não informado"}
                    </span>
                    {latestValidationReport.summary && <small>
                      {["passed", "failed", "skipped", "available", "total"].filter(key => typeof latestValidationReport.summary?.[key] === "number").map(key => key + ": " + String(latestValidationReport.summary?.[key])).join(" · ")}
                    </small>}
                  </div>
                  <div className="validation-check-list">
                    {latestValidationReport.checks.map((check, index) => <article className="validation-check" key={check.kind + index}>
                      <div className="validation-check-heading">
                        <strong>{check.kind.replaceAll("_", " ")}</strong>
                        <span className={"validation-state " + (check.status === "passed" ? "passed" : check.status === "failed" ? "failed" : "skipped")}>{check.status === "passed" ? "Aprovado" : check.status === "failed" ? "Falhou" : "Indisponível / ignorado"}</span>
                      </div>
                      {check.summary && <p>{check.summary}</p>}
                      {(check.command || check.duration_seconds !== undefined || check.returncode !== undefined) && <small className="validation-check-meta">
                        {check.command ? "Comando: " + check.command : ""}
                        {check.duration_seconds !== undefined ? (check.command ? " · " : "") + check.duration_seconds.toFixed(2) + " s" : ""}
                        {check.returncode !== undefined ? " · exit " + check.returncode : ""}
                      </small>}
                      {check.files.length > 0 && <div className="validation-file-list">
                        {check.files.map((file, fileIndex) => <div key={file.path + fileIndex}>
                          <span className={"validation-file-dot " + (file.status === "passed" ? "passed" : file.status === "failed" ? "failed" : "skipped")}/>
                          <code>{file.path}</code>
                          <small>{[file.language, file.check, file.status].filter(Boolean).join(" · ")}</small>
                          {file.message && <p>{file.message}</p>}
                        </div>)}
                      </div>}
                    </article>)}
                  </div>
                </>}
              </section>
              {runtimePlanSteps.length > 0 && <section className="runtime-progress-overview">
                <div className="runtime-progress-heading"><strong>Progresso do plano aprovado</strong><span>{runtimeCompletedSteps}/{runtimePlanSteps.length} etapas · {runtimeProgressPercent}%</span></div>
                <div className="runtime-progress-track"><i style={{ width: runtimeProgressPercent + "%" }}/></div>
                <div className="runtime-next-steps">
                  <strong>Próximas etapas</strong>
                  {runtimeNextSteps.length ? runtimeNextSteps.map(step => <span key={step.step}>#{step.step} · {step.title}</span>) : <span>{runtimeProgressPercent === 100 ? "Todas as etapas foram concluídas; aguardando verificação final." : "O agente está executando ou verificando a etapa atual."}</span>}
                </div>
                {runtimePlanSteps.filter(step => step.status === "completed" && step.evidence).slice(-3).map(step => <div className="runtime-step-evidence" key={step.step}><b>Etapa {step.step} · evidência</b><span>{step.evidence}</span></div>)}
              </section>}
              <section className="runtime-task-graph">
                <div className="process-section-title"><strong>Mapa de execução do runtime</strong><span>{runtimeSubtasks.length ? `${runtimeSubtasks.length} subtarefas · dependências do core` : runtimePlanSteps.length ? `${runtimePlanSteps.length} etapas aprovadas · progresso do executor` : "Aguardando o plano do core"}</span></div>
                {runtimeSubtasks.length ? <div className="runtime-board-grid">
                  {runtimeSubtasks.map(subtask => <article className={`runtime-subtask-card status-${subtask.status}`} key={subtask.id}>
                    <div className="runtime-subtask-head"><span className="runtime-subtask-id">{subtask.id}</span><span className={`runtime-subtask-status status-${subtask.status}`}>{subtask.status === "running" ? "EM EXECUÇÃO" : subtask.status === "completed" ? "CONCLUÍDA" : subtask.status === "failed" ? "FALHOU" : subtask.status === "blocked" ? "BLOQUEADA" : "PENDENTE"}</span></div>
                    <strong>{subtask.title}</strong><p>{subtask.objective}</p>
                    <div className="runtime-subtask-meta"><span>Dependências: {subtask.dependencies.length ? subtask.dependencies.join(", ") : "Nenhuma"}</span><span>Etapas aprovadas: {subtask.plan_steps.join(", ") || "—"} · cursor: {subtask.current_step ?? 1}/{subtask.plan_steps.length} · tentativas: {subtask.iterations}</span></div>
                    {subtask.scope.length > 0 && <div className="runtime-subtask-scope">{subtask.scope.slice(0, 3).join(" · ")}{subtask.scope.length > 3 ? ` · +${subtask.scope.length - 3}` : ""}</div>}
                    {subtask.result && <small className="runtime-subtask-result">{subtask.result}</small>}
                  </article>)}
                </div> : runtimePlanSteps.length ? <div className="runtime-plan-grid">
                  {runtimePlanSteps.map(step => <article className={`runtime-plan-step status-${step.status}`} key={step.step}>
                    <span>ETAPA {step.step}</span><strong>{step.title}</strong><small>{step.status === "running" ? "EM EXECUÇÃO" : step.status === "completed" ? "CONCLUÍDA" : "PENDENTE"}</small>
                  </article>)}
                </div> : <div className="runtime-graph-empty"><Workflow size={22}/><strong>Aguardando o plano do gestor</strong><p>Assim que o core gerar o plano aprovado, as etapas aparecerão aqui. Se houver decomposição, o mapa muda para o grafo real de subtarefas e dependências.</p></div>}
              </section>
              {runtimeEvents.some(event => runtimeFileChanges(event).length > 0) && <section className="task-file-changes">
                <div className="process-section-title"><strong><FileCode2 size={15}/> Revisão de alterações</strong><span>{runtimeEvents.reduce((total, event) => total + runtimeFileChanges(event).length, 0)} registro(s) de arquivo</span></div>
                <p className="task-file-changes-intro">Pesquise arquivos, filtre o estado da verificação e abra o diff de cada alteração. Os dados exibidos são evidências do runtime; revisar o diff não aprova nem restaura arquivos.</p>
                <div className="file-change-summary">
                  <div><small>REGISTROS</small><strong>{runtimeEvents.reduce((total, event) => total + runtimeFileChanges(event).length, 0)}</strong></div>
                  <div><small>VERIFICADOS</small><strong>{runtimeEvents.reduce((total, event) => total + runtimeFileChanges(event).filter(change => change.status === "verified").length, 0)}</strong></div>
                  <div><small>DIFF INDISPONÍVEL</small><strong>{runtimeEvents.reduce((total, event) => total + runtimeFileChanges(event).filter(change => !change.diff_available).length, 0)}</strong></div>
                </div>
                <div className="file-change-toolbar">
                  <label className="file-change-search"><Search size={14}/><input aria-label="Pesquisar arquivos alterados" value={fileChangeSearch} onChange={event => setFileChangeSearch(event.target.value)} placeholder="Pesquisar caminho ou operação..."/>{fileChangeSearch && <button type="button" onClick={() => setFileChangeSearch("")} aria-label="Limpar pesquisa"><X size={13}/></button>}</label>
                  <select aria-label="Filtrar alterações" value={fileChangeFilter} onChange={event => setFileChangeFilter(event.target.value as "all" | "verified" | "pending" | "unavailable")}>
                    <option value="all">Todos os estados</option><option value="verified">Verificados</option><option value="pending">Não verificados</option><option value="unavailable">Diff indisponível</option>
                  </select>
                </div>
                {!runtimeEvents.some(event => runtimeFileChanges(event).some(change => {
                  const query = fileChangeSearch.trim().toLowerCase();
                  const matchesSearch = !query || (change.path + " " + change.operation + " " + change.change_kind).toLowerCase().includes(query);
                  const matchesFilter = fileChangeFilter === "all" || (fileChangeFilter === "verified" ? change.status === "verified" : fileChangeFilter === "pending" ? change.status !== "verified" : !change.diff_available);
                  return matchesSearch && matchesFilter;
                })) && <div className="file-change-empty"><Search size={16}/><strong>Nenhum arquivo corresponde ao filtro</strong><span>Altere a pesquisa ou selecione outro estado de verificação.</span></div>}
                {runtimeEvents.slice().reverse().filter(event => runtimeFileChanges(event).some(change => {
                  const query = fileChangeSearch.trim().toLowerCase();
                  const matchesSearch = !query || (change.path + " " + change.operation + " " + change.change_kind).toLowerCase().includes(query);
                  const matchesFilter = fileChangeFilter === "all" || (fileChangeFilter === "verified" ? change.status === "verified" : fileChangeFilter === "pending" ? change.status !== "verified" : !change.diff_available);
                  return matchesSearch && matchesFilter;
                })).slice(0, 50).map(event => <div className="task-file-change-group" key={event.id}>
                  <div className="task-file-change-event-meta"><span>{event.timestamp ? new Date(event.timestamp).toLocaleString("pt-BR") : "Evento recente"}</span><span>{event.message}</span></div>
                  {runtimeFileChanges(event).filter(change => {
                    const query = fileChangeSearch.trim().toLowerCase();
                    const matchesSearch = !query || (change.path + " " + change.operation + " " + change.change_kind).toLowerCase().includes(query);
                    const matchesFilter = fileChangeFilter === "all" || (fileChangeFilter === "verified" ? change.status === "verified" : fileChangeFilter === "pending" ? change.status !== "verified" : !change.diff_available);
                    return matchesSearch && matchesFilter;
                  }).map((change, index) => <article className="task-file-change-card" key={event.id + change.path + index}>
                    <div className="task-file-change-heading">
                      <FileCode2 size={15}/>
                      <strong title={change.path}>{change.path}</strong>
                      <span className={"task-file-change-kind kind-" + change.change_kind}>{change.change_kind === "created" ? "CRIADO" : change.change_kind === "deleted" ? "REMOVIDO" : "MODIFICADO"}</span>
                      <span className="task-file-change-verified"><CheckCircle2 size={12}/>{change.status === "verified" ? "VERIFICADO" : change.status.toUpperCase()}</span>
                    </div>
                    <div className="task-file-change-stats"><span className="diff-added">+{change.added_lines} linhas</span><span className="diff-removed">−{change.removed_lines} linhas</span><span>{change.operation}</span>{change.plan_step ? <span>Etapa {change.plan_step}</span> : null}{change.subtask_id ? <span>Subtarefa {change.subtask_id}</span> : null}</div>
                    {change.diff_available && typeof change.diff === "string" ? <details className="task-file-diff">
                      <summary>Revisar alterações <span>{change.diff_truncated ? "· diff limitado" : "· diff completo"}</span></summary>
                      <pre>{change.diff.split("\n").map((line, lineIndex) => <span className={line.startsWith("+++") || line.startsWith("---") ? "diff-header" : line.startsWith("+") ? "diff-line-added" : line.startsWith("-") ? "diff-line-removed" : line.startsWith("@@") ? "diff-hunk" : ""} key={lineIndex}>{line || " "}{ "\n" }</span>)}</pre>
                    </details> : <div className="task-file-diff-unavailable">O conteúdo do snapshot não está disponível para gerar o diff. Os fingerprints continuam registrados.</div>}
                    <details className="task-file-fingerprints"><summary>Fingerprints SHA-256</summary><code>Antes: {change.sha256_before || "arquivo inexistente"}</code><code>Depois: {change.sha256_after || "arquivo inexistente"}</code></details>
                    <div className="task-file-restore-actions">
                      <button onClick={() => requestFileRestore(change)} disabled={!projectRoot || runtimeStatus !== "online" || restoreBusyPath !== null || !runtimeRestoreRecord(runtimeEvents, change.path, change.sha256_after)} title={!runtimeRestoreRecord(runtimeEvents, change.path, change.sha256_after) ? "Snapshot original indisponível neste evento" : "Comparar versão atual com a versão anterior"}>
                        <RefreshCw size={13}/>{restoreBusyPath === change.path ? "Preparando..." : "Pré-visualizar restauração"}
                      </button>
                    </div>

                  </article>)}
                </div>)}
              </section>}
              <section className="agent-team">
                <div className="process-section-title"><strong>Executor do runtime</strong><span>Estado real · sem agentes simulados</span></div>
                <div className="runtime-executor-card">
                  <span className={`runtime-executor-indicator ${runtimeBusy ? "busy" : "idle"}`}/><div><strong>Core Python · AgentLoop / Orchestrator</strong><small>{runtimeBusy ? activeRuntimeSubtask ? "Executando subtarefa " + activeRuntimeSubtask + (activeRuntimeStep ? " · etapa " + activeRuntimeStep : "") : activeRuntimeStep ? "Executando etapa " + activeRuntimeStep + " do plano" : "Planejando, aguardando aprovação ou executando tarefa" : "Ocioso · aguardando instrução"}</small></div>
                  <span className="runtime-executor-mode">{runtimeLimits?.execution_mode || "—"}</span>
                </div>
              </section>
              <section className="runtime-capacity">
                <div className="process-section-title"><strong>Orçamento de execução do core</strong><span>Limites lógicos recebidos no runtime.ready · não são quotas do sistema operacional</span></div>
                <div className="runtime-capacity-grid">
                  <div><span>Concorrência</span><strong>{runtimeLimits?.max_concurrent_tasks ?? "—"}</strong><small>tarefas simultâneas</small></div>
                  <div><span>Subtarefas por plano</span><strong>{runtimeLimits?.max_subtasks ?? "—"}</strong><small>limite do decompositor</small></div>
                  <div><span>Concorrência de subtarefas</span><strong>{runtimeLimits?.max_concurrent_subtasks ?? "—"}</strong><small>workers simultâneos</small></div>
                  <div><span>Iterações LLM</span><strong>{runtimeLimits?.max_llm_iterations ?? "—"}</strong><small>máximo por tarefa</small></div>
                  <div><span>Saída de comandos</span><strong>{runtimeLimits ? Math.round(runtimeLimits.max_command_output_chars / 1000) + "k" : "—"}</strong><small>caracteres retidos</small></div>
                  <div><span>Snapshot de projeto</span><strong>{runtimeLimits?.max_project_snapshot_files ?? "—"}</strong><small>arquivos por contexto</small></div>
                  <div><span>Timeout LLM</span><strong>{runtimeLimits?.max_llm_timeout_seconds ?? "—"}s</strong><small>por chamada</small></div>
                  <div><span>Timeout de comando</span><strong>{runtimeLimits?.max_command_timeout_seconds ?? "—"}s</strong><small>por execução</small></div>
                  <div><span>Instrução máxima</span><strong>{runtimeLimits ? runtimeLimits.max_instruction_chars.toLocaleString("pt-BR") : "—"}</strong><small>caracteres</small></div>
                  <div><span>Evento máximo</span><strong>{runtimeLimits ? Math.round(runtimeLimits.max_event_bytes / 1024) + " KB" : "—"}</strong><small>payload JSONL</small></div>
                </div>
              </section>
              <section className="process-events">
                <div className="process-section-title"><strong>Eventos recentes</strong><span>{filteredEvents.length} correspondentes</span></div><input className="event-search" aria-label="Filtrar eventos" placeholder="Filtrar por tipo ou mensagem..." value={eventSearch} onChange={event => setEventSearch(event.target.value)} />
                {runtimeEvents.length ? filteredEvents.slice().reverse().slice(0, 40).map(event => <div className="process-event process-event-detailed" key={event.id}>
                  <span className="event-marker info"/>
                  <time>{event.timestamp ? new Date(event.timestamp).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—"}</time>
                  <strong>{event.type}</strong><span>{event.message}</span>
                  {runtimeEventDetails(event.data).length > 0 && <details className="process-event-details"><summary>Ver detalhes da ação</summary><ul>{runtimeEventDetails(event.data).map((detail, index) => <li key={index}>{detail}</li>)}</ul></details>}
                </div>) : <p className="manager-no-events">Nenhum evento recebido. Inicie uma tarefa pela área Agent.</p>}
              </section>
            </div>
          ) : (
            <>
              <div className="tabs">{openTabs.map(tab => <button key={tab.path} className={openedPath === tab.path ? "tab active" : "tab"} onClick={() => { setOpenedPath(tab.path); setSelectedFile(tab.name); setFileContent(tab.content); setFileDirty(tab.dirty); }}><FileCode2 size={14}/>{tab.name}{tab.dirty && <span className="dirty-dot"/>}<span className="tab-close" onClick={event => { event.stopPropagation(); const remaining = openTabs.filter(item => item.path !== tab.path); setOpenTabs(remaining); if (openedPath === tab.path) { const next = remaining[remaining.length - 1]; setOpenedPath(next?.path || null); setSelectedFile(next?.name || "App.tsx"); setFileContent(next?.content || ""); setFileDirty(next?.dirty || false); } }}>×</span></button>)}<div className="tab-placeholder">{openedPath || "KardecAgent Studio"}</div>{openedPath && <><button className="save-file-button icon-only" onClick={() => void runQuality(false)} disabled={qualityBusy} title="Analisar lint" aria-label="Analisar lint"><Activity size={15}/></button><button className="save-file-button icon-only" onClick={() => requestPythonCodeActions(fileContent, editorRef.current?.selectionStart ?? 0)} disabled={codeActionsBusy || runtimeStatus !== "online" || !["py", "pyi"].includes((openedPath.split(".").pop() || "").toLowerCase())} title="Ações rápidas · Ctrl+." aria-label="Ações rápidas"><Zap size={15}/></button><button className="save-file-button icon-only" onClick={() => void runQuality(true)} disabled={qualityBusy} title="Corrigir problemas de lint" aria-label="Corrigir problemas de lint"><Zap size={15}/></button><button className="save-file-button icon-only" onClick={() => void formatCurrentFile()} disabled={qualityBusy} title="Corrigir indentação e formatar" aria-label="Corrigir indentação e formatar"><IndentIncrease size={15}/></button><button className="save-file-button icon-only" onClick={runCurrentFile} disabled={runningFile} title="Executar arquivo" aria-label="Executar arquivo"><Play size={15}/></button><button className="save-file-button icon-only" onClick={saveCurrentFile} disabled={!fileDirty || fileSaving} title="Salvar arquivo" aria-label="Salvar arquivo"><Save size={15}/></button></>}</div>
              <div className="editor">
                {openedPath ? <div className="file-view">{liveChange && toRelative(projectRoot, openedPath) === liveChange.path.replace(/\\/g, "/") && <LiveChangeBar change={liveChange} onClose={() => setLiveChange(null)}/>}<div className="file-path"><span>{openedPath}</span><span>{openedPath.split(".").pop()?.toUpperCase()} · UTF-8 · Ctrl+Space completar · Ctrl+L perguntar ao agente · Ctrl+/ comentar · Ctrl+. ações rápidas · F2 renomear · F12 definição · Shift+F12 referências</span><span>{semanticNotice || (editorDiagnostics.length ? editorDiagnostics.length + " problema(s)" : "Sem problemas detectados")}</span></div>{signatureHelp && <div className="editor-signature-help"><strong>{signatureHelp.detail || signatureHelp.name}</strong>{signatureHelp.parameters?.length ? <span>{signatureHelp.parameters.map((parameter, index) => <em className={index === signatureHelp.active_parameter ? "active" : ""} key={parameter + index}>{parameter}{index < (signatureHelp.parameters?.length || 0) - 1 ? ", " : ""}</em>)}</span> : null}{signatureHelp.doc && <small>{signatureHelp.doc}</small>}</div>}<div className="code-editor-wrap">{settings.showLineNumbers && <div className="line-numbers">{fileContent.split("\n").map((_, index) => <span key={index}>{index + 1}</span>)}</div>}<div className="code-surface"><pre className="syntax-highlight" aria-hidden="true" style={{ fontFamily: settings.editorFontFamily, fontSize: `${settings.editorFontSize}px`, lineHeight: settings.lineHeight, tabSize: settings.tabSize, whiteSpace: settings.wordWrap ? "pre-wrap" : "pre" }}>{highlightSource(fileContent, openedPath.split(".").pop() || "")}{"\n"}</pre><textarea ref={editorRef} className="code-editor" spellCheck={false} value={fileContent} style={{ fontFamily: settings.editorFontFamily, fontSize: `${settings.editorFontSize}px`, lineHeight: settings.lineHeight, tabSize: settings.tabSize, whiteSpace: settings.wordWrap ? "pre-wrap" : "pre" }} onChange={event => { setFileContent(event.target.value); setFileDirty(true); setToolEditorDiagnostics([]); setCodeActions([]); setCodeActionsBusy(false); codeActionSource.current = null; codeActionRequest.current = null; setOpenTabs(tabs => tabs.map(tab => tab.path === openedPath ? { ...tab, content: event.target.value, dirty: true } : tab)); refreshEditorCompletions(event.target.value, event.target.selectionStart); const beforeCursor = event.target.value.slice(0, event.target.selectionStart); if (signatureTimer.current !== null) window.clearTimeout(signatureTimer.current); if (/[A-Za-z_]\w*\([^()\n]*$/.test(beforeCursor)) { const value = event.target.value; const cursor = event.target.selectionStart; signatureTimer.current = window.setTimeout(() => requestPythonSemantic("signature", value, cursor), 180); } else setSignatureHelp(null); }} onClick={event => refreshEditorCompletions(event.currentTarget.value, event.currentTarget.selectionStart)} onScroll={event => { const overlay = event.currentTarget.previousElementSibling as HTMLElement | null; if (overlay) { overlay.scrollTop = event.currentTarget.scrollTop; overlay.scrollLeft = event.currentTarget.scrollLeft; } }} onKeyDown={event => {
                  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") { event.preventDefault(); void saveCurrentFile(); return; }
                  if ((event.ctrlKey || event.metaKey) && event.code === "Space") { event.preventDefault(); refreshEditorCompletions(event.currentTarget.value, event.currentTarget.selectionStart, true); return; }
                  if ((event.ctrlKey || event.metaKey) && event.key === ".") { event.preventDefault(); requestPythonCodeActions(event.currentTarget.value, event.currentTarget.selectionStart); return; }
                  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "l") { event.preventDefault(); askAgentAboutSelection(event.currentTarget); return; }
                  if ((event.ctrlKey || event.metaKey) && event.key === "/") { event.preventDefault(); toggleLineComment(event.currentTarget); return; }
                  if (event.key === "F2") { event.preventDefault(); requestSymbolRename(event.currentTarget.value, event.currentTarget.selectionStart); return; }
                  if (event.key === "F12" && !event.shiftKey) { event.preventDefault(); requestPythonSemantic("definition", event.currentTarget.value, event.currentTarget.selectionStart); return; }
                  if (event.key === "F12" && event.shiftKey) { event.preventDefault(); requestPythonSemantic("references", event.currentTarget.value, event.currentTarget.selectionStart); return; }
                  if (editorCompletions.length && event.key === "ArrowDown") { event.preventDefault(); setActiveCompletionIndex(index => (index + 1) % editorCompletions.length); return; }
                  if (editorCompletions.length && event.key === "ArrowUp") { event.preventDefault(); setActiveCompletionIndex(index => (index - 1 + editorCompletions.length) % editorCompletions.length); return; }
                  if (editorCompletions.length && (event.key === "Enter" || event.key === "Tab")) { event.preventDefault(); applyEditorCompletion(editorCompletions[activeCompletionIndex]); return; }
                  if (event.key === "Escape") { setEditorCompletions([]); setCodeActions([]); setCodeActionsBusy(false); codeActionSource.current = null; codeActionRequest.current = null; return; }
                  if (event.key === "Tab") { event.preventDefault(); const target = event.currentTarget; const start = target.selectionStart; const end = target.selectionEnd; const value = target.value.slice(0, start) + "  " + target.value.slice(end); setFileContent(value); setFileDirty(true); setOpenTabs(tabs => tabs.map(tab => tab.path === openedPath ? { ...tab, content: value, dirty: true } : tab)); requestAnimationFrame(() => { target.selectionStart = target.selectionEnd = start + 2; }); }
                }} aria-label="Editor de código" /></div>{codeActions.length > 0 && <div className="editor-completions code-actions-menu" role="listbox" aria-label="Ações rápidas de Python">{codeActions.map(action => <button key={action.id} onMouseDown={event => { event.preventDefault(); applyPythonCodeAction(action); }}><span className="completion-kind symbol">⚡</span><strong>{action.title}</strong><small>{action.code} · correção segura</small></button>)}</div>}{editorCompletions.length > 0 && <div className="editor-completions" role="listbox" aria-label="Sugestões de código">{editorCompletions.map((item, index) => <button key={item.kind + ":" + item.label} className={index === activeCompletionIndex ? "selected" : ""} role="option" aria-selected={index === activeCompletionIndex} onMouseDown={event => { event.preventDefault(); applyEditorCompletion(item); }}><span className={"completion-kind " + item.kind}>{item.kind === "keyword" ? "K" : item.kind === "symbol" ? "ƒ" : item.kind === "import" ? "↗" : "F"}</span><strong>{item.label}</strong><small>{item.detail}</small></button>)}</div>}</div></div> : projectRoot && settings.showWorkspaceOverview ? <div className="workspace-home">
                <div className="workspace-home-heading"><div><span className="eyebrow">WORKSPACE ATIVO</span><h1>{projectRoot.replaceAll("\\\\", "/").split("/").filter(Boolean).pop() || "Projeto"}</h1><p>{projectRoot}</p></div><span className={`workspace-runtime-pill ${runtimeStatus}`}><i/>{runtimeStatus === "online" ? "Core conectado" : runtimeStatus === "connecting" ? "Conectando ao Core" : "Core desconectado"}</span></div>
                <div className="workspace-home-actions"><button onClick={() => setActiveNav("explorer")}><Files size={15}/> Explorar arquivos</button><button className="secondary" onClick={() => setActiveNav("tasks")}><Workflow size={15}/> Processos e tarefas</button><button className="secondary" onClick={() => setActiveNav("activity")}><Activity size={15}/> Atividade</button></div>
                <div className="workspace-overview-grid">
                  <article><span>ARQUIVOS NO EXPLORER</span><strong>{projectEntries.length}</strong><small>Itens encontrados na raiz e pastas carregadas</small></article>
                  <article><span>TAREFAS RECENTES</span><strong>{runtimeTasks.length}</strong><small>{runtimeTasks.filter(task => ["Em execução", "Validando", "Retomando"].includes(task.status)).length} em andamento</small></article>
                  <article><span>MODELO PRINCIPAL</span><strong>{settings.model || "Não configurado"}</strong><small>{modelAvailability === "available" ? "Modelo instalado · inferência não testada" : modelAvailability === "checking" ? "Verificando disponibilidade" : modelAvailability === "unavailable" ? "Modelo indisponível" : "Estado ainda não verificado"}</small></article>
                </div>
                <section className="workspace-recent-files"><div className="workspace-section-heading"><strong>Arquivos abertos</strong><span>{openTabs.length} aba(s)</span></div>
                  {openTabs.length ? openTabs.slice(-6).reverse().map(tab => <button key={tab.path} onClick={() => { setOpenedPath(tab.path); setSelectedFile(tab.name); setFileContent(tab.content); setFileDirty(tab.dirty); }}><FileCode2 size={15}/><span><strong>{tab.name}{tab.dirty ? " · não salvo" : ""}</strong><small>{tab.path}</small></span><ChevronRight size={14}/></button>) : <p>Abra um arquivo pelo Explorer para começar a trabalhar. O painel do Agent permanece disponível ao lado.</p>}
                </section>
                <div className="workspace-home-hint"><Zap size={15}/><span>Peça ao Agent para investigar uma dúvida, planejar uma alteração ou executar uma tarefa. Mudanças continuam sujeitas à aprovação.</span></div>
                {runtimeError && <div className="workspace-runtime-error" role="alert"><AlertCircle size={14}/><span>{runtimeError}</span><button onClick={() => setRuntimeError(null)} aria-label="Dispensar erro"><X size={13}/></button></div>}
              </div> : <div className="welcome"><div className="welcome-icon"><Zap size={24}/></div><h1>KardecAgent <span>Studio</span></h1><p>Seu ambiente de desenvolvimento orientado por agentes.</p><div className="welcome-actions"><button onClick={openProject}><Folder size={15}/> Abrir projeto</button><button className="secondary" onClick={() => setActiveNav("tasks")}><Plus size={15}/> Ver processos</button></div><div className="quick-grid"><div><span className="quick-label">WORKSPACE</span><strong>Projeto local</strong><small>Selecione uma pasta para começar</small></div><div><span className="quick-label">RUNTIME</span><strong className="status-muted">{runtimeStatus === "online" ? "Conectado" : runtimeStatus === "connecting" ? "Conectando" : "Desconectado"}</strong><small>{runtimeError || (runtimeStatus === "online" ? (modelAvailability === "checking" ? "Core ativo; verificando Ollama e modelo configurado" : modelAvailability === "available" ? "Ollama acessível e modelo instalado (inferência ainda não testada)" : modelAvailability === "unavailable" ? "Core ativo, mas Ollama ou modelo configurado indisponível" : "Core ativo; estado do modelo ainda não verificado") : "Abra um projeto para iniciar o core Python")}</small></div></div></div>}
              </div>
              <div className="bottom-panel"><div className="panel-tabs">{["Atividades","Output","Problemas","Terminal","Alterações"].map(tab => <button key={tab} className={bottomPanel === tab ? "panel-tab active" : "panel-tab"} onClick={() => setBottomPanel(tab)}>{tab}</button>)}<button className="panel-collapse"><ChevronDown size={14}/></button></div><div className="panel-content">{bottomPanel === "Alterações" ? <div className="git-panel">
                <div className="git-toolbar"><div><strong>{gitStatus?.branch || "Git"}</strong><small>{gitStatus ? gitStatus.ahead + " à frente · " + gitStatus.behind + " atrás" + (gitStatus.truncated ? " · primeiros 5.000 arquivos" : "") : "Estado do repositório"}</small></div><button onClick={() => void refreshGitStatus()} disabled={gitLoading}><RefreshCw size={13}/>{gitLoading ? "Atualizando..." : "Atualizar"}</button></div>
                {gitError && <div className="git-error" role="alert">{gitError}</div>}
                {gitStatus && <div className="git-workspace"><div className="git-file-list">
                  <div className="git-file-list-head"><strong>Alterações</strong><span>{gitStatus.files.length}</span></div>
                  {gitStatus.files.length ? gitStatus.files.map(file => <button key={file.path} className={gitSelectedFile === file.path ? "git-file selected" : "git-file"} onClick={() => void loadGitDiff(file.path)}><span className="git-file-status">{file.status}</span><span>{file.path}</span><small>{file.untracked ? "Novo" : file.staged && file.unstaged ? "Index + local" : file.staged ? "Preparado" : "Modificado"}</small></button>) : <p className="git-empty">Nenhuma alteração pendente.</p>}
                </div><div className="git-diff-view">
                  {gitSelectedFile ? <><div className="git-diff-head"><strong>{gitSelectedFile}</strong><div>{gitStatus.files.find(file => file.path === gitSelectedFile)?.unstaged || gitStatus.files.find(file => file.path === gitSelectedFile)?.untracked ? <button onClick={() => void stageGitFile(gitSelectedFile)} disabled={gitLoading}>Preparar</button> : null}{gitStatus.files.find(file => file.path === gitSelectedFile)?.staged ? <button onClick={() => void unstageGitFile(gitSelectedFile)} disabled={gitLoading}>Desfazer stage</button> : null}</div></div><pre>{[gitDiff?.staged ? "=== STAGED ===\n" + gitDiff.staged : "", gitDiff?.working ? "=== WORKING TREE ===\n" + gitDiff.working : ""].filter(Boolean).join("\n") || (gitStatus.files.find(file => file.path === gitSelectedFile)?.untracked ? "Arquivo novo. Prepare-o para visualizar o diff." : "Nenhum diff textual disponível para este arquivo.")}</pre></> : <div className="git-empty">Selecione um arquivo para visualizar o diff.</div>}
                </div></div>}
                <form className="git-commit-form" onSubmit={event => { event.preventDefault(); void commitGitChanges(); }}><input value={gitCommitMessage} onChange={event => setGitCommitMessage(event.target.value)} placeholder="Mensagem do commit..." maxLength={2000}/><button type="submit" disabled={gitCommitBusy || !gitCommitMessage.trim() || !gitStatus?.files.some(file => file.staged)}>{gitCommitBusy ? "Commitando..." : "Commit"}</button></form>
                <div className="git-footer-note">Ações locais · nenhum push ou envio remoto é realizado automaticamente.</div>
              </div> : bottomPanel === "Problemas" ? <div className="editor-problems">{editorDiagnostics.length ? editorDiagnostics.map((diagnostic, index) => <button key={diagnostic.source + ":" + diagnostic.line + ":" + diagnostic.column + ":" + index} className={"editor-problem " + diagnostic.severity} onClick={() => jumpToEditorDiagnostic(diagnostic)}><span>{diagnostic.severity === "error" ? "E" : "W"}</span><strong>{diagnostic.code || diagnostic.source.toUpperCase()}</strong><small>{diagnostic.line}:{diagnostic.column}</small><p>{diagnostic.message}</p></button>) : <div className="editor-problems-empty"><CheckCircle2 size={15}/>{openedPath ? "Nenhum diagnóstico registrado. Execute a análise de código para verificar este arquivo." : "Abra um arquivo para ver diagnósticos."}</div>}</div> : bottomPanel === "Terminal" ? <div className="integrated-terminal" style={{ fontSize: settings.terminalFontSize + "px" }}><div className="terminal-toolbar"><span><Terminal size={13}/> {terminalReady ? "Terminal ativo · PID " + (terminalDiagnostics?.pid ?? "—") : terminalDiagnostics?.running ? "Canal fechado · processo PID " + (terminalDiagnostics.pid ?? "—") : terminalDiagnostics?.last_exit_code !== null && terminalDiagnostics?.last_exit_code !== undefined ? "Terminal encerrado · código " + terminalDiagnostics.last_exit_code : "Terminal parado"}</span><div><button onClick={() => setTerminalOutput([])} disabled={!terminalOutput.length}>Limpar</button><button onClick={() => void startTerminal()} disabled={terminalReady || Boolean(terminalDiagnostics?.running) || !projectRoot}>Novo terminal</button><button onClick={() => void stopTerminal()} disabled={!terminalDiagnostics?.running}><Square size={11}/> Encerrar</button></div></div><div className="terminal-screen">{terminalOutput.map((line,index) => <div key={index}>{line}</div>)}</div><form className="terminal-command" onSubmit={event => { event.preventDefault(); void sendTerminalCommand(); }}><span>{settings.shell === "cmd" ? ">" : "PS>"}</span><input value={terminalInput} onChange={event => setTerminalInput(event.target.value)} placeholder={terminalReady ? "Digite um comando e pressione Enter..." : "Inicie um terminal para executar comandos"} disabled={!terminalReady}/><button type="submit" disabled={!terminalReady || !terminalInput.trim()}><Send size={13}/></button></form></div> : bottomPanel === "Output" && qualityOutput ? <div className="run-output"><div className="run-output-header"><strong>{qualityOutput.language} · {qualityOutput.file} · {qualityOutput.tool}</strong><span className={qualityOutput.available && qualityOutput.exit_code === 0 && !qualityOutput.output.trim() ? "run-success" : "run-failure"}>{!qualityOutput.available ? "Ferramenta indisponível" : qualityOutput.fixed ? "Correções aplicadas" : qualityOutput.exit_code === 0 && !qualityOutput.output.trim() ? "Sem problemas" : qualityOutput.exit_code === 0 ? "Ajustes sugeridos" : "Problemas encontrados"}</span></div><pre>{qualityOutput.output}</pre></div> : bottomPanel === "Output" && runOutput ? <div className="run-output"><div className="run-output-header"><strong>{runOutput.language} · {runOutput.file}</strong><span className={runOutput.exit_code === 0 && !runOutput.timed_out ? "run-success" : "run-failure"}>{runOutput.timed_out ? "Tempo esgotado" : "Código de saída: " + runOutput.exit_code}</span></div><pre>{[runOutput.stdout, runOutput.stderr].filter(Boolean).join("\n") || "(sem saída)"}</pre></div> : <><Clock3 size={14}/><span>{bottomPanel === "Output" ? "A saída dos programas executados aparecerá aqui." : bottomPanel === "Alterações" ? "As alterações de arquivos serão exibidas aqui." : "Eventos do runtime aparecerão aqui, sem polling contínuo."}</span></>}</div></div>
            </>
          )}
        </section>
        <aside className="agent-panel">
          {activeNav === "tasks" ? (
            <div className="process-inspector">
              <div className="agent-header"><div><GitFork size={16}/><strong>Detalhes do processo</strong></div><span className="live-dot">INSPECTOR</span></div>
              <div className="inspector-content">
                <span className="eyebrow">RUNTIME / SUBTAREFAS</span>
                {runtimeSubtasks.length ? <>
                  <h3>{runtimeSubtasks.find(item => item.id === activeRuntimeSubtask)?.title || "Quadro de execução"}</h3>
                  <span className="inspector-status status-active">{runtimeSubtasks.find(item => item.id === activeRuntimeSubtask)?.status || "planejado"}</span>
                  <div className="inspector-divider"/>
                  <div className="inspector-section-head"><strong>Dependências e escopo</strong></div>
                  {runtimeSubtasks.map(item => <div className="runtime-inspector-item" key={item.id}>
                    <strong>{item.id} · {item.title}</strong>
                    <small>Estado: {item.status} · depende de: {item.dependencies.length ? item.dependencies.join(", ") : "nenhuma"}</small>
                    <small>Escopo: {item.scope.length ? item.scope.join(", ") : "não informado"}</small>
                  </div>)}
                </> : runtimePlanSteps.length ? <>
                  <h3>Plano aprovado</h3>
                  <div className="inspector-section-head"><strong>Etapas do plano</strong></div>
                  {runtimePlanSteps.map(step => <div className="runtime-inspector-item" key={step.step}><strong>Etapa {step.step} · {step.title}</strong><small>Estado: {step.status === "interrupted" ? "interrompida · disponível para retomada" : step.status === "failed" ? "falhou" : step.status}</small></div>)}
                </> : <div className="runtime-graph-empty"><Workflow size={20}/><strong>Nenhum plano recebido</strong><p>O inspetor será preenchido quando o gestor publicar o plano aprovado.</p></div>}
                <div className="inspector-divider"/>
                <div className="inspector-section-head"><strong>Runtime Python</strong></div>
                <div className="selected-agent-card"><div className={"agent-avatar-small " + (runtimeBusy ? "running" : "done")}><Bot size={15}/></div><div><strong>AgentLoop / Orchestrator</strong><small>{runtimeBusy ? (runtimeActivity || "Ativo") : recoverableTaskCount ? `Parado · ${recoverableTaskCount} tarefa(s) recuperável(is)` : "Ocioso"} · {runtimeLimits?.execution_mode || "modo não informado"}</small></div></div>
                <div className="inspector-note"><AlertCircle size={14}/><span>O núcleo atual utiliza um executor Python sequencial. Agentes concorrentes só serão exibidos quando existirem workers reais no runtime.</span></div>
              </div>
            </div>
          ) : <>
            <div className="agent-header"><div><Bot size={17}/><strong>Agent</strong></div><span className="live-dot">{runtimeStatus === "online" ? "● Online" : runtimeStatus === "connecting" ? "● Conectando" : "● Offline"}</span></div>
            {chatMessages.length > 0 && <div className="agent-chat-history" aria-live="polite" ref={chatHistoryRef}>
              {(() => {
                const groups = new Map<string, typeof chatMessages>();
                for (const message of chatMessages) {
                  const date = message.createdAt && !Number.isNaN(Date.parse(message.createdAt)) ? new Date(message.createdAt) : null;
                  const key = date ? [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0")].join("-") : "undated";
                  groups.set(key, [...(groups.get(key) || []), message]);
                }
                const today = new Date();
                const todayKey = [today.getFullYear(), String(today.getMonth() + 1).padStart(2, "0"), String(today.getDate()).padStart(2, "0")].join("-");
                // Undated legacy messages are always the oldest group, never the newest.
                // Otherwise they become expanded by default and look like fresh activity.
                const orderedGroups = [...groups.entries()].sort(([left], [right]) =>
                  left === "undated" ? -1 : right === "undated" ? 1 : left.localeCompare(right)
                );
                return orderedGroups.map(([key, messages], index) => {
                  const date = key === "undated" ? null : new Date(key + "T12:00:00");
                  const yesterday = new Date(today); yesterday.setDate(today.getDate() - 1);
                  const yesterdayKey = [yesterday.getFullYear(), String(yesterday.getMonth() + 1).padStart(2, "0"), String(yesterday.getDate()).padStart(2, "0")].join("-");
                  const label = key === todayKey ? "Hoje" : key === yesterdayKey ? "Ontem" : date ? date.toLocaleDateString("pt-BR", { weekday: "long", day: "2-digit", month: "long", year: "numeric" }) : "Histórico sem data";
                  const collapsed = collapsedChatDates[key] ?? (key === "undated" || index < orderedGroups.length - 1);
                  return <section className="chat-date-group" key={key}>
                    <button className="chat-date-heading" onClick={() => setCollapsedChatDates(current => ({ ...current, [key]: !collapsed }))} aria-expanded={!collapsed}><span>{label}</span><small>{messages.length} mensagem(ns)</small><ChevronDown size={13} className={collapsed ? "collapsed" : ""}/></button>
                    {!collapsed && messages.map(message => <article className={`agent-chat-message role-${message.role} ${message.status || ""}`} key={message.id}>
                      <span>{message.role === "user" ? "Você" : "KardecAgent"}{message.status === "sending" ? " · enviando" : message.status === "sent" ? " · recebida" : message.status === "rejected" ? " · não enviada" : message.status === "failed" ? " · falha" : ""}<time>{message.createdAt && !Number.isNaN(Date.parse(message.createdAt)) ? new Date(message.createdAt).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }) : "—"}</time></span>
                      {renderChatMessage(message.text)}
                    </article>)}
                  </section>;
                });
              })()}
            </div>}
            {pendingApproval ? <div className="approval-prompt">
              <div className="approval-prompt-head"><ShieldCheck size={18}/><strong>{pendingApproval.kind === "high_risk" ? "Aprovação adicional de alto risco" : pendingApproval.kind === "model_switch" ? "Autorizar troca de modelo" : pendingApproval.kind === "specialist_dispatch" ? "Autorizar despacho de especialista" : "Aprovar plano de execução"}</strong></div>
              <span className="approval-risk">RISCO: {pendingApproval.risk.toUpperCase()}</span>
              <pre>{pendingApproval.summary}</pre>
              <div className="approval-actions"><button onClick={() => respondToApproval("reject")} className="approval-reject" disabled={approvalSubmitting}>Rejeitar</button><button onClick={() => respondToApproval("approve")} className="approval-accept" disabled={approvalSubmitting}>{approvalSubmitting ? "Enviando..." : pendingApproval.kind === "model_switch" ? "Aprovar troca" : pendingApproval.kind === "specialist_dispatch" ? "Aprovar especialista" : "Aprovar execução"}</button></div>
            </div> : chatMessages.length === 0 ? <div className="agent-empty"><div className="agent-orb"><Bot size={24}/></div><strong>Pronto para trabalhar</strong><p>Abra um projeto e descreva o que deseja construir. O KardecAgent planeja, executa e valida com você no controle.</p></div> : null}
            <div className="agent-composer">
              <label htmlFor="manager-instruction">Instrução para o gestor</label>
              <Mentions draft={instructionDraft} root={projectRoot} paths={projectCompletionFiles} tabs={openTabs} onPick={setInstructionDraft}/>
              <textarea id="manager-instruction" value={instructionDraft} onChange={event => setInstructionDraft(event.target.value.slice(0, 8000))} placeholder="Use @ para marcar arquivos, pastas e funções. Ex.: Analise o projeto, proponha um plano e implemente a autenticação..." rows={4} maxLength={8000}/>
              <div className="composer-footer"><Suggestions onPick={setInstructionDraft}/><span>{instructionDraft.length}/8000 · {runtimeStatus !== "online" ? "Aguardando conexão" : runtimeBusy ? "Gestor ocupado" : "Pronto para enviar"}</span>{runtimeBusy && <button type="button" className="studio-stop" onClick={() => void invoke("send_runtime_command", { message: { type: "task.cancel", schema_version: 1, command_id: crypto.randomUUID(), payload: {} } }).catch(error => setRuntimeError(String(error)))}>Parar tarefa</button>}<button onClick={submitInstruction} disabled={!projectRoot || !instructionDraft.trim() || runtimeStatus !== "online" || runtimeBusy} title={runtimeStatus === "online" ? "Enviar instrução ao gestor" : "Runtime Python ainda não conectado"}><Plus size={15}/></button></div>
              <small className="composer-hint">O agente considera os arquivos, o histórico e as memórias salvas. Perguntas recebem explicações; somente pedidos claros de alteração geram plano e aprovação.</small>
            </div>
            <div className="agent-foot"><ShieldCheck size={13}/> Aprovações e ações sensíveis sob seu controle</div>
          </>}
        </aside>
      </div>


      {settingsOpen && <div className="settings-backdrop" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget) setSettingsOpen(false); }}>
        <section className="settings-dialog settings-dialog-wide" role="dialog" aria-modal="true" aria-labelledby="settings-title">
          <header className="settings-header"><div><span className="eyebrow">CENTRAL DE PREFERÊNCIAS</span><h2 id="settings-title">Configurações do KardecAgent Studio</h2></div><button className="icon-button" onClick={() => setSettingsOpen(false)} aria-label="Fechar configurações"><X size={18}/></button></header>
          <div className="settings-layout">
            <nav className="settings-nav" aria-label="Categorias de configuração">
              <button className={settingsSection === "agent" ? "active" : ""} onClick={() => setSettingsSection("agent")}><Workflow size={15}/> Comportamento do agente</button>
              <button className={settingsSection === "core" ? "active" : ""} onClick={() => setSettingsSection("core")}><Bot size={15}/> Core e IA</button>
              <button className={settingsSection === "intelligence" ? "active" : ""} onClick={() => setSettingsSection("intelligence")}><Workflow size={15}/> Inteligências</button>
              <button className={settingsSection === "apps" ? "active" : ""} onClick={() => setSettingsSection("apps")}><Search size={15}/> Aplicativos</button>
              <button className={settingsSection === "editor" ? "active" : ""} onClick={() => setSettingsSection("editor")}><FileCode2 size={15}/> Editor</button>
              <button className={settingsSection === "appearance" ? "active" : ""} onClick={() => setSettingsSection("appearance")}><Activity size={15}/> Aparência</button>
              <button className={settingsSection === "terminal" ? "active" : ""} onClick={() => setSettingsSection("terminal")}><Terminal size={15}/> Terminal</button>
              <button className={settingsSection === "memory" ? "active" : ""} onClick={() => { setSettingsSection("memory"); void loadMemory(); }}><Bot size={15}/> Memória do agente</button>
              <button className={settingsSection === "diagnostics" ? "active" : ""} onClick={() => { setSettingsSection("diagnostics"); void refreshCoreDiagnostics(); }}><Activity size={15}/> Diagnóstico</button>
              <button className={settingsSection === "workspace" ? "active" : ""} onClick={() => setSettingsSection("workspace")}><Folder size={15}/> Workspace e segurança</button>
            </nav>
            <div className="settings-page">
              {settingsSection === "agent" && <>
                <div className="settings-page-heading"><strong>Comportamento do agente</strong><p>Ajuste como o agente trabalha com modelos pequenos. Salvar reinicia o Core.</p></div>
                <div className="settings-section">
                  <label>Janela de contexto (tokens)
                    <select value={settings.contextWindow} onChange={event => setSettings(current => ({ ...current, contextWindow: Number(event.target.value) }))}>
                      <option value={8192}>8192 · usa menos memória</option><option value={16384}>16384 · recomendado</option><option value={32768}>32768 · exige mais memória</option>
                    </select>
                  </label>
                  <label>Máximo de passos por tarefa<input type="number" min={5} max={100} value={settings.maxIterations} onChange={event => setSettings(current => ({ ...current, maxIterations: Math.min(100, Math.max(5, Number(event.target.value) || 20)) }))}/></label>
                  <label>Exigir teste para mudanças de comportamento
                    <select value={settings.requireTests} onChange={event => setSettings(current => ({ ...current, requireTests: event.target.value as StudioSettings["requireTests"] }))}>
                      <option value="plan">Quando o plano inclui teste</option><option value="strict">Sempre</option><option value="0">Nunca</option>
                    </select>
                  </label>
                  <label className="settings-toggle"><input type="checkbox" checked={settings.strictSteps} onChange={event => setSettings(current => ({ ...current, strictSteps: event.target.checked }))}/> Seguir os passos do plano de forma rígida</label>
                  <label className="settings-toggle"><input type="checkbox" checked={settings.autoBuiltinSkills} onChange={event => setSettings(current => ({ ...current, autoBuiltinSkills: event.target.checked }))}/> Usar Skills nativas automaticamente</label>
                  <label className="settings-toggle"><input type="checkbox" checked={settings.smokeRun} onChange={event => setSettings(current => ({ ...current, smokeRun: event.target.checked }))}/> Sem testes no projeto, executar o arquivo alterado para achar erros (pede aprovação)</label>
                </div>
              </>}
              {settingsSection === "apps" && <McpEditor/>}
              {settingsSection === "core" && <>
                <div className="settings-page-heading"><strong>Core e inteligência artificial</strong><p>Controle a conexão local, o modelo e o ambiente Python usado pelo agente.</p></div>
                <div className="settings-section">
                  <div className="settings-section-title"><Wifi size={16}/><strong>Conexão com Ollama</strong></div>
                  <label>Endereço do servidor<input value={settings.ollamaUrl} onChange={event => setSettings(current => ({ ...current, ollamaUrl: event.target.value }))} placeholder="http://127.0.0.1:11434"/></label>
                  <label>Modelo principal
                    <select value={settings.model} onChange={event => setSettings(current => ({ ...current, model: event.target.value }))}>
                      {!ollamaTest?.models?.includes(settings.model) && <option value={settings.model}>{settings.model} · configurado</option>}
                      {(ollamaTest?.models || []).map(model => <option key={model} value={model}>{model}</option>)}
                    </select>
                  </label>
                  <label>Modelo rápido (opcional)
                    <select value={settings.fastModel} onChange={event => setSettings(current => ({ ...current, fastModel: event.target.value }))}>
                      <option value="">Desativado</option>
                      {(ollamaTest?.models || []).map(model => <option key={model} value={model}>{model}</option>)}
                    </select>
                  </label>
                  <p className="settings-help">A lista é preenchida pela resposta real do Ollama ao testar a conexão. Se a lista ainda não estiver carregada, atualize os modelos antes de escolher.</p>
                  <label className="settings-toggle"><input type="checkbox" checked={settings.modelRoutingEnabled} onChange={event => setSettings(current => ({ ...current, modelRoutingEnabled: event.target.checked }))}/> Ativar roteamento adaptativo para perguntas simples</label>
                  <p className="settings-help">Quando ativado, perguntas curtas podem usar o modelo rápido. Planejamento, código e execução continuam no modelo principal. O modelo rápido precisa estar instalado; se falhar, o Core escala para o principal.</p>
                  {settings.modelRoutingEnabled && !settings.fastModel.trim() && <div className="ollama-test-result error"><AlertCircle size={15}/><div><strong>Modelo rápido obrigatório</strong><p>Informe um modelo rápido instalado antes de salvar o roteamento adaptativo.</p></div></div>}
                  <p className="settings-help">Perfil econômico ativo: contexto de 4.096 tokens, geração limitada e descarregamento do modelo após dois minutos sem uso. O Core é iniciado automaticamente pelo Studio; para gerar respostas, mantenha o Ollama ativo e instale o modelo selecionado.</p>
                  <div className="settings-actions"><button className="settings-secondary" onClick={() => setSettings(current => ({ ...current, model: "qwen2.5-coder:1.5b" }))}>Selecionar modelo ultra-leve (1.5B)</button></div>
                  <label>Tempo limite de resposta (segundos)<input type="number" min={10} max={900} value={settings.timeout} onChange={event => setSettings(current => ({ ...current, timeout: Math.max(10, Math.min(900, Number(event.target.value) || 180)) }))}/></label>
                  <div className="settings-actions"><button className="settings-secondary" disabled={ollamaTesting} onClick={async () => {
                    setOllamaTesting(true); setOllamaTest(null);
                    try { const result = await invoke<{ version: string; models: string[]; model: string; fast_model: string | null; routing_enabled: boolean; response: string }>("test_ollama_connection", { ollamaBaseUrl: settings.ollamaUrl, llmModel: settings.model, fastModel: settings.fastModel, modelRoutingEnabled: settings.modelRoutingEnabled, llmTimeoutSeconds: settings.timeout, pythonExecutable: settings.pythonPath.trim() || null }); setOllamaTest({ ok: true, version: result.version, models: result.models, fastModel: result.fast_model, routingEnabled: result.routing_enabled, message: result.response }); }
                    catch (error) { setOllamaTest({ ok: false, message: String(error) }); }
                    finally { setOllamaTesting(false); }
                  }}><Wifi size={14}/>{ollamaTesting ? "Testando modelo..." : "Testar conexão e modelo"}</button></div>
                  {ollamaTest && <div className={ollamaTest.ok ? "ollama-test-result success" : "ollama-test-result error"}>{ollamaTest.ok ? <CheckCircle size={15}/> : <AlertCircle size={15}/>}<div><strong>{ollamaTest.ok ? "Ollama respondeu corretamente" : "Falha na conexão"}</strong><p>{ollamaTest.message}</p>{ollamaTest.version && <small>Ollama {ollamaTest.version} · Modelo {settings.model}</small>}{ollamaTest.models && <small>Modelos instalados: {ollamaTest.models.join(", ") || "nenhum"}</small>}{ollamaTest.routingEnabled && <small>Roteamento ativo · modelo rápido: {ollamaTest.fastModel || "não configurado"}</small>}</div></div>}
                </div>
                <div className="settings-section">
                  <div className="settings-section-title"><Bot size={16}/><strong>Ambiente do Core</strong></div>
                  <p className="settings-help">O instalador do Studio inclui o Core Python integrado. Você não precisa instalar Python nem executar comandos manualmente. O campo abaixo é apenas para desenvolvedores que desejam substituir o Core integrado.</p>
                  <label>Python manual (opcional)<input value={settings.pythonPath} onChange={event => setSettings(current => ({ ...current, pythonPath: event.target.value }))} placeholder="Automático — ou C:\Python312\python.exe"/></label>
                  <p className="settings-help">Deixe vazio para usar o Core integrado. Informe um python.exe apenas para desenvolvimento ou diagnóstico avançado.</p>
                </div>
                <div className="settings-section">
                  <div className="settings-section-title"><RefreshCw size={16}/><strong>Controle do Core</strong></div>
                  <label className="settings-checkbox"><input type="checkbox" checked={settings.autoStartCore} onChange={event => setSettings(current => ({ ...current, autoStartCore: event.target.checked }))}/> Iniciar o Core automaticamente ao abrir um projeto</label>
                  <p className="settings-help">O Core roda em um processo Python separado. Você pode consultar o processo ou reiniciá-lo sem fechar a IDE.</p>
                  <div className="settings-actions"><button className="settings-secondary" onClick={() => void refreshCoreDiagnostics()}>Verificar processo</button><button className="settings-primary" disabled={!projectRoot || runtimeBusy} onClick={() => void restartCore()}>Reiniciar Core</button></div>
                </div>
              </>}
              {settingsSection === "intelligence" && <>
                <div className="settings-page-heading"><strong>Arquitetura de inteligências</strong><p>Configure o cérebro persistente que coordena o agente, separado do modelo conversacional e do executor.</p></div>
                <div className="settings-section">
                  <div className="settings-section-title"><Bot size={16}/><strong>Cérebro cognitivo persistente</strong></div>
                  <label className="settings-toggle"><input type="checkbox" checked={settings.cognitiveBrainEnabled} onChange={event => setSettings(current => ({ ...current, cognitiveBrainEnabled: event.target.checked }))}/> Ativar cérebro cognitivo</label>
                  <p className="settings-help"><code>KARDECAGENT_COGNITIVE_BRAIN_ENABLED={settings.cognitiveBrainEnabled ? "true" : "false"}</code></p>
                  <p className="settings-help">O cérebro recebe contexto compacto para selecionar estratégias. Ele não executa ferramentas, não concede permissões e não substitui o executor principal. Requer Ollama e um modelo instalado.</p>
                  <label>Modelo do cérebro
                    <select value={settings.cognitiveBrainModel} onChange={event => setSettings(current => ({ ...current, cognitiveBrainModel: event.target.value }))}>
                      <option value="">Usar modelo principal ({settings.model})</option>
                      {!ollamaTest?.models?.includes(settings.cognitiveBrainModel) && settings.cognitiveBrainModel && <option value={settings.cognitiveBrainModel}>{settings.cognitiveBrainModel} · configurado</option>}
                      {(ollamaTest?.models || []).map(model => <option key={model} value={model}>{model}</option>)}
                    </select>
                  </label>
                  <p className="settings-help"><code>KARDECAGENT_COGNITIVE_BRAIN_MODEL={settings.cognitiveBrainModel.trim() || "(vazio: usa o modelo principal)"}</code></p>
                  <p className="settings-help">O modelo escolhido permanece dedicado ao raciocínio e à coordenação. Deixe em branco para reutilizar o modelo principal. A ativação é opcional e pode ser ligada após confirmar que o modelo está instalado.</p>
                  {settings.cognitiveBrainEnabled && <div className="ollama-test-result"><CheckCircle2 size={15}/><div><strong>Configuração preparada</strong><p>As opções serão aplicadas ao iniciar novamente o Core. O cérebro não altera o modelo autorizado para executar tarefas.</p></div></div>}
                </div>
                <div className="settings-section">
                  <div className="settings-section-title"><Workflow size={16}/><strong>Registros cognitivos do projeto</strong></div>
                  <p className="settings-help">Consulte e edite os perfis persistentes de modelos e especialistas deste projeto. O Core valida o contrato antes de gravar; cadastrar um perfil não carrega modelos, ativa especialistas ou concede permissões.</p>
                  <div className="settings-actions">
                    <button className="settings-secondary" disabled={cognitiveRegistryLoading || cognitiveRegistrySaving || runtimeStatus !== "online" || runtimeBusy} onClick={() => void loadCognitiveRegistry()}>{cognitiveRegistryLoading ? "Carregando..." : "Carregar registros"}</button>
                    <button className="settings-primary" disabled={!cognitiveRegistryDraft.trim() || cognitiveRegistryLoading || cognitiveRegistrySaving || runtimeStatus !== "online" || runtimeBusy} onClick={() => void saveCognitiveRegistry()}>{cognitiveRegistrySaving ? "Validando e salvando..." : "Validar e salvar"}</button>
                  </div>
                  <label>Snapshot JSON
                    <textarea
                      value={cognitiveRegistryDraft}
                      onChange={event => { setCognitiveRegistryDraft(event.target.value); setCognitiveRegistryNotice(null); }}
                      spellCheck={false}
                      rows={18}
                      placeholder={'Clique em “Carregar registros” para obter o snapshot do projeto.'}
                      style={{ width: "100%", minHeight: 300, resize: "vertical", fontFamily: "ui-monospace, SFMono-Regular, Consolas, monospace", fontSize: 12, lineHeight: 1.5 }}
                    />
                  </label>
                  {cognitiveRegistryError && <p className="settings-error" role="alert">{cognitiveRegistryError}</p>}
                  {cognitiveRegistryNotice && <p className="settings-help" role="status">{cognitiveRegistryNotice}</p>}
                  <p className="settings-help">Os identificadores de perfis devem ser únicos. Especialistas que referenciam um modelo precisam usar um <code>profile_id</code> existente. Requisitos de RAM, VRAM e CPU desconhecidos devem permanecer como <code>null</code>, nunca como zero.</p>
                </div>
                <div className="settings-section">
                  <div className="settings-section-title"><Workflow size={16}/><strong>Catálogo de inteligências e capacidades</strong></div>
                  <p className="settings-help">Visão geral das capacidades que o KardecAgent já utiliza e das integrações planejadas. O estado operacional depende de uma conexão e de um modelo principal confirmados; capacidades futuras aparecem esmaecidas e não podem ser selecionadas.</p>
                  <div style={{display:"flex",flexWrap:"wrap",gap:8,margin:"12px 0"}}>
                    <span style={{fontSize:10,padding:"4px 8px",borderRadius:20,background:"rgba(34,197,94,.12)",color:"#86efac"}}>● Disponível / base operacional</span>
                    <span style={{fontSize:10,padding:"4px 8px",borderRadius:20,background:"rgba(148,163,184,.12)",color:"var(--text-muted)"}}>● Em desenvolvimento</span>
                  </div>
                  <div style={{display:"grid",gridTemplateColumns:"repeat(auto-fit,minmax(220px,1fr))",gap:12}}>
                    {[
                      {icon:"💬",name:"Texto e conversação",group:"Linguagem",description:"Chat, explicações, síntese e interação com o usuário.",live:true},
                      {icon:"💻",name:"Código e engenharia",group:"Desenvolvimento",description:"Leitura e alteração de arquivos, planejamento, ferramentas e verificação pelo AgentLoop.",live:true},
                      {icon:"🧠",name:"Raciocínio e planejamento",group:"Cognitivo",description:"Cérebro persistente, decomposição de tarefas e coordenação de especialistas.",live:true},
                      {icon:"🧩",name:"Agentes especialistas",group:"Agentes",description:"Registro do projeto, admissão M4, protocolo KIP e delegação com aprovação explícita integrados ao AgentLoop (opt-in via cérebro cognitivo).",live:true},
                      {icon:"🎨",name:"Geração de imagens",group:"Imagem",description:"Criação e edição de imagens por provedores especializados.",live:false},
                      {icon:"👁️",name:"Visão computacional",group:"Imagem",description:"Análise visual, leitura de imagens e compreensão multimodal.",live:false},
                      {icon:"🎙️",name:"Geração de áudio e voz",group:"Áudio",description:"Síntese de fala, vozes e geração de áudio.",live:false},
                      {icon:"📝",name:"Transcrição de áudio",group:"Áudio",description:"Reconhecimento de fala e transcrição de arquivos ou microfone.",live:false},
                      {icon:"🎬",name:"Geração de vídeo",group:"Vídeo",description:"Criação, edição e compreensão de vídeos.",live:false},
                      {icon:"🔎",name:"Embeddings e busca semântica",group:"Conhecimento",description:"Vetorização, indexação e recuperação semântica de conhecimento.",live:false},
                      {icon:"🌐",name:"Pesquisa e navegação",group:"Ferramentas",description:"Pesquisa externa, navegação assistida e coleta de fontes.",live:false},
                      {icon:"⚙️",name:"Automação multimodal",group:"Automação",description:"Fluxos que combinam texto, imagem, áudio, vídeo e ferramentas.",live:false},
                      {icon:"🧊",name:"Geração 3D",group:"Criação",description:"Geração de malhas, cenas e ativos tridimensionais.",live:false}
                    ].map(item => {
                      const ready = item.live && Boolean(ollamaTest?.ok && ollamaTest.models?.includes(settings.model));
                      const planned = !item.live;
                      return <article key={item.name} style={{padding:14,borderRadius:12,border:"1px solid var(--border-color,rgba(148,163,184,.18))",background:"var(--panel-bg,rgba(15,23,42,.22))",opacity:planned ? .52 : 1,filter:planned ? "grayscale(.75)" : "none",minHeight:126,display:"flex",flexDirection:"column",gap:7}}>
                        <div style={{display:"flex",alignItems:"center",gap:9}}><span style={{fontSize:21}}>{item.icon}</span><strong style={{fontSize:12}}>{item.name}</strong></div>
                        <span style={{fontSize:9,textTransform:"uppercase",letterSpacing:".08em",color:"var(--text-muted)"}}>{item.group}</span>
                        <p style={{fontSize:11,lineHeight:1.5,color:"var(--text-muted)",margin:0,flex:1}}>{item.description}</p>
                        <div style={{display:"flex",alignItems:"center",gap:6,fontSize:10,fontWeight:600,color:planned ? "var(--text-muted)" : ready ? "#86efac" : "#fbbf24"}}>
                          <span>{planned ? "●" : ready ? "●" : "◐"}</span>
                          {planned ? "Em desenvolvimento" : ready ? "Disponível · modelo principal" : "Aguardando validação do Ollama"}
                        </div>
                      </article>;
                    })}
                  </div>
                  <p className="settings-help" style={{marginTop:12}}>Importante: “Disponível” confirma a base integrada e o modelo principal instalado, não significa que todo modelo Ollama ofereça todas as capacidades. Imagem, áudio, vídeo e demais integrações só serão ativadas após implementação do provedor, testes e verificação de disponibilidade.</p>
                </div>
              </>}
              {settingsSection === "apps" && <>
                <div className="settings-page-heading"><strong>Aplicativos e conectores</strong><p>Gerencie quais serviços o agente pode consultar. As pesquisas desta primeira etapa são somente leitura e exigem ativação explícita.</p></div>
                <div className="settings-section">
                  <div className="settings-section-title"><Search size={16}/><strong>Pesquisa na internet</strong></div>
                  <label className="settings-toggle"><input type="checkbox" checked={appsSearchEnabled} onChange={event => void updateAppPermission(appsProvider, "search", event.target.checked)}/> Permitir pesquisas públicas nos provedores selecionados</label>
                  <p className="settings-help">A pesquisa na internet reutiliza o serviço web existente; a opção GitHub consulta a API pública oficial. O KardecAgent recebe título, URL e resumo; nenhum login ou credencial é enviado.</p>
                  <div className="settings-actions">
                    <button className={appsProvider === "web" ? "settings-primary" : "settings-secondary"} onClick={() => { if (appsSearchEnabled) void updateAppPermission(appsProvider, "search", false); setAppsProvider("web"); setAppsSearchEnabled(false); setAppsSearchResults([]); setAppsPageMarkdown(null); }}>Internet</button>
                    <button className={appsProvider === "github" ? "settings-primary" : "settings-secondary"} onClick={() => { if (appsSearchEnabled) void updateAppPermission(appsProvider, "search", false); setAppsProvider("github"); setAppsSearchEnabled(false); setAppsSearchResults([]); setAppsPageMarkdown(null); }}>GitHub</button>
                  </div>
                  <label>O que deseja pesquisar?
                    <input value={appsSearchQuery} maxLength={500} onChange={event => setAppsSearchQuery(event.target.value)} onKeyDown={event => { if (event.key === "Enter") void searchApps(); }} placeholder={appsProvider === "github" ? "Ex.: headless browser Rust automation" : "Ex.: documentação de Python asyncio"}/>
                  </label>
                  <div className="settings-actions"><button className="settings-primary" disabled={!appsSearchEnabled || !appsSearchQuery.trim() || appsSearchLoading || runtimeStatus !== "online" || runtimeBusy} onClick={() => void searchApps()}>{appsSearchLoading ? "Pesquisando..." : "Pesquisar"}</button></div>
                  {appsSearchError && <div className="ollama-test-result error"><AlertCircle size={15}/><p>{appsSearchError}</p></div>}
                  {appsSearchResults.map((result, index) => <article className="memory-record" key={result.url + index}>
                    <div className="diagnostic-row"><strong>{result.title}</strong><span>{appsProvider === "github" ? "GitHub público" : "Web"}</span></div>
                    <p>{result.snippet || result.url}</p>
                    <div className="settings-actions"><button className="settings-secondary" onClick={() => void copyActivityText(result.url)}>Copiar URL</button><button className="settings-secondary" disabled={!obscuraAvailable || !obscuraEnabled || appsPageLoading} onClick={() => void readAppPage(result.url)}>{appsPageLoading ? "Lendo..." : "Ler página com Obscura"}</button></div>
                    <small>{result.url}</small>
                  </article>)}
                  {appsSearchResults.length === 0 && !appsSearchLoading && <p className="settings-help">Os resultados aparecerão aqui. Ative a pesquisa e envie uma consulta.</p>}
                </div>
                <div className="settings-section">
                  <div className="settings-section-title"><Workflow size={16}/><strong>Navegador Obscura</strong></div>
                  <label className="settings-toggle"><input type="checkbox" checked={obscuraEnabled} disabled={!obscuraAvailable} onChange={event => void updateAppPermission("obscura", "read_page", event.target.checked)}/> Permitir leitura de páginas com Obscura</label>
                  <p className="settings-help">{obscuraAvailable ? "Obscura foi encontrado no PATH. A leitura de páginas usa o modo normal, sem stealth e sem acesso à rede privada." : "Obscura não foi detectado no PATH nesta sessão. Instale o binário oficial para habilitar a leitura de páginas completas."}</p>
                  {appsPageMarkdown && <pre className="diagnostic-logs" style={{maxHeight:420,overflow:"auto",whiteSpace:"pre-wrap"}}>{appsPageMarkdown}</pre>}
                  <small>Projeto de referência: h4ckf0r0day/obscura · navegador headless em Rust, compatibilidade CDP e servidor MCP.</small>
                </div>
                <div className="settings-section">
                  <div className="settings-section-title"><GitBranch size={16}/><strong>GitHub</strong></div>
                  <p className="settings-help">Conecte sua conta para o agente criar repositórios, enviar código, abrir Pull Requests e comentar. Toda ação que altera algo pede sua aprovação.</p>
                  <GitHubConnect onAsk={text => { setSettingsOpen(false); setInstructionDraft(text); setActiveNav("agent"); setAgentPaneCollapsed(false); }}/>
                </div>
                <div className="settings-section">
                  <div className="settings-section-title"><Workflow size={16}/><strong>Outros aplicativos planejados</strong></div>
                  <p className="settings-help">Estes conectores aparecem no catálogo para deixar claro o que está no roadmap. Permanecem desativados até existir autenticação, escopo e integração testada.</p>
                  <div style={{display:"grid",gridTemplateColumns:"repeat(auto-fit,minmax(180px,1fr))",gap:10}}>
                    {[
                      {name:"Google Drive",detail:"Arquivos e documentos",icon:"☁️"},
                      {name:"Slack e Discord",detail:"Mensagens e canais",icon:"💬"},
                      {name:"Notion e Jira",detail:"Conhecimento e tarefas",icon:"📚"},
                      {name:"GitLab e Bitbucket",detail:"Repositórios e CI",icon:"🦊"},
                      {name:"Servidores MCP",detail:"Ferramentas externas",icon:"🔌"}
                    ].map(item => <article key={item.name} style={{padding:12,border:"1px solid var(--border-color,rgba(148,163,184,.18))",borderRadius:10,opacity:.48,filter:"grayscale(.8)"}}>
                      <div style={{display:"flex",gap:8,alignItems:"center"}}><span>{item.icon}</span><strong style={{fontSize:12}}>{item.name}</strong></div>
                      <p className="settings-help" style={{margin:"6px 0 8px"}}>{item.detail}</p>
                      <small>Em desenvolvimento</small>
                    </article>)}
                  </div>
                </div>
              </>}
              {settingsSection === "editor" && <>
                <div className="settings-page-heading"><strong>Editor de código</strong><p>Personalize a leitura e a edição dos arquivos.</p></div>
                <div className="settings-section">
                  <label>Família da fonte<select value={settings.editorFontFamily} onChange={event => setSettings(current => ({ ...current, editorFontFamily: event.target.value }))}><option>Shantell Sans</option><option>Cascadia Code</option><option>JetBrains Mono</option><option>Fira Code</option><option>Consolas</option><option>Courier New</option><option>ui-monospace</option>{importedGoogleFontNames().map(family => <option key={family}>{family}</option>)}</select></label>
                  <label>Tamanho da fonte: {settings.editorFontSize}px<input type="range" min={10} max={24} value={settings.editorFontSize} onChange={event => setSettings(current => ({ ...current, editorFontSize: Number(event.target.value) }))}/></label>
                  <label>Altura da linha: {settings.lineHeight.toFixed(1)}<input type="range" min={1.2} max={2.2} step={0.1} value={settings.lineHeight} onChange={event => setSettings(current => ({ ...current, lineHeight: Number(event.target.value) }))}/></label>
                  <label>Espaços por tabulação<select value={settings.tabSize} onChange={event => setSettings(current => ({ ...current, tabSize: Number(event.target.value) }))}><option value={2}>2 espaços</option><option value={4}>4 espaços</option><option value={8}>8 espaços</option></select></label>
                  <label className="settings-checkbox"><input type="checkbox" checked={settings.wordWrap} onChange={event => setSettings(current => ({ ...current, wordWrap: event.target.checked }))}/> Quebra automática de linha</label>
                  <label className="settings-checkbox"><input type="checkbox" checked={settings.showLineNumbers} onChange={event => setSettings(current => ({ ...current, showLineNumbers: event.target.checked }))}/> Exibir números das linhas</label>
                  <div className="settings-preview" style={{fontFamily:settings.editorFontFamily,fontSize:settings.editorFontSize+"px",lineHeight:settings.lineHeight}}>const agent = "KardecAgent";<br/>await agent.run("Olá, mundo");</div>
                </div>
              </>}
              {settingsSection === "appearance" && <>
                <div className="settings-page-heading"><strong>Aparência e personalização</strong><p>Defina o tema, a cor de destaque e a tipografia da interface.</p></div>
                <div className="settings-section">
                  <label>Tema da IDE<select value={settings.uiTheme} onChange={event => setSettings(current => ({ ...current, uiTheme: event.target.value as StudioSettings["uiTheme"] }))}><option value="dark">Kardec Dark</option><option value="midnight">Midnight Blue</option><option value="light">Claro</option></select></label>
                  <label>Cor de destaque<select value={settings.accentColor} onChange={event => setSettings(current => ({ ...current, accentColor: event.target.value as StudioSettings["accentColor"] }))}><option value="violet">Violeta</option><option value="cyan">Ciano</option><option value="blue">Azul</option><option value="green">Verde</option></select></label>
                  <label>Fonte da interface<select value={settings.uiFontFamily} onChange={event => setSettings(current => ({ ...current, uiFontFamily: event.target.value }))}><option>Shantell Sans</option><option>Inter</option><option>Segoe UI</option><option>Arial</option><option>Roboto</option><option>system-ui</option>{importedGoogleFontNames().map(family => <option key={family}>{family}</option>)}</select></label>
                  <label>Escala da interface: {settings.uiFontSize}px<input type="range" min={11} max={16} value={settings.uiFontSize} onChange={event => setSettings(current => ({ ...current, uiFontSize: Number(event.target.value) }))}/></label>
                  <div className="settings-preview"><strong>KardecAgent Studio</strong><p>Prévia da tipografia e do tema selecionado.</p><span className="settings-accent-preview">Destaque da interface</span></div>
                  <div className="settings-section-title"><Wifi size={16}/><strong>Biblioteca Google Fonts</strong></div>
                  <label>Link da fonte no Google Fonts<input value={googleFontUrl} onChange={event => setGoogleFontUrl(event.target.value)} placeholder="https://fonts.google.com/specimen/Shantell+Sans"/></label>
                  <p className="settings-help">A IDE baixa os arquivos WOFF2 do Google Fonts e os guarda localmente neste computador para uso sem depender de uma conexão em cada inicialização.</p>
                  <div className="settings-actions"><button className="settings-secondary" disabled={googleFontBusy} onClick={() => void importGoogleFont()}><Plus size={14}/>{googleFontBusy ? "Baixando fonte..." : "Baixar e importar fonte"}</button></div>
                  {googleFontStatus && <div className="settings-help" role="status">{googleFontStatus}</div>}
                </div>
              </>}
              {settingsSection === "terminal" && <>
                <div className="settings-page-heading"><strong>Terminal integrado</strong><p>Escolha o shell e ajuste a apresentação do terminal.</p></div>
                <div className="settings-section">
                  <label>Shell padrão<select value={settings.shell} onChange={event => setSettings(current => ({ ...current, shell: event.target.value as "powershell" | "cmd" }))}><option value="powershell">PowerShell</option><option value="cmd">Prompt de Comando (CMD)</option></select></label>
                  <label>Tamanho da fonte: {settings.terminalFontSize}px<input type="range" min={10} max={18} value={settings.terminalFontSize} onChange={event => setSettings(current => ({ ...current, terminalFontSize: Number(event.target.value) }))}/></label>
                  <div className="settings-help">O terminal inicia na pasta do projeto aberto. Os comandos são executados no shell selecionado.</div>
                </div>
              </>}
              {settingsSection === "memory" && <>
                <div className="settings-page-heading"><strong>Memória persistente do agente</strong><p>O KardecAgent guarda preferências explicitamente informadas, decisões e fatos úteis do projeto. Você pode revisar e apagar qualquer registro.</p></div>
                <div className="settings-section">
                  <div className="diagnostic-row"><span>Registros disponíveis</span><strong>{memoryItems.length}</strong></div>
                  <p className="settings-help">Conhecimento do projeto: .kardecagent/memory.json. Preferências gerais: .kardecagent/memory.json na pasta do seu perfil. O histórico recente das conversas é mantido separadamente por projeto. Você pode revisar e esquecer cada registro; credenciais e segredos não são memorizados.</p>
                  <div className="settings-actions"><button className="settings-secondary" disabled={memoryLoading || runtimeBusy || runtimeStatus !== "online"} onClick={() => void loadMemory()}>{memoryLoading ? "Carregando..." : "Atualizar memória"}</button></div>
                  {memoryError && <div className="ollama-test-result error"><AlertCircle size={15}/><p>{memoryError}</p></div>}
                  {memoryItems.length === 0 && !memoryLoading && memoryLoaded && <div className="settings-help">Nenhum registro de memória encontrado. Requisitos e decisões só aparecem aqui quando forem salvos explicitamente.</div>}
                  {memoryItems.map(item => <article className="memory-record" key={item.id}>
                    <div className="diagnostic-row"><span>{item.scope === "project" ? "Este projeto" : "Preferência geral"} · {item.category}</span><button className="settings-secondary" disabled={memoryLoading || runtimeBusy} onClick={() => void forgetMemory(item.id)}>Esquecer</button></div>
                    <p>{item.content}</p>
                  </article>)}
                </div>
              </>}
              {settingsSection === "editor" && <div className="settings-section">
                <label className="settings-toggle"><input type="checkbox" checked={settings.autoSave} onChange={event => setSettings(current => ({ ...current, autoSave: event.target.checked }))}/> Salvar arquivos automaticamente após 1 segundo sem digitar</label>
              </div>}
              {settingsSection === "workspace" && <div className="settings-section">
                <div className="settings-section-title"><strong>Suas preferências</strong></div>
                <div className="settings-actions">
                  <button type="button" className="settings-secondary" onClick={() => void copyActivityText(JSON.stringify(settings, null, 2))}>Copiar como JSON</button>
                  <button type="button" className="settings-secondary" onClick={() => { if (window.confirm("Restaurar todas as configurações para o padrão?")) setSettings(DEFAULT_SETTINGS); }}>Restaurar padrões</button>
                </div>
              </div>}
              {settingsSection === "workspace" && <>
                <div className="settings-page-heading"><strong>Workspace e segurança</strong><p>Defina como o Studio confirma ações que alteram o histórico e organiza seu ambiente.</p></div>
                <div className="settings-section">
                  <div className="settings-section-title"><Save size={16}/><strong>Backup das configurações</strong></div>
                  <p className="settings-help">Exporte suas preferências para transferi-las entre instalações ou recuperar sua configuração. O arquivo inclui endereço e nomes de modelos, mas não contém tokens ou credenciais de conectores.</p>
                  <div className="settings-transfer-actions">
                    <button onClick={exportStudioSettings}><Save size={14}/> Exportar configurações</button>
                    <button onClick={() => settingsImportInput.current?.click()}><FolderOpen size={14}/> Importar arquivo</button>
                    <input ref={settingsImportInput} type="file" accept="application/json,.json" hidden onChange={event => { const file = event.currentTarget.files?.[0]; if (file) void importStudioSettings(file); event.currentTarget.value = ""; }}/>
                  </div>
                  {settingsTransferNotice && <div className="settings-transfer-notice" role="status">{settingsTransferNotice}</div>}
                </div>
                <div className="settings-section">
                  <div className="settings-section-title"><ShieldCheck size={16}/><strong>Confirmações</strong></div>
                  <label className="settings-toggle"><input type="checkbox" checked={settings.confirmBeforeTaskRemoval} onChange={event => setSettings(current => ({...current, confirmBeforeTaskRemoval: event.target.checked}))}/> Confirmar antes de remover tarefas do histórico</label>
                  <p className="settings-help">Quando ativada, o Studio pede confirmação antes de remover uma tarefa concluída ou falha do histórico. Isso não apaga arquivos do projeto.</p>
                  <label className="settings-toggle"><input type="checkbox" checked={settings.showWorkspaceOverview} onChange={event => setSettings(current => ({...current, showWorkspaceOverview: event.target.checked}))}/> Mostrar painel de visão geral ao abrir um workspace</label>
                  <p className="settings-help">Desative para abrir diretamente a área de trabalho sem o dashboard contextual da página inicial.</p>
                </div>
                <div className="settings-section">
                  <div className="settings-section-title"><Folder size={16}/><strong>Workspace atual</strong></div>
                  <div className="diagnostic-row"><span>Projeto ativo</span><strong>{projectRoot || "Nenhum projeto aberto"}</strong></div>
                  <div className="diagnostic-row"><span>Arquivos listados</span><strong>{projectEntries.length}</strong></div>
                  <div className="diagnostic-row"><span>Abas abertas</span><strong>{openTabs.length}</strong></div>
                  <p className="settings-help">As permissões dos conectores são temporárias por sessão e precisam ser concedidas explicitamente. Ações externas continuam sujeitas às aprovações do Core.</p>
                </div>
              </>}
              {settingsSection === "diagnostics" && <>
                <div className="settings-page-heading"><strong>Diagnóstico do sistema</strong><p>Informações do processo Python e da comunicação com o Core.</p></div>
                <div className="settings-section">
                  <div className="diagnostic-row"><span>Estado</span><strong>{coreDiagnostics?.running ? "Em execução" : "Desconectado"}</strong></div>
                  <div className="diagnostic-row"><span>PID</span><strong>{coreDiagnostics?.pid ?? "—"}</strong></div>
                  <div className="diagnostic-row"><span>Modo de inicialização</span><strong>{coreDiagnostics?.launch_mode === "bundled" ? "Core integrado ao Studio" : coreDiagnostics?.launch_mode === "python" ? "Python externo" : "Não iniciado"}</strong></div>
                  <div className="diagnostic-row"><span>Executável</span><strong>{coreDiagnostics?.python_executable || settings.pythonPath || "Core ainda não iniciado"}</strong></div>
                  <div className="diagnostic-row"><span>Workspace</span><strong>{coreDiagnostics?.project_root || projectRoot || "Nenhum"}</strong></div>
                  <div className="diagnostic-row"><span>Último código de saída</span><strong>{coreDiagnostics?.last_exit_code ?? "Sem encerramento registrado"}</strong></div>
                  {coreDiagnosticsError && <div className="ollama-test-result error"><AlertCircle size={15}/><p>{coreDiagnosticsError}</p></div>}
                  {runtimeError && <div className="ollama-test-result error"><AlertCircle size={15}/><p>{runtimeError}</p></div>}
                  {runtimeEvents.some(item => item.type === "runtime.log") && <div className="diagnostic-logs"><strong>Últimos registros do Core</strong>{runtimeEvents.filter(item => item.type === "runtime.log").slice(-8).map(item => <pre key={item.id}>{item.message}</pre>)}</div>}
                  <div className="settings-actions"><button className="settings-secondary" onClick={() => void refreshCoreDiagnostics()}>Atualizar diagnóstico</button><button className="settings-secondary" onClick={() => void copyActivityText(redact(JSON.stringify({ core: coreDiagnostics, runtimeError, coreDiagnosticsError, model: settings.model, agent: agentEnvironment(settings) }, null, 2)) + "\n\n" + buildErrorReport(runtimeEvents, { project: projectRoot, model: settings.model }))}>Copiar diagnóstico</button><button className="settings-primary" disabled={!projectRoot || runtimeBusy} onClick={() => void restartCore()}>Reiniciar Core</button></div>
                </div>
              </>}
            </div>
          </div>
          <footer className="settings-footer"><span>As preferências são salvas localmente neste computador.</span><button className="settings-primary" onClick={() => {
            if (settings.modelRoutingEnabled && !settings.fastModel.trim()) {
              setSettingsSection("core");
              setOllamaTest({ ok: false, message: "Informe um modelo rápido instalado ou desative o roteamento adaptativo." });
              return;
            }
            const previous = { ...DEFAULT_SETTINGS, ...JSON.parse(localStorage.getItem("kardecagent.studio.settings") || "{}") };
            const connectionChanged = previous.ollamaUrl !== settings.ollamaUrl || previous.model !== settings.model || previous.fastModel !== settings.fastModel || previous.modelRoutingEnabled !== settings.modelRoutingEnabled || previous.cognitiveBrainEnabled !== settings.cognitiveBrainEnabled || previous.cognitiveBrainModel !== settings.cognitiveBrainModel || previous.timeout !== settings.timeout || previous.pythonPath !== settings.pythonPath;
            const startupChanged = previous.autoStartCore !== settings.autoStartCore
              || JSON.stringify(agentEnvironment(previous)) !== JSON.stringify(agentEnvironment(settings));
            localStorage.setItem("kardecagent.studio.settings", JSON.stringify(settings));
            setOllamaTest(null);
            setSettingsOpen(false);
            if (projectRoot && !runtimeBusy && (connectionChanged || startupChanged)) {
              if (settings.autoStartCore) void restartCore();
              else void (async () => { try { await invoke("stop_runtime"); setRuntimeStatus("offline"); await refreshCoreDiagnostics(); } catch (error) { setRuntimeError(String(error)); } })();
            }
          }}><CheckCircle2 size={14}/> Salvar preferências</button></footer>
        </section>
      </div>}
      {fileSearchOpen && <div className="workspace-search-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) setFileSearchOpen(false); }}>
        <section className="workspace-search-dialog" role="dialog" aria-modal="true" aria-label="Buscar nos arquivos">
          <div className="workspace-search-input-row">
            <Search size={17}/>
            <input
              autoFocus
              value={fileSearchQuery}
              placeholder="Buscar texto ou nome de arquivo no projeto..."
              onChange={event => { setFileSearchQuery(event.target.value); setFileSearchResults([]); setFileSearchError(null); }}
              onKeyDown={event => { if (event.key === "Enter") void searchWorkspaceFiles(); }}
            />
            <button onClick={() => void searchWorkspaceFiles()} disabled={!fileSearchQuery.trim() || fileSearchLoading}>{fileSearchLoading ? "Buscando..." : "Buscar"}</button>
            <button className="workspace-search-close" onClick={() => setFileSearchOpen(false)} title="Fechar (Esc)"><X size={16}/></button>
          </div>
          {fileSearchError && <div className="workspace-search-error">{fileSearchError}</div>}
          <div className="workspace-search-results">
            {fileSearchResults.map((result, index) => <button className="workspace-search-result" key={result.path + ":" + result.line + ":" + index} onClick={() => {
              void openEntry({ name: result.name.split("/").pop() || result.name, path: result.path, is_dir: false });
              setFileSearchOpen(false);
            }}>
              <span className="workspace-search-result-heading"><FileCode2 size={14}/><strong>{result.name}</strong><small>{result.line > 0 ? ":" + result.line : "nome"}</small></span>
              <span className="workspace-search-result-preview">{result.preview || " "}</span>
            </button>)}
            {!fileSearchLoading && fileSearchQuery.trim() && !fileSearchError && fileSearchResults.length === 0 && <div className="workspace-search-empty">Nenhum resultado encontrado.</div>}
            {!fileSearchQuery.trim() && <div className="workspace-search-empty">Digite um termo para pesquisar no conteúdo e nos nomes dos arquivos.</div>}
            {fileSearchResults.length === 100 && <div className="workspace-search-limit">Exibindo os primeiros 100 resultados.</div>}
          </div>
          <div className="workspace-search-footer">Pesquisa local · ignora dependências, builds e arquivos binários · Esc para fechar</div>
        </section>
      </div>}
      {restoreNotice && <div className="restore-notice" role="status">
        <span>{restoreNotice}</span>
        {restoreUndo && <button onClick={undoFileRestore} disabled={restoreBusyPath !== null}>Desfazer restauração</button>}
        <button aria-label="Fechar aviso" onClick={() => setRestoreNotice(null)}><X size={14}/></button>
      </div>}
      {restorePreview && <div className="restore-modal-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) cancelFileRestorePreview(); }}>
        <section className="restore-modal" role="dialog" aria-modal="true" aria-labelledby="restore-modal-title">
          <header><div><strong id="restore-modal-title">Prévia de restauração</strong><span>{restorePreview.path}</span></div><button onClick={cancelFileRestorePreview} aria-label="Fechar"><X size={17}/></button></header>
          {restorePreview.conflict
            ? <div className="restore-conflict"><AlertCircle size={17}/><div><strong>Conflito detectado</strong><p>O arquivo foi alterado depois do evento registrado. A restauração está bloqueada para proteger suas alterações recentes.</p><small>Hash atual: {restorePreview.actual_current_sha256 || "arquivo inexistente"}</small></div></div>
            : <div className="restore-ready"><ShieldCheck size={17}/><span>O arquivo ainda corresponde à versão registrada. A restauração pode ser aplicada após sua confirmação.</span></div>}
          <div className="restore-preview-meta"><span>Atual: {restorePreview.current_exists ? "existe" : "não existe"}</span><span>Após restaurar: {restorePreview.restore_exists ? "arquivo original" : "remover arquivo criado"}</span></div>
          {restorePreview.diff_available && restorePreview.diff !== null
            ? <><pre className="restore-preview-diff">{restorePreview.diff.split("\n").map((line, index) => <span className={line.startsWith("+++") || line.startsWith("---") ? "diff-header" : line.startsWith("+") ? "diff-line-added" : line.startsWith("-") ? "diff-line-removed" : line.startsWith("@@") ? "diff-hunk" : ""} key={index}>{line || " "}{ "\n" }</span>)}</pre>{restorePreview.diff_truncated && <small className="restore-preview-binary">Prévia limitada a 30.000 caracteres; a restauração continua protegida pela verificação SHA-256.</small>}</>
            : <p className="restore-preview-binary">Diff textual indisponível (arquivo binário). Os bytes ainda serão validados por SHA-256.</p>}
          <footer><button className="restore-cancel" onClick={cancelFileRestorePreview}>Cancelar</button><button className="restore-confirm" onClick={confirmFileRestore} disabled={!restorePreview.can_restore || restorePreview.conflict || restoreBusyPath !== null}>{restoreBusyPath ? "Aplicando..." : "Confirmar restauração"}</button></footer>
        </section>
      </div>}
      <footer className="statusbar"><div><GitBranch size={12}/> feat/kardecagent-studio <span>·</span><CheckCircle2 size={12}/> {projectRoot ? "Projeto aberto" : "Workspace local"}</div><div><span className="status-indicator"/> Studio <span>·</span> {runtimeStatus === "online" ? "Runtime conectado" : runtimeStatus === "connecting" ? "Conectando runtime" : "Runtime offline"}</div></footer>
    </main>
  );
}

export default App;
