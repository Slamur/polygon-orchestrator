"""The last attempt of `tests_survivors` to break a borderline time limit solution: when it
counts as failed, what makes the step try again, and what the author is told."""

import itertools
from unittest.mock import patch

import pytest
import yaml
from test_pipeline import (
    _RESPONSES,
    PROMPTS_DIR,
    TEMPLATES_DIR,
    _run,
    _statuses,
    _survivor_responses,
    spec_file,  # noqa: F401
)

from orchestrator import cli, pipeline
from orchestrator.checks.solutions_run import SolutionOutcome, SolutionsRunResult
from orchestrator.checks.solutions_run import TestOutcome as Outcome
from orchestrator.model_contracts import ModelResponse
from orchestrator.spec import load_problem_spec
from orchestrator.steps import solutions_check
from orchestrator.steps.borderline_attempts import expected_limits, load_attempts

STEP = "tests_survivors"
SLOW = "tl_cpp_n2_draft.cpp"
WRONG = "wa_cpp_off_draft.cpp"


@pytest.fixture
def problems_dir(spec_file, tmp_path):  # noqa: F811
    return tmp_path / "problems"


@pytest.fixture
def problem_dir(problems_dir):
    return problems_dir / "p1"


def _stub_runs(monkeypatch, *, wrong_survives=False, uncaught_groups=()):
    """The local runs: the slow solution gets TL only just over the TL of 2s."""
    slow = SolutionOutcome(
        SLOW,
        "tl",
        frozenset({"OK", "TL"}),
        tests=[Outcome("test 1", "TL", 2.2, generated=True)],
        required=frozenset({"TL"}),
        time_limit=2.0,
        uncaught_groups=list(uncaught_groups),
    )
    wrong = SolutionOutcome(
        WRONG,
        "wa",
        frozenset({"OK", "WA"}),
        tests=[Outcome("test 1", "OK" if wrong_survives else "WA", 0.1, generated=True)],
        required=frozenset({"WA"}),
    )
    result = SolutionsRunResult(full=True, solutions=[slow, wrong])
    monkeypatch.setattr(solutions_check, "run_solutions", lambda *a, **kw: result)


class _Model:
    """Answers every step; each call of the test-script and of `tests_survivors` gives
    another file, as after a real extension of the design."""

    def __init__(self, *, new_tests=True):
        self.calls = []
        self.requests = []
        self._numbers = itertools.count(1)
        self._new_tests = new_tests

    def __call__(self, step, system_prompt, user_prompt, *args, **kwargs):
        self.calls.append(step)
        number = next(self._numbers)
        if step == "test_script_draft":
            script = f"<#-- fm {number} --#>"
            return ModelResponse(status="confirmed", artifacts={"test_script": script}, notes=[])
        if step != STEP:
            return _RESPONSES[step]
        self.requests.append(user_prompt)
        if not self._new_tests:
            return _RESPONSES["tests_plan"]
        response = _survivor_responses()[STEP]
        design = yaml.safe_load(response.artifacts["tests_design.yaml"])
        test = design["survivors"][0]
        design["survivors"] = [
            {**test, "covers": [f"solutions/{SLOW}"], "tests": [f"gen_rand -n={number}"]}
        ]
        current = self.design_path.read_text(encoding="utf-8")
        design["survivors"] = [
            *(yaml.safe_load(current).get("survivors") or []),
            *design["survivors"],
        ]
        artifacts = {"tests_design.yaml": yaml.safe_dump(design)}
        return ModelResponse(status="proposed", artifacts=artifacts, notes=[])


def _generate(problems_dir, *, new_tests=True, **kwargs):
    model = _Model(new_tests=new_tests)
    model.design_path = problems_dir / "p1" / "authoring" / "tests_design.yaml"
    with patch("orchestrator.model_router.call_model", side_effect=model):
        result = _run(problems_dir, **kwargs)
    assert result.ok, result.outcomes[-1]
    return model


def _edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_failed_attempt_is_not_repeated(problems_dir, problem_dir, monkeypatch):
    _stub_runs(monkeypatch)
    assert _generate(problems_dir).calls.count(STEP) == 1
    status = _statuses(problems_dir)[STEP]
    assert status.state == pipeline.STATUS_SKIPPED_OPTIONAL
    assert "the last attempt to break them failed" in status.detail and SLOW in status.detail
    # The step's input changes, the conditions of the attempt don't.
    _edit(
        problem_dir / "solutions" / WRONG,
        "int main(){}",
        "int main(){ return 0; }",
    )
    assert STEP not in _generate(problems_dir).calls
    assert list(load_attempts(problem_dir)) == [SLOW]


@pytest.mark.parametrize(
    "file, old, new",
    [
        ("solutions/" + SLOW, "int main(){}", "int main(){ return 0; }"),
        ("limits.yaml", "time_limit_seconds: 2", "time_limit_seconds: 1.9"),
        ("authoring/spec.yaml", "Dijkstra", "Prim"),
        ("authoring/spec.yaml", "O((N + K) log N)", "O(N + K)"),
    ],
)
def test_changed_conditions_try_again(problems_dir, problem_dir, monkeypatch, file, old, new):
    _stub_runs(monkeypatch)
    _generate(problems_dir)
    path = problem_dir / file
    if old == "Dijkstra":
        spec = load_problem_spec("p1", problems_dir=problems_dir)
        old, new = spec.solutions.algorithm_hint.strip().splitlines()[0], "Another algorithm"
    _edit(path, old, new)
    assert _generate(problems_dir).calls.count(STEP) == 1
    assert STEP not in _generate(problems_dir).calls


