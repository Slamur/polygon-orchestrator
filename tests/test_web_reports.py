"""The step reports on the pages of the web UI (`orchestrator/web/reports.py`)."""

import pytest

pytest.importorskip("fastapi", reason="the web UI's extra isn't installed")

from test_cascade import problems_dir, spec_file  # noqa: F401
from test_web import client  # noqa: F401

from orchestrator.llm_report import write_step_report
from orchestrator.pipeline import StepOutcome
from orchestrator.web.reports import parse_inline, parse_report, report_files


@pytest.fixture
def problem_dir(problems_dir):  # noqa: F811
    """A problem with a report of a step that changed a file, written by the orchestrator."""
    problem = problems_dir / "p1"
    path = problem / "validator.cpp"
    backup = problem / ".llm_backup" / "t"
    backup.mkdir(parents=True)
    (backup / "validator.cpp").write_text("int a;\n-- x\n", encoding="utf-8")
    path.write_text("int b;\n<script>\n", encoding="utf-8")
    outcome = StepOutcome(
        "constraints_pick",
        "proposed",
        "regenerated",
        notes=[
            {"field": "limits.n", "kind": "proposed", "explanation": "take `n <= 5`\n<b>why</b>"}
        ],
        artifact_paths={"validator.cpp": path},
        backup_dir=backup,
    )
    write_step_report(problem, outcome, status_label="proposed", command_line="problems/p1 llm")
    return problem


def _get(client, name, address="problems/p1"):  # noqa: F811
    return client.get(f"/report/{address}", params={"name": name})


def test_report_page_shows_the_notes_and_the_diff(client, problem_dir):  # noqa: F811
    page = _get(client, "constraints_pick").text

    assert "<strong>limits.n</strong>" in page
    assert "<code>n &lt;= 5</code>" in page
    assert '<span class="line add">+int b;' in page
    assert '<span class="line del">-int a;' in page
    assert "+2</span>" in page and "−2</span>" in page


def test_text_of_a_report_is_never_markup(client, problem_dir):  # noqa: F811
    page = _get(client, "constraints_pick").text

    assert "&lt;b&gt;why&lt;/b&gt;" in page
    assert "+&lt;script&gt;" in page
    assert "<b>" not in page and "<script>" not in page


@pytest.mark.parametrize(
    "name", ["nope", "../authoring/spec", "../../p1/llm_reports/constraints_pick", "/etc/passwd"]
)
def test_only_the_listed_reports_open(client, problem_dir, name):  # noqa: F811
    assert _get(client, name).status_code == 404


def test_link_out_of_the_reports_is_not_listed(problem_dir, tmp_path):
    secret = tmp_path / "secret.md"
    secret.write_text("x", encoding="utf-8")
    (problem_dir / "llm_reports" / "link.md").symlink_to(secret)

    assert "link" not in report_files(problem_dir)


def test_problem_page_links_the_reports(client, problem_dir):  # noqa: F811
    lens = problem_dir / "llm_reports" / "spec_critic" / "limits.md"
    lens.parent.mkdir()
    lens.write_text("# limits\n", encoding="utf-8")

    page = client.get("/problem/problems/p1").text

    row = page[page.index('<tr id="constraints_pick"') :].split("</tr>")[0]
    assert "/report/problems/p1?name=constraints_pick" in row
    assert "Other reports" in page and "?name=spec_critic/limits" in page
    assert _get(client, "spec_critic/limits").status_code == 200


def test_changed_line_that_looks_like_a_file_name_is_a_change():
    report = "```diff\n--- a\n+++ a\n@@ -1 +1 @@\n--- x\n+++ y\n z\n```\n"

    (block,) = parse_report(report)

    assert [css for css, _ in block.lines] == ["meta", "meta", "meta", "del", "add", ""]


def test_indented_code_and_nested_items():
    blocks = parse_report("- **a** — b\n  more\n  - c\n\n  ```yaml\n  k: v\n    x: 1\n  ```\ntext")

    assert [(b.kind, b.level) for b in blocks] == [
        ("item", 0),
        ("item", 1),
        ("code", 0),
        ("text", 0),
    ]
    assert blocks[2].lines == [("", "k: v"), ("", "  x: 1")]


def test_a_cut_report_is_still_shown():
    blocks = parse_report("<details><summary><code>a</code></summary>\n\n```diff\n@@ @@\n+x")

    assert (blocks[0].kind, blocks[0].added) == ("file", 1)


def test_inline_links_show_the_name():
    spans = parse_inline("- see [a/b.cpp](<../a/b.cpp>), 2 * 3 ** 4")

    assert [(s.text, s.kind) for s in spans] == [
        ("- see ", ""),
        ("a/b.cpp", "code"),
        (", 2 * 3 ** 4", ""),
    ]
