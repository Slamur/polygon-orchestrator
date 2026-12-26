"""What each step takes: one table (`STEP_INPUTS`) from which the input hash, the context, the
artifacts read from the previous steps, the files of the local runs, the graph for the forecast
of `llm status` and the table in `.claude/rules/steps.md` are built.

A step's module assembles the values of everything it sees; `select_inputs` picks from them, by
this table, the input (hashed, a change reruns the step) or the context (the model sees it, a
change doesn't rerun the step — `.claude/rules/steps.md`, "Input and context"). A part that
isn't in the table is an error, so a new one can't get into the prompt with its role undecided.

Selectors are the names of the parts as the cache stores them (`cache.compute_input_values`):
`spec: <section>.<field>`, `upstream: <file>[: <part>]`, for the local runs
`upstream: file: <path>`; `*` at the end stands for any rest of the name.

`python -m orchestrator.step_inputs` prints the table for the rules.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
from functools import cache
from typing import Any

from orchestrator.step_order import LLM_STEPS, STEP_ORDER
from orchestrator.test_groups import GROUP_AUTHOR_FIELDS, GROUP_DEPENDENCY_FIELDS

INPUT = "input"
CONTEXT = "context"
# A file the step edits in place: it runs after the step that writes the file, but the file
# isn't part of its input.
REWRITES = "rewrites"

SPEC_PREFIX = "spec: "
UPSTREAM_PREFIX = "upstream: "
FILE_PREFIX = f"{UPSTREAM_PREFIX}file: "

CONSTRAINTS = "constraints.yaml"
TESTS_DESIGN = "tests_design.yaml"
TESTS_PLAN = "tests_plan.yaml"

# The artifacts the pipeline hands from step to step (`pipeline._load_upstream`) -> the steps
# that write them, in execution order.
ARTIFACT_PRODUCERS: dict[str, tuple[str, ...]] = {
    # `constraints_from_spec` rewrites the author's values in the file.
    CONSTRAINTS: ("constraints_pick", "constraints_from_spec"),
    # `tests_survivors` extends the design: the steps after it read the extended one.
    TESTS_DESIGN: ("tests_plan", "tests_survivors"),
    TESTS_PLAN: ("tests_plan_from_design",),
}


@dataclass(frozen=True)
class Part:
    """`group_fields` — for `constraints.yaml`: which of the values the author sets for a test
    group are taken besides its name and limits; `sources` — the steps that write it, if it
    isn't one of `ARTIFACT_PRODUCERS`; `what` — for the rules' table: what it is, if the
    selector doesn't say."""

    selector: str
    mode: str = INPUT
    group_fields: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    what: str = ""

    def matches(self, name: str) -> bool:
        if self.selector.endswith("*"):
            return name.startswith(self.selector[:-1])
        return name == self.selector

    @property
    def artifact(self) -> str | None:
        """The artifact of `ARTIFACT_PRODUCERS` the part is (a part of)."""
        if not self.selector.startswith(UPSTREAM_PREFIX):
            return None
        name = self.selector.removeprefix(UPSTREAM_PREFIX).split(": ")[0]
        return name if name in ARTIFACT_PRODUCERS else None


def _spec(section: str, *fields: str, mode: str = INPUT) -> tuple[Part, ...]:
    return tuple(Part(f"{SPEC_PREFIX}{section}.{field}", mode) for field in fields)


def _upstream(name: str, mode: str = INPUT, **kwargs: Any) -> Part:
    return Part(f"{UPSTREAM_PREFIX}{name}", mode, **kwargs)


def _files(*names: str) -> tuple[Part, ...]:
    return tuple(Part(f"{FILE_PREFIX}{name}") for name in names)


# `constraints.yaml` by its values, without TL/ML.
_CONSTRAINTS = _upstream(CONSTRAINTS)
_CONSTRAINTS_WITH_SCORING = replace(_CONSTRAINTS, group_fields=GROUP_AUTHOR_FIELDS)

# The statement for the steps that write code: the formats are what the code is written to, the
# legend and the examples are context.
_INPUT_FORMAT = _spec("statement", "formal_input_sketch", "indexing")
_EXAMPLES = _spec("statement", "sample_examples", mode=CONTEXT)
_LEGEND = _spec("statement", "legend_sketch", mode=CONTEXT)
_OUTPUT_FORMAT = _spec("statement", "formal_output_sketch", "interaction_sketch")

