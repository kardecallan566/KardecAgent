from __future__ import annotations

import base64
from dataclasses import replace
import difflib
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Callable

from .task_context import focused_target
from ..llm.client import LLMResponse
from .micro_agents import is_small_model, plan_files
from .. import insights
from . import smoke
from .task_context import project_conventions
from .. import checkpoints
from ..cancellation import raise_if_cancelled
from ..tools import github
from ..tools.git import GitResult
from ..tools.mcp import call_app_tool, configured_apps, list_app_tools
from .test_gate import failed_checks_only, needs_test
from ..config import Settings
from ..harness import load_registry
from ..harness.registry import compose_system_prompt
from ..project import detect_project, discover_command, project_inventory, scan_project, validate_project
from ..project.post_edit_validation import validate_changed_files
from ..llm.file_context_optimizer import FileContextOptimizer
from ..llm.task_routing import evaluate_task_model_route
from ..project.impact_analysis import analyze_project_impact
from ..project.planning_impact import analyze_plan_impact
from ..project.language_validators import discover_language_commands
from ..project.dependencies import discover_audit_command, summarize_audit
from ..project.test_results import format_for_model, parse_test_result
from ..tools import (
    ProjectFilesystem, apply_unified_patch, git_diff, git_has_uncommitted_changes, search_code,
    git_is_repo, git_log, git_status, git_changed_paths, git_changed_fingerprints, run_command, search_text, search_web,
    fetch_web_page,
    WorkspaceSnapshot, git_has_rename_or_copy, rollback_file_changes, verify_recorded_changes,
    git_branch_list, git_remote_list, git_fetch, git_pull, git_push, git_create_branch,
    git_checkout, git_commit, git_merge, gh_create_pr, gh_pr_status, gh_merge_pr,
)
from ..tools.web_search import search_github_repositories
from .qa import ProjectQAEngine
from .plan import ExecutionPlan, PlanError, PlanTracker, parse_plan
from .step_semantics import classify_steps, evaluate_step_evidence
from .security import assess_security, security_requirements_for
from .security_review import (
    SecurityReviewError, parse_security_review, security_review_instructions,
)
from .independent_review import (
    IndependentReviewError, independent_review_instructions, parse_independent_review,
)
from .state import TaskState, TaskStatus
from .role_context import build_shared_task_context, build_role_handoff
from .telemetry import extract_model_usage, process_metrics
from .tools_schema import GIT_MUTATING_TOOLS, ToolCallError, parse_tool_call, tool_definitions, tool_instructions, compact_tool_instructions
from .verification import evaluate_completion_evidence, summarize_check_results
from .quality_intelligence import assess_validation_quality
from .investigation_guard import find_reusable_investigation_result
from .tool_failure_guard import count_unrecovered_tool_failures
from .tool_failure_policy import assess_tool_failure

CHECK_KINDS = ("test", "typecheck", "lint", "build", "validate")
SMALL_MODEL_TOOLS = frozenset({
    "list_files", "read_file", "search_files", "search_code", "write_file",
    "append_file", "replace_in_file", "apply_patch", "create_directory",
    "run_command", "run_checks", "complete_step", "request_plan_change", "finish",
})
_GIT_REQUEST = re.compile(
    r"\b(git\w*|reposit\w*|repo|github|commit\w*|comit\w*|push|pull|merge|mescl\w*|branch\w*|ramo|pr|pull request|checkout)\b",
    re.IGNORECASE,
)
_WEB_REQUEST = re.compile(
    r"\b(pesquis\w*|busqu\w*|buscar|internet|web|online|documenta[cç][aã]o|docs?|search|research|latest|vers[aã]o mais recente)\b",
    re.IGNORECASE,
)
DB_TOOLS = frozenset({"db_schema", "db_query"})
_DB_REQUEST = re.compile(r"\b(banco|database|sql\w*|tabelas?|consulta\w*|query)\b", re.IGNORECASE)
WEB_TOOLS = frozenset({"search_web", "fetch_web_page", "search_github_repositories"})
GIT_READ_TOOLS = frozenset({"github_status", "git_status", "git_diff", "git_log", "git_branches", "git_remotes", "git_pr_status"})


def small_model_tools(request: str) -> frozenset[str]:
    """Core tools, plus Git and web only when the request calls for them."""
    names = SMALL_MODEL_TOOLS
    if _GIT_REQUEST.search(request):
        names = names | GIT_READ_TOOLS | GIT_MUTATING_TOOLS
    if _DB_REQUEST.search(request):
        names = names | DB_TOOLS
    if _WEB_REQUEST.search(request):
        names = names | WEB_TOOLS
    return names


_NEW_FILE_TASK = re.compile(
    r"\b(?:nov[oa]s?\s+(?:arquivo|script)s?|(?:arquivo|script)s?\s+nov[oa]s?|new\s+file)\b", re.IGNORECASE)
_DOCUMENT_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ".html", ".css", ".yml", ".yaml", ".csv"}
RISK_RANK = {"normal": 0, "low_risk": 1, "sensitive": 2, "high_risk": 3}

