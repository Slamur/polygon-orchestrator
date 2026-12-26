import shutil
from pathlib import Path

import pytest
import yaml

from orchestrator import cli
from orchestrator.checks import solutions_run
from orchestrator.checks.solutions_run import (
    ALLOWED_VERDICTS,
    STATUS_EXPECTED,
    STATUS_SURVIVED,
    _java_class_name,
    _over_time,
    run_solutions,
)
from orchestrator.checks.solutions_run import TestOutcome as Outcome
from orchestrator.spec import _ALLOWED_VERDICTS

# The module's tests build and run C++/Java, see the slow marker in pyproject.toml.
pytestmark = pytest.mark.slow

PROBLEM_ID = "example-problem"

# A synthetic problem: the sum of two numbers.
OK_PY = "a, b = map(int, input().split())\nprint(a + b)\n"
WA_PY = "a, b = map(int, input().split())\nprint(a - b)\n"
RE_PY = "raise SystemExit(3)\n"
SLOW_PY = "import time\ntime.sleep(1.5)\na, b = map(int, input().split())\nprint(a + b)\n"
OK_CPP = "#include <iostream>\nint main() { long long a, b; std::cin >> a >> b; std::cout << a + b << '\\n'; }\n"
OK_JAVA = (
    "import java.util.Scanner;\n"
    "public class Solution {\n"
    "    public static void main(String[] args) {\n"
    "        Scanner in = new Scanner(System.in);\n"
    "        System.out.println(in.nextLong() + in.nextLong());\n"
    "    }\n"
    "}\n"
)
VALIDATOR_CPP = (
    '#include "testlib.h"\n'
    "int main(int argc, char* argv[]) {\n"
    "    registerValidation(argc, argv);\n"
    '    inf.readInt(1, 100, "a"); inf.readSpace(); inf.readInt(1, 100, "b"); inf.readEoln();\n'
    "    inf.readEof();\n"
    "}\n"
)


def _problem(
    tmp_path: Path,
    solutions: dict[str, str],
    *,
    examples: list[tuple[str, str | None]] = (("1 2\n", "3\n"), ("10 20\n", "30\n")),
    checker: dict | None = None,
    time_limit: float = 1,
    memory_limit_mb: int = 256,
    extra_spec: dict | None = None,
) -> Path:
    problem_dir = tmp_path / "problems" / PROBLEM_ID
    examples_dir = problem_dir / "statement" / "examples"
    examples_dir.mkdir(parents=True)
    sample_examples = []
    for i, (test_input, output) in enumerate(examples, start=1):
        (examples_dir / f"example_{i}.txt").write_text(test_input, encoding="utf-8")
        sample_examples.append({"input": test_input, "output": output})
    spec = {
        "problem_id": PROBLEM_ID,
        "statement_draft": {"sample_examples": sample_examples},
        "checker": checker or {"standard": "ncmp", "custom_needed": False},
        **(extra_spec or {}),
    }
    (problem_dir / "authoring").mkdir()
    (problem_dir / "authoring" / "spec.yaml").write_text(yaml.safe_dump(spec), encoding="utf-8")
    (problem_dir / "limits.yaml").write_text(
        f"time_limit_seconds: {time_limit}\nmemory_limit_mb: {memory_limit_mb}\n",
        encoding="utf-8",
    )
    if solutions:
        (problem_dir / "solutions").mkdir()
    for name, text in solutions.items():
        (problem_dir / "solutions" / name).write_text(text, encoding="utf-8")
    return problem_dir


def _by_name(result):
    return {s.name: s for s in result.solutions}


def _group(result, title):
    return next(lines for group_title, lines, _ in result.groups() if group_title == title)


def test_allowed_verdicts_cover_every_spec_verdict():
    assert set(ALLOWED_VERDICTS) == _ALLOWED_VERDICTS | {"ma"}
    assert all("OK" in allowed for allowed in ALLOWED_VERDICTS.values())


