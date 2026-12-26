"""The local runs of the solution stages (`run_main`, `run_ok`, `run_slow`,
`run_wrong`) — mechanical steps between the stages, CLAUDE.md, "Role of each generative
step", item 4, and `.claude/rules/step-roles/4-solutions.md`.

A run is `local run --full` (`checks.solutions_run.run_solutions`) limited to the
solutions its stage judges: Main correct runs anyway, its output is the expected one.
The run fails — and stops the pipeline — if a judged solution got a verdict its name
doesn't allow or didn't build (`STATUS_UNEXPECTED`, `STATUS_NOT_RUN`), or the problem
itself has errors (the validator rejects a test, the checker fails). A wrong solution
that no generated test catches (`STATUS_SURVIVED`) isn't a failure: it's reported,
the tests for it are a separate matter. The same goes for a wrong solution that passes a
test group its spec item (or its `passes groups` comment) says it fails (`uncaught_groups`): it is a survivor too, with
those groups, even if a test of another group catches it.

The step's input is the contents of everything the run reads (the judged solutions,
generators, the test-script, the validator, the checker, the interactor, the limits,
the examples) and the spec parts it takes (the checker, the examples' outputs, the
`known_wrong_approaches` items — their groups are compared with the results), so
an unchanged input doesn't run the tests again: a run that failed fails again at once,
pointing to its report. The failures and the survivors — `.cache/<step>.report.json`
(`load_run_report`); the survivors of a passed run — the input of `tests_survivors`
(`current_survivors`). While the input is the same, the stage before reads the failures and
revises its solutions with them (and with the author's comment from the report
`llm_reports/<step>.md`); a changed input — the report is outdated and nobody reads it. What
the runs have in common with the other local runs — `gates.LocalRun`.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from orchestrator.cache import load_cache_entry
from orchestrator.checks.solutions_run import (
    STATUS_EXPECTED,
    STATUS_NOT_RUN,
    STATUS_SURVIVED,
    STATUS_UNEXPECTED,
    run_solutions,
)
from orchestrator.spec import SPEC_REFERENCES_FIELD, ProblemSpec
from orchestrator.steps.base import PROBLEMS_DIR
from orchestrator.steps.gates import STATUS_FAILED, LocalRun, RunOutcome, load_run_report
from orchestrator.test_groups import EXAMPLES_GROUP

logger = logging.getLogger(__name__)

# The key of the report with how each judged solution did on each test group.
GROUP_RESULTS_KEY = "group_results"
# The version of what `.cache/<run>.report.json` records, part of the run's input: raised
# when the report gets something new, so that the runs with an old report run again.
REPORT_FORMAT = 3

_SOLUTIONS_DIRNAME = "solutions"


class Gate(LocalRun):
    """A local run of one solution stage. `owned` — the names of the stage's solutions,
    `judged` — of those the run judges, both from the problem directory; `skip` — why the
    stage isn't needed (`None` — it is)."""

    def __init__(
        self,
        step_name: str,
        stage_step: str,
        *,
        owned: Callable[[Path], dict[str, Path]],
        judged: Callable[[Path], list[str]],
        skip: Callable[..., str | None],
    ):
        self.STEP_NAME = step_name
        self.revises = (stage_step,)
        self.owned = owned
        self.judged = judged
        self._skip = skip

    def skip_detail(self, spec: ProblemSpec, **kwargs: Any) -> str | None:
        return self._skip(spec, **kwargs)

    def input_files(self, problem_dir: Path) -> list[Path]:
        """Of the solutions — only the judged ones."""
        solutions_dir = problem_dir / _SOLUTIONS_DIRNAME
        judged = {solutions_dir / name for name in self.judged(problem_dir)}
        return [
            path
            for path in super().input_files(problem_dir)
            if solutions_dir not in path.parents or path in judged
        ]

    def spec_inputs(self, spec: ProblemSpec) -> dict[str, Any]:
        return {
            "checker": spec.checker.model_dump(mode="json", exclude=SPEC_REFERENCES_FIELD),
            "interactive": spec.interactive,
            "sample_outputs": [ex.output for ex in spec.statement_draft.sample_examples],
            # The run compares the groups a solution passes with its item's `[...]`.
            "known_wrong_approaches": (
                spec.solutions.known_wrong_approaches if spec.solutions is not None else None
            ),
            # What the report records: a run whose report lacks something a later step reads
            # (`GROUP_RESULTS_KEY`) runs again.
            "report_format": REPORT_FORMAT,
        }

    def route(self, failure: dict[str, Any], problem_dir: Path) -> tuple[str, ...]:
        """The stage — for its own solutions."""
        return self.revises if failure.get("name") in self.owned(problem_dir) else ()

    def failed_on(self, report: dict[str, Any]) -> str:
        names = ", ".join(failure["name"] for failure in report["failures"])
        return f"the local run '{self.STEP_NAME}' failed on {names}"

    def current_survivors(
        self, problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
    ) -> list[dict[str, Any]]:
        """The solutions no test from the script caught in the last run — if the run
        passed and its input is still the same; otherwise none."""
        entry = load_cache_entry(problem_id, self.STEP_NAME, problems_dir=problems_dir)
        if entry is None or entry.status == STATUS_FAILED:
            return []
        if not self.is_current(problem_id, spec, entry.input_hash, problems_dir=problems_dir):
            return []
        report = load_run_report(problem_id, self.STEP_NAME, problems_dir=problems_dir)
        return list((report or {}).get("survivors", []))

    def current_group_results(
        self, problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
    ) -> dict[str, dict[str, str]]:
        """How each solution the last run judged did on each test group — if its input is
        still the same; otherwise none."""
        entry = load_cache_entry(problem_id, self.STEP_NAME, problems_dir=problems_dir)
        if entry is None or not self.is_current(
            problem_id, spec, entry.input_hash, problems_dir=problems_dir
        ):
            return {}
        return group_results(problem_id, self.STEP_NAME, problems_dir=problems_dir)

    def run(self, problem_dir: Path, inputs: dict[str, Any]) -> RunOutcome:
        """Runs the judged solutions on the examples and the tests from the script."""
        judged = set(self.judged(problem_dir))
        result = run_solutions(
            problem_dir,
            lambda message: logger.info("[%s] %s", self.STEP_NAME, message),
            full=True,
            only=judged,
        )
        summary = result.summary()
        judged_outcomes = [s for s in summary["solutions"] if s["name"] in judged]
        failures = [
            s for s in judged_outcomes if s["status"] in (STATUS_UNEXPECTED, STATUS_NOT_RUN)
        ]
        survivors = [
            s
            for s in judged_outcomes
            if s["status"] == STATUS_SURVIVED
            or (s["status"] == STATUS_EXPECTED and (s.get("uncaught_groups") or s["borderline"]))
        ]
        outcome = RunOutcome(
            report={
                "failures": failures,
                "survivors": survivors,
                "errors": summary["errors"],
                "warnings": result.warnings,
                GROUP_RESULTS_KEY: _group_results(judged_outcomes),
            },
            notes=_notes(failures, survivors, result.errors, result.warnings),
            passed=f"{len(judged_outcomes)} solution(s) behave as their names say",
            rerun_hint=(
                "; fix the files by hand, or run 'llm generate' again to let "
                f"{self.revises[0]} revise its solutions with the report"
            ),
        )
        what = []
        if failures:
            what.append(f"{len(failures)} solution(s) failed")
        if result.errors:
            what.append(f"{len(result.errors)} error(s) of the problem")
        if what:
            outcome.failure = f"{', '.join(what)} — see the report" + (
                " (problem errors: fix the tests, the checker or the spec)" if result.errors else ""
            )
        return outcome


