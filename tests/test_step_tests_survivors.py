import copy
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from orchestrator.checks.solutions_run import SolutionOutcome, SolutionsRunResult
from orchestrator.checks.solutions_run import TestOutcome as Outcome
from orchestrator.model_router import ModelResponse
from orchestrator.spec import load_spec
from orchestrator.steps import solutions_check, tests_survivors
from orchestrator.steps.solutions import GATES
from orchestrator.steps.tests_plan import TestsPlanError, check_plan_extends

REPO_ROOT = Path(__file__).parent.parent
PROMPTS_DIR = REPO_ROOT / "prompts"
TEMPLATES_DIR = REPO_ROOT / "templates"
FIXTURES_DIR = Path(__file__).parent / "fixtures"
PLAN_YAML = (FIXTURES_DIR / "tests-plan.yaml").read_text(encoding="utf-8")
PROBLEM_ID = "example-problem"
CONSTRAINTS = {"constraints.yaml": "n_max: 100000\n"}

MAIN = "ma_cpp_sum_draft.cpp"
WRONG = "wa_cpp_off_draft.cpp"


@pytest.fixture
def spec():
    return load_spec(FIXTURES_DIR / "valid-spec.yaml")


@pytest.fixture
def problem_dir(tmp_path):
    directory = tmp_path / PROBLEM_ID
    (directory / "solutions").mkdir(parents=True)
    (directory / "solutions" / MAIN).write_text("int main() { /* main */ }\n", encoding="utf-8")
    (directory / "solutions" / WRONG).write_text("int main() { /* off */ }\n", encoding="utf-8")
    (directory / "authoring").mkdir()
    (directory / "authoring" / "tests_plan.yaml").write_text(PLAN_YAML, encoding="utf-8")
    (directory / "limits.yaml").write_text(
        "time_limit_seconds: 2\nmemory_limit_mb: 256\n", encoding="utf-8"
    )
    return directory


def _plan() -> dict:
    return yaml.safe_load(PLAN_YAML)


def _extended_plan() -> dict:
    plan = _plan()
    plan["tests"].append(
        {
            "description": "The right bound",
            "status": "proposed",
            "rationale": "the off-by-one solution misses the last element",
            "covers": [f"solutions/{WRONG}"],
            "commands": ["gen_rand -n=1"],
            "repeat": None,
        }
    )
    return plan


# --- check_plan_extends -----------------------------------------------------------


def test_extending_the_plan_is_accepted():
    check_plan_extends(_plan(), _extended_plan())


@pytest.mark.parametrize(
    "change",
    [
        lambda plan: plan["tests"].pop(0),
        lambda plan: plan["tests"][0]["commands"].append("gen_rand -n=2"),
        lambda plan: plan["generators"][0].update(algorithm="another"),
        lambda plan: plan["constants"].clear(),
    ],
)
def test_changing_the_current_plan_is_rejected(change):
    new = copy.deepcopy(_extended_plan())
    change(new)
    with pytest.raises(TestsPlanError, match="keep the current plan"):
        check_plan_extends(_plan(), new)


# --- survivors ----------------------------------------------------------------


def _run_gates(spec, problem_dir, monkeypatch, *, caught: bool, uncaught_groups=()):
    """`run_slow` and `run_wrong` over a stub run: the wrong solution survives or is caught;
    `uncaught_groups` — the groups it passes against its spec item."""
    verdict = "WA" if caught else "OK"
    wrong = SolutionOutcome(
        WRONG,
        "wa",
        frozenset({"OK", "WA"}),
        tests=[Outcome("test 1", verdict, 0.5, generated=True)],
        required=frozenset({"WA"}),
        uncaught_groups=list(uncaught_groups),
    )
    result = SolutionsRunResult(full=True, solutions=[wrong])
    monkeypatch.setattr(solutions_check, "run_solutions", lambda *a, **kw: result)
    for name in tests_survivors.SURVIVOR_RUNS:
        gate = GATES[name]
        upstream = {
            gate.INPUTS_KEY: gate.load_inputs(PROBLEM_ID, spec, problems_dir=problem_dir.parent)
        }
        gate.run_step(PROBLEM_ID, spec, upstream, problems_dir=problem_dir.parent)


def test_skipped_while_every_wrong_solution_is_caught(spec, problem_dir, monkeypatch):
    kwargs = {"problem_id": PROBLEM_ID, "problems_dir": problem_dir.parent}
    assert tests_survivors.skip_detail(spec, **kwargs) is not None  # no run yet
    _run_gates(spec, problem_dir, monkeypatch, caught=True)
    assert tests_survivors.skip_detail(spec, **kwargs) is not None
    _run_gates(spec, problem_dir, monkeypatch, caught=False)
    assert tests_survivors.skip_detail(spec, **kwargs) is None


