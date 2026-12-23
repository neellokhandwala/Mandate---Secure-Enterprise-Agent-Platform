"""Structure-aware chunking: split on paragraphs/headers, pack up to ~400 tokens, small overlap."""

from __future__ import annotations

import re
from dataclasses import dataclass

TARGET_TOKENS = 400
MAX_TOKENS = 500
OVERLAP_TOKENS = 40
_WORD = re.compile(r"\S+")


def approx_tokens(text: str) -> int:
    # ~1.3 word-piece tokens per whitespace word for English prose (bge uses a BERT WordPiece vocabulary).
    return int(len(_WORD.findall(text)) * 1.3) + 1


@dataclass(frozen=True)
class Chunk:
    idx: int
    text: str


def _blocks(body: str) -> list[str]:
    """Structural blocks: email header block, paragraphs, list items, separator-delimited sections."""
    body = body.replace("\r\n", "\n")
    parts = re.split(r"\n\s*\n|\n-{3,}\n|\n#{3}.*?#{3}\n", body)
    return [p.strip() for p in parts if p and p.strip()]


def _split_long(block: str) -> list[str]:
    words = block.split()
    step = int(TARGET_TOKENS / 1.3)
    overlap = int(OVERLAP_TOKENS / 1.3)
    out, start = [], 0
    while start < len(words):
        out.append(" ".join(words[start : start + step]))
        if start + step >= len(words):
            break
        start += step - overlap
    return out


def chunk_document(title: str, body: str) -> list[Chunk]:
    pieces: list[str] = []
    for block in _blocks(body):
        pieces.extend(_split_long(block) if approx_tokens(block) > MAX_TOKENS else [block])
    chunks: list[str] = []
    current: list[str] = []
    for piece in pieces:
        candidate = "\n\n".join([*current, piece])
        if current and approx_tokens(candidate) > TARGET_TOKENS:
            chunks.append("\n\n".join(current))
            # carry the last block forward as overlap when it is small
            current = [current[-1], piece] if approx_tokens(current[-1]) <= OVERLAP_TOKENS else [piece]
        else:
            current.append(piece)
    if current:
        chunks.append("\n\n".join(current))
    return [Chunk(i, f"{title}\n{text}") for i, text in enumerate(chunks or [body.strip()])]
