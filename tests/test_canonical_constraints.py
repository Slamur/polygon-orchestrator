"""The canonical form of `constraints.yaml` in the steps' input hashes: only its values."""

import pytest
from test_cache_hash_version import _step_input_hashes, _write_pinned_problem

from orchestrator import pipeline
from orchestrator.spec import load_problem_spec
from orchestrator.step_order import GATE_STEPS, LLM_STEPS
from orchestrator.steps.base import canonical_constraints, input_file_hashes

# The same values as `_PINNED_CONSTRAINTS`: other comments, key order and formatting.
REFORMATTED = """\
# another comment
limits:
  memory_limit_mb: 256
  time_limit_seconds: 2
test_groups:
  - feedback_policy: icpc
    points: 40
    name: '1'
    variables:
      N:
        max: 10
  - points_policy: complete_group  # why
    dependencies:
      - "1"
    points: 60
    name: "2"

variables:
  K:
    max: 2*N
    min: 0
  N:
    max: 100000
    min: 1
problem_id: valid-spec
"""


def _hashes(problems_dir):
    """The input hash of every step, the local runs included."""
    hashes = _step_input_hashes(problems_dir, False)
    spec = load_problem_spec("p1", problems_dir=problems_dir)
    for step_name in LLM_STEPS:
        if step_name in GATE_STEPS:
            upstream = {}
            pipeline._load_upstream(step_name, "p1", spec, upstream, problems_dir)
            module = pipeline._STEP_MODULES[step_name]
            hashes[step_name] = module.compute_input_hash("p1", spec, upstream)
    return hashes


@pytest.fixture
def constraints(problems_dir):
    _write_pinned_problem(problems_dir, interactive=False)
    return problems_dir / "p1" / "authoring" / "constraints.yaml"


def test_comments_key_order_and_formatting_keep_every_hash(problems_dir, constraints):
    before = _hashes(problems_dir)
    constraints.write_text(REFORMATTED, encoding="utf-8")
    assert _hashes(problems_dir) == before


def _changed(problems_dir, constraints, old, new):
    before = _hashes(problems_dir)
    text = constraints.read_text(encoding="utf-8")
    assert old in text
    constraints.write_text(text.replace(old, new), encoding="utf-8")
    after = _hashes(problems_dir)
    return {step for step in before if before[step] != after[step]}


def test_a_value_changes_the_hashes(problems_dir, constraints):
    changed = _changed(problems_dir, constraints, "max: 100000", "max: 200000")
    assert changed == {
        "tests_plan",
        "tests_plan_from_design",
        "generators_draft",
        "test_script_draft",
        "solutions_main",
        "solutions_ok",
        "solutions_slow",
        "solutions_wrong",
        "solutions_groups",
        "checker_tests",
        "tests_survivors",
        *GATE_STEPS,
    }


def test_limits_change_only_the_local_runs(problems_dir, constraints):
    changed = _changed(problems_dir, constraints, "time_limit_seconds: 2", "time_limit_seconds: 3")
    assert changed == {"limits_from_constraints", *GATE_STEPS}


@pytest.mark.parametrize("text", ["a: [1", "just a text", "- 1\n"])
def test_text_that_is_not_a_mapping_stays_as_is(text):
    assert canonical_constraints(text) == text


def test_keys_of_different_types():
    assert canonical_constraints("groups: {1: a, b: c}") == canonical_constraints(
        "groups: {b: c, 1: a}"
    )


def test_input_file_hashes_skip_missing_files(tmp_path):
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    assert list(input_file_hashes(tmp_path, [tmp_path / "a.txt", tmp_path / "b"])) == ["a.txt"]
