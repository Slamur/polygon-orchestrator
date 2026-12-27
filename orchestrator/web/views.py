"""What the pages show, computed from the core's data; no HTML and no HTTP here."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from orchestrator.cascade import CascadeForecast, calls_text, will_run
from orchestrator.model_router import STEP_TO_MODEL
from orchestrator.pipeline import (
    STATUS_BLOCKED,
    STATUS_CACHE_HIT,
    STATUS_CONFLICT,
    STATUS_FAILED,
    STATUS_NOT_RUN,
    STATUS_SKIPPED_OPTIONAL,
    STATUS_STALE,
    STATUS_UNCERTAIN,
    STATUS_UNKNOWN,
    STEP_DEPENDENCIES,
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
from orchestrator.step_order import GATE_STEPS, ON_DEMAND_STEPS
from orchestrator.web.reports import Block, diff_block

# The tone of a badge, a CSS class: what is fine, what the next run does, what needs the author.
TONE_OK = "ok"
TONE_RUN = "run"
TONE_BAD = "bad"
TONE_NONE = "none"

# What each step does, for a reader who doesn't remember the names.
STEP_TITLES: dict[str, str] = {
    "statement_draft": "the statement",
    "constraints_pick": "the limits, the test groups and the validator",
    "constraints_from_spec": "TL/ML and the groups' scoring from the spec",
    "limits_from_constraints": "limits.yaml",
    "validator_tests": "the validator tests",
    "run_validator_tests": "runs the validator on its tests",
    "tests_plan": "the test design",
    "tests_plan_from_design": "the test plan built from the design",
    "generators_draft": "the generators",
    "test_script_draft": "the test script",
    "run_tests": "generates the tests and validates them",
    "scoring_table": "the subtasks table of the statement",
    "checker_draft": "the custom checker",
    "interactor_draft": "the interactor",
    "solutions_main": "the main correct solution",
    "run_main": "runs the main solution",
    "solutions_ok": "the other correct solutions",
    "run_ok": "runs the correct solutions",
    "checker_tests": "the checker tests",
    "run_checker_tests": "runs the checker on its tests",
    "solutions_slow": "the solutions over the time or memory limit",
    "run_slow": "runs the slow solutions",
    "solutions_wrong": "the wrong solutions",
    "run_wrong": "runs the wrong solutions",
    "solutions_groups": "the solutions for particular test groups",
    "run_groups": "runs the solutions for particular groups",
    "tests_survivors": "tests for the wrong solutions no test catches",
    "tutorial_draft": "the tutorial",
}

# The states of the steps in the order of the legend: the tone and what it means.
STATE_LEGEND: dict[str, tuple[str, str]] = {
    STATUS_CACHE_HIT: (TONE_OK, "up to date: nothing the step takes as input changed"),
    STATUS_STALE: (TONE_RUN, "its input changed since the last run, or its files are missing"),
    STATUS_NOT_RUN: (TONE_RUN, "never generated"),
    STATUS_BLOCKED: (TONE_RUN, "its input can't be read yet, usually a file of a step before it"),
    STATUS_FAILED: (TONE_BAD, "the local run found a problem and nothing changed since"),
    STATUS_CONFLICT: (TONE_BAD, "a part of the model's response wasn't applied: resolve by hand"),
    STATUS_UNCERTAIN: (TONE_BAD, "the model needs more data in the spec"),
    STATUS_UNKNOWN: (TONE_RUN, "cached by an older version: 'llm accept' keeps the result"),
    STATUS_SKIPPED_OPTIONAL: (TONE_NONE, "this problem doesn't need it"),
}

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
    of the steps it depends on — it is here only if none of those runs."""
    found = []
    running: set[str] = set()
    for status in statuses:
        if status.step_name in GATE_STEPS:  # they read almost everything
            waits = bool(running)
        else:
            waits = not running.isdisjoint(STEP_DEPENDENCIES.get(status.step_name, ()))
        if status.state in _ATTENTION_STATES or (status.state == STATUS_BLOCKED and not waits):
            found.append(status)
        elif status.step_name not in ON_DEMAND_STEPS and will_run(status):
            running.add(status.step_name)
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


