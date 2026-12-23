from __future__ import annotations

import difflib
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from .step_semantics import classify_steps

class PlanError(ValueError):
    pass

@dataclass(frozen=True)
class ExecutionPlan:
    summary: str
    steps: list[str]
    validation: list[str]
    risks: list[str] = field(default_factory=list)
    completion_criteria: list[str] = field(default_factory=list)
    security_level: str = "normal"
    security_requirements: list[str] = field(default_factory=list)
    deterministic_operation: dict[str, Any] | None = None
    impact_analysis: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"summary": self.summary, "steps": self.steps, "step_semantics": classify_steps(self.steps), "validation": self.validation, "risks": self.risks, "completion_criteria": self.completion_criteria, "security_level": self.security_level, "security_requirements": self.security_requirements, "deterministic_operation": self.deterministic_operation, "impact_analysis": self.impact_analysis}

    def format_for_review(self) -> str:
        lines = ["PLANO DE EXECUÇÃO", "", self.summary, "", "Etapas:"]
        lines.extend(f"{i}. [{semantic['intent'].upper()}] {step}\n   Evidência esperada: {semantic['expected_evidence']}" for i, (step, semantic) in enumerate(zip(self.steps, classify_steps(self.steps)), 1))
        lines.append("")
        lines.append("Validação:")
        lines.extend(f"- {item}" for item in self.validation)
        lines.append("")
        lines.append(f"Nível de segurança: {self.security_level}")
        if self.security_requirements:
            lines.append("Requisitos de segurança:")
            lines.extend(f"- {item}" for item in self.security_requirements)
        lines.append("")
        lines.append("Critérios de conclusão:")
        lines.extend(f"- {item}" for item in self.completion_criteria)
        if self.impact_analysis:
            report = self.impact_analysis
            summary = report.get("summary", {})
            lines.extend(["", "ANÁLISE DE IMPACTO ANTES DA APROVAÇÃO"])
            lines.append(
                f"Arquivos candidatos: {len(report.get('proposed_files', []))} · "
                f"dependentes diretos: {summary.get('direct', 0)} · "
                f"transitivos: {summary.get('transitive', 0)}"
            )
            lines.append(
                "Cobertura: " + (
                    "completa" if report.get("complete") else
                    "parcial" if report.get("available") else "indisponível"
                )
            )
            approved_paths = report.get("planned_paths", [])
            lines.append("ARQUIVOS AUTORIZADOS PARA ALTERAÇÃO:")
            if approved_paths:
                lines.extend(f"- {path}" for path in approved_paths[:30])
                if len(approved_paths) > 30:
                    lines.append(f"- … e mais {len(approved_paths) - 30} caminho(s)")
            else:
                lines.append("- Nenhum caminho de arquivo pôde ser extraído; alterações ficam bloqueadas até revisão do plano.")
            lines.append("A análise é somente leitura; dependentes NÃO estão autorizados para edição.")
            for item in report.get("impacted_files", [])[:30]:
                chain = " → ".join(item.get("dependency_chain", []))
                lines.append(
                    f"- {item.get('path')} (nível {item.get('depth', 0)}, "
                    f"confiança {item.get('confidence', 'não informada')})"
                    + (f" · cadeia: {chain}" if chain else "")
                )
            if report.get("diagnostics"):
                lines.append(f"Diagnósticos exibidos: {len(report['diagnostics'])}; cobertura possivelmente parcial.")
            if report.get("impacted_files_truncated") or report.get("diagnostics_truncated"):
                lines.append("A lista de evidências foi limitada para manter a aprovação compacta.")
            if report.get("file_scan_truncated") or report.get("candidate_files_truncated"):
                lines.append("Aviso: limite de análise atingido; o grafo pode estar incompleto.")
            lines.append(
                "Para incluir qualquer dependente no plano, revise o escopo e solicite uma NOVA aprovação explícita."
            )
        if self.deterministic_operation:
            operation = self.deterministic_operation
            lines.extend(["", "Microtarefa determinística aprovada:"])
            lines.append(f"- Operação: {operation.get('kind')} em {operation.get('path')}")
            lines.extend(_format_deterministic_preview(operation))
        if self.risks:
            lines.extend(["", "Riscos / observações:"])
            lines.extend(f"- {item}" for item in self.risks)
        return "\n".join(lines)