_SOLUTION_STAGE = (
    *_spec("solutions", "algorithm_hint"),
    *_spec("constraints", "intended_complexity"),
    *_INPUT_FORMAT,
    *_OUTPUT_FORMAT,
    _CONSTRAINTS,
    *_LEGEND,
    *_EXAMPLES,
)
_ORDERED_SOLUTIONS = _spec("solutions", "languages", "wanted_verdicts", "known_wrong_approaches")
_EARLIER_SOLUTIONS = _upstream("solutions/*", CONTEXT, what="the correct solutions")
_MAIN_SOLUTION = _upstream("solutions/*", CONTEXT, what="the main solution")

_RUN_CONSTRAINTS = Part(f"{FILE_PREFIX}authoring/{CONSTRAINTS}")
_SOLUTIONS_RUN = (
    Part("spec: checker.*"),
    Part("spec: interactive"),
    Part("spec: sample_outputs"),
    Part("spec: known_wrong_approaches"),
    Part("spec: report_format", what="the version of the run's report"),
    *_files(
        "solutions/*",
        "validator.cpp",
        "checker.cpp",
        "interactor.cpp",
        "limits.yaml",
        "test_script",
    ),
    replace(_RUN_CONSTRAINTS, group_fields=GROUP_DEPENDENCY_FIELDS),
    *_files("resources/*", "generators/*", "statement/examples/*"),
)

