"""The test design (`authoring/tests_design.yaml`, `templates/tests_design_format.yaml`) and
the test plan built from it, CLAUDE.md, "Role of each generative step", item 3.

The `tests_plan` step asks the model for the design, not for the plan: the generators and,
for each test idea, the commands as templates whose values are formulas over a test
group's limits (`{n.max}`, `{n.lo}`, `{n.max / 2}`) and the groups it goes into. Picking
the numbers of every group and checking them against its limits is what made one plan
call heavy; here the orchestrator does it mechanically (`build_tests_plan`, the step
`tests_plan_from_design`): a block per idea entry and group, every formula — a named
constant of the plan (`n_max_g3`), so the script keeps referring to values by name.

The tests for particular wrong solutions are in the design too, in a section of their own —
`survivors`, written by `tests_survivors`: the plan is a function of the design and the
limits, so it can be rebuilt at any time.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from typing import Any

import yaml

from orchestrator.problem_paths import TESTS_DESIGN_FILENAME, TESTS_PLAN_FILENAME
from orchestrator.spec import EACH_TEST, TestGroupHint, allowed_test_counts
from orchestrator.steps.tests_plan import (
    GENERATOR_NAME_RE,
    TestsPlanError,
    _check_command,
    _check_params,
    _check_status,
    block_groups,
    dump_plan_part,
    each_test_counts,
    parse_tests_plan,
)
from orchestrator.test_groups import EXAMPLES_GROUP, TestGroupsError, parse_test_groups

ALL_GROUPS = "all"
_IDEA_ID_RE = re.compile(r"^(?:specific_test_ideas|own)\[\d+\]$")
_COVERED_ID_RE = re.compile(r"^specific_test_ideas\[\d+\]$")
# What the tests for a wrong solution cover (`survivors[].covers`).
_WRONG_SOLUTION_COVERS_RE = re.compile(r"^(?:known_wrong_approaches\[\d+\]|solutions/.+)$")
_FORMULA_RE = re.compile(r"\{([^{}]*)\}")
_REF_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\.(min|max|lo)\b")
_NAME_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_OPERATOR_NAMES = {"+": "plus", "-": "minus", "*": "times", "/": "div"}

PLAN_HEADER = (
    f"# Built by the orchestrator from {TESTS_DESIGN_FILENAME} (tests_plan_from_design): edit\n"
    f"# {TESTS_DESIGN_FILENAME}, this file is rebuilt from it when it changes.\n"
)


class TestsDesignError(ValueError):
    """`tests_design.yaml` doesn't parse, violates the format or doesn't fit the limits."""

    __test__ = False  # not a pytest test class


@dataclass(frozen=True)
class _Limits:
    """What the formulas are computed from: the variables of `constraints.yaml` (name ->
    its `min`/`max` as written there) and its test groups (`None` — the problem has none)."""

    variables: dict[str, dict[str, Any]]
    groups: list[TestGroupHint] | None


def parse_limits(constraints_yaml: str) -> _Limits:
    """The variables and test groups of `constraints.yaml` for the formulas."""
    try:
        data = yaml.safe_load(constraints_yaml) or {}
        groups = parse_test_groups(constraints_yaml)
    except (yaml.YAMLError, TestGroupsError) as exc:
        raise TestsDesignError(f"constraints.yaml can't be read: {exc}") from exc
    variables: dict[str, dict[str, Any]] = {}
    raw_variables = data.get("variables") if isinstance(data, dict) else None
    for variable in raw_variables or []:
        if isinstance(variable, dict) and isinstance(variable.get("name"), str):
            variables[variable["name"]] = variable
    return _Limits(variables=variables, groups=groups)


def parse_tests_design(text: str, limits: _Limits) -> dict[str, Any]:
    """Parses and checks `tests_design.yaml`: the generators (as in the plan), the
    named values, the ideas — known ids, groups of `constraints.yaml` (or none without
    groups), entries of one idea on disjoint groups, the tests for wrong solutions
    (`survivors`) — a non-empty `covers`, commands of the design's generators
    with their parameters only and with all of them, formulas over
    known variables. Returns the document as is;
    an error — `TestsDesignError`."""
    try:
        design = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise TestsDesignError(f"{TESTS_DESIGN_FILENAME} is not valid YAML: {exc}") from exc
    if not isinstance(design, dict):
        raise TestsDesignError(f"{TESTS_DESIGN_FILENAME}: expected a mapping at the top level")

    errors: list[str] = []
    params_by_generator = _check_generators(design.get("generators"), errors)
    constants = design.get("constants") or []
    if not isinstance(constants, list) or not all(
        isinstance(c, dict) and isinstance(c.get("name"), str) for c in constants
    ):
        errors.append("'constants' must be a list of mappings with a 'name'")

    ideas = design.get("ideas")
    if not isinstance(ideas, list) or not ideas:
        errors.append("'ideas' must be a non-empty list")
        ideas = []
    groups_by_id: dict[str, list[tuple[int, set[str]]]] = {}
    for index, idea in enumerate(ideas):
        where = f"ideas[{index}]"
        if not isinstance(idea, dict):
            errors.append(f"{where} must be a mapping")
            continue
        idea_id = idea.get("id")
        if not isinstance(idea_id, str) or not _IDEA_ID_RE.match(idea_id.strip()):
            errors.append(
                f"{where}.id must be specific_test_ideas[<number>] or own[<number>], "
                f"got {idea_id!r}"
            )
            idea_id = None
        groups = _check_entry(idea, where, limits, params_by_generator, errors)
        if idea_id is not None and groups is not None:
            groups_by_id.setdefault(idea_id.strip(), []).append((index, set(groups)))

    survivors = design.get("survivors") or []
    if not isinstance(survivors, list):
        errors.append("'survivors' must be a list")
        survivors = []
    for index, entry in enumerate(survivors):
        where = f"survivors[{index}]"
        if not isinstance(entry, dict):
            errors.append(f"{where} must be a mapping")
            continue
        covers = entry.get("covers")
        if (
            not isinstance(covers, list)
            or not covers
            or not all(
                isinstance(c, str) and _WRONG_SOLUTION_COVERS_RE.match(c.strip()) for c in covers
            )
        ):
            errors.append(
                f"{where}.covers must be a non-empty list of solutions/<file name> or "
                f"known_wrong_approaches[<number>], got {covers!r}"
            )
        _check_entry(entry, where, limits, params_by_generator, errors)

    for idea_id, entries in groups_by_id.items():
        for (first, first_groups), (second, second_groups) in _pairs(entries):
            common = first_groups & second_groups
            if limits.groups is None:
                errors.append(f"ideas[{first}] and ideas[{second}]: '{idea_id}' is listed twice")
            elif common:
                errors.append(
                    f"ideas[{first}] and ideas[{second}]: '{idea_id}' is in group(s) "
                    f"{sorted(common)} twice — entries of one idea take disjoint groups"
                )

    if errors:
        raise TestsDesignError(f"{TESTS_DESIGN_FILENAME}: " + "; ".join(errors))
    return design


def _check_entry(
    entry: dict[str, Any],
    where: str,
    limits: _Limits,
    params_by_generator: dict[str, dict[str, str]],
    errors: list[str],
) -> list[str] | None:
    """The fields an idea and a test for a wrong solution share; returns the entry's groups
    (`_idea_groups`)."""
    _check_status(entry.get("status"), where, errors)
    if not isinstance(entry.get("what"), str) or not entry["what"].strip():
        errors.append(f"{where}.what must be a non-empty string")
    groups = _idea_groups(entry, limits, where, errors)
    tests = entry.get("tests")
    if not isinstance(tests, list) or not tests:
        errors.append(f"{where}.tests must be a non-empty list")
        tests = []
    for number, template in enumerate(tests):
        _check_template(template, f"{where}.tests[{number}]", limits, params_by_generator, errors)
    repeat = entry.get("repeat")
    if repeat is not None:
        if not isinstance(repeat, str):
            errors.append(f"{where}.repeat must be a string or null")
        else:
            _check_formulas(repeat, f"{where}.repeat", limits, errors)
    return groups


def _pairs(items: list[Any]) -> list[tuple[Any, Any]]:
    return [(a, b) for i, a in enumerate(items) for b in items[i + 1 :]]


def _check_generators(generators: Any, errors: list[str]) -> dict[str, dict[str, str]]:
    if not isinstance(generators, list) or not generators:
        errors.append("'generators' must be a non-empty list")
        return {}
    params_by_generator: dict[str, dict[str, str]] = {}
    for index, generator in enumerate(generators):
        where = f"generators[{index}]"
        if not isinstance(generator, dict):
            errors.append(f"{where} must be a mapping")
            continue
        name = generator.get("name")
        if not isinstance(name, str) or not GENERATOR_NAME_RE.match(name):
            errors.append(f"{where}.name must look like gen_<...> or upd_<...>, got {name!r}")
            continue
        if name in params_by_generator:
            errors.append(f"{where}: generator '{name}' is listed twice")
        params_by_generator[name] = _check_params(
            generator.get("params"), f"{where}.params", errors
        )
        _check_status(generator.get("status"), where, errors)
    return params_by_generator


def _group_names(limits: _Limits) -> list[str]:
    return [group.name for group in limits.groups or []]


def _idea_groups(
    idea: dict[str, Any], limits: _Limits, where: str, errors: list[str]
) -> list[str] | None:
    """The groups of an idea entry in the order of `constraints.yaml`; `[]` — the problem
    has no groups; `None` — the field is invalid (reported to `errors`)."""
    value = idea.get("groups")
    if limits.groups is None:
        if value is not None:
            errors.append(f"{where}.groups: constraints.yaml has no test_groups — leave it out")
            return None
        return []
    names = _group_names(limits)
    if value == ALL_GROUPS:
        return names
    if not isinstance(value, list) or not value:
        errors.append(f"{where}.groups must be '{ALL_GROUPS}' or a non-empty list of group names")
        return None
    wanted = [str(name) for name in value]
    unknown = [name for name in wanted if name not in names]
    if EXAMPLES_GROUP in unknown:
        errors.append(f"{where}.groups: group {EXAMPLES_GROUP} is the statement examples")
    elif unknown:
        errors.append(f"{where}.groups: no such group(s) in constraints.yaml: {unknown}")
    if len(set(wanted)) != len(wanted):
        errors.append(f"{where}.groups lists a group twice")
    if unknown:
        return None
    return [name for name in names if name in wanted]


def _check_template(
    template: Any,
    where: str,
    limits: _Limits,
    params_by_generator: dict[str, dict[str, str]],
    errors: list[str],
) -> None:
    if not isinstance(template, str) or not template.strip():
        errors.append(f"{where} must be a non-empty string")
        return
    if not _check_formulas(template, where, limits, errors):
        return
    # Formulas are single words in the command: the generator and parameter names are
    # checked on the command with each formula replaced by a placeholder.
    _check_command(_FORMULA_RE.sub("0", template), where, params_by_generator, errors)


def _check_formulas(text: str, where: str, limits: _Limits, errors: list[str]) -> bool:
    ok = True
    if text.count("{") != text.count("}"):
        errors.append(f"{where}: unbalanced braces in {text!r}")
        return False
    for formula in _FORMULA_RE.findall(text):
        try:
            _parse_formula(formula, limits)
        except TestsDesignError as exc:
            errors.append(f"{where}: {exc}")
            ok = False
    return ok


def _parse_formula(formula: str, limits: _Limits) -> list[tuple[str, str]]:
    """The references `(variable, min|max|lo)` of a formula; a formula that isn't integer
    arithmetic (`+ - * /`, brackets) over references and numbers — `TestsDesignError`."""
    refs: list[tuple[str, str]] = []

    def placeholder(match: re.Match[str]) -> str:
        refs.append((match.group(1), match.group(2)))
        return f"_r{len(refs) - 1}"

    expression = _REF_RE.sub(placeholder, formula)
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError:
        tree = None
    allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Add, ast.Sub, ast.Mult, ast.Div)
    allowed += (ast.USub, ast.Name, ast.Load, ast.Constant)
    if tree is None or not all(
        isinstance(node, allowed)
        and (not isinstance(node, ast.Constant) or type(node.value) is int)
        and (not isinstance(node, ast.Name) or re.fullmatch(r"_r\d+", node.id))
        for node in ast.walk(tree)
    ):
        raise TestsDesignError(
            f"formula {{{formula}}} must be integer arithmetic (+ - * /, brackets) over "
            "<variable>.min, <variable>.max, <variable>.lo and numbers"
        )
    for variable, _ in refs:
        if variable not in limits.variables:
            raise TestsDesignError(
                f"formula {{{formula}}}: no variable '{variable}' in constraints.yaml "
                f"(known: {sorted(limits.variables)})"
            )
    return refs


# --- building the plan ---------------------------------------------------------------


class _Constants:
    """The named values the formulas turn into, in the order of first use: one per name and
    value — a name already taken by another value gets a suffix. `own` — the design's named
    values: one with the same name and value is used as is."""

    def __init__(self, own: list[dict[str, Any]]) -> None:
        self.entries: list[dict[str, Any]] = []
        self._names = {(entry["name"], str(entry.get("value"))): entry["name"] for entry in own}
        self._taken = {entry["name"] for entry in own}

    def name_for(self, name: str, value: str, description: str) -> str:
        if name[:1].isdigit():
            name = f"c_{name}"
        if (name, value) in self._names:
            return self._names[(name, value)]
        unique, number = name, 2
        while unique in self._taken:
            unique, number = f"{name}_{number}", number + 1
        self._taken.add(unique)
        self._names[(name, value)] = unique
        self.entries.append({"name": unique, "value": value, "description": description})
        return unique


def _sanitize(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


def _closure(group: TestGroupHint, by_name: dict[str, TestGroupHint]) -> list[str]:
    """The groups `group` depends on, directly or through other groups."""
    seen: list[str] = []
    stack = list(group.dependencies or [])
    while stack:
        name = stack.pop()
        if name in seen or name not in by_name:
            continue
        seen.append(name)
        stack.extend(by_name[name].dependencies or [])
    return seen


class _Resolver:
    """Turns the references of a formula into the names of the plan's constants for one group
    (`None` — the problem has no groups)."""

    def __init__(self, limits: _Limits, constants: _Constants) -> None:
        self.limits = limits
        self.constants = constants
        self.by_name = {group.name: group for group in limits.groups or []}

    def _bound(self, variable: str, kind: str, group: str | None) -> Any:
        """The variable's `min`/`max` in the group: its own, or the full one."""
        if group is not None:
            own = (self.by_name[group].variables or {}).get(variable)
            value = getattr(own, kind) if own is not None else None
            if value is not None:
                return value
        return self.limits.variables[variable].get(kind)

    def _bound_name(self, variable: str, kind: str, group: str | None) -> str:
        value = self._bound(variable, kind, group)
        if value is None:
            raise TestsDesignError(f"{variable}.{kind} isn't set in constraints.yaml")
        full = self.limits.variables[variable].get(kind)
        if group is None or value == full:
            return self.constants.name_for(
                f"{_sanitize(variable)}_{kind}",
                str(value),
                f"{variable}.{kind} from the variables of constraints.yaml",
            )
        return self.constants.name_for(
            f"{_sanitize(variable)}_{kind}_g{_sanitize(group)}",
            str(value),
            f"{variable}.{kind} of test group {group} in constraints.yaml",
        )

    def _lo_name(self, variable: str, group: str | None) -> str:
        """The first value of the group's own range of the variable: one more than the
        largest value of the groups it depends on; without such groups — its `min`."""
        dependencies = _closure(self.by_name[group], self.by_name) if group else []
        if not dependencies:
            return self._bound_name(variable, "min", group)
        maxima = {name: self._bound(variable, "max", name) for name in dependencies}
        if not all(isinstance(value, int) for value in maxima.values()):
            raise TestsDesignError(
                f"{variable}.lo of group {group}: the maxima of {variable} in the groups it "
                f"depends on aren't all numbers ({maxima}) — write the value explicitly"
            )
        lo = max(maxima.values()) + 1
        own_max = self._bound(variable, "max", group)
        if isinstance(own_max, int) and lo > own_max:
            raise TestsDesignError(
                f"{variable}.lo of group {group}: the groups it depends on already take "
                f"{variable} up to its max {own_max} — the group's own range is in another "
                "variable or its special_property; use another formula for this group"
            )
        own_min = self._bound(variable, "min", group)
        if isinstance(own_min, int) and lo <= own_min:
            return self._bound_name(variable, "min", group)
        source = max(maxima, key=lambda name: maxima[name])
        return self.constants.name_for(
            f"{_sanitize(variable)}_lo_g{_sanitize(group)}",
            str(lo),
            f"{variable}.max of test group {source} (one of the groups group {group} "
            "depends on) + 1: the first value of the group's own range",
        )

    def resolve(self, formula: str, group: str | None) -> str:
        """The formula's value in a command: a constant's name or a number."""
        refs = _parse_formula(formula, self.limits)
        names = [
            self._lo_name(variable, group)
            if kind == "lo"
            else self._bound_name(variable, kind, group)
            for variable, kind in refs
        ]
        expression = formula.strip()
        if not refs and re.fullmatch(r"\d+", expression):
            return expression
        if len(refs) == 1 and _REF_RE.fullmatch(expression):
            return names[0]
        iterator = iter(names)
        value = re.sub(r"\s+", " ", _REF_RE.sub(lambda _: next(iterator), expression))
        value = re.sub(r"\s*([-+*/()])\s*", r" \1 ", value).replace("( ", "(").replace(" )", ")")
        value = re.sub(r"\s+", " ", value).strip()
        name_parts = [
            _OPERATOR_NAMES.get(token, token)
            for token in re.findall(r"[A-Za-z_][A-Za-z0-9_]*|\d+|[-+*/]", value)
        ]
        description = f"{formula.strip()}"
        if group is not None:
            description += f" for test group {group}"
        if "/" in value:
            description += " (integer division)"
        return self.constants.name_for("_".join(name_parts), value, description)