def _group_results(outcomes: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """How each judged solution did on each test group: `OK`, the verdict of the group's
    first non-OK test, or `not run` (tests without an expected output); the examples
    (group 0) aren't a test group. Without times: they differ from run to run."""
    results: dict[str, dict[str, str]] = {}
    for outcome in outcomes:
        if not outcome.get("groups"):
            continue
        results[outcome["name"]] = {
            group["name"]: (
                "OK"
                if group["passed"]
                else group["failed_on"]["verdict"]
                if group["failed_on"] is not None
                else "not run"
            )
            for group in outcome["groups"]
            if group["name"] != EXAMPLES_GROUP
        }
    return results


def group_results(
    problem_id: str, step_name: str, *, problems_dir: Path = PROBLEMS_DIR
) -> dict[str, dict[str, str]]:
    """The results per test group of the last run `step_name` (`_group_results`); a
    report without them — none."""
    report = load_run_report(problem_id, step_name, problems_dir=problems_dir) or {}
    results = report.get(GROUP_RESULTS_KEY)
    return results if isinstance(results, dict) else {}


def _notes(
    failures: list[dict], survivors: list[dict], errors: list[str], warnings: list[str]
) -> list[dict[str, Any]]:
    notes = [{"field": "problem", "kind": "error", "explanation": error} for error in errors]
    for failure in failures:
        lines = [failure["error"]] if failure.get("error") else []
        for test in failure.get("unexpected") or []:
            line = f"{test['test']}: {test['verdict']}"
            if test.get("command"):
                line += f" ({test['command']})"
            if test.get("comment"):
                line += f" — {test['comment']}"
            lines.append(line)
        lines += failure.get("group_mismatches") or []
        notes.append(
            {
                "field": failure["name"],
                "kind": "failed",
                "explanation": "; ".join(lines) or failure["status"],
            }
        )
    for survivor in survivors:
        if survivor["status"] == STATUS_SURVIVED:
            where = (
                "only the examples catch it"
                if survivor.get("caught_on_example")
                else "nothing catches it"
            )
            reasons = [f"no test from the script gets '{survivor['verdict']}': {where}"]
        else:
            reasons = []
        if survivor["status"] != STATUS_SURVIVED and survivor.get("uncaught_groups"):
            reasons.append(
                f"no test of group(s) {', '.join(survivor['uncaught_groups'])} catches it, "
                "its spec item or its 'passes groups' comment says it fails them"
            )
        if survivor.get("borderline"):
            reasons.append(
                f"borderline: its slowest test runs {survivor['max_seconds']}s, only just over "
                "the TL — it needs a heavier test, not a new idea"
            )
        explanation = "; ".join(reasons)
        notes.append({"field": survivor["name"], "kind": "survived", "explanation": explanation})
    notes += [{"field": "run", "kind": "warning", "explanation": w} for w in warnings]
    return notes
