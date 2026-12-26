from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from orchestrator import spec as spec_module
from orchestrator.model_router import ModelResponse
from orchestrator.spec import load_spec
from orchestrator.steps import tests_plan_from_design
from orchestrator.steps.base import StepRevision, StepUncertainError
from orchestrator.steps.tests_design import PLAN_HEADER
from orchestrator.steps.tests_plan import (
    TestsPlanError,
    _build_context_sections,
    artifact_present,
    compute_input_hash,
    current_artifacts,
    each_test_errors,
    extra_context_documents,
    parse_tests_plan,
    run_step,
    uncovered_notes,
)

REPO_ROOT = Path(__file__).parent.parent
PROMPTS_DIR = REPO_ROOT / "prompts"
TEMPLATES_DIR = REPO_ROOT / "templates"
FIXTURES_DIR = Path(__file__).parent / "fixtures"
PLAN_YAML = (FIXTURES_DIR / "tests-plan.yaml").read_text(encoding="utf-8")
DESIGN_YAML = (FIXTURES_DIR / "tests-design.yaml").read_text(encoding="utf-8")
UPSTREAM = {"constraints.yaml": "n_max: 100000\nlimits:\n  time_limit_seconds: 1\n"}


@pytest.fixture
def spec():
    return load_spec(FIXTURES_DIR / "valid-spec.yaml")


def _plan(**changes) -> dict:
    plan = yaml.safe_load(PLAN_YAML)
    plan.update(changes)
    return plan


def _run(
    spec, tmp_path, artifacts=None, status="confirmed", upstream=UPSTREAM, revision=None, **kw
):
    response = ModelResponse(
        status=status,
        artifacts={"tests_design.yaml": DESIGN_YAML} if artifacts is None else artifacts,
        **kw,
    )
    with patch("orchestrator.model_router.call_model", return_value=response) as mock_call:
        result = run_step(
            "valid-spec",
            spec,
            upstream,
            revision=revision,
            prompts_dir=PROMPTS_DIR,
            problems_dir=tmp_path,
            templates_dir=TEMPLATES_DIR,
        )
    return result, mock_call


def test_parse_tests_plan_accepts_the_fixture():
    assert parse_tests_plan(PLAN_YAML)["generators"][0]["name"] == "gen_rand"


@pytest.mark.parametrize(
    "change, message",
    [
        ({"generators": []}, "'generators' must be a non-empty list"),
        ({"tests": None}, "'tests' must be a non-empty list"),
        (
            {"generators": [{"name": "rand", "status": "confirmed", "params": []}]},
            "gen_<...> or upd_<...>",
        ),
        (
            {
                "generators": [
                    {
                        "name": "gen_rand",
                        "status": "confirmed",
                        "params": [{"name": "n", "type": "long"}],
                    }
                ]
            },
            "type must be one of",
        ),
        (
            {
                "generators": [
                    {
                        "name": "gen_rand",
                        "status": "maybe",
                        "params": [{"name": "n", "type": "int"}],
                    }
                ]
            },
            "status must be one of",
        ),
        (
            {"generators": [{"name": "gen_rand", "status": "confirmed", "params": []}] * 2},
            "listed twice",
        ),
    ],
)
def test_parse_tests_plan_rejects_broken_structure(change, message):
    with pytest.raises(TestsPlanError, match=message):
        parse_tests_plan(yaml.safe_dump(_plan(**change)))


@pytest.mark.parametrize(
    "command, message",
    [
        ("gen_other -n=1", "generator 'gen_other' is not in 'generators'"),
        ("gen_rand -m=1", "'gen_rand' has no parameter 'm'"),
        ("gen_rand", "'gen_rand' is called without its parameter\\(s\\) 'n'"),
        ("gen_rand n=1", "is not -name=value"),
        ("gen_rand -n=1 | ", "empty part of the chain"),
    ],
)
def test_parse_tests_plan_checks_commands_against_generators(command, message):
    plan = _plan()
    plan["tests"][0]["commands"] = [command]
    with pytest.raises(TestsPlanError, match=message):
        parse_tests_plan(yaml.safe_dump(plan))


