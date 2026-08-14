#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Page-first hybrid chunk splitter for DocuBrowse passage indexing.

PDFs yield one chunk per page; oversized pages are split into ordered
sub-chunks that share the same page number.
"""

from __future__ import annotations

from typing import Iterable, List, Mapping, MutableMapping, Sequence

# Soft cap per chunk — keeps FTS/embed payloads bounded while usually
# leaving a whole PDF page as a single chunk.
CHUNK_MAX_CHARS = 1200


def split_pages_into_chunks(
    pages: Sequence[Mapping],
    max_chars: int = CHUNK_MAX_CHARS,
) -> List[MutableMapping]:
    """Convert ``[{"page": N, "text": "..."}, ...]`` into chunk dicts.

    Each returned dict has: chunk_index, page, page_end, char_start,
    char_end, text, token_hint. Empty page text is skipped.
    """
    if max_chars < 64:
        raise ValueError("max_chars must be >= 64")

    chunks: List[MutableMapping] = []
    chunk_index = 0

    for entry in pages:
        try:
            page_num = int(entry.get("page") or 0)
        except (TypeError, ValueError):
            page_num = 0
        text = (entry.get("text") or "")
        if not isinstance(text, str):
            text = str(text)
        # Preserve internal whitespace for snippets; only skip blank pages.
        if not text.strip():
            continue

        if len(text) <= max_chars:
            chunks.append(_chunk_dict(
                chunk_index, page_num, 0, len(text), text
            ))
            chunk_index += 1
            continue

        for start, end, piece in _split_oversized(text, max_chars):
            chunks.append(_chunk_dict(
                chunk_index, page_num, start, end, piece
            ))
            chunk_index += 1

    return chunks


def _chunk_dict(
    chunk_index: int,
    page: int,
    char_start: int,
    char_end: int,
    text: str,
) -> MutableMapping:
    return {
        "chunk_index": chunk_index,
        "page": page if page > 0 else None,
        "page_end": page if page > 0 else None,
        "char_start": char_start,
        "char_end": char_end,
        "text": text,
        "token_hint": len(text.split()),
    }


def _split_oversized(text: str, max_chars: int) -> Iterable[tuple]:
    """Yield (char_start, char_end, piece) windows over *text*."""
    start = 0
    length = len(text)
    while start < length:
        end = min(start + max_chars, length)
        if end < length:
            # Prefer breaking on whitespace in the second half of the window.
            break_at = text.rfind(" ", start + max_chars // 2, end)
            if break_at > start:
                end = break_at
        piece = text[start:end]
        # Advance past whitespace so the next chunk doesn't start with spaces.
        next_start = end
        while next_start < length and text[next_start].isspace():
            next_start += 1
        if not next_start > start:
            next_start = min(start + max_chars, length)
        stripped = piece.strip()
        if stripped:
            # Adjust char offsets to the stripped span inside the window.
            lead = len(piece) - len(piece.lstrip())
            trail = len(piece) - len(piece.rstrip())
            yield (start + lead, end - trail, stripped)
        start = next_start