def test_verdicts_checked_against_solution_names(tmp_path):
    problem_dir = _problem(
        tmp_path,
        {
            "ma_cpp_sum_draft.cpp": OK_CPP,
            "ok_py_wrong_draft.py": WA_PY,
            "wa_py_minus_draft.py": WA_PY,
            "wa_py_crash_draft.py": RE_PY,
            "re_py_crash_draft.py": RE_PY,
            "readme.txt": "not a solution\n",
        },
    )
    (problem_dir / "solutions" / "ok_py_old_draft.py.removed").write_text(WA_PY, encoding="utf-8")

    result = run_solutions(problem_dir)
    solutions = _by_name(result)

    assert "ok_py_old_draft.py.removed" not in solutions
    assert [t.verdict for t in solutions["ma_cpp_sum_draft.cpp"].tests] == ["OK", "OK"]
    assert not solutions["ma_cpp_sum_draft.cpp"].failed
    assert solutions["ok_py_wrong_draft.py"].failed
    assert not solutions["wa_py_minus_draft.py"].failed
    assert [t.verdict for t in solutions["wa_py_crash_draft.py"].tests] == ["RE", "RE"]
    assert solutions["wa_py_crash_draft.py"].failed
    assert not solutions["re_py_crash_draft.py"].failed
    assert solutions["readme.txt"].error
    assert result.failed
    assert "checker std::ncmp.cpp" in result.notes
    unexpected = _group(result, "unexpected verdicts")
    assert "  example_1: WA, expected OK for 'ok'" in unexpected
    assert "  example_1: RE, expected OK, WA for 'wa'" in unexpected
    assert any(line.startswith("readme.txt: ") for line in _group(result, "not run"))
    assert any(
        line.startswith("wa_py_minus_draft.py: ") for line in _group(result, "expected verdicts")
    )


def test_time_limit_from_limits_yaml(tmp_path):
    problem_dir = _problem(
        tmp_path,
        {"ok_py_slow_draft.py": SLOW_PY, "tl_py_slow_draft.py": SLOW_PY},
        examples=[("1 2\n", "3\n")],
        time_limit=0.5,
    )

    solutions = _by_name(run_solutions(problem_dir))

    assert [t.verdict for t in solutions["tl_py_slow_draft.py"].tests] == ["TL"]
    assert not solutions["tl_py_slow_draft.py"].failed
    assert solutions["ok_py_slow_draft.py"].failed


def test_missing_outputs_come_from_main_solution(tmp_path):
    problem_dir = _problem(
        tmp_path,
        {
            "ma_py_sum_draft.py": OK_PY,
            "wa_py_minus_draft.py": WA_PY,
            "ok_py_wrong_draft.py": WA_PY,
        },
        examples=[("1 2\n", None), ("10 20\n", "30\n")],
    )

    result = run_solutions(problem_dir)

    assert (
        "expected outputs for example_1: from the main solution ma_py_sum_draft.py" in result.notes
    )
    assert [t.verdict for t in _by_name(result)["ok_py_wrong_draft.py"].tests] == ["WA", "WA"]


def test_wrong_output_in_spec_is_reported(tmp_path):
    problem_dir = _problem(
        tmp_path,
        {"ok_py_a_draft.py": OK_PY, "ok_py_b_draft.py": OK_PY},
        examples=[("1 2\n", "4\n"), ("10 20\n", "30\n")],
    )

    result = run_solutions(problem_dir)

    assert (
        "example_1: all ok solutions get WA — check the expected output in the spec"
        in result.errors
    )


def test_validator_rejecting_example(tmp_path):
    problem_dir = _problem(
        tmp_path, {"ma_py_sum_draft.py": OK_PY}, examples=[("1 2\n", "3\n"), ("0 2\n", "2\n")]
    )
    (problem_dir / "validator.cpp").write_text(VALIDATOR_CPP, encoding="utf-8")

    result = run_solutions(problem_dir)

    rejected = [e for e in result.errors if e.startswith("validator.cpp rejects")]
    assert len(rejected) == 1 and "example_2" in rejected[0]


@pytest.mark.parametrize(
    "checker, message",
    [
        ({"standard": "nosuchcmp", "custom_needed": False}, "unknown standard checker 'nosuchcmp'"),
        ({"standard": None, "custom_needed": False}, "checker.standard is not set"),
        ({"standard": None, "custom_needed": True}, "there is no checker.cpp"),
    ],
)
def test_checker_problems_stop_solution_runs(tmp_path, checker, message):
    problem_dir = _problem(tmp_path, {"ma_py_sum_draft.py": OK_PY}, checker=checker)

    result = run_solutions(problem_dir)

    assert result.solutions == []
    assert any(message in error for error in result.errors)


