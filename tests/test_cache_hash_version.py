"""The version of the hashing scheme of the step cache (`cache.CACHE_HASH_VERSION`)."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from test_pipeline import (
    _RESPONSES,
    _accept,
    _fake_call_model,
    _run,
    _statuses,
    spec_file,  # noqa: F401 — a fixture
)

from orchestrator import cache, pipeline
from orchestrator.spec import load_problem_spec
from orchestrator.step_order import GATE_STEPS, LLM_STEPS
from orchestrator.steps import tests_survivors

FIXTURES_DIR = Path(__file__).parent / "fixtures"

# The input hashes of the steps on the fixed problems of `_write_pinned_problem`, by the current
# hashing scheme. The test failed — the scheme changed: bump `CACHE_HASH_VERSION` and
# update both. The local runs aren't here: they don't depend on the version (they just run
# again), and their hashes include the default testlib files.
PINNED_VERSION = 2
PINNED_INPUT_HASHES: dict[str, str] = {
    "statement_draft": "e60b22907df0657c4ec18b135a045e221ace11e7f90a1ca27ff3dfb1d4188885",
    "constraints_pick": "e3c0d4601cd3d3143ede47b5f8744215403571c0c4fcdf1ef072bfd18e7c422a",
    "limits_from_constraints": "3f2d6100ae16929e5acd1f0aaae8f9bd292ea505c9937a0442bcfd3d926542ec",
    "validator_tests": "12faed001ececd2f0356d6bb8651e36099097337a5d6f8cc40ee20ec4bf847df",
    "tests_plan": "0968244ef43fa18a5b8cb11a0083d6cfcd4d3e25e79ac04ee368c0a47df5290b",
    "generators_draft": "deee688b4d0a508ff261d9b8f83f4630d0d36af52cd75062ab17485586bba4a4",
    "test_script_draft": "9cb814778e9bf7b6afe5a8b1c8aea2e64333e6e221f85711e08a447aae7bc473",
    "scoring_table": "f2326d0d3f8120a0b8caeb900fdf6390ad607305fdfd49284f909a0041380990",
    "checker_draft": "b89db1c1b25534b04851eeca8d935649d8d6688f08e23e8ccc2e7f6186e6d733",
    "solutions_main": "4b416282e1421d138ef2d92a70090d063320446e7b4e00dfdd9dbbdbe7df03d6",
    "solutions_ok": "7afa8087debda1a0e788754f6c8801a04f9d28ff6aa8b91a72b3e46d5368fca0",
    "checker_tests": "1b7dd015fef3ff1906545003e26c72f09c3e6fc0dd41c92a74fb1ba197d6e24a",
    "solutions_slow": "b49c0acd6e7d773ac6ab891558d375df8201f098a1758b362939ef6769c753c2",
    "solutions_wrong": "fe8e9a4ec92056780c4c12c4755e38eae7e21e86b3092c582c8a7f80598d14fd",
    "solutions_groups": "7de24d77ebeb4566fa570b73db7adbd18bfbbc032318a4c27e7d33ebe52c62e3",
    "tests_survivors": "b25708985410c1c12a268b83a11f0ba4b1d60c054bc552f4ef12a49858ea065b",
    "tutorial_draft": "072820460c06087fa594d24eabf605ab1172eff4595ef797da0c4f4a2cf9545b",
    "statement_draft (interactive)": "da7328be8064546f4fbbd26659413c4d9be1841ee1bcea4cf9dc310b1420d2e4",
    "constraints_pick (interactive)": "e3c0d4601cd3d3143ede47b5f8744215403571c0c4fcdf1ef072bfd18e7c422a",
    "limits_from_constraints (interactive)": "3f2d6100ae16929e5acd1f0aaae8f9bd292ea505c9937a0442bcfd3d926542ec",
    "validator_tests (interactive)": "12faed001ececd2f0356d6bb8651e36099097337a5d6f8cc40ee20ec4bf847df",
    "tests_plan (interactive)": "0968244ef43fa18a5b8cb11a0083d6cfcd4d3e25e79ac04ee368c0a47df5290b",
    "generators_draft (interactive)": "deee688b4d0a508ff261d9b8f83f4630d0d36af52cd75062ab17485586bba4a4",
    "test_script_draft (interactive)": "9cb814778e9bf7b6afe5a8b1c8aea2e64333e6e221f85711e08a447aae7bc473",
    "scoring_table (interactive)": "f2326d0d3f8120a0b8caeb900fdf6390ad607305fdfd49284f909a0041380990",
    "checker_draft (interactive)": "b89db1c1b25534b04851eeca8d935649d8d6688f08e23e8ccc2e7f6186e6d733",
    "interactor_draft (interactive)": "6d7fe61def2cac34fed1c868be0e1508460b81697db039044f40b9898b4575ed",
    "solutions_main (interactive)": "f841d8c2113657a044a9d6aa463d0eaf07cd65e4b7c400ab39b2d0063da29821",
    "solutions_ok (interactive)": "398f4afcc69665eb79ca32ac4de9b5333c0cb92e88c0038c1a682bd9a7a2973f",
    "solutions_slow (interactive)": "eb4d613c172b9005d3ab49b94fbd66dca5bfddb28326ca45f5ff7210d5cf0457",
    "solutions_wrong (interactive)": "8d62443155070581bb8da66bb58c5f1df2cdcfcc13a70416f36167c91b15699d",
    "solutions_groups (interactive)": "d5e43b324489e7b6c0bbd76f80b4da25622fa7a70460938cb790f595081e4772",
    "tests_survivors (interactive)": "b25708985410c1c12a268b83a11f0ba4b1d60c054bc552f4ef12a49858ea065b",
    "tutorial_draft (interactive)": "072820460c06087fa594d24eabf605ab1172eff4595ef797da0c4f4a2cf9545b",
}

_PINNED_CONSTRAINTS = """\
problem_id: valid-spec
variables:  # a comment
  N: {min: 1, max: 100000}
  K: {min: 0, max: "2*N"}
