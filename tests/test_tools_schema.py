import pytest
from kardecagent.llm.cleaner import extract_json_payload
from kardecagent.agent.tools_schema import ToolCallError, parse_tool_call
def test_valid(): assert parse_tool_call('{"tool":"read_file","arguments":{"path":"a.py"},"plan_step":1}').tool == 'read_file'
def test_unknown_tool():
    with pytest.raises(ToolCallError, match='unknown tool'): parse_tool_call('{"tool":"bad","arguments":{}}')
def test_missing_arg():
    with pytest.raises(ToolCallError, match='missing required'): parse_tool_call('{"tool":"read_file","arguments":{},"plan_step":1}')
def test_wrong_type():
    with pytest.raises(ToolCallError, match='must be str'): parse_tool_call('{"tool":"read_file","arguments":{"path":1},"plan_step":1}')
def test_unknown_arg():
    with pytest.raises(ToolCallError, match='unknown argument'): parse_tool_call('{"tool":"finish","arguments":{"reason":"ok","criteria_evidence":["done"],"x":1}}')
def test_invalid_json():
    with pytest.raises(ToolCallError, match='invalid JSON'): parse_tool_call('not json')
def test_fence_accepted():
    action = parse_tool_call('```json\n{"tool":"read_file","arguments":{"path":"a.py"},"plan_step":1}\n```')
    assert action.tool == 'read_file'

def test_validate_kind():
    assert parse_tool_call(
        '{"tool":"run_checks","arguments":{"kind":"validate"},"plan_step":1}'
    ).arguments["kind"] == "validate"


def test_invalid_check_kind():
    with pytest.raises(ToolCallError, match="must be one of"):
        parse_tool_call('{"tool":"run_checks","arguments":{"kind":"deploy"},"plan_step":1}')


def test_mutating_tool_requires_plan_step():
    with pytest.raises(ToolCallError, match="plan_step is required"):
        parse_tool_call('{"tool":"write_file","arguments":{"path":"a.txt","content":"x"}}')


def test_plan_step_is_parsed():
    action = parse_tool_call(
        '{"tool":"write_file","arguments":{"path":"a.txt","content":"x"},"plan_step":2}'
    )
    assert action.plan_step == 2


def test_invalid_plan_step():
    with pytest.raises(ToolCallError, match="positive integer"):
        parse_tool_call(
            '{"tool":"write_file","arguments":{"path":"a.txt","content":"x"},"plan_step":0}'
        )


def test_complete_step_schema():
    action = parse_tool_call(
        '{"tool":"complete_step","arguments":{"step":1,"evidence":"tests pass"},"plan_step":1}'
    )
    assert action.arguments["step"] == 1


def test_plan_change_tool():
    action = parse_tool_call(
        '{"tool":"request_plan_change","arguments":{"plan":{"summary":"new","steps":["one"],"validation":["test"],"risks":[],"completion_criteria":["done"]}}}'
    )
    assert action.tool == "request_plan_change"
    assert action.arguments["plan"]["steps"] == ["one"]


def test_finish_requires_completion_evidence():
    with pytest.raises(ToolCallError, match="criteria_evidence"):
        parse_tool_call('{"tool":"finish","arguments":{"reason":"ok"}}')


def test_finish_accepts_completion_evidence():
    action = parse_tool_call('{"tool":"finish","arguments":{"reason":"ok","criteria_evidence":["tests passed"]}}')
    assert action.arguments["criteria_evidence"] == ["tests passed"]


def test_tool_json_with_literal_newlines_inside_file_content():
    raw = '{"tool":"write_file","plan_step":1,"arguments":{"path":"loucura.py","content":"def main():\n    print(\'ola\')\n"}}'
    action = parse_tool_call(raw.replace("\\n", "\n"))
    assert action.arguments["content"] == "def main():\n    print('ola')\n"


