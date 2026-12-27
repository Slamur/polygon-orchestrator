---
paths:
  - "orchestrator/steps/tests_plan.py"
  - "prompts/tests_plan/**"
  - "tests/test_step_tests_plan.py"
  - "orchestrator/steps/generators_draft.py"
  - "prompts/generators_draft/**"
  - "tests/test_step_generators_draft.py"
  - "orchestrator/steps/test_script_draft.py"
  - "orchestrator/steps/tests_check.py"
  - "tests/test_tests_check.py"
  - "orchestrator/steps/tests_survivors.py"
  - "prompts/tests_survivors/**"
  - "tests/test_step_tests_survivors.py"
  - "prompts/test_script_draft/**"
  - "tests/test_step_test_script_draft.py"
  - "templates/tests_plan_format.yaml"
  - "templates/tests_design_format.yaml"
  - "orchestrator/steps/tests_design.py"
  - "orchestrator/steps/tests_plan_from_design.py"
  - "tests/test_tests_design.py"
  - "orchestrator/step_order.py"
  - "docs/PROMPTS.md"
  - "tests/test_prompts_doc_sync.py"
---

# Role of each generative step, item 3: `tests_plan`, `tests_plan_from_design`, `generators_draft`, `test_script_draft`, `tests_survivors`

Common to all steps (revision mode, conflicts, cache, escalation,
suggestions beyond the spec) — in `.claude/rules/steps.md`, models — in
`.claude/rules/models.md`, `llm` commands — in `.claude/rules/llm-commands.md`.