# A synthetic interactive problem: the interactor reports n, the solution answers 2n,
# the interactor confirms "ok", the solution reads the confirmation and exits.
INTERACTOR_CPP = (
    '#include "testlib.h"\n'
    "#include <iostream>\n"
    "int main(int argc, char* argv[]) {\n"
    "    registerInteraction(argc, argv);\n"
    "    int n = inf.readInt();\n"
    "    std::cout << n << std::endl;\n"
    '    int reply = ouf.readInt(-1000000, 1000000, "reply");\n'
    '    if (reply != 2 * n) quitf(_wa, "expected %d, got %d", 2 * n, reply);\n'
    '    std::cout << "ok" << std::endl;\n'
    "    tout << reply << std::endl;\n"
    '    quitf(_ok, "reply %d", reply);\n'
    "}\n"
)
INTERACTIVE_OK_PY = "import sys\nn = int(input())\nprint(2 * n, flush=True)\nsys.stdin.readline()\n"
INTERACTIVE_WA_PY = "import sys\nn = int(input())\nprint(n, flush=True)\nsys.stdin.readline()\n"
INTERACTIVE_NOFLUSH_PY = "import sys\nn = int(input())\nprint(2 * n)\nsys.stdin.readline()\n"
INTERACTIVE_RE_PY = "import sys\nn = int(input())\nprint(2 * n, flush=True)\nsys.stdin.readline()\nraise SystemExit(1)\n"


def _interactive_problem(
    tmp_path: Path, solutions: dict[str, str], *, interactor: bool = True
) -> Path:
    problem_dir = _problem(
        tmp_path,
        solutions,
        # The solution's lines in the dialogue, not the answer: the checker doesn't see them.
        examples=[("5\n", "10\n\n")],
        checker={"standard": "wcmp", "custom_needed": False},
        extra_spec={"interactor": {"behavior_notes": "synthetic"}},
    )
    if interactor:
        (problem_dir / "interactor.cpp").write_text(INTERACTOR_CPP, encoding="utf-8")
    return problem_dir


def test_interactive_verdicts(tmp_path):
    problem_dir = _interactive_problem(
        tmp_path,
        {
            "ma_py_sum_draft.py": INTERACTIVE_OK_PY,
            "wa_py_echo_draft.py": INTERACTIVE_WA_PY,
            "il_py_noflush_draft.py": INTERACTIVE_NOFLUSH_PY,
            "re_py_exit_draft.py": INTERACTIVE_RE_PY,
            "ok_py_wrong_draft.py": INTERACTIVE_WA_PY,
        },
    )

    result = run_solutions(problem_dir)
    verdicts = {s.name: [t.verdict for t in s.tests] for s in result.solutions}

    assert verdicts == {
        "il_py_noflush_draft.py": ["IL"],
        "ma_py_sum_draft.py": ["OK"],
        "ok_py_wrong_draft.py": ["WA"],
        "re_py_exit_draft.py": ["RE"],
        "wa_py_echo_draft.py": ["WA"],
    }
    assert "expected outputs: tout of the main solution ma_py_sum_draft.py" in result.notes
    assert [s.name for s in result.solutions if s.failed] == ["ok_py_wrong_draft.py"]
    assert "expected 10, got 5" in _by_name(result)["ok_py_wrong_draft.py"].tests[0].comment
    assert result.warnings == [
        "wa_py_echo_draft.py: WA on example_1 — a wa should pass the statement's examples "
        "(solutions.md)"
    ]


def test_interactive_problem_without_interactor(tmp_path):
    problem_dir = _interactive_problem(
        tmp_path, {"ma_py_sum_draft.py": INTERACTIVE_OK_PY}, interactor=False
    )

    result = run_solutions(problem_dir)

    assert result.solutions == []
    assert any("without interactor.cpp" in error for error in result.errors)


def _write_statement_io(problem_dir: Path, number: int, **files: str) -> None:
    examples_dir = problem_dir / "statement" / "examples"
    for field, text in files.items():
        (examples_dir / f"example_{number}.{field}_for_statement.txt").write_text(
            text, encoding="utf-8"
        )


def _statement_io_errors(result) -> list[str]:
    return [e for e in result.errors if "input/output for statements" in e]


def test_statement_io_of_plain_problem_is_validated_and_checked(tmp_path):
    problem_dir = _problem(tmp_path, {"ma_py_sum_draft.py": OK_PY})
    (problem_dir / "validator.cpp").write_text(VALIDATOR_CPP, encoding="utf-8")
    # Its own input and a correct output for it.
    _write_statement_io(problem_dir, 1, input="5 6\n", output="11\n")
    # Only the output — wrong for the test's input (10 20).
    _write_statement_io(problem_dir, 2, output="31\n")

    result = run_solutions(problem_dir)

    assert "validator.cpp accepts all 2 example(s) and 1 input(s) for statements" in result.notes
    assert "example_1 input/output for statements: OK" in result.notes
    [error] = _statement_io_errors(result)
    assert error.startswith("example_2 input/output for statements: checker says WA")