STEP_INPUTS: dict[str, tuple[Part, ...]] = {
    "statement_draft": (
        Part("spec: legend_sketch"),
        Part("spec: formal_input_sketch"),
        Part("spec: formal_output_sketch"),
        Part("spec: interaction_sketch"),
        Part("spec: indexing"),
        Part("spec: sample_examples"),
        Part("spec: known_ambiguities"),
        Part("spec: preserve_legend_verbatim"),
        Part("spec: language", what="if it isn't the default one"),
        Part("spec: test_groups"),
        Part("spec: variables"),
    ),
    "constraints_pick": (
        *_spec(
            "constraints",
            "intended_complexity",
            "complexity_reasoning",
            "variables",
            "special_guarantees",
            "test_groups_needed",
            "test_groups_hint",
            "uncertain_points",
        ),
        *_INPUT_FORMAT,
        # What the orchestrator copies into `constraints.yaml` itself.
        *_spec(
            "constraints",
            "time_limit_seconds",
            "memory_limit_mb",
            "test_groups_scoring",
            mode=CONTEXT,
        ),
        *_EXAMPLES,
    ),
    "constraints_from_spec": (
        *_spec("limits", "time_limit_seconds", "memory_limit_mb"),
        Part("spec: groups.*", what="dependencies, points and policies by group"),
        _upstream(CONSTRAINTS, REWRITES),
    ),
    "limits_from_constraints": (_upstream(f"{CONSTRAINTS}: limits"),),
    "validator_tests": (
        *_INPUT_FORMAT,
        _upstream(f"{CONSTRAINTS}: validator"),
        _upstream(f"{CONSTRAINTS}: group names"),
        *_EXAMPLES,
        _upstream("validator.cpp", CONTEXT),
        _upstream(CONSTRAINTS, CONTEXT),
    ),
    "run_validator_tests": (
        *_files("validator.cpp", "validator_tests.yaml"),
        _RUN_CONSTRAINTS,
        *_files("resources/*"),
    ),
    "tests_plan": (
        *_spec("generation", "generator_ideas", "specific_test_ideas", "script_style"),
        *_spec("solutions", "algorithm_hint"),
        *_INPUT_FORMAT,
        _CONSTRAINTS_WITH_SCORING,
        *_LEGEND,
        *_EXAMPLES,
    ),
    "tests_plan_from_design": (
        _upstream(TESTS_DESIGN),
        _CONSTRAINTS_WITH_SCORING,
        Part("spec: specific_test_ideas", what="their number"),
    ),
    "generators_draft": (
        *_INPUT_FORMAT,
        _CONSTRAINTS,
        _upstream(f"{TESTS_PLAN}: *", what="each generator by itself"),
        *_EXAMPLES,
    ),
    "test_script_draft": (
        *_spec("generation", "script_style"),
        _CONSTRAINTS_WITH_SCORING,
        _upstream(f"{TESTS_PLAN}: constants"),
        _upstream(f"{TESTS_PLAN}: tests"),
        _upstream(f"{TESTS_PLAN}: generators", what="their signatures"),
    ),
    "run_tests": (
        *_files("generators/*", "test_script", "validator.cpp"),
        replace(_RUN_CONSTRAINTS, group_fields=GROUP_AUTHOR_FIELDS),
        *_files("resources/*", "statement/examples/*"),
    ),
    "scoring_table": (
        Part("spec: language"),
        _upstream(f"{CONSTRAINTS}: test_groups", group_fields=GROUP_AUTHOR_FIELDS),
        _upstream("authoring/scoring.yaml", sources=("statement_draft",)),
        _upstream("run_tests: tests per group"),
    ),
    "checker_draft": (Part("spec", what="`checker.custom_comparison_notes`"),),
    "interactor_draft": (
        *_spec("interactor", "behavior_notes"),
        *_INPUT_FORMAT,
        *_spec("statement", "interaction_sketch"),
        *_EXAMPLES,
    ),
    "solutions_main": (*_spec("solutions", "language"), *_SOLUTION_STAGE),
    "run_main": _SOLUTIONS_RUN,
    "solutions_ok": (
        *_spec("solutions", "languages", "main_language", "alternative_approaches"),
        # It translates the main solution into the other languages.
        _upstream("solutions/*", sources=("solutions_main",), what="the main solution"),
        *_SOLUTION_STAGE,
    ),
    "run_ok": _SOLUTIONS_RUN,
    "checker_tests": (
        Part("spec: custom_comparison_notes"),
        *_INPUT_FORMAT,
        *_OUTPUT_FORMAT,
        _CONSTRAINTS,
        *_LEGEND,
        *_EXAMPLES,
        _upstream("checker.cpp", CONTEXT),
    ),
    "run_checker_tests": (
        Part("spec: checker.*"),
        Part("spec: sample_outputs"),
        *_files("checker.cpp", "validator.cpp", "limits.yaml", "checker_tests.yaml"),
        _RUN_CONSTRAINTS,
        *_files("resources/*", "statement/examples/*", "solutions/*"),
    ),
    "solutions_slow": (*_ORDERED_SOLUTIONS, *_SOLUTION_STAGE, _EARLIER_SOLUTIONS),
    "run_slow": _SOLUTIONS_RUN,
    "solutions_wrong": (*_ORDERED_SOLUTIONS, *_SOLUTION_STAGE, _EARLIER_SOLUTIONS),
    "run_wrong": _SOLUTIONS_RUN,
    "solutions_groups": (
        *_spec("solutions", "languages", "main_language"),
        *_SOLUTION_STAGE,
        _MAIN_SOLUTION,
        _upstream("group results", CONTEXT, what="how each solution did on each group"),
    ),
    "run_groups": _SOLUTIONS_RUN,
    "tests_survivors": (
        _upstream(
            "survivors",
            sources=("solutions_slow", "solutions_wrong", "solutions_groups"),
            what="the uncaught solutions with their verdicts",
        ),
        _upstream("solutions/*", what="the code of the uncaught solutions"),
        *_INPUT_FORMAT,
        *_spec("solutions", "algorithm_hint"),
        _CONSTRAINTS_WITH_SCORING,
        *_LEGEND,
        *_EXAMPLES,
        _upstream("main solution: *", CONTEXT),
    ),
    "tutorial_draft": (
        Part("spec: sample_examples"),
        Part("spec: language", what="if it isn't the default one"),
        _upstream("authoring/draft-tutorial.md"),
        _upstream("statement/*"),
        _upstream("solutions/*", what="those named with `--ref`"),
    ),
}


def _mode(step_name: str, name: str) -> str:
    for part in STEP_INPUTS[step_name]:
        if part.mode != REWRITES and part.matches(name):
            return part.mode
    raise ValueError(
        f"Step '{step_name}': '{name}' isn't in step_inputs.STEP_INPUTS — it must say whether "
        "it is input or context"
    )


