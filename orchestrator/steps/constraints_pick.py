"""Step 2 — fixing the limits (N/TL/ML, test groups) + validator.cpp,
CLAUDE.md, "Role of each generative step", item 2.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from orchestrator.author_constraints import apply_author_values, effective_values
from orchestrator.cache import compute_input_hash as _cache_compute_input_hash
from orchestrator.cache import compute_input_values
from orchestrator.limits import MEMORY_KEY, TIME_KEY
from orchestrator.model_contracts import ModelResponse
from orchestrator.problem_paths import authoring_path
from orchestrator.references import reference_documents
from orchestrator.spec import (
    SPEC_REFERENCES_FIELD,
    ProblemSpec,
    SpecInitError,
    check_group_variables,
    set_problem_id,
)
from orchestrator.step_inputs import CONTEXT, INPUT, select_inputs
from orchestrator.steps.base import (
    CONSTRAINTS_ARTIFACT,
    PROBLEMS_DIR,
    PROMPTS_DIR,
    TEMPLATES_DIR,
    StepResult,
    StepRevision,
    StepUncertainError,
    existing_artifacts,
    run_generative_step,
    statement_io_section,
    with_default_lists,
)
from orchestrator.test_groups import (
    GROUP_AUTHOR_FIELDS,
    TEST_GROUPS_KEY,
    TestGroupsError,
    parse_test_groups,
)

STEP_NAME = "constraints_pick"

# Optional[list[...]] fields of the constraints section over which user.md.j2 does
# {% for %} without a null check (see base.with_default_lists).
_LIST_FIELDS = ["special_guarantees", "test_groups_hint", "uncertain_points"]


def _build_context_sections(spec: ProblemSpec) -> dict[str, Any]:
    """The spec sections for rendering the prompt; the cache hash input and the context are
    split from them (`hash_inputs`, `context_inputs`), so that they don't diverge. Besides the `constraints` section — the input
    format from `statement_draft` (`base.statement_io_section`, without the legend and
    the output): the validator reads the input token by token, and it has nowhere to take the order/split into
    lines from except `formal_input_sketch`.
    """
    return {
        "constraints": with_default_lists(
            spec.constraints.model_dump(mode="json", exclude=SPEC_REFERENCES_FIELD), _LIST_FIELDS
        ),
        "statement": statement_io_section(spec, include_output_and_legend=False),
    }


def _split_author_values(section: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The `constraints` section in two: what the step decides by, and the author's values the
    orchestrator copies into `constraints.yaml` itself (`orchestrator/author_constraints.py`):
    TL/ML and the groups' dependencies, points and policies."""
    limits = (TIME_KEY, MEMORY_KEY)
    groups = section["test_groups_hint"]
    decided = {key: value for key, value in section.items() if key not in limits}
    decided["test_groups_hint"] = [
        {key: value for key, value in group.items() if key not in GROUP_AUTHOR_FIELDS}
        for group in groups
    ]
    copied: dict[str, Any] = {key: section[key] for key in limits}
    if groups:
        copied["test_groups_scoring"] = [
            {key: group[key] for key in ("name", *GROUP_AUTHOR_FIELDS)} for group in groups
        ]
    return decided, copied


# The full points of a problem with test groups.
FULL_POINTS = 100
GROUPS_HINT_FIELD = "constraints.test_groups_hint"


def _check_groups_are_set(problem_id: str, spec: ProblemSpec) -> None:
    """`test_groups_needed` without `test_groups_hint`: the groups (their limits, points,
    dependencies) are the author's — set in the spec by the author or by `init --draft`,
    the step doesn't invent them. `StepUncertainError` without calling the model."""
    constraints = spec.constraints
    if constraints.test_groups_needed and not constraints.test_groups_hint:
        explanation = (
            "test_groups_needed is true, but the groups aren't set: the steps don't invent "
            f"test groups — set {GROUPS_HINT_FIELD} (each group with its limits and points)"
        )
        raise StepUncertainError(
            STEP_NAME,
            problem_id,
            [{"field": GROUPS_HINT_FIELD, "kind": "uncertain", "explanation": explanation}],
        )


