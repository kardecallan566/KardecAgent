import pytest

from kardecagent.agent.plan import ExecutionPlan, PlanError, PlanTracker, parse_plan


def test_parse_plan():
    plan = parse_plan(
        '{"summary":"Create a site","steps":["Create HTML","Create CSS"],'
        '"validation":["Validate HTML"],"risks":["No browser automation yet"],'
        '"completion_criteria":["result is correct"]}'
    )
    assert plan.summary == "Create a site"
    assert plan.steps == ["Create HTML", "Create CSS"]
    assert plan.completion_criteria == ["result is correct"]
    assert [item["intent"] for item in plan.as_dict()["step_semantics"]] == [
        "implementation", "implementation"
    ]
    assert "[IMPLEMENTATION]" in plan.format_for_review()
    assert "Evidência esperada:" in plan.format_for_review()


def test_invalid_plan():
    with pytest.raises(PlanError, match="non-empty list"):
        parse_plan('{"summary":"x","steps":[],"validation":[],"completion_criteria":["x"]}')


def test_plan_tracker_enforces_sequential_steps():
    tracker = PlanTracker(
        ExecutionPlan("x", ["one", "two"], ["validate"])
    )
    assert tracker.current_step == 1
    tracker.start(1)
    tracker.complete(1)
    assert tracker.current_step == 2
    assert tracker.status() == ["completed", "in_progress"]
    with pytest.raises(PlanError, match="active plan step"):
        tracker.start(1)
    tracker.start(2)
    tracker.complete(2)
    assert tracker.completed
    assert tracker.as_dict()["current_step"] is None


def test_completion_criteria_are_required():
    with pytest.raises(PlanError, match="completion_criteria"):
        parse_plan('{"summary":"x","steps":["one"],"validation":[]}')


def test_plan_tracker_can_resume_from_step():
    plan = ExecutionPlan("x", ["one", "two", "three"], ["validate"])
    tracker = PlanTracker.resume_from(plan, 3)
    assert tracker.current_step == 3
    assert tracker.completed_steps == [1, 2]
    assert tracker.started_steps == [1, 2]
    assert tracker.status() == ["completed", "completed", "in_progress"]


def test_plan_tracker_rejects_invalid_resume_step():
    plan = ExecutionPlan("x", ["one"], ["validate"])
    with pytest.raises(PlanError, match="resume step"):
        PlanTracker.resume_from(plan, 3)


def test_parse_plan_recovers_from_missing_commas():
    malformed = """```json
{
  "summary": "Build game page",
  "steps": [
    "1. Define layout"
    "2. Choose CSS framework"
    "3. Create HTML"
  ],
  "validation": [
    "Visual check"
    "Browser test"
  ],
  "risks": [
    "CSS conflict"
  ],
  "completion_criteria": [
    "HTML exists"
    "Page looks good"
  ]
}
```"""
    plan = parse_plan(malformed)
    assert plan.summary == "Build game page"
    assert len(plan.steps) == 3
    assert len(plan.validation) == 2
    assert len(plan.completion_criteria) == 2


def test_parse_plan_handles_dict_elements():
    raw = """{
      "summary": "Create game page",
      "steps": [
        {"step": "Step 1", "description": "Set up files"},
        {"step": "Step 2", "description": "Add CSS styles"}
      ],
      "validation": [
        {"method": "Browser check", "description": "Open in Chrome"}
      ],
      "risks": [
        {"risk": "Compatibility", "mitigation": "Use standard CSS"}
      ],
      "completion_criteria": [
        {"criteria": "HTML page renders correctly", "method": "Visual inspection"}
      ]
    }"""
    plan = parse_plan(raw)
    assert plan.summary == "Create game page"
    assert len(plan.steps) == 2
    assert "Step 1: Set up files" in plan.steps[0]
    assert "Step 2: Add CSS styles" in plan.steps[1]
    assert "Browser check: Open in Chrome" in plan.validation[0]
    assert "Compatibility: Use standard CSS" in plan.risks[0]
    assert "HTML page renders correctly: Visual inspection" in plan.completion_criteria[0]



def test_plan_tracker_rejects_boolean_resume_and_step_values():
    plan = ExecutionPlan("x", ["one", "two"], ["validate"])
    with pytest.raises(PlanError, match="integer"):
        PlanTracker.resume_from(plan, True)

    tracker = PlanTracker(plan)
    assert tracker.can_start(1) is True
    assert tracker.can_start(True) is False
    with pytest.raises(PlanError, match="active plan step"):
        tracker.complete(True)


def test_parse_plan_preserves_deterministic_remove_line_operation():
    import json

    operation = {
        "kind": "remove_line",
        "path": "loucura.py",
        "line": 'print("kardec")',
        "line_index": 2,
        "expected_sha256": "a" * 64,
    }
    payload = {
        "summary": "Remove one exact line",
        "steps": ["Inspect file", "Remove the selected line and read it back"],
        "validation": ["Verify line is absent"],
        "risks": [],
        "completion_criteria": ["The exact line was removed"],
        "deterministic_operation": operation,
    }

    plan = parse_plan(json.dumps(payload, ensure_ascii=False))

    assert plan.deterministic_operation == operation