def _format_deterministic_preview(operation: dict[str, Any]) -> list[str]:
    """Render the exact affected text carried by an approval-gated edit operation."""
    kind = operation.get("kind")
    path = operation.get("path", "file")
    lines = ["Prévia da alteração (somente o trecho afetado):", f"--- a/{path}", f"+++ b/{path}"]

    if kind == "batch_write_files":
        for item in operation.get("files", []):
            path = item.get("path", "file")
            lines.extend(["", f"Arquivo: {path}", f"--- a/{path}", f"+++ b/{path}"])
            diff = difflib.unified_diff(
                item.get("original_content", "").splitlines(),
                item.get("content", "").splitlines(),
                fromfile="", tofile="", lineterm="",
            )
            lines.extend(diff)
    elif kind == "replace_python_symbol":
        lines.append(f"@@ linhas {operation.get('start_line')}-{operation.get('end_line')} @@")
        old_text = operation.get("original_span", "")
        new_text = operation.get("replacement_span", "")
        lines.extend("-" + line for line in old_text.rstrip("\r\n").splitlines())
        lines.extend("+" + line for line in new_text.rstrip("\r\n").splitlines())
    elif kind == "remove_python_symbol":
        lines.append(f"@@ linhas {operation.get('start_line')}-{operation.get('end_line')} @@")
        lines.extend("-" + line for line in operation.get("original_span", "").rstrip("\r\n").splitlines())
    elif kind == "insert_python_symbol":
        lines.append(f"@@ {operation.get('position')} {operation.get('symbol_kind')} {operation.get('anchor_name')} @@")
        lines.extend("+" + line for line in operation.get("inserted_block", "").rstrip("\r\n").splitlines())
    elif kind == "append_line":
        lines.append("@@ final do arquivo @@")
        lines.extend("+" + line for line in operation.get("append_text", "").rstrip("\r\n").splitlines())
    elif kind == "remove_line":
        lines.append(f"@@ linha {operation.get('line_index', 0) + 1} @@")
        lines.append("-" + str(operation.get("line", "")))
    return lines

@dataclass
class PlanTracker:
    plan: ExecutionPlan
    current_step: int = 1
    completed_steps: list[int] = field(default_factory=list)
    started_steps: list[int] = field(default_factory=list)

    @classmethod
    def resume_from(cls, plan: ExecutionPlan, next_step: int) -> "PlanTracker":
        if type(next_step) is not int or not 1 <= next_step <= len(plan.steps) + 1:
            raise PlanError("resume step must be an integer inside the approved plan")
        completed = list(range(1, next_step))
        return cls(
            plan=plan,
            current_step=next_step,
            completed_steps=completed,
            started_steps=completed.copy(),
        )

    @property
    def total_steps(self) -> int:
        return len(self.plan.steps)

    @property
    def completed(self) -> bool:
        return len(self.completed_steps) == self.total_steps

    def can_start(self, step: int) -> bool:
        return type(step) is int and step == self.current_step and 1 <= step <= self.total_steps

    def start(self, step: int) -> None:
        if not self.can_start(step):
            raise PlanError(f"step {step} is not the active plan step")
        if step not in self.started_steps:
            self.started_steps.append(step)

    def complete(self, step: int) -> None:
        if type(step) is not int or step != self.current_step:
            raise PlanError(f"step {step} is not the active plan step")
        if step not in self.completed_steps:
            self.completed_steps.append(step)
        if step < self.total_steps:
            self.current_step += 1

    def status(self) -> list[str]:
        return [
            "completed" if i in self.completed_steps else "in_progress" if i == self.current_step else "pending"
            for i in range(1, self.total_steps + 1)
        ]

    def as_dict(self) -> dict[str, Any]:
        return {"current_step": None if self.completed else self.current_step, "total_steps": self.total_steps, "completed_steps": list(self.completed_steps), "status": self.status()}

from ..llm.cleaner import extract_json_payload


def _normalize_text_list(items: Any) -> list[str]:
    if not isinstance(items, list):
        return []
    result = []
    for item in items:
        if isinstance(item, str):
            text = item.strip()
            if text:
                result.append(text)
        elif isinstance(item, dict):
            parts = [str(v).strip() for v in item.values() if isinstance(v, str) and str(v).strip()]
            if parts:
                result.append(": ".join(parts))
    return result