def check_test_groups_artifact(
    text: str, spec: ProblemSpec, author_points: dict[str, int] | None = None
) -> None:
    """The structural check of the test groups in the model's `constraints.yaml`, before it
    is written (`validate_artifacts`: a failure — a conflict, nothing is applied). The
    groups must read as `orchestrator/test_groups.py` reads them (names, dependencies of
    listed groups), their `variables` — the spec's variables within their
    numeric bounds, every dependency — an earlier group, points — given for
    every group or none, summing to 100 (or to the total of the author's points, when the
    spec's `test_groups_hint` gives points to every group; `author_points` — the points by
    group that aren't the model's, if they aren't just the spec's), `validator.groups` — only of
    listed groups, each once, and none without `test_groups`. `ValueError` with every
    problem found."""
    try:
        groups = parse_test_groups(text)
    except TestGroupsError as exc:
        raise ValueError(str(exc)) from exc
    data = yaml.safe_load(text)
    validator = data.get("validator") if isinstance(data, dict) else None
    validator_groups = validator.get("groups") if isinstance(validator, dict) else None
    errors: list[str] = []
    if groups is None:
        if validator_groups:
            errors.append(f"validator.groups is set, but there are no {TEST_GROUPS_KEY}")
    else:
        names = [group.name for group in groups]
        for index, group in enumerate(groups):
            for dependency in group.dependencies or []:
                if dependency not in names[:index]:
                    errors.append(
                        f"group {group.name} depends on group {dependency}, "
                        "which isn't an earlier group"
                    )
        try:
            check_group_variables(groups, spec.constraints.variables, TEST_GROUPS_KEY)
        except ValueError as exc:
            errors.append(str(exc))
        errors += _points_errors(groups, spec, author_points or {})
        errors += _validator_groups_errors(validator_groups, names)
    if errors:
        raise ValueError(
            f"{CONSTRAINTS_ARTIFACT}: invalid test groups:\n"
            + "\n".join(f"- {error}" for error in errors)
        )


def _points_errors(groups: list, spec: ProblemSpec, author_points: dict[str, int]) -> list[str]:
    without = [group.name for group in groups if group.points is None]
    if len(without) == len(groups):
        return []
    if without:
        return [f"groups {', '.join(without)} have no points, the other groups have"]
    total = sum(group.points for group in groups)
    hint = spec.constraints.test_groups_hint or []
    author_total = (
        sum(group.points for group in hint)
        if hint and all(group.points is not None for group in hint)
        else None
    )
    if total in (FULL_POINTS, author_total) or all(
        author_points.get(group.name) == group.points for group in groups
    ):
        return []
    return [f"the points of the groups sum to {total}, not {FULL_POINTS}"]


def _validator_groups_errors(validator_groups: Any, names: list[str]) -> list[str]:
    if validator_groups is None:
        return []
    if not isinstance(validator_groups, list) or not all(
        isinstance(item, dict) for item in validator_groups
    ):
        return ["validator.groups must be a list of groups"]
    errors = []
    seen: set[str] = set()
    for item in validator_groups:
        name = str(item.get("name", "")).strip()
        if name not in names:
            errors.append(f"validator.groups has '{name}', which isn't one of {TEST_GROUPS_KEY}")
        elif name in seen:
            errors.append(f"validator.groups has group {name} twice")
        seen.add(name)
    return errors


def set_author_values(
    spec: ProblemSpec,
    values: dict[str, Any],
) -> Callable[[dict[str, str]], tuple[dict[str, str], list[dict[str, Any]]]]:
    """`postprocess_artifacts` of the step: `set_spec_problem_id` and the author's TL/ML and
    group scoring over the model's response: `values` —
    `author_constraints.effective_values`."""
    set_problem_id_in = set_spec_problem_id(spec.problem_id)

    def postprocess(artifacts: dict[str, str]) -> tuple[dict[str, str], list[dict[str, Any]]]:
        artifacts, notes = set_problem_id_in(artifacts)
        text = artifacts.get(CONSTRAINTS_ARTIFACT)
        if text is None or (fixed := apply_author_values(text, values)) == text:
            return artifacts, notes
        note = {
            "field": CONSTRAINTS_ARTIFACT,
            "kind": "restored",
            "explanation": (
                "TL/ML or the groups' points, dependencies and policies differed from the "
                "author's — replaced by the orchestrator with those of the spec or, once the "
                "problem is linked to Polygon, of its current files"
            ),
        }
        return {**artifacts, CONSTRAINTS_ARTIFACT: fixed}, [*notes, note]

    return postprocess


