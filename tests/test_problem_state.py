"""The state of a problem as data (`orchestrator/problem_state.py`)."""

from test_cascade import _edit_spec, problems_dir, spec_file  # noqa: F401

from orchestrator.problem_state import collect_llm_state
from orchestrator.step_order import LLM_STEPS


def _files(root):
    return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}


def test_state_has_every_step_and_the_forecast_and_changes_no_file(problems_dir):  # noqa: F811
    _edit_spec(problems_dir, "N = 1 (the minimal case)", "N = 2")
    before = _files(problems_dir)

    state = collect_llm_state("p1", problems_dir=problems_dir)

    assert [status.step_name for status in state.statuses] == LLM_STEPS
    assert state.spec_error is None
    assert state.forecast.running == ["tests_plan"]
    assert state.review_marks == state.spec_differences == state.failed_attempts == []
    assert _files(problems_dir) == before


def test_state_names_the_review_marks_of_the_spec(problems_dir):  # noqa: F811
    path = problems_dir / "p1" / "authoring" / "spec.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "# SUGGESTION: x\n", encoding="utf-8")

    warning = collect_llm_state("p1", problems_dir=problems_dir).review_marks

    assert "1 PROPOSED / SUGGESTION mark(s)" in warning[0]
    assert warning[1].endswith("# SUGGESTION: x")


def test_state_of_an_invalid_spec_is_the_error(problems_dir):  # noqa: F811
    path = problems_dir / "p1" / "authoring" / "spec.yaml"
    path.write_text("problem_id: p1\n", encoding="utf-8")

    state = collect_llm_state("p1", problems_dir=problems_dir)

    assert state.spec_error
    assert state.statuses == []
    assert state.forecast.running == []
