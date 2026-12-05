import pytest

from kardecagent.llm.task_capabilities import TaskCapabilityAnalyzer


def test_analyzer_classifies_task_type_without_using_model_identity():
    result = TaskCapabilityAnalyzer.analyze([
        {"role": "user", "content": "Corrija o bug no arquivo agent.py e adicione testes."}
    ])

    assert result.task_type == "debugging"
    assert result.confidence == "medium"
    assert result.requirements.tool_calling is None
    assert result.requirements.vision is None
    assert result.requirements.min_context_window > result.estimated_prompt_tokens


def test_analyzer_detects_tool_calling_from_supplied_tool_schema():
    result = TaskCapabilityAnalyzer.analyze(
        [{"role": "user", "content": "Leia o arquivo README."}],
        tools=[{"type": "function", "function": {"name": "read_file"}}],
    )

    assert result.requirements.tool_calling is True
    assert "tool_schema_supplied" in result.signals
    assert result.confidence == "high"


def test_analyzer_detects_image_payload_as_vision_requirement():
    result = TaskCapabilityAnalyzer.analyze([{
        "role": "user",
        "content": [
            {"type": "text", "text": "Descreva esta imagem."},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}},
        ],
    }])

    assert result.requirements.vision is True
    assert "image_payload_detected" in result.signals


def test_analyzer_detects_structured_output_protocol():
    result = TaskCapabilityAnalyzer.analyze([{
        "role": "system",
        "content": "KARDECAGENT_TOOL_JSON return valid JSON only",
    }])

    assert result.requirements.structured_output is True
    assert "structured_output_protocol" in result.signals


def test_analyzer_does_not_infer_capabilities_from_model_or_task_words():
    result = TaskCapabilityAnalyzer.analyze([{
        "role": "user",
        "content": "Use o modelo qwen-coder-32b e faça uma revisão.",
    }])

    assert result.requirements.tool_calling is None
    assert result.requirements.vision is None
    assert result.requirements.structured_output is None


@pytest.mark.parametrize("output_reserve", [0, -1, True, 1.5])
def test_analyzer_rejects_invalid_output_reserve(output_reserve):
    with pytest.raises(ValueError, match="output_reserve"):
        TaskCapabilityAnalyzer.analyze(
            [{"role": "user", "content": "hello"}],
            output_reserve=output_reserve,
        )



def test_explicit_core_task_metadata_overrides_lexical_heuristics():
    result = TaskCapabilityAnalyzer.analyze([
        {"role": "system", "content": "planning phase", "kardecagent_task_type": "planning"},
        {"role": "user", "content": "Corrija o bug no arquivo agent.py."},
    ])

    assert result.task_type == "planning"
    assert result.confidence == "high"
    assert "task_type:planning:explicit_metadata" in result.signals


def test_analyzer_does_not_count_image_base64_as_text_context():
    prompt = "Descreva esta imagem."
    small = TaskCapabilityAnalyzer.analyze([{
        "role": "user",
        "content": [{"type": "text", "text": prompt}, {"type": "image", "data": "A" * 1000}],
    }])
    large = TaskCapabilityAnalyzer.analyze([{
        "role": "user",
        "content": [{"type": "text", "text": prompt}, {"type": "image", "data": "A" * 500_000}],
    }])

    assert small.requirements.vision is True
    assert small.estimated_prompt_tokens == large.estimated_prompt_tokens



def test_tool_schema_uses_native_tool_capability_without_requiring_json_schema_mode():
    result = TaskCapabilityAnalyzer.analyze(
        [
            {"role": "system", "content": "KARDECAGENT_TOOL_JSON Return one executable JSON action."},
            {"role": "user", "content": "Create a calculator in loucura.py."},
        ],
        tools=[{"type": "function", "function": {"name": "write_file"}}],
    )

    assert result.requirements.tool_calling is True
    assert result.requirements.structured_output is None
    assert "tool_schema_supplied" in result.signals
    assert "tool_json_fallback_protocol" in result.signals
    assert "structured_output_protocol" not in result.signals


def test_explicit_response_format_remains_a_structured_output_requirement_with_tools():
    result = TaskCapabilityAnalyzer.analyze(
        [
            {"role": "system", "content": "Use response_format=json_schema for this response."},
            {"role": "user", "content": "Return the report."},
        ],
        tools=[{"type": "function", "function": {"name": "read_file"}}],
    )

    assert result.requirements.tool_calling is True
    assert result.requirements.structured_output is True