def _substitute(text: str, resolver: _Resolver, group: str | None) -> str:
    return _FORMULA_RE.sub(lambda match: resolver.resolve(match.group(1), group), text)


def _by_name(entries: Any) -> dict[str, dict[str, Any]]:
    return {
        entry["name"]: entry
        for entry in entries or []
        if isinstance(entry, dict) and isinstance(entry.get("name"), str)
    }


def _covers(entry: dict[str, Any]) -> list[str]:
    return [item.strip() for item in entry.get("covers") or [] if isinstance(item, str)]


def _add_survivors(
    design: dict[str, Any], entries: list[dict[str, Any]], source: dict[str, Any]
) -> dict[str, Any]:
    """The design with `entries` added to its `survivors`, together with the generators and the
    named values of `source` (a design or a plan) they use and the design doesn't have."""
    generators = list(design.get("generators") or [])
    constants = list(design.get("constants") or [])
    known_generators, known_constants = set(_by_name(generators)), set(_by_name(constants))
    source_generators = _by_name(source.get("generators"))
    source_constants = _by_name(source.get("constants"))

    def add_constants(text: str) -> None:
        for name in _NAME_TOKEN_RE.findall(text):
            if name in known_constants or name not in source_constants:
                continue
            known_constants.add(name)
            add_constants(str(source_constants[name].get("value", "")))
            constants.append(source_constants[name])

    for entry in entries:
        for command in entry.get("tests") or []:
            add_constants(str(command))
            for segment in str(command).split("|"):
                name = (segment.split() or [""])[0]
                if name in source_generators and name not in known_generators:
                    known_generators.add(name)
                    generators.append(source_generators[name])
        add_constants(str(entry.get("repeat") or ""))
    result = {**design, "generators": generators}
    if constants:
        result["constants"] = constants
    result["survivors"] = [*(design.get("survivors") or []), *entries]
    return result