test_groups:
  - {name: "1", points: 40, variables: {N: {max: 10}}, feedback_policy: icpc}
  - {name: "2", points: 60, dependencies: ["1"], points_policy: complete_group}
limits:
  time_limit_seconds: 2
  memory_limit_mb: 256
"""


def _write_pinned_problem(problems_dir, *, interactive):
    """A synthetic problem with the files every step reads: a custom checker, test groups
    and a tutorial draft; `interactive` — also the interaction protocol and the interactor."""
    spec = (
        (FIXTURES_DIR / "valid-spec.yaml")
        .read_text(encoding="utf-8")
        .replace("custom_needed: false", "custom_needed: true")
        .replace("custom_comparison_notes: null", 'custom_comparison_notes: "any path"')
        .replace("problem_id: valid-spec", "problem_id: p1")
    )
    if interactive:
        indexing = '  indexing: "1-indexed"\n'
        spec = spec.replace(indexing, indexing + '  interaction_sketch: "? v"\n')
        spec += 'interactor:\n  behavior_notes: "non-adaptive"\n'
    files = {
        "authoring/spec.yaml": spec,
        "authoring/constraints.yaml": _PINNED_CONSTRAINTS,
        "authoring/tests_plan.yaml": (FIXTURES_DIR / "tests-plan.yaml").read_text(encoding="utf-8"),
        "authoring/scoring.yaml": 'constraints:\n  "1": "$N \\\\le 10$"\n  "2": null\n',
        "authoring/draft-tutorial.md": "Run Dijkstra.\n",
        "statement/ru/legend.tex": "legend\n",
        "validator.cpp": "int main(){}\n",
        "checker.cpp": "int main(){}\n",
        "solutions/ma_cpp_main_x.cpp": "int main(){return 0;}\n",
        "solutions/ok_py_main_x.py": "print(1)\n",
    }
    for name, content in files.items():
        path = problems_dir / "p1" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _input_hashes(problems_dir):
    """`<step>` and `<step> (interactive)` -> the input hash on the pinned problems."""
    hashes = {}
    for interactive in (False, True):
        _write_pinned_problem(problems_dir, interactive=interactive)
        suffix = " (interactive)" if interactive else ""
        for step_name, value in _step_input_hashes(problems_dir, interactive).items():
            hashes[step_name + suffix] = value
    return hashes


def _step_input_hashes(problems_dir, interactive):
    # The interactor is only of an interactive problem, the checker tests — only of the others.
    not_needed = "checker_tests" if interactive else "interactor_draft"
    spec = load_problem_spec("p1", problems_dir=problems_dir)
    hashes = {}
    for step_name in LLM_STEPS:
        if step_name in GATE_STEPS or step_name == not_needed:
            continue
        upstream = {}
        pipeline._load_upstream(step_name, "p1", spec, upstream, problems_dir)
        if step_name == tests_survivors.STEP_NAME:
            upstream[tests_survivors.INPUTS_KEY]["survivors"] = [
                {"name": "wa_cpp_x_y.cpp", "verdict": "wa", "uncaught_groups": ["1"], "code": "w"}
            ]
        module = pipeline._STEP_MODULES[step_name]
        hashes[step_name] = module.compute_input_hash("p1", spec, upstream)
    return hashes


def test_input_hashes_change_only_with_the_version(problems_dir):
    assert (cache.CACHE_HASH_VERSION, _input_hashes(problems_dir)) == (
        PINNED_VERSION,
        PINNED_INPUT_HASHES,
    ), "the hashing scheme changed: bump CACHE_HASH_VERSION, then update the pinned values"


@pytest.fixture
def upgraded(spec_file, tmp_path, monkeypatch):  # noqa: F811
    """The problem `p1` generated by the previous hashing scheme."""
    problems_dir = tmp_path / "problems"
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model):
        _run(problems_dir)
    monkeypatch.setattr(cache, "CACHE_HASH_VERSION", cache.CACHE_HASH_VERSION + 1)
    return problems_dir


def _edit_entry(problems_dir, step_name, **fields):
    path = problems_dir / "p1" / ".cache" / f"{step_name}.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(raw | fields), encoding="utf-8")


def _called_steps(problems_dir, **kwargs):
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model) as call:
        result = _run(problems_dir, **kwargs)
    return result, [c.args[0] for c in call.call_args_list]


def test_entry_without_the_field_is_version_0(tmp_path):
    entry = cache.CacheEntry("h", "p", "model", "confirmed", "t")
    cache.save_cache_entry("p1", "statement_draft", entry, problems_dir=tmp_path)
    path = tmp_path / "p1" / ".cache" / "statement_draft.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw.pop("hash_version") == cache.CACHE_HASH_VERSION
    path.write_text(json.dumps(raw), encoding="utf-8")
    loaded = cache.load_cache_entry("p1", "statement_draft", problems_dir=tmp_path)
    assert loaded.hash_version == 0


def test_generate_stops_before_the_first_step(upgraded):
    result, called = _called_steps(upgraded)
    assert called == []
    assert result.stopped_uncertain
    (outcome,) = result.outcomes
    assert outcome.step_name == pipeline.CACHE_CHECK
    assert outcome.status == pipeline.OUTCOME_ERROR
    assert "statement_draft" in outcome.detail
    assert "llm status" in outcome.detail
    assert "llm accept'" in outcome.detail
    assert "llm generate --force --step STEP" in outcome.detail
    # The local runs just run again.
    assert "run_main" not in outcome.detail


def test_status_shows_unknown_instead_of_stale(upgraded):
    _edit_entry(upgraded, "statement_draft", input_hash="other")
    _edit_entry(upgraded, "run_main", input_hash="other")
    statuses = _statuses(upgraded)
    assert statuses["statement_draft"].state == pipeline.STATUS_UNKNOWN
    assert "llm accept" in statuses["statement_draft"].detail
    assert statuses["run_main"].state == pipeline.STATUS_STALE
    assert "hashing scheme" in statuses["run_main"].detail


def test_accept_writes_the_current_version(upgraded):
    _edit_entry(upgraded, "statement_draft", input_hash="other")
    accepted = _accept(upgraded)
    assert accepted["statement_draft"].state == pipeline.STATUS_ACCEPTED
    assert accepted["limits_from_constraints"].state == pipeline.STATUS_ACCEPTED

    result, called = _called_steps(upgraded)
    assert called == []
    assert result.ok
    entry = cache.load_cache_entry("p1", "statement_draft", problems_dir=upgraded)
    assert entry.hash_version == cache.CACHE_HASH_VERSION


@pytest.mark.parametrize("missing", ["uncertain", "artifact"])
def test_entries_that_are_never_valid_do_not_stop(upgraded, missing):
    _accept(upgraded)
    _edit_entry(upgraded, "statement_draft", hash_version=0 if cache.CACHE_HASH_VERSION else -1)
    if missing == "uncertain":
        _edit_entry(upgraded, "statement_draft", status=cache.UNCERTAIN_STATUS)
    else:
        for path in (upgraded / "p1" / "statement").rglob("*"):
            if path.is_file():
                path.unlink()
        for path in sorted((upgraded / "p1" / "statement").glob("*"), reverse=True):
            path.rmdir()
    result, called = _called_steps(upgraded)
    assert called == ["statement_draft"]
    assert result.ok


def test_force_of_one_step_does_not_stop_and_hides_the_old_input(upgraded):
    with patch("orchestrator.model_router.call_model", side_effect=_fake_call_model) as call:
        result = _run(upgraded, force=True, only_step="constraints_pick")
    assert result.ok
    # The parts of another scheme aren't shown as "before -> after".
    assert "Unknown: the last run didn't save its input" in call.call_args.args[2]
    assert _statuses(upgraded)["constraints_pick"].state == pipeline.STATUS_CACHE_HIT


def test_only_the_requested_step_is_checked(upgraded):
    _accept(upgraded, only_step="statement_draft")
    result, _ = _called_steps(upgraded, only_step="statement_draft")
    assert result.ok
    result, called = _called_steps(upgraded, only_step="tests_plan")
    assert not result.ok
    assert called == []
    assert "llm accept --step tests_plan" in result.outcomes[0].detail


def test_step_that_becomes_relevant_during_the_run_stops_there(upgraded, monkeypatch):
    """`tests_survivors` is skipped before the local runs, so only the check at the step
    itself sees its old entry."""
    _accept(upgraded)
    old = cache.CacheEntry("h", "p", "medium-model", "confirmed", "t")
    cache.save_cache_entry("p1", "tests_survivors", old, problems_dir=upgraded)
    _edit_entry(upgraded, "tests_survivors", hash_version=-1)
    ran = []
    gate = pipeline._STEP_MODULES["run_wrong"]
    _edit_entry(upgraded, "run_wrong", input_hash="other")
    original = type(gate).run_step

    def run_step(self, *args, **kwargs):
        ran.append(self.step_name)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(type(gate), "run_step", run_step)
    monkeypatch.setattr(
        tests_survivors,
        "survivors",
        lambda *args, **kwargs: [{"name": "wa_cpp_off_draft.cpp", "verdict": "wa"}] if ran else [],
    )
    result, called = _called_steps(upgraded)
    assert ran == ["run_wrong"]
    assert called == []
    assert result.outcomes[-1].step_name == "tests_survivors"
    assert result.outcomes[-1].status == pipeline.OUTCOME_ERROR


def test_saved_response_of_another_scheme_is_not_applied(upgraded):
    response = _RESPONSES["statement_draft"]
    entry = cache.load_cache_entry("p1", "statement_draft", problems_dir=upgraded)
    entry.input_hash = "other"
    cache.save_pending_response(
        "p1",
        "statement_draft",
        cache.PendingResponse(entry, True, vars(response)),
        problems_dir=upgraded,
    )
    path = upgraded / "p1" / ".cache" / "statement_draft.response.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["cache_entry"]["hash_version"] == cache.CACHE_HASH_VERSION
    raw["cache_entry"]["hash_version"] = -1
    path.write_text(json.dumps(raw), encoding="utf-8")

    result, called = _called_steps(upgraded, apply_pending=True)
    assert called == []
    assert "hashing scheme" in result.outcomes[-1].detail
