from pathlib import Path
from unittest.mock import patch

import pytest

from orchestrator import pipeline
from orchestrator.llm_client import LLMCallError
from orchestrator.model_router import ModelResponse
from orchestrator.step_order import SOLUTION_STAGES, SURVIVOR_RECHECK_STEPS

STAGE_AND_GATE_STEPS = [step for pair in SOLUTION_STAGES.items() for step in pair]

REPO_ROOT = Path(__file__).parent.parent
PROMPTS_DIR = REPO_ROOT / "prompts"
TEMPLATES_DIR = REPO_ROOT / "templates"
FIXTURES_DIR = Path(__file__).parent / "fixtures"
_TESTS_PLAN_YAML = (FIXTURES_DIR / "tests-plan.yaml").read_text(encoding="utf-8")
_TESTS_DESIGN_YAML = (FIXTURES_DIR / "tests-design.yaml").read_text(encoding="utf-8")

_CONSTRAINTS_YAML = "n_max: 100000\nlimits:\n  time_limit_seconds: 1\n  memory_limit_mb: 256\n"

_RESPONSES = {
    "statement_draft": ModelResponse(
        status="confirmed",
        artifacts={
            "legend.tex": "tex",
            "input_format.tex": "tex",
            "output_format.tex": "tex",
            "notes.tex": "tex",
            "scoring.yaml": 'constraints:\n  "1": "$N \\\\le 10$"\n',
            "examples/example_1.txt": "1\n",
        },
        notes=[],
    ),
    "constraints_pick": ModelResponse(
        status="confirmed",
        artifacts={"constraints.yaml": _CONSTRAINTS_YAML, "validator.cpp": "int main(){}"},
        notes=[],
    ),
    "validator_tests": ModelResponse(
        status="confirmed",
        artifacts={
            "validator_tests.yaml": (
                "tests:\n  - covers: x\n    verdict: INVALID\n    input: '0'\n"
                "    expect: '[name=n]'\n"
            )
        },
        notes=[],
    ),
    "tests_plan": ModelResponse(
        status="confirmed", artifacts={"tests_design.yaml": _TESTS_DESIGN_YAML}, notes=[]
    ),
    "generators_draft": ModelResponse(
        status="confirmed", artifacts={"gen_rand.cpp": "int main(){}"}, notes=[]
    ),
    "test_script_draft": ModelResponse(
        status="confirmed", artifacts={"test_script": "<#-- fm --#>"}, notes=[]
    ),
    "solutions_main": ModelResponse(
        status="confirmed", artifacts={"ma_cpp_sum_draft.cpp": "int main(){}"}, notes=[]
    ),
    "solutions_slow": ModelResponse(
        status="confirmed", artifacts={"tl_cpp_n2_draft.cpp": "int main(){}"}, notes=[]
    ),
    "solutions_wrong": ModelResponse(
        status="confirmed", artifacts={"wa_cpp_off_draft.cpp": "int main(){}"}, notes=[]
    ),
    "checker_draft": ModelResponse(
        status="confirmed", artifacts={"checker.cpp": "int main(){}"}, notes=[]
    ),
    "checker_tests": ModelResponse(
        status="confirmed",
        artifacts={
            "checker_tests.yaml": (
                "tests:\n  - covers: x\n    verdict: WA\n    input: '1'\n"
                "    output: '2'\n    answer: '1'\n"
            )
        },
        notes=[],
    ),
    "interactor_draft": ModelResponse(
        status="confirmed", artifacts={"interactor.cpp": "int main(){}"}, notes=[]
    ),
}

# Optional steps the spec fixture doesn't order: a standard checker
# (checker.custom_needed: false), a normal, non-interactive problem, and one solution
# language without alternative approaches (no other ok solutions); the local runs are a stub
# without survivors, so no tests for them.
# `scoring_table`, `solutions_groups` — the fixture's constraints.yaml has no test groups.
_SKIPPED_STEPS = {
    "scoring_table",
    "solutions_groups",
    "run_groups",
    "checker_draft",
    "checker_tests",
    "run_checker_tests",
    "interactor_draft",
    "solutions_ok",
    "run_ok",
    "tests_survivors",
}
# Steps without a model call (the local runs are a stub in the tests, see conftest.py).
_MECHANICAL_STEPS = {
    "constraints_from_spec",
    "limits_from_constraints",
    "tests_plan_from_design",
    "run_validator_tests",
    "run_tests",
    "scoring_table",
    "run_main",
    "run_slow",
    "run_wrong",
    "run_checker_tests",
}


def _fake_call_model(step, system_prompt, user_prompt, context_documents=None):
    return _RESPONSES[step]


@pytest.fixture
def spec_file(tmp_path):
    """The spec of the problem `p1` in its directory: `<tmp>/problems/p1/spec.yaml`."""
    path = tmp_path / "problems" / "p1" / "authoring" / "spec.yaml"
    path.parent.mkdir(parents=True)
    content = (FIXTURES_DIR / "valid-spec.yaml").read_text(encoding="utf-8")
    content = content.replace("problem_id: valid-spec", "problem_id: p1")
    path.write_text(content, encoding="utf-8")
    return path


def _run(problems_dir, **kwargs):
    return pipeline.run_pipeline(
        "p1",
        prompts_dir=PROMPTS_DIR,
        problems_dir=problems_dir,
        templates_dir=TEMPLATES_DIR,
        **kwargs,
    )


def test_first_run_calls_model_for_every_step_in_order(spec_file, tmp_path):
    # The spec fixture orders a standard checker (checker.custom_needed:
    # false), so checker_draft is skipped — it's no less part of
    # STEP_ORDER, but doesn't call the model.
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model) as mock_call:
        result = _run(problems_dir)

    assert result.ok
    assert [o.step_name for o in result.outcomes] == pipeline.STEP_ORDER
    statuses = {o.step_name: o.status for o in result.outcomes}
    assert statuses["checker_draft"] == pipeline.OUTCOME_SKIPPED_OPTIONAL
    assert statuses["interactor_draft"] == pipeline.OUTCOME_SKIPPED_OPTIONAL
    called_steps = [s for s in pipeline.STEP_ORDER if s not in _SKIPPED_STEPS]
    assert {s: statuses[s] for s in called_steps} == {s: "confirmed" for s in called_steps}
    model_steps = [s for s in called_steps if s not in _MECHANICAL_STEPS]
    assert mock_call.call_count == len(model_steps)
    # the order of calls matches STEP_ORDER (minus the skipped and
    # mechanical steps)
    assert [c.args[0] for c in mock_call.call_args_list] == model_steps


def test_second_run_is_all_cache_hits_and_does_not_call_model(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)

    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model) as mock_call:
        result = _run(problems_dir)

    assert result.ok
    statuses = {o.step_name: o.status for o in result.outcomes}
    # checker_draft stays skipped_optional on every run, not
    # cache_hit — it doesn't take part in the cache at all with custom_needed=false.
    assert statuses["checker_draft"] == pipeline.OUTCOME_SKIPPED_OPTIONAL
    cached_steps = [s for s in pipeline.STEP_ORDER if s not in _SKIPPED_STEPS]
    assert {s: statuses[s] for s in cached_steps} == {
        s: pipeline.OUTCOME_CACHE_HIT for s in cached_steps
    }
    mock_call.assert_not_called()


