"""Step 3, after the solutions — tests for the wrong solutions the tests don't catch,
CLAUDE.md, "Role of each generative step", item 3.

The base test design (`tests_plan`) doesn't design tests for particular wrong solutions:
they are added here, and only for the solutions that the local runs of
`solutions_slow`, `solutions_wrong` and `solutions_groups` report as surviving — no test
from the script gets their declared verdict (the examples don't count), or no test of a
group catches a solution whose spec item (or `passes groups` comment) says it fails the
group (`uncaught_groups`: the tests are
added in those groups). The response is the same
`authoring/tests_design.yaml` with new entries of its section `survivors` (`covers:
solutions/<name>`) and, if needed, new generators; the current design is kept as is
(`tests_design.check_design_extends`). After the step the pipeline builds the plan from the
design (`tests_plan_from_design`), writes its code again and reruns the solutions
(`pipeline.run_pipeline`, `survivor_rounds`).

The input — the survivors (name, verdict, code), the main solution, the input format,
the legend, `algorithm_hint` and `constraints.yaml` without TL/ML. The current design
isn't part of it — it's the context of the call: so the design this step itself extends
doesn't make it `stale`. The survivors are still the same after the step — the next
run doesn't call the model again for them; some of them were caught — the rest are a
new input.

A borderline time limit solution this step already tried to break in the same conditions and
didn't (`borderline_attempts`) isn't in the request again (`exhausted`); it stays in the
hashed input, so that dropping it doesn't call the model for the other survivors anew. The
conditions changed since — the step runs again (`forced_rerun_reason`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from orchestrator.cache import compute_input_hash as _cache_compute_input_hash
from orchestrator.cache import compute_input_values
from orchestrator.limits import LIMITS_FILENAME, LimitsError, parse_limits
from orchestrator.model_contracts import ModelResponse
from orchestrator.problem_paths import TESTS_DESIGN_FILENAME, authoring_path
from orchestrator.references import reference_documents
from orchestrator.spec import (
    ProblemSpec,
    SpecValidationError,
    TestGroupHint,
    load_problem_spec,
)
from orchestrator.step_inputs import CONTEXT, INPUT, select_inputs
from orchestrator.steps.base import (
    CONSTRAINTS_ARTIFACT,
    PROBLEMS_DIR,
    PROMPTS_DIR,
    TEMPLATES_DIR,
    StepResult,
    StepRevision,
    check_artifact_names,
    constraints_input,
    constraints_without_limits,
    require_constraints_yaml,
    run_generative_step,
    statement_io_section,
)
from orchestrator.steps.borderline_attempts import (
    RETRY_FAILED,
    attempt_failed,
    expected_limits,
    fingerprint,
    load_attempts,
    only_borderline,
    record_attempts,
)
from orchestrator.steps.constraints_pick import set_spec_problem_id
from orchestrator.steps.solutions import GATES, SOLUTIONS_SUBDIR, main_solution, solution_files
from orchestrator.steps.tests_design import (
    build_tests_plan,
    check_design_extends,
    keep_current_entries,
    parse_tests_design,
    plan_from_design,
)
from orchestrator.steps.tests_design import parse_limits as parse_design_limits
from orchestrator.steps.tests_plan import block_groups, each_test_counts, parse_tests_plan

STEP_NAME = "tests_survivors"
INPUTS_KEY = f"{STEP_NAME}: inputs"

# The local runs whose survivors get tests.
SURVIVOR_RUNS = ("run_slow", "run_wrong", "run_groups")
# The `covers` of a block for a surviving solution: `solutions/<name>`.
COVERS_PREFIX = f"{SOLUTIONS_SUBDIR}/"


def survivors(
    problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
) -> list[dict[str, Any]]:
    """The solutions the current local runs of `SURVIVOR_RUNS` report as surviving."""
    found = []
    for run in SURVIVOR_RUNS:
        found += GATES[run].current_survivors(problem_id, spec, problems_dir=problems_dir)
    return sorted(found, key=lambda s: s["name"])


def _fingerprints(
    problem_id: str, spec: ProblemSpec, found: list[dict[str, Any]], *, problems_dir: Path
) -> dict[str, str]:
    """The current conditions of each solution of `found` that is only borderline."""
    problem_dir = Path(problems_dir) / problem_id
    files = solution_files(problem_dir)
    time_limit = _time_limit(problem_dir)
    result = {}
    for survivor in found:
        path = files.get(survivor["name"])
        if path is None or not only_borderline(survivor):
            continue
        code = path.read_text(encoding="utf-8")
        limits = expected_limits(problem_dir, code, spec)
        result[survivor["name"]] = fingerprint(survivor, code, spec, time_limit, limits)
    return result


def exhausted(
    problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
) -> list[dict[str, Any]]:
    """The survivors that are borderline after a failed attempt to break them in the same
    conditions."""
    problem_dir = Path(problems_dir) / problem_id
    attempts = load_attempts(problem_dir)
    if not attempts:
        return []
    found = survivors(problem_id, spec, problems_dir=problems_dir)
    current = _fingerprints(problem_id, spec, found, problems_dir=problems_dir)
    return [
        survivor
        for survivor in found
        if (name := survivor["name"]) in current
        and name in attempts
        and attempt_failed(attempts[name], current[name], problem_dir)
    ]


def failed_attempts_warning(problem_id: str, *, problems_dir: Path = PROBLEMS_DIR) -> list[str]:
    """For the author, as lines: the `exhausted` solutions and what can be done about them;
    empty — there are none (or no readable spec: the command reports that itself)."""
    try:
        spec = load_problem_spec(problem_id, problems_dir=problems_dir)
    except (SpecValidationError, OSError):
        return []
    found = exhausted(problem_id, spec, problems_dir=problems_dir)
    if not found:
        return []
    time_limit = _time_limit(Path(problems_dir) / problem_id)
    against = f" with a TL of {time_limit:g}s" if time_limit is not None else ""
    return [
        "warning: borderline time limit solutions — tests_survivors tried to break them and "
        "didn't, it won't try again while the solution and the limits are the same:",
        *(f"  {s['name']}: its slowest test runs {s['max_seconds']}s{against}" for s in found),
        "  leave them as they are, change the limits or the TL, or rename them to tl_ok "
        f"('llm generate --step {STEP_NAME} --force' tries again)",
    ]


def forced_rerun_reason(
    problem_id: str, spec: ProblemSpec, upstream_artifacts: dict[str, Any] | None = None
) -> str | None:
    """A borderline solution's last attempt was made in other conditions — some of them (the
    TL, the intended complexity) aren't in the step's input."""
    changed = _inputs(problem_id, upstream_artifacts)["changed_attempts"]
    if not changed:
        return None
    return (
        f"the code, the TL or the limits of {', '.join(changed)} changed since the last attempt "
        "to break it"
    )


def skip_detail(
    spec: ProblemSpec, *, problem_id: str, problems_dir: Path = PROBLEMS_DIR
) -> str | None:
    if spec.solutions is None:
        return "spec has no 'solutions' section — no wrong solutions to catch"
    found = survivors(problem_id, spec, problems_dir=problems_dir)
    if not found:
        return "the tests from the script catch every wrong solution"
    if not RETRY_FAILED.get():
        tried = exhausted(problem_id, spec, problems_dir=problems_dir)
        if len(tried) == len(found):
            names = ", ".join(survivor["name"] for survivor in tried)
            return f"only borderline solutions are left, the last attempt to break them failed: {names}"
    return None


def load_inputs(
    problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
) -> dict[str, Any]:
    """The survivors with their code, the main solution and the current design; `exhausted` —
    the names of those left out of the request, `fingerprints` — the conditions of the
    borderline ones, `changed_attempts` — those whose last attempt was made in other ones."""
    problem_dir = Path(problems_dir) / problem_id
    files = solution_files(problem_dir)
    found = [
        {**survivor, "code": files[survivor["name"]].read_text(encoding="utf-8")}
        for survivor in survivors(problem_id, spec, problems_dir=problems_dir)
        if survivor["name"] in files
    ]
    fingerprints = _fingerprints(problem_id, spec, found, problems_dir=problems_dir)
    attempts = load_attempts(problem_dir)
    tried = [] if RETRY_FAILED.get() else exhausted(problem_id, spec, problems_dir=problems_dir)
    main = main_solution(files)
    design_path = authoring_path(problem_dir, TESTS_DESIGN_FILENAME)
    return {
        "survivors": found,
        "exhausted": [survivor["name"] for survivor in tried],
        "fingerprints": fingerprints,
        "changed_attempts": [
            name
            for name, value in fingerprints.items()
            if name in attempts and attempts[name].get("fingerprint") != value
        ],
        "main": {main: files[main].read_text(encoding="utf-8")} if main else {},
        "design": design_path.read_text(encoding="utf-8") if design_path.is_file() else None,
        "time_limit_seconds": _time_limit(problem_dir),
    }


def _time_limit(problem_dir: Path) -> float | None:
    """The problem's TL from `limits.yaml` — the context for time verdicts, not the input."""
    path = problem_dir / LIMITS_FILENAME
    try:
        time_limit_ms, _ = parse_limits(path.read_text(encoding="utf-8"))
    except (OSError, LimitsError):
        return None
    return time_limit_ms / 1000


