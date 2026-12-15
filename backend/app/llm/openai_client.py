"""
OpenAI LLM Client using httpx.AsyncClient with injectable transport for offline testing.
Handles structured JSON output mode, token usage extraction, cost estimation,
secret redaction, and Langfuse tracing.
"""

from __future__ import annotations

import time
from typing import Any, Optional

import httpx

from backend.app.core.config import settings
from backend.app.llm.base import LLMClient, LLMRequest, LLMResult
from backend.app.llm.pricing import estimate_cost_usd
from backend.app.observability.redaction import redact_secrets
from backend.app.observability.tracing import trace_generation


class OpenAIClient(LLMClient):
    """Async OpenAI Chat Completions client conforming to LLMClient."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: str = "https://api.openai.com/v1",
        default_model: str = "gpt-4o-mini",
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        resolved_key = api_key if api_key is not None else (settings.OPENAI_API_KEY or "")
        if not resolved_key.strip():
            raise ValueError("OPENAI_API_KEY is not configured in environment or settings.")

        self.api_key = resolved_key.strip()
        self.base_url = base_url.rstrip("/")
        self.default_model = default_model
        self.transport = transport

    def _scrub(self, text: str) -> str:
        scrubbed = redact_secrets(text)
        if self.api_key and self.api_key in scrubbed:
            scrubbed = scrubbed.replace(self.api_key, "[REDACTED_OPENAI_KEY]")
        return scrubbed

    async def generate(self, request: LLMRequest) -> LLMResult:
        model_name = request.model or self.default_model
        payload: dict[str, Any] = {
            "model": model_name,
            "messages": [
                {"role": m.role, "content": m.content} for m in request.messages
            ],
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
        }
        if request.response_format is not None:
            payload["response_format"] = request.response_format

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        start_time = time.perf_counter()
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                transport=self.transport,
                timeout=60.0,
            ) as client:
                response = await client.post("/chat/completions", json=payload, headers=headers)
                response.raise_for_status()
                data = response.json()

            latency_ms = (time.perf_counter() - start_time) * 1000.0
            choices = data.get("choices") or []
            if not choices:
                raise RuntimeError("OpenAI response contained no choices.")

            message = choices[0].get("message") or {}
            text_content = str(message.get("content") or "").strip()

            usage = data.get("usage") or {}
            input_tokens = int(usage.get("prompt_tokens") or 0)
            output_tokens = int(usage.get("completion_tokens") or 0)
            total_tokens = int(usage.get("total_tokens") or (input_tokens + output_tokens))

            cost_usd = estimate_cost_usd(model_name, input_tokens, output_tokens)
            trace_id = trace_generation(
                name=f"llm_{request.role_name}",
                model=model_name,
                input_data=[m.model_dump() for m in request.messages],
                output_data=text_content,
                usage={
                    "input": input_tokens,
                    "output": output_tokens,
                    "total": total_tokens,
                },
                metadata={
                    "provider": "openai",
                    "role": request.role_name,
                    "cost_usd": cost_usd,
                },
                latency_ms=latency_ms,
                user_id=request.user_id,
                session_id=request.session_id,
            )

            return LLMResult(
                content=text_content,
                model=model_name,
                provider="openai",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total_tokens=total_tokens,
                estimated_cost_usd=cost_usd,
                latency_ms=round(latency_ms, 2),
                trace_id=trace_id,
            )
        except Exception as exc:
            latency_ms = (time.perf_counter() - start_time) * 1000.0
            clean_err = self._scrub(str(exc))
            raise RuntimeError(
                f"OpenAI API error after {latency_ms:.2f} ms: {clean_err}"
            ) from None