def _borderline_run(spec, problem_dir, monkeypatch, seconds):
    """The local runs over a slow solution with a TL of 2s that runs `seconds`."""
    name = "tl_cpp_brute_draft.cpp"
    (problem_dir / "solutions" / name).write_text("int main() {}\n", encoding="utf-8")
    slow = SolutionOutcome(
        name,
        "tl",
        frozenset({"OK", "TL"}),
        tests=[Outcome("test 1", "TL" if seconds > 2 else "OK", seconds, generated=True)],
        required=frozenset({"TL"}),
        time_limit=2.0,
    )
    result = SolutionsRunResult(full=True, solutions=[slow])
    monkeypatch.setattr(solutions_check, "run_solutions", lambda *a, **kw: result)
    gate = GATES["run_slow"]
    inputs = gate.load_inputs(PROBLEM_ID, spec, problems_dir=problem_dir.parent)
    step = gate.run_step(
        PROBLEM_ID, spec, {gate.INPUTS_KEY: inputs}, problems_dir=problem_dir.parent
    )
    return [n["explanation"] for n in step.notes if n["kind"] == "survived"]


@pytest.mark.parametrize(
    ("seconds", "survives", "marked"), [(1.5, True, False), (2.5, True, True), (3.5, False, False)]
)
def test_borderline_solution_is_a_marked_survivor(
    spec, problem_dir, monkeypatch, seconds, survives, marked
):
    notes = _borderline_run(spec, problem_dir, monkeypatch, seconds)
    assert len(notes) == survives
    assert any("borderline" in note for note in notes) == marked
    found = tests_survivors.survivors(PROBLEM_ID, spec, problems_dir=problem_dir.parent)
    assert [s["borderline"] for s in found] == ([marked] if survives else [])
    if not marked:
        return
    _, upstream = tests_survivors.hash_inputs(PROBLEM_ID, spec, _upstream(spec, problem_dir))
    assert upstream["survivors"][0]["borderline"] is True
    _, mock_call = _run(spec, problem_dir, _plan())
    assert "borderline: it exceeds the TL only slightly" in mock_call.call_args.args[2]


def test_survivors_are_outdated_when_their_solution_changes(spec, problem_dir, monkeypatch):
    _run_gates(spec, problem_dir, monkeypatch, caught=False)
    assert [
        s["name"]
        for s in tests_survivors.survivors(PROBLEM_ID, spec, problems_dir=problem_dir.parent)
    ] == [WRONG]
    (problem_dir / "solutions" / WRONG).write_text("int main() { /* fixed */ }\n", encoding="utf-8")
    assert tests_survivors.survivors(PROBLEM_ID, spec, problems_dir=problem_dir.parent) == []


def _upstream(spec, problem_dir):
    inputs = tests_survivors.load_inputs(PROBLEM_ID, spec, problems_dir=problem_dir.parent)
    return {**CONSTRAINTS, tests_survivors.INPUTS_KEY: inputs}


def _run(spec, problem_dir, plan):
    response = ModelResponse(status="proposed", artifacts={"tests_plan.yaml": yaml.safe_dump(plan)})
    with patch("orchestrator.model_router.call_model", return_value=response) as mock_call:
        result = tests_survivors.run_step(
            PROBLEM_ID,
            spec,
            _upstream(spec, problem_dir),
            prompts_dir=PROMPTS_DIR,
            problems_dir=problem_dir.parent,
            templates_dir=TEMPLATES_DIR,
        )
    return result, mock_call


def test_extends_the_plan_with_tests_for_the_survivors(spec, problem_dir, monkeypatch):
    _run_gates(spec, problem_dir, monkeypatch, caught=False)

    result, mock_call = _run(spec, problem_dir, _extended_plan())

    written = yaml.safe_load((problem_dir / "authoring" / "tests_plan.yaml").read_text())
    assert written["tests"][-1]["covers"] == [f"solutions/{WRONG}"]
    assert not [n for n in result.notes if n["kind"] == "uncovered"]
    prompt = mock_call.call_args.args[2]
    assert "/* off */" in prompt and "/* main */" in prompt
    assert "Random maximal tests" in prompt
    assert "declared verdict: wa; the longest local time on the current tests: 0.5s" in prompt
    assert "The problem's TL (limits.yaml): 2.0s." in prompt


def test_plan_that_drops_current_tests_is_not_written(spec, problem_dir, monkeypatch):
    _run_gates(spec, problem_dir, monkeypatch, caught=False)
    plan = _extended_plan()
    plan["tests"].pop(0)

    result, _ = _run(spec, problem_dir, plan)

    assert "keep the current plan" in result.not_applied_reason
    assert (problem_dir / "authoring" / "tests_plan.yaml").read_text() == PLAN_YAML


def test_survivor_without_a_test_gets_an_uncovered_note(spec, problem_dir, monkeypatch):
    _run_gates(spec, problem_dir, monkeypatch, caught=False)

    result, _ = _run(spec, problem_dir, _plan())

    assert [n["field"] for n in result.notes if n["kind"] == "uncovered"] == [f"solutions/{WRONG}"]