def test_force_and_further_rounds_try_again(problems_dir, monkeypatch):
    _stub_runs(monkeypatch)
    assert _generate(problems_dir, survivor_rounds=2).calls.count(STEP) == 2
    assert STEP not in _generate(problems_dir, survivor_rounds=2).calls
    model = _generate(problems_dir, only_step=STEP, force=True)
    assert model.calls == [STEP]
    assert SLOW in model.requests[0]


def test_other_survivors_still_go_without_the_borderline_one(
    problems_dir, problem_dir, monkeypatch
):
    _stub_runs(monkeypatch, wrong_survives=True)
    first = _generate(problems_dir)
    assert f"### {SLOW}" in first.requests[0] and f"### {WRONG}" in first.requests[0]
    # Nothing changed: leaving the borderline one out isn't a new input for the other one.
    assert STEP not in _generate(problems_dir).calls
    _edit(problem_dir / "solutions" / WRONG, "int main(){}", "int main(){ return 0; }")
    (request,) = _generate(problems_dir).requests
    assert f"### {WRONG}" in request and f"### {SLOW}" not in request


def test_solution_that_also_passes_a_group_it_should_fail_is_an_ordinary_survivor(
    problems_dir, problem_dir, monkeypatch
):
    _stub_runs(monkeypatch, uncaught_groups=["1"])
    _generate(problems_dir)
    assert load_attempts(problem_dir) == {}


def test_attempt_is_judged_only_after_its_tests_ran(problems_dir, monkeypatch):
    _stub_runs(monkeypatch)
    _generate(problems_dir, survivor_rounds=0)
    # Only the design is extended: the solutions haven't run on the new tests yet.
    _generate(problems_dir, only_step=STEP)
    assert _statuses(problems_dir)[STEP].state == pipeline.STATUS_CACHE_HIT
    assert "test_script_draft" in _generate(problems_dir).calls
    assert _statuses(problems_dir)[STEP].state == pipeline.STATUS_SKIPPED_OPTIONAL


def test_attempt_without_new_tests_has_failed_at_once(problems_dir, monkeypatch):
    _stub_runs(monkeypatch)
    _generate(problems_dir, new_tests=False)
    assert _statuses(problems_dir)[STEP].state == pipeline.STATUS_SKIPPED_OPTIONAL


def test_broken_attempts_file_is_ignored(problems_dir, problem_dir, monkeypatch):
    _stub_runs(monkeypatch)
    _generate(problems_dir)
    (problem_dir / ".cache" / "borderline_attempts.json").write_text("{", encoding="utf-8")
    assert _statuses(problems_dir)[STEP].state == pipeline.STATUS_CACHE_HIT


def test_the_author_is_told(problems_dir, monkeypatch, capsys):
    _stub_runs(monkeypatch)
    _generate(problems_dir)
    base = ["--base-dir", str(problems_dir.parent), "--prompts-dir", str(PROMPTS_DIR)]
    base += ["--templates-dir", str(TEMPLATES_DIR), "problems/p1", "llm"]
    with patch("orchestrator.model_router.call_model") as mock_call:
        for command in ("status", "generate"):
            assert cli.main([*base, command]) == 0
            out = capsys.readouterr().out
            assert f"{SLOW}: its slowest test runs 2.2s with a TL of 2s" in out
            assert "rename them to tl_ok" in out
    mock_call.assert_not_called()


CONSTRAINTS = """\
variables:
  - {name: N, min: 1, max: 1000, status: proposed, rationale: why}
test_groups:
  - {name: "1", variables: {N: {max: 10}}, points: 40}
  - {name: "2", special_property: "a tree", points: 60}
"""


@pytest.mark.parametrize(
    "code, groups",
    [("", ["1", "2"]), ("// passes groups: [1]", ["2"])],
)
def test_limits_of_the_groups_where_tl_is_expected(problems_dir, problem_dir, code, groups):
    spec = load_problem_spec("p1", problems_dir=problems_dir)
    path = problem_dir / "authoring" / "constraints.yaml"
    path.write_text(CONSTRAINTS, encoding="utf-8")
    limits = expected_limits(problem_dir, code, spec)
    assert list(limits["groups"]) == groups
    assert limits["groups"]["2"] == {
        "variables": {"N": {"min": 1, "max": 1000}},
        "special_property": "a tree",
    }

    # Points and the model's explanations aren't limits; a passed group's bounds don't matter.
    path.write_text(
        CONSTRAINTS.replace("points: 60", "points: 50").replace("why", "because"),
        encoding="utf-8",
    )
    assert expected_limits(problem_dir, code, spec) == limits
    path.write_text(CONSTRAINTS.replace("max: 10}", "max: 20}"), encoding="utf-8")
    assert (expected_limits(problem_dir, code, spec) == limits) == ("1" not in groups)


def test_limits_without_groups_are_the_full_ones(problems_dir, problem_dir):
    spec = load_problem_spec("p1", problems_dir=problems_dir)
    path = problem_dir / "authoring" / "constraints.yaml"
    path.write_text(CONSTRAINTS.partition("test_groups")[0], encoding="utf-8")
    assert expected_limits(problem_dir, "", spec)["variables"] == {"N": {"min": 1, "max": 1000}}
