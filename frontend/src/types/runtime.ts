/**
 * Runtime event contract shared by the Studio UI and the Python core.
 * Keep payloads small and append-only; UI updates should be driven by events,
 * not by frequent polling. This is a transport contract, not a runtime client.
 */

export type RuntimeStatus = "queued" | "running" | "waiting_approval" | "succeeded" | "failed" | "cancelled";

export interface RuntimeAgent {
  id: string;
  name: string;
  role: string;
  status: RuntimeStatus;
  current_task_id?: string;
}

export interface RuntimeTask {
  id: string;
  parent_id?: string;
  title: string;
  status: RuntimeStatus;
  progress?: number;
  agent_id?: string;
  depends_on: string[];
  resource_paths?: string[];
}

export interface RuntimeEventBase {
  event_id: string;
  execution_id: string;
  schema_version: 1;
  task_id: string;
  timestamp: string;
  agent_id?: string;
}

export type RuntimeEvent =
  | (RuntimeEventBase & { type: "core.event"; payload: { event_type: string; message: string; data: Record<string, unknown>; sequence: number; iteration: number } })
  | (RuntimeEventBase & { type: "task.created"; payload: { title: string; status?: RuntimeStatus; parent_id?: string } })
  | (RuntimeEventBase & { type: "task.status_changed"; payload: { status: RuntimeStatus; reason?: string } })
  | (RuntimeEventBase & { type: "task.progress"; payload: { progress: number; message?: string } })
  | (RuntimeEventBase & { type: "agent.assigned"; payload: { agent_id: string } })
  | (RuntimeEventBase & { type: "agent.output"; payload: { channel: "stdout" | "stderr" | "summary"; content: string } })
  | (RuntimeEventBase & { type: "approval.requested"; payload: { approval_id: string; kind: "plan" | "high_risk" | "model_switch" | "specialist_dispatch"; summary: string; risk: "low" | "medium" | "high" } })
  | (RuntimeEventBase & { type: "resource.changed"; payload: { path: string; operation: "created" | "modified" | "deleted" } })
  | (RuntimeEventBase & { type: "task.completed"; payload: { result_summary?: string } })
  | (RuntimeEventBase & { type: "task.failed"; payload: { message: string; recoverable: boolean } });

export interface RuntimeCommandBase {
  command_id: string;
  schema_version: 1;
}

export type RuntimeCommand =
  | (RuntimeCommandBase & { type: "chat.message"; payload: { message: string; project_root: string; history?: Array<{ role: "user" | "assistant"; content: string }> } })
  | (RuntimeCommandBase & { type: "task.submit"; payload: { instruction: string; project_root: string } })
  | (RuntimeCommandBase & { type: "task.resume"; payload: { task_id: string; project_root: string; specialist_reassignment?: { subtask_id: string; role: string; approved: true } } })
  | (RuntimeCommandBase & { type: "approval.respond"; payload: { approval_id: string; decision: "approve" | "reject" } });

export interface FileRestorePreviewCommand extends RuntimeCommandBase {
  type: "files.restore.preview";
  payload: { project_root: string; change: Record<string, unknown> };
}

export interface FileRestoreApplyCommand extends RuntimeCommandBase {
  type: "files.restore.apply";
  payload: { project_root: string; preview_id: string; approved: true };
}

export interface FileRestoreUndoCommand extends RuntimeCommandBase {
  type: "files.restore.undo";
  payload: { project_root: string; undo_id: string; approved: true };
}

export interface FileRestorePreviewResponse {
  available: boolean;
  preview_id?: string;
  path?: string;
  can_restore?: boolean;
  conflict?: boolean;
  diff_available?: boolean;
  diff_truncated?: boolean;
  diff?: string | null;
  message?: string;
}

export interface RuntimeCommandAccepted {
  command_id: string;
  accepted: boolean;
  reason?: string;
}

export interface RuntimeSnapshot {
  schema_version: 1;
  generated_at: string;
  agents: RuntimeAgent[];
  tasks: RuntimeTask[];
}

/**
 * Event consumers should ignore already-seen event_id values and tolerate
 * out-of-order delivery by comparing timestamp plus event_id.
 * Unknown event types/versions must be ignored safely by the UI.
 */

export interface RuntimeSubtask {
  id: string;
  title: string;
  objective: string;
  status: "pending" | "running" | "completed" | "failed" | "blocked";
  dependencies: string[];
  scope: string[];
  plan_steps: number[];
  result?: string | null;
  iterations: number;
  current_step?: number;
}

export interface RuntimeLimits {
  max_concurrent_tasks: number;
  max_subtasks: number;
  max_concurrent_subtasks: number;
  max_llm_iterations: number;
  max_command_output_chars: number;
  max_project_snapshot_files: number;
  max_llm_timeout_seconds: number;
  max_command_timeout_seconds: number;
  max_instruction_chars: number;
  max_event_bytes: number;
  execution_mode: "sequential" | "bounded_parallel";
}

export interface RuntimeBoardSnapshot {
  subtasks: RuntimeSubtask[];
  completed: boolean;
}

export interface RuntimePlanStep {
  step: number;
  title: string;
  status: "pending" | "running" | "interrupted" | "failed" | "completed";
  evidence?: string;
  updated_at?: string;
}
