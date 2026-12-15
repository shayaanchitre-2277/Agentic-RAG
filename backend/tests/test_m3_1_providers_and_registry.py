"""
Offline unit tests + integration-marked smoke stubs for Phase 3 Milestone M3.1:
  - Token pricing & USD cost estimation (pricing.py)
  - OpenAIClient with httpx.MockTransport (zero live network)
  - ModelRegistry YAML loading, role swapping, LLM_PROVIDER=fake, judge==synthesiser warning
  - generate_structured Pydantic v2 validation & 1-retry repair loop
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, Field

from backend.app.core.config import settings
from backend.app.llm.base import LLMClient, LLMMessage, LLMRequest, LLMResult
from backend.app.llm.fake_client import FakeClient
from backend.app.llm.gemini_client import GeminiClient
from backend.app.llm.openai_client import OpenAIClient
from backend.app.llm.pricing import estimate_cost_usd
from backend.app.llm.registry import ModelRegistry, get_llm_client, resolve_model_for_role
from backend.app.llm.structured import StructuredOutputError, generate_structured


class _SequenceMockClient(LLMClient):
    """Deterministic sequence LLM double for testing structured output retries."""

    def __init__(self, responses: list[str]) -> None:
        self.responses = list(responses)
        self.requests: list[LLMRequest] = []

    async def generate(self, request: LLMRequest) -> LLMResult:
        self.requests.append(request)
        idx = len(self.requests) - 1
        content = self.responses[idx]
        return LLMResult(
            content=content,
            model="fake-model-v1",
            provider="fake",
            input_tokens=20,
            output_tokens=10,
            total_tokens=30,
            estimated_cost_usd=0.0,
        )


class _TicketVerdict(BaseModel):
    ticket_id: str = Field(..., min_length=1)
    is_blocker: bool
    confidence: float = Field(..., ge=0.0, le=1.0)


# ---------------------------------------------------------------------------
# 1. Pricing & Cost Accounting Tests
# ---------------------------------------------------------------------------


def test_estimate_cost_usd_for_gemini_openai_fake_and_unknown(caplog):
    # gemini-3.8-flash: $0.10 / 1M input, $0.40 / 1M output
    gemini_cost = estimate_cost_usd("gemini-3.8-flash", 1_000_000, 500_000)
    assert gemini_cost == pytest.approx(0.30, rel=1e-6)

    # gpt-4o-mini: $0.15 / 1M input, $0.60 / 1M output
    openai_cost = estimate_cost_usd("gpt-4o-mini", 2_000_000, 1_000_000)
    assert openai_cost == pytest.approx(0.90, rel=1e-6)

    # Fake models always $0.0
    assert estimate_cost_usd("fake-model-v1", 500_000, 500_000) == 0.0

    # Unknown model logs warning and returns 0.0
    with caplog.at_level(logging.WARNING):
        unknown_cost = estimate_cost_usd("unknown-model-xyz", 1000, 1000)
    assert unknown_cost == 0.0
    assert "Unknown model 'unknown-model-xyz'" in caplog.text


# ---------------------------------------------------------------------------
# 2. OpenAIClient Tests (MockTransport, Zero Network)
# ---------------------------------------------------------------------------


def test_openai_client_requires_api_key(monkeypatch):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        OpenAIClient()


@pytest.mark.anyio
async def test_openai_client_generate_with_mock_transport_and_redaction(monkeypatch):
    monkeypatch.setattr(settings, "LANGFUSE_ENABLED", False)
    seen_payloads: list[dict[str, Any]] = []
    synthetic_key = "sk-" + "DummyOpenAIKey1234567890abcdef"

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {synthetic_key}"
        seen_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": '{"ticket_id": "SCRUM-5", "is_blocker": true}',
                        },
                    }
                ],
                "usage": {
                    "prompt_tokens": 1000,
                    "completion_tokens": 500,
                    "total_tokens": 1500,
                },
            },
        )

    client = OpenAIClient(
        api_key=synthetic_key,
        default_model="gpt-4o-mini",
        transport=httpx.MockTransport(_ok_handler),
    )
    req = LLMRequest(
        messages=[LLMMessage(role="user", content="Check SCRUM-5")],
        role_name="judge",
        response_format={"type": "json_object"},
    )
    res = await client.generate(req)

    assert res.provider == "openai"
    assert res.model == "gpt-4o-mini"
    assert res.input_tokens == 1000
    assert res.output_tokens == 500
    assert res.total_tokens == 1500
    assert res.estimated_cost_usd == pytest.approx(0.00045, rel=1e-6)
    assert seen_payloads[0]["response_format"] == {"type": "json_object"}

    # Error path must scrub the API key
    def _err_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=f"Invalid key {synthetic_key}")

    err_client = OpenAIClient(
        api_key=synthetic_key,
        transport=httpx.MockTransport(_err_handler),
    )
    with pytest.raises(RuntimeError) as exc_info:
        await err_client.generate(req)
    assert synthetic_key not in str(exc_info.value)


# ---------------------------------------------------------------------------
# 3. ModelRegistry & YAML Config Tests
# ---------------------------------------------------------------------------


def test_model_registry_loads_default_yaml_and_independent_judge(caplog, monkeypatch):
    with caplog.at_level(logging.WARNING):
        registry = ModelRegistry("backend/config/models.yaml")

    for role in ("planner", "researcher", "verifier", "synthesiser", "judge", "embedder"):
        assert role in registry.roles

    synth = registry.get_role_config("synthesiser")
    judge = registry.get_role_config("judge")
    assert (synth.provider, synth.model) != (judge.provider, judge.model)
    assert "Independent-judge guardrail warning" not in caplog.text

    assert resolve_model_for_role("judge") == "gpt-4o-mini"
    monkeypatch.setattr(settings, "LLM_PROVIDER", "fake")
    assert isinstance(get_llm_client("judge"), FakeClient)


def test_model_registry_role_swap_and_same_judge_warning(tmp_path: Path, caplog, monkeypatch):
    yaml_path = tmp_path / "models_same_judge.yaml"
    yaml_path.write_text(
        """