class AgentExecutor:
    """Executes an already-approved plan with one reusable LLM instance."""

    def __init__(self, llm, settings: Settings) -> None:
        self.llm = llm
        self.settings = settings

    @staticmethod
    def _action_signature(action) -> str:
        payload = {"tool": action.tool, "arguments": action.arguments}
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @classmethod
    def _is_repeated_side_effect(cls, state: TaskState, action) -> bool:
        """Block an identical append/command when no successful workspace mutation intervened."""
        if action.tool not in {
            "write_file", "create_directory", "append_file",
            "replace_in_file", "apply_patch", "run_command",
        } | GIT_MUTATING_TOOLS:
            return False
        signature = cls._action_signature(action)
        workspace_mutations = {
            "write_file", "create_directory", "append_file",
            "replace_in_file", "apply_patch", "run_command",
        } | GIT_MUTATING_TOOLS
        for event in reversed(state.events):
            if event.event_type != "tool_result":
                continue
            previous_tool = event.data.get("tool")
            if previous_tool not in workspace_mutations:
                continue
            if (
                previous_tool == action.tool
                and event.data.get("action_signature") == signature
            ):
                return True
            # A successful intervening mutation gives the agent new workspace
            # state and a legitimate reason to rerun the same command/action.
            return False
        return False

    @staticmethod
    def _reconcile_verified_simple_append(root: Path, task: str, plan: ExecutionPlan, state: TaskState) -> bool:
        """Finish a one-file literal append when the write is proven but the next model turn failed."""
        if len(plan.steps) > 2 or not isinstance(task, str):
            return False
        # Reconcile only an explicit one-line source expression, not arbitrary
        # multi-file or multi-step work.
        patterns = (
            r"(?<![\w.])[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\s*"
            r"\((?:[^()\r\n]|\([^()\r\n]*\))*\)",
            r"(?<![\w.])[A-Za-z_]\w*\s*=\s*[^,\s]+",
        )
        candidates = list(dict.fromkeys(
            match.group(0).strip()
            for pattern in patterns
            for match in re.finditer(pattern, task)
        ))
        if len(candidates) != 1:
            return False
        expected_line = candidates[0]
        mutation_tools = {
            "write_file", "append_file", "replace_in_file", "apply_patch",
            "create_directory", "run_command",
        } | GIT_MUTATING_TOOLS
        mutation_events = [
            event for event in state.events
            if event.event_type == "tool_result"
            and event.data.get("tool") in mutation_tools
        ]
        if len(mutation_events) != 1:
            return False
        event = mutation_events[0]
        if event.data.get("tool") not in {"append_file", "write_file"}:
            return False
        path = event.data.get("path")
        if not isinstance(path, str) or not path or Path(path).name not in task:
            return False
        planned = (plan.impact_analysis or {}).get("planned_paths")
        if not isinstance(planned, list) or len(planned) != 1 or path not in planned:
            return False
        try:
            result = json.loads(str(event.data.get("result", "")))
        except (TypeError, ValueError):
            return False
        if not isinstance(result, dict) or result.get("ok") is not True:
            return False
        # Older persisted task journals predate the readback flag. A missing
        # flag is acceptable only because this routine independently rereads
        # the file and rechecks the exact recorded fingerprint below.
        if result.get("readback_verified") is False:
            return False
        fingerprint = result.get("fingerprint")
        expected_sha = fingerprint.get("sha256") if isinstance(fingerprint, dict) else None
        if not isinstance(expected_sha, str) or not expected_sha:
            return False
        try:
            filesystem = ProjectFilesystem(root)
            current_fingerprint = filesystem.file_fingerprint(path)
            content = filesystem.read_file(path)
        except (OSError, ValueError, UnicodeError):
            return False
        if current_fingerprint.get("sha256") != expected_sha:
            return False
        if expected_line not in [line.strip() for line in content.splitlines()]:
            return False
        state.record(
            "delivery_reconciled",
            "A simple file mutation was already read back and verified; the unavailable follow-up model turn did not invalidate the delivered change.",
            path=path,
            tool=event.data.get("tool"),
            readback_verified=True,
            sha256=expected_sha,
            model_followup_failed=True,
        )
        if state.status is TaskStatus.RUNNING:
            state.transition(TaskStatus.VERIFYING, reason="Reconciling a verified single-file delivery after model unavailability.")
        verification = {
            "verified": True,
            "summary": {"total": 1, "available": 1, "passed": 1, "failed": 0, "unavailable": 0, "verified": True},
            "checks": [{
                "kind": "file_readback", "available": True, "passed": True,
                "status": "passed", "path": path,
                "summary": "The requested literal line is present in the reread file and its SHA-256 matches the successful write result.",
            }],
            "reconciled_after_model_failure": True,
        }
        state.record("verification", "Single-file delivery verified from filesystem read-back evidence.", verification=verification)
        if state.status is TaskStatus.VERIFYING:
            state.transition(TaskStatus.VERIFIED, reason="The requested single-file mutation is verified.")
        state.record(
            "completed",
            "The requested file change was applied and verified; a subsequent model response was not needed to confirm delivery.",
            verification=verification,
            changed_paths=[path],
            readback_paths=[path],
            model_inference_used=True,
            model_followup_failed=True,
        )
        if state.status is TaskStatus.VERIFIED:
            state.transition(TaskStatus.COMPLETED, reason="The single-file delivery is complete and independently verified.")
        return state.status is TaskStatus.COMPLETED

    def _scope_allows(self, root: Path, raw_path: str, scope: tuple[str, ...] | None) -> bool:
        if not scope:
            return True
        path = Path(raw_path)
        if path.is_absolute() or ".." in path.parts:
            return False
        candidate = (root / path).resolve()
        try:
            rel = candidate.relative_to(root).as_posix()
        except ValueError:
            return False
        for allowed in scope:
            base = Path(allowed)
            if base == Path("."):
                return True
            allowed_abs = (root / base).resolve()
            try:
                rel_allowed = allowed_abs.relative_to(root).as_posix()
            except ValueError:
                continue
            if rel == rel_allowed or rel.startswith(rel_allowed.rstrip("/") + "/"):
                return True
        return False

    def _check_scope(self, root: Path, paths: list[str], scope: tuple[str, ...] | None) -> None:
        for path in paths:
            if not self._scope_allows(root, path, scope):
                raise ValueError(f"subtask scope violation: {path}")

    @staticmethod
    def _missing_file_advice(root: Path, task: str, action) -> str | None:
        """Small models keep reading a file they were asked to create."""
        name = str(action.arguments.get("path", ""))
        if (action.tool != "read_file" or not name or (root / name).exists()
                or Path(name).name.lower() not in task.lower()):
            return None
        return (f"FILE DOES NOT EXIST YET: {name}. Do not read it again. Your next action must be "
                f"write_file with path {name!r} and the complete content.")

    @staticmethod
    def _relative_path(root: Path, action):
        """An absolute path inside the project is the same file, written the long way."""
        raw = action.arguments.get("path")
        if isinstance(raw, str) and Path(raw).is_absolute():
            target, base = Path(raw).resolve(), root.resolve()
            if base in target.parents:
                return replace(action, arguments={**action.arguments, "path": target.relative_to(base).as_posix()})
        return action

    @staticmethod
    def _is_whole_task(task: str, plan, action) -> bool:
        """True when writing this one file is all the request asked for."""
        target = focused_target(plan.summary)
        files = [target] if target else plan_files(plan)
        path = str(action.arguments.get("path", "")).replace("\\", "/")
        generated = bool(target) or len(plan.steps) <= 2
        return bool(generated and len(files) == 1 and files[0].rsplit("/", 1)[-1] == path.rsplit("/", 1)[-1]
                    and not _GIT_REQUEST.search(task))

    def _syntax_errors(self, root: Path, action) -> list[dict]:
        """Parse the files an edit just touched, without executing project code."""
        if action.tool == "apply_patch":
            paths = self._patch_paths(action.arguments.get("patch", ""))
        else:
            paths = [action.arguments.get("path")]
        report = validate_changed_files(root, [path for path in paths if path])
        return [item for item in report["files"] if item.get("status") == "failed"][:5]

    def _run_check(self, root: Path, kind: str) -> dict:
        if kind == "security":
            result = scan_project(root)
            return {"kind": kind, "available": True, **result.as_dict()}
        if kind == "dependency_audit":
            discovered = discover_audit_command(root)
            if not discovered:
                return {"kind": kind, "available": False}
            ecosystem, command = discovered
            result = run_command(root, command, timeout=self.settings.command_timeout_seconds,
                                 max_output_chars=self.settings.max_command_output_chars)
            audit = summarize_audit(ecosystem, result.stdout, result.stderr,
                                    result.returncode, result.timed_out)
            return {"kind": kind, "available": audit.available, "ecosystem": ecosystem,
                    "command": command, "passed": audit.passed, "summary": audit.summary,
                    "output": audit.raw_output}
        if kind == "validate":
            profile = detect_project(root)
            if profile.kind != "static-html":
                return {"kind": kind, "available": False, "project_kind": profile.kind}
            result = validate_project(root, profile.kind)
            return {"kind": kind, "available": True, "project_kind": profile.kind,
                    **result.as_dict()}
        command = discover_command(root, kind)
        if not command:
            return {"kind": kind, "available": False}
        result = run_command(root, command, timeout=self.settings.command_timeout_seconds,
                                 max_output_chars=self.settings.max_command_output_chars)
        parsed = parse_test_result(kind, result.stdout, result.stderr,
                                   result.returncode, result.timed_out)
        return {"kind": kind, "available": parsed.available, "command": command,
                **format_for_model(parsed)}

    def _run_language_checks(self, root: Path) -> list[dict]:
        """Run only installed, statically discovered language validators."""
        checks = []
        for item in discover_language_commands(root):
            kind = item["kind"]
            command = item["command"]
            working_directory = item.get("working_directory", "")
            command_root = (root / working_directory).resolve() if working_directory else root
            try:
                command_root.relative_to(root.resolve())
            except ValueError:
                continue
            result = run_command(
                command_root, command,
                timeout=self.settings.command_timeout_seconds,
                max_output_chars=self.settings.max_command_output_chars,
            )
            parsed = parse_test_result(
                kind, result.stdout, result.stderr, result.returncode, result.timed_out
            )
            checks.append({
                **format_for_model(parsed),
                "kind": f"{item['language']}_{kind}",
                "language": item["language"],
                "command": command,
                "working_directory": working_directory or ".",
            })
        return checks

    def verify(self, root: Path, *, security_required: bool = False, changed_paths: list[str] | None = None) -> dict:
        checks = [self._run_check(root, kind) for kind in CHECK_KINDS]
        if security_required:
            checks += [self._run_check(root, "security"),
                       self._run_check(root, "dependency_audit")]
        checks.extend(self._run_language_checks(root))
        summary = summarize_check_results(checks)
        result = {
            "verified": summary["verified"],
            "summary": {key: value for key, value in summary.items() if key != "checks"},
            "checks": summary["checks"],
            "git": None,
        }
        if changed_paths:
            post_edit = validate_changed_files(root, changed_paths)
            result["post_edit_validation"] = post_edit
            failed = post_edit["summary"]["failed"]
            available = post_edit["available"]
            result["checks"].append({
                "kind": "post_edit_syntax",
                "available": available,
                "passed": failed == 0 if available else None,
                "status": "failed" if failed else "passed" if available else "skipped",
                "summary": (
                    f"{post_edit['summary']['passed']} passed; "
                    f"{failed} failed; {post_edit['summary']['skipped']} skipped"
                ),
                "files": post_edit["files"],
            })
            if available:
                result["summary"]["total"] += 1
                result["summary"]["available"] += 1
                if failed:
                    result["summary"]["failed"] += 1
                    result["summary"]["verified"] = False
                    result["verified"] = False
                else:
                    result["summary"]["passed"] += 1
                    # The summary was computed before this check existed: a project
                    # with no test command must still be verifiable by it.
                    ok = result["summary"]["failed"] == 0
                    result["summary"]["verified"] = result["verified"] = ok

        # Text and markup have nothing to compile or test. Failing them for that
        # made every documentation task end as "failed".
        summary = result["summary"]
        written = [root / path for path in (changed_paths or [])]
        if (not summary["available"] and not summary["failed"] and written
                and all(path.suffix.lower() in _DOCUMENT_SUFFIXES and path.is_file()
                        and path.stat().st_size for path in written)):
            result["checks"].append({
                "kind": "document", "available": True, "passed": True, "status": "passed",
                "summary": "Arquivo de texto gravado; não há teste aplicável. Revise o conteúdo."})
            for key in ("total", "available", "passed"):
                summary[key] += 1
            summary["verified"] = result["verified"] = True

        profile = detect_project(root)
        if profile.kind in {"web", "static-html"}:
            project_qa = ProjectQAEngine(root).run_static()
            result["project_qa"] = project_qa
            if project_qa.get("available"):
                qa_passed = bool(project_qa.get("passed", False))
                result["checks"].append({
                    "kind": "project_qa",
                    "available": True,
                    "passed": qa_passed,
                    "status": "passed" if qa_passed else "failed",
                    "summary": (
                        f"{project_qa.get('routes', {}).get('count', 0)} routes discovered; "
                        f"{len(project_qa.get('errors', []))} errors; "
                        f"{len(project_qa.get('warnings', []))} warnings"
                    ),
                })
                result["summary"]["total"] += 1
                result["summary"]["available"] += 1
                if qa_passed:
                    result["summary"]["passed"] += 1
                else:
                    result["summary"]["failed"] += 1
                    result["summary"]["verified"] = False
                    result["verified"] = False

        if git_is_repo(root):
            status, diff = git_status(root), git_diff(root)
            result["git"] = {
                "status": status.stdout, "status_returncode": status.returncode,
                "diff": diff.stdout, "diff_returncode": diff.returncode,
                "uncommitted_changes": git_has_uncommitted_changes(root),
            }
        return result

    def _independent_review(
        self, root: Path, task: str, plan: ExecutionPlan, state: TaskState,
        verification: dict, allowed_scope: tuple[str, ...] | None,
    ) -> dict:
        """Review approved requirements against fresh workspace and check evidence."""
        diff = git_diff(root).stdout if git_is_repo(root) else ""
        changed_files: dict[str, dict] = {}
        evidence_events = []
        for event in state.events:
            if event.event_type == "file_change":
                for item in event.data.get("files", event.data.get("changes", [])):
                    if isinstance(item, dict) and isinstance(item.get("path"), str):
                        changed_files[item["path"]] = {
                            key: item.get(key) for key in (
                                "path", "change_kind", "sha256_before", "sha256_after",
                                "added_lines", "removed_lines", "diff", "diff_truncated",
                            ) if key in item
                        }
            elif event.event_type == "integrity_change":
                for item in event.data.get("changes", []):
                    if isinstance(item, dict) and isinstance(item.get("path"), str):
                        changed_files.setdefault(item["path"], {
                            "path": item["path"],
                            "sha256_before": item.get("sha256_before"),
                            "sha256_after": item.get("sha256_after"),
                        })
            if event.event_type in {
                "plan_step_completed", "review_correction_plan_step_completed", "tool_result", "verification", "verification_failed"
            }:
                evidence_events.append({
                    "type": event.event_type,
                    "message": event.message[:500],
                    "iteration": event.iteration,
                })
        if not changed_files and not diff.strip():
            return {
                "status": "pass",
                "summary": "No workspace changes were made; implementation review was not applicable.",
                "findings": [],
                "review_mode": "no_workspace_changes",
            }
        shared_context = build_shared_task_context(
            task,
            root,
            plan,
            state,
            recipient_role="reviewer",
            approved_scope=allowed_scope,
        )
        payload = {
            "shared_task_context": shared_context.as_dict(),
            "task": task,
            "approved_plan": plan.as_dict(),
            "changed_files": list(changed_files.values()),
            "workspace_diff": diff[:40000],
            "workspace_diff_truncated": len(diff) > 40000,
            "validation_results": verification.get("checks", []),
            "verification_summary": verification.get("summary", {}),
            "completion_evidence_events": evidence_events[-80:],
            "approved_scope": list(allowed_scope) if allowed_scope is not None else None,
        }
        messages = [
            {"role": "system", "content": independent_review_instructions(),
             "kardecagent_task_type": "review"},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False, default=str)},
        ]
        for _ in range(2):
            try:
                response = self.llm.chat(messages)
            except Exception as exc:
                return {
                    "status": "findings",
                    "summary": "Independent reviewer was unavailable; completion is blocked.",
                    "findings": [{
                        "severity": "high",
                        "category": "review_unavailable",
                        "message": "The independent review call could not be completed.",
                        "evidence": type(exc).__name__ + ": " + str(exc)[:500],
                        "rationale": "A missing review result cannot authorize task completion.",
                        "recommendation": "Restore local model availability and resume the approved task.",
                        "path": None,
                        "line": None,
                    }],
                }
            try:
                review = parse_independent_review(response.content).as_dict()
                if allowed_scope is not None:
                    for finding in review["findings"]:
                        path = finding.get("path")
                        if path and not self._scope_allows(root, path, allowed_scope):
                            finding["severity"] = "high"
                            finding["category"] = "scope_boundary"
                            finding["message"] = "Review finding requires a path outside the approved scope."
                            finding["recommendation"] = (
                                "Do not modify this path. Request user approval for a plan/scope change."
                            )
                review["role_handoff"] = build_role_handoff(
                    shared_context,
                    from_role="reviewer",
                    outcome=review["status"],
                    output=review,
                ).as_dict()
                return review
            except IndependentReviewError as exc:
                messages += [
                    {"role": "assistant", "content": response.content},
                    {"role": "user", "content": "Invalid review contract: " + str(exc) +
                     ". Return a valid structured review JSON only."},
                ]
        strict_review = os.getenv("KARDECAGENT_STRICT_REVIEW", "0").strip() in {"1", "true", "yes"}
        if (not strict_review and verification.get("verified")
                and plan.security_level not in {"sensitive", "high_risk"}):
            return {
                "status": "pass",
                "summary": "The reviewer answer could not be parsed; checks passed, so review it yourself.",
                "findings": [],
                "review_mode": "unparsed_reviewer_output",
            }
        return {
            "status": "findings",
            "summary": "Independent review integrity failure; completion is blocked.",
            "findings": [{
                "severity": "high",
                "category": "review_integrity",
                "message": "The reviewer did not produce a valid structured result.",
                "evidence": "Two review responses failed schema validation.",
                "rationale": "An unvalidated review cannot authorize task completion.",
                "recommendation": "Retry the review in a later approved execution; do not claim completion.",
                "path": None,
                "line": None,
            }],
        }

    def _security_review(self, root: Path, task: str, plan: ExecutionPlan) -> dict:
        diff = git_diff(root).stdout if git_is_repo(root) else ""
        messages = [
            {"role": "system", "content": security_review_instructions(),
             "kardecagent_task_type": "security_review"},
            {"role": "user", "content": json.dumps({
                "task": task, "security_level": plan.security_level,
                "security_requirements": plan.security_requirements,
                "changed_files_diff": diff,
            }, ensure_ascii=False)},
        ]
        for _ in range(3):
            response = self.llm.chat(messages)
            try:
                return parse_security_review(response.content).as_dict()
            except SecurityReviewError as exc:
                messages += [{"role": "assistant", "content": response.content},
                             {"role": "user", "content": "Invalid review: " + str(exc) +
                              ". Return valid JSON only."}]
        return {"status": "findings", "summary": "Security review integrity failure.",
                "findings": [{"severity": "high", "category": "review_integrity",
                              "message": "Independent review was not validatable.",
                              "recommendation": "Repeat the review before completion."}]}

    def _workspace_snapshot(self, root: Path, scoped: bool) -> WorkspaceSnapshot | None:
        if not scoped:
            return None
        return WorkspaceSnapshot.for_git_repo(root) if git_is_repo(root) else WorkspaceSnapshot.for_project(root)

    def _record_integrity(self, state: TaskState, before: WorkspaceSnapshot,
                          after: WorkspaceSnapshot, changed: list[str],
                          *, tool: str, plan_step: int, subtask: bool, subtask_id: str | None = None) -> None:
        records = []
        for path in changed:
            before_item = before.files.get(path)
            after_item = after.files.get(path)
            records.append({
                "path": path,
                "exists_before": bool(before_item and before_item.exists),
                "exists_after": bool(after_item and after_item.exists),
                "sha256_before": before_item.digest if before_item else None,
                "sha256_after": after_item.digest if after_item else None,
                "before_data_b64": base64.b64encode(before_item.data).decode("ascii") if before_item and before_item.data is not None else None,
                "tool": tool,
                "plan_step": plan_step,
                "subtask": subtask,
                "subtask_id": subtask_id,
            })
        if records:
            state.record("integrity_change", "Workspace changes recorded with before/after SHA-256 fingerprints.",
                         changes=records, subtask_id=subtask_id)

            # Keep a reviewable, bounded diff alongside the integrity journal.
            # The full before-image remains in the integrity record for guarded rollback;
            # the UI receives only a capped textual diff and fingerprints.
            file_changes = []
            remaining_diff_chars = 30000
            for record in records:
                path = record["path"]
                before_item = before.files.get(path)
                after_item = after.files.get(path)
                before_bytes = before_item.data if before_item and before_item.data is not None else b""
                after_bytes = after_item.data if after_item and after_item.data is not None else b""
                diff_text = None
                diff_truncated = False
                before_available = before_item is None or not before_item.exists or before_item.data is not None
                after_available = after_item is None or not after_item.exists or after_item.data is not None
                if before_available and after_available:
                    before_text = before_bytes.decode("utf-8", errors="replace").splitlines(keepends=True)
                    after_text = after_bytes.decode("utf-8", errors="replace").splitlines(keepends=True)
                    rendered = "".join(difflib.unified_diff(
                        before_text, after_text,
                        fromfile=f"a/{path}" if record["exists_before"] else "/dev/null",
                        tofile=f"b/{path}" if record["exists_after"] else "/dev/null",
                    ))
                    if len(rendered) > remaining_diff_chars:
                        diff_text = rendered[:remaining_diff_chars]
                        diff_truncated = True
                    else:
                        diff_text = rendered
                    remaining_diff_chars = max(0, remaining_diff_chars - len(diff_text or ""))
                added = sum(1 for line in (diff_text or "").splitlines() if line.startswith("+") and not line.startswith("+++"))
                removed = sum(1 for line in (diff_text or "").splitlines() if line.startswith("-") and not line.startswith("---"))
                file_changes.append({
                    "path": path,
                    "operation": tool,
                    "status": "verified",
                    "change_kind": (
                        "created" if not record["exists_before"] and record["exists_after"]
                        else "deleted" if record["exists_before"] and not record["exists_after"]
                        else "modified"
                    ),
                    "sha256_before": record["sha256_before"],
                    "sha256_after": record["sha256_after"],
                    "added_lines": added,
                    "removed_lines": removed,
                    "diff": diff_text,
                    "diff_truncated": diff_truncated,
                    "diff_available": diff_text is not None,
                    "plan_step": plan_step,
                    "subtask_id": subtask_id,
                })
            state.record(
                "file_change",
                "File changes captured with bounded unified diffs and verification fingerprints.",
                files=file_changes,
                file_count=len(file_changes),
                diff_truncated=any(item["diff_truncated"] for item in file_changes),
                subtask_id=subtask_id,
            )

    @staticmethod
    def _latest_artifact_changes(state: TaskState, plan_step: int | None = None) -> list[dict]:
        latest = {}
        for event in state.events:
            if event.event_type != "integrity_change":
                continue
            for change in event.data.get("changes", []):
                if plan_step is not None and change.get("plan_step") != plan_step:
                    continue
                latest[change["path"]] = change
        return [latest[path] for path in sorted(latest)]

    def _verify_artifacts(
        self, root: Path, state: TaskState, plan_step: int | None = None
    ) -> dict:
        """Re-read every changed artifact from disk and compare its audited SHA-256."""
        changes = self._latest_artifact_changes(state, plan_step)
        return verify_recorded_changes(root, changes)

    @staticmethod
    def _expected_write_fingerprint(
        root: Path, state: TaskState | None, relative_path: str
    ) -> str | None:
        """Use the latest successful read as a write precondition when available."""
        fs = ProjectFilesystem(root)
        target = fs.safe_path(relative_path)
        current = fs.file_fingerprint(relative_path)["sha256"] if target.is_file() else None
        if state is None:
            return current
        saw_unfingerprinted_read = False
        for event in reversed(state.events):
            data = event.data or {}
            if data.get("path") != relative_path:
                continue
            if event.event_type == "file_read_fingerprint":
                fingerprint = data.get("sha256")
                if isinstance(fingerprint, str) and len(fingerprint) == 64:
                    return fingerprint
            if event.event_type != "tool_result":
                continue
            if data.get("tool") == "read_file":
                # Prefer a raw disk fingerprint; the model-facing result may be clipped.
                fingerprint = data.get("file_sha256")
                if isinstance(fingerprint, str) and len(fingerprint) == 64:
                    return fingerprint
                saw_unfingerprinted_read = True
                continue
            if data.get("tool") in {
                "write_file", "append_file", "replace_in_file", "apply_patch"
            }:
                return current
        # Old journals cannot prove which bytes were inspected. Never silently
        # replace an existing file based on transformed or missing read evidence.
        if saw_unfingerprinted_read and target.is_file():
            return None
        return current

    @staticmethod
    def _contains_git_mutation_command(command: str) -> bool:
        pattern = (
            r"\bgit(?:['\",\s]+)(?:-C\s+[^\s]+\s+)?"
            r"(?:add|commit|push|pull|fetch|checkout|switch|branch|merge|reset|rebase|cherry-pick|revert|tag|remote|worktree|update-ref|stash|clean|config|submodule|clone|restore|apply)\b"
            r"|\bgh(?:['\",\s]+)pr(?:['\",\s]+)(?:create|merge|close|edit|ready|review)\b"
        )
        return re.search(pattern, command) is not None

    @staticmethod
    def _is_forbidden_git_command(command: str) -> bool:
        patterns = (
            r"\bgit\s+(?:-C\s+[^\s]+\s+)?push\b[^\n]*(?:--force(?:-with-lease)?|\s-f(?:\s|$))",
            r"\bgit\s+(?:-C\s+[^\s]+\s+)?reset\s+--hard\b",
            r"\bgit\s+(?:-C\s+[^\s]+\s+)?clean\b[^\n]*(?:-[^\s]*[fd]|--force)",
            r"\bgit\s+(?:-C\s+[^\s]+\s+)?branch\s+-D\b",
            r"\bgit\s+(?:-C\s+[^\s]+\s+)?checkout\s+--(?:\s|$)",
            r"\bgit\s+(?:-C\s+[^\s]+\s+)?restore\b",
        )
        return any(re.search(pattern, command, re.IGNORECASE) for pattern in patterns)

    @staticmethod
    def _redact_git_command(command: str) -> str:
        command = re.sub(r"(?i)(token|password|secret|authorization)(\s*[=:]\s*)[^\s]+", r"\1\2[REDACTED]", command)
        return re.sub(r"(https?://)[^/@\s]+@", r"\1[REDACTED]@", command)

    @staticmethod
    def _is_dependency_install_command(command: str) -> bool:
        """Conservative detection for package-manager mutations; test/build commands remain allowed."""
        patterns = (
            r"\bpip(?:3)?\s+install\b",
            r"\bpython\s+-m\s+pip\s+install\b",
            r"\buv\s+(?:add|pip\s+install)\b",
            r"\bpoetry\s+add\b",
            r"\bpipenv\s+install\b",
            r"\b(?:npm|pnpm)\s+install\b",
            r"\byarn\s+(?:add|install)\b",
            r"\bcargo\s+add\b",
            r"\b(?:apt|apt-get|dnf|yum)\s+install\b",
        )
        return any(re.search(pattern, command, re.IGNORECASE) for pattern in patterns)

    @staticmethod
    def _plan_mutation_scope_violations(root: Path, action, plan: ExecutionPlan) -> list[str]:
        """Return file mutation targets not explicitly covered by the approved plan."""
        file_mutations = {"write_file", "append_file", "replace_in_file", "apply_patch", "create_directory"}
        if action.tool not in file_mutations:
            return []
        report = plan.impact_analysis or {}
        approved = report.get("planned_paths", [])
        if not isinstance(approved, list) or not approved:
            return [
                action.arguments.get("path", "<patch sem escopo explícito>")
                if action.tool != "apply_patch" else "<patch sem escopo explícito>"
            ]

        fs = ProjectFilesystem(root)
        approved_paths: set[str] = set()
        for raw in approved:
            if not isinstance(raw, str):
                continue
            try:
                approved_paths.add(fs.safe_path(raw).relative_to(fs.root).as_posix())
            except (OSError, ValueError):
                continue

        if action.tool == "apply_patch":
            try:
                raw_targets = AgentExecutor._patch_paths(action.arguments.get("patch", ""))
            except ValueError:
                return ["<patch sem caminhos válidos>"]
        else:
            raw_targets = [action.arguments.get("path", "")]

        violations: list[str] = []
        for raw in raw_targets:
            try:
                normalized = fs.safe_path(raw).relative_to(fs.root).as_posix()
            except (OSError, ValueError):
                violations.append(str(raw))
                continue
            is_approved_directory = (
                action.tool == "create_directory"
                and any(path.startswith(normalized.rstrip("/") + "/") for path in approved_paths)
            )
            if normalized not in approved_paths and not is_approved_directory and normalized not in violations:
                violations.append(normalized)
        return violations

    def _analyze_impact_for_action(self, root: Path, action) -> dict | None:
        """Collect pre-edit dependency evidence for explicit file mutations."""
        if action.tool not in {"write_file", "append_file", "replace_in_file", "apply_patch"}:
            return None
        try:
            if action.tool == "apply_patch":
                paths = self._patch_paths(action.arguments["patch"])
            else:
                paths = [action.arguments["path"]]
            if not paths:
                return None
            return analyze_project_impact(root, paths)
        except Exception as exc:
            # Impact analysis is advisory. A malformed/incomplete report must
            # never silently grant permissions or prevent an approved edit.
            return {
                "available": False,
                "complete": False,
                "read_only": True,
                "executed_project_code": False,
                "changed_files": [],
                "impacted_files": [],
                "summary": {"direct": 0, "transitive": 0, "total": 0, "diagnostics": 1},
                "diagnostics": [{
                    "reason": "analysis_failed",
                    "error_type": type(exc).__name__,
                }],
                "limitations": ["Impact analysis failed; the authorized mutation was not blocked."],
            }

    def _execute_tool(self, root: Path, action, scope: tuple[str, ...] | None, state: TaskState | None = None, subtask_id: str | None = None) -> str:
        raise_if_cancelled()
        args = action.arguments
        fs = ProjectFilesystem(root)
        mutating = action.tool in {"write_file", "create_directory", "append_file", "replace_in_file", "apply_patch", "run_command"}
        integrity_before = self._workspace_snapshot(root, True) if mutating else None
        if action.tool in {"write_file", "append_file", "replace_in_file"}:
            checkpoints.capture(root, [args.get("path")])
        elif action.tool == "apply_patch":
            checkpoints.capture(root, self._patch_paths(args.get("patch", "")))
        if action.tool == "list_files":
            return json.dumps(fs.list_files(args.get("limit", 500), args.get("path", ".")), ensure_ascii=False)
        if action.tool == "read_file":
            relative = fs.safe_path(args["path"]).relative_to(root).as_posix()
            content = fs.read_file(relative)
            if state is not None:
                try:
                    raw_fingerprint = fs.file_fingerprint(relative)["sha256"]
                except (OSError, ValueError):
                    raw_fingerprint = None
                if isinstance(raw_fingerprint, str):
                    state.record(
                        "file_read_fingerprint",
                        "Raw on-disk SHA-256 captured before optimizing file context for the model.",
                        path=relative,
                        sha256=raw_fingerprint,
                    )
            return FileContextOptimizer.read(
                relative,
                content,
                start_line=args.get("start_line"),
                end_line=args.get("end_line"),
                symbol=args.get("symbol"),
            )
        if action.tool == "open_file":
            relative = fs.safe_path(args["path"]).relative_to(root).as_posix()
            if state is not None:
                state.record("editor.open_file_requested", "Agent requested opening a project file in the Studio editor.", path=relative)
            return json.dumps({"ok": True, "path": relative, "requested": "open_in_editor"}, ensure_ascii=False)
        if action.tool == "search_files":
            return json.dumps(search_text(root, args["query"], args.get("max_results", 50)),
                              ensure_ascii=False)
        if action.tool == "search_code":
            return json.dumps(search_code(
                root,
                args["query"],
                max_results=args.get("max_results", 5),
                paths=args.get("paths"),
            ), ensure_ascii=False)
        if action.tool == "search_web":
            return json.dumps(search_web(args["query"], max_results=args.get("max_results", 5),
                allow_domains=self.settings.web_allow_domains, deny_domains=self.settings.web_deny_domains),
                ensure_ascii=False)
        if action.tool == "fetch_web_page":
            return json.dumps(fetch_web_page(args["url"], max_chars=args.get("max_chars", 30000),
                allow_domains=self.settings.web_allow_domains, deny_domains=self.settings.web_deny_domains),
                ensure_ascii=False)
        if action.tool == "search_github_repositories":
            return json.dumps(search_github_repositories(
                args["query"], limit=args.get("max_results", 8),
                allow_domains=self.settings.web_allow_domains, deny_domains=self.settings.web_deny_domains,
            ), ensure_ascii=False)
        if action.tool == "create_directory":
            self._check_scope(root, [args["path"]], scope)
            created = fs.create_directory(args["path"])
            return json.dumps({
                "ok": True, "path": args["path"], "kind": "directory",
                "created": created, "changed": created,
            }, ensure_ascii=False)
        if action.tool == "write_file":
            self._check_scope(root, [args["path"]], scope)
            target = fs.safe_path(args["path"])
            expected_sha256 = self._expected_write_fingerprint(
                root, state, args["path"]
            )
            fs.write_file(args["path"], args["content"], expected_sha256=expected_sha256)
            if fs.read_file(args["path"]) != args["content"]:
                raise IOError(f"write verification failed for {args['path']}")
            integrity_after = self._workspace_snapshot(root, True)
            if state is not None and integrity_before is not None and integrity_after is not None:
                self._record_integrity(state, integrity_before, integrity_after,
                                      sorted(integrity_before.changed_paths(integrity_after)),
                                      tool=action.tool, plan_step=action.plan_step, subtask=bool(scope), subtask_id=subtask_id)
            return json.dumps({"ok": True, "path": args["path"], "method": "full_file",
                                "readback_verified": True,
                                "fingerprint": fs.file_fingerprint(args["path"])}, ensure_ascii=False)
        if action.tool == "append_file":
            self._check_scope(root, [args["path"]], scope)
            expected_sha256 = self._expected_write_fingerprint(root, state, args["path"])
            fs.append_file(args["path"], args["content"], expected_sha256=expected_sha256)
            readback = fs.read_file(args["path"])
            if not readback.endswith(args["content"]):
                raise IOError(f"append verification failed for {args['path']}")
            integrity_after = self._workspace_snapshot(root, True)
            if state is not None and integrity_before is not None and integrity_after is not None:
                self._record_integrity(state, integrity_before, integrity_after,
                                      sorted(integrity_before.changed_paths(integrity_after)),
                                      tool=action.tool, plan_step=action.plan_step, subtask=bool(scope), subtask_id=subtask_id)
            return json.dumps({"ok": True, "path": args["path"], "method": "append",
                                "readback_verified": True,
                                "fingerprint": fs.file_fingerprint(args["path"])}, ensure_ascii=False)
        if action.tool == "replace_in_file":
            self._check_scope(root, [args["path"]], scope)
            expected_sha256 = self._expected_write_fingerprint(root, state, args["path"])
            count = fs.replace_in_file(
                args["path"], args["find"], args["replace"],
                args.get("replace_all", False), expected_sha256=expected_sha256,
            )
            if count == 0:
                raise ValueError(f"text to replace was not found in {args['path']}")
            integrity_after = self._workspace_snapshot(root, True)
            if state is not None and integrity_before is not None and integrity_after is not None:
                self._record_integrity(state, integrity_before, integrity_after,
                                      sorted(integrity_before.changed_paths(integrity_after)),
                                      tool=action.tool, plan_step=action.plan_step, subtask=bool(scope), subtask_id=subtask_id)
            return json.dumps({"ok": True, "path": args["path"],
                                "replacements": count if args.get("replace_all", False) else 1,
                                "fingerprint": fs.file_fingerprint(args["path"])}, ensure_ascii=False)
        if action.tool == "apply_patch":
            patch_paths = self._patch_paths(args["patch"])
            self._check_scope(root, patch_paths, scope)
            result = apply_unified_patch(root, args["patch"])
            if not result.applied:
                raise ValueError(result.error or "Patch was not applied.")
            integrity_after = self._workspace_snapshot(root, True)
            if state is not None and integrity_before is not None and integrity_after is not None:
                self._record_integrity(state, integrity_before, integrity_after,
                                      sorted(integrity_before.changed_paths(integrity_after)),
                                      tool=action.tool, plan_step=action.plan_step, subtask=bool(scope), subtask_id=subtask_id)
            return json.dumps({"ok": True, "changed_files": list(result.changed_files),
                                "method": "unified_patch"})
        if action.tool == "run_command":
            command = args["command"]
            if not self.settings.allow_dependency_installations and self._is_dependency_install_command(command):
                raise PermissionError(
                    "dependency installation blocked: explicit user authorization is required "
                    "(pip/npm/uv/poetry/cargo/system package managers)."
                )
            scoped = bool(scope)
            snapshot = self._workspace_snapshot(root, scoped)
            result = run_command(root, args["command"], timeout=self.settings.command_timeout_seconds,
                                 max_output_chars=self.settings.max_command_output_chars)
            if scoped:
                after_snapshot = WorkspaceSnapshot.for_git_repo(root) if git_is_repo(root) else WorkspaceSnapshot.for_project(root)
                changed = sorted(snapshot.changed_paths(after_snapshot) if snapshot else set())
                outside = sorted(
                    path for path in changed if not self._scope_allows(root, path, scope)
                )
                if outside:
                    if git_is_repo(root) and git_has_rename_or_copy(root):
                        raise RuntimeError(
                            "subtask scope violation: automatic remediation refused because "
                            "the working tree contains a rename/copy operation"
                        )
                    try:
                        restored = snapshot.restore(set(outside)) if snapshot else []
                    except Exception as exc:
                        raise RuntimeError(
                            "subtask scope violation: automatic remediation failed for "
                            + ", ".join(outside) + f": {exc}"
                        ) from exc
                    raise ValueError(
                        "subtask scope violation: "
                        + ", ".join(outside)
                        + "; safely remediated: "
                        + (", ".join(restored) if restored else "none")
                    )
                if state is not None and snapshot is not None:
                    self._record_integrity(state, snapshot, after_snapshot, changed,
                                          tool=action.tool, plan_step=action.plan_step, subtask=bool(scope),
                                          subtask_id=subtask_id)
                if changed:
                    return json.dumps({
                        **result.__dict__,
                        "scope_verified": True,
                        "changed_paths": changed,
                    }, ensure_ascii=False)
            return json.dumps(result.__dict__, ensure_ascii=False)
        if action.tool == "run_browser_qa":
            report = ProjectQAEngine(root).run_browser_smoke(
                args["base_url"], routes=args.get("routes")
            )
            return json.dumps(report, ensure_ascii=False)
        if action.tool == "run_checks":
            return json.dumps(self._run_check(root, args["kind"]), ensure_ascii=False)
        if action.tool == "git_status":
            return json.dumps(git_status(root).__dict__, ensure_ascii=False)
        if action.tool == "git_diff":
            return json.dumps(git_diff(root).__dict__, ensure_ascii=False)
        if action.tool == "git_log":
            return json.dumps(git_log(root, args.get("limit", 10)).__dict__, ensure_ascii=False)
        if action.tool == "git_branches":
            return json.dumps(git_branch_list(root).__dict__, ensure_ascii=False)
        if action.tool == "git_remotes":
            return json.dumps(git_remote_list(root).__dict__, ensure_ascii=False)
        if action.tool == "app_list":
            return json.dumps(list_app_tools(args.get("app")), ensure_ascii=False)
        if action.tool == "app_call":
            return json.dumps(call_app_tool(args["app"], args["tool"], args.get("arguments")), ensure_ascii=False)
        if action.tool == "db_schema":
            if not args.get("path"):
                return json.dumps({"databases": insights.list_databases(root)})
            return json.dumps(insights.schema(root, args["path"]), ensure_ascii=False)[:6000]
        if action.tool == "db_query":
            return json.dumps(insights.query(root, args["path"], args["sql"]), ensure_ascii=False, default=str)[:6000]
        if action.tool == "github_status":
            return json.dumps(github.status())
        if action.tool == "github_create_repo":
            return json.dumps(github.create_repository(
                root, args["name"], args.get("description", ""), args.get("private", True)), ensure_ascii=False)
        if action.tool == "github_comment":
            return json.dumps(github.comment(root, args["number"], args["body"]))
        if action.tool == "git_pr_status":
            return json.dumps(gh_pr_status(root).__dict__, ensure_ascii=False)
        git_operations = {
            "git_fetch": lambda: git_fetch(root, args.get("remote", "origin"), prune=args.get("prune", False)),
            "git_pull": lambda: git_pull(root, args.get("remote", "origin"), args.get("branch")),
            "git_push": lambda: git_push(root, args.get("remote", "origin"), args.get("branch"),
                                         set_upstream=args.get("set_upstream", False)),
            "git_create_branch": lambda: git_create_branch(root, args["branch"], args.get("base", "HEAD")),
            "git_checkout": lambda: git_checkout(root, args["branch"]),
            "git_commit": lambda: git_commit(root, args["message"], args["paths"]),
            "git_merge": lambda: git_merge(root, args["branch"]),
            "git_create_pr": lambda: (
                GitResult("github create pr", 0, json.dumps(github.create_pull_request(
                    root, args["title"], args.get("body", ""), args.get("base"), draft=args.get("draft", False))), "")
                if github.stored_token() else
                gh_create_pr(root, args["title"], args.get("body", ""), args.get("base", "main"),
                             draft=args.get("draft", False))),
            "git_merge_pr": lambda: gh_merge_pr(root, args["number"], args.get("method", "squash")),
        }
        if action.tool in git_operations:
            if scope:
                raise PermissionError("Git repository mutations are disabled inside scoped subtasks.")
            result = git_operations[action.tool]()
            return json.dumps(result.__dict__, ensure_ascii=False)
        raise ToolCallError("unsupported tool: " + action.tool)

    def rollback_operation(self, root: Path, state: TaskState, event_index: int) -> TaskState:
        """Rollback one audited integrity event with a conflict guard."""
        events = [event for event in state.events if event.event_type == "integrity_change"]
        if event_index < 0 or event_index >= len(events):
            raise ValueError("invalid integrity event index")
        event = events[event_index]
        changes = event.data.get("changes", [])
        rollback_file_changes(root, changes)
        state.record("integrity_rollback", "Audited operation rolled back safely.", event_index=event_index, changes=changes)
        return state

    @staticmethod
    def _patch_paths(patch: str) -> list[str]:
        paths = []
        for line in patch.splitlines():
            if line.startswith("--- ") or line.startswith("+++ "):
                raw = line[4:].split("\t", 1)[0]
                if raw.startswith(("a/", "b/")):
                    raw = raw[2:]
                if raw != "/dev/null" and raw not in paths:
                    paths.append(raw)
        if not paths:
            raise ValueError("patch contains no file paths")
        return paths

    @staticmethod
    def _bound_messages(messages: list[dict], state: TaskState, tracker: PlanTracker) -> list[dict]:
        """Compact old tool evidence and mark only plain conversational turns as optional."""
        max_messages = 26
        recent_messages = 18
        if len(messages) > max_messages:
            omitted_count = len(messages) - 2 - recent_messages
            evidence_lines = []
            for event in reversed(state.events):
                if event.event_type not in {"tool_result", "tool_error", "verification_failed", "plan_step_completed"}:
                    continue
                data = event.data or {}
                if event.event_type == "tool_result":
                    detail = str(data.get("result", ""))
                elif event.event_type == "tool_error":
                    detail = str(data.get("error", ""))
                elif event.event_type == "verification_failed":
                    detail = json.dumps(data.get("verification", {}), ensure_ascii=False)
                else:
                    detail = str(data.get("evidence", ""))
                detail = " ".join(detail.split())
                if len(detail) > 900:
                    detail = detail[:900] + "…"
                evidence_lines.append(f"- {event.event_type} ({data.get('tool', 'agent')}): {detail}")
                if len(evidence_lines) == 10:
                    break
            evidence_lines.reverse()
            summary = {
                "notice": "Earlier conversation turns were compacted to keep the working context bounded.",
                "omitted_message_count": omitted_count,
                "approved_plan_progress": tracker.as_dict(),
                "recent_evidence": evidence_lines,
                "instruction": "Continue the approved plan. Re-read project files when exact older contents are needed; do not assume omitted details.",
            }
            summary_text = json.dumps(summary, ensure_ascii=False)
            if len(summary_text) > 10000:
                summary_text = summary_text[:10000] + "…"
            bounded = [dict(message) for message in messages[:2]] + [
                {
                    "role": "user",
                    "content": summary_text,
                    "kardecagent_canonical": True,
                    "kardecagent_context_source": "execution_evidence",
                }
            ] + [dict(message) for message in messages[-recent_messages:]]
        else:
            bounded = [dict(message) for message in messages]

        latest_user = next(
            (index for index in range(len(bounded) - 1, -1, -1)
             if bounded[index].get("role") == "user"),
            None,
        )
        structured_keys = {
            "tool", "result", "plan_progress", "active_step", "verification",
            "error", "completion_criteria", "context_budget", "tool_result",
        }
        for index, message in enumerate(bounded):
            role = message.get("role")
            if (
                index < 2
                or index == latest_user
                or role not in {"assistant", "user"}
                or message.get("tool_calls")
                or message.get("kardecagent_canonical")
                or not isinstance(message.get("content"), str)
            ):
                continue
            try:
                structured = json.loads(message["content"])
            except (TypeError, ValueError):
                structured = None
            if isinstance(structured, dict) and structured_keys.intersection(structured):
                continue
            message["kardecagent_ephemeral"] = True
            message["kardecagent_context_source"] = "execution_history"
        return bounded

    def execute(
        self, root: Path, task: str, plan: ExecutionPlan, state: TaskState,
        *, context: dict | None = None, allowed_scope: tuple[str, ...] | None = None,
        max_iterations: int | None = None, allow_plan_changes: bool = True,
        approval_callback: Callable | None = None,
        high_risk_approval_callback: Callable | None = None,
        persistence_callback: Callable[[TaskState, ExecutionPlan], None] | None = None,
        resume_step: int = 1,
    ) -> TaskState:
        # Persisted plans created before explicit file-scope metadata are
        # re-evaluated from their approved text; missing/unsafe targets remain
        # fail-closed at the mutation boundary.
        if not isinstance(plan.impact_analysis, dict) or "planned_paths" not in plan.impact_analysis:
            try:
                plan = replace(plan, impact_analysis=analyze_plan_impact(root, plan))
            except Exception as exc:
                plan = replace(plan, impact_analysis={
                    "available": False,
                    "complete": False,
                    "planned_paths": [],
                    "proposed_files": [],
                    "impacted_files": [],
                    "diagnostics": [{"reason": type(exc).__name__}],
                    "approval_scope_expanded": False,
                })
            state.record(
                "plan_file_scope_initialized",
                "Explicit file mutation scope was derived from the approved plan before execution.",
                planned_paths=(plan.impact_analysis or {}).get("planned_paths", []),
            )
        tracker = PlanTracker.resume_from(plan, resume_step)

        def active_step_number() -> int | None:
            return None if tracker.completed else tracker.current_step

        def active_step_description() -> str | None:
            step = active_step_number()
            return plan.steps[step - 1] if step is not None and 1 <= step <= len(plan.steps) else None

        root = root.resolve()
        if state.status in {TaskStatus.PENDING, TaskStatus.RESUMING}:
            state.transition(TaskStatus.RUNNING, reason="Approved plan execution started or resumed.",
                             resume_step=resume_step)
        elif state.status is not TaskStatus.RUNNING:
            raise ValueError(f"cannot execute plan from task status {state.status.value}")
        profile = detect_project(root)
        semantic_steps = classify_steps(plan.steps)
        active_semantics = (
            semantic_steps[tracker.current_step - 1]
            if not tracker.completed and 1 <= tracker.current_step <= len(semantic_steps)
            else None
        )
        parent_context = context or {}
        project_files = parent_context.get("project_files")
        project_map = parent_context.get("project_map")
        if not isinstance(project_files, list) or not isinstance(project_map, dict):
            inventory = project_inventory(root, task=task, limit=120)
            project_files = inventory["files"]
            project_map = {key: value for key, value in inventory.items() if key != "files"}
        execution_context = {
            "task": task,
            "parent_context": parent_context,
            "project": {"kind": profile.kind, "language": profile.language,
                        "framework": profile.framework, "package_manager": profile.package_manager,
                        "commands": profile.commands},
            "project_files": project_files,
            "project_map": project_map,
            "approved_plan": plan.as_dict(),
            "security_level": plan.security_level,
            "security_requirements": plan.security_requirements,
            "scope": list(allowed_scope or ()),
            "plan_progress": tracker.as_dict(),
            "step_semantics": semantic_steps,
            "active_step": {
                "number": active_step_number(),
                "description": active_step_description(),
                "semantics": active_semantics,
            },
            "resume_step": resume_step,
            "instruction": "Resume from the specified active plan step. Do not redo completed steps unless verification requires it. " +
                           "The active_step is the ONLY step you may execute now. Every mutating action's plan_step MUST exactly equal active_step.number. " +
                           "Never jump to a future step. After gathering concrete evidence for the active step, call complete_step for that exact step number; wait for the executor to advance before acting on the next step. " +
                           "Do not use meaningless actions such as creating the project root directory. Complete each step with evidence. Never expand scope. " +
                           "Follow active_step.semantics.intent and expected_evidence: inspection requires observed facts from read/list/search; analysis requires a reasoned conclusion grounded in evidence; implementation requires changed artifacts and read-back; validation requires actual check results. " +
                           "Do not treat a successful read as implementation, a proposed command as validation, or a claim as evidence. " +
                           "Inspection and analysis steps may complete without workspace mutations when their evidence is sufficient.",
        }
        # Select prompt verbosity against every configured fallback, not only
        # the initially active model. A user-approved switch must not inherit
        # a verbose prompt that was sized for a larger model.
        configured_clients = getattr(self.llm, "clients", None)
        budget_clients = configured_clients if isinstance(configured_clients, list) else [self.llm]
        configured_working_limits: list[int] = []
        for configured_client in budget_clients:
            candidate = configured_client
            for _ in range(3):
                nested_clients = getattr(candidate, "clients", None)
                nested_index = getattr(candidate, "active_index", None)
                if (
                    isinstance(nested_clients, list)
                    and isinstance(nested_index, int)
                    and 0 <= nested_index < len(nested_clients)
                ):
                    candidate = nested_clients[nested_index]
                    continue
                break
            budget_manager = getattr(candidate, "context_budget_manager", None)
            if budget_manager is None:
                continue
            try:
                profile_getter = getattr(candidate, "get_model_capability_profile", None)
                model_profile = profile_getter() if callable(profile_getter) else None
                working_limit = (
                    budget_manager.budget_for_profile(model_profile).working_limit
                    if model_profile is not None
                    else budget_manager.small_model_working_limit
                )
            except Exception:
                # Unknown metadata uses the conservative small-model prompt.
                working_limit = budget_manager.small_model_working_limit
            if isinstance(working_limit, int):
                configured_working_limits.append(working_limit)
        small_model_budget = min(configured_working_limits) if configured_working_limits else None
        use_compact_prompt = isinstance(small_model_budget, int) and small_model_budget <= 16384
        skill_sections = list((context or {}).get("skill_prompt_sections", []))
        if use_compact_prompt:
            skill_sections = [
                section[:1200] if isinstance(section, str) else str(section)[:1200]
                for section in skill_sections[:2]
            ]
        execution_instructions = compact_tool_instructions() if use_compact_prompt else tool_instructions()
        conventions = project_conventions(root)
        if conventions:
            execution_context["project_conventions"] = conventions
        action_tools = tool_definitions()
        apps = sorted(configured_apps())
        if apps:
            execution_context["apps"] = {
                "configured": apps,
                "usage": "app_list with app shows its tools; app_call runs one after user approval.",
            }
        else:
            action_tools = [item for item in action_tools
                            if item["function"]["name"] not in {"app_list", "app_call"}]
        if use_compact_prompt:
            offered = small_model_tools(" ".join([task, *plan.steps]))
            if apps:
                offered = offered | {"app_list", "app_call"}
            action_tools = [item for item in action_tools if item["function"]["name"] in offered]
            # The same inventory is already at the top level; do not send it twice.
            execution_context["parent_context"] = {
                key: value for key, value in parent_context.items()
                if key not in {"project_files", "project_map", "project_symbols",
                               "available_skills", "workspace_access", "project"}
            }
        messages = [
            {"role": "system", "content": compose_system_prompt(
                "You are KardecAgent, a local software engineering agent in the implementation phase.",
                load_registry(root / ".kardecagent" / "harness.json"),
                phase=execution_instructions + "\n\n" + "\n\n".join(skill_sections),
            )},
            {"role": "user", "content": json.dumps(execution_context, ensure_ascii=False),
             "kardecagent_canonical": True},
        ]

        if messages and isinstance(messages[0], dict):
            messages[0]["kardecagent_task_type"] = "coding"
        route_decision = evaluate_task_model_route(
            self.llm, messages, tools=action_tools
        )
        state.record(
            "model_route_planned",
            "Task-aware model routing assessed tool protocol and execution context before the first action.",
            phase="execution",
            route=route_decision,
            active_plan_step=active_step_number(),
        )
        if route_decision.get("status") == "switch_approved":
            state.record(
                "model_switch_approved",
                "A task-compatible execution model was selected after explicit user approval.",
                phase="execution",
                **(route_decision.get("switch_request") or {}),
            )
        elif route_decision.get("status") == "approval_required_or_rejected":
            state.record(
                "model_switch_rejected",
                "The recommended execution model was not activated because approval was not granted.",
                phase="execution",
                **(route_decision.get("switch_request") or {}),
            )

        def mark_superseded_execution_feedback() -> None:
            """Make older tool/step feedback evictable; the task journal remains authoritative."""
            feedback = [
                message for message in messages
                if message.get("kardecagent_context_source") in {
                    "execution_tool_feedback", "execution_step_feedback"
                }
            ]
            for message in feedback[:-1]:
                message["kardecagent_ephemeral"] = True

        state.record("plan_progress", "Plan execution initialized.", progress=tracker.as_dict(),
                     resume_step=resume_step)
        state.record("execution_started", "Approved plan execution started.",
                     scope=list(allowed_scope or ()), subtask=bool(context))

        limit = max_iterations or self.settings.max_iterations
        last_invalid_signature = None
        repeated_invalid_count = 0
        no_progress_count = 0
        no_progress_limit = 3
        verification_failure_count = 0
        independent_review_attempts = sum(
            1 for event in state.events if event.event_type == "independent_review"
        )
        harness_finish = None
        strict_steps = os.getenv("KARDECAGENT_STRICT_STEPS", "0").strip().lower() in {"1", "true", "yes"}
        verification_repair_mode = False
        protocol_escalation_attempted = False

        def stop_stalled_execution(reason: str, *, tool: str | None = None,
                                   requested_step: int | None = None) -> TaskState:
            state.record("plan_execution_stalled",
                "Execution stopped because the model repeatedly failed to make progress on the active approved plan step.",
                reason=reason, tool=tool, active_step=active_step_number(),
                active_step_description=active_step_description(),
                requested_step=requested_step,
                consecutive_no_progress=no_progress_count, limit=no_progress_limit)
            state.transition(TaskStatus.FAILED,
                reason="Execution stalled on the active approved plan step; no further actions were run.",
                failure_source="plan_execution_stalled")
            if persistence_callback is not None:
                persistence_callback(state, plan)
            return state

        def request_model_escalation(reason: str, trigger: str) -> bool:
            nonlocal protocol_escalation_attempted
            if trigger == "invalid_tool_protocol":
                if protocol_escalation_attempted:
                    state.record(
                        "model_escalation_suppressed",
                        "A second model switch for the same tool-protocol failure was suppressed.",
                        trigger=trigger,
                        current_model=getattr(self.llm, "model", None),
                    )
                    return False
                protocol_escalation_attempted = True
            method = getattr(self.llm, "request_escalation", None)
            if not callable(method):
                return False
            approved, request = method(reason, trigger=trigger)
            if request is None:
                state.record("model_escalation_unavailable",
                             "No additional configured model is available for escalation.",
                             current_model=getattr(self.llm, "model", None), reason=reason)
                return False
            state.record(
                "model_switch_approved" if approved else "model_switch_rejected",
                "A stronger model was selected after user approval." if approved
                else "The requested model switch was rejected; the current model remains active.",
                from_model=request.current_model, to_model=request.target_model,
                reason=request.reason, trigger=request.trigger,
            )
            if approved:
                messages.append({"role": "user", "content": json.dumps({
                    "instruction": "The user approved switching to a stronger model. Continue the same approved task; preserve all prior evidence, respect the active plan step, and change strategy instead of repeating the failed action.",
                    "active_plan_step": active_step_number(),
                    "previous_blocker": reason,
                    "new_model": request.target_model,
                }, ensure_ascii=False)})
            return approved

        def register_no_progress(reason: str, *, tool: str | None = None,
                                 requested_step: int | None = None,
                                 allow_escalation: bool = True) -> bool:
            nonlocal no_progress_count
            no_progress_count += 1
            state.record("execution_no_progress",
                "The proposed action did not advance the approved plan.",
                reason=reason, tool=tool, active_step=active_step_number(),
                requested_step=requested_step,
                consecutive_no_progress=no_progress_count, limit=no_progress_limit)
            if allow_escalation and no_progress_count >= no_progress_limit and request_model_escalation(
                reason, "repeated_no_progress"
            ):
                no_progress_count = 0
                return False
            return no_progress_count >= no_progress_limit

        task_cpu_started = time.process_time()
        for iteration in range(1, limit + 1):
            state.iteration = iteration
            mark_superseded_execution_feedback()
            state.record("iteration_started", f"Starting iteration {iteration}.")
            if persistence_callback is not None:
                persistence_callback(state, plan)
            messages = self._bound_messages(messages, state, tracker)
            # Explicit task metadata drives context compilation; no prompt-text guessing.
            if messages and isinstance(messages[0], dict):
                messages[0]["kardecagent_task_type"] = "coding"
            model_started = time.monotonic()
            model_name = getattr(self.llm, "model", None)
            request_timeout = getattr(self.settings, "llm_timeout_seconds", None)
            state.record(
                "model_request_started",
                "Waiting for the model provider to return the next execution action.",
                iteration=iteration,
                plan_step=state.active_plan_step,
                model=model_name,
                timeout_seconds=request_timeout,
            )
            if persistence_callback is not None:
                persistence_callback(state, plan)
            try:
                native_chat = getattr(self.llm, 'chat_with_tools', None)
                if harness_finish:
                    response, harness_finish = harness_finish, None
                else:
                    response = native_chat(messages, action_tools) if callable(native_chat) else self.llm.chat(messages)
            except Exception as exc:
                duration = round(time.monotonic() - model_started, 3)
                error = f"{type(exc).__name__}: {exc}"
                failed_model = getattr(
                    exc, "kardecagent_model", getattr(self.llm, "model", model_name)
                )
                failed_provider = getattr(exc, "kardecagent_provider", None)
                if self._reconcile_verified_simple_append(root, task, plan, state):
                    state.record(
                        "model_request_failed_after_delivery",
                        "The follow-up model request failed after the requested file mutation had already been read back and verified.",
                        iteration=iteration,
                        plan_step=state.active_plan_step,
                        model=failed_model,
                        model_before_request=model_name,
                        active_model_after_failure=getattr(self.llm, "model", None),
                        provider=failed_provider,
                        duration_seconds=duration,
                        timeout_seconds=request_timeout,
                        error=error,
                    )
                    if persistence_callback is not None:
                        persistence_callback(state, plan)
                    return state
                state.record(
                    "model_request_failed",
                    "The model request failed before an execution action was returned.",
                    iteration=iteration,
                    plan_step=state.active_plan_step,
                    model=failed_model,
                    model_before_request=model_name,
                    active_model_after_failure=getattr(self.llm, "model", None),
                    provider=failed_provider,
                    duration_seconds=duration,
                    timeout_seconds=request_timeout,
                    error=error,
                    **process_metrics(task_cpu_started),
                )
                state.transition(
                    TaskStatus.FAILED,
                    reason="The model provider request failed; the task can be diagnosed and safely resumed.",
                    failure_source="model_provider",
                )
                if persistence_callback is not None:
                    persistence_callback(state, plan)
                return state
            duration = round(time.monotonic() - model_started, 3)
            raw_response = getattr(response, "raw", {}) or {}
            raw_response = raw_response if isinstance(raw_response, dict) else {}
            usage_metrics = extract_model_usage(raw_response)
            actual_model = raw_response.get("model")
            state.record(
                "model_response_received",
                "The model provider returned a response.",
                iteration=iteration,
                plan_step=state.active_plan_step,
                model=actual_model if isinstance(actual_model, str) and actual_model else model_name,
                duration_seconds=duration,
                response_chars=len(response.content),
                **usage_metrics,
                **process_metrics(task_cpu_started),
            )
            context_budget = raw_response.get("_kardecagent_context_budget")
            if isinstance(context_budget, dict):
                state.record(
                    "context_budget_measured",
                    "Context budget measured for the execution request.",
                    phase="execution",
                    iteration=iteration,
                    plan_step=state.active_plan_step,
                    **context_budget,
                )
            escalation = raw_response.get("_kardecagent_escalation")
            if isinstance(escalation, dict):
                state.record("model_escalated", "The model changed after explicit user approval.",
                             **escalation)
            state.record("model_response", response.content)
            try:
                action = parse_tool_call(
                    response.content,
                    expected_plan_step=active_step_number(),
                )
                if action.plan_step_inferred:
                    state.record(
                        "tool_plan_step_inferred",
                        "Bound an omitted or descriptive model plan_step to the active approved step.",
                        tool=action.tool,
                        plan_step=action.plan_step,
                        active_step_description=active_step_description(),
                        model=model_name,
                    )
                action = self._relative_path(root, action)
            except ToolCallError as exc:
                signature = (str(exc), response.content.strip())
                repeated_invalid_count = repeated_invalid_count + 1 if signature == last_invalid_signature else 1
                last_invalid_signature = signature
                state.record("model_error", str(exc), repeated_count=repeated_invalid_count)
                if repeated_invalid_count >= 2 and request_model_escalation(
                    "The model repeated an invalid tool-call format.", "invalid_tool_protocol"
                ):
                    repeated_invalid_count = 0
                    messages += [
                        {"role": "assistant", "content": response.content},
                        {"role": "user", "content": "A stronger model was approved. Continue with a valid supported tool call; do not repeat the invalid format."},
                    ]
                    continue
                if repeated_invalid_count >= 2:
                    state.record("model_protocol_stalled",
                                 "Execution stopped because the model repeated an invalid tool call.",
                                 error=str(exc), repeated_count=repeated_invalid_count)
                    state.transition(TaskStatus.FAILED,
                                     reason="The model repeated an invalid tool call; execution stopped safely.")
                    if persistence_callback is not None:
                        persistence_callback(state, plan)
                    return state
                messages += [{"role": "assistant", "content": response.content},
                             {"role": "user", "content": "Invalid tool call: " + str(exc) +
                              ". Do not repeat it. Use only supported tools and include plan_step for every mutating action. " +
                              tool_instructions()}]
                continue
            last_invalid_signature = None
            repeated_invalid_count = 0

            # The plan guides the model. A wrong step number is bookkeeping, not a
            # reason to reject the action: scope and approval checks still apply.
            if (not strict_steps and action.tool != "complete_step" and action.plan_step is not None
                    and not tracker.completed and action.plan_step != tracker.current_step):
                state.record("plan_step_rebound", "Action was assigned to the active plan step.",
                             tool=action.tool, requested_step=action.plan_step,
                             active_step=tracker.current_step)
                action = replace(action, plan_step=tracker.current_step)

            if action.tool == "request_plan_change":
                if not allow_plan_changes:
                    state.record("plan_change_blocked",
                                 "Subtask cannot change the approved parent plan.")
                    messages += [{"role": "assistant", "content": response.content},
                                 {"role": "user", "content":
                                  "Plan changes are forbidden inside a subtask. Stop and report the blocker."}]
                    continue
                try:
                    proposed = parse_plan(json.dumps(action.arguments["plan"], ensure_ascii=False))
                    proposed_impact = analyze_plan_impact(root, proposed)
                    proposed = replace(proposed, impact_analysis=proposed_impact or {
                        "available": False, "complete": False, "planned_paths": [],
                        "proposed_files": [], "impacted_files": [],
                        "diagnostics": [{"reason": "no_safe_plan_paths"}],
                        "approval_scope_expanded": False,
                    })
                    required = assess_security(task).level
                    if RISK_RANK[proposed.security_level] < RISK_RANK[required]:
                        raise PlanError("replacement plan security level cannot be lower than task-required level")
                    if required in {"sensitive", "high_risk"} and not proposed.security_requirements:
                        proposed = ExecutionPlan(proposed.summary, proposed.steps, proposed.validation,
                            proposed.risks, proposed.completion_criteria, required,
                            security_requirements_for(required))
                except PlanError as exc:
                    state.record("plan_change_error", str(exc))
                    messages += [{"role": "assistant", "content": response.content},
                                 {"role": "user", "content": "Invalid proposed plan: " + str(exc)}]
                    continue
                state.record("plan_change_proposed", "Model proposed a replacement execution plan.",
                             previous_plan=plan.as_dict(), proposed_plan=proposed.as_dict())
                if approval_callback is None or not approval_callback(proposed):
                    state.record("plan_change_approval", "Replacement plan rejected.", approved=False)
                    messages += [{"role": "assistant", "content": response.content},
                                 {"role": "user", "content":
                                  "Continue using the currently approved plan. Do not deviate."}]
                    continue
                state.record("plan_change_approval", "Replacement plan approved.", approved=True)
                if proposed.security_level == "high_risk":
                    if high_risk_approval_callback is None or not high_risk_approval_callback(proposed):
                        state.record("high_risk_plan_change_approval",
                                     "High-risk replacement plan rejected.", approved=False)
                        continue
                    state.record("high_risk_plan_change_approval",
                                 "High-risk replacement plan approved.", approved=True)
                plan, tracker = proposed, PlanTracker(proposed)
                state.record("plan_changed", "Approved replacement plan is now active.",
                             plan=plan.as_dict(), progress=tracker.as_dict())
                if persistence_callback is not None:
                    persistence_callback(state, plan)
                continue

            if action.tool in {"list_files", "read_file", "search_files", "search_code", "write_file", "create_directory", "append_file", "replace_in_file", "apply_patch", "run_command", "run_checks", "open_file", "complete_step"} | GIT_MUTATING_TOOLS:
                if (tracker.completed and not verification_repair_mode) or action.plan_step != tracker.current_step:
                    future_action_signature = self._action_signature(action)
                    repeated_future_action = any(
                        event.event_type == "plan_scope_violation"
                        and (event.data or {}).get("action_signature") == future_action_signature
                        for event in state.events
                    )
                    if repeated_future_action:
                        state.record(
                            "repeated_future_step_action_blocked",
                            "An identical action for a non-active plan step was blocked after its first rejection.",
                            tool=action.tool,
                            requested_step=action.plan_step,
                            active_step=active_step_number(),
                            action_signature=future_action_signature,
                        )
                        return stop_stalled_execution(
                            "The model repeated an action for a future plan step instead of completing the active step.",
                            tool=action.tool,
                            requested_step=action.plan_step,
                        )
                    state.record("plan_scope_violation", "Action rejected: outside active approved plan step.",
                                 tool=action.tool, requested_step=action.plan_step,
                                 active_step=active_step_number(),
                                 active_step_description=active_step_description(),
                                 action_signature=future_action_signature)
                    if register_no_progress("model attempted an action for a different plan step",
                                            tool=action.tool, requested_step=action.plan_step):
                        return stop_stalled_execution("The model repeatedly skipped the active plan step.",
                            tool=action.tool, requested_step=action.plan_step)
                    messages += [{"role": "assistant", "content": response.content},
                                 {"role": "user", "content": json.dumps({
                                     "error": "plan_scope_violation",
                                     "active_plan_step": active_step_number(),
                                     "active_plan_step_description": active_step_description(),
                                     "requested_plan_step": action.plan_step,
                                     "instruction": "STOP: the requested future step is not active. Do not execute it. Finish the active step first using evidence gathered for that step. If inspection is complete, call complete_step for the active step with concrete evidence; only then work on the next step.",
                                 }, ensure_ascii=False)}]
                    continue
                if action.plan_step not in tracker.started_steps:
                    tracker.start(action.plan_step)
                    state.record("plan_step_started", f"Started plan step {action.plan_step}.",
                                 step=action.plan_step,
                                 description=plan.steps[action.plan_step - 1])

            if action.tool == "run_command" and self._is_forbidden_git_command(action.arguments.get("command", "")):
                state.record("git_command_blocked",
                             "A destructive Git command is permanently blocked by the safety policy.",
                             tool=action.tool, reason="force push, hard reset, destructive clean, or forced branch deletion")
                messages += [{"role": "assistant", "content": response.content},
                             {"role": "user", "content":
                              "This destructive Git command is blocked and cannot be authorized through run_command. Use the dedicated safe Git tools or explain why the requested operation cannot be performed safely."}]
                continue

            git_command_requires_approval = (
                action.tool == "run_command"
                and self._contains_git_mutation_command(action.arguments.get("command", ""))
            )
            if action.tool in GIT_MUTATING_TOOLS | {"app_call"} or git_command_requires_approval:
                approval_details = {
                    key: action.arguments[key]
                    for key in ("name", "private", "body", "app", "tool", "arguments", "remote", "branch", "base", "number", "method", "title", "paths", "message", "draft", "set_upstream", "prune")
                    if key in action.arguments
                }
                if git_command_requires_approval:
                    approval_details["command"] = self._redact_git_command(action.arguments["command"])
                approval_summary = " · ".join(f"{key}={value}" for key, value in approval_details.items())
                approval_plan = ExecutionPlan(
                    summary=f"Autorização: {action.tool}" + (f" · {approval_summary}" if approval_summary else ""),
                    steps=[f"Executar {action.tool} após autorização explícita do usuário."],
                    validation=["Verificar o código de saída e o resultado retornado pelo Git."],
                    risks=["Esta operação altera referências, histórico local ou remoto do repositório."],
                    completion_criteria=["A operação Git autorizada foi executada e seu resultado foi verificado."],
                    security_level="high_risk",
                    security_requirements=[
                        "Aprovação explícita do usuário para esta operação Git específica.",
                        "Não executar push forçado nem sobrescrever alterações locais.",
                        "Registrar o resultado da operação no journal.",
                    ],
                )
                state.record("git_approval_requested",
                             "Git mutation is paused until explicit user approval.",
                             tool=action.tool, details=approval_details)
                if high_risk_approval_callback is None or not high_risk_approval_callback(approval_plan):
                    state.record("git_approval_denied", "Git operation was not authorized.",
                                 tool=action.tool)
                    messages += [{"role": "assistant", "content": response.content},
                                 {"role": "user", "content":
                                  "A operação Git foi recusada ou não recebeu autorização explícita. Não tente contornar a aprovação. Continue apenas com consultas ou explique o bloqueio."}]
                    continue
                state.record("git_approval_granted", "User explicitly authorized this Git operation.",
                             tool=action.tool, details=approval_details)

            if action.tool == "write_file" and _NEW_FILE_TASK.search(task):
                wanted = str(action.arguments.get("path", ""))
                if ((root / wanted).is_file() and Path(wanted).name.lower() not in task.lower()
                        and not any(event.event_type == "file_change" and wanted in str(event.data)
                                    for event in state.events)):
                    state.record("overwrite_blocked", "The request asks for a new file; an existing one was kept.",
                                 path=wanted)
                    messages += [{"role": "assistant", "content": response.content},
                                 {"role": "user", "content": json.dumps({
                                     "error": "file_already_exists", "path": wanted,
                                     "instruction": "The user asked for a NEW file. Choose a new descriptive file name.",
                                 })}]
                    continue

            if action.tool == "complete_step":
                step = action.arguments["step"]
                if tracker.completed or step != action.plan_step or step != tracker.current_step:
                    state.record("plan_scope_violation", "Step completion rejected.",
                                 requested_step=step, active_step=active_step_number())
                    messages += [{"role": "assistant", "content": response.content},
                                 {"role": "user", "content": json.dumps({
                                     "error": "wrong_plan_step", "active_plan_step": active_step_number(),
                                     "instruction": "Only the active step can be completed. Continue with it, or finish if the task is done.",
                                 })}]
                    continue
                semantic_evidence = evaluate_step_evidence(
                    step, plan.steps[step - 1], state.events, action.arguments["evidence"]
                )
                state.record(
                    "semantic_step_evidence",
                    "Semantic completion evidence was checked against the active step intent.",
                    plan_step=step,
                    **semantic_evidence,
                )
                if not semantic_evidence["valid"]:
                    state.record(
                        "semantic_step_completion_rejected",
                        "Step completion rejected because required evidence for its semantic intent is missing.",
                        plan_step=step,
                        intent=semantic_evidence["intent"],
                        reason=semantic_evidence["reason"],
                        observed_tools=semantic_evidence["observed_tools"],
                    )
                    messages += [
                        {"role": "assistant", "content": response.content},
                        {"role": "user", "content": json.dumps({
                            "error": "semantic_step_evidence_missing",
                            "step": step,
                            "intent": semantic_evidence["intent"],
                            "expected_evidence": semantic_evidence["expected_evidence"],
                            "reason": semantic_evidence["reason"],
                            "observed_tools": semantic_evidence["observed_tools"],
                            "instruction": "Do not claim this step is complete. Perform the required evidence-producing action for this step, then call complete_step again with a factual summary. Do not repeat successful inspections or checks; reuse their recorded results.",
                        }, ensure_ascii=False)},
                    ]
                    continue
                artifact_report = self._verify_artifacts(root, state, plan_step=step)
                state.record(
                    "artifact_verification",
                    "Changed files were independently checked against their recorded on-disk fingerprints.",
                    plan_step=step,
                    verification=artifact_report,
                )
                if not artifact_report["verified"]:
                    verification_repair_mode = True
                    state.record(
                        "artifact_verification_failed",
                        "Step completion rejected because one or more changed files no longer match the audited result.",
                        plan_step=step,
                        verification=artifact_report,
                    )
                    messages += [
                        {"role": "assistant", "content": response.content},
                        {"role": "user", "content": json.dumps({
                            "error": "artifact_verification_failed",
                            "verification": artifact_report,
                            "instruction": "Do not complete this step. Re-read the affected files, diagnose why the current disk state differs from the audited after-state, preserve unrelated user changes, repair only the intended files, then request completion again.",
                        }, ensure_ascii=False)},
                    ]
                    continue
                tracker.complete(step)
                verification_repair_mode = False
                no_progress_count = 0
                state.record("plan_step_completed", f"Completed plan step {step}.",
                             step=step, evidence=action.arguments["evidence"], progress=tracker.as_dict())
                if persistence_callback is not None:
                    persistence_callback(state, plan)
                messages += [
                    {"role": "assistant", "content": response.content,
                     "kardecagent_ephemeral": True,
                     "kardecagent_context_source": "execution_action"},
                    {"role": "user", "content": json.dumps({
                        "plan_progress": tracker.as_dict(),
                        "instruction": "Continue with the new active plan step.",
                    }), "kardecagent_context_source": "execution_step_feedback"},
                ]
                continue

            if action.tool == "finish":
                # The model insisted after one reminder, real changes exist and no
                # Git operation is owed: let the completion gates (evidence, checks,
                # review) judge the result instead of stalling on bookkeeping.
                if (not strict_steps and not tracker.completed
                        and any(event.message == "Finish rejected: plan has incomplete steps."
                                for event in state.events)
                        and any(event.event_type == "file_change" for event in state.events)
                        and not _GIT_REQUEST.search(" ".join(plan.steps[tracker.current_step - 1:]))):
                    closed = []
                    while not tracker.completed:
                        tracker.start(tracker.current_step)
                        closed.append(tracker.current_step)
                        tracker.complete(tracker.current_step)
                    verification_repair_mode = True
                    state.record("plan_steps_closed_by_finish", "Remaining steps were closed by finish.",
                                 steps=closed)
                if not tracker.completed:
                    state.record("plan_scope_violation", "Finish rejected: plan has incomplete steps.",
                                 progress=tracker.as_dict(), active_step=active_step_number(),
                                 active_step_description=active_step_description())
                    if register_no_progress("model attempted to finish before completing the active plan",
                                            tool="finish", requested_step=active_step_number()):
                        return stop_stalled_execution(
                            "The model repeatedly attempted to finish while approved steps remained incomplete.",
                            tool="finish", requested_step=active_step_number())
                    messages += [{"role": "assistant", "content": response.content},
                                 {"role": "user", "content": json.dumps({
                                     "error": "plan_incomplete",
                                     "plan_progress": tracker.as_dict(),
                                     "active_step": {
                                         "number": active_step_number(),
                                         "description": active_step_description(),
                                     },
                                     "instruction": "Do not finish yet. Execute and explicitly complete the active approved step, then continue in order.",
                                 }, ensure_ascii=False)}]
                    continue
                evidence_result = evaluate_completion_evidence(
                    plan.completion_criteria,
                    action.arguments.get("criteria_evidence", []),
                )
                # A small model may never format one item per criterion. After two
                # reminders, real changes are judged by checks and review instead.
                if (not evidence_result["valid"] and not strict_steps
                        and sum(event.event_type == "completion_criteria_failed" for event in state.events) >= 2
                        and any(event.event_type == "file_change" for event in state.events)):
                    state.record("completion_evidence_waived",
                                 "The model did not format the evidence; checks and review decide.",
                                 missing=evidence_result["missing"])
                    evidence_result = {"valid": True, "missing": [], "unexpected": [], "reason": "waived", "items": [
                        {"criterion": str(criterion), "evidence": "Não detalhada pelo modelo."}
                        for criterion in plan.completion_criteria]}
                if not evidence_result["valid"]:
                    state.record(
                        "completion_criteria_failed",
                        "Finish was rejected because completion evidence does not cover the approved criteria.",
                        missing=evidence_result["missing"],
                        unexpected=evidence_result["unexpected"],
                        reason=evidence_result["reason"],
                    )
                    messages += [
                        {"role": "assistant", "content": response.content},
                        {"role": "user", "content": json.dumps({
                            "completion_criteria": plan.completion_criteria,
                            "evidence_validation": evidence_result,
                            "instruction": "Provide exactly one concrete evidence item for every approved criterion. Prefer explicit criterion/evidence objects and do not repeat or omit criteria.",
                        }, ensure_ascii=False)},
                    ]
                    continue
                evidence = evidence_result["items"]
                artifact_report = self._verify_artifacts(root, state)
                state.record(
                    "artifact_verification",
                    "All task artifacts were independently re-read and checked before final completion.",
                    verification=artifact_report,
                )
                if not artifact_report["verified"]:
                    verification_repair_mode = True
                    state.record(
                        "artifact_verification_failed",
                        "Finish rejected because one or more changed files no longer match their latest audited state.",
                        verification=artifact_report,
                    )
                    messages += [
                        {"role": "assistant", "content": response.content},
                        {"role": "user", "content": json.dumps({
                            "error": "artifact_verification_failed",
                            "verification": artifact_report,
                            "instruction": "Do not finish. Re-inspect each affected artifact, diagnose external or later changes, preserve user modifications, and restore the intended result only when safe. Then retry final verification.",
                        }, ensure_ascii=False)},
                    ]
                    continue
                if isinstance(context, dict) and isinstance(context.get("subtask"), dict):
                    state.transition(
                        TaskStatus.VERIFYING,
                        reason="Subtask completion accepted; project-wide checks are deferred until integration.",
                    )
                    deferred = {
                        "verified": True,
                        "deferred_to_parent": True,
                        "reason": "Independent subtasks share a workspace; global checks run after all required subtasks finish.",
                    }
                    state.record(
                        "verification_deferred",
                        "Project-wide verification deferred until the parent plan integrates all subtasks.",
                        verification=deferred,
                    )
                    state.transition(
                        TaskStatus.VERIFIED,
                        reason="Subtask evidence accepted; parent verification remains required.",
                    )
                    state.record(
                        "completed",
                        "Subtask completed with evidence; parent verification is still required.",
                        reason=action.arguments["reason"],
                        criteria_evidence=evidence,
                        verification=deferred,
                    )
                    state.transition(
                        TaskStatus.COMPLETED,
                        reason="Subtask completed; parent plan owns final project verification.",
                    )
                    return state

                security_required = plan.security_level in {"sensitive", "high_risk"}
                state.transition(TaskStatus.VERIFYING, reason="Completion verification started.")
                latest_changed: dict[str, str] = {}
                for event in state.events:
                    if event.event_type != "file_change":
                        continue
                    for item in event.data.get("files", event.data.get("changes", [])):
                        if isinstance(item, dict) and isinstance(item.get("path"), str):
                            latest_changed[item["path"]] = item.get("change_kind", "modified")
                changed_paths = sorted(
                    path for path, kind in latest_changed.items()
                    if kind != "deleted"
                )
                # Asked once only, so a project that cannot be tested never deadlocks.
                if needs_test(task, changed_paths, profile.commands,
                              (plan.impact_analysis or {}).get("planned_paths", [])) and not any(
                    event.event_type == "tests_required" for event in state.events
                ):
                    verification_repair_mode = True
                    state.record("tests_required", "Finish rejected once: changed behavior has no test.",
                                 changed_paths=changed_paths)
                    state.transition(TaskStatus.RUNNING, reason="A test for the change was requested.")
                    messages += [{"role": "assistant", "content": response.content},
                                 {"role": "user", "content": json.dumps({
                                     "error": "tests_required",
                                     "changed_paths": changed_paths,
                                     "test_command": profile.commands.get("test"),
                                     "instruction": "Add or update a test that exercises the new behavior, run it, then finish. "
                                                    "If the test file is outside the approved scope, use request_plan_change. "
                                                    "If a test is truly impossible, finish again and say why in reason.",
                                 }, ensure_ascii=False)}]
                    continue
                verification = self.verify(
                    root, security_required=security_required,
                    changed_paths=changed_paths,
                )
                # Without a test command, running the script is the only proof it works.
                targets = (smoke.smoke_targets(root, changed_paths)
                           if verification["verified"] and smoke.enabled() and high_risk_approval_callback
                           and not profile.commands.get("test") else [])
                if targets and high_risk_approval_callback(ExecutionPlan(
                        summary="Autorização: executar para testar · " + ", ".join(targets),
                        steps=["Executar o arquivo alterado uma vez, com entrada simulada."],
                        validation=["Ler o erro, se houver."],
                        risks=["O código gerado pelo modelo será executado neste computador."],
                        completion_criteria=["O programa roda sem erro."],
                        security_level="high_risk",
                        security_requirements=["Aprovação explícita para executar o código."])):
                    for check in filter(None, (smoke.run_script(root, name) for name in targets)):
                        verification["checks"].append(check)
                        if not check["passed"]:
                            verification["verified"] = verification["summary"]["verified"] = False
                verification["quality_intelligence"] = assess_validation_quality(
                    state.events, verification
                )
                state.record("verification", "Completion verification executed.", verification=verification)
                if not verification["verified"]:
                    verification_repair_mode = True
                    state.record("verification_failed", "Completion verification failed.", verification=verification)
                    state.transition(TaskStatus.RUNNING, reason="Completion verification failed; continuing execution.")
                    messages += [{"role": "assistant", "content": response.content},
                                 {"role": "user", "content": json.dumps({
                                     "verification": failed_checks_only(verification),
                                     "instruction": "Diagnose the failed checks, fix the implementation, and retest before finishing.",
                                 }, ensure_ascii=False)}]
                    verification_failure_count += 1
                    if verification_failure_count >= 2 and request_model_escalation(
                        "The same task has failed independent verification more than once.",
                        "verification_failure",
                    ):
                        verification_failure_count = 0
                    continue
                independent_review_attempts += 1
                independent_review = self._independent_review(
                    root, task, plan, state, verification, allowed_scope
                )
                state.record(
                    "independent_review",
                    "Independent implementation review completed.",
                    review=independent_review,
                    attempt=independent_review_attempts,
                    reviewer_model=getattr(self.llm, "model", None),
                )
                if independent_review.get("status") != "pass":
                    verification_repair_mode = True
                    state.record(
                        "independent_review_findings",
                        "Independent review found issues that must be addressed within the approved scope.",
                        review=independent_review,
                        attempt=independent_review_attempts,
                    )
                    if independent_review_attempts >= 2:
                        state.transition(
                            TaskStatus.FAILED,
                            reason="Independent review findings remained after the bounded correction cycle.",
                            failure_source="independent_review_unresolved",
                        )
                        if persistence_callback is not None:
                            persistence_callback(state, plan)
                        return state
                    state.transition(
                        TaskStatus.RUNNING,
                        reason="Independent review found actionable issues; returning bounded feedback to implementation.",
                    )
                    messages += [
                        {"role": "assistant", "content": response.content},
                        {"role": "user", "content": json.dumps({
                            "independent_review": independent_review,
                            "instruction": (
                                "Address only actionable findings that fit the approved plan and scope. "
                                "Do not expand scope or change permissions. Use the cited evidence, make the "
                                "smallest correction, then rerun relevant checks and request completion again. "
                                "If a finding requires scope expansion, stop and ask the user for approval."
                            ),
                        }, ensure_ascii=False)},
                    ]
                    continue
                if security_required:
                    review = self._security_review(root, task, plan)
                    state.record("security_review", "Independent security review completed.", review=review)
                    if review.get("status") != "pass":
                        verification_repair_mode = True
                        state.record("verification_failed", "Security review reported findings.", review=review)
                        state.transition(TaskStatus.RUNNING, reason="Security review found issues; continuing execution.")
                        messages += [{"role": "assistant", "content": response.content},
                                     {"role": "user", "content": json.dumps({
                                         "security_review": review,
                                         "instruction": "Address security findings before finishing.",
                                     }, ensure_ascii=False)}]
                        verification_failure_count += 1
                        if verification_failure_count >= 2 and request_model_escalation(
                            "The implementation repeatedly failed the independent security review.",
                            "verification_failure",
                        ):
                            verification_failure_count = 0
                        continue
                verification_repair_mode = False
                state.transition(TaskStatus.VERIFIED, reason="Completion verification passed.")
                state.record("completed", "Task completed and verified.",
                             reason=action.arguments["reason"], criteria_evidence=evidence,
                             verification=verification)
                state.transition(TaskStatus.COMPLETED, reason="Approved plan completed and verified.")
                return state

            investigation_tools = {
                "list_files", "read_file", "search_files", "search_code",
                "search_web", "fetch_web_page", "git_status", "git_diff",
                "git_log", "git_branches", "git_remotes", "run_checks",
            }
            investigation_key = self._action_signature(action)
            if action.tool in investigation_tools:
                prior_count = sum(
                    event.event_type == "investigation_action"
                    for event in state.events
                )
                mutation_tools = {
                    "write_file", "create_directory", "append_file",
                    "replace_in_file", "apply_patch", "run_command",
                } | GIT_MUTATING_TOOLS
                repeated, previous_result = find_reusable_investigation_result(
                    state.events,
                    action_signature=investigation_key,
                    mutation_tools=mutation_tools,
                )
                if repeated:
                    state.record("investigation_blocked", "Repeated investigation action was blocked; cached evidence was reused.",
                                 tool=action.tool, key=investigation_key,
                                 plan_step=action.plan_step, cached_result_available=previous_result is not None)
                    if register_no_progress("identical read-only investigation was repeated", tool=action.tool,
                                            requested_step=action.plan_step, allow_escalation=False):
                        return stop_stalled_execution("The model repeatedly requested the same investigation without advancing the plan.",
                            tool=action.tool, requested_step=action.plan_step)
                    messages += [
                        {"role": "assistant", "content": response.content},
                        {"role": "user", "content": json.dumps({
                            "tool": action.tool,
                            "cached_result": previous_result,
                            "active_plan_step": active_step_number(),
                            "active_plan_step_description": active_step_description(),
                            "instruction": (
                                "This exact inspection has already succeeded. Its previous result is supplied as cached_result. "
                                "Do not call the same read/search again. Use this evidence now. If the active step is an inspection "
                                "step, call complete_step for its exact number with a concise factual summary. If implementation "
                                "is also required, continue it using the cached contents."
                            ),
                        }, ensure_ascii=False)},
                    ]
                    continue
                if prior_count >= self.settings.max_investigation_actions:
                    state.record("investigation_budget_exhausted", "Investigation action budget exhausted.",
                                 limit=self.settings.max_investigation_actions)
                    messages += [{"role": "assistant", "content": response.content},
                                 {"role": "user", "content": "Investigation budget exhausted. Implement using available evidence or report the specific missing information to the user."}]
                    continue
            if not verification_repair_mode and self._is_repeated_side_effect(state, action):
                state.record(
                    "repeated_side_effect_blocked",
                    "An identical side-effecting action was blocked because no successful workspace mutation occurred since its previous execution.",
                    tool=action.tool,
                    action_signature=self._action_signature(action),
                )
                if register_no_progress("identical side effect was blocked", tool=action.tool):
                    return stop_stalled_execution("The model repeated an ineffective side effect without advancing the plan.",
                        tool=action.tool, requested_step=action.plan_step)
                messages += [
                    {"role": "assistant", "content": response.content},
                    {"role": "user", "content": json.dumps({
                        "error": "repeated_side_effect_blocked",
                        "tool": action.tool,
                        "instruction": "Do not repeat this identical side effect. Use the recorded result, inspect the outcome, or make a justified change before trying again.",
                    }, ensure_ascii=False)},
                ]
                continue

            scope_violations = self._plan_mutation_scope_violations(root, action, plan)
            if scope_violations:
                scope_error = "subtask scope violation: " + ", ".join(scope_violations[:10])
                state.record(
                    "retry_decision",
                    "Retry denied because the requested mutation exceeds the explicitly approved file scope.",
                    tool=action.tool,
                    allowed=False,
                    reason="permission",
                    strategy="request_approval_or_stop",
                    requires_user_approval=True,
                    blocked_paths=scope_violations[:20],
                )
                state.record(
                    "tool_error",
                    f"{action.tool} failed: {scope_error}",
                    tool=action.tool,
                    error=scope_error,
                    failure_category="permission",
                    recovery_strategy="request_approval_or_stop",
                    retryable=False,
                    requires_user_approval=True,
                    action_signature=self._action_signature(action),
                )
                state.record(
                    "plan_scope_expansion_required",
                    "File mutation blocked because its target is not covered by the currently approved plan.",
                    tool=action.tool,
                    requested_paths=scope_violations[:20],
                    approved_paths=(plan.impact_analysis or {}).get("planned_paths", [])[:20],
                    approval_required=True,
                )
                messages += [
                    {"role": "assistant", "content": response.content},
                    {"role": "user", "content": json.dumps({
                        "error": "plan_scope_expansion_required",
                        "blocked_paths": scope_violations,
                        "approved_paths": (plan.impact_analysis or {}).get("planned_paths", []),
                        "instruction": (
                            "Do not retry this mutation. The target is outside the explicitly approved file scope. "
                            "Prepare a complete revised execution plan that names every intended file path in its summary "
                            "or steps, then call request_plan_change. The revised plan will be shown to the user and "
                            "requires a fresh explicit approval. Never add dependent files automatically."
                        ),
                    }, ensure_ascii=False)},
                ]
                continue

            action_signature = self._action_signature(action)
            prior_failures = count_unrecovered_tool_failures(
                state.events,
                action_signature=action_signature,
            )
            if prior_failures >= 2:
                state.record(
                    "tool_retry_blocked",
                    "The same tool action was blocked after two unsuccessful attempts without a successful retry.",
                    tool=action.tool,
                    action_signature=action_signature,
                    failed_attempts=prior_failures,
                    plan_step=action.plan_step,
                )
                return stop_stalled_execution(
                    "The identical tool action failed twice. Execution stopped instead of repeating unchanged arguments; a different strategy or user input is required.",
                    tool=action.tool,
                    requested_step=action.plan_step,
                )

            impact_analysis_report = self._analyze_impact_for_action(root, action)
            if impact_analysis_report is not None:
                report_for_state = dict(impact_analysis_report)
                for field in ("impacted_files", "diagnostics", "changed_files", "analyzed_changed_files"):
                    values = impact_analysis_report.get(field, [])
                    if isinstance(values, list):
                        report_for_state[field] = values[:100]
                        report_for_state[f"{field}_truncated"] = len(values) > 100
                # Keep both the journal and model context bounded; retain exact
                # aggregate counts and explicit truncation metadata.
                impact_analysis_report = report_for_state
                state.record(
                    "impact_analysis",
                    "Static dependency impact was analyzed before the file mutation.",
                    tool=action.tool,
                    plan_step=action.plan_step,
                    report=report_for_state,
                )

            safe_action_details = {
                key: action.arguments[key]
                for key in ("path", "branch", "base", "remote", "number", "title", "kind", "message", "paths", "prune", "set_upstream", "draft", "method")
                if key in action.arguments
            }
            tool_started_at = time.monotonic()
            tool_cpu_started = time.process_time()
            state.record("tool_started", f"Starting {action.tool}.", tool=action.tool,
                         plan_step=action.plan_step, details=safe_action_details)
            try:
                execution_scope = allowed_scope
                if action.tool == "run_command":
                    approved_paths = (plan.impact_analysis or {}).get("planned_paths", [])
                    approved_paths = [
                        path for path in approved_paths
                        if isinstance(path, str)
                        and (allowed_scope is None or self._scope_allows(root, path, allowed_scope))
                    ]
                    # An explicit sentinel makes run_command's workspace snapshot
                    # reject and roll back every tracked mutation when the plan
                    # contains no writable file targets.
                    execution_scope = tuple(approved_paths) or ("__no_file_mutations_allowed__",)
                result = self._execute_tool(root, action, execution_scope, state, (context or {}).get("subtask", {}).get("id"))
                if action.tool in investigation_tools:
                    state.record("investigation_action", "Read-only investigation action recorded.",
                                 tool=action.tool, key=investigation_key,
                                 action_signature=investigation_key,
                                 plan_step=action.plan_step)
                parsed_result = None
                try:
                    parsed_result = json.loads(result)
                except (TypeError, json.JSONDecodeError):
                    pass
                no_op = isinstance(parsed_result, dict) and (
                    parsed_result.get("changed") is False or parsed_result.get("created") is False
                )
                read_file_sha256 = None
                if action.tool == "read_file":
                    try:
                        read_file_sha256 = ProjectFilesystem(root).file_fingerprint(
                            action.arguments["path"]
                        )["sha256"]
                    except (OSError, ValueError, KeyError):
                        read_file_sha256 = None
                state.record("tool_result", f"{action.tool} executed.", tool=action.tool, result=result,
                             path=action.arguments.get("path"), plan_step=action.plan_step,
                             file_sha256=read_file_sha256,
                             action_signature=self._action_signature(action), no_op=no_op,
                             duration_seconds=round(time.monotonic() - tool_started_at, 3),
                             output_bytes=len(result.encode("utf-8")) if isinstance(result, str) else None,
                             tool_cpu_seconds=round(max(0.0, time.process_time() - tool_cpu_started), 3),
                             **process_metrics(task_cpu_started))
                if no_op:
                    if register_no_progress("tool completed without changing or advancing the workspace",
                                            tool=action.tool):
                        return stop_stalled_execution("The model repeatedly selected actions that made no progress.",
                            tool=action.tool, requested_step=action.plan_step)
                else:
                    no_progress_count = 0
                next_instruction = (
                    "Continue ONLY with the active_step shown here. For every plan action, including "
                    "list_files, read_file, search_files and search_code, plan_step must exactly equal active_step.number. "
                    "Complete the active step with evidence before starting the next one."
                )
                if action.tool in {"read_file", "list_files", "search_files", "search_code"}:
                    next_instruction = (
                        "The inspection succeeded and its actual result is included above. Do not repeat "
                        "the same inspection. Analyze the returned evidence. If the active step is to read, "
                        "inspect or understand this file/folder/code, call complete_step NOW for the active "
                        "step with a concise factual summary of what you observed. If the step also includes "
                        "an implementation, continue that implementation using the evidence already returned. "
                        "Do not switch models or restart the inspection."
                    )
                syntax_errors = []
                if not no_op and action.tool in {"write_file", "append_file", "replace_in_file", "apply_patch"}:
                    syntax_errors = self._syntax_errors(root, action)
                    if syntax_errors:
                        state.record("post_edit_syntax_failed", "The edit left files with syntax errors.",
                                     tool=action.tool, errors=syntax_errors, plan_step=action.plan_step)
                        next_instruction = (
                            "The edit was saved but has syntax errors, listed in syntax_errors. "
                            "Fix them now, before completing the active step."
                        )
                    elif (not strict_steps and action.tool in {"write_file", "replace_in_file"}
                            and is_small_model(self.llm) and self._is_whole_task(task, plan, action)):
                        # Small models rarely close a step; they re-read until stalled.
                        # The harness finishes and lets the checks and review judge.
                        while not tracker.completed:
                            tracker.start(tracker.current_step)
                            tracker.complete(tracker.current_step)
                        verification_repair_mode = True
                        path = str(action.arguments.get("path"))
                        harness_finish = LLMResponse(json.dumps({"tool": "finish", "arguments": {
                            "reason": f"Arquivo {path} gravado.",
                            "criteria_evidence": [f"Arquivo {path} gravado e sem erro de sintaxe."
                                                  for _ in plan.completion_criteria]}}), {})
                        state.record("finished_by_harness", "The single requested file was written; checks decide.",
                                     path=path)
                messages += [
                    {"role": "assistant", "content": response.content,
                     "kardecagent_ephemeral": True,
                     "kardecagent_context_source": "execution_action"},
                    {"role": "user", "content": json.dumps({
                                 "tool": action.tool, "result": result,
                                 **({"syntax_errors": syntax_errors} if syntax_errors else {}),
                                 "plan_progress": tracker.as_dict(),
                                 "active_step": {
                                     "number": tracker.current_step,
                                     "description": active_step_description(),
                                 },
                                 "impact_analysis": impact_analysis_report,
                                 "instruction": next_instruction,
                             }, ensure_ascii=False),
                     "kardecagent_context_source": "execution_tool_feedback"},
                ]
            except Exception as exc:
                failure_assessment = assess_tool_failure(exc, tool=action.tool)
                if failure_assessment.category == "permission":
                    state.record(
                        "retry_decision",
                        "Retry denied because the tool failure is a permission or approved-scope violation.",
                        tool=action.tool,
                        allowed=False,
                        reason=failure_assessment.category,
                        strategy=failure_assessment.strategy,
                        requires_user_approval=True,
                    )
                state.record("tool_error", f"{action.tool} failed: {exc}",
                             tool=action.tool, error=str(exc),
                             action_signature=action_signature,
                             failure_category=failure_assessment.category,
                             recovery_strategy=failure_assessment.strategy,
                             retryable=failure_assessment.retryable,
                             requires_user_approval=failure_assessment.requires_user_approval,
                             duration_seconds=round(time.monotonic() - tool_started_at, 3),
                             tool_cpu_seconds=round(max(0.0, time.process_time() - tool_cpu_started), 3),
                             **process_metrics(task_cpu_started))
                state.record(
                    "tool_recovery_advice",
                    "A bounded recovery strategy was selected from the tool failure category.",
                    tool=action.tool,
                    action_signature=action_signature,
                    **failure_assessment.as_dict(),
                )
                if register_no_progress("tool execution failed", tool=action.tool):
                    return stop_stalled_execution("The model repeatedly selected actions that failed.",
                        tool=action.tool, requested_step=action.plan_step)
                messages += [{"role": "assistant", "content": response.content},
                             {"role": "user", "content": json.dumps({
                                 "tool": action.tool, "error": str(exc),
                                 "failure_assessment": failure_assessment.as_dict(),
                                 "active_plan_step": active_step_number(),
                                 "active_plan_step_description": active_step_description(),
                                 "instruction": self._missing_file_advice(root, task, action) or (
                                     "Follow the recovery guidance for this failure category. "
                                     "Do not repeat an unchanged failed action. Permission failures "
                                     "must not be bypassed; request approval for any scope change. "
                                     "Model switching remains subject to the existing approval policy."
                                 ),
                             }, ensure_ascii=False)}]

        state.transition(TaskStatus.MAX_ITERATIONS, reason="Maximum execution iterations reached.")
        state.record("max_iterations", "Maximum execution iterations reached.")
        if persistence_callback is not None:
            persistence_callback(state, plan)
        return state
