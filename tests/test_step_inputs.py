"""One table of what every step takes: `orchestrator/step_inputs.py`."""

import re
from pathlib import Path

import pytest
from test_cache_hash_version import _write_pinned_problem

from orchestrator import pipeline
from orchestrator.cache import compute_input_values
from orchestrator.spec import load_problem_spec
from orchestrator.step_inputs import (
    CONTEXT,
    INPUT,
    REWRITES,
    STEP_INPUTS,
    rules_table,
    run_files,
    select_inputs,
    step_dependencies,
    upstream_artifacts_of,
)
from orchestrator.step_order import GATE_STEPS, LLM_STEPS
from orchestrator.steps import tests_survivors
from orchestrator.steps.gates import LocalRun

RULES = Path(__file__).parent.parent / ".claude" / "rules" / "steps.md"


def test_the_table_has_every_step():
    assert set(STEP_INPUTS) == set(LLM_STEPS)


def test_the_rules_have_the_table_of_the_code():
    begin, end = "<!-- step-inputs: begin -->\n", "<!-- step-inputs: end -->"
    table = RULES.read_text(encoding="utf-8").partition(begin)[2].partition(end)[0]
    assert table == rules_table(), "update it: python -m orchestrator.step_inputs"


def test_a_part_missing_from_the_table_is_an_error():
    with pytest.raises(ValueError, match="'spec: statement.new_field' isn't in"):
        select_inputs("tests_plan", INPUT, {"statement": {"new_field": 1}})
    with pytest.raises(ValueError, match="'upstream: checker.cpp' isn't in"):
        select_inputs("tests_plan", INPUT, {}, {"checker.cpp": ""})


def test_input_and_context_split_what_the_step_sees():
    section = {"statement": {"formal_input_sketch": "n", "legend_sketch": "l"}, "empty": {}}
    upstream = {"constraints.yaml": "a: 1\n"}
    assert select_inputs("tests_plan", INPUT, section, upstream) == (
        {"statement": {"formal_input_sketch": "n"}, "empty": {}},
        upstream,
    )
    assert select_inputs("tests_plan", CONTEXT, section, upstream) == (
        {"statement": {"legend_sketch": "l"}},
        {},
    )


@pytest.mark.parametrize("interactive", [False, True])
def test_the_table_names_only_parts_that_exist(tmp_path, interactive):
    """A part of the table no step has any more is a leftover."""
    _write_pinned_problem(tmp_path, interactive=interactive)
    spec = load_problem_spec("p1", problems_dir=tmp_path)
    for step in LLM_STEPS:
        # Input that depends on the files the pinned problem doesn't have, or on the kind of
        # the problem.
        optional = re.compile(r"file: |spec: language$|interaction_sketch$|solutions/\*")
        upstream = {}
        module = pipeline._STEP_MODULES[step]
        try:
            pipeline._load_upstream(step, "p1", spec, upstream, tmp_path)
            if step == tests_survivors.STEP_NAME:
                upstream[tests_survivors.INPUTS_KEY]["survivors"] = [
                    {"name": "wa_cpp_x_y.cpp", "verdict": "wa", "code": "w"}
                ]
            names = set(compute_input_values(*module.hash_inputs("p1", spec, upstream)))
        except ValueError:  # not needed for this kind of problem
            assert step in ("checker_tests", "interactor_draft")
            continue
        if hasattr(module, "context_inputs"):
            names |= set(compute_input_values(*module.context_inputs("p1", spec, upstream)))
        for part in STEP_INPUTS[step]:
            if part.mode != REWRITES and not optional.search(part.selector):
                assert any(part.matches(name) for name in names), (step, part.selector)


def test_context_is_not_a_dependency():
    dependencies = step_dependencies()
    assert dependencies["solutions_ok"] == ("constraints_pick", "solutions_main")
    assert dependencies["solutions_slow"] == ("constraints_pick",)
    # Of the values `constraints_from_spec` writes the generators take none.
    assert "constraints_from_spec" not in dependencies["generators_draft"]
    assert "constraints_from_spec" in dependencies["tests_plan"]


def test_a_step_that_rewrites_a_file_reads_it_without_taking_it_as_input():
    assert upstream_artifacts_of("constraints_from_spec") == ["constraints.yaml"]
    assert step_dependencies()["constraints_from_spec"] == ("constraints_pick",)


def test_every_local_run_is_a_gate_with_the_steps_it_reports_to():
    for step in GATE_STEPS:
        gate = pipeline._STEP_MODULES[step]
        assert isinstance(gate, LocalRun)
        assert gate.STEP_NAME == step
        assert run_files(step)
        for revising in gate.revises:
            assert LLM_STEPS.index(revising) < LLM_STEPS.index(step)
            assert hasattr(pipeline._STEP_MODULES[revising], "forced_rerun_reason")