def test_statement_input_rejected_by_validator(tmp_path):
    problem_dir = _problem(tmp_path, {"ma_py_sum_draft.py": OK_PY})
    (problem_dir / "validator.cpp").write_text(VALIDATOR_CPP, encoding="utf-8")
    # The example's answer (3) doesn't fit its own input — an error too.
    _write_statement_io(problem_dir, 1, input="0 4\n")

    result = run_solutions(problem_dir)

    assert any(
        e.startswith("validator.cpp rejects example_1 input for statements") for e in result.errors
    )
    [error] = _statement_io_errors(result)
    assert "checker says WA" in error


def test_interactive_dialogue_is_replayed(tmp_path):
    problem_dir = _interactive_problem(tmp_path, {"ma_py_sum_draft.py": INTERACTIVE_OK_PY})
    examples_dir = problem_dir / "statement" / "examples"
    (examples_dir / "example_2.txt").write_text("7\n", encoding="utf-8")
    (examples_dir / "example_3.txt").write_text("8\n", encoding="utf-8")
    _write_statement_io(problem_dir, 1, input="5\n\nok\n", output="\n10\n\n")
    # The interactor's lines in the statement aren't what it answers.
    _write_statement_io(problem_dir, 2, input="7\n\nyes\n", output="\n14\n\n")
    # The solution in the statement is wrong — the interactor doesn't accept it.
    _write_statement_io(problem_dir, 3, output="\n8\n")

    result = run_solutions(problem_dir)

    assert "example_1 input/output for statements: OK" in result.notes
    errors = _statement_io_errors(result)
    assert len(errors) == 2
    assert errors[0].startswith("example_2") and "interactor answers differ" in errors[0]
    assert errors[1].startswith("example_3") and "the interactor says WA" in errors[1]


def test_java_class_name():
    assert _java_class_name(OK_JAVA) == "Solution"
    assert _java_class_name("import x;\nclass Main {\n}\n") == "Main"
    assert _java_class_name("public final class Fast {}\n") == "Fast"
    assert _java_class_name("// no classes\n") is None


@pytest.mark.skipif(shutil.which("java") is None, reason="java is not installed")
def test_java_solution_compiled_under_its_class_name(tmp_path):
    problem_dir = _problem(tmp_path, {"ma_java_sum_draft.java": OK_JAVA})

    solution = _by_name(run_solutions(problem_dir))["ma_java_sum_draft.java"]

    assert solution.error is None
    assert [t.verdict for t in solution.tests] == ["OK", "OK"]


def test_slow_non_tl_solutions_are_warned(tmp_path):
    problem_dir = _problem(
        tmp_path,
        {
            "ok_py_slow_draft.py": SLOW_PY,
            "tl_ok_py_slow_draft.py": SLOW_PY,
            "tl_py_slow_draft.py": SLOW_PY,
        },
        examples=[("1 2\n", "3\n")],
        time_limit=2,
    )

    result = run_solutions(problem_dir)

    assert not result.failed
    warned = sorted(line.split(":")[0] for line in result.warnings)
    assert warned == ["ok_py_slow_draft.py", "tl_ok_py_slow_draft.py"]
    assert "more than 0.5 of TL 2s" in result.warnings[0]


def test_local_run_prints_progress_and_groups(tmp_path, capsys):
    _problem(tmp_path, {"ma_py_sum_draft.py": OK_PY, "ok_py_wrong_draft.py": WA_PY})

    rc = cli.main(["--base-dir", str(tmp_path), f"problems/{PROBLEM_ID}", "local", "run"])

    out = capsys.readouterr().out
    assert rc == 1
    assert "running ma_py_sum_draft.py\nrunning ok_py_wrong_draft.py\n" in out
    assert out.index("=== expected verdicts ===") < out.index("=== unexpected verdicts ===")
    assert "\nok_py_wrong_draft.py: WA" in out.split("=== unexpected verdicts ===")[1]


def test_local_check_does_not_run_solutions(tmp_path, capsys):
    _problem(tmp_path, {"ok_py_wrong_draft.py": WA_PY})

    assert cli.main(["--base-dir", str(tmp_path), f"problems/{PROBLEM_ID}", "local", "check"]) == 0
    assert "running" not in capsys.readouterr().out


