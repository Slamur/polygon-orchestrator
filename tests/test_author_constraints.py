"""The author's TL/ML and group scoring: from the spec into `constraints.yaml` without the
model, and which steps a change of them makes stale."""

from unittest.mock import patch

import pytest
import yaml
from test_cache_hash_version import _write_pinned_problem
from test_canonical_constraints import _changed, _hashes
from test_pipeline import PROMPTS_DIR, TEMPLATES_DIR, _fake_call_model, _run, spec_file  # noqa: F401

from orchestrator import cli, pipeline
from orchestrator.author_constraints import (
    apply_author_values,
    author_values,
    effective_values,
    missing_places,
    spec_differences,
)
from orchestrator.limits import parse_limits, render_limits
from orchestrator.model_contracts import ModelResponse
from orchestrator.polygon.pull import PullResult
from orchestrator.spec import TestGroupHint as GroupHint
from orchestrator.spec import load_problem_spec
from orchestrator.step_order import SOLUTION_STAGES
from orchestrator.steps import constraints_from_spec, constraints_pick
from orchestrator.test_groups import (
    GROUP_DEPENDENCY_FIELDS,
    GROUP_LIMIT_FIELDS,
    GROUP_SCORING_FIELDS,
)

TEXT = """\
# header
problem_id: p1
limits:
  time_limit_seconds: 2  # why
  memory_limit_mb: 256
  status: proposed
  rationale: |
    time_limit_seconds is enough
variables:
  - {name: N, status: proposed}
test_groups:
  - name: "1"
    variables: {N: {max: 10}}
    points: 40
    status: confirmed
  - name: "2"
    points: 60
    dependencies: ["1"]
"""
SCORING_STEPS = {
    "tests_plan",
    "tests_plan_from_design",
    "test_script_draft",
    "tests_survivors",
    "scoring_table",
    "run_tests",
}


def test_every_group_field_belongs_to_a_projection():
    fields = [*GROUP_LIMIT_FIELDS, *GROUP_DEPENDENCY_FIELDS, *GROUP_SCORING_FIELDS]
    assert sorted(fields) == sorted(GroupHint.model_fields)


def test_limits_are_replaced_in_place():
    text = apply_author_values(
        TEXT, {"limits": {"time_limit_seconds": 3.5, "memory_limit_mb": 512}}
    )
    assert text == (
        TEXT.replace("seconds: 2 ", "seconds: 3.5 ")
        .replace("mb: 256", "mb: 512")
        .replace("  status: proposed\n  rationale", "  status: confirmed\n  rationale")
    )


@pytest.mark.parametrize(
    "text",
    [
        "limits: {time_limit_seconds: 2, memory_limit_mb: 256}\n",
        "time_limit_seconds: 2\nmemory_limit_mb: 256\n",
        "limits:\n  time_limit_seconds:\n  memory_limit_mb: 256\n",
    ],
)
def test_other_layouts_of_limits(text):
    values = {"limits": {"time_limit_seconds": 5.0}}
    updated = apply_author_values(text, values)
    assert missing_places(updated, values) == []
    data = yaml.safe_load(updated)
    assert data.get("limits", data) == {"time_limit_seconds": 5, "memory_limit_mb": 256}


def test_equal_values_keep_the_text():
    values = {
        "limits": {"time_limit_seconds": 2.0, "memory_limit_mb": 256},
        # An absent field of a group is its default.
        "groups": {"1": {"points": 40, "dependencies": [], "points_policy": "complete_group"}},
    }
    assert apply_author_values(TEXT, values) == TEXT


def test_group_fields_are_replaced_and_the_rest_stays():
    values = {"groups": {"1": {"points": 30, "points_policy": "each_test"}, "2": {"points": 70}}}
    groups = yaml.safe_load(apply_author_values(TEXT, values))["test_groups"]
    assert groups == [
        {
            "name": "1",
            "variables": {"N": {"max": 10}},
            "points": 30,
            "status": "confirmed",
            "points_policy": "each_test",
        },
        {"name": "2", "points": 70, "dependencies": ["1"]},
    ]


