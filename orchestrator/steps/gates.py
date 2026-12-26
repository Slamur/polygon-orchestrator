"""The local runs (`step_order.GATE_STEPS`): what their steps have in common.

A local run is a mechanical step: it runs the files the previous steps wrote and, if they
don't behave as they should, stops the pipeline with a report. `LocalRun` is the interface of
the step modules (`pipeline._STEP_MODULES`) over three things each run says itself:

- what it reads — `step_inputs.STEP_INPUTS` (`load_inputs`, `hash_inputs`), so an unchanged
  input doesn't run it again: a run that failed fails again at once;
- `run` — the run itself;
- `route` — the steps whose files may cause a failure. While nothing the run read has
  changed, such a step reruns even with a valid cache (`forced_rerun_reason`) and revises its
  files with the failures and the author's comment from the run's report (`failed_report`). A
  failure no step may cause is an error of the problem: the author fixes it.
"""

from __future__ import annotations

import datetime
import json
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from orchestrator.cache import (
    CacheEntry,
    compute_input_values,
    input_parts_from_values,
    load_cache_entry,
    save_cache_entry,
)
from orchestrator.cache import compute_input_hash as _cache_compute_input_hash
from orchestrator.llm_report import COMMENT_MARKER, report_path
from orchestrator.model_contracts import ModelResponse
from orchestrator.spec import ProblemSpec
from orchestrator.step_inputs import INPUT, constraints_group_fields, run_files, select_inputs
from orchestrator.steps.base import (
    PROBLEMS_DIR,
    PROMPTS_DIR,
    STATUS_CONFIRMED,
    TEMPLATES_DIR,
    StepResult,
    StepRevision,
    input_file_hashes,
)

# The cache entry's status of a run that failed.
STATUS_FAILED = "failed"


class GateFailedError(Exception):
    """The local run failed: `detail` — for the console, `notes` — for the report,
    `rerun_hint` — the end of `detail` advising to run `llm generate` again, left out when
    the same run revises with the report (`pipeline.run_pipeline`, `revise_attempts`)."""

    def __init__(self, detail: str, notes: list[dict[str, Any]], rerun_hint: str = ""):
        super().__init__(detail + rerun_hint)
        self.detail = detail
        self.notes = notes
        self.rerun_hint = rerun_hint


@dataclass
class RunOutcome:
    """What a run found: `report` — for `.cache/<run>.report.json` (its failures — under the
    run's `FAILURES_KEY`), `failure` — the detail of `GateFailedError`, `None` — the run
    passed; `passed` — the text of the note of a passed run."""

    report: dict[str, Any]
    notes: list[dict[str, Any]] = field(default_factory=list)
    failure: str | None = None
    rerun_hint: str = ""
    passed: str = ""


