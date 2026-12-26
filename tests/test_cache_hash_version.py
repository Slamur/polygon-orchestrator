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
PINNED_VERSION = 0
PINNED_INPUT_HASHES: dict[str, str] = {
    "statement_draft": "e60b22907df0657c4ec18b135a045e221ace11e7f90a1ca27ff3dfb1d4188885",
    "constraints_pick": "23c077864c8fbd5b805244582ba750850f1761024e5df7402f358afa991a68b2",
    "limits_from_constraints": "3f2d6100ae16929e5acd1f0aaae8f9bd292ea505c9937a0442bcfd3d926542ec",
    "validator_tests": "a15ef1bdcb6d84402e72a50b526edabfeabd32171954f4e0affea7a477d501c0",
    "tests_plan": "0f2d920ff280d90cee6f65ff142d30b90635f726ea6d51cc392a42b8ea9fcada",
    "generators_draft": "3d4102d6d4461f51a10a7499992321f54c4280f07353a0652030a5b085269478",
    "test_script_draft": "35844840a3acbaf5014785872b2905d5484e874636a1e85a7e1d25de6f531e71",
    "scoring_table": "f2326d0d3f8120a0b8caeb900fdf6390ad607305fdfd49284f909a0041380990",
    "checker_draft": "b89db1c1b25534b04851eeca8d935649d8d6688f08e23e8ccc2e7f6186e6d733",
    "solutions_main": "79ad0097806144d50225864aff51e9050182adb1331063404b90fb81510ad116",
    "solutions_ok": "f5cab1c79f7795dcba1de77d7aec5f181eec59c4f4e5cd67f740fbad068de4e7",
    "checker_tests": "abb189fcd364824399e6dbbc71f72c01c81f13f74ed18caf9e9ef490e9a92926",
    "solutions_slow": "4b26ffb3150ae7e26f452eadf6bd671d3821c14de84b8bab8bca1768b6bcdaa2",
    "solutions_wrong": "aadb78a6dcc29e03ec59301820940b175b7bcf5ee855dca3b92092cb39c09fe8",
    "solutions_groups": "8ef3e22ea437054133d79a17703d5eec0e141a312009ed5939cd15167fad0ab8",
    "tests_survivors": "9b73592372c6ef35d0d991b9ef08471b1fa1f47d6e273e3449992b0890be19b8",
    "tutorial_draft": "072820460c06087fa594d24eabf605ab1172eff4595ef797da0c4f4a2cf9545b",
    "statement_draft (interactive)": "da7328be8064546f4fbbd26659413c4d9be1841ee1bcea4cf9dc310b1420d2e4",
    "constraints_pick (interactive)": "23c077864c8fbd5b805244582ba750850f1761024e5df7402f358afa991a68b2",
    "limits_from_constraints (interactive)": "3f2d6100ae16929e5acd1f0aaae8f9bd292ea505c9937a0442bcfd3d926542ec",
    "validator_tests (interactive)": "a15ef1bdcb6d84402e72a50b526edabfeabd32171954f4e0affea7a477d501c0",
    "tests_plan (interactive)": "0f2d920ff280d90cee6f65ff142d30b90635f726ea6d51cc392a42b8ea9fcada",
    "generators_draft (interactive)": "3d4102d6d4461f51a10a7499992321f54c4280f07353a0652030a5b085269478",
    "test_script_draft (interactive)": "35844840a3acbaf5014785872b2905d5484e874636a1e85a7e1d25de6f531e71",
    "scoring_table (interactive)": "f2326d0d3f8120a0b8caeb900fdf6390ad607305fdfd49284f909a0041380990",
    "checker_draft (interactive)": "b89db1c1b25534b04851eeca8d935649d8d6688f08e23e8ccc2e7f6186e6d733",
    "interactor_draft (interactive)": "952536a4e30052ae409cd9382e1cd3aeb9b20b486e6acc6f01fa0876f0b7a24f",
    "solutions_main (interactive)": "216a53fea3850330608a38b7d6f844304d8578f75766befafe8d3a9e4e55fbca",
    "solutions_ok (interactive)": "fbf18b91122ae5ec7c59393ad4e666d9814ca95112e733de5b39f14d4bd62b92",
    "solutions_slow (interactive)": "82f1ea3193a9cde622c504fac7f8b318466c81f7bb47ab72e39e2f38a46c78ee",
    "solutions_wrong (interactive)": "47c5facb7c6a8356c189659a03996165fbccbfe3843b498d75f2aafad22f3e66",
    "solutions_groups (interactive)": "9db469b2e3b0fc93840a37335c915029eaedbc8087768b9665617765df8546f7",
    "tests_survivors (interactive)": "9b73592372c6ef35d0d991b9ef08471b1fa1f47d6e273e3449992b0890be19b8",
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