def test_values_without_a_place_are_named():
    values = {"limits": {"time_limit_seconds": 2.0}, "groups": {"3": {"points": 1}}}
    text = apply_author_values("problem_id: p1\n", values)
    assert text == "problem_id: p1\n"
    assert missing_places(text, values) == ["time_limit_seconds", "test group 3"]


def test_points_the_author_did_not_give_are_not_copied(problems_dir):
    _write_pinned_problem(problems_dir, interactive=False)
    spec = load_problem_spec("p1", problems_dir=problems_dir)
    assert "points" not in author_values(spec)["groups"]["1"]


@pytest.fixture
def constraints(problems_dir):
    _write_pinned_problem(problems_dir, interactive=False)
    return problems_dir / "p1" / "authoring" / "constraints.yaml"


@pytest.mark.parametrize(
    "old, new",
    [
        ("points: 40", "points: 30"),
        ("feedback_policy: icpc", "feedback_policy: none"),
        ("points_policy: complete_group", "points_policy: each_test"),
    ],
)
def test_scoring_changes_only_the_steps_that_need_it(problems_dir, constraints, old, new):
    assert _changed(problems_dir, constraints, old, new) == SCORING_STEPS


def test_dependencies_also_change_the_runs_of_solutions(problems_dir, constraints):
    changed = _changed(problems_dir, constraints, 'dependencies: ["1"]', "dependencies: []")
    assert changed == {*SCORING_STEPS, *SOLUTION_STAGES.values()}


@pytest.mark.parametrize(
    "old, new",
    [
        ("time_limit_seconds: 2.0", "time_limit_seconds: 3.0"),
        ("memory_limit_mb: 256", "memory_limit_mb: null"),
        ("variables: {N: {max: 10}}", "variables: {N: {max: 10}}\n      points: 100"),
        ("variables: {N: {max: 10}}", "variables: {N: {max: 10}}\n      feedback_policy: points"),
    ],
)
def test_spec_edit_reruns_only_the_mechanical_copy(problems_dir, constraints, old, new):
    spec_path = problems_dir / "p1" / "authoring" / "spec.yaml"
    text = spec_path.read_text(encoding="utf-8")
    assert old in text
    before = _hashes(problems_dir)
    spec_path.write_text(text.replace(old, new), encoding="utf-8")
    after = _hashes(problems_dir)
    assert {step for step in before if before[step] != after[step]} == {"constraints_from_spec"}


def test_group_limits_are_still_an_input(problems_dir, constraints):
    spec_path = problems_dir / "p1" / "authoring" / "spec.yaml"
    before = _hashes(problems_dir)
    text = spec_path.read_text(encoding="utf-8")
    spec_path.write_text(text.replace("{N: {max: 10}}", "{N: {max: 20}}"), encoding="utf-8")
    after = _hashes(problems_dir)
    changed = {step for step in before if before[step] != after[step]}
    assert changed == {"statement_draft", "constraints_pick"}


def test_new_time_limit_reaches_the_files_without_a_model_call(spec_file, tmp_path):  # noqa: F811
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)
    text = spec_file.read_text(encoding="utf-8")
    spec_file.write_text(
        text.replace("time_limit_seconds: 2.0", "time_limit_seconds: 4.0"), encoding="utf-8"
    )
    with patch("orchestrator.model_router.call_model") as mock_call:
        result = _run(problems_dir)
    mock_call.assert_not_called()
    assert result.ok
    (outcome,) = [o for o in result.outcomes if o.step_name == constraints_from_spec.STEP_NAME]
    assert outcome.status == pipeline.OUTCOME_CONFIRMED
    limits = yaml.safe_load((problems_dir / "p1" / "limits.yaml").read_text(encoding="utf-8"))
    assert limits["time_limit_seconds"] == 4


