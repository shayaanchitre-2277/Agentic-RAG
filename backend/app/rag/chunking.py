"""
Structure-aware text and Markdown chunking with deterministic SHA-256 hashing.

Uses Python standard library only so chunking has zero external runtime dependencies.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Optional

_TOKEN_RE = re.compile(r"\w+|[^\w\s]")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_FENCE_RE = re.compile(r"^\s*(```+|~~~+)")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


@dataclass
class TextChunk:
    """A single bounded, overlapping text chunk with deterministic content hash."""

    chunk_index: int
    content: str
    content_hash: str
    token_count: int
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class _Unit:
    text: str
    tokens: int
    section_heading: Optional[str]
    is_section_start: bool
    join_sep: str = "\n\n"


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def sha256_hash(text: str) -> str:
    """Compute SHA-256 hex digest after normalizing CRLF/CR line endings to LF."""
    normalized = _normalize_newlines(text)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def estimate_token_count(text: str) -> int:
    """Estimate subword-like token count deterministically using regex word/punctuation tokens."""
    if not text:
        return 0
    return len(_TOKEN_RE.findall(text))


def _split_by_token_slices(text: str, max_slice_tokens: int) -> list[str]:
    """Fallback splitter slicing an overlong string at exact regex token boundaries."""
    matches = list(_TOKEN_RE.finditer(text))
    if not matches:
        return []
    if len(matches) <= max_slice_tokens:
        stripped = text.strip()
        return [stripped] if stripped else []

    slices: list[str] = []
    for start_idx in range(0, len(matches), max_slice_tokens):
        end_idx = min(start_idx + max_slice_tokens, len(matches)) - 1
        piece = text[matches[start_idx].start() : matches[end_idx].end()].strip()
        if piece:
            slices.append(piece)
    return slices


def _split_oversized_code_block(
    block: str,
    max_tokens: int,
    slice_tokens: int,
    section_heading: Optional[str],
    is_section_start: bool,
) -> list[_Unit]:
    """Split an oversized fenced code block along line boundaries without exceeding max_tokens."""
    lines = block.split("\n")
    units: list[_Unit] = []
    buf: list[str] = []
    buf_tokens = 0
    first = True

    def flush_buf() -> None:
        nonlocal buf, buf_tokens, first
        if not buf:
            return
        chunk_str = "\n".join(buf).strip()
        if chunk_str:
            units.append(
                _Unit(
                    text=chunk_str,
                    tokens=estimate_token_count(chunk_str),
                    section_heading=section_heading,
                    is_section_start=is_section_start and first,
                    join_sep="\n" if not first else "\n\n",
                )
            )
            first = False
        buf = []
        buf_tokens = 0

    for line in lines:
        line_tokens = estimate_token_count(line)
        if line_tokens > max_tokens:
            flush_buf()
            for piece in _split_by_token_slices(line, slice_tokens):
                units.append(
                    _Unit(
                        text=piece,
                        tokens=estimate_token_count(piece),
                        section_heading=section_heading,
                        is_section_start=is_section_start and first,
                        join_sep="\n" if not first else "\n\n",
                    )
                )
                first = False
            continue

        if buf and buf_tokens + line_tokens > max_tokens:
            flush_buf()

        buf.append(line)
        buf_tokens += line_tokens

    flush_buf()
    return units


def _split_paragraph_to_units(
    paragraph: str,
    max_tokens: int,
    slice_tokens: int,
    section_heading: Optional[str],
    is_section_start: bool,
) -> list[_Unit]:
    """Split prose paragraphs exceeding max_tokens along sentence boundaries, then token slices."""
    cleaned = paragraph.strip()
    if not cleaned:
        return []

    total_tokens = estimate_token_count(cleaned)
    if total_tokens <= max_tokens:
        return [
            _Unit(
                text=cleaned,
                tokens=total_tokens,
                section_heading=section_heading,
                is_section_start=is_section_start,
                join_sep="\n\n",
            )
        ]

    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(cleaned) if s.strip()]
    if not sentences:
        sentences = [cleaned]

    units: list[_Unit] = []
    first = True
    for sentence in sentences:
        sent_tokens = estimate_token_count(sentence)
        if sent_tokens <= max_tokens:
            units.append(
                _Unit(
                    text=sentence,
                    tokens=sent_tokens,
                    section_heading=section_heading,
                    is_section_start=is_section_start and first,
                    join_sep="\n\n" if first else " ",
                )
            )
            first = False
        else:
            for piece in _split_by_token_slices(sentence, slice_tokens):
                units.append(
                    _Unit(
                        text=piece,
                        tokens=estimate_token_count(piece),
                        section_heading=section_heading,
                        is_section_start=is_section_start and first,
                        join_sep="\n\n" if first else " ",
                    )
                )
                first = False

    return units


def _parse_structural_units(
    text: str,
    target_tokens: int,
    max_tokens: int,
) -> list[_Unit]:
    """Parse normalized text into structural units respecting Markdown headings and fenced code blocks."""
    lines = text.split("\n")
    heading_stack: list[tuple[int, str]] = []
    current_heading: Optional[str] = None
    section_has_emitted = False

    raw_blocks: list[tuple[str, Optional[str], bool, bool]] = []
    # Tuple fields: (block_text, section_heading, is_section_start, is_code_block)

    para_lines: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    fence_lines: list[str] = []

    def emit_block(block_text: str, is_code: bool) -> None:
        nonlocal section_has_emitted
        stripped = block_text.strip()
        if not stripped:
            return
        raw_blocks.append((stripped, current_heading, not section_has_emitted, is_code))
        section_has_emitted = True

    def flush_para() -> None:
        nonlocal para_lines
        if para_lines:
            emit_block("\n".join(para_lines), is_code=False)
            para_lines = []

    for line in lines:
        if in_fence:
            fence_lines.append(line)
            close_match = re.match(
                rf"^\s*{re.escape(fence_char)}{{{fence_len},}}\s*$",
                line,
            )
            if close_match:
                emit_block("\n".join(fence_lines), is_code=True)
                fence_lines = []
                in_fence = False
            continue

        fence_match = _FENCE_RE.match(line)
        if fence_match:
            flush_para()
            marker = fence_match.group(1)
            fence_char = marker[0]
            fence_len = len(marker)
            in_fence = True
            fence_lines = [line]
            continue

        heading_match = _HEADING_RE.match(line)
        if heading_match:
            flush_para()
            level = len(heading_match.group(1))
            title = heading_match.group(2).strip()
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, title))
            current_heading = " > ".join(item[1] for item in heading_stack)
            section_has_emitted = False
            emit_block(line.strip(), is_code=False)
            continue

        if not line.strip():
            flush_para()
        else:
            para_lines.append(line)

    flush_para()
    if in_fence and fence_lines:
        emit_block("\n".join(fence_lines), is_code=True)

    units: list[_Unit] = []
    slice_tokens = min(target_tokens, max_tokens)
    for block_text, sec_heading, sec_start, is_code in raw_blocks:
        tokens = estimate_token_count(block_text)
        if is_code:
            if tokens <= max_tokens:
                units.append(
                    _Unit(
                        text=block_text,
                        tokens=tokens,
                        section_heading=sec_heading,
                        is_section_start=sec_start,
                        join_sep="\n\n",
                    )
                )
            else:
                units.extend(
                    _split_oversized_code_block(
                        block=block_text,
                        max_tokens=max_tokens,
                        slice_tokens=slice_tokens,
                        section_heading=sec_heading,
                        is_section_start=sec_start,
                    )
                )
        else:
            units.extend(
                _split_paragraph_to_units(
                    paragraph=block_text,
                    max_tokens=max_tokens,
                    slice_tokens=slice_tokens,
                    section_heading=sec_heading,
                    is_section_start=sec_start,
                )
            )

    return units


def _join_units(units: list[_Unit]) -> str:
    if not units:
        return ""
    parts = [units[0].text]
    for unit in units[1:]:
        parts.append(unit.join_sep)
        parts.append(unit.text)
    return "".join(parts)


def _extract_overlap_prefix(text: str, max_overlap_tokens: int) -> str:
    """Extract up to max_overlap_tokens from the tail of text along sentence/token boundaries."""
    if max_overlap_tokens <= 0 or not text:
        return ""

    matches = list(_TOKEN_RE.finditer(text))
    total_tokens = len(matches)
    if total_tokens <= 1:
        return ""

    effective_cap = min(max_overlap_tokens, total_tokens - 1)
    if effective_cap <= 0:
        return ""

    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text.strip()) if s.strip()]
    if len(sentences) > 1:
        chosen: list[str] = []
        running_tokens = 0
        for sentence in reversed(sentences):
            sent_tokens = estimate_token_count(sentence)
            if running_tokens + sent_tokens <= effective_cap:
                chosen.append(sentence)
                running_tokens += sent_tokens
            else:
                break
        if chosen:
            chosen.reverse()
            return " ".join(chosen)

    start_pos = matches[-effective_cap].start()
    return text[start_pos:].strip()


def chunk_text(
    text: str,
    target_tokens: int = 400,
    min_tokens: int = 300,
    max_tokens: int = 500,
    overlap_ratio: float = 0.125,
    overlap_tokens: Optional[int] = None,
) -> list[TextChunk]:
    """
    Split text or Markdown into deterministic, bounded, structure-aware overlapping chunks.

    Guarantees:
    - Each emitted chunk has ``token_count <= max_tokens``.
    - Identical normalized chunk hashes within the document are deduplicated.
    - ``chunk_index`` is contiguous ``0, 1, 2, ...``.
    """
    if not (0 < min_tokens <= target_tokens <= max_tokens):
        raise ValueError(
            "Invalid token bounds: expected 0 < min_tokens <= target_tokens <= max_tokens"
        )
    if not (0.0 <= overlap_ratio < 0.5):
        raise ValueError("Invalid overlap_ratio: expected 0.0 <= overlap_ratio < 0.5")
    if overlap_tokens is not None and (overlap_tokens < 0 or overlap_tokens >= max_tokens):
        raise ValueError("Invalid overlap_tokens: expected 0 <= overlap_tokens < max_tokens")

    normalized = _normalize_newlines(text)
    if not normalized.strip():
        return []

    eff_overlap = (
        round(target_tokens * overlap_ratio) if overlap_tokens is None else overlap_tokens
    )
    eff_overlap = min(eff_overlap, max_tokens - 1)

    units = _parse_structural_units(
        text=normalized,
        target_tokens=target_tokens,
        max_tokens=max_tokens,
    )
    if not units:
        return []

    # Pack structural units into core groups, accounting for planned overlap budget on chunks > 0.
    groups: list[list[_Unit]] = []
    current_group: list[_Unit] = []
    current_tokens = 0

    def active_heading(group: list[_Unit]) -> Optional[str]:
        for item in reversed(group):
            if item.section_heading is not None:
                return item.section_heading
        return None

    def chunk_budget() -> tuple[int, int]:
        planned_overlap = eff_overlap if groups else 0
        core_target = max(1, target_tokens - planned_overlap)
        core_max = max(1, max_tokens - planned_overlap)
        return core_target, core_max

    for unit in units:
        if not current_group:
            current_group.append(unit)
            current_tokens = unit.tokens
            continue

        core_target, core_max = chunk_budget()
        curr_heading = active_heading(current_group)
        planned_overlap = eff_overlap if groups else 0
        current_with_overlap = current_tokens + planned_overlap

        # Start a new chunk cleanly at a new Markdown section if current chunk is already >= min_tokens.
        if (
            unit.is_section_start
            and unit.section_heading is not None
            and curr_heading is not None
            and unit.section_heading != curr_heading
            and current_with_overlap >= min_tokens
        ):
            groups.append(current_group)
            current_group = [unit]
            current_tokens = unit.tokens
            continue

        if current_tokens + unit.tokens <= core_target:
            current_group.append(unit)
            current_tokens += unit.tokens
            continue

        # If still below min_tokens, keep packing up to core_max to avoid tiny fragments.
        if current_with_overlap < min_tokens and current_tokens + unit.tokens <= core_max:
            current_group.append(unit)
            current_tokens += unit.tokens
            continue

        # Flush current group and begin a new one.
        groups.append(current_group)
        current_group = [unit]
        current_tokens = unit.tokens

    if current_group:
        groups.append(current_group)

    # Merge a tiny trailing same-section orphan chunk into the previous group when safe (<= max_tokens).
    if len(groups) >= 2:
        last_group = groups[-1]
        prev_group = groups[-2]
        prev_overlap_budget = eff_overlap if len(groups) >= 3 else 0
        last_tokens = sum(u.tokens for u in last_group)
        prev_tokens = sum(u.tokens for u in prev_group)
        same_section = active_heading(last_group) == active_heading(prev_group)
        if (
            same_section
            and (last_tokens + eff_overlap) < min_tokens
            and (prev_overlap_budget + prev_tokens + last_tokens) <= max_tokens
        ):
            prev_group.extend(last_group)
            groups.pop()

    # Materialize chunks with deterministic overlap, hard max_tokens clamp, and deduplication.
    chunks: list[TextChunk] = []
    seen_hashes: set[str] = set()
    prev_core_text = ""

    for group in groups:
        core_text = _join_units(group).strip()
        if not core_text:
            continue

        core_tokens = estimate_token_count(core_text)
        if prev_core_text and eff_overlap > 0:
            max_allowed_overlap = min(eff_overlap, max(0, max_tokens - core_tokens))
            overlap_prefix = _extract_overlap_prefix(prev_core_text, max_allowed_overlap)
        else:
            overlap_prefix = ""

        if overlap_prefix:
            sep = "\n\n" if ("\n" in overlap_prefix or "\n" in core_text) else " "
            full_text = f"{overlap_prefix}{sep}{core_text}".strip()
        else:
            full_text = core_text

        token_count = estimate_token_count(full_text)
        # Defensive clamp in case any whitespace/boundary edge case approaches max_tokens.
        if token_count > max_tokens:
            full_text = core_text
            token_count = estimate_token_count(full_text)

        content_hash = sha256_hash(full_text)
        prev_core_text = core_text

        if content_hash in seen_hashes:
            continue
        seen_hashes.add(content_hash)

        heading = active_heading(group)
        metadata: dict[str, Any] = {}
        if heading is not None:
            metadata["section_heading"] = heading

        chunks.append(
            TextChunk(
                chunk_index=len(chunks),
                content=full_text,
                content_hash=content_hash,
                token_count=token_count,
                metadata=metadata,
            )
        )

    return chunks
