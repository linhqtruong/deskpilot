"""The API provider: a hosted model as an optional comparison arm.

Exists so the paper can run one frontier model through the *identical*
loop and harness as the local arm (SPEC: pluggable model provider).
It is a model endpoint behind DeskPilot's own loop — never a vendor's
agent tooling or runtime, which the from-scratch constraint forbids.
Credentials come from the environment, never from committed files.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

from deskpilot.providers.base import ChatMessage, Completion, ModelCapabilities

if TYPE_CHECKING:
    from collections.abc import Sequence


@dataclass(frozen=True, slots=True)
class APIConfig:
    """Endpoint and model selection for a hosted model API."""

    model: str
    base_url: str
    api_key_env: str
    capabilities: ModelCapabilities | None = None


class APIProvider:
    """A :class:`~deskpilot.providers.base.ModelProvider` over an API."""

    def __init__(self, config: APIConfig) -> None:
        """Bind the provider to an API configuration."""
        self._config = config

    @property
    def capabilities(self) -> ModelCapabilities:
        """The declared capabilities of the configured API model."""
        if self._config.capabilities is None:
            raise RuntimeError(
                "APIProvider requires a declared capability manifest for its model "
                "(model-swap contract, BEAT_THEM.md delta 10)"
            )
        return self._config.capabilities

    @property
    def api_key(self) -> str:
        """The API key, read from the environment at access time."""
        key = os.environ.get(self._config.api_key_env)
        if not key:
            raise RuntimeError(
                f"API key environment variable {self._config.api_key_env!r} is not set"
            )
        return key

    def complete(
        self, messages: Sequence[ChatMessage], *, max_tokens: int | None = None
    ) -> Completion:
        """Complete a conversation against the hosted model."""
        raise NotImplementedError("APIProvider.complete is implemented in Stage 3 (agent loop)")