roles:
  planner:
    provider: openai
    model: gpt-4o-mini
    temperature: 0.2
    max_tokens: 1024
  researcher:
    provider: gemini
    model: gemini-3.8-flash
    temperature: 0.1
    max_tokens: 1024
  verifier:
    provider: gemini
    model: gemini-3.8-flash
    temperature: 0.0
    max_tokens: 512
  synthesiser:
    provider: gemini
    model: gemini-3.8-flash
    temperature: 0.2
    max_tokens: 1024
  judge:
    provider: gemini
    model: gemini-3.8-flash
    temperature: 0.0
    max_tokens: 1024
  embedder:
    provider: local
    model: BAAI/bge-small-en-v1.5
    temperature: 0.0
    max_tokens: 512
""".strip(),
        encoding="utf-8",
    )

    with caplog.at_level(logging.WARNING):
        registry = ModelRegistry(yaml_path)

    assert "Independent-judge guardrail warning" in caplog.text
    assert registry.get_role_config("planner").provider == "openai"
    assert registry.get_role_config("planner").model == "gpt-4o-mini"

    # When LLM_PROVIDER is not fake, get_client resolves provider from YAML
    monkeypatch.setattr(settings, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test-key-not-used")
    planner_client = registry.get_client("planner")
    assert isinstance(planner_client, OpenAIClient)
    assert planner_client.default_model == "gpt-4o-mini"


# ---------------------------------------------------------------------------
# 4. Structured Output Validation & 1-Retry Repair Tests
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_generate_structured_valid_on_first_attempt():
    client = _SequenceMockClient(
        ['{"ticket_id": "SCRUM-5", "is_blocker": true, "confidence": 0.95}']
    )
    parsed, result = await generate_structured(
        client,
        [{"role": "user", "content": "Evaluate SCRUM-5"}],
        _TicketVerdict,
        role_name="judge",
    )
    assert parsed.ticket_id == "SCRUM-5"
    assert parsed.is_blocker is True
    assert parsed.confidence == pytest.approx(0.95)
    assert result.provider == "fake"
    assert len(client.requests) == 1


@pytest.mark.anyio
async def test_generate_structured_repairs_on_single_retry():
    client = _SequenceMockClient(
        [
            '{"ticket_id": "SCRUM-5", "is_blocker": true, "confidence": 1.8}',  # fails le=1.0
            '```json\n{"ticket_id": "SCRUM-5", "is_blocker": true, "confidence": 0.9}\n```',
        ]
    )
    parsed, _ = await generate_structured(
        client,
        [LLMMessage(role="user", content="Evaluate SCRUM-5")],
        _TicketVerdict,
    )
    assert parsed.confidence == pytest.approx(0.9)
    assert len(client.requests) == 2
    assert "failed JSON/schema validation" in client.requests[1].messages[-1].content


@pytest.mark.anyio
async def test_generate_structured_raises_after_one_retry_without_third_attempt():
    client = _SequenceMockClient(
        [
            "not valid json at all",
            '{"ticket_id": ""}',  # still invalid
            '{"ticket_id": "SCRUM-5", "is_blocker": true, "confidence": 0.5}',  # must not run
        ]
    )
    with pytest.raises(StructuredOutputError) as exc_info:
        await generate_structured(
            client,
            [{"role": "user", "content": "Evaluate SCRUM-5"}],
            _TicketVerdict,
        )
    assert exc_info.value.attempts == 2
    assert len(client.requests) == 2


# ---------------------------------------------------------------------------
# 5. Integration Smoke Test Stubs (Skipped in Default Offline Runs)
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.anyio
async def test_gemini_provider_live_smoke():
    if not settings.GEMINI_API_KEY:
        pytest.skip("GEMINI_API_KEY not configured")
    client = GeminiClient()
    res = await client.generate(
        LLMRequest(
            messages=[LLMMessage(role="user", content="Reply with OK.")],
            max_tokens=10,
        )
    )
    assert res.provider == "gemini"
    assert len(res.content) > 0


@pytest.mark.integration
@pytest.mark.anyio
async def test_openai_provider_live_smoke():
    if not settings.OPENAI_API_KEY:
        pytest.skip("OPENAI_API_KEY not configured")
    client = OpenAIClient()
    res = await client.generate(
        LLMRequest(
            messages=[LLMMessage(role="user", content="Reply with OK.")],
            max_tokens=10,
        )
    )
    assert res.provider == "openai"
    assert len(res.content) > 0
