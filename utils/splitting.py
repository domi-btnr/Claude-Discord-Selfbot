"""Split long replies into Discord-sized messages.

The text is cut into blocks (paragraphs and whole code blocks) which are
packed greedily into messages. A block that does not fit into the current
message moves to the next one, so code blocks are only split when they are
longer than a whole message, and then cleanly at line boundaries with the
fence closed and reopened.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

DISCORD_LIMIT = 2000
MAX_PARTS = 3
TRUNCATED_NOTE = "\n-# … (truncated)"

FENCE_RE = re.compile(r"^\s*```")


@dataclass(frozen=True, slots=True)
class Block:
    text: str
    separator: str  # what joins it to the previous block in the same message
    is_code: bool = False


def split_message(
    text: str, limit: int = DISCORD_LIMIT, max_parts: int = MAX_PARTS
) -> list[str]:
    pieces = [
        piece for block in _blocks(text.strip()) for piece in _fit(block, limit)
    ]
    parts: list[str] = []
    current = ""
    for piece in pieces:
        candidate = f"{current}{piece.separator}{piece.text}" if current else piece.text
        if len(candidate) <= limit:
            current = candidate
        else:
            parts.append(current)
            current = piece.text
    if current:
        parts.append(current)

    if len(parts) > max_parts:
        parts = parts[:max_parts]
        parts[-1] = _truncate(parts[-1], limit - len(TRUNCATED_NOTE)) + TRUNCATED_NOTE
    return parts


def _blocks(text: str) -> list[Block]:
    blocks: list[Block] = []
    paragraph: list[str] = []
    separator = ""

    def flush() -> None:
        nonlocal separator
        if paragraph:
            blocks.append(Block("\n".join(paragraph), separator))
            paragraph.clear()
            separator = "\n"

    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if FENCE_RE.match(line):
            flush()
            end = i + 1
            while end < len(lines) and not FENCE_RE.match(lines[end]):
                end += 1
            blocks.append(Block("\n".join(lines[i:end + 1]), separator, is_code=True))
            separator = "\n"
            i = end + 1
            continue
        if line.strip():
            paragraph.append(line)
        else:
            flush()
            separator = "\n\n"
        i += 1
    flush()
    return blocks


def _fit(block: Block, limit: int) -> list[Block]:
    """Break a block that is longer than one message into smaller blocks."""
    if len(block.text) <= limit:
        return [block]
    if block.is_code:
        return _split_code(block, limit)

    pieces: list[Block] = []
    for line in block.text.split("\n"):
        while len(line) > limit:
            head, line = _cut_line(line, limit)
            pieces.append(Block(head, "\n"))
        pieces.append(Block(line, "\n"))
    return [Block(pieces[0].text, block.separator), *pieces[1:]]


def _split_code(block: Block, limit: int) -> list[Block]:
    lines = block.text.split("\n")
    opening = lines[0].strip()
    body = lines[1:-1] if len(lines) > 1 and FENCE_RE.match(lines[-1]) else lines[1:]
    room = limit - len(opening) - len("\n\n```")

    chunks: list[list[str]] = [[]]
    size = 0
    for line in body:
        line = line[:room]
        if chunks[-1] and size + len(line) + 1 > room:
            chunks.append([])
            size = 0
        chunks[-1].append(line)
        size += len(line) + 1
    return [
        Block("\n".join([opening, *chunk, "```"]), block.separator if n == 0 else "\n", True)
        for n, chunk in enumerate(chunks)
    ]


def _cut_line(line: str, limit: int) -> tuple[str, str]:
    window = line[:limit]
    for separator in (". ", " "):
        index = window.rfind(separator)
        if index > limit // 3:
            return line[: index + 1].rstrip(), line[index + 1:].lstrip()
    return line[:limit], line[limit:]


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    text = text[: limit - 4].rsplit("\n", 1)[0]
    fences = sum(1 for line in text.split("\n") if FENCE_RE.match(line))
    return text + "\n```" if fences % 2 else text