def _inputs(problem_id: str, upstream_artifacts: dict[str, Any] | None) -> dict[str, Any]:
    if not upstream_artifacts or INPUTS_KEY not in upstream_artifacts:
        raise ValueError(f"Step '{STEP_NAME}' for '{problem_id}': the survivors aren't loaded")
    inputs = upstream_artifacts[INPUTS_KEY]
    if inputs["design"] is None:
        raise ValueError(
            f"Step '{STEP_NAME}' for '{problem_id}': no authoring/{TESTS_DESIGN_FILENAME} — "
            "the 'tests_plan' step must succeed first"
        )
    return inputs


def _build_context_sections(spec: ProblemSpec) -> dict[str, Any]:
    statement = statement_io_section(spec, include_output_and_legend=False)
    statement["legend_sketch"] = spec.statement_draft.legend_sketch
    return {
        "statement": statement,
        "solutions": {"algorithm_hint": spec.solutions.algorithm_hint if spec.solutions else None},
    }


def _seen_inputs(
    problem_id: str,
    spec: ProblemSpec,
    upstream_artifacts: dict[str, Any] | None = None,
) -> tuple[Any, dict[str, Any] | None]:
    """Everything the step sees, by parts: which of them are input and which context —
    `step_inputs.STEP_INPUTS`."""
    constraints_yaml = require_constraints_yaml(STEP_NAME, problem_id, upstream_artifacts)
    inputs = _inputs(problem_id, upstream_artifacts)
    upstream: dict[str, Any] = {
        CONSTRAINTS_ARTIFACT: constraints_input(STEP_NAME, constraints_yaml)
    }
    for survivor in inputs["survivors"]:
        upstream[f"{COVERS_PREFIX}{survivor['name']}"] = survivor["code"]
    # The verdicts, not the times: those differ from run to run.
    upstream["survivors"] = [
        {"name": s["name"], "verdict": s["verdict"]}
        | ({"uncaught_groups": s["uncaught_groups"]} if s.get("uncaught_groups") else {})
        | ({"borderline": True} if s.get("borderline") else {})
        for s in inputs["survivors"]
    ]
    for name, code in inputs["main"].items():
        upstream[f"main solution: {name}"] = code
    return _build_context_sections(spec), upstream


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