def test_tool_json_with_literal_tabs_inside_file_content():
    raw = '{"tool":"write_file","plan_step":1,"arguments":{"path":"a.py","content":"def main():\tpass"}}'
    action = parse_tool_call(raw.replace("\\t", "\t"))
    assert action.arguments["content"] == "def main():\tpass"



def test_open_file_requires_approved_plan_step():
    with pytest.raises(ToolCallError, match="plan_step is required"):
        parse_tool_call('{"tool":"open_file","arguments":{"path":"src/main.py"}}')
    action = parse_tool_call('{"tool":"open_file","arguments":{"path":"src/main.py"},"plan_step":1}')
    assert action.tool == "open_file"
    assert action.arguments["path"] == "src/main.py"


def test_arguments_json_string_is_normalized_to_object():
    import json
    encoded = json.dumps({"path": "a.txt", "content": "hello"})
    raw = json.dumps({"tool": "write_file", "arguments": encoded, "plan_step": 1})
    action = parse_tool_call(raw)
    assert action.arguments == {"path": "a.txt", "content": "hello"}


def test_arguments_nested_object_is_unwrapped():
    action = parse_tool_call('{"tool":"read_file","arguments":{"arguments":{"path":"a.py"}},"plan_step":1}')
    assert action.arguments == {"path": "a.py"}


def test_non_object_arguments_reports_actual_type():
    with pytest.raises(ToolCallError, match="received list"):
        parse_tool_call('{"tool":"read_file","arguments":[], "plan_step":1}')


def test_new_filesystem_tools_require_plan_step_and_validate_types():
    with pytest.raises(ToolCallError, match="plan_step is required"):
        parse_tool_call('{"tool":"create_directory","arguments":{"path":"src/new"}}')
    action = parse_tool_call('{"tool":"replace_in_file","arguments":{"path":"a.py","find":"x","replace":"y","replace_all":true},"plan_step":1}')
    assert action.arguments["replace_all"] is True


def test_list_files_accepts_optional_path_argument():
    action = parse_tool_call('{"tool":"list_files","arguments":{"path":"src","limit":20},"plan_step":1}')
    assert action.arguments == {"path": "src", "limit": 20}


def test_git_mutations_require_plan_step_and_explicit_arguments():
    for tool, arguments in [
        ("git_push", {"remote": "origin"}),
        ("git_pull", {"remote": "origin"}),
        ("git_create_branch", {"branch": "feature/new"}),
        ("git_checkout", {"branch": "main"}),
        ("git_commit", {"message": "feat: change", "paths": ["src/app.py"]}),
        ("git_merge", {"branch": "feature/new"}),
        ("git_create_pr", {"title": "Feature"}),
        ("git_merge_pr", {"number": 12}),
        ("git_fetch", {"remote": "origin"}),
    ]:
        import json
        with pytest.raises(ToolCallError, match="plan_step is required"):
            parse_tool_call(json.dumps({"tool": tool, "arguments": arguments}))


def test_git_commit_requires_non_empty_relative_paths():
    import json
    with pytest.raises(ToolCallError, match="non-empty list"):
        parse_tool_call(json.dumps({
            "tool": "git_commit",
            "arguments": {"message": "feat: change", "paths": []},
            "plan_step": 1,
        }))
    with pytest.raises(ToolCallError, match="non-empty list"):
        parse_tool_call(json.dumps({
            "tool": "git_commit",
            "arguments": {"message": "feat: change", "paths": ["", 3]},
            "plan_step": 1,
        }))


def test_git_read_only_tools_do_not_require_plan_step():
    for tool in ("git_branches", "git_remotes", "git_pr_status", "git_status"):
        assert parse_tool_call('{"tool":"' + tool + '","arguments":{}}').tool == tool


def test_git_merge_pr_validates_merge_method():
    with pytest.raises(ToolCallError, match="method must be"):
        parse_tool_call('{"tool":"git_merge_pr","arguments":{"number":3,"method":"force"},"plan_step":1}')


