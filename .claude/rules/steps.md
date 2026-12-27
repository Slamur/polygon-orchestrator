---
paths:
  - "orchestrator/steps/base.py"
  - "orchestrator/steps/__init__.py"
  - "orchestrator/pipeline.py"
  - "orchestrator/cache.py"
  - "orchestrator/step_order.py"
  - "orchestrator/step_inputs.py"
  - "orchestrator/steps/gates.py"
  - "orchestrator/llm_report.py"
  - "prompts/revise.md.j2"
  - "prompts/missing_artifacts.md.j2"
  - "prompts/check_failed.md.j2"
  - "docs/PROMPTS.md"
  - "tests/test_steps_base.py"
  - "tests/test_step_revision.py"
  - "tests/test_pipeline.py"
  - "tests/test_cache.py"
  - "tests/test_step_inputs.py"
  - "tests/test_llm_report.py"
  - "tests/test_prompts_doc_sync.py"
---

# Generative steps: revision, conflicts, cache, escalation

The `llm generate|tutorial|critic|status|apply|accept` commands — in `.claude/rules/llm-commands.md`.
The role of each generative step — in `.claude/rules/step-roles/`, one file per
item (`<N>-<step>.md`). Model routing by step — in
`.claude/rules/models.md`.

## Common to all steps

Each step takes the spec and the results of previous steps and gives
artifact(s) + an uncertainty report. Steps are idempotent: a rerun
with the same input must be safe (it overwrites `problems/<problem path>/...`, doesn't
accumulate state) — but by default a rerun with **the same**
input must not even reach the model call, see "Caching by spec
hash" below.

**Input and context.** What the model sees in a step is split in two:

- **input** (`input` in the table below) — what changes the step's decision: it is hashed, and
  a change reruns the step;
- **context** (`context` in the table, the current files, the report of a failed local
  run) — the model sees it, but a change of it doesn't rerun the step.

Where a result has a mechanical check (a local run), the rerun is caused by the failing run,
not by a hash change. Why: a step used to be a pure function of everything the model sees,
so rephrasing the legend or editing a comment in the main solution reran most of the
pipeline. What is context:

- `legend_sketch` and `sample_examples` — for every step except `statement_draft`, which
  writes text and example files from them, and
  `tutorial_draft` (the examples; it runs only on request). The formats
  (`formal_input_sketch`, `indexing`, `formal_output_sketch`, `interaction_sketch`) are
  input: the code is written to them. The local runs read the examples themselves, so a new
  example is still checked;
- the code of the main solution — for `solutions_slow`, `solutions_wrong`,
  `solutions_groups` and `tests_survivors` (input only of `solutions_ok`, which translates
  it); the code of the other `ok` solutions — for `solutions_slow`, `solutions_wrong`;
- how every solution did on each test group — for `solutions_groups`;
- the values the orchestrator itself copies from the spec into `constraints.yaml` — TL/ML and
  the groups' points, `dependencies` and policies (of a problem linked to Polygon — keeps
  from its files) — for `constraints_pick`
  (`.claude/rules/step-roles/2-constraints_pick.md`);
- `validator.cpp` and `constraints.yaml` outside the `validator` section and the group
  names — for `validator_tests`; `checker.cpp` — for `checker_tests`.

Which part is what is set in one table — `STEP_INPUTS` in `orchestrator/step_inputs.py`; a
step's module only assembles the values of what it sees (`_seen_inputs`), and a part missing
from the table is an error. The hash, the context, the "before → after" of revisions, the
artifacts read from the previous steps, the files a local run reads and the forecast of `llm
status` are built from it. The table below is generated from it (`python -m
orchestrator.step_inputs`, a test compares them): the names are the parts of the cache entry,
`*` — any rest of the name; `constraints.yaml` — by its values, without TL/ML, except for the
local runs.