def each_test_targets(plan: dict[str, Any], groups: list[TestGroupHint]) -> list[dict[str, Any]]:
    """For the prompt: each `each_test` group with its points, its number of tests in the
    current plan (`None` — a loop) and the larger numbers it may grow to (divisors of the
    points: every test of the group is worth the same)."""
    counts = each_test_counts(list(plan.get("tests") or []), groups)
    targets = []
    for group in groups:
        if group.name not in counts:
            continue
        count = counts[group.name]
        points = group.points or 0
        larger = [n for n in range(1, points + 1) if points % n == 0 and n > (count or 0)]
        targets.append({"name": group.name, "points": points, "count": count, "allowed": larger})
    return targets


def compute_input_hash(
    problem_id: str,
    spec: ProblemSpec,
    upstream_artifacts: dict[str, Any] | None = None,
) -> str:
    return _cache_compute_input_hash(STEP_NAME, *hash_inputs(problem_id, spec, upstream_artifacts))


def extra_context_documents(
    spec: ProblemSpec, *, templates_dir: Path = TEMPLATES_DIR
) -> list[str] | None:
    """Samples — the files the spec's references give this step, as for `tests_plan`."""
    return reference_documents(STEP_NAME, spec)


def primary_artifact_path(
    problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
) -> Path:
    return authoring_path(Path(problems_dir) / problem_id, TESTS_DESIGN_FILENAME)


def current_artifacts(
    problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
) -> dict[str, Path]:
    """No revision mode: the current design is always in the request (`run_step`), and the
    response extends it."""
    return {}