def test_force_recalls_model_even_when_cached(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)

    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model) as mock_call:
        result = _run(problems_dir, force=True)

    assert result.ok
    statuses = {o.step_name: o.status for o in result.outcomes}
    # --force doesn't cancel "the step isn't applicable to this problem at all" —
    # checker_draft is still skipped_optional with custom_needed=false.
    assert statuses["checker_draft"] == pipeline.OUTCOME_SKIPPED_OPTIONAL
    forced_steps = [s for s in pipeline.STEP_ORDER if s not in _SKIPPED_STEPS]
    assert {s: statuses[s] for s in forced_steps} == {s: "confirmed" for s in forced_steps}
    assert mock_call.call_count == len([s for s in forced_steps if s not in _MECHANICAL_STEPS])


def test_uncertain_step_stops_pipeline_before_later_steps(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    uncertain_response = ModelResponse(
        status="uncertain",
        artifacts={},
        notes=[
            {
                "field": "statement_draft.formal_output_sketch",
                "kind": "uncertain",
                "explanation": "no precision given",
            }
        ],
    )
    with patch(
        "orchestrator.model_router.call_model", return_value=uncertain_response
    ) as mock_call:
        result = _run(problems_dir)

    assert not result.ok
    assert result.stopped_uncertain is True
    assert mock_call.call_count == 1
    assert len(result.outcomes) == 1
    assert result.outcomes[0].step_name == "statement_draft"
    assert result.outcomes[0].status == pipeline.OUTCOME_UNCERTAIN
    assert result.outcomes[0].notes == uncertain_response.notes
    # nothing except the spec itself is written to disk in the problem directory
    assert set(problems_dir.rglob("*")) == {spec_file.parent.parent, spec_file.parent, spec_file}


def test_failed_model_call_stops_pipeline_with_step_error(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    with patch(
        "orchestrator.model_router.call_model",
        side_effect=LLMCallError("'claude -p' did not finish in 1800s, killed"),
    ):
        result = _run(problems_dir)

    assert not result.ok
    [outcome] = result.outcomes
    assert outcome.step_name == "statement_draft"
    assert outcome.status == pipeline.OUTCOME_ERROR
    assert "did not finish" in outcome.detail
    assert "nothing written" in outcome.detail
    assert not (problems_dir / "p1" / "statement").exists()


def test_missing_spec_yields_spec_error_without_raising(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    result = pipeline.run_pipeline(
        "does-not-exist",
        prompts_dir=PROMPTS_DIR,
        problems_dir=problems_dir,
        templates_dir=TEMPLATES_DIR,
    )
    assert not result.ok
    assert result.spec_error is not None
    assert result.outcomes == []


def test_solution_stages_skipped_when_spec_has_no_solutions_section(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    content = (spec_file).read_text(encoding="utf-8")
    lines = content.splitlines(keepends=True)
    # cut out the whole solutions section (from "solutions:" to "checker:")
    start = next(i for i, line in enumerate(lines) if line.startswith("solutions:"))
    end = next(i for i, line in enumerate(lines) if line.startswith("checker:"))
    (spec_file).write_text("".join(lines[:start] + lines[end:]), encoding="utf-8")

    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        result = _run(problems_dir)

    assert result.ok
    statuses = {o.step_name: o.status for o in result.outcomes}
    assert {
        name: status
        for name, status in statuses.items()
        if name.startswith("solutions_")
        or (
            name.startswith("run_")
            and name not in ("run_tests", "run_validator_tests", "run_checker_tests")
        )
    } == {name: pipeline.OUTCOME_SKIPPED_OPTIONAL for name in STAGE_AND_GATE_STEPS}
    assert not (problems_dir / "p1" / "solutions").exists()


def test_checker_draft_skipped_when_custom_needed_is_false(spec_file, tmp_path):
    # The valid-spec.yaml fixture orders a standard checker (ncmp) —
    # checker.custom_needed: false, no draft ordered.
    problems_dir = tmp_path / "problems"

    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        result = _run(problems_dir)

    assert result.ok
    statuses = {o.step_name: o.status for o in result.outcomes}
    assert statuses["checker_draft"] == pipeline.OUTCOME_SKIPPED_OPTIONAL
    assert not (problems_dir / "p1" / "checker.cpp").exists()


def test_checker_draft_runs_when_custom_needed_is_true(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    content = (spec_file).read_text(encoding="utf-8")
    content = content.replace("custom_needed: false", "custom_needed: true").replace(
        "custom_comparison_notes: null",
        'custom_comparison_notes: "Compare numbers with precision 1e-6"',
    )
    (spec_file).write_text(content, encoding="utf-8")

    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        result = _run(problems_dir)

    assert result.ok
    statuses = {o.step_name: o.status for o in result.outcomes}
    assert statuses["checker_draft"] == "confirmed"
    assert (problems_dir / "p1" / "checker.cpp").exists()
    assert statuses["checker_tests"] == "confirmed"
    assert statuses["run_checker_tests"] == "confirmed"
    assert (problems_dir / "p1" / "checker_tests.yaml").exists()


def test_failed_checker_tests_run_makes_checker_tests_revise(spec_file, tmp_path, monkeypatch):
    from orchestrator.checks.checker_tests import CheckerTestsRun
    from orchestrator.steps import checker_tests_check

    problems_dir = tmp_path / "problems"
    content = spec_file.read_text(encoding="utf-8")
    content = content.replace("custom_needed: false", "custom_needed: true").replace(
        "custom_comparison_notes: null",
        'custom_comparison_notes: "Compare numbers with precision 1e-6"',
    )
    spec_file.write_text(content, encoding="utf-8")
    runs = iter(
        [
            CheckerTestsRun(failures=[{"test": 1, "covers": "x", "problems": ["says OK"]}]),
            CheckerTestsRun(tests=1),
        ]
    )
    monkeypatch.setattr(checker_tests_check, "run_checker_tests", lambda *a, **k: next(runs))
    revised = ModelResponse(
        status="confirmed",
        artifacts={
            "checker_tests.yaml": _RESPONSES["checker_tests"]
            .artifacts["checker_tests.yaml"]
            .replace("'2'", "'3'")
        },
        notes=[],
    )
    responses = iter([_RESPONSES["checker_tests"], revised])

    def fake(step, system_prompt, user_prompt, context_documents=None):
        if step == "checker_tests":
            return next(responses)
        return _RESPONSES[step]

    with patch("orchestrator.model_router.call_model", side_effect=fake):
        result = _run(problems_dir, revise_attempts=1)

    assert result.ok
    names = [o.step_name for o in result.outcomes]
    assert names.count("checker_tests") == 2
    assert names.count("run_checker_tests") == 2
    assert "revision 1 of 1" in names


def test_failed_validator_tests_run_makes_validator_tests_revise(spec_file, tmp_path, monkeypatch):
    from orchestrator.checks.validator_tests import ValidatorTestsRun
    from orchestrator.steps import validator_tests_check

    problems_dir = tmp_path / "problems"
    runs = iter(
        [
            ValidatorTestsRun(failures=[{"test": 1, "covers": "x", "problems": ["accepts it"]}]),
            ValidatorTestsRun(tests=1),
        ]
    )
    monkeypatch.setattr(validator_tests_check, "run_validator_tests", lambda *a, **k: next(runs))
    revised = ModelResponse(
        status="confirmed",
        artifacts={
            "validator_tests.yaml": _RESPONSES["validator_tests"]
            .artifacts["validator_tests.yaml"]
            .replace("'0'", "'-1'")
        },
        notes=[],
    )
    responses = iter([_RESPONSES["validator_tests"], revised])

    def fake(step, system_prompt, user_prompt, context_documents=None):
        if step == "validator_tests":
            return next(responses)
        return _RESPONSES[step]

    with patch("orchestrator.model_router.call_model", side_effect=fake):
        result = _run(problems_dir, revise_attempts=1)

    assert result.ok
    names = [o.step_name for o in result.outcomes]
    assert names.count("validator_tests") == 2
    assert names.count("run_validator_tests") == 2
    assert names.index("run_validator_tests") < names.index("tests_plan")
    assert "revision 1 of 1" in names


def test_interactor_draft_skipped_for_non_interactive_problem(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        result = _run(problems_dir)

    statuses = {o.step_name: o.status for o in result.outcomes}
    assert statuses["interactor_draft"] == pipeline.OUTCOME_SKIPPED_OPTIONAL
    assert not (problems_dir / "p1" / "interactor.cpp").exists()


def test_interactor_draft_runs_for_interactive_problem(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    content = spec_file.read_text(encoding="utf-8")
    content = content.replace(
        '  indexing: "1-indexed"\n',
        '  indexing: "1-indexed"\n  interaction_sketch: "The solution prints the query ? v."\n',
    )
    content += (
        'interactor:\n  behavior_notes: "Non-adaptive, tout has the answer of the solution."\n'
    )
    spec_file.write_text(content, encoding="utf-8")
    responses = {
        **_RESPONSES,
        "statement_draft": ModelResponse(
            status="confirmed",
            artifacts={
                **_RESPONSES["statement_draft"].artifacts,
                "interaction.tex": "tex",
                "examples/example_1.input_for_statement.txt": "3\n",
                "examples/example_1.output_for_statement.txt": "? 1\n",
            },
        ),
    }

    with patch(
        "orchestrator.model_router.call_model",
        side_effect=lambda step, *args, **kwargs: responses[step],
    ) as mock_call:
        result = _run(problems_dir)

    assert result.ok, [(o.step_name, o.status, o.detail) for o in result.outcomes]
    statuses = {o.step_name: o.status for o in result.outcomes}
    assert statuses["interactor_draft"] == "confirmed"
    assert (problems_dir / "p1" / "interactor.cpp").exists()
    assert (problems_dir / "p1" / "statement" / "ru" / "interaction.tex").exists()
    interactor_call = next(c for c in mock_call.call_args_list if c.args[0] == "interactor_draft")
    assert "The solution prints the query ? v." in interactor_call.args[2]
    assert "Non-adaptive, tout has the answer of the solution." in interactor_call.args[2]


def test_only_step_without_prior_constraints_yaml_reports_error_not_crash(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model) as mock_call:
        result = pipeline.run_pipeline(
            "p1",
            only_step="tests_plan",
            prompts_dir=PROMPTS_DIR,
            problems_dir=problems_dir,
            templates_dir=TEMPLATES_DIR,
        )

    assert not result.ok
    assert result.stopped_uncertain is True
    assert result.outcomes[0].step_name == "tests_plan"
    assert result.outcomes[0].status == "error"
    assert "constraints.yaml" in result.outcomes[0].detail
    mock_call.assert_not_called()


def test_only_step_picks_up_constraints_yaml_written_by_earlier_run(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        pipeline.run_pipeline(
            "p1",
            only_step="constraints_pick",
            prompts_dir=PROMPTS_DIR,
            problems_dir=problems_dir,
            templates_dir=TEMPLATES_DIR,
        )

    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model) as mock_call:
        result = pipeline.run_pipeline(
            "p1",
            only_step="tests_plan",
            prompts_dir=PROMPTS_DIR,
            problems_dir=problems_dir,
            templates_dir=TEMPLATES_DIR,
        )

    assert result.ok
    assert result.outcomes[0].status == "confirmed"
    assert mock_call.call_count == 1
    assert mock_call.call_args.args[0] == "tests_plan"


# --- compute_step_statuses ----------------------------------------------------


def test_only_step_picks_up_tests_plan_from_disk(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        pipeline.run_pipeline(
            "p1",
            only_step="constraints_pick",
            prompts_dir=PROMPTS_DIR,
            problems_dir=problems_dir,
            templates_dir=TEMPLATES_DIR,
        )

    def run_generators():
        with patch(
            "orchestrator.model_router.call_model", side_effect=_fake_call_model
        ) as mock_call:
            result = pipeline.run_pipeline(
                "p1",
                only_step="generators_draft",
                prompts_dir=PROMPTS_DIR,
                problems_dir=problems_dir,
                templates_dir=TEMPLATES_DIR,
            )
        return result, mock_call

    result, mock_call = run_generators()
    assert result.outcomes[0].status == pipeline.OUTCOME_ERROR
    assert "'tests_plan_from_design' step must succeed first" in result.outcomes[0].detail
    mock_call.assert_not_called()

    plan_path = problems_dir / "p1" / "authoring" / "tests_plan.yaml"
    plan_path.write_text(_TESTS_PLAN_YAML, encoding="utf-8")
    result, mock_call = run_generators()
    assert result.ok
    assert "### gen_rand.cpp" in mock_call.call_args.args[2]
    assert (problems_dir / "p1" / "generators" / "gen_rand.cpp").exists()


def test_compute_step_statuses_matches_cache_hits_after_full_run(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)

    statuses, spec_error = pipeline.compute_step_statuses(
        "p1", prompts_dir=PROMPTS_DIR, problems_dir=problems_dir
    )
    assert spec_error is None
    by_name = {s.step_name: s.state for s in statuses}
    assert by_name["checker_draft"] == pipeline.STATUS_SKIPPED_OPTIONAL
    cached_steps = [s for s in pipeline.STEP_ORDER if s not in _SKIPPED_STEPS]
    assert {s: by_name[s] for s in cached_steps} == {
        s: pipeline.STATUS_CACHE_HIT for s in cached_steps
    }


def test_compute_step_statuses_not_run_when_no_cache(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    statuses, spec_error = pipeline.compute_step_statuses(
        "p1", prompts_dir=PROMPTS_DIR, problems_dir=problems_dir
    )
    assert spec_error is None
    assert statuses[0].state == pipeline.STATUS_NOT_RUN


def test_compute_step_statuses_stale_after_spec_edit(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)

    content = (spec_file).read_text(encoding="utf-8")
    content = content.replace(
        "There's a graph of cities and roads", "There's a graph of cities and roads (edited)"
    )
    (spec_file).write_text(content, encoding="utf-8")

    statuses, _ = pipeline.compute_step_statuses(
        "p1", prompts_dir=PROMPTS_DIR, problems_dir=problems_dir
    )
    by_name = {s.step_name: s for s in statuses}
    assert by_name["statement_draft"].state == pipeline.STATUS_STALE
    # steps 2-4 don't depend on statement_draft — their cache isn't touched
    assert by_name["constraints_pick"].state == pipeline.STATUS_CACHE_HIT


def test_compute_step_statuses_uncertain_entry_never_reported_as_cache_hit():
    # run_generative_step (see orchestrator/steps/base.py) deliberately doesn't
    # write a CacheEntry with status: uncertain — "not run" in compute_step_statuses
    # is correct for this case (see test_uncertain_step_stops_pipeline_...
    # above: the next run calls the model again anyway). This check is
    # that the status logic doesn't give "cache hit" for status=uncertain at all,
    # even if such an entry ever appeared on disk (cache.py,
    # is_cache_valid, already guarantees this and is covered by tests there).
    from orchestrator.cache import UNCERTAIN_STATUS, CacheEntry, is_cache_valid

    entry = CacheEntry("h", "p", "model", UNCERTAIN_STATUS, "2026-01-01T00:00:00Z")
    assert is_cache_valid(entry, "h", "p") is False


def test_compute_step_statuses_not_run_after_uncertain_run(spec_file, tmp_path):
    # run_generative_step doesn't write a CacheEntry with status: uncertain (see
    # test_run_generative_step_uncertain_raises_and_writes_nothing in
    # tests/test_steps_base.py) — so the status for such a step is "not run",
    # not "uncertain": there's simply no cache, and the next run calls the
    # model again, which is what's required (CLAUDE.md, "a failure due to missing data
    # must surface on every run").
    problems_dir = tmp_path / "problems"
    uncertain_response = ModelResponse(
        status="uncertain",
        artifacts={},
        notes=[
            {
                "field": "statement_draft.formal_output_sketch",
                "kind": "uncertain",
                "explanation": "no precision given",
            }
        ],
    )
    with patch("orchestrator.model_router.call_model", return_value=uncertain_response):
        _run(problems_dir)

    statuses, _ = pipeline.compute_step_statuses(
        "p1", prompts_dir=PROMPTS_DIR, problems_dir=problems_dir
    )
    assert statuses[0].state == pipeline.STATUS_NOT_RUN


def test_compute_step_statuses_reports_spec_error(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    statuses, spec_error = pipeline.compute_step_statuses(
        "does-not-exist", prompts_dir=PROMPTS_DIR, problems_dir=problems_dir
    )
    assert statuses == []
    assert spec_error is not None


def _break_reference(spec_file):
    # A shared reference — every step gets it, starting from the first.
    path = spec_file
    content = path.read_text(encoding="utf-8")
    content = content.replace(
        "problem_id: p1\n", "problem_id: p1\nreferences:\n  - examples/no-such-task\n", 1
    )
    path.write_text(content, encoding="utf-8")


def test_missing_reference_stops_pipeline_before_calling_model(spec_file, tmp_path):
    _break_reference(spec_file)
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model) as mock_call:
        result = _run(problems_dir)

    assert not result.ok
    assert [(o.step_name, o.status) for o in result.outcomes] == [("statement_draft", "error")]
    assert "no-such-task" in result.outcomes[0].detail
    mock_call.assert_not_called()


def test_compute_step_statuses_blocked_by_missing_reference(spec_file, tmp_path):
    _break_reference(spec_file)

    statuses, error = pipeline.compute_step_statuses(
        "p1",
        prompts_dir=PROMPTS_DIR,
        problems_dir=tmp_path / "problems",
        templates_dir=TEMPLATES_DIR,
    )

    assert error is None
    by_step = {s.step_name: s for s in statuses}
    assert by_step["statement_draft"].state == pipeline.STATUS_BLOCKED
    assert "no-such-task" in by_step["statement_draft"].detail


# --- what exactly changed, a model change, llm accept ---------------------


def _statuses(problems_dir, prompts_dir=PROMPTS_DIR):
    statuses, spec_error = pipeline.compute_step_statuses(
        "p1",
        prompts_dir=prompts_dir,
        problems_dir=problems_dir,
        templates_dir=TEMPLATES_DIR,
    )
    assert spec_error is None
    return {s.step_name: s for s in statuses}


def _accept(problems_dir, **kwargs):
    statuses, spec_error = pipeline.accept_steps(
        "p1",
        prompts_dir=PROMPTS_DIR,
        problems_dir=problems_dir,
        templates_dir=TEMPLATES_DIR,
        **kwargs,
    )
    assert spec_error is None
    return {s.step_name: s for s in statuses}


def _edit_legend(spec_file):
    content = (spec_file).read_text(encoding="utf-8")
    content = content.replace(
        "There's a graph of cities and roads", "There's a graph of cities and roads (edited)"
    )
    (spec_file).write_text(content, encoding="utf-8")


def test_stale_detail_names_changed_spec_field(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)
    _edit_legend(spec_file)

    detail = _statuses(problems_dir)["statement_draft"].detail
    assert detail == "spec (or upstream artifact) changed: spec: legend_sketch"


def test_stale_detail_names_changed_prompt_file(spec_file, tmp_path):
    import shutil

    problems_dir = tmp_path / "problems"
    prompts_dir = tmp_path / "prompts"
    shutil.copytree(PROMPTS_DIR, prompts_dir)
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        pipeline.run_pipeline(
            "p1",
            prompts_dir=prompts_dir,
            problems_dir=problems_dir,
            templates_dir=TEMPLATES_DIR,
        )
    system_md = prompts_dir / "statement_draft" / "system.md"
    system_md.write_text(system_md.read_text(encoding="utf-8") + "\nedit\n", encoding="utf-8")

    detail = _statuses(problems_dir, prompts_dir)["statement_draft"].detail
    assert detail == "prompt template changed: prompt: statement_draft/system.md"


def test_stale_detail_for_cache_entry_without_parts(spec_file, tmp_path):
    import json

    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)
    cache_file = problems_dir / "p1" / ".cache" / "statement_draft.json"
    raw = json.loads(cache_file.read_text(encoding="utf-8"))
    del raw["input_parts"], raw["prompt_parts"], raw["accepted"]
    cache_file.write_text(json.dumps(raw), encoding="utf-8")
    _edit_legend(spec_file)

    detail = _statuses(problems_dir)["statement_draft"].detail
    assert "spec (or upstream artifact) changed" in detail
    assert "predates per-part hashes" in detail


def test_model_change_invalidates_cache(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)

    with patch.dict("orchestrator.model_router.STEP_TO_MODEL", {"statement_draft": "strong-model"}):
        assert _statuses(problems_dir)["statement_draft"].detail == (
            "model changed (medium-model -> strong-model)"
        )
        with patch(
            "orchestrator.model_router.call_model", side_effect=_fake_call_model
        ) as mock_call:
            result = _run(problems_dir)

    assert [c.args[0] for c in mock_call.call_args_list] == ["statement_draft"]
    outcome = result.outcomes[0]
    assert outcome.detail == (
        "regenerated: model changed (medium-model -> strong-model); revising 5 current file(s)"
    )


def test_accept_makes_stale_step_a_cache_hit_without_calling_model(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)
    _edit_legend(spec_file)

    with patch("orchestrator.model_router.call_model") as mock_call:
        accepted = _accept(problems_dir)
        result = _run(problems_dir)

    mock_call.assert_not_called()
    assert accepted["statement_draft"].state == pipeline.STATUS_ACCEPTED
    assert "spec: legend_sketch" in accepted["statement_draft"].detail
    assert accepted["constraints_pick"].state == pipeline.STATUS_CACHE_HIT
    assert result.outcomes[0].status == pipeline.OUTCOME_CACHE_HIT

    from orchestrator.cache import load_cache_entry

    entry = load_cache_entry("p1", "statement_draft", problems_dir=problems_dir)
    assert entry.accepted is True
    assert entry.status == "confirmed"


def test_accept_after_hand_edited_constraints_yaml_accepts_downstream_steps(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)
    (problems_dir / "p1" / "authoring" / "constraints.yaml").write_text(
        _CONSTRAINTS_YAML.replace("100000", "200000"), encoding="utf-8"
    )

    before = _statuses(problems_dir)
    assert before["tests_plan"].detail == (
        "spec (or upstream artifact) changed: upstream: constraints.yaml"
    )

    accepted = _accept(problems_dir)
    assert accepted["tests_plan"].state == pipeline.STATUS_ACCEPTED
    assert accepted["solutions_main"].state == pipeline.STATUS_ACCEPTED
    after = _statuses(problems_dir)
    assert after["tests_plan"].state == pipeline.STATUS_CACHE_HIT
    assert after["solutions_main"].state == pipeline.STATUS_CACHE_HIT


def test_accept_only_step_leaves_other_steps_stale(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)
    (problems_dir / "p1" / "authoring" / "constraints.yaml").write_text(
        _CONSTRAINTS_YAML.replace("100000", "200000"), encoding="utf-8"
    )

    accepted = _accept(problems_dir, only_step="solutions_main")
    assert list(accepted) == ["solutions_main"]
    after = _statuses(problems_dir)
    assert after["solutions_main"].state == pipeline.STATUS_CACHE_HIT
    assert after["tests_plan"].state == pipeline.STATUS_STALE


def test_accept_refuses_steps_never_generated(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    accepted = _accept(problems_dir)
    assert accepted["statement_draft"].state == pipeline.STATUS_NOT_ACCEPTED
    assert not (problems_dir / "p1" / ".cache").exists()


def test_accept_refuses_step_with_missing_artifact(spec_file, tmp_path):
    import shutil

    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)
    shutil.rmtree(problems_dir / "p1" / "statement")

    accepted = _accept(problems_dir)
    assert accepted["statement_draft"].state == pipeline.STATUS_NOT_ACCEPTED
    assert "artifact is missing" in accepted["statement_draft"].detail


def test_accept_refuses_uncertain_step(spec_file, tmp_path):
    from orchestrator.cache import (
        UNCERTAIN_STATUS,
        CacheEntry,
        load_cache_entry,
        save_cache_entry,
    )

    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)
    save_cache_entry(
        "p1",
        "statement_draft",
        CacheEntry("h", "p", "medium-model", UNCERTAIN_STATUS, "t"),
        problems_dir=problems_dir,
    )

    accepted = _accept(problems_dir)
    assert accepted["statement_draft"].state == pipeline.STATUS_NOT_ACCEPTED
    assert load_cache_entry("p1", "statement_draft", problems_dir=problems_dir).status == (
        UNCERTAIN_STATUS
    )


# --- An unapplied model response and `llm apply` ---


def _failing_statement_check(expected, spec=None):
    """A check of the statement's file set that rejects any response — like
    a bug in the orchestrator's code that will be fixed later."""

    def validate(artifacts):
        raise ValueError("the set of files does not match")

    return validate


def _run_with_failing_statement_check(problems_dir, **kwargs):
    with (
        patch(
            "orchestrator.steps.statement_draft._validate_statement_artifacts",
            _failing_statement_check,
        ),
        patch("orchestrator.model_router.call_model", side_effect=_fake_call_model) as mock_call,
    ):
        result = _run(problems_dir, **kwargs)
    return result, mock_call


def _apply(problems_dir, **kwargs):
    with patch("orchestrator.model_router.call_model") as mock_call:
        result = _run(problems_dir, apply_pending=True, **kwargs)
    mock_call.assert_not_called()
    return result


def test_rejected_response_stops_pipeline_with_conflict_and_is_saved(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    result, mock_call = _run_with_failing_statement_check(problems_dir)

    assert not result.ok
    assert mock_call.call_count == 1
    [outcome] = result.outcomes
    assert outcome.step_name == "statement_draft"
    assert outcome.status == pipeline.OUTCOME_CONFLICT
    assert all(
        reason == "the response is not applied as a whole" for _, reason in outcome.conflicts
    )
    assert "the set of files does not match — nothing of the response is applied" in outcome.detail
    assert "llm accept --step statement_draft" in outcome.detail
    assert "llm apply --step statement_draft" in outcome.detail
    problem_dir = problems_dir / "p1"
    assert not (problem_dir / "statement").exists()
    assert (outcome.conflicts_dir / "statement" / "ru" / "legend.tex").is_file()
    assert (problem_dir / ".cache" / "statement_draft.response.json").is_file()
    status = _statuses(problems_dir)["statement_draft"]
    assert status.state == pipeline.STATUS_CONFLICT
    assert "unresolved conflicts" in status.detail
    assert "llm apply --step statement_draft" in status.detail


def _resolve_statement_conflict(problems_dir, conflicts_dir):
    """The author resolves a conflict: takes the model's version and deletes the directory."""
    import shutil

    shutil.copytree(conflicts_dir / "statement", problems_dir / "p1" / "statement")
    shutil.rmtree(conflicts_dir)


def test_generate_does_not_call_model_for_step_with_unresolved_conflicts(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    _run_with_failing_statement_check(problems_dir)

    with patch("orchestrator.model_router.call_model") as mock_call:
        result = _run(problems_dir)

    mock_call.assert_not_called()
    [outcome] = result.outcomes
    assert outcome.status == pipeline.OUTCOME_CONFLICT
    assert "unresolved conflicts" in outcome.detail
    assert "--force" in outcome.detail


def test_accept_after_resolving_conflicts_makes_step_a_cache_hit(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    [outcome] = _run_with_failing_statement_check(problems_dir)[0].outcomes

    refused = _accept(problems_dir, only_step="statement_draft")["statement_draft"]
    assert refused.state == pipeline.STATUS_NOT_ACCEPTED
    assert "unresolved conflicts" in refused.detail

    _resolve_statement_conflict(problems_dir, outcome.conflicts_dir)
    assert "resolved" in _statuses(problems_dir)["statement_draft"].detail
    accepted = _accept(problems_dir, only_step="statement_draft")["statement_draft"]

    assert accepted.state == pipeline.STATUS_ACCEPTED
    assert "conflicts resolved" in accepted.detail
    status = _statuses(problems_dir)["statement_draft"]
    assert (status.state, status.detail) == (pipeline.STATUS_CACHE_HIT, "")
    # An accepted step no longer offers to apply the saved response.
    assert not (problems_dir / "p1" / ".cache" / "statement_draft.response.json").exists()


def test_apply_writes_saved_response_without_calling_model(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    _run_with_failing_statement_check(problems_dir)

    result = _apply(problems_dir)

    assert result.ok
    statuses = {o.step_name: o.status for o in result.outcomes}
    assert statuses["statement_draft"] == "confirmed"
    assert statuses["constraints_pick"] == pipeline.OUTCOME_NO_PENDING
    problem_dir = problems_dir / "p1"
    assert (problem_dir / "statement" / "ru" / "legend.tex").read_text(encoding="utf-8") == "tex"
    assert not (problem_dir / ".cache" / "statement_draft.response.json").exists()
    status = _statuses(problems_dir)["statement_draft"]
    assert (status.state, status.detail) == (pipeline.STATUS_CACHE_HIT, "")


def test_apply_refuses_response_received_for_another_input(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    _run_with_failing_statement_check(problems_dir)
    _edit_legend(spec_file)

    result = _apply(problems_dir)

    assert not result.ok
    [outcome] = result.outcomes
    assert outcome.status == pipeline.OUTCOME_ERROR
    assert "different input" in outcome.detail
    assert "spec: legend_sketch" in outcome.detail
    assert not (problems_dir / "p1" / "statement").exists()
    assert (problems_dir / "p1" / ".cache" / "statement_draft.response.json").is_file()


def test_apply_revises_current_files_like_the_failed_run(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)
    _edit_legend(spec_file)
    revised = ModelResponse(
        status="confirmed",
        artifacts={"legend.tex": "new tex"},
        notes=[],
        unchanged=["input_format.tex", "output_format.tex", "notes.tex", "examples/example_1.txt"],
    )
    with (
        patch(
            "orchestrator.steps.statement_draft._validate_statement_artifacts",
            _failing_statement_check,
        ),
        patch("orchestrator.model_router.call_model", return_value=revised),
    ):
        _run(problems_dir, only_step="statement_draft")

    result = _apply(problems_dir, only_step="statement_draft")

    assert result.ok
    statement_dir = problems_dir / "p1" / "statement" / "ru"
    assert (statement_dir / "legend.tex").read_text(encoding="utf-8") == "new tex"
    assert (statement_dir / "notes.tex").read_text(encoding="utf-8") == "tex"


def test_apply_refuses_revision_when_current_files_are_gone(spec_file, tmp_path):
    import shutil

    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)
    _edit_legend(spec_file)
    _run_with_failing_statement_check(problems_dir, only_step="statement_draft")
    shutil.rmtree(problems_dir / "p1" / "statement")
    (problems_dir / "p1" / "authoring" / "scoring.yaml").unlink()

    result = _apply(problems_dir, only_step="statement_draft")

    assert not result.ok
    assert "there are none on disk now" in result.outcomes[0].detail


def test_apply_without_saved_responses_has_nothing_to_do(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    result = _apply(problems_dir)

    assert result.ok
    statuses = {o.step_name: o.status for o in result.outcomes}
    assert statuses["checker_draft"] == pipeline.OUTCOME_SKIPPED_OPTIONAL
    assert {s for s, v in statuses.items() if v != pipeline.OUTCOME_SKIPPED_OPTIONAL} == {
        s for s in pipeline.STEP_ORDER if s not in _SKIPPED_STEPS
    }
    assert set(statuses.values()) <= {
        pipeline.OUTCOME_NO_PENDING,
        pipeline.OUTCOME_SKIPPED_OPTIONAL,
    }


def test_failed_local_run_stops_then_its_stage_revises_with_the_report(
    spec_file, tmp_path, monkeypatch
):
    from orchestrator.checks.solutions_run import SolutionOutcome, SolutionsRunResult
    from orchestrator.checks.solutions_run import TestOutcome as Outcome
    from orchestrator.llm_report import COMMENT_MARKER
    from orchestrator.steps import solutions_check

    main = "ma_cpp_sum_draft.cpp"
    failing = SolutionsRunResult(
        full=True,
        solutions=[
            SolutionOutcome(
                main, "ok", frozenset({"OK"}), tests=[Outcome("test 2", "TL", 3.0, generated=True)]
            )
        ],
    )
    monkeypatch.setattr(solutions_check, "run_solutions", lambda *a, **kw: failing)
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        result = _run(problems_dir)

    assert not result.ok
    assert (result.outcomes[-1].step_name, result.outcomes[-1].status) == (
        "run_main",
        pipeline.OUTCOME_FAILED,
    )

    # Nothing changed: the run isn't repeated, the stage revises with the report — and the
    # author's comment from it.
    report = problems_dir / "p1" / "llm_reports" / "run_main.md"
    report.parent.mkdir(exist_ok=True)
    report.write_text(f"# run_main\n\n{COMMENT_MARKER}\nuse a heap\n", encoding="utf-8")
    statuses = _statuses(problems_dir)
    assert statuses["solutions_main"].state == pipeline.STATUS_STALE
    assert statuses["run_main"].state == pipeline.STATUS_FAILED
    responses = dict(_RESPONSES)
    responses["solutions_main"] = ModelResponse(
        status="confirmed", artifacts={main: "int main() { /* faster */ }"}
    )
    monkeypatch.setattr(
        solutions_check, "run_solutions", lambda *a, full=False, **kw: SolutionsRunResult(full=full)
    )
    with patch(
        "orchestrator.model_router.call_model", side_effect=lambda step, *a, **kw: responses[step]
    ) as mock_call:
        result = _run(problems_dir)

    assert result.ok
    first = mock_call.call_args_list[0]
    assert first.args[0] == "solutions_main"
    assert "test 2: TL" in first.args[2] and "use a heap" in first.args[2]
    main_outcome = next(o for o in result.outcomes if o.step_name == "solutions_main")
    assert main_outcome.detail.startswith("the local run 'run_main' failed on " + main)

    # After the revision the stage is a cache hit again.
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model) as mock_call:
        _run(problems_dir)
    mock_call.assert_not_called()


def test_existing_solutions_of_a_stage_that_never_ran_are_kept(spec_file, tmp_path):
    # Solutions written by the author (or before the stages): no model call for them.
    problems_dir = tmp_path / "problems"
    solutions = problems_dir / "p1" / "solutions"
    solutions.mkdir(parents=True)
    (solutions / "ok_cpp_prefs_draft.cpp").write_text("int main(){}", encoding="utf-8")
    (solutions / "wa_cpp_off_draft.cpp").write_text("int main(){}", encoding="utf-8")

    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model) as mock_call:
        result = _run(problems_dir)

    assert result.ok
    called = [c.args[0] for c in mock_call.call_args_list]
    assert "solutions_main" not in called and "solutions_wrong" not in called
    # No tl solution yet: the slow stage writes it.
    assert "solutions_slow" in called
    outcomes = {o.step_name: o for o in result.outcomes}
    assert outcomes["solutions_main"].status == pipeline.OUTCOME_CACHE_HIT
    assert "kept as is" in outcomes["solutions_main"].detail


def _survivor_responses():
    import yaml

    design = yaml.safe_load(_TESTS_DESIGN_YAML)
    design["survivors"] = [
        {
            "covers": ["solutions/wa_cpp_off_draft.cpp"],
            "status": "proposed",
            "what": "The bound",
            "tests": ["gen_rand -n=1"],
            "repeat": None,
        }
    ]
    responses = dict(_RESPONSES)
    # `safe_dump` sorts the keys — the step keeps the current entries as they are, so the
    # generators stay cache hits of generators_draft.
    responses["tests_survivors"] = ModelResponse(
        status="proposed", artifacts={"tests_design.yaml": yaml.safe_dump(design)}
    )
    return responses


def _stub_survivor(monkeypatch):
    """The local runs: the wa solution survives every test."""
    from orchestrator.checks.solutions_run import SolutionOutcome, SolutionsRunResult
    from orchestrator.checks.solutions_run import TestOutcome as Outcome
    from orchestrator.steps import solutions_check

    survivor = SolutionOutcome(
        "wa_cpp_off_draft.cpp",
        "wa",
        frozenset({"OK", "WA"}),
        tests=[Outcome("test 1", "OK", generated=True)],
        required=frozenset({"WA"}),
    )
    monkeypatch.setattr(
        solutions_check,
        "run_solutions",
        lambda *a, **kw: SolutionsRunResult(full=True, solutions=[survivor]),
    )


@pytest.mark.parametrize("rounds, survivor_calls", [(1, 1), (2, 2), (0, 0)])
def test_survivor_rounds_extend_the_plan_and_rerun_its_code(
    spec_file, tmp_path, monkeypatch, rounds, survivor_calls
):
    _stub_survivor(monkeypatch)
    responses = _survivor_responses()
    problems_dir = tmp_path / "problems"
    with patch(
        "orchestrator.model_router.call_model", side_effect=lambda step, *a, **kw: responses[step]
    ) as mock_call:
        result = _run(problems_dir, survivor_rounds=rounds)

    assert result.ok
    called = [c.args[0] for c in mock_call.call_args_list]
    assert called.count("tests_survivors") == survivor_calls
    rechecks = [o for o in result.outcomes if o.status == pipeline.OUTCOME_RECHECK]
    assert len(rechecks) == survivor_calls
    if rounds == 1:
        # A round runs only the code of the plan and the local runs, not the whole order.
        after = result.outcomes[result.outcomes.index(rechecks[0]) + 1 :]
        assert [o.step_name for o in after] == SURVIVOR_RECHECK_STEPS
    if survivor_calls:
        # The extended plan: the script is written again, the solutions run again.
        assert called[called.index("tests_survivors") + 1] == "test_script_draft"
        plan = (problems_dir / "p1" / "authoring" / "tests_plan.yaml").read_text()
        assert "solutions/wa_cpp_off_draft.cpp" in plan
    else:
        outcome = next(o for o in result.outcomes if o.step_name == "tests_survivors")
        assert outcome.status == pipeline.OUTCOME_SKIPPED_OPTIONAL

    # The survivors are the same: the next run doesn't call the model for them again.
    with patch(
        "orchestrator.model_router.call_model", side_effect=lambda step, *a, **kw: responses[step]
    ) as mock_call:
        _run(problems_dir, survivor_rounds=1 if rounds else 0)
    assert "tests_survivors" not in [c.args[0] for c in mock_call.call_args_list]


def test_manual_design_edit_rebuilds_the_plan_without_calling_its_model(
    spec_file, tmp_path, monkeypatch
):
    _stub_survivor(monkeypatch)
    responses = _survivor_responses()
    problems_dir = tmp_path / "problems"
    with patch(
        "orchestrator.model_router.call_model", side_effect=lambda step, *a, **kw: responses[step]
    ):
        _run(problems_dir, survivor_rounds=1)
    authoring = problems_dir / "p1" / "authoring"
    design_path = authoring / "tests_design.yaml"
    design = design_path.read_text(encoding="utf-8")

    # A comment changes nothing, an edited test — the plan and the script written from it.
    design_path.write_text("# checked\n" + design, encoding="utf-8")
    assert _statuses(problems_dir)["tests_plan_from_design"].state == pipeline.STATUS_CACHE_HIT
    design_path.write_text(design.replace("-n=maxN", "-n=7"), encoding="utf-8")
    statuses = _statuses(problems_dir)
    assert statuses["tests_plan"].state == pipeline.STATUS_CACHE_HIT
    assert statuses["tests_plan_from_design"].state == pipeline.STATUS_STALE

    with patch(
        "orchestrator.model_router.call_model", side_effect=lambda step, *a, **kw: responses[step]
    ) as mock_call:
        result = _run(problems_dir, survivor_rounds=0)

    assert result.ok
    assert [c.args[0] for c in mock_call.call_args_list] == ["test_script_draft"]
    plan = (authoring / "tests_plan.yaml").read_text(encoding="utf-8")
    assert "gen_rand -n=7" in plan
    # The test for the surviving solution is in the design, so in the rebuilt plan too.
    assert "solutions/wa_cpp_off_draft.cpp" in plan


def test_failed_local_tests_stop_then_the_test_steps_revise_with_the_report(
    spec_file, tmp_path, monkeypatch
):
    from orchestrator.checks.local_tests import ISSUE_GENERATOR_RUN
    from orchestrator.checks.local_tests import TestIssue as Issue
    from orchestrator.steps import tests_check

    error = "test 2: gen_rand exit code 3: FAIL Opts: unknown key 'n'"
    issue = Issue(ISSUE_GENERATOR_RUN, error, "gen_rand > $", 1, "gen_rand")
    monkeypatch.setattr(tests_check, "_run", lambda *a, **kw: ([issue], [], {None: 1}))
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        result = _run(problems_dir)

    assert not result.ok
    assert (result.outcomes[-1].step_name, result.outcomes[-1].status) == (
        "run_tests",
        pipeline.OUTCOME_FAILED,
    )
    statuses = _statuses(problems_dir)
    assert statuses["run_tests"].state == pipeline.STATUS_FAILED
    for step in ("tests_plan", "generators_draft", "test_script_draft"):
        assert statuses[step].state == pipeline.STATUS_STALE

    # The plan and the generators revise with the errors; the generators changed, so the
    # script, after them, doesn't revise with the same errors. The fixed generator makes
    # the run pass.
    responses = dict(_RESPONSES)
    responses["generators_draft"] = ModelResponse(
        status="confirmed", artifacts={"gen_rand.cpp": "int main() { /* reads n */ }"}
    )
    monkeypatch.setattr(tests_check, "_run", lambda *a, **kw: ([], [], {None: 1}))
    with patch(
        "orchestrator.model_router.call_model", side_effect=lambda step, *a, **kw: responses[step]
    ) as mock_call:
        result = _run(problems_dir)

    assert result.ok
    calls = mock_call.call_args_list[:2]
    assert [call.args[0] for call in calls] == ["tests_plan", "generators_draft"]
    assert "test_script_draft" not in [call.args[0] for call in mock_call.call_args_list]
    assert all(error in call.args[2] for call in calls)
    plan_outcome = next(o for o in result.outcomes if o.step_name == "tests_plan")
    assert plan_outcome.detail.startswith("the local tests 'run_tests' failed")

    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model) as mock_call:
        _run(problems_dir)
    mock_call.assert_not_called()


def _stub_local_tests_failing_on(monkeypatch, problems_dir, broken_generator):
    """`run_tests` fails while `generators/gen_rand.cpp` is `broken_generator`."""
    from orchestrator.checks.local_tests import ISSUE_GENERATOR_RUN
    from orchestrator.checks.local_tests import TestIssue as Issue
    from orchestrator.steps import tests_check

    issue = Issue(ISSUE_GENERATOR_RUN, "test 2: gen_rand exit code 3", "gen_rand > $", 1)
    generator = problems_dir / "p1" / "generators" / "gen_rand.cpp"

    def run(*args, **kwargs):
        broken = generator.read_text(encoding="utf-8") == broken_generator
        return ([issue] if broken else [], [], {None: 1})

    monkeypatch.setattr(tests_check, "_run", run)


def test_failed_local_tests_are_revised_in_the_same_run(spec_file, tmp_path, monkeypatch):
    problems_dir = tmp_path / "problems"
    _stub_local_tests_failing_on(monkeypatch, problems_dir, "int main(){}")
    generators = iter(["int main(){}", "int main() { /* fixed */ }"])
    responses = dict(_RESPONSES)

    def call(step, *args, **kwargs):
        if step == "generators_draft":
            return ModelResponse(status="confirmed", artifacts={"gen_rand.cpp": next(generators)})
        return responses[step]

    with patch("orchestrator.model_router.call_model", side_effect=call) as mock_call:
        result = _run(problems_dir, revise_attempts=1)

    assert result.ok
    names = [o.step_name for o in result.outcomes]
    gate = names.index("run_tests")
    assert result.outcomes[gate].status == pipeline.OUTCOME_FAILED
    assert result.outcomes[gate + 1].status == pipeline.OUTCOME_RECHECK
    # The test steps revise, the run passes, the pipeline goes on to the end.
    assert names[gate + 2 : gate + 7] == [
        "tests_plan",
        "tests_plan_from_design",
        "generators_draft",
        "test_script_draft",
        "run_tests",
    ]
    assert result.outcomes[gate + 6].status == pipeline.OUTCOME_CONFIRMED
    assert names[-1] == "tests_survivors"
    # The run revises itself: the failure doesn't advise running 'llm generate' again.
    assert "llm generate" not in result.outcomes[gate].detail
    called = [c.args[0] for c in mock_call.call_args_list]
    assert called.count("generators_draft") == 2


def test_revisions_stop_once_the_attempts_run_out(spec_file, tmp_path, monkeypatch):
    problems_dir = tmp_path / "problems"
    _stub_local_tests_failing_on(monkeypatch, problems_dir, "int main(){}")

    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model) as mock_call:
        result = _run(problems_dir, revise_attempts=1)

    assert not result.ok
    assert (result.outcomes[-1].step_name, result.outcomes[-1].status) == (
        "run_tests",
        pipeline.OUTCOME_FAILED,
    )
    rechecks = [o for o in result.outcomes if o.status == pipeline.OUTCOME_RECHECK]
    assert len(rechecks) == 1
    called = [c.args[0] for c in mock_call.call_args_list]
    assert called.count("generators_draft") == 2


def test_failed_stage_run_is_revised_in_the_same_run(spec_file, tmp_path, monkeypatch):
    from orchestrator.checks.solutions_run import SolutionOutcome, SolutionsRunResult
    from orchestrator.checks.solutions_run import TestOutcome as Outcome
    from orchestrator.steps import solutions_check

    main = "ma_cpp_sum_draft.cpp"
    problems_dir = tmp_path / "problems"
    path = problems_dir / "p1" / "solutions" / main

    def run(*args, full=False, **kwargs):
        if path.read_text(encoding="utf-8") != "int main(){}":
            return SolutionsRunResult(full=full)
        test = Outcome("test 2", "TL", 3.0, generated=True)
        return SolutionsRunResult(
            full=True, solutions=[SolutionOutcome(main, "ok", frozenset({"OK"}), tests=[test])]
        )

    monkeypatch.setattr(solutions_check, "run_solutions", run)
    mains = iter(["int main(){}", "int main() { /* faster */ }"])

    def call(step, *args, **kwargs):
        if step == "solutions_main":
            return ModelResponse(status="confirmed", artifacts={main: next(mains)})
        return _RESPONSES[step]

    with patch("orchestrator.model_router.call_model", side_effect=call) as mock_call:
        result = _run(problems_dir, revise_attempts=1)

    assert result.ok
    called = [c.args[0] for c in mock_call.call_args_list]
    assert called.count("solutions_main") == 2
    assert "test 2: TL" in mock_call.call_args_list[called.index("solutions_main", 7)].args[2]


def test_no_revisions_without_attempts(spec_file, tmp_path, monkeypatch):
    problems_dir = tmp_path / "problems"
    _stub_local_tests_failing_on(monkeypatch, problems_dir, "int main(){}")

    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        result = _run(problems_dir, revise_attempts=0)

    assert not result.ok
    assert result.outcomes[-1].step_name == "run_tests"
    assert not [o for o in result.outcomes if o.status == pipeline.OUTCOME_RECHECK]
    # Not revised in this run: the failure advises running 'llm generate' again.
    assert "run 'llm generate' again" in result.outcomes[-1].detail


def test_solutions_groups_runs_only_with_groups_of_their_own(spec_file, tmp_path):
    problems_dir = tmp_path / "problems"
    group_solution = "// passes groups: [1]\nint main(){}"
    responses = {
        **_RESPONSES,
        "solutions_groups": ModelResponse(
            status="proposed", artifacts={"tl_cpp_brute_draft.cpp": group_solution}, notes=[]
        ),
    }
    with patch(
        "orchestrator.model_router.call_model",
        side_effect=lambda step, *args, **kwargs: responses[step],
    ) as mock_call:
        first = _run(problems_dir)
        # Groups with limits of their own appear (as if the author edited constraints.yaml).
        constraints = problems_dir / "p1" / "authoring" / "constraints.yaml"
        constraints.write_text(
            _CONSTRAINTS_YAML + "test_groups:\n  - name: '1'\n    variables:\n      N: {max: 10}\n"
            "    points: 100\n",
            encoding="utf-8",
        )
        mock_call.reset_mock()
        stage = _run(problems_dir, only_step="solutions_groups")
        gate = _run(problems_dir, only_step="run_groups")

    statuses = {o.step_name: o.status for o in first.outcomes}
    assert statuses["solutions_groups"] == pipeline.OUTCOME_SKIPPED_OPTIONAL
    assert [(o.step_name, o.status) for o in stage.outcomes] == [
        ("solutions_groups", pipeline.OUTCOME_PROPOSED)
    ]
    assert [(o.step_name, o.status) for o in gate.outcomes] == [
        ("run_groups", pipeline.OUTCOME_CONFIRMED)
    ]
    assert [c.args[0] for c in mock_call.call_args_list] == ["solutions_groups"]
    problem_dir = problems_dir / "p1"
    path = problem_dir / "solutions" / "tl_cpp_brute_draft.cpp"
    assert path.read_text(encoding="utf-8") == group_solution
    # A `tl` solution, but the groups stage's: the slow stage doesn't own it.
    from orchestrator.steps.solutions import STAGES

    assert "tl_cpp_brute_draft.cpp" not in STAGES["slow"].owned(problem_dir)
    assert "tl_cpp_brute_draft.cpp" in STAGES["groups"].owned(problem_dir)
