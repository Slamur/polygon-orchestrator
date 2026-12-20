# Web UI — working hypothesis

Status: a hypothesis to return to, not a decision. Nothing here is implemented yet.
The stack section is an assumption to be discussed separately.

## Goal and stages

The end goal is a hosted site usable from outside. It is split in two stages:

1. **Local web UI** for this project: every user chooses whether to run the
   orchestrator from the console or from the browser. Same machine, same
   `problems/`, single user.
2. **Hosted site**: users and auth, server-side problem storage, per-user
   Polygon/LLM keys, a job queue, isolation of running generated C++, deploy.

This document is about stage 1.

## Where: this repository

Stage 1 lives here, not in a new repository:

- the UI is one more way to call the same code (`cli_commands.py`, `pipeline.py`,
  `polygon/`, `checks/`); in one repository a command and its UI change in one PR,
  with no version sync between two repositories while the orchestrator changes weekly;
- tests, CI, ruff, the pre-push hook and the confidentiality rules of `problems/`
  stay shared;
- the UI goes into its own package (e.g. `orchestrator/web/`) with a one-way
  dependency: web imports the core, the core knows nothing about web;
- web dependencies are an optional extra (`pip install .[web]`);
- it starts with a separate command (e.g. `orchestrator ui`) serving on
  `127.0.0.1`; `cli.py` imports web lazily (Tab completion must stay fast).

Stage 2 may become a separate application depending on the orchestrator as a
library — that works if stage 1 keeps the core separate from the UI.

## What the core already offers

- Structured results: `run_pipeline` -> `PipelineResult` / `StepOutcome`;
  `compute_step_statuses`, `accept_steps`; `run_polygon_pipeline` ->
  `PolygonPipelineResult`, `compute_polygon_step_statuses`; `run_solutions` ->
  a result with `.groups()`. `pipeline.py` prints nothing.
- Progress callbacks: push — `on_step_start`, `on_outcome`; pull — `on_part`;
  `generate_tests`, `run_solutions` — `progress`.
- Directories are parameters (`problems_dir`, `prompts_dir`, `templates_dir`).

## What would have to be separated if the UI imported the core directly

1. Logic inside the CLI's printing code:
   - `_print_pipeline_result` writes the `llm_reports/<step>.md` reports;
   - `cmd_polygon_push` computes "not pushed" and the commit line;
   - `local check` (`_check_statement`, `_check_scripts`, `_check_generated_tests`)
     prints as it goes and returns no result object;
   - the whole `init --draft` + critic flow (`_init_from_draft`, `_run_critic`)
     lives in the CLI.
2. `llm generate` progress goes only through `logger.info` — no callback.
3. Logging is global: the problem's log file handler is attached to the package
   logger, plus a module-level `_console_handler` — two jobs in one process would
   write into each other's logs.
4. No cancellation of a running call (`llm generate` takes minutes).
5. Minor: `PROMPTS_DIR`/`TEMPLATES_DIR` are relative to the current directory;
   a group run asks for confirmation with `input()` (`cli.py`).

## Proposed approach: hybrid

- **Reads — direct core calls**: `llm status`, `polygon status`, the spec,
  `llm_reports/*.md`, the problem's files, the problem tree (`problem_paths`).
  These already return data.
- **Actions — the CLI as a subprocess**: `llm generate`, `polygon push|pull`,
  `local run|check`, `init`. The UI runs `orchestrator <problem> ...`, streams its
  output to the browser line by line, and re-reads statuses/reports when it exits.

Why:

- points 1–4 above go away: the CLI writes its reports itself, each job has its own
  process (isolated logs), cancelling is killing the process;
- console and browser run exactly the same code — their behavior can't drift apart;
- stage 2 needs workers that run jobs outside the web server anyway.

What it needs from the core:

- `--yes` for groups instead of `input()` (if groups are in the first version);
- running the subprocess with `cwd` = the repository root and `--base-dir`;
- later, if needed, `--json` on particular commands — when re-reading statuses is
  not enough to show an action's result.

Points 1–3 can be done gradually, when the UI hits the limits of text output.

Product requirement: buttons that call the model (`llm generate`, `llm tutorial`,
`llm critic`, `init --draft`) spend money or subscription limits — they need an
explicit confirmation in the UI.

## Stack (assumption, to be discussed)

- FastAPI (or another small Python server) with server-side templates (Jinja) and
  HTMX — no Node and no frontend build, so CI and installation stay as they are;
- streaming output — Server-Sent Events (or WebSocket);
- one job at a time per problem at first.

Alternative to weigh: a separate JS frontend (React etc.) — richer UI, but a Node
toolchain in CI and installation.

## Possible first slice

A problem list, a problem page with `llm status` / `polygon status`, and one
`local run` button with streamed output.
