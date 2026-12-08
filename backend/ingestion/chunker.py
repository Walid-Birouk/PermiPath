"""Structure-aware chunking of a section tree into retrievable passages.

A section that fits in `max_chars` becomes one chunk (its sub-sections inlined under their
titles). A larger section emits its own text, then each sub-section separately. Text that is
still too long is packed block by block, then line by line. Each chunk carries the path of
section titles that leads to it.
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Protocol

MAX_CHUNK_CHARS = 2500
"""Upper bound on a chunk body, in characters (about 600 tokens of French text)."""

PATH_SEPARATOR = " > "
_SENTENCE_END = re.compile(r"(?<=[.!?;:])\s+")


class SectionNode(Protocol):
    @property
    def title(self) -> str | None: ...
    @property
    def blocks(self) -> Sequence[str]: ...
    @property
    def children(self) -> Sequence["SectionNode"]: ...


@dataclass(frozen=True)
class TextChunk:
    path: tuple[str, ...]
    body: str

    @property
    def text(self) -> str:
        """Body prefixed with its section path, as indexed."""
        if not self.path:
            return self.body
        return f"{PATH_SEPARATOR.join(self.path)}\n\n{self.body}"


def chunk_tree(
    root: SectionNode, max_chars: int = MAX_CHUNK_CHARS, overlap_chars: int = 0
) -> list[TextChunk]:
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")
    if overlap_chars < 0 or overlap_chars >= max_chars:
        raise ValueError("overlap_chars must be in [0, max_chars)")
    return list(_emit(root, (), max_chars, overlap_chars))


def _emit(
    node: SectionNode, path: tuple[str, ...], max_chars: int, overlap_chars: int = 0
) -> Iterator[TextChunk]:
    whole = _join(_render(node))
    if len(whole) <= max_chars:
        if whole:
            yield TextChunk(path, whole)
        return
    for piece in pack(node.blocks, max_chars, overlap_chars):
        yield TextChunk(path, piece)
    for child in node.children:
        yield from _emit(
            child, (*path, child.title) if child.title else path, max_chars, overlap_chars
        )


def _render(node: SectionNode) -> list[str]:
    parts = list(node.blocks)
    for child in node.children:
        if child.title:
            parts.append(child.title)
        parts.extend(_render(child))
    return parts


def pack(blocks: Sequence[str], max_chars: int, overlap_chars: int = 0) -> list[str]:
    """Greedy packing of blocks into pieces of at most `max_chars`, splitting oversized blocks
    on line breaks, then sentence ends, then word boundaries. When `overlap_chars > 0`, carries
    trailing units of up to `overlap_chars` into the next piece to preserve boundary context."""
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")
    if overlap_chars < 0 or overlap_chars >= max_chars:
        raise ValueError("overlap_chars must be in [0, max_chars)")
    pieces: list[str] = []
    current: list[str] = []
    for unit in _units(blocks, max_chars):
        if current and len(_join([*current, unit])) > max_chars:
            pieces.append(_join(current))
            current = _overlap_tail(current, unit, max_chars, overlap_chars)
        current.append(unit)
    if current:
        pieces.append(_join(current))
    return pieces


def _overlap_tail(
    previous: Sequence[str], next_unit: str, max_chars: int, overlap_chars: int
) -> list[str]:
    if overlap_chars <= 0:
        return []
    tail: list[str] = []
    for candidate in reversed(previous):
        trial = [candidate, *tail]
        if len(_join(trial)) > overlap_chars:
            break
        if len(_join([*trial, next_unit])) > max_chars:
            break
        tail = trial
    return tail


def _units(blocks: Sequence[str], max_chars: int) -> Iterator[str]:
    for block in blocks:
        if len(block) <= max_chars:
            yield block
            continue
        for line in block.split("\n"):
            if len(line) <= max_chars:
                yield line
                continue
            for sentence in _SENTENCE_END.split(line):
                if len(sentence) <= max_chars:
                    yield sentence
                else:
                    yield from _split_words(sentence, max_chars)


def _split_words(text: str, max_chars: int) -> Iterator[str]:
    """Split an oversized sentence on whitespace boundaries so chunks never start or end
    mid-word; fall back to hard slicing only for single tokens longer than `max_chars`."""
    current: list[str] = []
    current_len = 0
    for word in text.split():
        if len(word) > max_chars:
            if current:
                yield " ".join(current)
                current = []
                current_len = 0
            for start in range(0, len(word), max_chars):
                yield word[start : start + max_chars]
            continue
        added = len(word) if not current else len(word) + 1
        if current and current_len + added > max_chars:
            yield " ".join(current)
            current = [word]
            current_len = len(word)
        else:
            current.append(word)
            current_len += added
    if current:
        yield " ".join(current)


def _join(parts: Sequence[str]) -> str:
    return "\n\n".join(p for p in parts if p)