def test_parse_plan_rejects_boolean_remove_line_index():
    import json

    payload = {
        "summary": "Remove one exact line",
        "steps": ["Inspect file", "Remove the selected line"],
        "validation": ["Verify file"],
        "risks": [],
        "completion_criteria": ["The line was removed"],
        "deterministic_operation": {
            "kind": "remove_line",
            "path": "loucura.py",
            "line": 'print("kardec")',
            "line_index": True,
            "expected_sha256": "a" * 64,
        },
    }

    with pytest.raises(PlanError, match="unsupported values"):
        parse_plan(json.dumps(payload, ensure_ascii=False))


def test_parse_plan_preserves_deterministic_python_symbol_removal():
    import json

    operation = {
        "kind": "remove_python_symbol",
        "path": "loucura.py",
        "symbol_name": "apagar",
        "symbol_kind": "function",
        "start_line": 4,
        "end_line": 6,
        "original_span": "def apagar():\n    return 2\n",
        "expected_sha256": "b" * 64,
    }
    payload = {
        "summary": "Remove function apagar",
        "steps": ["Inspect file", "Remove AST function and parse the result"],
        "validation": ["Parse Python syntax"],
        "risks": [],
        "completion_criteria": ["Function removed and syntax valid"],
        "deterministic_operation": operation,
    }

    plan = parse_plan(json.dumps(payload, ensure_ascii=False))

    assert plan.deterministic_operation == operation


def test_parse_plan_rejects_invalid_python_symbol_range():
    import json

    payload = {
        "summary": "Remove function apagar",
        "steps": ["Inspect file", "Remove function"],
        "validation": ["Parse Python syntax"],
        "risks": [],
        "completion_criteria": ["Function removed"],
        "deterministic_operation": {
            "kind": "remove_python_symbol",
            "path": "loucura.py",
            "symbol_name": "apagar",
            "symbol_kind": "function",
            "start_line": 8,
            "end_line": 3,
            "original_span": "def apagar():\n    pass\n",
            "expected_sha256": "b" * 64,
        },
    }

    with pytest.raises(PlanError, match="unsupported values"):
        parse_plan(json.dumps(payload, ensure_ascii=False))


def test_parse_plan_preserves_deterministic_python_symbol_replacement():
    import json

    operation = {
        "kind": "replace_python_symbol",
        "path": "loucura.py",
        "symbol_name": "greet",
        "symbol_kind": "function",
        "start_line": 1,
        "end_line": 2,
        "original_span": "def greet():\n    return 'old'\n",
        "replacement_span": "def greet():\n    return 'new'\n",
        "expected_sha256": "c" * 64,
    }
    payload = {
        "summary": "Replace greet",
        "steps": ["Inspect file", "Replace the exact AST function"],
        "validation": ["Parse Python syntax"],
        "risks": [],
        "completion_criteria": ["New function is present and valid"],
        "deterministic_operation": operation,
    }

    plan = parse_plan(json.dumps(payload, ensure_ascii=False))

    assert plan.deterministic_operation == operation


def test_parse_plan_preserves_deterministic_python_symbol_insertion():
    import json

    operation = {
        "kind": "insert_python_symbol",
        "path": "loucura.py",
        "symbol_name": "nova",
        "symbol_kind": "function",
        "anchor_name": "anchor",
        "position": "before",
        "insert_at_line": 0,
        "inserted_block": "def nova():\n    return 2",
        "expected_sha256": "d" * 64,
    }
    payload = {
        "summary": "Insert nova before anchor",
        "steps": ["Inspect file", "Insert exact AST symbol before anchor"],
        "validation": ["Parse Python syntax"],
        "risks": [],
        "completion_criteria": ["New symbol exists and syntax is valid"],
        "deterministic_operation": operation,
    }

    plan = parse_plan(json.dumps(payload, ensure_ascii=False))

    assert plan.deterministic_operation == operation


def test_deterministic_python_replacement_review_shows_exact_before_and_after():
    plan = ExecutionPlan(
        "Replace greet",
        ["Inspect", "Replace greet"],
        ["Parse Python syntax"],
        completion_criteria=["New definition is present"],
        deterministic_operation={
            "kind": "replace_python_symbol",
            "path": "src/app.py",
            "symbol_name": "greet",
            "symbol_kind": "function",
            "start_line": 2,
            "end_line": 3,
            "original_span": "def greet():\n    return 'old'\n",
            "replacement_span": "def greet():\n    return 'new'\n",
            "expected_sha256": "a" * 64,
        },
    )

    preview = plan.format_for_review()

    assert "Prévia da alteração (somente o trecho afetado):" in preview
    assert "--- a/src/app.py" in preview
    assert "+++ b/src/app.py" in preview
    assert "-    return 'old'" in preview
    assert "+    return 'new'" in preview


