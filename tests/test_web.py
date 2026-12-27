"""The web UI (`orchestrator/web/`): view only, for this machine only."""

import re
from pathlib import Path

import pytest

pytest.importorskip("fastapi", reason="the web UI's extra isn't installed")

from fastapi.testclient import TestClient
from test_cascade import _edit_spec, problems_dir, spec_file  # noqa: F401
from test_problem_state import _files

from orchestrator.pipeline import StepStatus
from orchestrator.polygon.state import PolygonState, save_polygon_state
from orchestrator.problem_state import LlmState
from orchestrator.web import main, views
from orchestrator.web.app import create_app

REPO_ROOT = Path(__file__).parent.parent


@pytest.fixture
def client(problems_dir):  # noqa: F811
    app = create_app(
        base_dir=problems_dir.parent,
        prompts_dir=REPO_ROOT / "prompts",
        templates_dir=REPO_ROOT / "templates",
    )
    return TestClient(app, base_url="http://127.0.0.1")


def test_list_shows_the_problems_and_loads_their_summaries_later(client):
    page = client.get("/")

    assert page.status_code == 200
    assert 'data-load="/summary/problems/p1"' in page.text
    assert "up to date" not in page.text


def test_summary_of_an_up_to_date_problem(client):
    page = client.get("/summary/problems/p1").text

    assert "up to date" in page
    assert "not linked" in page


def test_summary_names_the_calls_of_the_next_run(client, problems_dir):  # noqa: F811
    _edit_spec(problems_dir, "N = 1 (the minimal case)", "N = 2")

    page = client.get("/summary/problems/p1").text

    assert "to run: 1" in page
    assert "1 medium" in page


def test_summary_of_an_invalid_spec_is_escaped(client, problems_dir):  # noqa: F811
    path = problems_dir / "p1" / "authoring" / "spec.yaml"
    path.write_text("problem_id: '<b>x</b>'\n", encoding="utf-8")

    page = client.get("/summary/problems/p1").text

    assert "spec error" in page
    assert "<b>" not in page


def test_problem_of_the_old_layout_is_not_moved(client, problems_dir):  # noqa: F811
    authoring = problems_dir / "p1" / "authoring"
    (authoring / "spec.yaml").rename(problems_dir / "p1" / "spec.yaml")

    assert "old layout" in client.get("/summary/problems/p1").text
    assert (problems_dir / "p1" / "spec.yaml").is_file()


def test_linked_problem_shows_what_is_not_pushed(client, problems_dir):  # noqa: F811
    save_polygon_state(
        "p1",
        PolygonState(problem_id="p1", polygon_id=1, created_at="2026-01-01T00:00:00Z"),
        problems_dir=problems_dir,
    )

    page = client.get("/summary/problems/p1").text

    assert re.search(r"to push: \d+", page)
    assert "upload_statement" in page


def test_viewing_changes_no_file(client, problems_dir):  # noqa: F811
    before = _files(problems_dir)

    client.get("/")
    client.get("/summary/problems/p1")

    assert _files(problems_dir) == before


@pytest.mark.parametrize(
    "address", ["problems/nope", "elsewhere/p1", "problems/%2e%2e/problems/p1", "problems"]
)
def test_unknown_address_is_not_found(client, address):
    assert client.get(f"/summary/{address}").status_code == 404


def test_foreign_host_is_refused(client):
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/", headers={"Host": "localhost:8765"}).status_code == 200


def test_pages_load_nothing_from_elsewhere(client):
    page = client.get("/")

    assert "default-src 'none'" in page.headers["Content-Security-Policy"]
    assert "//" not in re.sub(r"<!doctype html>", "", page.text)
    assert client.get("/static/load.js").status_code == 200
    assert client.get("/static/style.css").status_code == 200


def _summary(*statuses):
    return views.llm_summary(LlmState(statuses=[StepStatus(*status) for status in statuses]))


def test_step_blocked_by_one_that_runs_only_waits():
    summary = _summary(("statement_draft", "stale"), ("constraints_pick", "blocked"))

    assert (summary.tone, summary.text) == (views.TONE_RUN, "to run: 2")


def test_step_blocked_by_nothing_that_runs_needs_the_author():
    summary = _summary(("statement_draft", "cache hit"), ("constraints_pick", "blocked"))

    assert (summary.tone, summary.detail) == (views.TONE_BAD, "constraints_pick: blocked")


def test_cache_of_an_older_version_is_said_so_and_not_an_error():
    summary = _summary(("statement_draft", "unknown"), ("constraints_pick", "unknown"))

    assert (summary.tone, summary.text) == (views.TONE_RUN, "older cache")
    assert "llm accept" in summary.detail


def test_tutorial_on_demand_is_not_a_part_of_the_next_run():
    assert _summary(("statement_draft", "cache hit"), ("tutorial_draft", "stale")).text == (
        "up to date"
    )


def test_missing_directories_are_an_error_before_the_server_starts(tmp_path, capsys):
    assert main.main(["--prompts-dir", str(tmp_path / "nope")]) == 1
    assert "repository root" in capsys.readouterr().err
