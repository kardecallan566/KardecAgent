"""Deterministic routing for conversational turns that are not task requests."""
from __future__ import annotations

import re


_GREETING = re.compile(
    r"^(?:oi|ol[aá]|e a[ií]|bom dia|boa tarde|boa noite|hey|hello|hi)"
    r"(?:[\s,!?.;]+(?:tudo bem|como vai|tudo certo))?[\s,!?.;]*$",
    re.IGNORECASE,
)
_CAPABILITY_QUESTION = re.compile(
    r"\b(?:o\s+que|oque|que)\s+(?:voc[eê]|vc)\s+(?:consegue|pode|sabe)\s+fazer\b|"
    r"\bquais\s+(?:s[aã]o\s+)?(?:suas|as\s+suas)\s+(?:capacidades|fun[cç][oõ]es)\b|"
    r"\bcomo\s+(?:voc[eê]|vc)\s+pode\s+me\s+ajudar\b|"
    r"\bwhat\s+can\s+you\s+do\b",
    re.IGNORECASE,
)


def conversational_reply(message: str) -> str | None:
    """Return a local reply for clear greetings and capability questions.

    Ambiguous or action-oriented messages deliberately return None so the
    existing task planner and approval workflow remain authoritative.
    """
    if not isinstance(message, str):
        return None
    normalized = " ".join(message.strip().split())
    if not normalized:
        return None
    if _GREETING.fullmatch(normalized):
        return "Oi! 👋 Estou aqui para conversar e ajudar com seu projeto. O que você gostaria de fazer?"
    if _CAPABILITY_QUESTION.search(normalized):
        return (
            "Posso ajudar a entender e desenvolver seu projeto: analisar arquivos e código, "
            "investigar erros, propor planos de alteração, criar ou editar arquivos, executar "
            "testes e comandos autorizados, revisar resultados e apoiar operações Git. "
            "Quando uma solicitação exigir mudanças ou ações, preparo um plano e sigo as "
            "etapas de aprovação e validação antes de executar. Também posso responder "
            "perguntas e explicar conceitos sem iniciar uma execução."
        )
    return None
