"""Rewrite generic Markdown into the subset Discord chat renders.

Discord supports bold, italics, underline, strikethrough, spoilers,
headers #/##/###, subtext (-#), masked links, - / * / 1. lists, inline code,
fenced code blocks and block quotes. Everything else is rewritten here as a
safety net; the system prompt already asks Claude to avoid it. Code blocks
are left untouched.
"""

from __future__ import annotations

import re

import discord

FENCE_RE = re.compile(r"^\s*(```|~~~)")
HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
HR_RE = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")
IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
TASK_RE = re.compile(r"^(\s*[-*+])\s+\[([ xX])\]\s+")
PLUS_BULLET_RE = re.compile(r"^(\s*)\+\s+")
NESTED_QUOTE_RE = re.compile(r"^(\s*)>(?:\s*>)+")
TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
CELL_SPLIT_RE = re.compile(r"(?<!\\)\|")
LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
INLINE_MARKUP_RE = re.compile(r"\*\*|__|~~|`|\|\|")

MAX_LIST_COLUMNS = 4


def escape(text: str) -> str:
    """Escape Discord markdown in text that must appear literally."""
    return discord.utils.escape_markdown(text)


def system_message(text: str) -> str:
    """A non-AI status message as a block quote, one '> ' per line."""
    return "\n".join(f"> {line}" for line in text.strip().splitlines() if line.strip())


def to_discord_markdown(text: str) -> str:
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    in_code = False
    i = 0
    while i < len(lines):
        line = lines[i]
        fence = FENCE_RE.match(line)
        if fence:
            out.append(line.replace("~~~", "```", 1) if fence.group(1) == "~~~" else line)
            in_code = not in_code
        elif in_code:
            out.append(line)
        elif _starts_table(lines, i):
            end = i
            while end < len(lines) and (
                TABLE_ROW_RE.match(lines[end]) or TABLE_SEP_RE.match(lines[end])
            ):
                end += 1
            out += _convert_table(lines[i:end])
            i = end
            continue
        else:
            out += [_convert_line(part) for part in BR_RE.split(line)]
        i += 1

    if in_code:
        out.append("```")
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def _starts_table(lines: list[str], i: int) -> bool:
    return (
        TABLE_ROW_RE.match(lines[i]) is not None
        and i + 1 < len(lines)
        and TABLE_SEP_RE.match(lines[i + 1]) is not None
    )


def _convert_line(line: str) -> str:
    heading = HEADING_RE.match(line)
    if heading:
        level, title = len(heading.group(1)), heading.group(2)
        return f"{'#' * level} {title}" if level <= 3 else f"**{title.strip('*_ ')}**"
    if HR_RE.match(line):
        return ""
    line = IMAGE_RE.sub(lambda m: f"[{m.group(1) or 'image'}]({m.group(2)})", line)
    line = TASK_RE.sub(lambda m: f"{m.group(1)} {'☐' if m.group(2) == ' ' else '☑'} ", line)
    line = PLUS_BULLET_RE.sub(r"\1- ", line)
    return NESTED_QUOTE_RE.sub(r"\1>", line)


def _cells(line: str) -> list[str]:
    line = line.strip().removeprefix("|").removesuffix("|")
    return [cell.strip().replace("\\|", "|") for cell in CELL_SPLIT_RE.split(line)]


def _plain(cell: str) -> str:
    return INLINE_MARKUP_RE.sub("", LINK_RE.sub(r"\1", cell)).strip()


def _convert_table(lines: list[str]) -> list[str]:
    header, *rows = [_cells(line) for line in lines if not TABLE_SEP_RE.match(line)]
    if len(header) <= MAX_LIST_COLUMNS:
        return _table_as_list(header, rows)
    return _table_as_code_block(header, rows)


def _table_as_list(header: list[str], rows: list[list[str]]) -> list[str]:
    """One list item per row: '- **first cell**: Col: value · Col: value'."""
    labels = [_plain(cell) for cell in header]
    items: list[str] = []
    for row in rows:
        first, *rest = row + [""] * (len(header) - len(row))
        if len(header) == 2:
            details = rest[0]
        else:
            details = " · ".join(
                f"{label}: {value}" for label, value in zip(labels[1:], rest) if value
            )
        title = _plain(first)
        items.append(f"- **{title}**: {details}" if details else f"- {title}")
    return items


def _table_as_code_block(header: list[str], rows: list[list[str]]) -> list[str]:
    table = [[_plain(cell) for cell in row] for row in [header, *rows]]
    columns = max(len(row) for row in table)
    table = [row + [""] * (columns - len(row)) for row in table]
    widths = [max(len(row[c]) for row in table) for c in range(columns)]

    def render(row: list[str]) -> str:
        return "  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip()

    return [
        "```",
        render(table[0]),
        "  ".join("-" * width for width in widths),
        *(render(row) for row in table[1:]),
        "```",
    ]
