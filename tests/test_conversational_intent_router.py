from types import SimpleNamespace\n\nfrom kardecagent.agent.loop import AgentLoop\nfrom kardecagent.agent.cognitive.intent_router import (
    classify_intent,
    conversational_reply,
)


def test_short_greeting_is_routed_without_task_planning():
    reply = conversational_reply("oi")
    assert reply is not None
    assert "conversar" in reply
    assert classify_intent("oi").category == "conversation"


def test_capability_question_gets_local_capability_summary():
    reply = conversational_reply("oque voce consegue fazer?")
    assert reply is not None
    assert "analisar arquivos" in reply
    assert "aprovação" in reply
    assert classify_intent("oque voce consegue fazer?").category == "conversation"


def test_action_request_is_not_misclassified_as_conversation():
    assert conversational_reply("oi, edite o arquivo app.py") is None
    assert conversational_reply("implemente autenticação no projeto") is None
    decision = classify_intent("implemente autenticação no projeto")
    assert decision.category == "execution"
    assert decision.requires_approval is True


def test_general_information_question_avoids_workspace_planning():
    decision = classify_intent("O que é uma API REST?")
    assert decision.category == "informational"
    assert decision.requires_workspace is False
    assert decision.requires_approval is False


def test_workspace_question_is_an_investigation():
    decision = classify_intent("Por que esse teste está falhando no projeto?")
    assert decision.category == "investigation"
    assert decision.requires_workspace is True
    assert decision.requires_approval is True


def test_explicit_planning_request_has_its_own_route():
    decision = classify_intent("Planeje a próxima evolução do KardecAgent")
    assert decision.category == "planning"
    assert decision.requires_approval is True


def test_file_mutation_takes_precedence_over_question_mark():
    decision = classify_intent("Você pode alterar o arquivo app.py?")
    assert decision.category == "execution"
    assert decision.requires_approval is True


def test_ambiguous_messages_default_to_approval_gated_execution():
    decision = classify_intent("Preciso de ajuda com isso")
    assert decision.category == "execution"
    assert decision.requires_approval is True


def test_empty_and_non_text_inputs_are_conservative():
    assert conversational_reply("") is None
    assert conversational_reply(None) is None
    assert classify_intent("").category == "execution"
    assert classify_intent(None).requires_approval is True


def test_roadmap_creation_is_classified_as_planning_before_generic_create_action():
    decision = classify_intent("Crie um roadmap para a próxima versão")
    assert decision.category == "planning"
    assert decision.requires_approval is True


def test_informational_answer_uses_bounded_history_without_tools():
    captured = {}

    class FakeLLM:
        def chat(self, messages):
            captured["messages"] = messages
            return SimpleNamespace(content="Uma API REST expõe recursos por HTTP.")

    agent = object.__new__(AgentLoop)
    agent.llm = FakeLLM()
    answer = agent.answer_informational_question(
        "O que é uma API REST?",
        conversation_history=[
            {"role": "user", "content": "x" * 2000},
            {"role": "assistant", "content": "contexto útil"},
            {"role": "system", "content": "não deve ser preservado"},
        ],
    )

    assert answer.startswith("Uma API REST")
    messages = captured["messages"]
    assert messages[0]["role"] == "system"
    assert all(item["role"] != "system" for item in messages[1:-1])
    assert messages[-1] == {"role": "user", "content": "O que é uma API REST?"}
    assert len(messages[1]["content"]) <= 1200
    assert "não tem" in messages[0]["content"]