def test_parse_tests_plan_rejects_bool_params():
    # opt<bool> calls has_opt: testlib then fails on the unread -group marker.
    plan = _plan()
    plan["generators"].append(
        {
            "name": "upd_sort",
            "status": "confirmed",
            "params": [{"name": "desc", "type": "bool", "description": "descending"}],
        }
    )
    with pytest.raises(TestsPlanError, match="type must be one of"):
        parse_tests_plan(yaml.safe_dump(plan))


def test_parse_tests_plan_rejects_flags_and_omitted_params():
    plan = _plan()
    plan["generators"].append(
        {
            "name": "upd_sort",
            "status": "confirmed",
            "params": [{"name": "desc", "type": "int", "description": "1 — descending"}],
        }
    )
    plan["tests"][0]["commands"] = ["gen_rand -n=1 | upd_sort --desc", "gen_rand -n=1 | upd_sort"]
    with pytest.raises(TestsPlanError) as exc:
        parse_tests_plan(yaml.safe_dump(plan))
    assert "is not -name=value" in str(exc.value)
    assert "without its parameter(s) 'desc'" in str(exc.value)


def test_parse_tests_plan_rejects_invalid_yaml():
    with pytest.raises(TestsPlanError, match="not valid YAML"):
        parse_tests_plan("covers: [specific_test_ideas[0]]")


def test_uncovered_notes_name_spec_items_without_tests_and_unused_generators(spec):
    plan = _plan()
    plan["generators"].append({"name": "upd_shuffle", "status": "proposed", "params": []})
    plan["tests"][0]["covers"] = [
        "specific_test_ideas[1]",
        "specific_test_ideas[5]",
        "known_wrong_approaches[5]",
    ]

    notes = uncovered_notes(plan, spec)

    # Wrong approaches aren't reconciled: not every one needs a test of its own.
    assert {note["kind"] for note in notes} == {"uncovered"}
    assert [note["field"] for note in notes] == [
        "specific_test_ideas[5]",
        "specific_test_ideas[0]",
        "generators/upd_shuffle",
    ]


def test_extra_context_documents_returns_generation_file_references(spec):
    assert extra_context_documents(spec) == spec.generation.references


def test_missing_constraints_upstream_artifact_raises(spec, tmp_path):
    with pytest.raises(ValueError, match="constraints.yaml"):
        run_step("valid-spec", spec, None, prompts_dir=PROMPTS_DIR, problems_dir=tmp_path)


def test_confirmed_writes_only_the_design(spec, tmp_path):
    result, mock_call = _run(spec, tmp_path)

    assert result.status == "confirmed"
    authoring = tmp_path / "valid-spec" / "authoring"
    design = yaml.safe_load((authoring / "tests_design.yaml").read_text(encoding="utf-8"))
    assert design["problem_id"] == "valid-spec"
    assert ("problem_id", "restored") in [(n["field"], n["kind"]) for n in result.notes]
    assert set(result.artifact_paths) == {"tests_design.yaml"}
    # The plan is built by the next step.
    assert not (authoring / "tests_plan.yaml").exists()

    user_prompt = mock_call.call_args.args[2]
    assert "n_max: 100000" in user_prompt
    # The plan doesn't need TL/ML.
    assert "time_limit_seconds" not in user_prompt
    assert "- [0] N = 1 (the minimal case)" in user_prompt
    # The base plan: tests for wrong approaches are made only for survivors.
    assert "O(N^2) without a heap" not in user_prompt
    assert "tests_design_format.yaml" in mock_call.call_args.kwargs["context_documents"]


def test_design_that_does_not_parse_is_not_written(spec, tmp_path):
    result, _ = _run(spec, tmp_path, artifacts={"tests_design.yaml": "generators: []\n"})

    authoring = tmp_path / "valid-spec" / "authoring"
    assert not (authoring / "tests_design.yaml").exists()
    assert not (authoring / "tests_plan.yaml").exists()
    assert "'generators' must be a non-empty list" in result.not_applied_reason
    assert (tmp_path / "valid-spec" / ".cache" / "tests_plan.response.json").is_file()


def test_the_model_returning_a_plan_is_a_conflict(spec, tmp_path):
    result, _ = _run(spec, tmp_path, artifacts={"tests_plan.yaml": PLAN_YAML})

    assert result.not_applied_reason is not None
    assert not (tmp_path / "valid-spec" / "authoring" / "tests_plan.yaml").exists()


