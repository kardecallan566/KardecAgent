from kardecagent.agent.cognitive.intent_router import conversational_reply


def test_short_greeting_is_routed_without_task_planning():
    reply = conversational_reply("oi")
    assert reply is not None
    assert "conversar" in reply


def test_capability_question_gets_local_capability_summary():
    reply = conversational_reply("o que voce consegue fazer?")
    assert reply is not None
    assert "analisar arquivos" in reply
    assert "aprovação" in reply


def test_action_request_is_not_misclassified_as_conversation():
    assert conversational_reply("oi, edite o arquivo app.py") is None
    assert conversational_reply("implemente autenticação no projeto") is None


def test_ordinary_question_outside_supported_faq_uses_existing_flow():
    assert conversational_reply("por que esse teste está falhando?") is None


def test_empty_and_non_text_inputs_are_ignored():
    assert conversational_reply("") is None
    assert conversational_reply(None) is None
