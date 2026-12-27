"""What the pages show, computed from the core's data; no HTML and no HTTP here."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from orchestrator.cascade import calls_text, will_run
from orchestrator.pipeline import (
    STATUS_BLOCKED,
    STATUS_CONFLICT,
    STATUS_FAILED,
    STATUS_NOT_RUN,
    STATUS_UNCERTAIN,
    STATUS_UNKNOWN,
    StepStatus,
)
from orchestrator.polygon.pipeline import compute_polygon_step_statuses
from orchestrator.polygon.state import load_polygon_state
from orchestrator.polygon.steps.base import STATUS_DONE
from orchestrator.problem_paths import (
    PROBLEM_ROOTS,
    is_authoring_name,
    problem_address,
    problem_paths,
)
from orchestrator.problem_state import LlmState
from orchestrator.statement_languages import STATEMENT_DIRNAME
from orchestrator.step_order import ON_DEMAND_STEPS

# The tone of a badge, a CSS class: what is fine, what the next run does, what needs the author.
TONE_OK = "ok"
TONE_RUN = "run"
TONE_BAD = "bad"
TONE_NONE = "none"

# The states `llm generate` can't get past without the author, or that ended badly.
_ATTENTION_STATES = frozenset({STATUS_FAILED, STATUS_CONFLICT, STATUS_UNCERTAIN, STATUS_UNKNOWN})


@dataclass(frozen=True)
class Summary:
    """One badge of the problem list and its explanation."""

    tone: str
    text: str
    detail: str = ""


@dataclass(frozen=True)
class ProblemGroup:
    """The problems of one directory above them: (address, name)."""

    title: str
    problems: list[tuple[str, str]]


def problem_groups(base_dir: Path) -> list[ProblemGroup]:
    """All problems of both roots, by the directory they lie in."""
    groups: dict[str, list[tuple[str, str]]] = {}
    for root in PROBLEM_ROOTS:
        for path in problem_paths(Path(base_dir) / root):
            address = problem_address(root, path)
            parent = PurePosixPath(address).parent.as_posix()
            groups.setdefault(parent, []).append((address, PurePosixPath(address).name))
    return [ProblemGroup(title, problems) for title, problems in groups.items()]


def has_old_layout(problem_dir: Path) -> bool:
    """The problem's files lie where they did before `authoring/` or before the statement
    languages. Any console command on the problem moves them; the UI changes no files."""
    problem_dir = Path(problem_dir)
    if any(path.is_file() and is_authoring_name(path.name) for path in problem_dir.iterdir()):
        return True
    statement = problem_dir / STATEMENT_DIRNAME
    return statement.is_dir() and any(path.is_file() for path in statement.iterdir())


def needs_attention(statuses: list[StepStatus]) -> list[StepStatus]:
    """The steps the author has to look at. A `blocked` step usually just waits for the files
    of a step before it — it is here only if none of those runs."""
    found = []
    earlier_runs = False
    for status in statuses:
        if status.state in _ATTENTION_STATES or (
            status.state == STATUS_BLOCKED and not earlier_runs
        ):
            found.append(status)
        elif status.step_name not in ON_DEMAND_STEPS and will_run(status):
            earlier_runs = True
    return found


def llm_summary(state: LlmState) -> Summary:
    if state.spec_error is not None:
        return Summary(TONE_BAD, "spec error", state.spec_error)
    generated = [s for s in state.statuses if s.step_name not in ON_DEMAND_STEPS]
    attention = needs_attention(state.statuses)
    if attention and all(s.state == STATUS_UNKNOWN for s in attention):
        return Summary(
            TONE_RUN,
            "older cache",
            f"{len(attention)} step(s) cached by an older version: 'llm accept' keeps their results",
        )
    if attention:
        return Summary(
            TONE_BAD,
            f"needs attention: {len(attention)}",
            ", ".join(f"{s.step_name}: {s.state}" for s in attention),
        )
    running = [s for s in generated if will_run(s)]
    if not running:
        return Summary(TONE_OK, "up to date")
    detail = "calls of the next run: " + calls_text(state.forecast.running)
    if generated[0].state == STATUS_NOT_RUN and all(
        s.state in (STATUS_NOT_RUN, STATUS_BLOCKED) for s in running
    ):
        return Summary(TONE_NONE, "not generated yet", detail)
    return Summary(TONE_RUN, f"to run: {len(running)}", detail)


def polygon_summary(problem_id: str, problems_dir: Path) -> Summary:
    """By the local data only: edits made on Polygon aren't visible from here."""
    if load_polygon_state(problem_id, problems_dir=problems_dir) is None:
        return Summary(TONE_NONE, "not linked")
    pending = [
        outcome.step_name
        for outcome in compute_polygon_step_statuses(problem_id, problems_dir=problems_dir)
        if outcome.status != STATUS_DONE
    ]
    if not pending:
        return Summary(TONE_OK, "pushed")
    return Summary(TONE_RUN, f"to push: {len(pending)}", ", ".join(pending))
