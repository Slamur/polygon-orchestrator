"""The values of `constraints.yaml` that the author sets in the spec and nobody decides
anew: TL/ML and, for each test group, the points, `dependencies` and the policies. The
orchestrator copies them from the spec into the file itself: over the response of
`constraints_pick` and, when only they changed in the spec, by the mechanical step
`constraints_from_spec` — a new TL or other points need no model call.

That's until the problem is linked to Polygon (`polygon_state.json`): there the spec's
values are defaults, the numbers are tuned on Polygon. Then the values the problem's files
have stay (`effective_values`), the spec only fills in what they don't have, and a
difference is a warning (`spec_differences`) — no history, no merge.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from orchestrator.limits import LIMITS_FILENAME, MEMORY_KEY, TIME_KEY, LimitsError, parse_limits
from orchestrator.problem_paths import (
    CONSTRAINTS_FILENAME,
    POLYGON_STATE_FILENAME,
    find_authoring_file,
)
from orchestrator.spec import DEFAULT_FEEDBACK_POLICY, DEFAULT_POINTS_POLICY, ProblemSpec
from orchestrator.test_groups import (
    GROUP_AUTHOR_FIELDS,
    TEST_GROUPS_KEY,
    raw_test_groups,
    replace_test_groups,
)

# What an absent (or `null`) field of a group in `constraints.yaml` means.
_GROUP_DEFAULTS: dict[str, Any] = {
    "dependencies": [],
    "feedback_policy": DEFAULT_FEEDBACK_POLICY,
    "points_policy": DEFAULT_POINTS_POLICY,
}

# The top-level `limits` block: up to the next line that starts at the left margin.
_LIMITS_BLOCK = re.compile(r"^limits[ \t]*:.*?(?=^\S|\Z)", re.MULTILINE | re.DOTALL)
_STATUS_LINE = re.compile(r"^([ \t]+status[ \t]*:)[ \t]*[^\s#]*", re.MULTILINE)


def author_values(spec: ProblemSpec) -> dict[str, Any]:
    """What the spec sets of these values: `limits` — the set ones of TL/ML, `groups` — by
    group name, without points the author didn't give. A part with nothing set is absent."""
    constraints = spec.constraints
    limits = {
        TIME_KEY: constraints.time_limit_seconds,
        MEMORY_KEY: constraints.memory_limit_mb,
    }
    limits = {key: value for key, value in limits.items() if value is not None}
    groups = {}
    for group in constraints.test_groups_hint or []:
        fields = {name: getattr(group, name) for name in GROUP_AUTHOR_FIELDS}
        fields["dependencies"] = list(group.dependencies or [])
        groups[group.name] = {key: value for key, value in fields.items() if value is not None}
    values = {"limits": limits, "groups": groups}
    return {key: value for key, value in values.items() if value}


def is_linked(problem_dir: Path) -> bool:
    """The problem is bound to a problem on Polygon."""
    return (Path(problem_dir) / POLYGON_STATE_FILENAME).is_file()


def effective_values(spec: ProblemSpec, problem_dir: Path) -> dict[str, Any]:
    """The values `constraints.yaml` must have, in the form of `author_values`: the spec's;
    of a linked problem — those its files have (TL/ML of `constraints.yaml`, without them —
    of `limits.yaml`), and the spec's for the rest."""
    values = author_values(spec)
    if not is_linked(problem_dir):
        return values
    data, raw_groups = _read_constraints(problem_dir)
    limits = {**values.get("limits", {}), **_actual_limits(problem_dir)}
    for key in (TIME_KEY, MEMORY_KEY):
        found = [value for value in _limit_values(data, key) if value is not None]
        if found:
            limits[key] = found[0]
    groups = {name: dict(fields) for name, fields in values.get("groups", {}).items()}
    known = set(groups) or set(raw_groups)
    for name, item in raw_groups.items():
        fields = _group_fields(item)
        if not set(fields["dependencies"]) <= known:
            # On a group the spec no longer has: `constraints.yaml` loses that group too.
            del fields["dependencies"]
        groups[name] = {**groups.get(name, {}), **fields}
    values = {"limits": limits, "groups": groups}
    return {key: value for key, value in values.items() if value}


def spec_differences(spec: ProblemSpec, problem_dir: Path) -> list[str]:
    """For the author: which values of the spec a linked problem doesn't use — both values,
    the one in use and where to change it, a line each. TL/ML in use — `limits.yaml`."""
    if not is_linked(problem_dir):
        return []
    values = author_values(spec)
    differences = []
    actual = _actual_limits(problem_dir)
    for key, value in values.get("limits", {}).items():
        if key in actual and actual[key] != value:
            differences.append(
                f"{key}: {actual[key]:g} in {LIMITS_FILENAME} (used), {value:g} in the spec — "
                f"change it on Polygon and pull, or in {LIMITS_FILENAME}"
            )
    _, raw_groups = _read_constraints(problem_dir)
    for name, fields in values.get("groups", {}).items():
        if name not in raw_groups:
            continue
        current = _group_fields(raw_groups[name])
        for key, value in fields.items():
            if key in current and current[key] != value:
                differences.append(
                    f"test group {name}, {key}: {_shown(current[key])} in "
                    f"{CONSTRAINTS_FILENAME} (used), {_shown(value)} in the spec — change it on "
                    f"Polygon and pull, or in {CONSTRAINTS_FILENAME}"
                )
    return differences


