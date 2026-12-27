"""A mechanical step (without a model call) — the author's TL/ML and group scoring from the
spec into `constraints.yaml`, see `orchestrator/author_constraints.py`.

`constraints_pick` copies them over the model's response itself; this step carries their
later edits, which aren't an input of `constraints_pick`. Its input is only these values, so
the file is rewritten only when they changed in the spec: what `polygon pull` or the author
changed in `constraints.yaml` survives `llm generate`. The previous version of the rewritten
file — in `.llm_backup/`. A value removed from the spec (TL back to `null`) stays in the file
as it was: only the model can choose another one (`llm generate --force --step
constraints_pick`).

Once the problem is linked to Polygon, only the values the file doesn't have are copied: the
others stay, whatever the spec says (`author_constraints.effective_values`).

The interface is the same as the generative steps', as in `limits_from_constraints`.
"""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any

from orchestrator.author_constraints import (
    apply_author_values,
    author_values,
    effective_values,
    missing_places,
)
from orchestrator.cache import (
    CacheEntry,
    compute_input_values,
    input_parts_from_values,
    save_cache_entry,
)
from orchestrator.cache import compute_input_hash as _cache_compute_input_hash
from orchestrator.model_contracts import ModelResponse
from orchestrator.problem_paths import authoring_path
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
    existing_artifacts,
    require_constraints_yaml,
)

STEP_NAME = "constraints_from_spec"

# Instead of the model class and the prompt hash in the cache entry.
MODEL = "none"
PROMPT_HASH = "none"


def skip_detail(spec: ProblemSpec, **_: Any) -> str | None:
    if author_values(spec):
        return None
    return "the spec sets neither TL/ML nor test groups — nothing to copy"


def hash_inputs(
    problem_id: str,
    spec: ProblemSpec,
    upstream_artifacts: dict[str, Any] | None = None,
) -> tuple[Any, dict[str, Any] | None]:
    """`(spec section, upstream artifacts)` for the hash: only the author's values."""
    return select_inputs(STEP_NAME, INPUT, author_values(spec), None)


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
    return authoring_path(Path(problems_dir) / problem_id, CONSTRAINTS_ARTIFACT)


def current_artifacts(
    problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
) -> dict[str, Path]:
    return existing_artifacts(
        {CONSTRAINTS_ARTIFACT: primary_artifact_path(problem_id, spec, problems_dir=problems_dir)}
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
    """Copies the author's values into `constraints.yaml` and writes the cache entry.
    `revision`/`saved_response` aren't used — there's no model."""
    text = require_constraints_yaml(STEP_NAME, problem_id, upstream_artifacts)
    values = effective_values(spec, Path(problems_dir) / problem_id)
    updated = apply_author_values(text, values)
    path = primary_artifact_path(problem_id, spec, problems_dir=problems_dir)
    backup = Backup(Path(problems_dir) / problem_id)
    written: dict[str, Path] = {}
    notes = []
    if updated != text:
        written = _write_artifacts({CONSTRAINTS_ARTIFACT: updated}, lambda filename: path, backup)
        notes.append(
            {
                "field": CONSTRAINTS_ARTIFACT,
                "kind": "changed",
                "explanation": (
                    "TL/ML and the groups' points, dependencies and policies set to the "
                    f"spec's — the previous version is in {backup.directory}"
                ),
            }
        )
    if missing := missing_places(updated, values):
        notes.append(
            {
                "field": CONSTRAINTS_ARTIFACT,
                "kind": "proposed",
                "explanation": (
                    f"{', '.join(missing)}: set in the spec, but {CONSTRAINTS_ARTIFACT} has "
                    "no place for it — not copied, make the two files agree"
                ),
            }
        )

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
        created=[],
        notes=notes,
        backup_dir=backup.directory,
    )
