"""The forecast of `llm status`: how many model calls the next `llm generate` makes, and which
steps that are up to date now may become `stale` during it, because a step before them rewrites
the files they take as input.

Computed from the statuses (the real cache) and the dependency graph of the steps
(`pipeline.STEP_DEPENDENCIES`). An upper bound of the cascade: a step that runs may leave its
files as they are, and a dependent step hashes only a part of them. The calls that depend on
what the local runs show — revisions with a failed run's report, `tests_survivors` when the
tests catch everything now, the code of the tests it adds — aren't in it.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from orchestrator import model_router
from orchestrator.pipeline import (
    STATUS_BLOCKED,
    STATUS_CACHE_HIT,
    STATUS_NOT_RUN,
    STATUS_STALE,
    STATUS_UNCERTAIN,
    STEP_DEPENDENCIES,
    StepStatus,
)
from orchestrator.step_order import MECHANICAL_STEPS, STEP_ORDER

# The states of the steps `llm generate` runs.
_WILL_RUN = frozenset({STATUS_STALE, STATUS_NOT_RUN, STATUS_UNCERTAIN, STATUS_BLOCKED})


@dataclass
class CascadeForecast:
    """`running` — the steps that call the model in the next `llm generate`; `possible` — an
    up-to-date step -> the steps (that run) whose rewritten files may make it stale."""

    running: list[str] = field(default_factory=list)
    possible: dict[str, list[str]] = field(default_factory=dict)

    def possible_calls(self) -> list[str]:
        return [step for step in self.possible if step not in MECHANICAL_STEPS]


def will_run(status: StepStatus) -> bool:
    """A step that never ran but whose files exist is kept as is (`ADOPTED_STEPS`) — its status
    says so in `detail`."""
    if status.state == STATUS_NOT_RUN and status.detail:
        return False
    return status.state in _WILL_RUN


def forecast_cascade(statuses: list[StepStatus]) -> CascadeForecast:
    by_name = {status.step_name: status for status in statuses}
    forecast = CascadeForecast()
    # A step -> the steps that run and may, directly or through others, change its input.
    causes: dict[str, list[str]] = {}
    for step in STEP_ORDER:
        status = by_name.get(step)
        if status is None:
            continue
        found: list[str] = []
        for source in STEP_DEPENDENCIES.get(step, ()):
            producer = by_name.get(source)
            if producer is None or not _may_change(producer, step):
                continue
            found += [source] if will_run(producer) else causes.get(source, [])
        if will_run(status):
            if step not in MECHANICAL_STEPS:
                forecast.running.append(step)
        elif status.state == STATUS_CACHE_HIT and found:
            causes[step] = forecast.possible[step] = list(dict.fromkeys(found))
    return forecast


def affected_steps(step_name: str) -> tuple[list[str], list[str]]:
    """The steps that take the files of `step_name` as input: directly, and only through other
    steps."""
    direct = [step for step, sources in STEP_DEPENDENCIES.items() if step_name in sources]
    reached = {step_name, *direct}
    indirect = []
    # `STEP_DEPENDENCIES` is in the order of the steps: the sources come before.
    for step, sources in STEP_DEPENDENCIES.items():
        if step not in reached and not reached.isdisjoint(sources):
            reached.add(step)
            indirect.append(step)
    return direct, indirect


def _may_change(producer: StepStatus, step: str) -> bool:
    """`constraints_from_spec` copies TL/ML and the groups' scoring: no step of the model takes
    TL/ML as input, so with only TL/ML changed it makes nothing stale."""
    if producer.step_name != "constraints_from_spec" or not producer.changed_parts:
        return True
    return any("groups" in part for part in producer.changed_parts)


def calls_text(steps: list[str]) -> str:
    counts = Counter(model_router.STEP_TO_MODEL[step].removesuffix("-model") for step in steps)
    parts = [f"{counts[name]} {name}" for name in ("strong", "medium", "fast") if counts[name]]
    return ", ".join(parts) or "none"


def forecast_lines(forecast: CascadeForecast) -> list[str]:
    """The end of the `llm status` output: the calls and the possible cascade; empty — the
    next `llm generate` calls no model and changes no input."""
    if not forecast.running and not forecast.possible:
        return []
    lines = [f"  model calls of the next 'llm generate': {calls_text(forecast.running)}"]
    possible = forecast.possible_calls()
    if possible:
        lines[0] += f"; up to {calls_text(possible)} more if steps rewrite their files:"
    by_cause: dict[tuple[str, ...], list[str]] = {}
    for step in possible:
        by_cause.setdefault(tuple(forecast.possible[step]), []).append(step)
    lines += [
        f"    {', '.join(steps)} — may become stale if {' or '.join(causes)} "
        f"{'rewrites its' if len(causes) == 1 else 'rewrite their'} files"
        for causes, steps in by_cause.items()
    ]
    return lines
