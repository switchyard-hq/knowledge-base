"""Splits a file's text into blocks, and packs blocks into searchable passages."""

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

# About a third of a page: enough context to answer from, small enough to rank.
PASSAGE_TOKENS = 350
# What the next passage of a section repeats, so an answer cut in two is found.
OVERLAP_TOKENS = 50

_HEADING = re.compile(r"(#{1,6})[ \t]+(\S.*)")
_CODE_FENCES = ("```", "~~~")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")

type Section = tuple[str, ...]
type TokenCounter = Callable[[str], int]


@dataclass(frozen=True, slots=True)
class Block:
    """A paragraph, list, table or code block, under the headings above it."""

    section: Section
    text: str


@dataclass(frozen=True, slots=True)
class Passage:
    """A piece of a file that search returns; position counts from 0 in the file."""

    position: int
    section: Section
    text: str


def read_blocks(text: str) -> list[Block]:
    """Split Markdown or plain text at blank lines and headings; a code block stays whole."""
    blocks: list[Block] = []
    headings: dict[int, str] = {}
    lines: list[str] = []
    fence = ""

    def close() -> None:
        body = "\n".join(lines).strip()
        if body:
            blocks.append(Block(tuple(headings[level] for level in sorted(headings)), body))
        lines.clear()

    for line in text.splitlines():
        start = line.lstrip()[:3]
        if fence:
            lines.append(line)
            if start == fence:
                fence = ""
                close()
        elif start in _CODE_FENCES:
            close()
            fence = start
            lines.append(line)
        elif heading := _HEADING.fullmatch(line):
            close()
            level = len(heading[1])
            headings = {above: title for above, title in headings.items() if above < level} | {
                level: heading[2].rstrip("# \t")
            }
        elif line.strip():
            lines.append(line)
        else:
            close()
    close()
    return blocks


def pack(
    blocks: Iterable[Block], count: TokenCounter, *, target: int = PASSAGE_TOKENS, overlap: int = OVERLAP_TOKENS
) -> list[Passage]:
    """Join a section's blocks into passages of at most target tokens."""
    passages: list[Passage] = []
    section: Section = ()
    pieces: list[str] = []
    fresh = False  # whether pieces holds more than the overlap

    def close() -> None:
        if fresh:
            passages.append(Passage(len(passages), section, "\n\n".join(pieces)))

    for block in blocks:
        if block.section != section:
            close()
            section, pieces, fresh = block.section, [], False
        for piece in _fit(block.text, count, target):
            if fresh and count("\n\n".join([*pieces, piece])) > target:
                close()
                pieces, fresh = _tail(pieces, count, min(overlap, target - count(piece))), False
            pieces.append(piece)
            fresh = True
    close()
    return passages


def _tail(pieces: list[str], count: TokenCounter, limit: int) -> list[str]:
    """Return the last whole pieces that fit in limit tokens."""
    tail: list[str] = []
    for piece in reversed(pieces):
        if count("\n\n".join([piece, *tail])) > limit:
            break
        tail.insert(0, piece)
    return tail


def _fit(text: str, count: TokenCounter, target: int) -> Iterator[str]:
    """Yield text in parts of at most target tokens: whole, by sentence, or by word."""
    if count(text) <= target:
        yield text
        return
    part = ""
    for sentence in _SENTENCE_END.split(text):
        for unit in [sentence] if count(sentence) <= target else sentence.split():
            joined = f"{part} {unit}" if part else unit
            if part and count(joined) > target:
                yield part
                joined = unit
            part = joined
    if part:
        yield part