def _load_mapping(text: str | None) -> dict[str, Any] | None:
    try:
        data = yaml.safe_load(text) if text else None
    except yaml.YAMLError:
        return None
    return data if isinstance(data, dict) else None


def restore_survivors(text: str, current_text: str | None) -> tuple[str, list[str]]:
    """The design `text` a model wrote anew, with the current design's tests for wrong
    solutions it dropped (an entry covering a solution no entry of `text` covers), and what
    these tests cover; `text` as is — nothing was dropped or it doesn't parse. Why: the tests
    were added because the base tests don't catch these solutions, and `tests_survivors`
    isn't called again for the same survivors."""
    design, current = _load_mapping(text), _load_mapping(current_text)
    if design is None or current is None:
        return text, []
    sections = (design.get("survivors") or [], current.get("survivors") or [])
    if not all(isinstance(section, list) for section in sections):
        return text, []
    new, old = ([e for e in section if isinstance(e, dict)] for section in sections)
    covered = {item for entry in new for item in _covers(entry)}
    dropped = [entry for entry in old if not covered.issuperset(_covers(entry))]
    if not dropped:
        return text, []
    restored = sorted({item for entry in dropped for item in _covers(entry)} - covered)
    return dump_plan_part(_add_survivors(design, dropped, current)), restored


