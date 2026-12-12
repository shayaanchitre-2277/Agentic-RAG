"""
Citation extraction and strict validation against retrieved context IDs (Phase 2, M2.3).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from backend.app.schemas.retrieval import RetrievedChunk

_CITATION_PATTERN = re.compile(r"\[(\d+)\]")


class InvalidCitationError(ValueError):
    """Raised when an LLM answer references citation numbers absent from evidence context."""

    def __init__(self, invalid_ids: list[int], valid_ids: set[int]) -> None:
        self.invalid_ids = invalid_ids
        self.valid_ids = valid_ids
        super().__init__(
            f"Answer contains invalid citation IDs {invalid_ids}; "
            f"valid evidence IDs are {sorted(valid_ids)}."
        )


@dataclass
class CitationValidationResult:
    """Validated citation mapping returned by ``validate_citations``."""

    valid_numbers: list[int]
    invalid_numbers: list[int]
    cited_chunks: dict[int, RetrievedChunk]


def extract_citation_numbers(answer_text: str) -> list[int]:
    """Extract `[n]` citation markers in order of first appearance, deduplicated."""
    seen: set[int] = set()
    ordered: list[int] = []
    for match in _CITATION_PATTERN.finditer(answer_text):
        num = int(match.group(1))
        if num not in seen:
            seen.add(num)
            ordered.append(num)
    return ordered


def validate_citations(
    answer_text: str,
    id_to_chunk: dict[int, RetrievedChunk],
    *,
    strict: bool = True,
) -> CitationValidationResult:
    """
    Validate all `[n]` markers in ``answer_text`` against ``id_to_chunk``.

    When ``strict=True``, raises ``InvalidCitationError`` if any invented or
    out-of-range citation ID is present.
    """
    extracted = extract_citation_numbers(answer_text)
    valid_ids = set(id_to_chunk.keys())

    valid_numbers: list[int] = []
    invalid_numbers: list[int] = []
    for num in extracted:
        if num in valid_ids:
            valid_numbers.append(num)
        else:
            invalid_numbers.append(num)

    if strict and invalid_numbers:
        raise InvalidCitationError(invalid_ids=invalid_numbers, valid_ids=valid_ids)

    cited_chunks = {num: id_to_chunk[num] for num in valid_numbers}
    return CitationValidationResult(
        valid_numbers=valid_numbers,
        invalid_numbers=invalid_numbers,
        cited_chunks=cited_chunks,
    )
