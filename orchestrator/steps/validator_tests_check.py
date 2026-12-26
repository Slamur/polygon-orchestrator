"""The local run of the validator tests (`run_validator_tests`) — a mechanical step after the
`validator_tests` step, `.claude/rules/step-roles/2-constraints_pick.md`.

It is `checks.validator_tests.run_validator_tests`: the validator on every test of
`validator_tests.yaml`. A test with another verdict, or an `INVALID` test that fails on
another check than the one it covers (its `expect` isn't in the message) or with an
integer that isn't one past the bound — a failure of the `validator_tests` step: while
nothing the run reads has changed, the step reruns even with a valid cache
(`forced_rerun_reason`) and revises its tests with the failures and the author's comment
from `llm_reports/run_validator_tests.md`. A validator that doesn't build, a file that
doesn't parse, a test group without a `VALID` test — errors of the problem; they fail the
run too.

What the run has in common with the others — `gates.LocalRun`.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from orchestrator.checks.validator_tests import VALIDATOR_TESTS_FILENAME, run_validator_tests
from orchestrator.steps.gates import LocalRun, RunOutcome

logger = logging.getLogger(__name__)

STEP_NAME = "run_validator_tests"
VALIDATOR_TESTS_STEP = "validator_tests"


class ValidatorTestsGate(LocalRun):
    STEP_NAME = STEP_NAME
    revises = (VALIDATOR_TESTS_STEP,)

    def failed_on(self, report: dict[str, Any]) -> str:
        return f"the local run '{self.STEP_NAME}' failed on {len(report['failures'])} test(s)"

    def run(self, problem_dir: Path, inputs: dict[str, Any]) -> RunOutcome:
        """Runs the validator on its tests."""
        run = run_validator_tests(
            problem_dir, lambda message: logger.info("[%s] %s", self.STEP_NAME, message)
        )
        outcome = RunOutcome(
            report={"failures": run.failures, "errors": run.errors},
            notes=[{"field": "problem", "kind": "error", "explanation": e} for e in run.errors],
            passed=f"{run.tests} validator test(s) get the expected verdict",
        )
        for failure in run.failures:
            outcome.notes.append(
                {
                    "field": f"{VALIDATOR_TESTS_FILENAME}: test {failure['test']}",
                    "kind": "failed",
                    "explanation": f"{failure['covers']}: {'; '.join(failure['problems'])}",
                }
            )
        if run.failed:
            what = []
            if run.failures:
                what.append(f"{len(run.failures)} validator test(s) failed")
                outcome.rerun_hint = (
                    "; fix the files by hand, or run 'llm generate' again to let "
                    f"{VALIDATOR_TESTS_STEP} revise its tests with the report"
                )
            if run.errors:
                what.append(f"{len(run.errors)} error(s) of the problem")
            outcome.failure = f"{', '.join(what)} — see the report" + (
                " (problem errors: fix the validator or the tests)" if run.errors else ""
            )
        return outcome


VALIDATOR_TESTS_GATE = ValidatorTestsGate()
