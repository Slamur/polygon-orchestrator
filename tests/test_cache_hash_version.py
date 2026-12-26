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
PINNED_VERSION = 4
PINNED_INPUT_HASHES: dict[str, str] = {
    "statement_draft": "e36b90524c00194a47ca183ce0ed4583d340445a547ab31ea8c041709b7b8884",
    "constraints_pick": "dd0dd1246c75b790b8dd3318fbbab5416f46f524d285072e2fa334c5b3a7628b",
    "constraints_from_spec": "b3b98a8fc87fbbaa858cbaeab68d26cac9c44e35e5818f035a2eec20e4d2c24b",
    "limits_from_constraints": "3f2d6100ae16929e5acd1f0aaae8f9bd292ea505c9937a0442bcfd3d926542ec",
    "validator_tests": "12faed001ececd2f0356d6bb8651e36099097337a5d6f8cc40ee20ec4bf847df",
    "tests_plan": "0968244ef43fa18a5b8cb11a0083d6cfcd4d3e25e79ac04ee368c0a47df5290b",
    "tests_plan_from_design": "e19a3f9745ed373f0878d8824294967191026ba2012781d70804ef7e8c199f80",
    "generators_draft": "f2f95752330050c7e036ce7fa74577e97022f88da36c4b3273bbcef8510d0f79",
    "test_script_draft": "9cb814778e9bf7b6afe5a8b1c8aea2e64333e6e221f85711e08a447aae7bc473",
    "scoring_table": "f2326d0d3f8120a0b8caeb900fdf6390ad607305fdfd49284f909a0041380990",
    "checker_draft": "b89db1c1b25534b04851eeca8d935649d8d6688f08e23e8ccc2e7f6186e6d733",
    "solutions_main": "d83eab943594f6b8f69edbb510dab5dcbf14547942e2d908bb35e0476ee341cf",
    "solutions_ok": "33176360473c51b4f4dd185c4f6995801c87e1f36986da2b3875c19367d43ccc",
    "checker_tests": "215aa84bec03622e69c6335eace3ab2c5a218a296e49e42ac464b648912a2c67",
    "solutions_slow": "bc31bb0fa6813d5a29958ca55ababaed5c5944f303be170a106f3b86dcc6793c",
    "solutions_wrong": "77c97c7a3a72977e6f99f585ca304693e481eb8bdb8888664e3b4201696ce4fe",
    "solutions_groups": "8df15f6b89fa9f3df90c0ed0d6dfd88539fe983ebc300268b7cb68fad2a89b88",
    "tests_survivors": "b25708985410c1c12a268b83a11f0ba4b1d60c054bc552f4ef12a49858ea065b",
    "tutorial_draft": "072820460c06087fa594d24eabf605ab1172eff4595ef797da0c4f4a2cf9545b",
    "statement_draft (interactive)": "1784d7049f09a0e7b5094cc0eeb616aeb71a5008a4bcb881203683d8b7ce2ce5",
    "constraints_pick (interactive)": "dd0dd1246c75b790b8dd3318fbbab5416f46f524d285072e2fa334c5b3a7628b",
    "constraints_from_spec (interactive)": "b3b98a8fc87fbbaa858cbaeab68d26cac9c44e35e5818f035a2eec20e4d2c24b",
    "limits_from_constraints (interactive)": "3f2d6100ae16929e5acd1f0aaae8f9bd292ea505c9937a0442bcfd3d926542ec",
    "validator_tests (interactive)": "12faed001ececd2f0356d6bb8651e36099097337a5d6f8cc40ee20ec4bf847df",
    "tests_plan (interactive)": "0968244ef43fa18a5b8cb11a0083d6cfcd4d3e25e79ac04ee368c0a47df5290b",
    "tests_plan_from_design (interactive)": "e19a3f9745ed373f0878d8824294967191026ba2012781d70804ef7e8c199f80",
    "generators_draft (interactive)": "f2f95752330050c7e036ce7fa74577e97022f88da36c4b3273bbcef8510d0f79",
    "test_script_draft (interactive)": "9cb814778e9bf7b6afe5a8b1c8aea2e64333e6e221f85711e08a447aae7bc473",
    "scoring_table (interactive)": "f2326d0d3f8120a0b8caeb900fdf6390ad607305fdfd49284f909a0041380990",
    "checker_draft (interactive)": "b89db1c1b25534b04851eeca8d935649d8d6688f08e23e8ccc2e7f6186e6d733",
    "interactor_draft (interactive)": "6d7fe61def2cac34fed1c868be0e1508460b81697db039044f40b9898b4575ed",
    "solutions_main (interactive)": "e049e829a5d5c399fcd5f62cd090174c69c158df59121de5d98e6e906eb17b28",
    "solutions_ok (interactive)": "1d3607258fb848f28a0785931c9c8978011b0101a66190b585fa763183420cfd",
    "solutions_slow (interactive)": "8d483887bbf485c8395776d59af6a569b4ae6c96bdc6187ccd7e04880f2803e5",
    "solutions_wrong (interactive)": "b5c6f5dd9042fa13e1524c64d90e3d246a58d12ee80bf82fad94906e5f3ebdb7",
    "solutions_groups (interactive)": "db2d257b03368c9fae013755667179c12d17e8ab5cfb1ae867b79701adbb6765",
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
        "authoring/tests_design.yaml": (FIXTURES_DIR / "tests-design.yaml").read_text(
            encoding="utf-8"
        ),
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
        ran.append(self.STEP_NAME)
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
