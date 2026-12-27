"""The state of a problem as data: everything `orchestrator <problem> llm status` shows —
the statuses of the steps, the forecast of the next `llm generate` and the warnings —
without calling the model, going to the network or changing files.

One function for every reader of the state (the console, the web UI), so that they can't
show different things about the same problem. It prints nothing: how to show it is up to
the reader.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from orchestrator.author_constraints import spec_differences
from orchestrator.cache import PROBLEMS_DIR, PROMPTS_DIR, TEMPLATES_DIR
from orchestrator.cascade import CascadeForecast, forecast_cascade
from orchestrator.pipeline import StepStatus, compute_step_statuses
from orchestrator.spec import SpecValidationError, load_problem_spec, spec_path, spec_review_marks
from orchestrator.steps.tests_survivors import failed_attempts_warning

# How many lines with `init --draft` marks to show in the warning.
_REVIEW_MARKS_SHOWN = 10


@dataclass
class LlmState:
    """The state of the generative steps of one problem. A warning is a list of lines, the
    first of them says what it is about; empty — there's nothing to warn about."""

    statuses: list[StepStatus] = field(default_factory=list)
    # The spec doesn't pass validation: there are no statuses then.
    spec_error: str | None = None
    forecast: CascadeForecast = field(default_factory=CascadeForecast)
    failed_attempts: list[str] = field(default_factory=list)
    review_marks: list[str] = field(default_factory=list)
    spec_differences: list[str] = field(default_factory=list)


def collect_llm_state(
    problem_id: str,
    *,
    prompts_dir: Path = PROMPTS_DIR,
    problems_dir: Path = PROBLEMS_DIR,
    templates_dir: Path = TEMPLATES_DIR,
) -> LlmState:
    statuses, spec_error = compute_step_statuses(
        problem_id,
        prompts_dir=prompts_dir,
        problems_dir=problems_dir,
        templates_dir=templates_dir,
    )
    return LlmState(
        statuses=statuses,
        spec_error=spec_error,
        forecast=forecast_cascade(statuses),
        failed_attempts=failed_attempts_warning(problem_id, problems_dir=problems_dir),
        review_marks=review_marks_warning(problem_id, problems_dir=problems_dir),
        spec_differences=spec_differences_warning(problem_id, problems_dir=problems_dir),
    )


def review_marks_warning(problem_id: str, *, problems_dir: Path) -> list[str]:
    """A warning about unreviewed `init --draft` marks in the spec
    (`spec.spec_review_marks`) — as lines; empty if there are no marks. Doesn't
    stop the command: whether to check each one is up to the author."""
    path = spec_path(problem_id, problems_dir=problems_dir)
    marks = spec_review_marks(path)
    if not marks:
        return []
    lines = [
        f"warning: {path} still has {len(marks)} PROPOSED / SUGGESTION mark(s) from "
        "init --draft — the steps take the spec as the author's decisions: review these "
        "values and remove the marks"
    ]
    lines += [f"  line {number}: {line}" for number, line in marks[:_REVIEW_MARKS_SHOWN]]
    if len(marks) > _REVIEW_MARKS_SHOWN:
        lines.append(f"  ... and {len(marks) - _REVIEW_MARKS_SHOWN} more")
    return lines


def spec_differences_warning(problem_id: str, *, problems_dir: Path) -> list[str]:
    """A warning about the TL/ML and group scoring of the spec that a problem linked to Polygon
    doesn't use (`author_constraints.spec_differences`) — as lines. No readable spec —
    empty: the command that needs it reports that itself."""
    try:
        spec = load_problem_spec(problem_id, problems_dir=problems_dir)
    except (SpecValidationError, OSError):
        return []
    differences = spec_differences(spec, Path(problems_dir) / problem_id)
    if not differences:
        return []
    return [
        "warning: the problem is linked to Polygon — the values of its files are used, not the "
        "spec's:",
        *(f"  {line}" for line in differences),
    ]
