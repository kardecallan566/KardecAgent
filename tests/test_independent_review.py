import pytest

from kardecagent.agent.independent_review import (
    IndependentReviewError,
    independent_review_instructions,
    parse_independent_review,
)


def test_independent_review_accepts_clean_pass():
    review = parse_independent_review(
        '{"status":"pass","summary":"All approved criteria are supported.","findings":[]}'
    )
    assert review.passed
    assert review.as_dict()["findings"] == []


def test_independent_review_preserves_structured_finding_provenance():
    review = parse_independent_review(
        '{"status":"findings","summary":"One issue remains.","findings":['
        '{"severity":"high","category":"correctness","message":"Missing error handling",'
        '"evidence":"src/app.py:42 calls parse() without handling ValueError",'
        '"rationale":"The approved requirement includes malformed input handling.",'
        '"recommendation":"Handle ValueError and add a regression test.",'
        '"path":"src/app.py","line":42}]}'
    )
    assert not review.passed
    finding = review.as_dict()["findings"][0]
    assert finding["severity"] == "high"
    assert finding["path"] == "src/app.py"
    assert finding["line"] == 42
    assert finding["evidence"].startswith("src/app.py:42")


@pytest.mark.parametrize(
    "payload",
    [
        '{"status":"pass","summary":"bad","findings":[{"severity":"low"}]}',
        '{"status":"findings","summary":"bad","findings":[]}',
        '{"status":"pass","summary":"bad","findings":null}',
        '{"status":"findings","summary":"bad","findings":[{"severity":"urgent","category":"x","message":"m","evidence":"e","rationale":"r","recommendation":"f"}]}',
        '{"status":"findings","summary":"bad","findings":[{"severity":"high","category":"x","message":"m","evidence":"e","rationale":"r","recommendation":"f","path":"../outside.py"}]}',
        '{"status":"findings","summary":"bad","findings":[{"severity":"high","category":"x","message":"m","evidence":"e","rationale":"r","recommendation":"f","line":true}]}',
    ],
)
def test_independent_review_rejects_invalid_or_unsafe_payloads(payload):
    with pytest.raises(IndependentReviewError):
        parse_independent_review(payload)


def test_review_instructions_require_evidence_and_no_scope_expansion():
    prompt = independent_review_instructions()
    assert "supplied source evidence" in prompt
    assert "expand scope" in prompt
    assert "Never claim a check passed" in prompt