class LocalRun(ABC):
    STEP_NAME: str
    # The steps that may revise with the run's report, in the order of `STEP_ORDER`.
    revises: tuple[str, ...]
    # The report's key with the failures.
    FAILURES_KEY: ClassVar[str] = "failures"
    # The `field` of the note of a passed run.
    PASSED_FIELD: ClassVar[str] = "run"
    # Instead of the model class and the prompt hash in the cache entry.
    MODEL: ClassVar[str] = "none"
    PROMPT_HASH: ClassVar[str] = "none"

    # --- what each run says itself ------------------------------------------------

    @abstractmethod
    def run(self, problem_dir: Path, inputs: dict[str, Any]) -> RunOutcome:
        """Runs the problem's files; `inputs` — `load_inputs`."""

    def route(self, failure: dict[str, Any], problem_dir: Path) -> tuple[str, ...]:
        """The steps whose files may cause the failure, of `revises`; empty — none."""
        return self.revises

    @abstractmethod
    def failed_on(self, report: dict[str, Any]) -> str:
        """The run and what it failed on, for `revision_reason`; `report` — `failed_report`."""

    def spec_inputs(self, spec: ProblemSpec) -> dict[str, Any]:
        """What the run takes from the spec."""
        return {}

    def skip_detail(self, spec: ProblemSpec, **_: Any) -> str | None:
        return None

    # --- the input ----------------------------------------------------------------

    @property
    def INPUTS_KEY(self) -> str:  # noqa: N802 — the same interface as the step modules
        return f"{self.STEP_NAME}: inputs"

    def input_files(self, problem_dir: Path) -> list[Path]:
        """The files the run reads (`step_inputs.run_files`); some may not exist. A run that
        takes only some files of a directory filters them here."""
        paths: list[Path] = []
        for name in run_files(self.STEP_NAME):
            if not name.endswith("/*"):
                paths.append(problem_dir / name)
                continue
            directory = problem_dir / name.removesuffix("/*")
            if directory.is_dir():
                paths += sorted(p for p in directory.rglob("*") if p.is_file())
        return paths

    def file_hashes(self, problem_dir: Path, paths: list[Path]) -> dict[str, str]:
        return input_file_hashes(
            problem_dir, paths, group_fields=constraints_group_fields(self.STEP_NAME)
        )

    def load_inputs(
        self, problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
    ) -> dict[str, Any]:
        """The hashes of the files the run reads."""
        problem_dir = Path(problems_dir) / problem_id
        return {"files": self.file_hashes(problem_dir, self.input_files(problem_dir))}

    def hash_inputs(
        self,
        problem_id: str,
        spec: ProblemSpec,
        upstream_artifacts: dict[str, Any] | None = None,
    ) -> tuple[Any, dict[str, Any] | None]:
        files = self._inputs(problem_id, upstream_artifacts)["files"]
        return select_inputs(
            self.STEP_NAME,
            INPUT,
            self.spec_inputs(spec),
            {f"file: {name}": digest for name, digest in files.items()},
        )

    def compute_input_hash(
        self,
        problem_id: str,
        spec: ProblemSpec,
        upstream_artifacts: dict[str, Any] | None = None,
    ) -> str:
        return _cache_compute_input_hash(
            self.STEP_NAME, *self.hash_inputs(problem_id, spec, upstream_artifacts)
        )

    def _inputs(self, problem_id: str, upstream_artifacts: dict[str, Any] | None) -> dict:
        if not upstream_artifacts or self.INPUTS_KEY not in upstream_artifacts:
            raise ValueError(
                f"Step '{self.STEP_NAME}' for '{problem_id}': its input files aren't loaded"
            )
        return upstream_artifacts[self.INPUTS_KEY]

    # --- the rest of the interface of a step module ---------------------------------

    def extra_context_documents(
        self, spec: ProblemSpec, *, templates_dir: Path = TEMPLATES_DIR
    ) -> None:
        return None

    def primary_artifact_path(
        self, problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
    ) -> Path:
        return report_path(Path(problems_dir) / problem_id, self.STEP_NAME)

    def current_artifacts(
        self, problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
    ) -> dict[str, Path]:
        return {}

    def artifact_present(
        self, problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
    ) -> bool:
        # The run has no artifact: an unchanged input is enough to reuse its result.
        return True

    def run_step(
        self,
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
        """The run and its record (the cache entry and `.cache/<run>.report.json`).
        `GateFailedError` — the run failed; `revision`/`saved_response` aren't used."""
        inputs = self._inputs(problem_id, upstream_artifacts)
        outcome = self.run(Path(problems_dir) / problem_id, inputs)
        failed = outcome.failure is not None
        save_run_report(problem_id, self.STEP_NAME, outcome.report, problems_dir=problems_dir)

        section, upstream = self.hash_inputs(problem_id, spec, upstream_artifacts)
        input_values = compute_input_values(section, upstream)
        save_cache_entry(
            problem_id,
            self.STEP_NAME,
            CacheEntry(
                input_hash=self.compute_input_hash(problem_id, spec, upstream_artifacts),
                prompt_hash=self.PROMPT_HASH,
                model=self.MODEL,
                status=STATUS_FAILED if failed else STATUS_CONFIRMED,
                timestamp=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                input_parts=input_parts_from_values(input_values),
                prompt_parts={},
                input_values=input_values,
            ),
            problems_dir=problems_dir,
        )

        if outcome.failure is not None:
            raise GateFailedError(outcome.failure, outcome.notes, outcome.rerun_hint)
        passed = {"field": self.PASSED_FIELD, "kind": "passed", "explanation": outcome.passed}
        return StepResult(
            step_name=self.STEP_NAME,
            problem_id=problem_id,
            status=STATUS_CONFIRMED,
            notes=[passed, *outcome.notes],
        )

    # --- the last run ---------------------------------------------------------------

    def is_current(
        self, problem_id: str, spec: ProblemSpec, input_hash: str, *, problems_dir: Path
    ) -> bool:
        """Whether nothing the run read has changed since the run with this input hash."""
        upstream = {self.INPUTS_KEY: self.load_inputs(problem_id, spec, problems_dir=problems_dir)}
        return self.compute_input_hash(problem_id, spec, upstream) == input_hash

    def current_failures(
        self,
        problem_id: str,
        spec: ProblemSpec,
        step_name: str,
        entry: CacheEntry,
        report: dict[str, Any],
        *,
        problems_dir: Path,
    ) -> list[dict[str, Any]]:
        """The failures of the failed run (`entry`, `report`) that `step_name` revises with."""
        if not self.is_current(problem_id, spec, entry.input_hash, problems_dir=problems_dir):
            return []
        problem_dir = Path(problems_dir) / problem_id
        return [
            failure
            for failure in report.get(self.FAILURES_KEY) or []
            if step_name in self.route(failure, problem_dir)
        ]

    def failed_report(
        self,
        problem_id: str,
        spec: ProblemSpec,
        step_name: str,
        *,
        problems_dir: Path = PROBLEMS_DIR,
    ) -> dict[str, Any] | None:
        """The last run's failures routed to `step_name` and the author's comment — if the run
        failed on them and its input is still the same; otherwise `None`."""
        entry = load_cache_entry(problem_id, self.STEP_NAME, problems_dir=problems_dir)
        if entry is None or entry.status != STATUS_FAILED:
            return None
        report = load_run_report(problem_id, self.STEP_NAME, problems_dir=problems_dir) or {}
        failures = self.current_failures(
            problem_id, spec, step_name, entry, report, problems_dir=problems_dir
        )
        if not failures:
            return None
        problem_dir = Path(problems_dir) / problem_id
        return {
            "report": report_path(problem_dir, self.STEP_NAME).relative_to(problem_dir).as_posix(),
            self.FAILURES_KEY: failures,
            "comment": read_author_comment(problem_dir, self.STEP_NAME),
        }

    def revising_steps(
        self, problem_id: str, spec: ProblemSpec, *, problems_dir: Path = PROBLEMS_DIR
    ) -> list[str]:
        """The steps the failed run reported on — those that revise with its report on their
        next run."""
        return [
            step
            for step in self.revises
            if self.failed_report(problem_id, spec, step, problems_dir=problems_dir) is not None
        ]

    def revision_reason(self, report: dict[str, Any] | None) -> str | None:
        """Why a step reruns even with a valid cache: `report` (`failed_report`)."""
        if report is None:
            return None
        return f"{self.failed_on(report)} — revising with its report ({report['report']})"


def forced_rerun(
    gate: LocalRun, report_of: Callable[[dict[str, Any] | None], dict[str, Any] | None]
) -> Callable[..., str | None]:
    """`forced_rerun_reason` of a step module that revises with the report of `gate`;
    `report_of` takes the report out of the step's upstream artifacts (its `load_inputs`)."""

    def forced_rerun_reason(
        problem_id: str, spec: ProblemSpec, upstream_artifacts: dict[str, Any] | None = None
    ) -> str | None:
        return gate.revision_reason(report_of(upstream_artifacts))

    return forced_rerun_reason


def read_author_comment(problem_dir: Path, step_name: str) -> str | None:
    """What the author wrote in the report after `COMMENT_MARKER`; `None` — nothing."""
    path = report_path(problem_dir, step_name)
    if not path.is_file():
        return None
    _, marker, comment = path.read_text(encoding="utf-8").partition(COMMENT_MARKER)
    if not marker:
        return None
    return comment.strip() or None


def _run_report_path(problem_id: str, step_name: str, *, problems_dir: Path) -> Path:
    return Path(problems_dir) / problem_id / ".cache" / f"{step_name}.report.json"


def load_run_report(
    problem_id: str, step_name: str, *, problems_dir: Path = PROBLEMS_DIR
) -> dict[str, Any] | None:
    path = _run_report_path(problem_id, step_name, problems_dir=problems_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def save_run_report(
    problem_id: str, step_name: str, report: dict[str, Any], *, problems_dir: Path
) -> None:
    path = _run_report_path(problem_id, step_name, problems_dir=problems_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