def move_plan_survivors(
    design_text: str, plan_text: str | None, constraints_yaml: str
) -> str | None:
    """For a problem prepared before the design had `survivors`: the design with the tests for
    wrong solutions of its plan, `None` — there is nothing to move."""
    design, plan = _load_mapping(design_text), _load_mapping(plan_text)
    if design is None or plan is None or "survivors" in design:
        return None
    limits = parse_limits(constraints_yaml)
    entries = []
    for block in plan.get("tests") or []:
        if not isinstance(block, dict) or not any(
            _WRONG_SOLUTION_COVERS_RE.match(item) for item in _covers(block)
        ):
            continue
        entry: dict[str, Any] = {
            "covers": [c for c in _covers(block) if _WRONG_SOLUTION_COVERS_RE.match(c)],
            "status": block.get("status") or "proposed",
            "what": block.get("description") or "tests for a wrong solution",
        }
        if limits.groups is not None:
            groups = [name for name in block_groups(block) if name in _group_names(limits)]
            if not groups:
                continue
            entry["groups"] = groups
        entry["tests"] = list(block.get("commands") or [])
        entry["repeat"] = block.get("repeat")
        if block.get("rationale"):
            entry["rationale"] = block["rationale"]
        entries.append(entry)
    return dump_plan_part(_add_survivors(design, entries, plan)) if entries else None