def test_deterministic_python_insertion_review_shows_anchor_and_inserted_block():
    plan = ExecutionPlan(
        "Insert helper",
        ["Inspect", "Insert helper"],
        ["Parse Python syntax"],
        completion_criteria=["Helper is present"],
        deterministic_operation={
            "kind": "insert_python_symbol",
            "path": "src/app.py",
            "symbol_name": "helper",
            "symbol_kind": "function",
            "anchor_name": "main",
            "position": "before",
            "insert_at_line": 0,
            "inserted_block": "def helper():\n    return 1",
            "expected_sha256": "b" * 64,
        },
    )

    preview = plan.format_for_review()

    assert "@@ before function main @@" in preview
    assert "+def helper():" in preview
    assert "+    return 1" in preview


def test_deterministic_removal_review_marks_only_removed_source():
    plan = ExecutionPlan(
        "Remove obsolete",
        ["Inspect", "Remove obsolete"],
        ["Parse Python syntax"],
        completion_criteria=["Obsolete definition is absent"],
        deterministic_operation={
            "kind": "remove_python_symbol",
            "path": "src/app.py",
            "symbol_name": "obsolete",
            "symbol_kind": "function",
            "start_line": 4,
            "end_line": 5,
            "original_span": "def obsolete():\n    pass\n",
            "expected_sha256": "c" * 64,
        },
    )

    preview = plan.format_for_review()

    assert "@@ linhas 4-5 @@" in preview
    assert "-def obsolete():" in preview
    assert "-    pass" in preview


def test_batch_write_files_plan_requires_exact_original_snapshot_and_unique_paths():
    import hashlib
    first = "value = 1\n"
    second = "value = 2\n"
    payload = {
        "summary": "Update two modules",
        "steps": ["Inspect both files", "Apply coordinated replacements"],
        "validation": ["Read back both files"],
        "completion_criteria": ["Both files contain the approved replacements"],
        "deterministic_operation": {
            "kind": "batch_write_files",
            "files": [
                {
                    "path": "one.py", "original_content": first,
                    "content": "value = 10\n",
                    "expected_sha256": hashlib.sha256(first.encode()).hexdigest(),
                },
                {
                    "path": "two.py", "original_content": second,
                    "content": "value = 20\n",
                    "expected_sha256": hashlib.sha256(second.encode()).hexdigest(),
                },
            ],
        },
    }
    import json
    plan = parse_plan(json.dumps(payload))
    preview = plan.format_for_review()
    assert "Arquivo: one.py" in preview
    assert "-value = 1" in preview
    assert "+value = 10" in preview
    assert "Arquivo: two.py" in preview
    assert "+value = 20" in preview

    payload["deterministic_operation"]["files"][0]["expected_sha256"] = "0" * 64
    with pytest.raises(PlanError, match="unsupported values"):
        parse_plan(json.dumps(payload))


def test_batch_write_files_plan_rejects_duplicate_paths():
    import hashlib
    import json
    original = "x = 1\n"
    item = {
        "path": "same.py", "original_content": original, "content": "x = 2\n",
        "expected_sha256": hashlib.sha256(original.encode()).hexdigest(),
    }
    payload = {
        "summary": "Update duplicate",
        "steps": ["Inspect", "Update"],
        "validation": ["Read back"],
        "completion_criteria": ["Both edits verified"],
        "deterministic_operation": {"kind": "batch_write_files", "files": [item, item]},
    }
    with pytest.raises(PlanError, match="unsupported values"):
        parse_plan(json.dumps(payload))



def test_batch_write_files_plan_accepts_one_approval_gated_replacement():
    import hashlib
    import json

    original = 'a = 5+5\nprint(a)\n'
    replacement = 'def calcular(a, b):\n    return a + b\n'
    payload = {
        "summary": "Replace loucura.py with a calculator",
        "steps": ["Inspect loucura.py", "Replace the complete file and read it back"],
        "validation": ["Compile loucura.py", "Read back exact content"],
        "completion_criteria": ["The file contains the approved calculator"],
        "deterministic_operation": {
            "kind": "batch_write_files",
            "files": [{
                "path": "loucura.py",
                "original_content": original,
                "content": replacement,
                "expected_sha256": hashlib.sha256(original.encode("utf-8")).hexdigest(),
            }],
        },
    }

    plan = parse_plan(json.dumps(payload, ensure_ascii=False))

    assert plan.deterministic_operation["kind"] == "batch_write_files"
    assert len(plan.deterministic_operation["files"]) == 1
    preview = plan.format_for_review()
    assert "-a = 5+5" in preview
    assert "+def calcular(a, b):" in preview


def test_batch_write_files_plan_rejects_one_file_with_incorrect_fingerprint():
    import json

    payload = {
        "summary": "Replace one file",
        "steps": ["Inspect", "Replace"],
        "validation": ["Read back"],
        "completion_criteria": ["File is replaced"],
        "deterministic_operation": {
            "kind": "batch_write_files",
            "files": [{
                "path": "loucura.py",
                "original_content": "old\n",
                "content": "new\n",
                "expected_sha256": "0" * 64,
            }],
        },
    }

    with pytest.raises(PlanError, match="unsupported values"):
        parse_plan(json.dumps(payload))


