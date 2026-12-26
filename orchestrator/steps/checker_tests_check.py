"""The local run of the checker tests (`run_checker_tests`) — a mechanical step after the
`checker_tests` step, `.claude/rules/step-roles/5-checker_draft.md`.

It is `checks.checker_tests.run_checker_tests`: it writes `checker_tests.auto.yaml` (the
tests of the examples and of the correct solutions' outputs on them) and runs the checker
on it and on `checker_tests.yaml`. A test of `checker_tests.yaml` with another verdict, an
input the validator rejects or a "correct" side that isn't correct — a failure of the
`checker_tests` step: while nothing the run reads has changed, the step reruns even with a
valid cache (`forced_rerun_reason`) and revises its tests with the failures and the
author's comment from `llm_reports/run_checker_tests.md`. A test of the examples the
checker doesn't accept, a checker that doesn't build — errors of the problem: the author
fixes the checker (or the solutions); they fail the run too.

What the run has in common with the others — `gates.LocalRun`.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from orchestrator.checks.checker_tests import (
    AUTO_CHECKER_TESTS_FILENAME,
    CHECKER_TESTS_FILENAME,
    run_checker_tests,
)
from orchestrator.polygon.steps.upload_solutions import CORRECT_VERDICTS
from orchestrator.problem_paths import is_removed_mark
from orchestrator.spec import SPEC_REFERENCES_FIELD, ProblemSpec, split_solution_stem
from orchestrator.steps.base import PROBLEMS_DIR
from orchestrator.steps.gates import LocalRun, RunOutcome, load_run_report

logger = logging.getLogger(__name__)

STEP_NAME = "run_checker_tests"
CHECKER_TESTS_STEP = "checker_tests"

_SOLUTIONS_DIR = "solutions"


def skip_detail(spec: ProblemSpec) -> str | None:
    """Why the checker tests aren't needed for this problem; `None` — they are. Shared by
    the `checker_tests` step and its local run."""
    if spec.checker.custom_needed is not True:
        return "checker.custom_needed is not true — a standard checker, no checker tests"
    if spec.interactive:
        return "an interactive problem — its checker judges the interactor's output"
    return None


def _is_correct_solution(path: Path) -> bool:
    verdict = split_solution_stem(path.stem)[0].lower()
    return not is_removed_mark(path) and verdict in CORRECT_VERDICTS


class CheckerTestsGate(LocalRun):
    STEP_NAME = STEP_NAME
    revises = (CHECKER_TESTS_STEP,)

    def skip_detail(self, spec: ProblemSpec, **_: Any) -> str | None:
        return skip_detail(spec)

    def input_files(self, problem_dir: Path) -> list[Path]:
        """Of the solutions — only the correct ones."""
        solutions_dir = problem_dir / _SOLUTIONS_DIR
        return [
            path
            for path in super().input_files(problem_dir)
            if solutions_dir not in path.parents
            or (path.parent == solutions_dir and _is_correct_solution(path))
        ]

    def spec_inputs(self, spec: ProblemSpec) -> dict[str, Any]:
        return {
            "checker": spec.checker.model_dump(mode="json", exclude=SPEC_REFERENCES_FIELD),
            "sample_outputs": [ex.output for ex in spec.statement_draft.sample_examples],
        }

    def artifact_present(
        self, problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
    ) -> bool:
        # The run's only file: the tests of the examples (absent — none were derived).
        report = load_run_report(problem_id, self.STEP_NAME, problems_dir=problems_dir) or {}
        if not report.get("auto_tests"):
            return True
        return (Path(problems_dir) / problem_id / AUTO_CHECKER_TESTS_FILENAME).is_file()

    def failed_on(self, report: dict[str, Any]) -> str:
        return f"the local run '{self.STEP_NAME}' failed on {len(report['failures'])} test(s)"

    def run(self, problem_dir: Path, inputs: dict[str, Any]) -> RunOutcome:
        """Runs the checker on its tests."""
        run = run_checker_tests(
            problem_dir, lambda message: logger.info("[%s] %s", self.STEP_NAME, message)
        )
        outcome = RunOutcome(
            report={
                "failures": run.failures,
                "errors": run.errors,
                "warnings": run.warnings,
                "auto_tests": len(run.auto),
            },
            notes=[{"field": "problem", "kind": "error", "explanation": e} for e in run.errors],
            passed=(
                f"{run.tests} checker test(s) get the expected verdict "
                f"({len(run.auto)} of them from the examples, {AUTO_CHECKER_TESTS_FILENAME})"
            ),
        )
        for failure in run.failures:
            outcome.notes.append(
                {
                    "field": f"{CHECKER_TESTS_FILENAME}: test {failure['test']}",
                    "kind": "failed",
                    "explanation": f"{failure['covers']}: {'; '.join(failure['problems'])}",
                }
            )
        outcome.notes += [
            {"field": "run", "kind": "warning", "explanation": w} for w in run.warnings
        ]
        if run.failed:
            what = []
            if run.failures:
                what.append(f"{len(run.failures)} checker test(s) failed")
                outcome.rerun_hint = (
                    "; fix the files by hand, or run 'llm generate' again to let "
                    f"{CHECKER_TESTS_STEP} revise its tests with the report"
                )
            if run.errors:
                what.append(f"{len(run.errors)} error(s) of the problem")
            outcome.failure = f"{', '.join(what)} — see the report" + (
                " (problem errors: fix the checker or the solutions)" if run.errors else ""
            )
        return outcome


CHECKER_TESTS_GATE = CheckerTestsGate()
