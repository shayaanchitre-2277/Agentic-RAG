"""
Structured JSON output generation with Pydantic v2 validation and at most 1 repair retry.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional, Sequence, TypeVar

from pydantic import BaseModel, ValidationError

from backend.app.llm.base import LLMClient, LLMMessage, LLMRequest, LLMResult

T = TypeVar("T", bound=BaseModel)

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?```$", re.DOTALL | re.IGNORECASE)


class StructuredOutputError(RuntimeError):
    """Raised when structured output fails validation on initial and repair attempts."""

    def __init__(self, message: str, *, last_error: str, attempts: int) -> None:
        self.last_error = last_error
        self.attempts = attempts
        super().__init__(message)


def _normalize_messages(messages: Sequence[LLMMessage | dict[str, Any]]) -> list[LLMMessage]:
    normalized: list[LLMMessage] = []
    for msg in messages:
        if isinstance(msg, LLMMessage):
            normalized.append(msg)
        else:
            normalized.append(LLMMessage(role=msg["role"], content=msg["content"]))
    return normalized


def _strip_json_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    match = _CODE_FENCE_RE.match(cleaned)
    if match:
        return match.group(1).strip()
    return cleaned


async def generate_structured(
    client: LLMClient,
    messages: Sequence[LLMMessage | dict[str, Any]],
    response_model: type[T],
    *,
    role_name: str = "assistant",
    model: Optional[str] = None,
    temperature: float = 0.0,
    max_tokens: int = 1024,
    user_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> tuple[T, LLMResult]:
    """
    Generate and validate a Pydantic v2 ``response_model`` from ``client``.

    On invalid JSON or Pydantic validation failure, performs **at most 1 repair retry**
    passing the exact validation error back to the model. Raises ``StructuredOutputError``
    if the repair retry also fails.
    """
    schema_json = json.dumps(response_model.model_json_schema(), indent=2)
    schema_instruction = LLMMessage(
        role="system",
        content=(
            "Respond ONLY with a valid JSON object matching this exact JSON Schema:\n"
            f"{schema_json}"
        ),
    )

    base_messages = _normalize_messages(messages)
    attempt_messages = [schema_instruction, *base_messages]

    last_error = ""
    for attempt in (1, 2):
        request = LLMRequest(
            messages=attempt_messages,
            role_name=role_name,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
            user_id=user_id,
            session_id=session_id,
        )
        result = await client.generate(request)
        candidate_json = _strip_json_fences(result.content)

        try:
            parsed = response_model.model_validate_json(candidate_json)
            return parsed, result
        except (ValidationError, ValueError) as exc:
            last_error = str(exc)
            if attempt == 2:
                raise StructuredOutputError(
                    f"Structured output for {response_model.__name__} failed after "
                    f"1 repair retry: {last_error}",
                    last_error=last_error,
                    attempts=2,
                ) from exc

            attempt_messages = [
                *attempt_messages,
                LLMMessage(role="assistant", content=result.content),
                LLMMessage(
                    role="user",
                    content=(
                        "Your previous output failed JSON/schema validation with this error:\n"
                        f"{last_error}\n"
                        "Return ONLY a corrected JSON object matching the schema."
                    ),
                ),
            ]

    raise StructuredOutputError(  # pragma: no cover
        f"Structured output for {response_model.__name__} failed.",
        last_error=last_error,
        attempts=2,
    )