<!-- step-inputs: begin -->
| Step | Input | Context |
|---|---|---|
| `statement_draft` | `spec: legend_sketch`; `spec: formal_input_sketch`; `spec: formal_output_sketch`; `spec: interaction_sketch`; `spec: indexing`; `spec: sample_examples`; `spec: known_ambiguities`; `spec: preserve_legend_verbatim`; `spec: language` (if it isn't the default one); `spec: test_groups`; `spec: variables` | — |
| `constraints_pick` | spec: constraints — `intended_complexity`, `complexity_reasoning`, `variables`, `special_guarantees`, `test_groups_needed`, `test_groups_hint`, `uncertain_points`; spec: statement — `formal_input_sketch`, `indexing` | spec: constraints — `time_limit_seconds`, `memory_limit_mb`, `test_groups_scoring`; spec: statement — `sample_examples` |
| `constraints_from_spec` | spec: limits — `time_limit_seconds`, `memory_limit_mb`; `spec: groups.*` (dependencies, points and policies by group) | — |
| `limits_from_constraints` | `constraints.yaml: limits` | — |
| `validator_tests` | spec: statement — `formal_input_sketch`, `indexing`; `constraints.yaml: validator`; `constraints.yaml: group names` | spec: statement — `sample_examples`; `validator.cpp`; `constraints.yaml` |
| `run_validator_tests` | `validator.cpp`; `validator_tests.yaml`; `authoring/constraints.yaml`; `resources/*` | — |
| `tests_plan` | spec: generation — `generator_ideas`, `specific_test_ideas`, `script_style`; spec: solutions — `algorithm_hint`; spec: statement — `formal_input_sketch`, `indexing`; `constraints.yaml` (with the groups' dependencies, points, feedback_policy, points_policy) | spec: statement — `legend_sketch`, `sample_examples` |
| `tests_plan_from_design` | `tests_design.yaml`; `constraints.yaml` (with the groups' dependencies, points, feedback_policy, points_policy); `spec: specific_test_ideas` (their number) | — |
| `generators_draft` | spec: statement — `formal_input_sketch`, `indexing`; `constraints.yaml`; `tests_plan.yaml: *` (each generator by itself) | spec: statement — `sample_examples` |
| `test_script_draft` | spec: generation — `script_style`; `constraints.yaml` (with the groups' dependencies, points, feedback_policy, points_policy); `tests_plan.yaml: constants`; `tests_plan.yaml: tests`; `tests_plan.yaml: generators` (their signatures) | — |
| `run_tests` | `generators/*`; `test_script`; `validator.cpp`; `authoring/constraints.yaml` (with the groups' dependencies, points, feedback_policy, points_policy); `resources/*`; `statement/examples/*` | — |
| `scoring_table` | `spec: language`; `constraints.yaml: test_groups` (with the groups' dependencies, points, feedback_policy, points_policy); `authoring/scoring.yaml`; `run_tests: tests per group` | — |
| `checker_draft` | `spec` (`checker.custom_comparison_notes`) | — |
| `interactor_draft` | spec: interactor — `behavior_notes`; spec: statement — `formal_input_sketch`, `indexing`, `interaction_sketch` | spec: statement — `sample_examples` |
| `solutions_main` | spec: solutions — `language`, `algorithm_hint`; spec: constraints — `intended_complexity`; spec: statement — `formal_input_sketch`, `indexing`, `formal_output_sketch`, `interaction_sketch`; `constraints.yaml` | spec: statement — `legend_sketch`, `sample_examples` |
| `run_main`, `run_ok`, `run_slow`, `run_wrong`, `run_groups` | `spec: checker.*`; `spec: interactive`; `spec: sample_outputs`; `spec: known_wrong_approaches`; `spec: report_format` (the version of the run's report); `solutions/*`; `validator.cpp`; `checker.cpp`; `interactor.cpp`; `limits.yaml`; `test_script`; `authoring/constraints.yaml` (with the groups' dependencies); `resources/*`; `generators/*`; `statement/examples/*` | — |
| `solutions_ok` | spec: solutions — `languages`, `main_language`, `alternative_approaches`, `algorithm_hint`; `solutions/*` (the main solution); spec: constraints — `intended_complexity`; spec: statement — `formal_input_sketch`, `indexing`, `formal_output_sketch`, `interaction_sketch`; `constraints.yaml` | spec: statement — `legend_sketch`, `sample_examples` |
| `checker_tests` | `spec: custom_comparison_notes`; spec: statement — `formal_input_sketch`, `indexing`, `formal_output_sketch`, `interaction_sketch`; `constraints.yaml` | spec: statement — `legend_sketch`, `sample_examples`; `checker.cpp` |
| `run_checker_tests` | `spec: checker.*`; `spec: sample_outputs`; `checker.cpp`; `validator.cpp`; `limits.yaml`; `checker_tests.yaml`; `authoring/constraints.yaml`; `resources/*`; `statement/examples/*`; `solutions/*` | — |
| `solutions_slow`, `solutions_wrong` | spec: solutions — `languages`, `wanted_verdicts`, `known_wrong_approaches`, `algorithm_hint`; spec: constraints — `intended_complexity`; spec: statement — `formal_input_sketch`, `indexing`, `formal_output_sketch`, `interaction_sketch`; `constraints.yaml` | spec: statement — `legend_sketch`, `sample_examples`; `solutions/*` (the correct solutions) |
| `solutions_groups` | spec: solutions — `languages`, `main_language`, `algorithm_hint`; spec: constraints — `intended_complexity`; spec: statement — `formal_input_sketch`, `indexing`, `formal_output_sketch`, `interaction_sketch`; `constraints.yaml` | spec: statement — `legend_sketch`, `sample_examples`; `solutions/*` (the main solution); `group results` (how each solution did on each group) |
| `tests_survivors` | `survivors` (the uncaught solutions with their verdicts); `solutions/*` (the code of the uncaught solutions); spec: statement — `formal_input_sketch`, `indexing`; spec: solutions — `algorithm_hint`; `constraints.yaml` (with the groups' dependencies, points, feedback_policy, points_policy) | spec: statement — `legend_sketch`, `sample_examples`; `main solution: *` |
| `tutorial_draft` | `spec: sample_examples`; `spec: language` (if it isn't the default one); `authoring/draft-tutorial.md`; `statement/*`; `solutions/*` (those named with `--ref`) | — |
<!-- step-inputs: end -->

What this doesn't catch by itself: a real change of the plot doesn't revise the solutions
(a change of the problem's essence goes through `algorithm_hint` or the formats, which are
input), and a check added to the validator or the checker by hand without the spec gets no
test (the local runs still catch a mismatch) — `llm generate --force --step ...`. The cache
entry stores the context by parts too (`context_parts`, `context_values`): `llm status`
names a changed context of a step that is a cache hit, and a revision shows it to the model
"before → after" like the input.

**Revision mode.** If the step's files already exist on disk, rerunning the step
(the input changed or `--force`) by default doesn't write them from scratch: the model
gets the current files (possibly with the author's manual edits) and what
changed in the step's input since the last run ("before → after" by parts of the
input — their values are stored in the step cache, `input_values`), and revises
them — the shared block `prompts/revise.md.j2` (`StepRevision` in
`orchestrator/steps/base.py`, the current files — the step module's `current_artifacts`).
Each current file in the response is in exactly one of `artifacts`
(changed), `unchanged`, `removed`, `renamed` (checked before writing to
disk, see "Conflicts" below). Files the model proposes to delete aren't deleted but
renamed to `<name>.removed` — the author looks and deletes them themselves; such
files are seen by neither the steps, nor the Polygon steps, nor references (`is_removed_mark` in
`orchestrator/problem_paths.py`). On Polygon, `.removed` files and the old
names of renamed files aren't deleted — the author does that by hand.
Renames (e.g. a change of a solution's verdict) are applied immediately.
Previous versions of overwritten and renamed files — in the problem directory's
`.llm_backup/<time>/` (in any mode: `problems/` is outside
git). `llm generate --fresh` — generation from scratch, without the current files.

**Conflicts.** The model's response is applied like a `git merge`
(`_plan_response` in `orchestrator/steps/base.py`): what can be applied
is applied, the rest is a conflict. A current file the response is silent about
stays as is; an unknown name in `unchanged`/`removed`/`renamed` is
ignored (both situations — a note in the step's output). A conflict is
an invalid file name, a current file in several places of the response at once,
a rename to an occupied or duplicate name: the problem file stays as it
was, the model's version is set aside in `.llm_conflicts/<step>-<time>/` (at
its own path in the problem directory) with a `CONFLICTS.md` report — what wasn't
applied and why. The files of `generators_draft`, `test_script_draft` and
the solution stages are independent and are applied one by one (`partial_apply`);
`statement_draft`, `constraints_pick` (`constraints.yaml` and `validator.cpp`
— 1-to-1), `tests_plan` and `checker_draft` on any conflict aren't applied at all — just like a response
that didn't pass the step's file-set check (`validate_artifacts`). A step with
a conflict stops the pipeline; until the author resolves the conflicts
(deletes their directory) and runs `llm accept`, `llm generate` doesn't call the model for
this step (`--force` — calls it again), `llm status`
shows `conflict`. An incomplete response — missing some of the files the step
must return (`MissingArtifactsError`) — the model completes once with a
separate call (`prompts/missing_artifacts.md.j2`: it is shown the
files already returned, only the missing ones are taken; this block isn't part of the
step's prompt hash); if files are still missing after it — a conflict, as
above. A response that fails the step's check (`validate_artifacts`, including files still
missing) is requested again up to `base.CHECK_REVISIONS` times per call
(`prompts/check_failed.md.j2`: the check's message and the rejected files; the model
answers the task again in full; not part of the prompt hash either; a `retried` note per
re-request); the pipeline sets the number from `llm generate --revise-attempts N` (1 by
default), outside it — 0. After the last attempt — a conflict, as above. A response not
applied in full also remains available for `llm apply`.

## Caching by spec hash

Each call to the generative model costs money and time, and specs will
be edited iteratively (draft → edits → rerun). So
a step must not call the model again if nothing that
affects it has changed since the last successful run.

What goes into the hash for a step (computed in `orchestrator/cache.py`,
used in `orchestrator/pipeline.py` before calling
`model_router`):

- the step's input by the table above ("Input and context"): the spec fields, the files of the
  previous steps or their parts, the results of the local runs. Why some of it is there: an
  edit of the input format must invalidate the validator and the test plan, even if their own
  spec sections didn't change; `known_wrong_approaches` isn't input of `tests_plan` — the base
  plan doesn't design tests for wrong approaches. The input/output part of `statement_draft`
  is assembled by `statement_io_section` in `orchestrator/steps/base.py`;
- `constraints.yaml` goes into the hashes by its values, not as text
  (`base.canonical_constraints`): no comments, sorted keys, one formatting — a revision of
  `constraints_pick` that changes no value reruns nothing. The model still gets the file as
  text, with the comments. The local runs hash the contents of the files they read, and
  `constraints.yaml` — in the same canonical form, but with TL/ML
  (`base.input_file_hashes`). Of the test groups every step hashes the name and the limits
  (`test_groups.GROUP_LIMIT_FIELDS`); the points and policies (`GROUP_SCORING_FIELDS`) — only
  `tests_plan`, `tests_plan_from_design`, `test_script_draft`, `tests_survivors`,
  `scoring_table` and `run_tests` (the
  number of tests of an `each_test` group must divide its points), the `dependencies`
  (`GROUP_DEPENDENCY_FIELDS`) — these steps and the local runs of the solutions (a group is
  judged after the groups it depends on). The model still sees all of them in the file. A
  test checks that every field of a group is in one of these lists;
- the hash of the contents of this step's prompt templates (`prompts/<step>/system.md` +
  `user.md.j2`) and of the documents attached to it (`templates/` and
  the spec's reference files) — if a prompt or a sample was edited, the cache must
  be invalidated, even if the spec didn't change;
- the model name/version from `model_router.py` for this step (a model change also
  invalidates the cache).

The logic in `pipeline.py` before each step:

1. Compute `input_hash` by the rules above.
2. Read `problems/<problem path>/.cache/<step>.json`, if it exists.
3. If `input_hash` matches the stored one **and** the expected artifact files
   are in place **and** the stored `status` wasn't `uncertain`
   (caching a "failure due to missing data" is pointless — it must
   surface on every run until the spec is fixed) — the step is skipped,
   "cache hit" goes to the log, `problems/` isn't touched.
4. Otherwise — a normal model call, and on a successful result the cache file
   is overwritten with the new `input_hash`/`prompt_hash`/`model`/`status`/
   `timestamp`.

Besides the overall `input_hash`/`prompt_hash`, the cache stores hashes by parts
(`input_parts`: fields of the spec section and upstream artifacts; `prompt_parts`:
prompt templates and each attached document) — they don't change the cache-hit
decision, they only explain in `llm status`/`llm generate` what changed.
`orchestrator <problem> llm accept` records the current hashes without calling the model (see
`.claude/rules/llm-commands.md`).

The cache also stores the values of the input parts themselves (`input_values`) — from them
the next run in revision mode shows the model "before → after".
The step's current files aren't part of the hash: they are context, not input —
a manual edit of a file doesn't make the step `stale`.

**The hashing scheme version.** `cache.CACHE_HASH_VERSION` is written into every cache
entry (`hash_version`; an entry without the field is version 0). Input hashes of different
versions aren't comparable, so any change of the code that alters the input hash of a step
with an unchanged problem bumps the version — otherwise every problem would look `stale`
after an upgrade, and the next `llm generate` would pay for the whole pipeline.
`tests/test_cache_hash_version.py` pins the hashes of a synthetic problem and fails when
they change without a bump. On an entry of another version (`pipeline._freshness_unknown`):

- `llm generate`/`llm tutorial` stop before the first step without calling the model, for
  the steps they are about to run (with `--step` — only that one), and again at a step whose
  entry becomes relevant only during the run (`tests_survivors` is skipped until the local
  runs find survivors); `--force`/`--fresh` don't look at the cache and don't stop;
- `llm status` shows `unknown`, not `stale`; `llm accept` writes the current hashes and version;
- entries that aren't a valid cache with any hashes (`uncertain`, conflicts, no artifact on
  disk, a failed local run to revise with) don't stop the run: these steps behave as usual.
  Neither do the local runs — they just run again, without the model;
- a revision doesn't show "before → after" (the old parts are of another scheme), and a saved
  response of another version isn't applied unless its hashes match.

`--force`/`--fresh` in the CLI bypass this mechanism completely for an explicit
forced regeneration (`--force` — by revising the current files,
`--fresh` — from scratch).

## Escalation rule on uncertainty

This rule applies to the prompts of all steps (see `prompts/*/system.md`):

- If the answer lacks data explicitly set by the author in the spec (first
  of all — the asymptotics, the precision of a real-valued answer, behavior in
  edge cases not described in `special_guarantees`) — the model
  must **not make it up**, but return a structured response with the field
  `uncertain: true` and a concrete indication of which spec field exactly is
  missing.
- If the data is sufficient but the decision is ambiguous (e.g. the author didn't
  give a variable's upper bound, `max: null`) — the model may propose
  an option, but must explicitly mark it as `status: proposed` (not
  `status: confirmed`), and state what the assumption is based on.
- References to sources beyond the attached `rules/*.md` (e.g.
  to testlib documentation) are allowed, but must be explicit URLs, not
  a retelling "from memory".
- The orchestrator (Python code) must distinguish these two cases mechanically:
  a response with `uncertain: true` stops the pipeline for this problem_id and
  requires a spec edit; a response with `status: proposed` fields — doesn't stop the
  pipeline, but marks the corresponding files/fields in `problems/` as
  requiring manual review by the author (e.g. with a `# PROPOSED,
  REVIEW ME` suffix in the generated file or a separate field in
  `constraints.yaml`).

### Model suggestions beyond the spec

"Don't make it up" refers to what the author sets, not to the model's own
ideas. The author's decisions — the asymptotics by which the limits are chosen,
the reference solution's algorithm, the ordered solutions and tests —
the model implements as given and doesn't substitute its own. But if it sees something
that isn't in the spec, the author wants to know about it, so beyond what was ordered
the model may propose its own — with `kind: suggestion` in `notes` (and no lower than
`status: proposed` for the response, if files were added):

- the solution stages — another correct solution (`solutions_ok`; better asymptotics than
  `intended_complexity` — with a remark on whether to reconsider the limits;
  noticeably simpler) and likely contestant mistakes that aren't in
  `known_wrong_approaches` — as separate files; `solutions_groups` asks about each test
  group with limits of its own explicitly — a solution specific to it, or why none
  (`.claude/rules/step-roles/4-solutions.md`);
- `tests_plan` — edge cases of the input not covered by
  those ordered by the author — as separate generators and plan blocks with
  `status: suggestion` (`generators_draft` and `test_script_draft` carry
  them into code with a `SUGGESTION: ...` comment, they don't add their own);
- `constraints_pick` — only as notes, without changing `constraints.yaml`:
  inconsistencies in `complexity_reasoning`, limits under which a slow solution
  passes, useful groups.

Files with the model's ideas start with a `SUGGESTION: ...` comment — the author
sees them both in the problem directory and on Polygon. `statement_draft`,
`checker_draft` and `interactor_draft` don't propose their own: the statement,
the comparison rule and the interactor's behavior are set only by the author. `tutorial_draft`
proposes its own only as notes, it doesn't write it into the tutorial: its content is set by the draft.

The spec from a draft (`init --draft`) is where the author only formulates
their decisions, so there the model fills them in too (the asymptotics, the solution
idea, the comparison rule in the checker), but marks each such value
right in the spec (`# PROPOSED, REVIEW ME: ...`, `# SUGGESTION: ...`): after
the author's review they become their decisions for all steps. The essence of the problem
(objects, rules, question) and the legend's plot — only from the draft.