def check_design_extends(old: dict[str, Any], new: dict[str, Any]) -> None:
    """`new` only adds to `old`: every generator, named value, idea and test for a wrong
    solution of `old` is in `new` unchanged, the tests in the same order.
    `TestsDesignError` — not so."""
    errors: list[str] = []
    for key, what in (("generators", "generator"), ("constants", "named value")):
        new_entries = _by_name(new.get(key))
        for name, entry in _by_name(old.get(key)).items():
            if new_entries.get(name) != entry:
                errors.append(f"{what} '{name}' is removed or changed")
    if new.get("ideas") != old.get("ideas"):
        errors.append("'ideas' are changed")
    new_tests = list(new.get("survivors") or [])
    position = 0
    for index, entry in enumerate(old.get("survivors") or []):
        try:
            position = new_tests.index(entry, position) + 1
        except ValueError:
            errors.append(f"survivors[{index}] ({entry.get('what', '?')}) is removed or changed")
    if errors:
        raise TestsDesignError(
            f"{TESTS_DESIGN_FILENAME} must keep the current design and only add to it: "
            + "; ".join(errors)
        )


def keep_current_entries(current: dict[str, Any], text: str) -> str:
    """The design `text` with every entry equal to one of the `current` design written exactly
    as there: the model may reorder the keys of an entry it kept, and the next steps hash
    entries as YAML text (`tests_plan.dump_plan_part`) — a kept generator must stay a cache
    hit of `generators_draft`. `text` as is — nothing was reordered."""
    design = yaml.safe_load(text)
    reordered = False
    for key in ("generators", "constants", "ideas", "survivors"):
        kept = list(current.get(key) or [])
        entries = [next((e for e in kept if e == entry), entry) for entry in design.get(key) or []]
        if entries:
            reordered |= dump_plan_part(entries) != dump_plan_part(design[key])
            design[key] = entries
    return dump_plan_part(design) if reordered else text


