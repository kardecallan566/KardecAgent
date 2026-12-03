import pytest

from kardecagent.llm.provider_contract import (
    ProviderContractError,
    inspect_chat_response,
    validate_chat_response,
)


class Response:
    def __init__(self, content, raw=None):
        self.content = content
        self.raw = raw


@pytest.mark.parametrize("response", [
    Response("hello"),
    Response('{"tool":"read_file","arguments":{"path":"README.md"}}', {}),
])
def test_provider_contract_accepts_normalized_chat_responses(response):
    report = inspect_chat_response(response, provider="fake", model="contract-test")

    assert report.passed is True
    assert "content_is_non_empty" in report.checks
    assert validate_chat_response(
        response, provider="fake", model="contract-test"
    ) is response


@pytest.mark.parametrize(("response", "failure"), [
    (Response("  "), "content_is_empty"),
    (Response(None), "content_is_not_text"),
    (Response("ok", []), "raw_metadata_is_not_mapping"),
    (object(), "content_is_not_text"),
])
def test_provider_contract_rejects_invalid_response_shapes(response, failure):
    report = inspect_chat_response(response, provider="fake", model="bad-provider")

    assert report.passed is False
    assert failure in report.failures
    with pytest.raises(ProviderContractError, match=failure):
        validate_chat_response(response, provider="fake", model="bad-provider")
