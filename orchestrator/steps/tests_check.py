"""The local generation of the tests (`run_tests`) — a mechanical step after the test
preparation (`tests_plan`, `generators_draft`, `test_script_draft`) and before the
solutions, CLAUDE.md, "Role of each generative step", item 3, and
`.claude/rules/step-roles/3-tests.md`.

It is `local check --full` without the statement checks: the tests from the script (with
the cache of `.tests_cache/`), the lines' groups, the validator on every test, tests
identical in content (in one test group or in groups one of which depends on the other).
Any error fails the run and stops the pipeline: the solution
stages after it would only meet the same errors in their own runs.

Each error has a kind (`local_tests.TestIssue`), and the kind says whose files may be at
fault (`ROUTES`): a script that doesn't expand or a line without its group — the script;
a generator that doesn't compile — the generators; a line that calls a generator with no
source — the generators or the script; a generator that fails on a line or a test the
validator rejects, or tests that come out identical — the design (the commands'
arguments), the generators (their code) and the script (how it wrote the plan's
commands). The validator that doesn't compile, invalid
groups in `constraints.yaml`, no `java` — no step's, the author fixes them.

The report (`.cache/run_tests.report.json`) keeps the errors and, for each step it is
routed to, the hash of that step's files at the time of the run. A step reads the errors
routed to it (`failed_report`) — and reruns even with a valid cache to revise its files
with them — while the run's result is a failure, its own files are the same as at the run
and nothing else the run reads (the validator, the limits, the examples) has changed.
So each step revises with one report once: its revised files make the report outdated
for it, and the next run of `run_tests` writes a new one. An error routed to several steps
goes only to the first of them that hasn't changed its files since the run: once an earlier
step revised with it (e.g. the plan dropped a duplicated test), the later ones would revise
with an error that may already be gone — they get the earlier step's changes as their usual
input instead, and the next run of `run_tests` reports what is left.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import asdict
from pathlib import Path
from typing import Any

from orchestrator.cache import CacheEntry
from orchestrator.checks.local_tests import (
    GENERATORS_DIRNAME,
    ISSUE_EQUAL_TESTS,
    ISSUE_GENERATOR_BUILD,
    ISSUE_GENERATOR_MISSING,
    ISSUE_GENERATOR_RUN,
    ISSUE_SCRIPT,
    ISSUE_VALIDATOR_REJECT,
    TestIssue,
    equal_test_issues,
    find_equal_tests,
    generate_tests,
    validate_test_issues,
)
from orchestrator.checks.test_groups import check_test_groups, load_test_groups
from orchestrator.problem_paths import (
    TEST_SCRIPT_FILENAME,
    TESTS_DESIGN_FILENAME,
    TESTS_PLAN_FILENAME,
    authoring_path,
)
from orchestrator.spec import ProblemSpec
from orchestrator.steps.gates import LocalRun, RunOutcome

logger = logging.getLogger(__name__)

STEP_NAME = "run_tests"
# The report's key: the number of tests of each group (read by `scoring_table`).
GROUP_COUNTS_KEY = "group_counts"

TESTS_PLAN_STEP = "tests_plan"
GENERATORS_STEP = "generators_draft"
TEST_SCRIPT_STEP = "test_script_draft"
# The steps that may revise with the run's report, in the order of `STEP_ORDER`.
REVISING_STEPS = (TESTS_PLAN_STEP, GENERATORS_STEP, TEST_SCRIPT_STEP)

# An error's kind -> the steps whose files may cause it; a kind not listed — no step's.
ROUTES: dict[str, tuple[str, ...]] = {
    ISSUE_SCRIPT: (TEST_SCRIPT_STEP,),
    ISSUE_GENERATOR_BUILD: (GENERATORS_STEP,),
    ISSUE_GENERATOR_MISSING: (GENERATORS_STEP, TEST_SCRIPT_STEP),
    ISSUE_GENERATOR_RUN: REVISING_STEPS,
    ISSUE_VALIDATOR_REJECT: REVISING_STEPS,
    ISSUE_EQUAL_TESTS: REVISING_STEPS,
}
# Invalid groups in `constraints.yaml`: no test step's.
_ISSUE_CONSTRAINTS = "constraints"


def _step_files(problem_dir: Path, step_name: str) -> list[Path]:
    """The files `step_name` writes — whose change makes the report outdated for it."""
    if step_name == TESTS_PLAN_STEP:
        return [
            authoring_path(problem_dir, TESTS_DESIGN_FILENAME),
            authoring_path(problem_dir, TESTS_PLAN_FILENAME),
        ]
    if step_name == GENERATORS_STEP:
        directory = problem_dir / GENERATORS_DIRNAME
        return sorted(p for p in directory.rglob("*") if p.is_file()) if directory.is_dir() else []
    return [problem_dir / TEST_SCRIPT_FILENAME]


def _digest(hashes: dict[str, str]) -> str:
    return hashlib.sha256(repr(sorted(hashes.items())).encode("utf-8")).hexdigest()


class TestsGate(LocalRun):
    STEP_NAME = STEP_NAME
    revises = REVISING_STEPS
    FAILURES_KEY = "issues"
    PASSED_FIELD = "tests"

    def route(self, failure: dict[str, Any], problem_dir: Path) -> tuple[str, ...]:
        return ROUTES.get(failure.get("kind", ""), ())

    def failed_on(self, report: dict[str, Any]) -> str:
        return (
            f"the local tests '{self.STEP_NAME}' failed with {len(report['issues'])} error(s) "
            "that may come from this step's files"
        )

    def _files_digests(self, problem_dir: Path) -> dict[str, str]:
        """The digest of the files of each test step and of the `other` files the run reads."""
        files = {step: _step_files(problem_dir, step) for step in REVISING_STEPS}
        steps_files = {path for paths in files.values() for path in paths}
        files["other"] = [p for p in self.input_files(problem_dir) if p not in steps_files]
        return {key: _digest(self.file_hashes(problem_dir, paths)) for key, paths in files.items()}

    def current_failures(
        self,
        problem_id: str,
        spec: ProblemSpec,
        step_name: str,
        entry: CacheEntry,
        report: dict[str, Any],
        *,
        problems_dir: Path,
    ) -> list[dict[str, Any]]:
        """The errors routed to `step_name` — if its files are the same as at the run and
        nothing else the run read has changed (see the module docstring). An error also
        routed to an earlier test step whose files changed since the run isn't `step_name`'s:
        that step has already revised with it, and the next run shows whether it is fixed."""
        problem_dir = Path(problems_dir) / problem_id
        recorded = report.get("files") or {}
        digests = self._files_digests(problem_dir)
        changed = {key for key, digest in digests.items() if recorded.get(key) != digest}
        if changed & {"other", step_name}:
            return []
        earlier = changed & set(REVISING_STEPS[: REVISING_STEPS.index(step_name)])
        return [
            issue
            for issue in report.get(self.FAILURES_KEY) or []
            if step_name in (routes := self.route(issue, problem_dir)) and not earlier & set(routes)
        ]

    def run(self, problem_dir: Path, inputs: dict[str, Any]) -> RunOutcome:
        """Generates the tests and validates them."""
        issues, warnings, counts = _run(problem_dir)
        notes = [_issue_note(issue) for issue in issues]
        notes += [{"field": "tests", "kind": "warning", "explanation": w} for w in warnings]
        return RunOutcome(
            report={
                "issues": [asdict(issue) for issue in issues],
                "warnings": warnings,
                "files": self._files_digests(problem_dir),
                # The tests of each group (`scoring_table`: the points of one test of an
                # `each_test` group) — only of a passed run.
                **({} if issues else {GROUP_COUNTS_KEY: _group_counts(counts)}),
            },
            notes=notes,
            failure=_failure_detail(issues) if issues else None,
            rerun_hint=_rerun_hint(issues),
            passed=f"{sum(counts.values())} test(s) generated, the validator accepts them",
        )


TESTS_GATE = TestsGate()


def _group_counts(counts: dict[str | None, int]) -> dict[str, int]:
    return {group: count for group, count in counts.items() if group is not None}


def _run(problem_dir: Path) -> tuple[list[TestIssue], list[str], dict[str | None, int]]:
    """(errors, warnings, the number of tests of each group — `None` for the tests without
    a group) — as `local check --full` finds them."""
    generated = generate_tests(problem_dir, lambda line: logger.info("[%s] %s", STEP_NAME, line))
    issues = list(generated.issues)
    groups, group_errors = load_test_groups(problem_dir)
    issues += [TestIssue(_ISSUE_CONSTRAINTS, error) for error in group_errors]
    # With lines that didn't generate a group may lack tests only because of them.
    if groups is not None and not generated.issues:
        marked = [(test.name, test.group, test.command) for test in generated.tests]
        issues += [TestIssue(ISSUE_SCRIPT, error) for error in check_test_groups(groups, marked)]
    validator_issues, _ = validate_test_issues(problem_dir, generated.tests, groups)
    issues += validator_issues
    equal = find_equal_tests(problem_dir, generated.tests, groups)
    issues += equal_test_issues(equal, generated.tests)
    warnings: list[str] = []
    counts: dict[str | None, int] = {}
    for test in generated.tests:
        counts[test.group] = counts.get(test.group, 0) + 1
    return issues, warnings, counts


def _issue_note(issue: TestIssue) -> dict[str, Any]:
    steps = ROUTES.get(issue.kind, ())
    field = ", ".join(steps) if steps else "problem"
    return {"field": field, "kind": "error", "explanation": issue.message}


def _routed_steps(issues: list[TestIssue]) -> list[str]:
    return [step for step in REVISING_STEPS if any(step in ROUTES.get(i.kind, ()) for i in issues)]


def _failure_detail(issues: list[TestIssue]) -> str:
    detail = f"{len(issues)} error(s) of the tests — see the report"
    unrouted = sum(1 for issue in issues if not ROUTES.get(issue.kind))
    if unrouted:
        detail += (
            f" ({unrouted} error(s) come from no test step's files — the validator, "
            "the limits or the environment: fix them by hand)"
        )
    return detail


def _rerun_hint(issues: list[TestIssue]) -> str:
    """The advice to run `llm generate` again — dropped when this run revises itself."""
    routed = _routed_steps(issues)
    if not routed:
        return ""
    return (
        "; fix the files by hand, or run 'llm generate' again to let "
        f"{', '.join(routed)} revise with the report"
    )
