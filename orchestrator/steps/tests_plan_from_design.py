"""A mechanical step (without a model call) — the test plan `authoring/tests_plan.yaml` from the
test design `authoring/tests_design.yaml` (`tests_design.plan_from_design`), CLAUDE.md, "Role
of each generative step", item 3.

The input is the design and `constraints.yaml` without TL/ML, so an edit of the design — by the
author, by `tests_plan` or by `tests_survivors` — rebuilds the plan without the model. The
previous version of a rewritten plan — in `.llm_backup/`: the plan isn't edited by hand.

A problem prepared before the design existed has only a plan: it is kept as is. The tests for
wrong solutions of a problem prepared before they moved into the design are moved there on the
first run of the step (`tests_design.move_plan_survivors`).

The interface is the same as the generative steps', as in `constraints_from_spec`.
"""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any

import yaml

from orchestrator.cache import (
    CacheEntry,
    compute_input_values,
    input_parts_from_values,
    load_cache_entry,
    save_cache_entry,
)
from orchestrator.cache import compute_input_hash as _cache_compute_input_hash
from orchestrator.model_contracts import ModelResponse
from orchestrator.problem_paths import (
    TESTS_DESIGN_FILENAME,
    TESTS_PLAN_FILENAME,
    authoring_path,
)
from orchestrator.spec import ProblemSpec
from orchestrator.step_inputs import INPUT, select_inputs
from orchestrator.steps.base import (
    CONSTRAINTS_ARTIFACT,
    PROBLEMS_DIR,
    PROMPTS_DIR,
    STATUS_CONFIRMED,
    TEMPLATES_DIR,
    Backup,
    StepResult,
    StepRevision,
    _write_artifacts,
    constraints_input,
    constraints_without_limits,
    existing_artifacts,
    require_constraints_yaml,
)
from orchestrator.steps.tests_design import move_plan_survivors, plan_from_design
from orchestrator.steps.tests_plan import dump_plan_part, parse_tests_plan, uncovered_notes

STEP_NAME = "tests_plan_from_design"

# Instead of the model class and the prompt hash in the cache entry.
MODEL = "none"
PROMPT_HASH = "none"


def skip_detail(
    spec: ProblemSpec, *, problem_id: str, problems_dir: Path = PROBLEMS_DIR
) -> str | None:
    problem_dir = Path(problems_dir) / problem_id
    if (
        authoring_path(problem_dir, TESTS_PLAN_FILENAME).is_file()
        and not authoring_path(problem_dir, TESTS_DESIGN_FILENAME).is_file()
    ):
        return f"no authoring/{TESTS_DESIGN_FILENAME} — {TESTS_PLAN_FILENAME} is kept as is"
    return None


def _design_text(problem_id: str, upstream_artifacts: dict[str, Any] | None) -> str:
    if not upstream_artifacts or TESTS_DESIGN_FILENAME not in upstream_artifacts:
        raise ValueError(
            f"Step '{STEP_NAME}' for '{problem_id}': upstream_artifacts has no "
            f"'{TESTS_DESIGN_FILENAME}' — the 'tests_plan' step must succeed first"
        )
    return upstream_artifacts[TESTS_DESIGN_FILENAME]


def _canonical_design(text: str) -> str:
    """The design by its values, without comments and formatting; the order of the keys stays:
    the entries go into the plan as they are. Invalid YAML — the text (`run_step` reports it)."""
    try:
        return dump_plan_part(yaml.safe_load(text))
    except yaml.YAMLError:
        return text


def _seen_inputs(
    problem_id: str,
    spec: ProblemSpec,
    upstream_artifacts: dict[str, Any] | None = None,
) -> tuple[Any, dict[str, Any] | None]:
    """Everything the step sees, by parts: which of them are input and which context —
    `step_inputs.STEP_INPUTS`."""
    constraints_yaml = require_constraints_yaml(STEP_NAME, problem_id, upstream_artifacts)
    # The number of the spec's test ideas is there for the notes about uncovered ones.
    return {"specific_test_ideas": len(spec.generation.specific_test_ideas or [])}, {
        TESTS_DESIGN_FILENAME: _canonical_design(_design_text(problem_id, upstream_artifacts)),
        CONSTRAINTS_ARTIFACT: constraints_input(STEP_NAME, constraints_yaml),
    }


