import json

import pytest

from kardecagent.llm.file_context_optimizer import FileContextOptimizer


def test_small_file_read_returns_exact_original_content():
    source = "def answer():\n    return 42\n"

    assert FileContextOptimizer.read("small.py", source) == source


def test_large_python_file_returns_outline_and_explicit_truncation():
    source = (
        '"""Example module."""\n'
        "import os\n\n"
        "def first():\n    return 1\n\n"
        + ("# filler line\n" * 900)
        + "class Important:\n    def run(self):\n        return True\n"
    )

    result = json.loads(FileContextOptimizer.read("large.py", source))

    assert result["kind"] == "large_file_outline"
    assert result["truncated"] is True
    assert result["returned_full_content"] is False
    assert result["total_lines"] == len(source.splitlines())
    assert "import os" in result["imports"]
    assert any(item["name"] == "Important.run" for item in result["symbols"])
    assert "Do not infer omitted" in result["notice"]


def test_targeted_line_read_returns_exact_requested_range():
    source = "\n".join(f"line {index}" for index in range(1, 21))

    result = FileContextOptimizer.read("large.txt", source, start_line=5, end_line=8)

    assert result.endswith("line 5\nline 6\nline 7\nline 8")
    assert "linhas 5-8 de 20" in result


def test_symbol_read_returns_python_symbol_body():
    source = (
        "def alpha():\n    return 1\n\n"
        "def beta():\n    value = 2\n    return value\n"
    )

    result = FileContextOptimizer.read("module.py", source, symbol="beta")

    assert "símbolo beta" in result
    assert "def beta():" in result
    assert "return value" in result


def test_symbol_read_reports_missing_symbol_without_dumping_file():
    source = "def alpha():\n    return 1\n"

    result = json.loads(FileContextOptimizer.read("module.py", source, symbol="missing"))

    assert result["found"] is False
    assert result["symbol"] == "missing"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"start_line": 0, "end_line": 2},
        {"start_line": 4, "end_line": 2},
        {"start_line": True, "end_line": 2},
    ],
)
def test_line_range_rejects_invalid_bounds(kwargs):
    with pytest.raises(ValueError):
        FileContextOptimizer.read("module.py", "a\nb\nc\n", **kwargs)


def test_large_javascript_file_extracts_declarations():
    source = (
        "import React from 'react';\n"
        + ("// filler\n" * 800)
        + "export function Dashboard() { return null; }\n"
        + "export const useData = () => [];\n"
    )

    result = json.loads(FileContextOptimizer.read("Dashboard.tsx", source))

    assert "import React from 'react';" in result["imports"]
    names = {item["name"] for item in result["symbols"]}
    assert {"Dashboard", "useData"} <= names