3. **Test preparation** — the design, the plan built from it mechanically, then the generators
   and the script: the substantive part separate from
   the voluminous one, so that no model call does both at once.
   - **`tests_plan`** — input: the spec's `generation` section + the input format from
     `statement_draft` (`formal_input_sketch`, `indexing` —
     there is no separate `generation.input_shape` field in the spec, so as not to
     duplicate the input format description) + the fixed
     limits from step 2 without TL/ML + (if the `solutions` section is set in the spec)
     `solutions.algorithm_hint`. Context: `legend_sketch`, the examples' input.
     Output: the test design `authoring/tests_design.yaml` in the
     `templates/tests_design_format.yaml` format — generators (name, parameters with
     types, what they read and print, the algorithm) and ideas: for each spec item
     (`id: specific_test_ideas[i]`) or the model's own idea (`own[k]`) — command
     templates and the groups they go into (`all` or a list; one idea may take several
     entries on disjoint groups, e.g. when a group's `special_property` needs another
     generator). A value in a template is a number, a named value or a formula over the
     limits of `constraints.yaml` — `{n.max}`, `{n.min}`, `{n.lo}` (one more than the
     largest `n` of the groups the group depends on, transitively) and integer
     arithmetic over them. Why: picking every group's numbers and checking them against
     its limits made one plan call heavy; this part is mechanical (the next step).
     The design's section `survivors` — the tests for wrong solutions — is written by
     `tests_survivors` (below): a revision may fix its entries, but an entry whose solutions
     no entry of the response covers is put back from the current design, also with `--fresh`
     (`tests_design.restore_survivors`, a `restored` note). Why: the base tests don't catch
     these solutions, and `tests_survivors` isn't called again for the same survivors.
     Before writing, the design and the plan it gives are checked
     (`parse_tests_design`, `parse_tests_plan`): commands call only the generators,
     only with their parameters and with all of them (the generators
     read every parameter with `opt<T>`, testlib fails on a missing one; there is no
     `bool` type — a flag is an `int` 0/1: testlib's `opt<bool>` calls `has_opt` and then
     fails on the unread `-group=<N>` marker), formulas refer to known variables and compute for every
     group (`{n.lo}` of a group whose dependencies already take `n` up to its max — an
     error), groups exist (not `0`), entries of one idea take disjoint groups, every group
     gets tests, an `each_test` group (`points_policy`) gets a number of tests dividing its
     points — counting `survivors`; a group with a loop
     (`repeat`) isn't counted here, its count is checked once the script is expanded
     (`test_script_draft`, `run_tests`) — anything wrong — the response is a conflict. Why: every
     test of an `each_test` group is worth the same whole number of points, and fitting the
     count is what the model gets wrong — so the request lists the allowed numbers of tests
     of each such group (`tests_design.each_test_targets`) and the check says which
     numbers fit. The ideas are the
     base tests: the author's generators (`generator_ideas`, `status: confirmed`),
     the author's concrete tests (`specific_test_ideas`; a generator the author didn't
     describe — `status: proposed`) and, beyond what the author ordered, the model's own
     edge cases of the input (from the legend and `algorithm_hint`, `status:
     suggestion`) — see "Model suggestions beyond the spec" in `.claude/rules/steps.md`.
     Tests aimed at particular wrong solutions (`known_wrong_approaches`) aren't
     designed here: the solutions are run on the base tests first, and a test of its own
     is added only for a wrong solution the base tests don't catch (`tests_survivors`
     below). So `known_wrong_approaches` isn't part of the step's input — editing it
     doesn't invalidate the plan; what `survivors` cover isn't reconciled with the spec.
   - **`tests_plan_from_design`** (`orchestrator/steps/tests_plan_from_design.py`) — a
     mechanical step: the test plan `authoring/tests_plan.yaml` from the design
     (`tests_design.plan_from_design`) in the `templates/tests_plan_format.yaml` format. Input:
     the design by its values (without comments) + `constraints.yaml` without TL/ML + the
     number of the spec's `specific_test_ideas` (for the notes). So any edit of the design — by
     the author too — rebuilds the plan without the model; the author edits the design, not the
     plan (the previous version of a rewritten plan — in `.llm_backup/`). In the plan: the
     design's generators as they are; a block per entry and group, in the order of
     the groups, within a group — of the ideas (`covers` — the idea's id for the spec's
     items), then of `survivors` (`covers` — as in the entry); every formula — a named value of the plan (`n_max_g3`, `n_lo_g2`,
     `n_max_div_2`; a group's bound equal to the problem's one — the problem's name
     `n_max`), so the script keeps referring to values by name. The plan is self-contained:
     the next two steps don't see the spec. The commands don't carry `-group`, the
     script adds it. The orchestrator reports
     with `uncovered` notes the `specific_test_ideas` items not covered by any block, and
     generators without tests. A design that
     doesn't parse or doesn't fit the limits — an error of the step, the plan stays.
     Older problems: a plan without a design is kept as is (the step is skipped, `tests_plan`
     isn't rerun just to have a design); the blocks for wrong solutions of a plan made before
     the design had `survivors` are moved there on the step's first run
     (`tests_design.move_plan_survivors`, a `changed` note).
   - **`generators_draft`** — input: the plan's generators (each a separate
     input part: editing one plan entry — editing one generator in
     revision mode, editing the plan's tests doesn't touch the step) + the input format from
     `statement_draft` + `constraints.yaml` without TL/ML (the input guarantees
     the generator must respect). Context: the examples' input. Output: `generators/<name>.cpp` for
     each generator of the plan (based on `generators/*.cpp` from the spec's
     references); missing ones are requested again, about generators outside the plan and
     `opt<T>(...)` parameters differing from the plan — `plan_mismatch` notes.
     If a plan entry can't be implemented unambiguously — `uncertain`: the author fixes
     the plan.
   - **`test_script_draft`** — input: `constants`, `tests` and the signatures of the
     plan's generators (without algorithms — editing a generator's code doesn't invalidate
     the script) + `constraints.yaml` without TL/ML + `generation.script_style`.
     Output: a FreeMarker test-script `test_script` (`flat` — following the sample from the
     references; `groups` — by the `group`s of the plan's
     blocks, on the same structure if there is no sample: a list of groups, a macro per
     group, one `<#list>` over them). With test groups every script line carries
     `-group=<N>` (the test's group for the local checks and Polygon); generators don't
     read it, so `generators_draft` avoids `has_opt`/`opt` with a default (testlib then
     fails on an unread option). Before writing, the step expands the script with
     FreeMarker (as `local check`, with the dropped functions restored) and checks the
     markers (`check_script_groups`): a line without `-group=<N>` or of an unknown
     group, a group without lines, an `each_test` group whose number of lines doesn't
     divide its points — the response is a conflict. No `java` or the script
     doesn't expand — not checked here (`local check` reports it); invalid groups in
     `constraints.yaml` — not this step's error, not checked either.
   - **`run_tests`** (`orchestrator/steps/tests_check.py`) — a mechanical step after
     `test_script_draft`: `local check --full` without the statement checks — the tests
     from the script, the lines' groups, the validator on every test, tests identical in
     content (in one test group or in groups one of which depends on the other, directly
     or not; examples equal only to each other — no step's). Any error fails it and stops the pipeline before the solutions.
     Each error has a kind (`local_tests.TestIssue`) routed to the steps whose files may
     cause it (`tests_check.ROUTES`): the script doesn't expand, a bad line, the lines'
     groups — `test_script_draft`; a generator doesn't compile — `generators_draft`; a
     line calls a generator with no source — `generators_draft`, `test_script_draft`; a
     generator fails on a line, the validator rejects a test or tests come out identical
     — all three (the design's arguments, the generator's code, the script's command). The validator doesn't compile,
     invalid groups, no `java` — no step's, the author fixes them. The report
     (`.cache/run_tests.report.json`) keeps the errors, the hashes of each step's files
     at the run and, of a passed run, the number of tests of each group (`group_counts`,
     for `scoring_table` — `.claude/rules/step-roles/1-statement_draft.md`); while the run's result is a failure, a step's files are the same and
     nothing else the run reads (the validator, `problem_lib.h`, `constraints.yaml`, the
     examples) changed, the step reruns even with a valid cache (`forced_rerun_reason`) and
     revises its files with the errors routed to it and the author's comment from
     `llm_reports/run_tests.md` (`tests_run` in its prompt). Its revised files make the
     report outdated for it — and an error also routed to a later step goes no further:
     the later step gets the earlier one's changes as its usual input, and the next run
     of `run_tests` shows whether the error is gone (why: otherwise a step revises with an
     error the plan has already fixed, and its "not my files" answer stops the pipeline). With `llm generate --revise-attempts N` (1 by default) the
     steps revise and the run repeats in the same `llm generate`, up to N times.
   - **`tests_survivors`** — after the solution stages (`STEP_ORDER`, last): tests for the
     wrong solutions that the local runs `run_slow`/`run_wrong`/`run_groups` report as surviving — no
     test from the script gets their declared verdict, the examples don't count — and the
     wrong solutions that pass a test group their spec item (or `passes groups` comment) says they fail
     (`uncaught_groups`, `.claude/rules/local-checks.md`): survivors with those groups,
     even if another group catches them, whose tests go into those groups
     (`solutions_check.Gate.current_survivors`: only of a passed run whose input is still
     the same), and the time limit solutions that are caught, but only just (`borderline`,
     within 1.5 TL, `.claude/rules/local-checks.md`): the request marks them, they need a
     heavier test, not a new idea. No survivors — `skipped`. Input: the survivors (name,
     verdict, the uncaught groups, borderline or not, code), the
     input format, `algorithm_hint`, `constraints.yaml`
     without TL/ML. The main solution, the legend, the examples' input, the current design, the
     survivors' local times and the TL are the
     context of the call, not its input: the design this step itself extends doesn't make it
     `stale`, and the same survivors after it — a cache hit, the model isn't called for
     them again; some of them caught — the rest are a new input. Output: the same
     `authoring/tests_design.yaml` with new entries of `survivors` (`covers:
     solutions/<name>`, `status: proposed`) and new generators; the current design must stay as
     is (`tests_design.check_design_extends`, otherwise nothing is applied), an `each_test`
     group's number of tests stays a divisor of its points (checked when the plan is built:
     the request lists each such group's count and the larger numbers it may grow to, so
     a test for a survivor comes with variations up to the next one), and the current entries are
     written back exactly as they were (`keep_current_entries`), so that the kept
     generators stay cache hits of `generators_draft`. A survivor no test refers to, or
     an uncaught group of it that no test referring to it is in — an `uncovered` note; a solution the model can't catch (it may be correct) — an
     `uncertain` note, the author decides. The model finds the input from the code and
     doesn't trace the solutions by hand: when the code shows no input where the
     difference matters, it stops at `uncertain` instead of proving the solutions
     equivalent. Why: proving that a wrong solution whose mistake a later loop undoes is in
     fact correct once took the call minutes of hand simulation. After the step `llm generate` runs
     `SURVIVOR_RECHECK_STEPS` (`tests_plan_from_design` … `run_groups`) again; with
     `--survivor-rounds N` (1 by default, `0` — the step doesn't run) the step runs up
     to N times in one run, again even with the same survivors
     (`pipeline._survivor_rounds`).
     **A failed attempt on a borderline solution** is remembered
     (`orchestrator/steps/borderline_attempts.py`, `.cache/borderline_attempts.json`: per
     solution only the last attempt, not a log) with a fingerprint of its conditions: the
     solution's code and verdict, the TL, the input format, `algorithm_hint`,
     `intended_complexity`, the spec's `special_guarantees` and the limits (the variables'
     bounds, `special_property`) of the test groups where it must get TL — those it isn't said
     to pass (`[...]` of its spec item, its `passes groups` comment); without groups — the full
     ones. The main solution isn't part of it. Still borderline on the new tests in the same
     conditions — it isn't in the step's request again, the other survivors are; nobody else
     left — `skipped`. The conditions changed — the step runs again (`forced_rerun_reason`),
     even if its own input is the same (the TL isn't in it). `--force` and the further rounds
     of the same run try regardless. The attempt is judged only once its tests are in the
     test-script; one that added no tests has failed at once. The end of `llm generate` and
     `llm status` name such solutions: leave them, change the limits or rename them to
     `tl_ok`. Only for solutions that are just borderline: one that no test catches or that
     passes a group it should fail is an ordinary survivor. Why: the tests can't always
     separate a borderline solution, and only the author can decide what to do with it;
     every unrelated change of the step's input used to pay for the same failure again.
