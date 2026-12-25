"""The Ollama provider: local open-weight models (the default).

Local-first is a structural property of this project, not a setting:
in the default configuration no screen content ever leaves the
machine. The HTTP transport lands in Stage 3 with the agent loop;
this module fixes the configuration and the capability contract.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from deskpilot.providers.base import ChatMessage, Completion, ModelCapabilities

if TYPE_CHECKING:
    from collections.abc import Sequence


@dataclass(frozen=True, slots=True)
class OllamaConfig:
    """Connection and model selection for a local Ollama server."""

    model: str
    base_url: str = "http://localhost:11434"
    capabilities: ModelCapabilities | None = None


class OllamaProvider:
    """A :class:`~deskpilot.providers.base.ModelProvider` over Ollama."""

    def __init__(self, config: OllamaConfig) -> None:
        """Bind the provider to a local model configuration."""
        self._config = config

    @property
    def capabilities(self) -> ModelCapabilities:
        """The declared capabilities of the configured local model."""
        if self._config.capabilities is None:
            raise RuntimeError(
                "OllamaProvider requires a declared capability manifest for its model "
                "(model-swap contract, BEAT_THEM.md delta 10)"
            )
        return self._config.capabilities

    def complete(
        self, messages: Sequence[ChatMessage], *, max_tokens: int | None = None
    ) -> Completion:
        """Complete a conversation against the local model."""
        raise NotImplementedError("OllamaProvider.complete is implemented in Stage 3 (agent loop)")
