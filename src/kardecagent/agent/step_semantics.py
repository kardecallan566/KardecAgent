"""Semantic intent classification for approved execution-plan steps.

The classifier is deliberately deterministic: it enriches plans without another
LLM call, keeps existing string-based plan consumers compatible, and gives the
executor explicit evidence expectations for each kind of work.
"""
from __future__ import annotations

import json
import re
from typing import Any

INTENTS = ("inspection", "analysis", "implementation", "validation")

# File paths are identifiers, not natural-language intent signals.
_FILE_PATH = re.compile(
    r"(?<![\w.-])(?:[\w.-]+/)*[\w.-]+\."
    r"(?:pyi?|js|jsx|ts|tsx|rs|go|java|cs|cpp|c|h|hpp|json|toml|ya?ml|md|html?|css|scss|sql|sh|bat|ps1|vue|svelte)\b",
    re.I,
)
_MUTATING_FILE_ACTION = re.compile(
    r"\b(create|add|write|edit|modify|update|implement|criar|adicionar|escrever|"
    r"editar|alterar|modificar|implementar)\b",
    re.I,
)

_PATTERNS = {
    "validation": re.compile(
        r"\b(test|tests|testing|validate|validation|verify|verification|lint|type.?check|build|"
        r"smoke.?test|qa|quality.?assurance|benchmark|regression)\b|"
        r"\b(testar|teste|testes|validar|validação|verificar|verificação|compilar|"
        r"conferir|homologar)\b", re.I
    ),
    "inspection": re.compile(
        r"\b(read|inspect|list|search|scan|explore|open|review existing|understand|"
        r"inventory|discover|examine)\b|"
        r"\b(ler|leia|inspecionar|inspecione|listar|buscar|pesquisar|examinar|"
        r"explorar|mapear|identificar arquivos|entender|analisar arquivo)\b", re.I
    ),
    "implementation": re.compile(
        r"\b(implement|create|add|write|edit|modify|update|refactor|remove|delete|"
        r"install|configure|integrate|migrate|fix|change|develop)\b|"
        r"\b(implementar|criar|adicionar|escrever|editar|alterar|modificar|"
        r"refatorar|remover|excluir|configurar|integrar|migrar|corrigir|desenvolver)\b", re.I
    ),
    "analysis": re.compile(
        r"\b(analy[sz]e|investigate|diagnose|compare|design|evaluate|assess|"
        r"reason|architecture|trade.?offs)\b|"
        r"\b(analisar|investigar|diagnosticar|comparar|projetar|avaliar|"
        r"arquitetura|planejar|estudar)\b", re.I
    ),
}

_EXPECTED = {
    "inspection": "Conteúdo, caminhos ou estado real observado; citar os arquivos e fatos encontrados.",
    "analysis": "Conclusões ligadas às evidências, hipótese avaliada e decisão técnica justificada.",
    "implementation": "Artefatos alterados/criados e resumo objetivo do comportamento implementado.",
    "validation": "Comandos ou verificações executados, resultados observados e falhas restantes.",
}


def classify_step(description: str) -> dict[str, Any]:
    """Classify a step by its primary intent and define what proves completion."""
    text = re.sub(r"\s+", " ", str(description or "")).strip()
    # When the step mutates a file, ignore its entire path (including a
    # tests/ folder). For execution/inspection commands, keep parent folders
    # meaningful while removing only the filename itself.
    intent_text = text
    if _MUTATING_FILE_ACTION.search(text):
        intent_text = _FILE_PATH.sub(" ", intent_text)
    else:
        intent_text = re.sub(
            r"(?<![\w.-])[\w.-]+\.(?:pyi?|js|jsx|ts|tsx|rs|go|java|cs|cpp|c|h|hpp|json|toml|ya?ml|md|html?|css|scss|sql|sh|bat|ps1|vue|svelte)\b",
            " ", intent_text, flags=re.I,
        )
    matches = [intent for intent in INTENTS if _PATTERNS[intent].search(intent_text)]
    # Validation is intentionally prioritized over generic implementation words
    # (e.g. "implement tests") and inspection over generic "analyze file" phrases.
    if "validation" in matches:
        intent = "validation"
    elif "inspection" in matches:
        intent = "inspection"
    elif "implementation" in matches:
        intent = "implementation"
    else:
        intent = "analysis"
    return {
        "intent": intent,
        "description": text,
        "expected_evidence": _EXPECTED[intent],
        "requires_workspace_change": intent == "implementation",
        "completion_signal": {
            "inspection": "observed_evidence_recorded",
            "analysis": "reasoned_conclusion_recorded",
            "implementation": "artifact_changed_and_read_back",
            "validation": "check_result_recorded",
        }[intent],
    }


def classify_steps(steps: list[str]) -> list[dict[str, Any]]:
    return [classify_step(step) for step in steps]