def set_spec_problem_id(
    problem_id: str, artifact: str | None = None
) -> Callable[[dict[str, str]], tuple[dict[str, str], list[dict[str, Any]]]]:
    """`postprocess_artifacts` for `run_generative_step`: the `problem_id` in the
    step's YAML artifact (`artifact`, `constraints.yaml` by default) is set by the
    orchestrator from the spec, not by the model — it could have rewritten it wrongly.
    There's no `problem_id:` line in the response — the file as is."""
    artifact = artifact or CONSTRAINTS_ARTIFACT

    def postprocess(artifacts: dict[str, str]) -> tuple[dict[str, str], list[dict[str, Any]]]:
        text = artifacts.get(artifact)
        if text is None:
            return artifacts, []
        try:
            fixed = set_problem_id(text, problem_id)
        except SpecInitError:
            return artifacts, []
        if fixed == text:
            return artifacts, []
        note = {
            "field": "problem_id",
            "kind": "restored",
            "explanation": (
                f"problem_id in {artifact} replaced by the orchestrator with '{problem_id}' from the spec"
            ),
        }
        return {**artifacts, artifact: fixed}, [note]

    return postprocess


def compute_input_hash(
    problem_id: str,
    spec: ProblemSpec,
    upstream_artifacts: dict[str, Any] | None = None,
) -> str:
    """The step's input hash without calling the model — see `statement_draft.compute_input_hash`
    and CLAUDE.md, "Caching by spec hash". The input — the `constraints` section +
    the input format from `statement_draft` (see `_build_context_sections`): an edit of the
    input format must invalidate `validator.cpp` too.
    `problem_id`/`upstream_artifacts` aren't used, they're present for the sake of the
    single signature of all steps.
    """
    return _cache_compute_input_hash(STEP_NAME, *hash_inputs(problem_id, spec, upstream_artifacts))


def _seen_inputs(
    problem_id: str,
    spec: ProblemSpec,
    upstream_artifacts: dict[str, Any] | None = None,
) -> tuple[Any, dict[str, Any] | None]:
    """Everything the step sees, by parts: which of them are input and which context —
    `step_inputs.STEP_INPUTS`."""
    sections = _build_context_sections(spec)
    decided, copied = _split_author_values(sections["constraints"])
    return {**sections, "constraints": {**decided, **copied}}, None


def hash_inputs(
    problem_id: str,
    spec: ProblemSpec,
    upstream_artifacts: dict[str, Any] | None = None,
) -> tuple[Any, dict[str, Any] | None]:
    """The step's input, `(spec section, upstream artifacts)`."""
    return select_inputs(STEP_NAME, INPUT, *_seen_inputs(problem_id, spec, upstream_artifacts))


def context_inputs(
    problem_id: str,
    spec: ProblemSpec,
    upstream_artifacts: dict[str, Any] | None = None,
) -> tuple[Any, dict[str, Any] | None]:
    """What the model sees besides the input, in the form of `hash_inputs`: a change of it
    doesn't rerun the step (`.claude/rules/steps.md`, "Input and context")."""
    return select_inputs(STEP_NAME, CONTEXT, *_seen_inputs(problem_id, spec, upstream_artifacts))


def primary_artifact_path(
    problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
) -> Path:
    """The path to the step's primary artifact, see `statement_draft.primary_artifact_path`."""
    return authoring_path(Path(problems_dir) / problem_id, CONSTRAINTS_ARTIFACT)


def current_artifacts(
    problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
) -> dict[str, Path]:
    """The step's current files on disk: artifact name (as the
    model would return it) -> path — for revision mode (`base.StepRevision`). `constraints.yaml` and
    `validator.cpp`."""
    problem_dir = Path(problems_dir) / problem_id
    return existing_artifacts(
        {
            CONSTRAINTS_ARTIFACT: primary_artifact_path(
                problem_id, spec, problems_dir=problems_dir
            ),
            "validator.cpp": problem_dir / "validator.cpp",
        }
    )