def test_values_of_the_file_survive_an_unchanged_spec(spec_file, tmp_path):  # noqa: F811
    """What `polygon pull` or the author wrote into the file isn't undone."""
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)
    spec = load_problem_spec("p1", problems_dir=problems_dir)
    path = constraints_pick.primary_artifact_path("p1", spec, problems_dir=problems_dir)
    edited = path.read_text(encoding="utf-8").replace(
        "time_limit_seconds: 2", "time_limit_seconds: 7"
    )
    path.write_text(edited, encoding="utf-8")
    with patch("orchestrator.model_router.call_model") as mock_call:
        _run(problems_dir)
    mock_call.assert_not_called()
    assert path.read_text(encoding="utf-8") == edited


def test_authors_values_replace_the_models(problems_dir):
    _write_pinned_problem(problems_dir, interactive=False)
    spec = load_problem_spec("p1", problems_dir=problems_dir)
    response = {"constraints.yaml": TEXT.replace("seconds: 2 ", "seconds: 9 ")}
    artifacts, notes = constraints_pick.set_author_values(spec, author_values(spec))(response)
    assert yaml.safe_load(artifacts["constraints.yaml"])["limits"]["time_limit_seconds"] == 2
    assert [note["kind"] for note in notes] == ["restored"]


@pytest.fixture
def linked(problems_dir, constraints):
    """The pinned problem linked to Polygon, its TL and points tuned there and pulled; the
    steps have never run on this machine."""
    problem_dir = problems_dir / "p1"
    (problem_dir / "polygon_state.json").write_text("{}", encoding="utf-8")
    (problem_dir / "limits.yaml").write_text(render_limits(3000, 512), encoding="utf-8")
    spec_path = problem_dir / "authoring" / "spec.yaml"
    text = spec_path.read_text(encoding="utf-8")
    text = text.replace(
        "variables: {N: {max: 10}}", "variables: {N: {max: 10}}\n      points: 100", 1
    )
    spec_path.write_text(text, encoding="utf-8")
    return problem_dir


def _run_mechanical(problems_dir, step):
    with patch("orchestrator.model_router.call_model") as mock_call:
        result = _run(problems_dir, only_step=step)
    mock_call.assert_not_called()
    assert result.ok
    return result.outcomes[0]


def test_first_run_keeps_the_pulled_points(problems_dir, linked, constraints):
    before = constraints.read_text(encoding="utf-8")
    assert "points: 40" in before
    _run_mechanical(problems_dir, constraints_from_spec.STEP_NAME)
    assert constraints.read_text(encoding="utf-8") == before


def test_without_polygon_the_first_run_copies_the_specs_points(problems_dir, linked, constraints):
    (linked / "polygon_state.json").unlink()
    _run_mechanical(problems_dir, constraints_from_spec.STEP_NAME)
    assert "points: 100" in constraints.read_text(encoding="utf-8")


def test_memory_limit_edit_keeps_the_pulled_time_limit_and_points(
    problems_dir, linked, constraints
):
    for step in (constraints_from_spec.STEP_NAME, "limits_from_constraints"):
        _run_mechanical(problems_dir, step)
    before = constraints.read_text(encoding="utf-8")
    spec_path = linked / "authoring" / "spec.yaml"
    text = spec_path.read_text(encoding="utf-8")
    assert "memory_limit_mb: 256" in text
    spec_path.write_text(
        text.replace("memory_limit_mb: 256", "memory_limit_mb: 64"), encoding="utf-8"
    )
    for step in (constraints_from_spec.STEP_NAME, "limits_from_constraints"):
        _run_mechanical(problems_dir, step)
    assert constraints.read_text(encoding="utf-8") == before
    assert parse_limits((linked / "limits.yaml").read_text(encoding="utf-8")) == (3000, 512)