def build_tests_plan(design: dict[str, Any], limits: _Limits, problem_id: str) -> dict[str, Any]:
    """The plan (`templates/tests_plan_format.yaml`) from a parsed design: the design's
    generators as they are, its named values and the constants of the formulas, a block per
    entry and group — in the order of the groups, within a group — of the ideas, then of the
    tests for wrong solutions. A formula that can't be computed for a group, or a group left
    without tests — `TestsDesignError`."""
    own_constants = [dict(entry) for entry in design.get("constants") or []]
    constants = _Constants(own_constants)
    resolver = _Resolver(limits, constants)
    group_order = _group_names(limits) if limits.groups is not None else [None]

    errors: list[str] = []
    by_group: dict[str | None, list[dict[str, Any]]] = {group: [] for group in group_order}
    for key in ("ideas", "survivors"):
        for index, entry in enumerate(design.get(key) or []):
            where = f"{key}[{index}]"
            for group in _idea_groups(entry, limits, where, errors) or [None]:
                try:
                    by_group[group].append(_block(entry, group, resolver))
                except TestsDesignError as exc:
                    errors.append(f"{where}" + (f", group {group}" if group else "") + f": {exc}")

    empty = [group for group, blocks in by_group.items() if group is not None and not blocks]
    if empty:
        errors.append(f"test group(s) {empty} get no tests — every group needs some")
    errors += _each_test_count_errors(by_group, _survivor_counts(design, limits), limits)
    if errors:
        raise TestsDesignError(f"{TESTS_DESIGN_FILENAME}: " + "; ".join(errors))

    return {
        "problem_id": problem_id,
        "generators": [dict(entry) for entry in design["generators"]],
        "constants": [*own_constants, *constants.entries],
        "tests": [block for group in group_order for block in by_group[group]],
    }