TRAP = {
    "covers": ["solutions/wa_cpp_x.cpp"],
    "status": "proposed",
    "what": "trap",
    "tests": ["gen_rand -n=1"],
    "repeat": None,
}


@pytest.mark.parametrize("revising", [True, False])
def test_tests_for_wrong_solutions_dropped_by_the_model_are_put_back(spec, tmp_path, revising):
    _run(spec, tmp_path)
    path = tmp_path / "valid-spec" / "authoring" / "tests_design.yaml"
    current = {**yaml.safe_load(path.read_text(encoding="utf-8")), "survivors": [TRAP]}
    path.write_text(yaml.safe_dump(current, sort_keys=False), encoding="utf-8")
    paths = current_artifacts("valid-spec", spec, problems_dir=tmp_path)
    assert set(paths) == {"tests_design.yaml"}

    result, _ = _run(spec, tmp_path, revision=StepRevision(paths) if revising else None)

    assert result.not_applied_reason is None
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["survivors"] == [TRAP]
    [note] = [n for n in result.notes if n["field"] == "survivors"]
    assert (note["kind"], "wa_cpp_x.cpp" in note["explanation"]) == ("restored", True)


# --- tests_plan_from_design ---------------------------------------------------


def _build_plan(spec, tmp_path, design=DESIGN_YAML):
    path = tmp_path / "valid-spec" / "authoring" / "tests_design.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(design, encoding="utf-8")
    upstream = {**UPSTREAM, "tests_design.yaml": design}
    return tests_plan_from_design.run_step("valid-spec", spec, upstream, problems_dir=tmp_path)


def test_plan_is_built_from_the_design(spec, tmp_path):
    result = _build_plan(spec, tmp_path)

    written = result.artifact_paths["tests_plan.yaml"].read_text(encoding="utf-8")
    assert written.startswith(PLAN_HEADER)
    plan = parse_tests_plan(written)
    assert plan["problem_id"] == "valid-spec"
    assert plan["tests"][0]["commands"] == ["gen_rand -n=maxN"]
    # The design covers none of the spec's scenarios.
    assert "specific_test_ideas[0]" in [n["field"] for n in result.notes]
    assert _build_plan(spec, tmp_path).artifact_paths == {}


def test_design_that_does_not_fit_leaves_the_plan(spec, tmp_path):
    plan_path = _build_plan(spec, tmp_path).artifact_paths["tests_plan.yaml"]
    before = plan_path.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="'gen_other' is not in 'generators'"):
        _build_plan(spec, tmp_path, DESIGN_YAML.replace("- gen_rand -n", "- gen_other -n"))
    assert plan_path.read_text(encoding="utf-8") == before


def test_first_run_moves_the_tests_for_wrong_solutions_of_an_old_plan(spec, tmp_path):
    authoring = tmp_path / "valid-spec" / "authoring"
    authoring.mkdir(parents=True)
    block = {k: v for k, v in TRAP.items() if k not in ("what", "tests")}
    block |= {"description": "trap", "commands": TRAP["tests"]}
    old = _plan(tests=[*_plan()["tests"], block])
    (authoring / "tests_plan.yaml").write_text(yaml.safe_dump(old), encoding="utf-8")

    result = _build_plan(spec, tmp_path)

    assert set(result.artifact_paths) == {"tests_design.yaml", "tests_plan.yaml"}
    design = yaml.safe_load((authoring / "tests_design.yaml").read_text(encoding="utf-8"))
    assert design["survivors"] == [TRAP]
    # Later the design is the only source: a test the author deleted stays deleted.
    _build_plan(spec, tmp_path)
    plan = parse_tests_plan((authoring / "tests_plan.yaml").read_text(encoding="utf-8"))
    assert [b["description"] for b in plan["tests"]] == ["Random maximal tests"]


def test_plan_without_a_design_is_kept(spec, tmp_path):
    kwargs = {"problem_id": "valid-spec", "problems_dir": tmp_path}
    assert tests_plan_from_design.skip_detail(spec, **kwargs) is None
    authoring = tmp_path / "valid-spec" / "authoring"
    authoring.mkdir(parents=True)
    (authoring / "tests_plan.yaml").write_text(PLAN_YAML, encoding="utf-8")
    assert "kept as is" in tests_plan_from_design.skip_detail(spec, **kwargs)
    assert artifact_present("valid-spec", spec, problems_dir=tmp_path)


