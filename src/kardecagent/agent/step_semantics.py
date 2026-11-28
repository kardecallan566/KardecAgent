"""Semantic intent classification for approved execution-plan steps.

The classifier is deliberately deterministic: it enriches plans without another
LLM call, keeps existing string-based plan consumers compatible, and gives the
executor explicit evidence expectations for each kind of work.
"""
from __future__ import annotations

import re
from typing import Any

INTENTS = ("inspection", "analysis", "implementation", "validation")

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
    matches = [intent for intent in INTENTS if _PATTERNS[intent].search(text)]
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
