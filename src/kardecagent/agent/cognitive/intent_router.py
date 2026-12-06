"""Lightweight, deterministic routing before project planning or execution."""
from __future__ import annotations

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class IntentDecision:
    """Auditable routing decision; it never grants execution permission."""

    category: str
    confidence: float
    reason: str
    requires_workspace: bool
    requires_approval: bool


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
_ACTION = re.compile(
    r"\b(?:implemente|implementar|altere|alterar|modifique|modificar|"
    r"edite|editar|crie|criar|adicione|adicionar|remova|remover|apague|apagar|"
    r"exclua|excluir|execute|executar|rode|rodar|instale|instalar|"
    r"commit|merge|publique|publicar|corrija|corrigir|refatore|refatorar)\b",
    re.IGNORECASE,
)
_PLANNING = re.compile(
    r"\b(?:planeje|planejar|elabore\s+(?:um\s+)?plano|crie\s+(?:um\s+)?roadmap|"
    r"monte\s+(?:um\s+)?roadmap|defina\s+(?:as\s+)?etapas|"
    r"prepare\s+(?:um\s+)?plano|plan\s+(?:the|this))\b",
    re.IGNORECASE,
)
_WORKSPACE = re.compile(
    r"\b(?:projeto|workspace|reposit[oó]rio|c[oó]digo|arquivo|arquivos|"
    r"pasta|diret[oó]rio|fun[cç][aã]o|classe|m[oó]dulo|script|"
    r"teste|tests|bug|erro|falha|compila[cç][aã]o|implementa[cç][aã]o|"
    r"editor|terminal|depend[eê]ncia)\b|"
    r"(?<![\w])(?:[\w.-]+[\\/])*[\w.-]+\.[a-z0-9_-]{1,10}(?![\w])",
    re.IGNORECASE,
)
_INVESTIGATION = re.compile(
    r"\b(?:analise|analisar|investigue|investigar|diagnostique|diagnosticar|"
    r"revise|revisar|verifique|verificar|explique|explicar|entenda|entender|"
    r"descubra|descobrir|identifique|identificar|por\s+que|porque|"
    r"qual\s+(?:o|a|os|as)\s+(?:problema|erro|causa|estado))\b",
    re.IGNORECASE,
)
_QUESTION = re.compile(
    r"^(?:o\s+que|oque|por\s+que|porque|como|qual|quais|quando|onde|quem|"
    r"explique|me\s+explique|defina|compare|what|why|how|which|when|where)\b|\?$",
    re.IGNORECASE,
)


def conversational_reply(message: str) -> str | None:
    """Return a local reply for clear greetings and capability questions."""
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


def classify_intent(message: str) -> IntentDecision:
    """Classify intent conservatively; ambiguous requests remain approval-gated tasks."""
    if not isinstance(message, str) or not message.strip():
        return IntentDecision("execution", 0.0, "empty_or_invalid_input", False, True)
    text = " ".join(message.strip().split())
    if conversational_reply(text) is not None:
        return IntentDecision("conversation", 1.0, "clear_greeting_or_capability_question", False, False)
    if _ACTION.search(text):
        return IntentDecision("execution", 0.96, "explicit_action_verb", True, True)
    if _PLANNING.search(text):
        return IntentDecision("planning", 0.93, "explicit_planning_request", True, True)
    workspace = bool(_WORKSPACE.search(text))
    if workspace and (_INVESTIGATION.search(text) or _QUESTION.search(text)):
        return IntentDecision("investigation", 0.88, "question_or_analysis_about_workspace", True, True)
    if workspace:
        return IntentDecision("execution", 0.72, "workspace_related_request", True, True)
    if _QUESTION.search(text):
        return IntentDecision("informational", 0.90, "general_question_without_workspace_target", False, False)
    return IntentDecision("execution", 0.55, "ambiguous_request_defaults_to_existing_task_pipeline", True, True)
