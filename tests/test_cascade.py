"""The forecast of `llm status` (`orchestrator/cascade.py`) and `llm generate --until`."""

from unittest.mock import patch

import pytest
from test_pipeline import _fake_call_model, _run, _statuses, spec_file  # noqa: F401

from orchestrator import cli, pipeline
from orchestrator.cascade import forecast_cascade, forecast_lines
from orchestrator.step_order import STEP_ORDER


@pytest.fixture
def problems_dir(spec_file, tmp_path):  # noqa: F811
    """The synthetic problem `p1`, every step up to date."""
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)
    return problems_dir


def _edit_spec(problems_dir, old, new):
    path = problems_dir / "p1" / "authoring" / "spec.yaml"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _forecast(problems_dir):
    return forecast_cascade(list(_statuses(problems_dir).values()))


def test_nothing_to_run_gives_no_forecast(problems_dir):
    assert forecast_lines(_forecast(problems_dir)) == []


def test_stale_design_may_reach_the_generators_and_the_script(problems_dir):
    _edit_spec(problems_dir, 'script_style: "groups"', 'script_style: "flat"')
    forecast = _forecast(problems_dir)

    # The script style is the script's own input too.
    assert forecast.running == ["tests_plan", "test_script_draft"]
    assert forecast.possible == {
        "tests_plan_from_design": ["tests_plan"],
        "generators_draft": ["tests_plan"],
    }
    assert forecast_lines(forecast) == [
        "  model calls of the next 'llm generate': 2 medium; "
        "up to 1 medium more if steps rewrite their files:",
        "    generators_draft — may become stale if tests_plan rewrites its files",
    ]


def test_hand_edited_design_needs_no_call_by_itself(problems_dir):
    path = problems_dir / "p1" / "authoring" / "tests_design.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("-n=maxN", "-n=7"), encoding="utf-8")
    forecast = _forecast(problems_dir)

    assert forecast.running == []
    assert set(forecast.possible) == {"generators_draft", "test_script_draft"}
    assert forecast_lines(forecast)[0].startswith(
        "  model calls of the next 'llm generate': none; up to 2 medium more"
    )


def test_only_the_time_limit_changes_nothing_after_it(problems_dir):
    _edit_spec(problems_dir, "time_limit_seconds: 2.0", "time_limit_seconds: 3.0")
    forecast = _forecast(problems_dir)
    assert forecast.running == []
    assert forecast.possible_calls() == []


def test_changed_main_solution_input_reaches_the_other_ok_solutions():
    statuses = [
        pipeline.StepStatus("solutions_main", pipeline.STATUS_STALE),
        pipeline.StepStatus("solutions_ok", pipeline.STATUS_CACHE_HIT),
        pipeline.StepStatus("solutions_slow", pipeline.STATUS_CACHE_HIT),
    ]
    # For the slow solutions its code is only context.
    assert forecast_cascade(statuses).possible == {"solutions_ok": ["solutions_main"]}


def test_files_kept_as_they_are_are_not_a_call():
    kept = pipeline.StepStatus("solutions_main", pipeline.STATUS_NOT_RUN, "its files already exist")
    assert forecast_cascade([kept]).running == []


def test_dependencies_name_only_earlier_steps():
    for step, sources in pipeline.STEP_DEPENDENCIES.items():
        assert all(STEP_ORDER.index(source) < STEP_ORDER.index(step) for source in sources)


def test_until_runs_the_steps_up_to_the_named_one(spec_file, tmp_path):  # noqa: F811
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model) as call:
        result = _run(tmp_path / "problems", until_step="tests_plan")
    assert result.ok
    assert [o.step_name for o in result.outcomes] == STEP_ORDER[
        : STEP_ORDER.index("tests_plan") + 1
    ]
    assert call.call_args.args[0] == "tests_plan"


def test_until_and_step_exclude_each_other(capsys):
    argv = ["problems/p1", "llm", "generate", "--until", "tests_plan", "--step", "tests_plan"]
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(argv)
    assert "not allowed with argument" in capsys.readouterr().err


def test_status_prints_the_forecast(problems_dir, capsys):
    _edit_spec(problems_dir, 'script_style: "groups"', 'script_style: "flat"')
    base = problems_dir.parent
    cli.main(["--base-dir", str(base), "problems/p1", "llm", "status"])
    assert "may become stale if tests_plan rewrites its files" in capsys.readouterr().out