# A synthetic generator: prints its arguments in one line separated by spaces.
GEN_PAIR_CPP = (
    "#include <iostream>\n"
    'int main(int argc, char** argv) { std::cout << argv[1] << " " << argv[2] << "\\n"; }\n'
)
# Correct everywhere except the input with a = 7: the examples (1 2, 10 20) don't see this.
WA_ON_SEVEN_PY = "a, b = map(int, input().split())\nprint(a + b + (1 if a == 7 else 0))\n"


def _full_problem(tmp_path: Path, solutions: dict[str, str], script: str, **kwargs) -> Path:
    if shutil.which("java") is None:
        pytest.skip("java not found")
    problem_dir = _problem(tmp_path, solutions, **kwargs)
    (problem_dir / "generators").mkdir()
    (problem_dir / "generators" / "gen_pair.cpp").write_text(GEN_PAIR_CPP, encoding="utf-8")
    (problem_dir / "test_script").write_text(script, encoding="utf-8")
    return problem_dir


def test_full_wa_caught_by_generated_test_stops_there(tmp_path):
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "wa_py_seven_draft.py": WA_ON_SEVEN_PY},
        "gen_pair 7 1 > $\ngen_pair 7 2 > $\n",
    )
    result = run_solutions(problem_dir, full=True)
    assert not result.failed
    wa = _by_name(result)["wa_py_seven_draft.py"]
    # Two examples, then the very first generated one — and stop.
    assert [t.verdict for t in wa.tests] == ["OK", "OK", "WA"]
    assert wa.stopped_early
    assert wa.tests[-1].command == "gen_pair 7 1"
    assert len(_by_name(result)["ma_py_sum_draft.py"].tests) == 4


def test_full_wa_not_caught_by_any_test_fails(tmp_path):
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "wa_py_seven_draft.py": WA_ON_SEVEN_PY},
        "gen_pair 3 1 > $\n",
    )
    result = run_solutions(problem_dir, full=True)
    assert result.failed
    unexpected = dict((title, lines) for title, lines, _ in result.groups())["unexpected verdicts"]
    assert any("never got WA: no test catches it" in line for line in unexpected)


def test_without_full_wa_passing_everything_is_fine(tmp_path):
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "wa_py_seven_draft.py": WA_ON_SEVEN_PY},
        "gen_pair 7 1 > $\n",
    )
    result = run_solutions(problem_dir)
    assert not result.failed
    assert len(_by_name(result)["wa_py_seven_draft.py"].tests) == 2


def test_full_wa_caught_on_example_still_runs_generated_tests(tmp_path):
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "wa_py_minus_draft.py": WA_PY},
        "gen_pair 3 1 > $\n",
    )
    wa = _by_name(run_solutions(problem_dir, full=True))["wa_py_minus_draft.py"]
    assert [t.verdict for t in wa.tests] == ["WA", "WA", "WA"]
    assert wa.stopped_early
    assert wa.status == STATUS_EXPECTED


def test_wa_failing_an_example_is_a_warning(tmp_path):
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "wa_py_minus_draft.py": WA_PY},
        "gen_pair 3 1 > $\n",
    )
    for full in (False, True):
        result = run_solutions(problem_dir, full=full)
        assert not result.failed
        assert any(
            line.startswith("wa_py_minus_draft.py: WA on example_1") for line in result.warnings
        ), result.warnings


def test_full_wa_caught_only_on_examples_survives_with_a_warning(tmp_path):
    # a - b == a + b with b = 0: the generated test doesn't catch the mistake.
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "wa_py_minus_draft.py": WA_PY},
        "gen_pair 3 0 > $\n",
    )
    result = run_solutions(problem_dir, full=True)
    wa = _by_name(result)["wa_py_minus_draft.py"]
    assert wa.status == STATUS_SURVIVED
    assert not wa.stopped_early
    assert not result.failed
    assert any("got WA only on examples" in line for line in result.warnings)


def test_full_summary(tmp_path):
    problem_dir = _full_problem(
        tmp_path,
        {
            "ma_py_sum_draft.py": OK_PY,
            "wa_py_seven_draft.py": WA_ON_SEVEN_PY,
            "wa_py_minus_draft.py": WA_PY,
        },
        "gen_pair 7 0 > $\n",
    )
    summary = run_solutions(problem_dir, full=True).summary()
    assert summary["full"] is True
    assert summary["memory_limit_mb"] == 256
    solutions = {s["name"]: s for s in summary["solutions"]}
    assert solutions["ma_py_sum_draft.py"]["status"] == STATUS_EXPECTED
    caught = solutions["wa_py_seven_draft.py"]
    assert caught["status"] == STATUS_EXPECTED
    assert caught["caught_by"]["command"] == "gen_pair 7 0"
    assert caught["caught_by"]["verdict"] == "WA"
    survived = solutions["wa_py_minus_draft.py"]
    assert survived["status"] == STATUS_SURVIVED
    assert survived["caught_by"] is None
    assert survived["caught_on_example"] is True
    yaml.safe_dump(summary)