def _validation_result(event: Any) -> tuple[bool, str]:
    """Return whether a recorded validation tool actually passed."""
    data = getattr(event, "data", {}) or {}
    tool = data.get("tool")
    raw_result = data.get("result")
    try:
        result = raw_result if isinstance(raw_result, dict) else json.loads(raw_result)
    except (TypeError, ValueError):
        return False, f"{tool} returned an unreadable validation result"

    if not isinstance(result, dict):
        return False, f"{tool} returned no structured validation result"

    if tool == "run_command":
        if result.get("timed_out") is not False:
            return False, "validation command timed out or has no explicit timeout status"
        returncode = result.get("returncode")
        if isinstance(returncode, bool) or not isinstance(returncode, int) or returncode != 0:
            return False, f"validation command exited with code {returncode!r}"
        return True, "validation command exited successfully"

    if tool == "run_checks":
        if result.get("available") is not True:
            return False, "requested validation check was unavailable"
        if result.get("passed") is not True:
            return False, "requested validation check did not pass"
        return True, "validation check passed"

    if tool == "run_browser_qa":
        if result.get("passed") is not True:
            return False, "browser QA did not pass"
        return True, "browser QA passed"

    return False, f"{tool} is not a supported validation result"


def _inspection_result(event: Any) -> tuple[bool, str]:
    """Check that an inspection event contains a usable result, not just a tool receipt."""
    data = getattr(event, "data", {}) or {}
    tool = data.get("tool")
    raw_result = data.get("result")

    if tool == "read_file":
        # An empty file is still a successfully observed file; the executor only
        # records tool_result after _execute_tool returns without raising.
        if isinstance(raw_result, str):
            return True, "file contents were read"
        return False, "read_file returned no textual file contents"

    try:
        result = raw_result if isinstance(raw_result, (dict, list)) else json.loads(raw_result)
    except (TypeError, ValueError):
        return False, f"{tool} returned an unreadable inspection result"

    if not isinstance(result, (dict, list)):
        return False, f"{tool} returned no structured inspection result"
    if isinstance(result, dict) and (
        result.get("ok") is False
        or result.get("success") is False
        or result.get("error") is not None
    ):
        return False, f"{tool} returned an explicit inspection error"
    return True, "structured inspection result was recorded"


def evaluate_step_evidence(step_number: int, description: str, events: list[Any], evidence: str) -> dict[str, Any]:
    """Enforce minimum evidence requirements before an approved step can complete."""
    semantic = classify_step(description)
    scoped_results = [
        event for event in events
        if getattr(event, "event_type", None) == "tool_result"
        and (getattr(event, "data", {}) or {}).get("plan_step") == step_number
    ]
    inspection_events = [
        event for event in scoped_results
        if (getattr(event, "data", {}) or {}).get("tool")
        in {"read_file", "list_files", "search_files"}
    ]
    inspection_results = [_inspection_result(event) for event in inspection_events]
    successful_inspection_events = [
        event for event, (passed, _) in zip(inspection_events, inspection_results) if passed
    ]
    tools = {
        (getattr(event, "data", {}) or {}).get("tool")
        for event in scoped_results
    }
    reason = None
    validation_results: list[dict[str, Any]] = []
    if semantic["intent"] == "inspection" and not successful_inspection_events:
        failures = [message for passed, message in inspection_results if not passed]
        reason = (
            "; ".join(failures)
            if failures else
            "inspection step requires a usable read_file, list_files, or search_files result scoped to this step"
        )
    elif semantic["intent"] == "validation":
        validation_events = [
            event for event in scoped_results
            if (getattr(event, "data", {}) or {}).get("tool")
            in {"run_checks", "run_command", "run_browser_qa"}
        ]
        if not validation_events:
            reason = "validation step requires an actual run_checks, run_command, or run_browser_qa result scoped to this step"
        else:
            outcomes = [_validation_result(event) for event in validation_events]
            validation_results = [
                {"passed": passed, "summary": message}
                for passed, message in outcomes
            ]
            failed = [message for passed, message in outcomes if not passed]
            if failed:
                reason = "; ".join(failed)
    elif semantic["intent"] == "implementation":
        changed = any(
            getattr(event, "event_type", None) == "integrity_change"
            and any(
                item.get("plan_step") == step_number
                for item in (getattr(event, "data", {}) or {}).get("changes", [])
            )
            for event in events
        )
        if not changed:
            reason = "implementation step requires at least one recorded workspace change scoped to this step"
    elif semantic["intent"] == "analysis":
        normalized = re.sub(r"\s+", " ", str(evidence or "")).strip().casefold()
        if len(normalized) < 24 or normalized in {"done", "completed", "analyzed", "analisado", "concluído"}:
            reason = "analysis step requires a concrete conclusion, not a generic completion claim"
    return {
        "valid": reason is None,
        "intent": semantic["intent"],
        "expected_evidence": semantic["expected_evidence"],
        "observed_tools": sorted(str(tool) for tool in tools if tool),
        "inspection_results": [
            {"passed": passed, "summary": message}
            for passed, message in inspection_results
        ],
        "validation_results": validation_results,
        "reason": reason,
    }