def select_inputs(
    step_name: str, mode: str, section: Any, upstream: dict[str, Any] | None = None
) -> tuple[Any, dict[str, Any] | None]:
    """The parts of `mode` among everything the step sees, `(spec section, upstream artifacts)`
    in the form `cache.compute_input_values` takes. A section that isn't a dict is one part, an
    empty one stays with the input."""
    if isinstance(section, dict):
        selected: Any = {}
        for key, value in section.items():
            if isinstance(value, dict) and value:
                fields = {
                    name: item
                    for name, item in value.items()
                    if _mode(step_name, f"{SPEC_PREFIX}{key}.{name}") == mode
                }
                if fields:
                    selected[key] = fields
            elif isinstance(value, dict):
                if mode == INPUT:
                    selected[key] = value
            elif _mode(step_name, f"{SPEC_PREFIX}{key}") == mode:
                selected[key] = value
    else:
        selected = section if mode == INPUT else {}
    if upstream is None:
        return selected, None
    return selected, {
        name: value
        for name, value in upstream.items()
        if _mode(step_name, f"{UPSTREAM_PREFIX}{name}") == mode
    }


def constraints_group_fields(step_name: str) -> tuple[str, ...]:
    """The author's values of the test groups that are part of the step's input
    (`base.canonical_constraints`)."""
    return next(
        (part.group_fields for part in STEP_INPUTS[step_name] if part.group_fields),
        (),
    )


def upstream_artifacts_of(step_name: str) -> list[str]:
    """The artifacts of the previous steps the step takes (`ARTIFACT_PRODUCERS`)."""
    taken = {part.artifact for part in STEP_INPUTS[step_name]}
    return [name for name in ARTIFACT_PRODUCERS if name in taken]


def run_files(step_name: str) -> list[str]:
    """The files a local run reads, relative to the problem directory; `<dir>/*` — everything in
    the directory."""
    return [
        part.selector.removeprefix(FILE_PREFIX)
        for part in STEP_INPUTS[step_name]
        if part.selector.startswith(FILE_PREFIX)
    ]


def _part_sources(part: Part) -> Iterator[str]:
    yield from part.sources
    if part.artifact is None:
        return
    for producer in ARTIFACT_PRODUCERS[part.artifact]:
        # Of what `constraints_from_spec` writes only the groups' scoring is input of steps;
        # TL/ML — only of `limits_from_constraints`, which calls no model.
        if producer != "constraints_from_spec" or part.group_fields:
            yield producer


@cache
def step_dependencies() -> dict[str, tuple[str, ...]]:
    """A step -> the steps whose files are its input, directly: for the forecast of `llm
    status` (`cascade.py`). Context isn't a dependency; the local runs aren't here: they read
    almost everything and call no model."""
    dependencies = {}
    for step in STEP_ORDER:
        if run_files(step):
            continue
        sources = {
            source
            for part in STEP_INPUTS[step]
            if part.mode != CONTEXT
            for source in _part_sources(part)
        }
        if earlier := [s for s in STEP_ORDER[: STEP_ORDER.index(step)] if s in sources]:
            dependencies[step] = tuple(earlier)
    return dependencies


def _labels(parts: list[Part]) -> str:
    """The parts of one cell; the fields of one spec section — together."""
    labels: list[str] = []
    sections: dict[str, int] = {}
    for part in parts:
        section, dot, name = part.selector.removeprefix(SPEC_PREFIX).partition(".")
        if part.selector.startswith(SPEC_PREFIX) and dot and name != "*":
            if section in sections:
                labels[sections[section]] += f", `{name}`"
                continue
            sections[section] = len(labels)
            labels.append(f"{SPEC_PREFIX}{section} — `{name}`")
            continue
        name = part.selector.removeprefix(FILE_PREFIX).removeprefix(UPSTREAM_PREFIX)
        notes = [part.what] if part.what else []
        if part.group_fields:
            notes.append(f"with the groups' {', '.join(part.group_fields)}")
        labels.append(f"`{name}`" + (f" ({'; '.join(notes)})" if notes else ""))
    return "; ".join(labels) or "—"


def rules_table() -> str:
    """The table of `.claude/rules/steps.md` (checked by a test); steps with the same parts
    share a row."""
    rows: dict[tuple[Part, ...], list[str]] = {}
    for step in LLM_STEPS:
        rows.setdefault(STEP_INPUTS[step], []).append(f"`{step}`")
    lines = ["| Step | Input | Context |", "|---|---|---|"]
    for parts, steps in rows.items():
        cells = [_labels([p for p in parts if p.mode == mode]) for mode in (INPUT, CONTEXT)]
        lines.append(f"| {', '.join(steps)} | {' | '.join(cells)} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    print(rules_table(), end="")
