from kardecagent.llm.model_capabilities import ModelCapabilityProfile


def test_profile_extracts_only_capabilities_reported_by_ollama():
    profile = ModelCapabilityProfile.from_ollama_show("local-model", {
        "details": {
            "family": "qwen",
            "parameter_size": "4B",
            "quantization_level": "Q4_K_M",
        },
        "model_info": {"qwen.context_length": 32768},
        "capabilities": ["tools", "vision", "completion"],
    })

    assert profile.family == "qwen"
    assert profile.parameter_billions == 4
    assert profile.quantization == "Q4_K_M"
    assert profile.context_window == 32768
    assert profile.tool_calling is True
    assert profile.vision is True
    assert profile.embeddings is False
    assert profile.structured_output is None
    assert "tool_calling" not in profile.strengths
    assert dict(profile.evidence)["capabilities"] == "ollama_api_show"


def test_profile_keeps_missing_capabilities_unknown_instead_of_false():
    profile = ModelCapabilityProfile.from_ollama_show("unknown-model", {
        "details": {},
        "model_info": {},
    })

    assert profile.tool_calling is None
    assert profile.vision is None
    assert profile.embeddings is None
    assert profile.context_window is None
    assert profile.parameter_billions is None
    assert profile.metadata_available is True


def test_unknown_profile_does_not_infer_from_model_name():
    profile = ModelCapabilityProfile.unknown("qwen3.5:4b")

    assert profile.family is None
    assert profile.parameter_billions is None
    assert profile.tool_calling is None
    assert profile.metadata_available is False


def test_profile_normalizes_capabilities_and_rejects_invalid_metadata():
    profile = ModelCapabilityProfile.from_ollama_show("m", {
        "details": {"parameter_size": "4B", "quantization_level": " Q5_K_M "},
        "model_info": {"x.context_length": True, "y.context_length": -1},
        "capabilities": [" Tools ", "", None, "VISION", "tools"],
    })

    assert profile.capabilities == ("tools", "vision")
    assert profile.context_window is None
    assert profile.quantization == "Q5_K_M"
    assert profile.tool_calling is True
    assert profile.vision is True


def test_profile_serialization_is_json_friendly():
    profile = ModelCapabilityProfile.from_ollama_show("m", {"capabilities": ["tools"]})
    payload = profile.as_dict()

    assert payload["model"] == "m"
    assert payload["strengths"] == []
    assert payload["tool_calling"] is True
    assert payload["evidence"]["capabilities"] == "ollama_api_show"