@pytest.mark.parametrize(
    ("seconds", "run"),
    [
        # Goes on after a borderline test and stops at one clearly over the TL.
        ({1: 2.5, 2: 3.5, 3: 9.0}, [2.5, 3.5]),
        ({1: 3.5, 2: 2.5, 3: 9.0}, [3.5]),
    ],
)
def test_a_borderline_test_does_not_stop_the_solution(tmp_path, monkeypatch, seconds, run):
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "tl_py_brute_draft.py": OK_PY},
        "gen_pair 1 1 > $\ngen_pair 2 1 > $\ngen_pair 3 1 > $\n",
    )
    (problem_dir / "limits.yaml").write_text(
        "time_limit_seconds: 2\nmemory_limit_mb: 256\n", encoding="utf-8"
    )
    real = solutions_run._run_test
    times = iter(seconds.values())

    def fake(program, checker, test, *args):
        outcome = real(program, checker, test, *args)
        if program.command[-1].endswith("tl_py_brute_draft.py") and test.name.startswith("test"):
            return Outcome(test.name, "TL", next(times))
        return outcome

    monkeypatch.setattr(solutions_run, "_run_test", fake)
    slow = _by_name(run_solutions(problem_dir, full=True))["tl_py_brute_draft.py"]
    assert [t.seconds for t in slow.tests if t.generated] == run


def test_summary_without_full_has_no_survivors(tmp_path):
    problem_dir = _problem(
        tmp_path, {"ma_py_sum_draft.py": OK_PY, "wa_py_seven_draft.py": WA_ON_SEVEN_PY}
    )
    summary = run_solutions(problem_dir).summary()
    assert summary["full"] is False
    assert {s["status"] for s in summary["solutions"]} == {STATUS_EXPECTED}


# Touches 128 MB: over an ML of 64 MB.
GREEDY_CPP = (
    "#include <iostream>\n#include <vector>\n"
    "int main() { long long a, b; std::cin >> a >> b;\n"
    "  std::vector<char> v(128 << 20, 1); std::cout << a + b + v[a] - 1 << '\\n'; }\n"
)


def test_memory_over_the_cap_is_a_runtime_error(tmp_path):
    problem_dir = _problem(
        tmp_path,
        {
            "ma_py_sum_draft.py": OK_PY,
            "ok_cpp_greedy_draft.cpp": GREEDY_CPP,
            "ml_cpp_greedy_draft.cpp": GREEDY_CPP,
            "tl_ml_cpp_greedy_draft.cpp": GREEDY_CPP,
        },
        memory_limit_mb=64,
    )
    result = run_solutions(problem_dir)
    solutions = _by_name(result)
    greedy_ok = solutions["ok_cpp_greedy_draft.cpp"]
    assert {t.verdict for t in greedy_ok.tests} == {"RE"}
    assert "capped at 128 MB" in greedy_ok.tests[0].comment
    assert not solutions["ml_cpp_greedy_draft.cpp"].failed
    assert not solutions["tl_ml_cpp_greedy_draft.cpp"].failed
    assert not solutions["ma_py_sum_draft.py"].failed


def test_full_ok_failing_generated_test_reports_its_command(tmp_path):
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "ok_py_other_draft.py": WA_ON_SEVEN_PY},
        "gen_pair 3 1 > $\ngen_pair 7 1 > $\n",
    )
    result = run_solutions(problem_dir, full=True)
    assert result.failed
    unexpected = dict((title, lines) for title, lines, _ in result.groups())["unexpected verdicts"]
    assert "    gen_pair 7 1" in unexpected


def test_full_tl_never_reached_is_only_a_warning(tmp_path):
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "tl_py_fast_draft.py": OK_PY},
        "gen_pair 3 1 > $\n",
    )
    result = run_solutions(problem_dir, full=True)
    assert not result.failed
    assert any("never got TL" in line for line in result.warnings)


