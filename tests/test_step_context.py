"""A step's input (hashed, a change reruns the step) and context (only seen by the model):
CLAUDE.md, "Core principles"."""

from unittest.mock import patch

import pytest
from test_cache_hash_version import _write_pinned_problem
from test_pipeline import (
    _accept,
    _edit_legend,
    _fake_call_model,
    _run,
    _statuses,
    spec_file,  # noqa: F401 — a fixture
)

from orchestrator import pipeline
from orchestrator.cache import compute_input_values
from orchestrator.spec import load_problem_spec
from orchestrator.steps import base, tests_survivors

LEGEND = "There's a graph of cities"
FORMAT = "Given an undirected weighted graph"

MODEL_STEPS = [
    "constraints_pick",
    "validator_tests",
    "tests_plan",
    "generators_draft",
    "solutions_main",
    "solutions_ok",
    "solutions_slow",
    "solutions_wrong",
    "solutions_groups",
    "tests_survivors",
    "checker_tests",
]


def _parts(problems_dir, step_name):
    """`(input hash, input parts, context parts)` of the step on the pinned problem."""
    spec = load_problem_spec("p1", problems_dir=problems_dir)
    upstream = {}
    pipeline._load_upstream(step_name, "p1", spec, upstream, problems_dir)
    if step_name == tests_survivors.STEP_NAME:
        upstream[tests_survivors.INPUTS_KEY]["survivors"] = [
            {"name": "wa_cpp_x_y.cpp", "verdict": "wa", "code": "w"}
        ]
    module = pipeline._STEP_MODULES[step_name]
    return (
        module.compute_input_hash("p1", spec, upstream),
        compute_input_values(*module.hash_inputs("p1", spec, upstream)),
        compute_input_values(*module.context_inputs("p1", spec, upstream)),
    )


def _edit(problems_dir, name, old, new):
    path = problems_dir / "p1" / name
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _changes(problems_dir, step_name, edit):
    """Whether the edit changes the step's input hash and its context."""
    _write_pinned_problem(problems_dir, interactive=step_name == "interactor_draft")
    before = _parts(problems_dir, step_name)
    _edit(problems_dir, *edit)
    after = _parts(problems_dir, step_name)
    return before[0] != after[0], before[2] != after[2]


SPEC = "authoring/spec.yaml"


@pytest.mark.parametrize("step_name", [*MODEL_STEPS, "interactor_draft"])
def test_example_input_is_context(problems_dir, step_name):
    assert _changes(problems_dir, step_name, (SPEC, "2 3 3", "2 3 4")) == (False, True)


@pytest.mark.parametrize("step_name", [*MODEL_STEPS, "interactor_draft"])
def test_input_format_is_input(problems_dir, step_name):
    changed, _ = _changes(problems_dir, step_name, (SPEC, FORMAT, "Given a graph"))
    assert changed


@pytest.mark.parametrize("step_name", MODEL_STEPS)
def test_legend_is_never_input(problems_dir, step_name):
    seen = step_name not in {"constraints_pick", "validator_tests", "generators_draft"}
    assert _changes(problems_dir, step_name, (SPEC, LEGEND, "Edited")) == (False, seen)


@pytest.mark.parametrize("old, new", [(LEGEND, "Edited"), ("2 3 3", "2 3 4"), ("  8\n", "  9\n")])
def test_statement_draft_takes_everything_as_input(problems_dir, old, new):
    _write_pinned_problem(problems_dir, interactive=False)
    module = pipeline._STEP_MODULES["statement_draft"]

    def input_hash():
        return module.compute_input_hash("p1", load_problem_spec("p1", problems_dir=problems_dir))

    before = input_hash()
    _edit(problems_dir, SPEC, old, new)
    assert input_hash() != before


MAIN = "solutions/ma_cpp_main_x.cpp"
OK = "solutions/ok_py_main_x.py"


@pytest.mark.parametrize(
    "step_name, file, expected",
    [
        ("solutions_ok", MAIN, (True, False)),
        ("solutions_slow", MAIN, (False, True)),
        ("solutions_wrong", MAIN, (False, True)),
        ("solutions_groups", MAIN, (False, True)),
        ("tests_survivors", MAIN, (False, True)),
        ("solutions_slow", OK, (False, True)),
        ("solutions_wrong", OK, (False, True)),
        ("validator_tests", "validator.cpp", (False, True)),
        ("checker_tests", "checker.cpp", (False, True)),
    ],
)
def test_checked_code_is_context(problems_dir, step_name, file, expected):
    old = "print(1)" if file == OK else "main()"
    assert _changes(problems_dir, step_name, (file, old, old + "  ")) == expected


def test_validator_tests_read_only_the_validator_section(problems_dir):
    constraints = "authoring/constraints.yaml"
    step = "validator_tests"
    _write_pinned_problem(problems_dir, interactive=False)
    _edit(problems_dir, constraints, "limits:\n", "validator:\n  checks: [a]\nlimits:\n")
    before = _parts(problems_dir, step)[0]
    _edit(problems_dir, constraints, "max: 10}", "max: 11}")
    assert _parts(problems_dir, step)[0] == before
    _edit(problems_dir, constraints, "checks: [a]", "checks: [a, b]")
    changed = _parts(problems_dir, step)[0]
    assert changed != before
    # A new group needs a VALID test, even if the validator has nothing special for it.
    _edit(problems_dir, constraints, "validator:\n", '  - {name: "3", points: 1}\nvalidator:\n')
    assert _parts(problems_dir, step)[0] != changed


def test_input_and_context_split_the_whole_statement_section(problems_dir):
    _write_pinned_problem(problems_dir, interactive=True)
    spec = load_problem_spec("p1", problems_dir=problems_dir)
    sections = {"statement": base.statement_io_section(spec, include_output_and_legend=True)}
    parts = [
        set(split(sections)["statement"]) for split in (base.input_sections, base.context_sections)
    ]
    assert parts[0] | parts[1] == set(sections["statement"])
    assert not parts[0] & parts[1]


@pytest.fixture
def generated(spec_file, tmp_path):  # noqa: F811
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)
    return problems_dir


def test_status_names_the_changed_context_of_a_cache_hit(generated, spec_file):  # noqa: F811
    assert _statuses(generated)["tests_plan"].detail == ""
    _edit_legend(spec_file)
    statuses = _statuses(generated)
    assert statuses["statement_draft"].state == pipeline.STATUS_STALE
    assert statuses["tests_plan"].state == pipeline.STATUS_CACHE_HIT
    assert statuses["tests_plan"].detail == "context changed: spec: statement.legend_sketch"
    assert statuses["constraints_pick"].detail == ""

    # `llm accept` takes the new context as seen.
    assert _accept(generated)["tests_plan"].state == pipeline.STATUS_ACCEPTED
    assert _statuses(generated)["tests_plan"].detail == ""


def test_revision_shows_the_changed_context(generated, spec_file):  # noqa: F811
    _edit_legend(spec_file)
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model) as call:
        _run(generated, force=True, only_step="solutions_main")
    prompt = call.call_args.args[2]
    assert "#### `spec: statement.legend_sketch`" in prompt
    assert "#### `spec: statement.formal_input_sketch`" not in prompt
