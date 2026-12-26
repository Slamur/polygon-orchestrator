"""The step names of both pipelines in execution order — separately from the
steps themselves and without a single heavy import.

The CLI (`cli.py`) builds the parser (`choices` of `--step`) on every run,
including on every Tab press in shell completion, and mustn't pull in the
steps themselves, and with them pydantic and requests, for the sake of a list of names. That the
names match the real steps (`pipeline._STEP_MODULES`, `polygon.pipeline._POLYGON_STEPS`)
is checked by tests.
"""

from __future__ import annotations

# The order of the steps is fixed (CLAUDE.md, "Role of each generative step"):
# each next step may depend on the artifacts of the previous ones. `tests_plan`,
# `tests_plan_from_design`, `generators_draft` and `test_script_draft` — test preparation: the
# design, the plan built from it mechanically, then the plan's code; `run_tests` — their local generation, a mechanical check: the tests from
# the script and the validator on them (CLAUDE.md, item 3); `scoring_table` — the
# statement's subtasks table, mechanically, once the number of tests of each group is known. `checker_draft` depends on nothing (unlike its neighbors in the
# order), but is kept next to them — logically it's also part of the problem's test infrastructure,
# not of the solutions (CLAUDE.md, item 5). `interactor_draft` — there too and for
# the same reason (CLAUDE.md, item 6). `constraints_from_spec` — right after
# `constraints_pick`, into whose `constraints.yaml` it copies the author's TL/ML and group
# scoring; `limits_from_constraints` — after it: derives `limits.yaml` from the TL/ML of that
# file; `validator_tests` — after it: the tests of the validator `constraints_pick` wrote, and their local run
# `run_validator_tests` (CLAUDE.md, item 2) — before the tests, which the validator checks.
# The solutions — in stages, after everything they are run with (tests, checker,
# interactor): each stage is checked by a local run (`run_*`) before the next one,
# which builds on its solutions (CLAUDE.md, item 4); `checker_tests` — after `run_ok`:
# the tests of the checker, and its local run `run_checker_tests` derives the tests of the
# examples from the outputs of the correct solutions (CLAUDE.md, item 5);
# `solutions_groups` — after all of
# them: it is given how each solution does on each test group and looks for solutions
# specific to particular groups. `tests_survivors` — last: tests
# for the wrong solutions the local runs report as uncaught; after it the pipeline
# runs `SURVIVOR_RECHECK_STEPS` again (CLAUDE.md, item 3).
STEP_ORDER: list[str] = [
    "statement_draft",
    "constraints_pick",
    "constraints_from_spec",
    "limits_from_constraints",
    "validator_tests",
    "run_validator_tests",
    "tests_plan",
    "tests_plan_from_design",
    "generators_draft",
    "test_script_draft",
    "run_tests",
    "scoring_table",
    "checker_draft",
    "interactor_draft",
    "solutions_main",
    "run_main",
    "solutions_ok",
    "run_ok",
    "checker_tests",
    "run_checker_tests",
    "solutions_slow",
    "run_slow",
    "solutions_wrong",
    "run_wrong",
    "solutions_groups",
    "run_groups",
    "tests_survivors",
]

# The solution stages -> the local run that checks the stage's solutions.
SOLUTION_STAGES: dict[str, str] = {
    "solutions_main": "run_main",
    "solutions_ok": "run_ok",
    "solutions_slow": "run_slow",
    "solutions_wrong": "run_wrong",
    "solutions_groups": "run_groups",
}
# The local generation of the tests: the tests from the script and the validator on them.
TESTS_GATE_STEP = "run_tests"
# The validator tests and their local run: the validator on them.
VALIDATOR_TESTS_STEP = "validator_tests"
VALIDATOR_TESTS_GATE_STEP = "run_validator_tests"
# The checker tests and their local run: the checker on them.
CHECKER_TESTS_STEP = "checker_tests"
CHECKER_TESTS_GATE_STEP = "run_checker_tests"
# The local runs: mechanical steps that stop the pipeline when the tests don't generate or
# the stage's solutions don't behave as their names say.
GATE_STEPS: frozenset[str] = frozenset(
    {
        TESTS_GATE_STEP,
        VALIDATOR_TESTS_GATE_STEP,
        CHECKER_TESTS_GATE_STEP,
        *SOLUTION_STAGES.values(),
    }
)

