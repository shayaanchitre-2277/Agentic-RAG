"""
YAML-backed Role-to-Model Registry and provider factory (Phase 3, M3.1).

Loads role mappings from ``backend/config/models.yaml``, supports ``LLM_PROVIDER=fake``
offline overrides, and warns at startup if ``judge`` and ``synthesiser`` resolve to the
same ``(provider, model)`` pair.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, Optional

import yaml
from pydantic import BaseModel, Field

from backend.app.core.config import settings
from backend.app.llm.base import LLMClient
from backend.app.llm.fake_client import FakeClient
from backend.app.llm.gemini_client import GeminiClient
from backend.app.llm.openai_client import OpenAIClient

logger = logging.getLogger(__name__)


class RoleModelConfig(BaseModel):
    """Typed configuration for a single functional role in models.yaml."""

    provider: str
    model: str
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens: int = Field(default=1024, ge=1, le=8192)


class ModelRegistry:
    """Loads role-to-model definitions from YAML and builds provider clients."""

    def __init__(self, config_path: Optional[Path | str] = None) -> None:
        self.config_path = Path(config_path or settings.MODELS_CONFIG_PATH)
        self.roles: Dict[str, RoleModelConfig] = self._load_roles(self.config_path)
        self._check_independent_judge()

    @staticmethod
    def _load_roles(path: Path) -> Dict[str, RoleModelConfig]:
        if not path.exists():
            raise FileNotFoundError(f"Model registry config not found: {path}")

        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        roles_raw = raw.get("roles") or {}
        if not isinstance(roles_raw, dict):
            raise ValueError(f"Invalid 'roles' mapping in {path}")

        return {
            str(role_name).lower().strip(): RoleModelConfig.model_validate(cfg)
            for role_name, cfg in roles_raw.items()
        }

    def _check_independent_judge(self) -> None:
        judge = self.roles.get("judge")
        synthesiser = self.roles.get("synthesiser")
        if judge is None or synthesiser is None:
            return

        if (judge.provider.lower(), judge.model.lower()) == (
            synthesiser.provider.lower(),
            synthesiser.model.lower(),
        ):
            logger.warning(
                "Independent-judge guardrail warning: 'judge' and 'synthesiser' both "
                "resolve to (%s, %s). Use a distinct model/provider for judging.",
                judge.provider,
                judge.model,
            )

    def get_role_config(self, role_name: str) -> RoleModelConfig:
        key = role_name.lower().strip()
        if key in self.roles:
            return self.roles[key]
        if "default" in self.roles:
            return self.roles["default"]
        return RoleModelConfig(provider="gemini", model=settings.GEMINI_DEFAULT_MODEL)

    def get_client(self, role_name: str = "default") -> LLMClient:
        env_provider = settings.LLM_PROVIDER.lower().strip()
        if env_provider == "fake":
            return FakeClient()

        role_cfg = self.get_role_config(role_name)
        provider = role_cfg.provider.lower().strip()
        if provider == "fake":
            return FakeClient()
        if provider == "gemini":
            return GeminiClient()
        if provider == "openai":
            return OpenAIClient(default_model=role_cfg.model)
        raise ValueError(
            f"Unsupported provider '{role_cfg.provider}' for role '{role_name}'. "
            "Supported LLM providers: 'gemini', 'openai', 'fake'."
        )


_default_registry: Optional[ModelRegistry] = None


def get_model_registry() -> ModelRegistry:
    """Return the cached default ModelRegistry loaded from settings.MODELS_CONFIG_PATH."""
    global _default_registry
    if _default_registry is None:
        _default_registry = ModelRegistry()
    return _default_registry


def resolve_model_for_role(role_name: str) -> str:
    """Return the configured model string for a given role."""
    registry = get_model_registry()
    key = role_name.lower().strip()
    if key in registry.roles:
        return registry.roles[key].model
    return settings.GEMINI_DEFAULT_MODEL


def get_llm_client(role_name: str = "default") -> LLMClient:
    """
    Factory function providing the active LLMClient based on settings.LLM_PROVIDER
    and the YAML role registry.
    """
    provider = settings.LLM_PROVIDER.lower().strip()
    if provider == "fake":
        return FakeClient()
    if provider == "gemini" and role_name == "default":
        return GeminiClient()
    if provider == "openai" and role_name == "default":
        return OpenAIClient()
    if provider in {"gemini", "openai"}:
        return get_model_registry().get_client(role_name)
    raise ValueError(
        f"Unsupported LLM_PROVIDER: '{provider}'. Supported: 'gemini', 'openai', 'fake'"
    )
