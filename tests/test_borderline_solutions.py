"""Time limit solutions that are only just over the TL (`SolutionOutcome.borderline`) —
without running anything: the results are built by hand."""

import pytest

from orchestrator.checks.solutions_run import (
    ALLOWED_VERDICTS,
    REQUIRED_VERDICTS,
    SolutionOutcome,
    SolutionsRunResult,
)
from orchestrator.checks.solutions_run import TestOutcome as Outcome


def _slow_outcome(verdict, *tests, time_limit=2.0):
    return SolutionOutcome(
        f"{verdict}_py_x_draft.py",
        verdict,
        ALLOWED_VERDICTS[verdict],
        tests=[Outcome("test", v, seconds, generated=True) for v, seconds in tests],
        required=REQUIRED_VERDICTS.get(verdict),
        time_limit=time_limit,
    )


@pytest.mark.parametrize(
    ("outcome", "borderline"),
    [
        (_slow_outcome("tl", ("OK", 1.9)), False),
        (_slow_outcome("tl", ("OK", 1.9), ("TL", 2.1)), True),
        (_slow_outcome("tl", ("TL", 3.0)), True),
        (_slow_outcome("tl", ("TL", 2.1), ("TL", 3.1)), False),
        (_slow_outcome("tl_ml", ("TL", 2.5)), True),
        # The memory shows for certain.
        (_slow_outcome("tl_ml", ("TL", 2.5), ("RE", 0.5)), False),
        (_slow_outcome("tl_ok", ("TL", 2.5)), False),
        (_slow_outcome("ml", ("RE", 2.5)), False),
        (_slow_outcome("wa", ("WA", 2.5)), False),
    ],
)
def test_borderline(outcome, borderline):
    assert outcome.borderline is borderline
    assert outcome.summary()["borderline"] is borderline
    warnings = SolutionsRunResult(solutions=[outcome], time_limit=2.0).warnings
    assert any("borderline" in line for line in warnings) is borderline