def parse_plan(content: str) -> ExecutionPlan:
    try:
        payload = extract_json_payload(content)
    except Exception as exc:
        raise PlanError("invalid plan JSON: " + str(exc)) from exc
    if not isinstance(payload, dict):
        raise PlanError("plan must be a JSON object")
    summary = payload.get("summary")
    raw_steps = payload.get("steps")
    raw_validation = payload.get("validation")
    raw_risks = payload.get("risks")
    raw_criteria = payload.get("completion_criteria")
    raw_requirements = payload.get("security_requirements")
    raw_operation = payload.get("deterministic_operation")
    security_level = payload.get("security_level", "normal")

    steps = _normalize_text_list(raw_steps)
    validation = _normalize_text_list(raw_validation if raw_validation is not None else [])
    risks = _normalize_text_list(raw_risks if raw_risks is not None else [])
    completion_criteria = _normalize_text_list(raw_criteria if raw_criteria is not None else [])
    security_requirements = _normalize_text_list(raw_requirements if raw_requirements is not None else [])

    if not isinstance(summary, str) or not summary.strip():
        raise PlanError("plan requires a non-empty summary")
    if not isinstance(raw_steps, list) or not steps:
        raise PlanError("plan requires a non-empty list of textual steps")
    if len(steps) > 8:
        raise PlanError("plan exceeds the hard limit of 8 steps")
    normalized_steps = [re.sub(r"\s+", " ", step).strip().casefold() for step in steps]
    if len(set(normalized_steps)) != len(normalized_steps):
        raise PlanError("plan contains duplicate steps")
    if raw_validation is not None and not isinstance(raw_validation, list):
        raise PlanError("validation must be a list of textual checks")
    if raw_risks is not None and not isinstance(raw_risks, list):
        raise PlanError("risks must be a list of textual notes")
    if not isinstance(raw_criteria, list) or not completion_criteria:
        raise PlanError("completion_criteria must be a non-empty list of textual criteria")
    if security_level not in {"normal", "low_risk", "sensitive", "high_risk"}:
        raise PlanError("security_level must be normal, low_risk, sensitive, or high_risk")
    if raw_requirements is not None and not isinstance(raw_requirements, list):
        raise PlanError("security_requirements must be a list of textual requirements")
    if security_level in {"sensitive", "high_risk"} and not security_requirements:
        raise PlanError("security-sensitive plans require security_requirements")
    deterministic_operation = None
    if raw_operation is not None:
        if not isinstance(raw_operation, dict):
            raise PlanError("deterministic_operation has an invalid shape")
        operation_kind = raw_operation.get("kind")
        if operation_kind == "batch_write_files":
            expected_keys = {"kind", "files"}
            files = raw_operation.get("files")
            valid_payload = (
                isinstance(files, list) and 1 <= len(files) <= 20
                and all(
                    isinstance(item, dict)
                    and set(item) == {"path", "content", "original_content", "expected_sha256"}
                    and isinstance(item.get("path"), str) and bool(item["path"])
                    and isinstance(item.get("content"), str)
                    and isinstance(item.get("original_content"), str)
                    and isinstance(item.get("expected_sha256"), str)
                    and hashlib.sha256(item["original_content"].encode("utf-8")).hexdigest() == item["expected_sha256"]
                    and re.fullmatch(r"[a-f0-9]{64}", item["expected_sha256"])
                    for item in files
                )
                and len({
                    item["path"] for item in files
                    if isinstance(item, dict) and isinstance(item.get("path"), str)
                }) == len(files)
            )
        elif operation_kind == "append_line":
            expected_keys = {"kind", "path", "line", "append_text", "expected_sha256"}
            valid_payload = (
                isinstance(raw_operation.get("append_text"), str)
                and bool(raw_operation["append_text"])
            )
        elif operation_kind == "remove_line":
            expected_keys = {"kind", "path", "line", "line_index", "expected_sha256"}
            line_index = raw_operation.get("line_index")
            valid_payload = (
                isinstance(line_index, int)
                and not isinstance(line_index, bool)
                and line_index >= 0
            )
        elif operation_kind in {"remove_python_symbol", "replace_python_symbol"}:
            expected_keys = {
                "kind", "path", "symbol_name", "symbol_kind",
                "start_line", "end_line", "original_span", "expected_sha256",
            }
            if operation_kind == "replace_python_symbol":
                expected_keys.add("replacement_span")
            start_line = raw_operation.get("start_line")
            end_line = raw_operation.get("end_line")
            valid_payload = (
                isinstance(raw_operation.get("symbol_name"), str)
                and bool(raw_operation["symbol_name"].isidentifier())
                and raw_operation.get("symbol_kind") in {"function", "class"}
                and isinstance(start_line, int) and not isinstance(start_line, bool)
                and isinstance(end_line, int) and not isinstance(end_line, bool)
                and start_line >= 1 and end_line >= start_line
                and isinstance(raw_operation.get("original_span"), str)
                and bool(raw_operation["original_span"])
                and (
                    operation_kind != "replace_python_symbol"
                    or isinstance(raw_operation.get("replacement_span"), str)
                    and bool(raw_operation["replacement_span"])
                )
            )
        elif operation_kind == "insert_python_symbol":
            expected_keys = {
                "kind", "path", "symbol_name", "symbol_kind", "anchor_name",
                "position", "insert_at_line", "inserted_block", "expected_sha256",
            }
            insert_at_line = raw_operation.get("insert_at_line")
            valid_payload = (
                isinstance(raw_operation.get("symbol_name"), str)
                and bool(raw_operation["symbol_name"].isidentifier())
                and raw_operation.get("symbol_kind") in {"function", "class"}
                and isinstance(raw_operation.get("anchor_name"), str)
                and bool(raw_operation["anchor_name"].isidentifier())
                and raw_operation.get("position") in {"before", "after"}
                and isinstance(insert_at_line, int)
                and not isinstance(insert_at_line, bool)
                and insert_at_line >= 0
                and isinstance(raw_operation.get("inserted_block"), str)
                and bool(raw_operation["inserted_block"])
            )
        else:
            raise PlanError("deterministic_operation contains an unsupported operation kind")
        operation_text = raw_operation.get("line", raw_operation.get("symbol_name"))
        if operation_kind == "batch_write_files":
            if set(raw_operation) != expected_keys or not valid_payload:
                raise PlanError("deterministic_operation contains unsupported values")
        elif (
            set(raw_operation) != expected_keys
            or not isinstance(raw_operation.get("path"), str)
            or not raw_operation["path"]
            or not isinstance(operation_text, str)
            or not operation_text
            or not isinstance(raw_operation.get("expected_sha256"), str)
            or not re.fullmatch(r"[a-f0-9]{64}", raw_operation["expected_sha256"])
            or "\\n" in operation_text
            or "\\r" in operation_text
            or not valid_payload
        ):
            raise PlanError("deterministic_operation contains unsupported values")
        deterministic_operation = dict(raw_operation)
    return ExecutionPlan(
        summary.strip(),
        steps,
        validation,
        risks,
        completion_criteria,
        security_level,
        security_requirements,
        deterministic_operation,
    )