def extra_context_documents(
    spec: ProblemSpec, *, templates_dir: Path = TEMPLATES_DIR
) -> list[str] | None:
    """Samples for a particular call — the files the spec's references
    give this step (the shared `references` and `constraints.references`, see
    `orchestrator/references.py`). The single signature with all steps is needed by
    `pipeline.py` to compute `compute_prompt_hash` the same way.
    """
    return reference_documents(STEP_NAME, spec)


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
    """Runs the `constraints_pick` step for `problem_id`.

    Input: the spec's `constraints` section — first of all
    `intended_complexity` and `complexity_reasoning`, as well as `variables`,
    `special_guarantees`, `test_groups_hint`, the limits and `uncertain_points`.
    Plus the input format from `statement_draft` (`formal_input_sketch`,
    `indexing`, the examples' input) — the source of the reading order for
    `validator.cpp`; the legend isn't passed.

    The model **has no right** to derive the solution's asymptotics from the problem's
    legend on its own — the only source of the asymptotics is
    `constraints.intended_complexity`/`complexity_reasoning`, given by the author
    explicitly (CLAUDE.md, "Role of each generative step", item 2). An empty/un-
    formulated `intended_complexity` is already rejected at the level of
    `orchestrator.spec.load_spec` (a mandatory non-empty field), but if the
    prompt still can't reconcile the limits with this justification —
    it must return `status: uncertain` rather than guess, and this call
    ends with `StepUncertainError` without writing files (see "Escalation rule
    on uncertainty"). For values not set by the author explicitly
    (e.g. `variables[].max: null` or `time_limit_seconds: null`),
    only `status: proposed` with a justification in `notes` is allowed, never
    `confirmed`.

    Besides `constraints.yaml`, the same model call writes `validator.cpp` —
    an implementation of the `validator` section (`constants`/`checks`) from `constraints.yaml`
    1-to-1, following the `validator.cpp` of the sample problem (CLAUDE.md, "Role of each
    generative step", item 2). It isn't a separate step: `status: uncertain`
    stops both files at once, `validator.cpp` isn't written without
    `constraints.yaml` and vice versa.

    On success it writes `problems/<problem_id>/authoring/constraints.yaml` and
    `problems/<problem_id>/validator.cpp`; `validator.cpp` is additionally
    run through `compile_check` (like any other `.cpp` artifact —
    see `run_generative_step`).

    `upstream_artifacts` isn't used: `constraints_pick` depends only
    on the spec (CLAUDE.md, "Caching by spec hash").
    """
    _check_groups_are_set(problem_id, spec)
    context = {"problem_id": spec.problem_id, **_build_context_sections(spec)}
    input_hash = compute_input_hash(problem_id, spec, upstream_artifacts)
    input_values = compute_input_values(*hash_inputs(problem_id, spec, upstream_artifacts))
    context_values = compute_input_values(*context_inputs(problem_id, spec, upstream_artifacts))

    values = effective_values(spec, Path(problems_dir) / problem_id)
    author_points = {
        name: fields["points"]
        for name, fields in values.get("groups", {}).items()
        if "points" in fields
    }

    def resolve_artifact_path(filename: str) -> Path:
        if filename == CONSTRAINTS_ARTIFACT:
            return primary_artifact_path(problem_id, spec, problems_dir=problems_dir)
        return Path(problems_dir) / problem_id / filename

    def validate_artifacts(artifacts: dict[str, str]) -> None:
        if CONSTRAINTS_ARTIFACT in artifacts:
            # As it will be written: the author's values are over the model's.
            text = apply_author_values(artifacts[CONSTRAINTS_ARTIFACT], values)
            check_test_groups_artifact(text, spec, author_points)

    return run_generative_step(
        step_name=STEP_NAME,
        problem_id=problem_id,
        context=context,
        input_hash=input_hash,
        input_values=input_values,
        context_values=context_values,
        revision=revision,
        saved_response=saved_response,
        resolve_artifact_path=resolve_artifact_path,
        prompts_dir=prompts_dir,
        problems_dir=problems_dir,
        templates_dir=templates_dir,
        validate_artifacts=validate_artifacts,
        extra_context_documents=extra_context_documents(spec, templates_dir=templates_dir),
        postprocess_artifacts=set_author_values(spec, values),
    )
