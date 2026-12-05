from kardecagent.agent.loop import _deterministic_literal_remove_operation


def test_numeric_line_range_prepares_exact_fingerprint_bound_removal(tmp_path):
    target = tmp_path / "loucura.py"
    target.write_text('a = 5+5\nprint(a)\nprint("kardec")\nprint("kaka")\n', encoding="utf-8")

    operation = _deterministic_literal_remove_operation(
        tmp_path, "apague as linhas 3 e 4 do arquivo loucura.py", "loucura.py"
    )

    assert operation is not None
    assert operation["kind"] == "remove_lines"
    assert operation["start_line"] == 3
    assert operation["end_line"] == 4
    assert operation["expected_lines"] == ['print("kardec")', 'print("kaka")']
    assert len(operation["expected_sha256"]) == 64


def test_numeric_line_range_rejects_out_of_bounds_and_reversed_ranges(tmp_path):
    target = tmp_path / "loucura.py"
    target.write_text("one\ntwo\nthree\n", encoding="utf-8")

    assert _deterministic_literal_remove_operation(
        tmp_path, "apague as linhas 3 e 5 do arquivo loucura.py", "loucura.py"
    ) is None
    assert _deterministic_literal_remove_operation(
        tmp_path, "apague as linhas 3-2 do arquivo loucura.py", "loucura.py"
    ) is None