def _postprocess(
    spec: ProblemSpec,
    current: dict[str, Any],
    survivors: list[dict[str, Any]],
    constraints_yaml: str,
):
    """The `problem_id` in the design — from the spec, the current design's entries — as they
    are (`tests_design.keep_current_entries`); an `uncovered` note for each survivor that no
    test of the design refers to, and for each of its `uncaught_groups` that no test referring
    to it is in."""
    set_problem_id = set_spec_problem_id(spec.problem_id, TESTS_DESIGN_FILENAME)

    def postprocess(artifacts: dict[str, str]) -> tuple[dict[str, str], list[dict[str, Any]]]:
        text = artifacts.get(TESTS_DESIGN_FILENAME)
        if text is None:
            return artifacts, []
        artifacts = {**artifacts, TESTS_DESIGN_FILENAME: keep_current_entries(current, text)}
        artifacts, notes = set_problem_id(artifacts)
        plan = parse_tests_plan(
            plan_from_design(artifacts[TESTS_DESIGN_FILENAME], constraints_yaml, spec.problem_id)
        )
        covered: dict[str, set[str]] = {}
        for test in plan["tests"]:
            for item in test.get("covers") or []:
                covered.setdefault(str(item).strip(), set()).update(block_groups(test))
        notes = [*notes]
        for survivor in survivors:
            field = f"{COVERS_PREFIX}{survivor['name']}"
            if field not in covered:
                where = ""
            else:
                missing = [
                    g for g in survivor.get("uncaught_groups") or [] if g not in covered[field]
                ]
                if not missing:
                    continue
                where = f" in group(s) {', '.join(missing)}"
            notes.append(
                {
                    "field": field,
                    "kind": "uncovered",
                    "explanation": f"no test of {TESTS_DESIGN_FILENAME} covers it{where} "
                    "(survivors[].covers) — it may survive the tests again",
                }
            )
        return artifacts, notes

    return postprocess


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
    """Runs the step for `problem_id`: the design with tests for the survivors. A design
    that doesn't parse or doesn't keep the current one isn't written: the response goes
    to conflicts and stays for `llm apply`."""
    section, upstream = hash_inputs(problem_id, spec, upstream_artifacts)
    context_values = compute_input_values(*context_inputs(problem_id, spec, upstream_artifacts))
    constraints_yaml = constraints_without_limits(
        require_constraints_yaml(STEP_NAME, problem_id, upstream_artifacts)
    )
    inputs = _inputs(problem_id, upstream_artifacts)
    requested = [s for s in inputs["survivors"] if s["name"] not in inputs["exhausted"]]
    limits = parse_design_limits(constraints_yaml)
    current = parse_tests_design(inputs["design"], limits)
    current_plan = build_tests_plan(current, limits, spec.problem_id)
    context = {
        "problem_id": spec.problem_id,
        **_build_context_sections(spec),
        "constraints_yaml": constraints_yaml,
        "design": inputs["design"],
        "main": inputs["main"],
        "survivors": requested,
        "time_limit_seconds": inputs["time_limit_seconds"],
        "each_test_groups": each_test_targets(current_plan, limits.groups or []),
    }

    def resolve_artifact_path(filename: str) -> Path:
        if filename != TESTS_DESIGN_FILENAME:
            raise ValueError(
                f"Step '{STEP_NAME}' returns only {TESTS_DESIGN_FILENAME}, got '{filename}'"
            )
        return primary_artifact_path(problem_id, spec, problems_dir=problems_dir)

    def validate_artifacts(artifacts: dict[str, str]) -> None:
        check_artifact_names(STEP_NAME, {TESTS_DESIGN_FILENAME}, artifacts)
        text = artifacts[TESTS_DESIGN_FILENAME]
        check_design_extends(current, parse_tests_design(text, limits))
        plan_from_design(text, constraints_yaml, spec.problem_id)

    result = run_generative_step(
        step_name=STEP_NAME,
        problem_id=problem_id,
        context=context,
        input_hash=compute_input_hash(problem_id, spec, upstream_artifacts),
        input_values=compute_input_values(section, upstream),
        context_values=context_values,
        revision=revision,
        saved_response=saved_response,
        resolve_artifact_path=resolve_artifact_path,
        validate_artifacts=validate_artifacts,
        prompts_dir=prompts_dir,
        problems_dir=problems_dir,
        templates_dir=templates_dir,
        extra_context_documents=extra_context_documents(spec, templates_dir=templates_dir),
        postprocess_artifacts=_postprocess(spec, current, requested, constraints_yaml),
    )
    if not result.conflicts:
        names = {survivor["name"] for survivor in requested}
        design = primary_artifact_path(problem_id, spec, problems_dir=problems_dir)
        record_attempts(
            Path(problems_dir) / problem_id,
            {name: value for name, value in inputs["fingerprints"].items() if name in names},
            new_tests=parse_tests_design(design.read_text(encoding="utf-8"), limits) != current,
        )
    return result
