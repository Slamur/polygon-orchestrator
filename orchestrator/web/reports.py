"""The step reports (`llm_reports/**/*.md`) for the pages: which there are, and a report as
blocks a template can show.

Not a general Markdown parser: the reports are written by `orchestrator/llm_report.py`, so it
knows what they consist of — headings, lists, `<details>` with a file name, fenced code, `code`,
`**bold**` and links to the problem's files. The model's notes inside are free text: what isn't
recognized stays text, and nothing here is HTML — the template escapes everything.
"""

from __future__ import annotations

import datetime
import difflib
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from orchestrator.llm_report import REPORTS_DIRNAME

_FENCE = re.compile(r"^(\s*)(`{3,})(\w*)\s*$")
_HEADING = re.compile(r"^(#{1,6}) (.*)$")
_ITEM = re.compile(r"^(\s*)- (.*)$")
_DETAILS = re.compile(r"^<details><summary><code>(.*)</code></summary>$")
_COMMENT = re.compile(r"^<!-- (.*) -->$")
_INLINE = re.compile(r"`([^`]+)`|\*\*(.+?)\*\*|\[([^\]]+)\]\(<[^>]*>\)", re.DOTALL)

_DIFF_CLASSES = {"@": "meta", "+": "add", "-": "del"}


@dataclass(frozen=True)
class ReportFile:
    """A report on disk; `name` — its path in `llm_reports/` without the extension."""

    name: str
    path: Path
    written: str


@dataclass(frozen=True)
class Span:
    text: str
    kind: str = ""  # "", "code" or "bold"


@dataclass
class Block:
    """`kind`: `heading`, `item`, `text`, `code` or `file` (a collapsible file with its own
    `children`)."""

    kind: str
    level: int = 0  # of a heading; the nesting of an item
    spans: list[Span] = field(default_factory=list)
    lines: list[tuple[str, str]] = field(default_factory=list)  # of code: (CSS class, line)
    title: str = ""
    added: int = 0
    removed: int = 0
    children: list[Block] = field(default_factory=list)


def report_files(problem_dir: Path) -> dict[str, ReportFile]:
    """The problem's reports by name. A page opens only what is listed here, so a name from a
    URL can't lead outside `llm_reports/`."""
    root = Path(problem_dir) / REPORTS_DIRNAME
    found = {}
    for path in sorted(root.rglob("*.md")):
        if not path.is_file() or path.is_symlink():
            continue
        name = path.relative_to(root).with_suffix("").as_posix()
        written = datetime.datetime.fromtimestamp(path.stat().st_mtime)
        found[name] = ReportFile(name, path, written.strftime("%Y-%m-%d %H:%M"))
    return found


def parse_report(text: str) -> list[Block]:
    blocks: list[Block] = []
    target = blocks  # where the blocks go: the page or the open <details>
    lines = iter(text.splitlines())
    paragraph: list[str] = []

    def flush() -> None:
        if paragraph:
            target.append(Block("text", spans=parse_inline("\n".join(paragraph))))
            paragraph.clear()

    for line in lines:
        if fence := _FENCE.match(line):
            flush()
            target.append(_code_block(lines, fence))
        elif details := _DETAILS.match(line):
            flush()
            blocks.append(Block("file", title=details.group(1)))
            target = blocks[-1].children
        elif line == "</details>":
            flush()
            target = blocks
        elif heading := _HEADING.match(line):
            flush()
            target.append(
                Block("heading", len(heading.group(1)), spans=parse_inline(heading.group(2)))
            )
        elif item := _ITEM.match(line):
            flush()
            target.append(Block("item", len(item.group(1)) // 2, spans=parse_inline(item.group(2))))
        elif not line.strip():
            flush()
        elif line.startswith("  ") and target and target[-1].kind == "item" and not paragraph:
            target[-1].spans += [Span("\n"), *parse_inline(line.strip())]
        else:
            comment = _COMMENT.match(line)
            paragraph.append(comment.group(1) if comment else line.strip())
    flush()
    for block in blocks:
        if block.kind == "file":
            block.added = sum(child.added for child in block.children)
            block.removed = sum(child.removed for child in block.children)
    return blocks


def diff_block(old: str | None, new: str | None) -> Block:
    """The diff of two texts as a `code` block; `None` — there's no such text."""
    diff = difflib.unified_diff((old or "").splitlines(), (new or "").splitlines(), lineterm="")
    # The first two lines are the names of the files, there are none here.
    lines = list(diff)[2:]
    block = Block("code", lines=[(_DIFF_CLASSES.get(line[:1], ""), line) for line in lines])
    _count_changes(block)
    return block


def _count_changes(block: Block) -> None:
    block.added = sum(name == "add" for name, _ in block.lines)
    block.removed = sum(name == "del" for name, _ in block.lines)


def _code_block(lines: Iterator[str], fence: re.Match[str]) -> Block:
    """The lines up to the closing fence (or the end of a cut file)."""
    indent, ticks, language = fence.groups()
    block = Block("code")
    in_hunk = False
    for line in lines:
        if line.strip() == ticks:
            break
        text = line.removeprefix(indent)
        css_class = ""
        if language == "diff":
            in_hunk = in_hunk or text.startswith("@@")
            # `---`/`+++` before the first hunk are the file names, inside it — changed lines.
            css_class = _DIFF_CLASSES.get(text[:1], "") if in_hunk else "meta"
        block.lines.append((css_class, text))
    _count_changes(block)
    return block


def parse_inline(text: str) -> list[Span]:
    spans: list[Span] = []
    end = 0
    for match in _INLINE.finditer(text):
        if match.start() > end:
            spans.append(Span(text[end : match.start()]))
        code, bold, link = match.groups()
        # A link leads to a file on disk next to the report: here only its name is shown.
        spans.append(Span(bold, "bold") if bold is not None else Span(code or link, "code"))
        end = match.end()
    if end < len(text):
        spans.append(Span(text[end:]))
    return spans