def hash_inputs(
    problem_id: str,
    spec: ProblemSpec,
    upstream_artifacts: dict[str, Any] | None = None,
) -> tuple[Any, dict[str, Any] | None]:
    """The step's input, `(spec section, upstream artifacts)`."""
    return select_inputs(STEP_NAME, INPUT, *_seen_inputs(problem_id, spec, upstream_artifacts))


def compute_input_hash(
    problem_id: str,
    spec: ProblemSpec,
    upstream_artifacts: dict[str, Any] | None = None,
) -> str:
    return _cache_compute_input_hash(STEP_NAME, *hash_inputs(problem_id, spec, upstream_artifacts))


def extra_context_documents(spec: ProblemSpec, *, templates_dir: Path = TEMPLATES_DIR) -> None:
    return None


def primary_artifact_path(
    problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
) -> Path:
    return authoring_path(Path(problems_dir) / problem_id, TESTS_PLAN_FILENAME)


def current_artifacts(
    problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
) -> dict[str, Path]:
    return existing_artifacts(
        {TESTS_PLAN_FILENAME: primary_artifact_path(problem_id, spec, problems_dir=problems_dir)}
    )


def run_step(
    problem_id: str,
    spec: ProblemSpec,
    upstream_artifacts: dict[str, Any] | None = None,
    *,
    revision: StepRevision | None = None,
    saved_response: ModelResponse | None = None,
    prompts_dir: Path = PROMPTS_DIR,
    problems_dir: Path = PROBLEMS_DIR,
    templates_dir: Path = TEMPLATES_DIR,
) -> StepResult:
    """Builds the plan and writes the cache entry; a design that doesn't parse or doesn't fit
    the limits — `ValueError`, nothing is written. `revision`/`saved_response` aren't used —
    there's no model."""
    upstream_artifacts = dict(upstream_artifacts or {})
    design = _design_text(problem_id, upstream_artifacts)
    constraints_yaml = constraints_without_limits(
        require_constraints_yaml(STEP_NAME, problem_id, upstream_artifacts)
    )
    problem_dir = Path(problems_dir) / problem_id
    plan_path = primary_artifact_path(problem_id, spec, problems_dir=problems_dir)
    design_path = authoring_path(problem_dir, TESTS_DESIGN_FILENAME)
    current_plan = plan_path.read_text(encoding="utf-8") if plan_path.is_file() else None

    files: dict[str, str] = {}
    notes: list[dict[str, Any]] = []
    if load_cache_entry(problem_id, STEP_NAME, problems_dir=problems_dir) is None:
        moved = move_plan_survivors(design, current_plan, constraints_yaml)
        if moved is not None:
            design = upstream_artifacts[TESTS_DESIGN_FILENAME] = files[TESTS_DESIGN_FILENAME] = (
                moved
            )
            notes.append(
                {
                    "field": TESTS_DESIGN_FILENAME,
                    "kind": "changed",
                    "explanation": (
                        f"the tests for wrong solutions of {TESTS_PLAN_FILENAME} moved into the "
                        "section 'survivors' — the plan is now built only from the design"
                    ),
                }
            )
    plan = plan_from_design(design, constraints_yaml, spec.problem_id)
    if plan != current_plan:
        files[TESTS_PLAN_FILENAME] = plan
    notes += uncovered_notes(parse_tests_plan(plan), spec)

    backup = Backup(problem_dir)
    created: list[Path] = []
    paths = {TESTS_DESIGN_FILENAME: design_path, TESTS_PLAN_FILENAME: plan_path}
    written = _write_artifacts(files, paths.__getitem__, backup, created=created)

    input_values = compute_input_values(*hash_inputs(problem_id, spec, upstream_artifacts))
    save_cache_entry(
        problem_id,
        STEP_NAME,
        CacheEntry(
            input_hash=compute_input_hash(problem_id, spec, upstream_artifacts),
            prompt_hash=PROMPT_HASH,
            model=MODEL,
            status=STATUS_CONFIRMED,
            timestamp=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            input_parts=input_parts_from_values(input_values),
            prompt_parts={},
            input_values=input_values,
        ),
        problems_dir=problems_dir,
    )
    return StepResult(
        step_name=STEP_NAME,
        problem_id=problem_id,
        status=STATUS_CONFIRMED,
        artifact_paths=written,
        created=created,
        notes=notes,
        backup_dir=backup.directory,
    )