def test_full_tl_ml_never_reached_is_only_a_warning(tmp_path):
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "tl_ml_py_fast_draft.py": OK_PY},
        "gen_pair 3 1 > $\n",
    )
    result = run_solutions(problem_dir, full=True)
    assert not result.failed
    assert _by_name(result)["tl_ml_py_fast_draft.py"].required == {"TL", "RE"}
    assert any("never got RE/TL" in line for line in result.warnings)


def test_full_generated_tests_without_ok_solution_is_an_error(tmp_path):
    problem_dir = _full_problem(tmp_path, {"wa_py_minus_draft.py": WA_PY}, "gen_pair 3 1 > $\n")
    result = run_solutions(problem_dir, full=True)
    assert any("no ok solution" in error for error in result.errors)


def test_full_validator_runs_on_generated_tests(tmp_path):
    problem_dir = _full_problem(tmp_path, {"ma_py_sum_draft.py": OK_PY}, "gen_pair 500 1 > $\n")
    (problem_dir / "validator.cpp").write_text(VALIDATOR_CPP, encoding="utf-8")
    result = run_solutions(problem_dir, full=True)
    assert any("rejects test 3" in error for error in result.errors)


def test_runs_are_summarized_on_many_tests(tmp_path):
    script = "".join(f"gen_pair {i} 1 > $\n" for i in range(1, 11))
    problem_dir = _full_problem(tmp_path, {"ma_py_sum_draft.py": OK_PY}, script)
    result = run_solutions(problem_dir, full=True)
    assert "OK x12, max " in _by_name(result)["ma_py_sum_draft.py"].runs


def test_local_run_full_flag_reaches_generated_tests(tmp_path, capsys):
    _full_problem(tmp_path, {"ma_py_sum_draft.py": OK_PY}, "gen_pair 3 1 > $\n")
    rc = cli.main(["--base-dir", str(tmp_path), f"problems/{PROBLEM_ID}", "local", "run", "--full"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "tests: 1 (1 generated" in out


def test_crashed_process_is_timed_by_cpu():
    # Killed by a signal: the elapsed time includes the crash handler.
    assert not _over_time(1.6, 0.05, -6, 1.0)
    assert _over_time(1.6, 1.2, -6, 1.0)
    assert _over_time(1.6, 0.05, 1, 1.0)
    assert not _over_time(0.5, 0.5, 0, 1.0)


def test_only_runs_the_named_solutions_and_main(tmp_path):
    problem_dir = _problem(
        tmp_path,
        {
            "ma_py_sum_draft.py": OK_PY,
            "wa_py_minus_draft.py": WA_PY,
            "re_py_exit_draft.py": RE_PY,
        },
    )
    result = run_solutions(problem_dir, only={"re_py_exit_draft.py"})
    assert sorted(_by_name(result)) == ["ma_py_sum_draft.py", "re_py_exit_draft.py"]


GROUPS_CONSTRAINTS = (
    "test_groups:\n"
    '  - name: "1"\n    points: 30\n    dependencies: []\n'
    '  - name: "2"\n    points: 30\n    dependencies: ["1"]\n'
    '  - name: "3"\n    points: 40\n    dependencies: ["2"]\n'
)
GROUPS_SCRIPT = (
    "gen_pair 1 2 -group=1 > $\n"
    "gen_pair 7 1 -group=2 > $\n"
    "gen_pair 7 2 -group=2 > $\n"
    "gen_pair 3 3 -group=3 > $\n"
)


def test_full_with_test_groups_reports_groups_and_points(tmp_path):
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "wa_py_seven_draft.py": WA_ON_SEVEN_PY},
        GROUPS_SCRIPT,
    )
    (problem_dir / "authoring" / "constraints.yaml").write_text(
        GROUPS_CONSTRAINTS, encoding="utf-8"
    )
    result = run_solutions(problem_dir, full=True)
    assert not result.failed
    solutions = _by_name(result)
    assert solutions["ma_py_sum_draft.py"].points == 100
    wa = solutions["wa_py_seven_draft.py"]
    # The second test of group 2 is skipped, group 3 is still run.
    assert [(t.test, t.verdict) for t in wa.tests if t.generated] == [
        ("test 3", "OK"),
        ("test 4", "WA"),
        ("test 6", "OK"),
    ]
    assert wa.skipped_in_groups and not wa.stopped_early
    assert wa.points == 30
    assert wa.group_line == "points 30/100: 1 OK, 2 WA on test 4, 3 OK, no points (depends on 2)"
    assert "  " + wa.group_line in _group(result, "expected verdicts")
    summary = {s["name"]: s for s in result.summary()["solutions"]}["wa_py_seven_draft.py"]
    assert summary["points"] == 30
    assert [g["passed"] for g in summary["groups"]] == [True, False, True]
    assert summary["groups"][1]["failed_on"] == {"test": "test 4", "verdict": "WA"}