@dataclass(frozen=True)
class StepRow:
    """One step on the problem page."""

    name: str
    title: str
    kind: str  # the model class, a local run or a mechanical step
    state: str
    tone: str
    detail: str
    next_run: str  # what the next `llm generate` does with the step


def step_rows(state: LlmState) -> list[StepRow]:
    return [
        StepRow(
            name=status.step_name,
            title=STEP_TITLES[status.step_name],
            kind=_kind(status.step_name),
            state=status.state,
            tone=_tone(status),
            detail=status.detail,
            next_run=_next_run(status, state.forecast),
        )
        for status in state.statuses
    ]


@dataclass(frozen=True)
class ChangeView:
    """A changed part of the step's input or context (`steps.base.InputChange`) with its diff."""

    name: str
    old: str | None
    new: str | None
    context: bool
    diff: Block


def change_views(status: StepStatus) -> list[ChangeView] | None:
    """`None` — what changed is unknown. The input first: it is what reruns the step."""
    if status.changes is None:
        return None
    found = [
        ChangeView(
            change.name,
            change.old,
            change.new,
            change.name in status.context_parts,
            diff_block(change.old, change.new),
        )
        for change in status.changes
    ]
    return sorted(found, key=lambda change: change.context)


def _kind(step_name: str) -> str:
    if step_name in GATE_STEPS:
        return "local run"
    model = STEP_TO_MODEL.get(step_name)
    return f"{model.removesuffix('-model')} model" if model else "mechanical"


def _tone(status: StepStatus) -> str:
    if status.state == STATUS_NOT_RUN and not will_run(status):
        return TONE_NONE  # the author's own files, kept as they are
    return STATE_LEGEND[status.state][0]


def _next_run(status: StepStatus, forecast: CascadeForecast) -> str:
    if status.state == STATUS_SKIPPED_OPTIONAL:
        return ""
    if status.step_name in ON_DEMAND_STEPS:
        return "only by its own command"
    if status.state == STATUS_CONFLICT:
        return "stops here"
    if status.state == STATUS_UNKNOWN:
        return "doesn't start"
    if status.state == STATUS_FAILED:
        return "stops here, unless its input changes"
    if status.state == STATUS_BLOCKED:
        return "runs, once its input can be read"
    if will_run(status):
        return "runs"
    causes = forecast.possible.get(status.step_name)
    if causes:
        return f"may run, if {' or '.join(causes)} changes its input"
    return "kept"


@dataclass(frozen=True)
class Forecast:
    """The next `llm generate` in a few words."""

    calls: str
    more_calls: str  # an upper bound of the cascade; empty — nothing may follow
    steps: list[str]
    # A step of an older cache: `llm generate` stops before the first step until `llm accept`.
    waits_for_accept: bool = False


def old_cache_steps(statuses: list[StepStatus]) -> list[str]:
    """The steps cached by an older version (`unknown`): shown as one thing to do rather than
    as a problem of each step."""
    return [s.step_name for s in statuses if s.state == STATUS_UNKNOWN]


def forecast_view(state: LlmState) -> Forecast | None:
    """`None` — the next `llm generate` runs nothing."""
    old_cache = set(old_cache_steps(state.statuses)) - set(ON_DEMAND_STEPS)
    steps = [
        s.step_name for s in state.statuses if s.step_name not in ON_DEMAND_STEPS and will_run(s)
    ]
    if not steps and not old_cache:
        return None
    possible = state.forecast.possible_calls()
    return Forecast(
        calls=calls_text(state.forecast.running),
        more_calls=calls_text(possible) if possible else "",
        steps=steps,
        waits_for_accept=bool(old_cache),
    )


def polygon_rows(problem_id: str, problems_dir: Path) -> list[StepRow]:
    """The polygon steps by the local data; empty — the problem isn't linked to Polygon."""
    if load_polygon_state(problem_id, problems_dir=problems_dir) is None:
        return []
    return [
        StepRow(
            name=outcome.step_name,
            title="",
            kind="",
            state=outcome.status,
            tone=TONE_OK if outcome.status == STATUS_DONE else TONE_RUN,
            detail=outcome.detail,
            next_run="",
        )
        for outcome in compute_polygon_step_statuses(problem_id, problems_dir=problems_dir)
    ]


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