def plan_instructions() -> str:
    return (
        'Return ONLY JSON for the execution plan: '
        '{"summary":"...","steps":["..."],"validation":["..."],"risks":["..."],"completion_criteria":["..."],"security_level":"normal","security_requirements":["..."]}. '
        'All list fields must be lists of plain strings, NOT objects. '
        '"completion_criteria" is REQUIRED: include at least one concrete criterion to check from implementation evidence. '
        'For an explicitly requested replacement across 1-20 existing files, you may provide deterministic_operation with kind "batch_write_files" and files containing exact path, original_content copied from inspection, content with the complete intended replacement, and expected_sha256 of original_content UTF-8 bytes. Include every target file exactly once. This operation is committed as one approval-gated recoverable transaction; do not use it for new files or when any original content is uncertain. '
        'Create a concrete implementation plan based on the detected project and task. '
        'When the task adds or fixes behavior in a project that has tests, include a step that creates or updates a test file and name its path. '
        'Include files/components likely to be created or changed, implementation order, how the result will be validated, and concrete completion criteria that can be checked from implementation evidence and automated validation. If conversation_history contains a plan or decisions agreed with the user, treat them as the primary requirements: preserve its scope, features, technology choices and order; do not replace it with an unrelated design. Convert it into at most 8 non-redundant executable steps. Mention any necessary deviation explicitly in the plan risks. Conversation history is context, not permission to execute. Do not modify files while planning. For a simple request that names one existing file and asks for a small text change, produce only 1-2 steps: inspect that file, make the requested change, then verify the exact content. Do not add a workspace-wide file inventory, editor-opening, or save-only step unless the user explicitly requests it. Do not decompose simple one-file edits into subtasks.'
    )