SURVIVORS_STEP = "tests_survivors"
# What `tests_survivors` changes and what checks it: the plan built from the extended design,
# its code and the local runs over the new tests (the rest of these steps are cache hits).
SURVIVOR_RECHECK_STEPS: list[str] = STEP_ORDER[
    STEP_ORDER.index("tests_plan_from_design") : STEP_ORDER.index("run_groups") + 1
]

# Steps by a separate command, outside `STEP_ORDER`: `llm generate` doesn't run them,
# but `llm status|apply|accept` see them. The tutorial is written last and at the explicit
# request of the author (`llm tutorial`, CLAUDE.md, "Role of each generative
# step", item 7): otherwise any edit of the statement or a solution in a full run
# would spend a call to the strong model.
ON_DEMAND_STEPS: list[str] = ["tutorial_draft"]

LLM_STEPS: list[str] = [*STEP_ORDER, *ON_DEMAND_STEPS]

# Steps from `STEP_ORDER` without a model call and without prompts: the result is derived
# mechanically from the files of the previous steps.
MECHANICAL_STEPS: frozenset[str] = frozenset(
    {
        "constraints_from_spec",
        "limits_from_constraints",
        "tests_plan_from_design",
        "scoring_table",
        *GATE_STEPS,
    }
)

# Steps whose files, if they exist while the step has never run, are kept as is
# (an entry accepting them is recorded): `limits.yaml` downloaded by `polygon pull`,
# solutions written by the author or by an earlier version of the orchestrator.
ADOPTED_STEPS: frozenset[str] = frozenset({"limits_from_constraints", *SOLUTION_STAGES})

# Steps whose prompts lie in a directory shared with other steps (`prompts/<dir>/`), not in
# `prompts/<step>/`; the user prompt tells the model which of them it is.
# `solutions_groups` has prompts of its own: its task isn't writing ordered solutions.
PROMPT_DIRS: dict[str, str] = {
    stage: "solutions" for stage in SOLUTION_STAGES if stage != "solutions_groups"
}


def prompt_dir_name(step_name: str) -> str:
    """The directory of the step's prompts inside `prompts/`."""
    return PROMPT_DIRS.get(step_name, step_name)


# The list is extended as steps are added — append new names (as
# a rule, at the end) and add an entry to `polygon.pipeline._POLYGON_STEPS`;
# nothing else needs changing if the new step is the same kind of `PolygonStep`,
# run via `steps.base.run_step`. `upload_attachments` (spec,
# `constraints.yaml`, draft) goes right after `create_problem`: the spec is the
# basis of the problem, and it must end up on Polygon even if one of the
# following steps fails. `upload_interactor` — after
# `set_constraints`: that one sets the problem's interactivity flag. `upload_checker_tests`
# — after `upload_checker`: the tests are of the checker it sets.
# `upload_test_script` — last: having saved the script, Polygon generates
# tests from it, and the step waits for the generation to end — everything else is already
# uploaded and committed by that time. `upload_test_groups` — after it: Polygon takes
# the tests' groups and points only for the tests that already exist.
# `upload_validator_tests` — after it: a validator test's group is taken only once the
# groups are enabled for the testset.
POLYGON_STEP_ORDER: list[str] = [
    "create_problem",
    "upload_attachments",
    "set_constraints",
    "upload_resources",
    "upload_validator",
    "upload_checker",
    "upload_checker_tests",
    "upload_interactor",
    "upload_statement",
    "upload_generators",
    "upload_solutions",
    "upload_test_script",
    "upload_test_groups",
    "upload_validator_tests",
]

# The lenses of the spec critic (`spec_critic.LENSES`), in their order: `choices` of
# `init --critic-lens` and `llm critic --lens`.
CRITIC_LENSES: list[str] = ["statement", "limits", "tests", "solutions"]