def test_forced_limits_step_keeps_the_actual_limits_of_a_linked_problem(problems_dir, linked):
    with patch("orchestrator.model_router.call_model"):
        result = _run(problems_dir, only_step="limits_from_constraints", force=True)
    assert result.ok
    assert "kept: TL 3000 ms" in result.outcomes[0].notes[0]["explanation"]
    assert parse_limits((linked / "limits.yaml").read_text(encoding="utf-8")) == (3000, 512)
    (linked / "limits.yaml").unlink()
    _run_mechanical(problems_dir, "limits_from_constraints")
    assert (linked / "limits.yaml").is_file()


def test_values_the_files_do_not_have_come_from_the_spec(problems_dir, linked, constraints):
    text = constraints.read_text(encoding="utf-8")
    constraints.write_text(text.replace("points: 40", "points: null"), encoding="utf-8")
    _run_mechanical(problems_dir, constraints_from_spec.STEP_NAME)
    assert "points: 100" in constraints.read_text(encoding="utf-8")


def test_effective_values_of_a_linked_problem_without_constraints(problems_dir, linked):
    (linked / "authoring" / "constraints.yaml").unlink()
    spec = load_problem_spec("p1", problems_dir=problems_dir)
    values = effective_values(spec, linked)
    assert values["limits"] == {"time_limit_seconds": 3, "memory_limit_mb": 512}
    assert values["groups"] == author_values(spec)["groups"]


def test_values_of_the_files_win_over_the_models_response(problems_dir, linked, constraints):
    current = constraints.read_text(encoding="utf-8")
    points = [group["points"] for group in yaml.safe_load(current)["test_groups"]]
    response = current.replace("points: 40", "points: 10")
    seconds = yaml.safe_load(current)["limits"]["time_limit_seconds"]
    response = response.replace(f"time_limit_seconds: {seconds}", "time_limit_seconds: 9")
    assert response != current
    model_response = ModelResponse(
        status="confirmed",
        artifacts={"constraints.yaml": response, "validator.cpp": "int main() {}\n"},
        notes=[],
    )
    with patch("orchestrator.model_router.call_model", return_value=model_response):
        result = _run(problems_dir, only_step="constraints_pick", force=True)
    assert result.ok, result.outcomes
    data = yaml.safe_load(constraints.read_text(encoding="utf-8"))
    assert data["limits"]["time_limit_seconds"] == seconds
    assert [group["points"] for group in data["test_groups"]] == points


def test_differences_name_both_values_and_the_one_in_use(problems_dir, linked):
    spec = load_problem_spec("p1", problems_dir=problems_dir)
    differences = "\n".join(spec_differences(spec, linked))
    assert "time_limit_seconds: 3 in limits.yaml (used), 2 in the spec" in differences
    assert "memory_limit_mb: 512 in limits.yaml (used), 256 in the spec" in differences
    assert "group 1, points: 40 in constraints.yaml (used), 100 in the spec" in differences
    (linked / "polygon_state.json").unlink()
    assert spec_differences(spec, linked) == []


def _cli(problems_dir, *command):
    return cli.main(
        [
            "--base-dir",
            str(problems_dir.parent),
            "--prompts-dir",
            str(PROMPTS_DIR),
            "--templates-dir",
            str(TEMPLATES_DIR),
            "problems/p1",
            *command,
        ]
    )


def test_commands_warn_about_the_differences(problems_dir, linked, capsys):
    warning = "3 in limits.yaml (used), 2 in the spec"
    assert _cli(problems_dir, "llm", "status") == 0
    assert warning in capsys.readouterr().out
    step = constraints_from_spec.STEP_NAME
    assert _cli(problems_dir, "llm", "generate", "--step", step) == 0
    assert warning in capsys.readouterr().out
    pulled = PullResult(problem_id="p1", polygon_id=1, link_detail="linked", revision=1)
    with patch("orchestrator.cli_commands.pull_problem", return_value=pulled):
        assert _cli(problems_dir, "polygon", "pull") == 0
        assert warning in capsys.readouterr().out
        # A spec that can't be read doesn't stop pull.
        (linked / "authoring" / "spec.yaml").write_text("- nothing\n", encoding="utf-8")
        assert _cli(problems_dir, "polygon", "pull") == 0