def _survivor_counts(design: dict[str, Any] | None, limits: _Limits) -> dict[str, int | None]:
    """The `each_test` groups -> how many tests for wrong solutions the design has in each."""
    blocks = [
        {
            "group": _idea_groups(entry, limits, "", []) or [],
            "commands": entry.get("tests"),
            "repeat": entry.get("repeat"),
        }
        for entry in (design or {}).get("survivors") or []
        if isinstance(entry, dict)
    ]
    return each_test_counts(blocks, limits.groups)


def each_test_targets(limits: _Limits, design: dict[str, Any] | None) -> list[dict[str, Any]]:
    """For the prompt: each `each_test` group with its points, the numbers of tests it may
    have and the tests for wrong solutions the current design has in it."""
    kept = _survivor_counts(design, limits)
    return [
        {
            "name": group.name,
            "points": group.points,
            "allowed": allowed_test_counts(group.points or 0),
            "kept": kept.get(group.name) or 0,
        }
        for group in limits.groups or []
        if group.points_policy == EACH_TEST
    ]


def _each_test_count_errors(
    by_group: dict[str | None, list[dict[str, Any]]],
    kept_counts: dict[str, int | None],
    limits: _Limits,
) -> list[str]:
    """An `each_test` group's tests (of the ideas and for wrong solutions) must divide its points."""
    from orchestrator.test_groups import each_test_count_error

    totals = each_test_counts([b for blocks in by_group.values() for b in blocks], limits.groups)
    errors = []
    for group in limits.groups or []:
        total = totals.get(group.name)
        if total is None:
            continue  # not each_test, or a loop (`repeat`): counted once the script is expanded
        error = each_test_count_error(group.name, group.points or 0, total)
        if error:
            from_kept = kept_counts.get(group.name) or 0
            if from_kept:
                error += (
                    f" ({total - from_kept} from the ideas, {from_kept} for wrong "
                    "solutions — count them too)"
                )
            errors.append(error)
    return errors


def _block(idea: dict[str, Any], group: str | None, resolver: _Resolver) -> dict[str, Any]:
    idea_id = str(idea.get("id") or "").strip()
    block: dict[str, Any] = {"description": idea["what"].strip()}
    if group is not None:
        block["group"] = group
    block["status"] = idea["status"]
    block["covers"] = _covers(idea) or ([idea_id] if _COVERED_ID_RE.match(idea_id) else [])
    block["commands"] = [_substitute(command, resolver, group) for command in idea["tests"]]
    repeat = idea.get("repeat")
    block["repeat"] = _substitute(repeat, resolver, group) if repeat else None
    if idea.get("rationale"):
        block["rationale"] = idea["rationale"]
    return block


def render_tests_plan(plan: dict[str, Any]) -> str:
    return PLAN_HEADER + "\n" + dump_plan_part(plan)


def plan_from_design(design_text: str, constraints_yaml: str, problem_id: str) -> str:
    """`tests_plan.yaml` from the text of the design: parsed, checked, built
    (`build_tests_plan`) and checked as a plan (`parse_tests_plan`)."""
    limits = parse_limits(constraints_yaml)
    design = parse_tests_design(design_text, limits)
    text = render_tests_plan(build_tests_plan(design, limits, problem_id))
    try:
        parse_tests_plan(text)
    except TestsPlanError as exc:
        raise TestsDesignError(
            f"the {TESTS_PLAN_FILENAME} built from {TESTS_DESIGN_FILENAME} is invalid: {exc}"
        ) from exc
    return text