def test_full_runs_an_each_test_group_whole(tmp_path):
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "wa_py_seven_draft.py": WA_ON_SEVEN_PY},
        GROUPS_SCRIPT,
    )
    (problem_dir / "authoring" / "constraints.yaml").write_text(
        GROUPS_CONSTRAINTS.replace('["1"]\n', '["1"]\n    points_policy: each_test\n'),
        encoding="utf-8",
    )
    result = run_solutions(problem_dir, full=True)
    wa = _by_name(result)["wa_py_seven_draft.py"]
    # Group 2 (each_test, 2 tests of 15 points): both tests are run, both fail.
    assert [(t.test, t.verdict) for t in wa.tests if t.generated] == [
        ("test 3", "OK"),
        ("test 4", "WA"),
        ("test 5", "WA"),
        ("test 6", "OK"),
    ]
    assert wa.points == 30
    assert wa.group_line.startswith("points 30/100: 1 OK, 2 0/2 OK, first WA on test 4")


def test_without_test_groups_there_are_no_points(tmp_path):
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "wa_py_seven_draft.py": WA_ON_SEVEN_PY},
        "gen_pair 7 1 > $\n",
    )
    result = run_solutions(problem_dir, full=True)
    wa = _by_name(result)["wa_py_seven_draft.py"]
    assert wa.points is None and wa.group_line is None
    summary = {s["name"]: s for s in result.summary()["solutions"]}
    assert summary["wa_py_seven_draft.py"]["groups"] is None


def test_full_compares_groups_with_the_spec_item_of_the_solution(tmp_path):
    marker = "# spec: solutions.known_wrong_approaches[0]\n"
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "wa_py_seven_draft.py": marker + WA_ON_SEVEN_PY},
        GROUPS_SCRIPT,
        extra_spec={"solutions": {"known_wrong_approaches": ["wa (py) [1, 2]: wrong on seven"]}},
    )
    (problem_dir / "authoring" / "constraints.yaml").write_text(
        GROUPS_CONSTRAINTS, encoding="utf-8"
    )
    result = run_solutions(problem_dir, full=True)
    wa = _by_name(result)["wa_py_seven_draft.py"]
    assert wa.spec_item == 0
    assert wa.group_mismatches == [
        "group 2: WA on test 4, solutions.known_wrong_approaches[0] says it passes the group"
    ]
    assert result.failed
    summary = {s["name"]: s for s in result.summary()["solutions"]}["wa_py_seven_draft.py"]
    assert summary["status"] == "unexpected"
    assert any("passes group 3" in w for w in result.warnings)


def test_full_compares_groups_with_the_passes_groups_comment(tmp_path):
    comment = "# passes groups: [1-2]\n"
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "wa_py_seven_draft.py": comment + WA_ON_SEVEN_PY},
        GROUPS_SCRIPT,
    )
    (problem_dir / "authoring" / "constraints.yaml").write_text(
        GROUPS_CONSTRAINTS, encoding="utf-8"
    )
    result = run_solutions(problem_dir, full=True)
    wa = _by_name(result)["wa_py_seven_draft.py"]
    assert wa.spec_item is None
    assert wa.group_mismatches == [
        "group 2: WA on test 4, its 'passes groups' comment says it passes the group"
    ]
    assert result.failed
    # A group it passes but doesn't name: no test of the group catches it.
    assert wa.uncaught_groups == ["3"]


def test_a_malformed_passes_groups_comment_is_a_warning(tmp_path):
    comment = "# passes groups: [two]\n"
    problem_dir = _full_problem(
        tmp_path,
        {"ma_py_sum_draft.py": OK_PY, "wa_py_seven_draft.py": comment + WA_ON_SEVEN_PY},
        GROUPS_SCRIPT,
    )
    (problem_dir / "authoring" / "constraints.yaml").write_text(
        GROUPS_CONSTRAINTS, encoding="utf-8"
    )
    result = run_solutions(problem_dir, full=True)
    wa = _by_name(result)["wa_py_seven_draft.py"]
    assert wa.uncaught_groups == [] and not result.failed
    assert any("isn't a list of group numbers" in w for w in result.warnings)