def test_hash_ignores_the_plan_and_the_times(spec, problem_dir, monkeypatch):
    _run_gates(spec, problem_dir, monkeypatch, caught=False)
    before = tests_survivors.compute_input_hash(PROBLEM_ID, spec, _upstream(spec, problem_dir))

    (problem_dir / "authoring" / "tests_plan.yaml").write_text(
        yaml.safe_dump(_extended_plan()), encoding="utf-8"
    )
    upstream = _upstream(spec, problem_dir)
    upstream[tests_survivors.INPUTS_KEY]["survivors"][0]["max_seconds"] = 9.0

    assert tests_survivors.compute_input_hash(PROBLEM_ID, spec, upstream) == before


# --- groups the spec item says the solution fails, but it passes ---------------------


def _plan_with_groups(*groups: str) -> dict:
    plan = _extended_plan()
    plan["tests"][-1]["group"] = list(groups)
    return plan


def test_caught_solution_that_passes_a_named_group_is_a_survivor(spec, problem_dir, monkeypatch):
    kwargs = {"problem_id": PROBLEM_ID, "problems_dir": problem_dir.parent}
    _run_gates(spec, problem_dir, monkeypatch, caught=True, uncaught_groups=["3"])

    assert tests_survivors.skip_detail(spec, **kwargs) is None
    [survivor] = tests_survivors.survivors(PROBLEM_ID, spec, problems_dir=problem_dir.parent)
    assert (survivor["name"], survivor["uncaught_groups"]) == (WRONG, ["3"])

    result, mock_call = _run(spec, problem_dir, _plan_with_groups("3"))

    assert not [n for n in result.notes if n["kind"] == "uncovered"]
    prompt = mock_call.call_args.args[2]
    assert (
        "it passes test group(s) 3, which its spec item or its `passes groups` comment says it fails"
        in prompt
    )


def test_test_outside_the_uncaught_group_gets_an_uncovered_note(spec, problem_dir, monkeypatch):
    _run_gates(spec, problem_dir, monkeypatch, caught=True, uncaught_groups=["2", "3"])

    result, _ = _run(spec, problem_dir, _plan_with_groups("3"))

    [note] = [n for n in result.notes if n["kind"] == "uncovered"]
    assert note["field"] == f"solutions/{WRONG}"
    assert "group(s) 2" in note["explanation"]


def test_uncaught_groups_are_part_of_the_input(spec, problem_dir, monkeypatch):
    _run_gates(spec, problem_dir, monkeypatch, caught=True, uncaught_groups=["3"])
    before = tests_survivors.compute_input_hash(PROBLEM_ID, spec, _upstream(spec, problem_dir))
    _run_gates(spec, problem_dir, monkeypatch, caught=True, uncaught_groups=["2", "3"])

    after = tests_survivors.compute_input_hash(PROBLEM_ID, spec, _upstream(spec, problem_dir))

    assert after != before


# --- each_test groups: the number of tests stays a divisor of the points ----------------

EACH_TEST_CONSTRAINTS = (
    "test_groups:\n"
    '  - name: "1"\n    points: 4\n    points_policy: each_test\n'
    '  - name: "2"\n    points: 96\n'
)


def _run_with_each_test_group(spec, problem_dir, monkeypatch, new_commands: list[str]):
    current = _plan()
    current["tests"][0]["group"] = "1"
    (problem_dir / "authoring" / "tests_plan.yaml").write_text(
        yaml.safe_dump(current, sort_keys=False), encoding="utf-8"
    )
    _run_gates(spec, problem_dir, monkeypatch, caught=False)
    plan = copy.deepcopy(current)
    plan["tests"].append(
        {
            "description": "The right bound",
            "group": "1",
            "status": "proposed",
            "rationale": "the off-by-one solution misses the last element",
            "covers": [f"solutions/{WRONG}"],
            "commands": new_commands,
            "repeat": None,
        }
    )
    upstream = {
        "constraints.yaml": EACH_TEST_CONSTRAINTS,
        tests_survivors.INPUTS_KEY: tests_survivors.load_inputs(
            PROBLEM_ID, spec, problems_dir=problem_dir.parent
        ),
    }
    response = ModelResponse(status="proposed", artifacts={"tests_plan.yaml": yaml.safe_dump(plan)})
    with patch("orchestrator.model_router.call_model", return_value=response) as mock_call:
        result = tests_survivors.run_step(
            PROBLEM_ID,
            spec,
            upstream,
            prompts_dir=PROMPTS_DIR,
            problems_dir=problem_dir.parent,
            templates_dir=TEMPLATES_DIR,
        )
    return result, mock_call.call_args.args[2]


def test_survivor_tests_keep_an_each_test_group_divisible(spec, problem_dir, monkeypatch):
    result, prompt = _run_with_each_test_group(spec, problem_dir, monkeypatch, ["gen_rand -n=1"])

    assert result.not_applied_reason is None
    assert "- group 1: 4 points, 1 test(s) now; it may grow to 2, 4 test(s)" in prompt


def test_survivor_tests_that_break_an_each_test_group_are_rejected(spec, problem_dir, monkeypatch):
    result, _ = _run_with_each_test_group(
        spec, problem_dir, monkeypatch, ["gen_rand -n=1", "gen_rand -n=2"]
    )

    assert "test group 1 (4 points, points_policy each_test) has 3 test(s)" in (
        result.not_applied_reason or ""
    )