def test_plan_inspection_tools_require_active_plan_step():
    import json
    for tool, arguments in (("read_file", {"path": "loucura.py"}),
                            ("list_files", {}),
                            ("search_files", {"query": "loucura"})):
        with pytest.raises(ToolCallError, match="plan_step is required"):
            parse_tool_call(json.dumps({"tool": tool, "arguments": arguments}))
        action = parse_tool_call(json.dumps({
            "tool": tool, "arguments": arguments, "plan_step": 1
        }))
        assert action.plan_step == 1



def test_missing_plan_step_is_bound_to_executor_active_step():
    action = parse_tool_call(
        '{"tool":"read_file","arguments":{"path":"loucura.py"}}',
        expected_plan_step=1,
    )
    assert action.plan_step == 1
    assert action.plan_step_inferred is True


def test_descriptive_plan_step_is_replaced_with_executor_active_step():
    action = parse_tool_call(
        '{"tool":"read_file","arguments":{"path":"loucura.py"},'
        '"plan_step":"read_file: loucura.py: Leia o conteúdo atual do arquivo."}',
        expected_plan_step=1,
    )
    assert action.plan_step == 1
    assert action.plan_step_inferred is True


def test_explicit_numeric_plan_step_is_never_rewritten():
    action = parse_tool_call(
        '{"tool":"read_file","arguments":{"path":"loucura.py"},"plan_step":2}',
        expected_plan_step=1,
    )
    assert action.plan_step == 2
    assert action.plan_step_inferred is False


def test_boolean_plan_step_is_not_recovered_as_missing():
    with pytest.raises(ToolCallError, match="positive integer"):
        parse_tool_call(
            '{"tool":"read_file","arguments":{"path":"loucura.py"},"plan_step":true}',
            expected_plan_step=1,
        )


def test_numeric_string_plan_step_preserves_explicit_step_number():
    action = parse_tool_call(
        '{"tool":"read_file","arguments":{"path":"loucura.py"},"plan_step":"2"}',
        expected_plan_step=1,
    )
    assert action.plan_step == 2
    assert action.plan_step_inferred is False


def test_zero_numeric_string_plan_step_is_rejected_not_inferred():
    with pytest.raises(ToolCallError, match="positive integer"):
        parse_tool_call(
            '{"tool":"read_file","arguments":{"path":"loucura.py"},"plan_step":"0"}',
            expected_plan_step=1,
        )


def test_contextual_code_search_requires_active_plan_step():
    import json
    with pytest.raises(ToolCallError, match="plan_step is required"):
        parse_tool_call(json.dumps({
            "tool": "search_code",
            "arguments": {"query": "context budget"},
        }))
    action = parse_tool_call(json.dumps({
        "tool": "search_code",
        "arguments": {"query": "context budget", "max_results": 5, "paths": ["src"]},
        "plan_step": 1,
    }))
    assert action.tool == "search_code"
    assert action.arguments["paths"] == ["src"]



def test_inspect_file_legacy_alias_maps_to_read_file():
    action = parse_tool_call(
        '{"tool":"inspect_file","arguments":{"path":"loucura.py",'
        '"expected_evidence":{"content":"untrusted model claim"}}, "plan_step":1}'
    )
    assert action.tool == "read_file"
    assert action.arguments == {"path": "loucura.py"}


def test_unknown_tool_is_still_rejected_after_alias_normalization():
    with pytest.raises(ToolCallError, match="unknown tool: arbitrary_file_reader"):
        parse_tool_call('{"tool":"arbitrary_file_reader","arguments":{},"plan_step":1}')


def test_github_repository_search_tool_schema():
    action = parse_tool_call('{"tool":"search_github_repositories","arguments":{"query":"headless browser","max_results":5}}')
    assert action.tool == "search_github_repositories"
    assert action.arguments == {"query": "headless browser", "max_results": 5}
