"""The last attempt of `tests_survivors` to break each borderline time limit solution — one
only just over the TL, so the tests don't really separate it from the intended solution.

`.cache/borderline_attempts.json` holds, per solution, only the last attempt (not a log): a
fingerprint of the conditions it was made in and the test-script of that moment. The
solution is still borderline on other tests, the conditions are the same — the attempt
failed: another one would most likely fail too, so `tests_survivors` leaves the solution out
and the author is told to decide. The conditions are what makes the solution slow or not:
its code and verdict, the TL, the problem (the input format, `algorithm_hint`,
`intended_complexity`) and the limits of the test groups where it must get TL. The main
solution isn't among them: another implementation of the same algorithm changes nothing.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

from orchestrator.problem_paths import (
    CONSTRAINTS_FILENAME,
    TEST_SCRIPT_FILENAME,
    find_authoring_file,
)
from orchestrator.spec import (
    ProblemSpec,
    find_approach_marker,
    find_passed_groups,
    parse_wrong_approach,
)
from orchestrator.test_groups import raw_test_groups

ATTEMPTS_FILENAME = "borderline_attempts.json"

# Set by the pipeline for a run that tries again whatever failed before: `--force`, a further
# survivor round, a saved response being applied.
RETRY_FAILED: contextvars.ContextVar[bool] = contextvars.ContextVar("retry_failed", default=False)


def only_borderline(survivor: dict[str, Any]) -> bool:
    """The solution is caught everywhere it should be, but only just. One that also passes a
    group it should fail needs a test there: an ordinary survivor."""
    return bool(survivor.get("borderline")) and not survivor.get("uncaught_groups")


def fingerprint(
    survivor: dict[str, Any], code: str, spec: ProblemSpec, time_limit: float | None, limits: Any
) -> str:
    """The conditions of an attempt on `survivor`; `limits` — `expected_limits`."""
    conditions = {
        "code": code,
        "verdict": survivor["verdict"],
        "time_limit_seconds": time_limit,
        "input_format": spec.statement_draft.formal_input_sketch,
        "indexing": spec.statement_draft.indexing,
        "algorithm_hint": spec.solutions.algorithm_hint if spec.solutions else None,
        "intended_complexity": spec.constraints.intended_complexity,
        "limits": limits,
    }
    text = json.dumps(conditions, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def expected_limits(problem_dir: Path, code: str, spec: ProblemSpec) -> dict[str, Any]:
    """The limits under which the solution must get TL, from `constraints.yaml`: of each test
    group it isn't said to pass (its spec item's or its comment's `[...]`), its variables' own
    bounds over the full ones and `special_property`; without groups — the full ones."""
    try:
        path = find_authoring_file(Path(problem_dir), CONSTRAINTS_FILENAME)
        text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(text)
        groups = raw_test_groups(text)
    except (OSError, yaml.YAMLError):
        return {}
    variables = data.get("variables") if isinstance(data, dict) else None
    full = {
        str(item.get("name")): {"min": item.get("min"), "max": item.get("max")}
        for item in (variables if isinstance(variables, list) else [])
        if isinstance(item, dict)
    }
    guarantees = spec.constraints.special_guarantees
    if not groups:
        return {"variables": full, "special_guarantees": guarantees}
    passed = _passed_groups(code, spec)
    limits = {}
    for group in groups:
        if group.get("name") in passed:
            continue
        own = group.get("variables")
        bounds = {name: dict(bound) for name, bound in full.items()}
        for name, bound in (own if isinstance(own, dict) else {}).items():
            narrowed = bound if isinstance(bound, dict) else {}
            bounds.setdefault(str(name), {}).update(
                {key: value for key, value in narrowed.items() if value is not None}
            )
        limits[group.get("name")] = {
            "variables": bounds,
            "special_property": group.get("special_property"),
        }
    return {"groups": limits, "special_guarantees": guarantees}


def _passed_groups(code: str, spec: ProblemSpec) -> set[str]:
    index = find_approach_marker(code)
    if index is None:
        return set(find_passed_groups(code) or ())
    items = (spec.solutions.known_wrong_approaches if spec.solutions else None) or []
    approach = parse_wrong_approach(items[index]) if index < len(items) else None
    return set(approach.passed_groups or ()) if approach is not None else set()


def tests_digest(problem_dir: Path) -> str | None:
    """The tests the solutions run on, by the test-script."""
    path = Path(problem_dir) / TEST_SCRIPT_FILENAME
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def load_attempts(problem_dir: Path) -> dict[str, dict[str, Any]]:
    try:
        attempts = json.loads(_path(problem_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(attempts, dict):
        return {}
    return {name: attempt for name, attempt in attempts.items() if isinstance(attempt, dict)}


def record_attempts(problem_dir: Path, fingerprints: dict[str, str], *, new_tests: bool) -> None:
    """Remembers an attempt on each solution of `fingerprints` over its previous one; solutions
    that no longer exist are forgotten. `new_tests` — the design got tests: the attempt is
    judged only after they are in the test-script; without them it has failed already."""
    solutions_dir = Path(problem_dir) / "solutions"
    tests = tests_digest(problem_dir) if new_tests else None
    attempts = {
        name: attempt
        for name, attempt in load_attempts(problem_dir).items()
        if (solutions_dir / name).is_file()
    }
    attempts |= {
        name: {"fingerprint": value, "tests_before": tests, "new_tests": new_tests}
        for name, value in fingerprints.items()
    }
    path = _path(problem_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(attempts, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def attempt_failed(attempt: dict[str, Any], current: str, problem_dir: Path) -> bool:
    """`attempt` on a solution that is still borderline now was made in the same conditions
    (`current` — the fingerprint now), and its tests have been tried."""
    if attempt.get("fingerprint") != current:
        return False
    return not attempt.get("new_tests") or attempt.get("tests_before") != tests_digest(problem_dir)


def _path(problem_dir: Path) -> Path:
    return Path(problem_dir) / ".cache" / ATTEMPTS_FILENAME
