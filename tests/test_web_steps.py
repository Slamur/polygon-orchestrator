"""The page of one step in the web UI: what changed in its input, what depends on it."""

import json

import pytest

pytest.importorskip("fastapi", reason="the web UI's extra isn't installed")

from test_cascade import _edit_spec, problems_dir, spec_file  # noqa: F401
from test_pipeline import _statuses
from test_web import client  # noqa: F401

from orchestrator.cascade import affected_steps


def _get(client, name):  # noqa: F811
    return client.get("/step/problems/p1", params={"name": name})


def test_step_page_shows_the_input_before_and_after(client, problems_dir):  # noqa: F811
    _edit_spec(problems_dir, "N = 1 (the minimal case)", "N = <b>2</b>")

    page = _get(client, "tests_plan").text

    assert "spec: generation.specific_test_ideas" in page
    assert '<span class="line del">-- N = 1 (the minimal case)' in page
    assert '<span class="line add">+- N = &lt;b&gt;2&lt;/b&gt;' in page
    assert "generators_draft" in page.split("What depends on it")[1]


def test_step_page_of_an_unchanged_step(client):  # noqa: F811
    assert "<p>Nothing.</p>" in _get(client, "tests_plan").text


def test_changed_context_is_marked_as_not_rerunning_the_step(client, problems_dir):  # noqa: F811
    changed = []
    legend = problems_dir / "p1" / "authoring" / "spec.yaml"
    text = legend.read_text(encoding="utf-8")
    start = text.index("legend_sketch:")
    line = text.index("\n", text.index("\n", start) + 1)
    legend.write_text(text[:line] + " more" + text[line:], encoding="utf-8")
    for name, status in _statuses(problems_dir).items():
        if status.state == "cache hit" and status.changes:
            assert {change.name for change in status.changes} <= status.context_parts
            changed.append(name)

    assert changed
    assert "context: doesn't rerun" in _get(client, changed[0]).text.replace("&#39;", "'")


def test_entry_without_values_says_that_it_is_unknown(client, problems_dir):  # noqa: F811
    entry = problems_dir / "p1" / ".cache" / "tests_plan.json"
    data = json.loads(entry.read_text(encoding="utf-8"))
    entry.write_text(json.dumps(data | {"input_values": None}), encoding="utf-8")

    assert "Unknown" in _get(client, "tests_plan").text


def test_unknown_step_is_not_found(client):  # noqa: F811
    assert _get(client, "nope").status_code == 404


def test_affected_steps_are_split_by_distance():
    direct, indirect = affected_steps("tests_plan")

    assert direct == ["tests_plan_from_design"]
    assert "generators_draft" in indirect
    assert "tests_plan" not in direct + indirect
    assert affected_steps("tests_survivors") == ([], [])