def _shown(value: Any) -> str:
    return f"[{', '.join(value)}]" if isinstance(value, list) else str(value)


def _actual_limits(problem_dir: Path) -> dict[str, Any]:
    """TL/ML of `limits.yaml`; it's missing or unreadable — `{}`."""
    try:
        text = (Path(problem_dir) / LIMITS_FILENAME).read_text(encoding="utf-8")
        time_limit_ms, memory_limit_mb = parse_limits(text)
    except (OSError, LimitsError):
        return {}
    return {TIME_KEY: time_limit_ms / 1000, MEMORY_KEY: memory_limit_mb}


def _read_constraints(problem_dir: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """The current `constraints.yaml` and its test groups by name; it's missing or not
    YAML — empty."""
    try:
        path = find_authoring_file(Path(problem_dir), CONSTRAINTS_FILENAME)
        text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(text)
    except (OSError, yaml.YAMLError):
        return {}, {}
    groups = {item["name"]: item for item in raw_test_groups(text) if item.get("name")}
    return (data if isinstance(data, dict) else {}), groups


def _group_fields(item: dict[str, Any]) -> dict[str, Any]:
    """The author's fields of a group of `constraints.yaml`: an absent one is its default,
    absent points — not set."""
    fields = {}
    for name in GROUP_AUTHOR_FIELDS:
        value = item.get(name)
        value = _GROUP_DEFAULTS.get(name) if value is None else value
        if value is not None:
            fields[name] = value
    return fields


def apply_author_values(text: str, values: dict[str, Any]) -> str:
    """The `constraints.yaml` text with `author_values`; the rest, comments included, stays
    (except the comments inside a rewritten `test_groups` block). Nothing differs — the text
    as is. A value the file has no place for (no `limits`, no such group, not YAML) is left
    out: the steps that read the file report it (`missing_places` names it)."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return text
    if not isinstance(data, dict):
        return text
    text = _apply_limits(text, data, values.get("limits") or {})
    return _apply_groups(text, values.get("groups") or {})


def missing_places(text: str, values: dict[str, Any]) -> list[str]:
    """Which of `values` aren't in the text after `apply_author_values`."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return [f"not valid YAML: {exc}"]
    data = data if isinstance(data, dict) else {}
    missing = [
        key
        for key, value in (values.get("limits") or {}).items()
        if not (found := _limit_values(data, key)) or any(item != value for item in found)
    ]
    names = {group.get("name") for group in raw_test_groups(text)}
    missing += [f"test group {name}" for name in values.get("groups") or {} if name not in names]
    return missing


def _limit_values(data: dict[str, Any], key: str) -> list[Any]:
    """The values of `key` in both places `limits.extract_limits` reads it from."""
    limits = data.get("limits")
    places = [limits, data] if isinstance(limits, dict) else [data]
    return [place[key] for place in places if key in place]


def _apply_limits(text: str, data: dict[str, Any], limits: dict[str, Any]) -> str:
    changed = text
    for key, value in limits.items():
        found = _limit_values(data, key)
        if found and any(item != value for item in found):
            pattern = re.compile(rf"^([^#\n]*?\b{key}[\"']?[ \t]*:)[ \t]*[^\s,}}#]*", re.MULTILINE)
            changed = pattern.sub(rf"\g<1> {value:g}", changed)
    if changed == text:
        return text
    if TIME_KEY in limits and MEMORY_KEY in limits:
        # Both are the author's now: nothing of the model's to review.
        changed = _LIMITS_BLOCK.sub(
            lambda block: _STATUS_LINE.sub(r"\g<1> confirmed", block.group()), changed
        )
    return changed


def _apply_groups(text: str, groups: dict[str, dict[str, Any]]) -> str:
    current = raw_test_groups(text)
    updated = [_with_author_fields(item, groups.get(item.get("name"), {})) for item in current]
    if updated == current or not re.search(rf"^{TEST_GROUPS_KEY}\s*:", text, re.MULTILINE):
        return text
    return replace_test_groups(text, updated)


def _with_author_fields(item: dict[str, Any], fields: dict[str, Any]) -> dict[str, Any]:
    result = dict(item)
    for key, value in fields.items():
        current = item.get(key)
        if (_GROUP_DEFAULTS.get(key) if current is None else current) != value:
            result[key] = value
    return result