def test_uncertain_raises_and_writes_nothing(spec, tmp_path):
    with pytest.raises(StepUncertainError):
        _run(spec, tmp_path, artifacts={}, status="uncertain")

    assert not (tmp_path / "valid-spec" / "authoring").exists()


def test_renders_without_optional_lists_and_solutions(spec, tmp_path):
    bare = spec.model_copy(
        update={
            "solutions": None,
            "generation": spec.generation.model_copy(
                update={"generator_ideas": None, "specific_test_ideas": None}
            ),
        }
    )

    result, mock_call = _run(bare, tmp_path)

    assert result.status == "confirmed"
    user_prompt = mock_call.call_args.args[2]
    assert "there's no solutions section — the solution idea isn't given" in user_prompt
    assert "the author gave no concrete test scenarios" in user_prompt


def test_build_context_sections_takes_input_format_hint_and_algorithm_hint(spec):
    sections = _build_context_sections(spec)

    assert sections["statement"]["formal_input_sketch"] == spec.statement_draft.formal_input_sketch
    assert sections["statement"]["legend_sketch"] == spec.statement_draft.legend_sketch
    assert sections["solutions"] == {"algorithm_hint": spec.solutions.algorithm_hint}


def _hash(spec, upstream=UPSTREAM):
    return compute_input_hash("valid-spec", spec, upstream)


@pytest.mark.parametrize(
    "section, update",
    [
        ("solutions", {"algorithm_hint": "another idea"}),
        ("generation", {"specific_test_ideas": ["N = 2"]}),
        ("statement_draft", {"formal_input_sketch": "another format"}),
    ],
)
def test_compute_input_hash_changes_with_inputs_of_the_plan(spec, section, update):
    changed = spec.model_copy(update={section: getattr(spec, section).model_copy(update=update)})
    assert _hash(changed) != _hash(spec)


def test_compute_input_hash_ignores_wrong_approaches(spec):
    other = spec.model_copy(
        update={
            "solutions": spec.solutions.model_copy(update={"known_wrong_approaches": ["another"]})
        }
    )
    assert _hash(other) == _hash(spec)


def test_compute_input_hash_ignores_languages_and_limits(spec):
    other_languages = spec.model_copy(
        update={"solutions": spec.solutions.model_copy(update={"languages": ["py"]})}
    )
    other_tl = {"constraints.yaml": UPSTREAM["constraints.yaml"].replace("1\n", "3\n")}

    assert _hash(other_languages) == _hash(spec)
    assert _hash(spec, other_tl) == _hash(spec)
    assert _hash(spec, {"constraints.yaml": "n_max: 5\n"}) != _hash(spec)


def test_prompt_lists_the_allowed_numbers_of_tests_of_each_test_groups(spec, tmp_path):
    constraints = (
        "variables:\n  - {name: n, min: 1, max: 100000, description: x}\n"
        "test_groups:\n"
        '  - name: "1"\n    points: 12\n    points_policy: each_test\n'
        '  - name: "2"\n    points: 88\n'
    )

    _, mock_call = _run(spec, tmp_path, upstream={"constraints.yaml": constraints})

    user_prompt = mock_call.call_args.args[2]
    assert "- group 1: 12 points; the number of its tests may be 1, 2, 3, 4, 6, 12" in user_prompt
    assert "group 2:" not in user_prompt


def test_each_test_errors_counts_listed_tests_and_leaves_loops_to_the_script():
    groups = [
        spec_module.TestGroupHint(name="1", points=12, points_policy="each_test"),
        spec_module.TestGroupHint(name="2", points=30, points_policy="each_test"),
        spec_module.TestGroupHint(name="3", points=58),
    ]
    plan = {
        "tests": [
            {"group": "1", "commands": ["gen -n=1"] * 5, "repeat": None},
            {"group": ["2", "3"], "commands": ["gen -n=i"], "repeat": "i = 1..7"},
            {"group": "3", "commands": ["gen -n=2"] * 7, "repeat": None},
        ]
    }

    errors = each_test_errors(plan, groups)

    # Group 1: 5 tests don't divide 12; group 2: a loop, counted once the script is
    # expanded; group 3: complete_group, any number of tests.
    assert len(errors) == 1
    assert "test group 1 (12 points" in errors[0]
