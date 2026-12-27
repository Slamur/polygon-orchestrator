---
paths:
  - "orchestrator/web/**"
  - "orchestrator/problem_state.py"
  - "tests/test_web.py"
---

# Web UI

`orchestrator-ui` (`orchestrator/web/`) — the state of the problems in the browser, for the same
person on the same machine as the console. The goal is transparency: what state a problem and
its steps are in, why, and what the next run will do.

- **View only.** A page doesn't write into the problems (a problem in the old layout isn't
  moved, unlike by a console command — it is only named), doesn't call the model and
  doesn't go to the network.
- **One direction.** `web` imports the core, the core doesn't know about `web`; the state comes
  from the same functions the console prints (`problem_state.collect_llm_state`,
  `compute_polygon_step_statuses`), so the two can't disagree. What a page shows is computed in
  `views.py`, without HTML and HTTP; `app.py` — the routes; `templates/` — only markup.
- **This machine only.** The server listens on `127.0.0.1` and checks the `Host` header: without
  it a site open in the same browser could read the pages through DNS rebinding. A page loads
  nothing from other servers (`Content-Security-Policy`). A problem address from a URL is
  parsed by the console's own code (`parse_problem_address`); everything else is a 404.
- **Escaping.** Text of the problems and of the model is untrusted markup: Jinja's autoescaping
  stays on, `|safe` isn't used on it.
- **Slow parts load later.** Computing the state of a problem may take up to a second, so the
  list is shown at once and `static/load.js` fills the summaries, a few at a time.
- **Dependencies** — the extra `.[web]` (FastAPI, uvicorn; Jinja is there anyway), no Node and no
  frontend build. The console commands work without the extra; `.[dev]` includes it.
- The summary of a problem in the list: a spec error; an older cache (only `unknown` steps);
  `needs attention` — `failed`, `conflict`, `uncertain`, `unknown`, and `blocked` when none of
  the steps it depends on runs; otherwise what the next `llm generate` runs. `tutorial_draft` isn't a part of
  the next run.
- The problem page: what needs the author; the older cache — once, not per step; the forecast
  (an estimate, the page says so); the warnings of `llm status`; every step with its state
  (named as in the console, `views.STATE_LEGEND` explains them), the reason and what the next
  `llm generate` does with it; the polygon steps. A new step needs a title in
  `views.STEP_TITLES`.
- Reports (`reports.py`): `llm_reports/**/*.md` split into blocks by the small part of Markdown
  `llm_report.py` writes; anything else in them stays text, and a report never becomes HTML.
  Only a report listed from the problem's directory can be opened. If `llm_report.py` starts
  to write something new (a table, another kind of block), teach `parse_report` too.
- The step page: what changed in the step's input and context since its last run, as a diff
  (`StepStatus.changes` — `steps.base.input_changes`, the same comparison revision mode shows
  the model), and the steps that depend on it (`cascade.affected_steps`). An entry without the
  values (or of an older hashing scheme) — "unknown", not "nothing changed".
