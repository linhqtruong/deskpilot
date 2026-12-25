"""The Ollama provider: local open-weight models (the default).

Local-first is a structural property of this project, not a setting:
in the default configuration no screen content ever leaves the
machine. Stage 3 implements :meth:`OllamaProvider.complete` against
Ollama's ``/api/chat`` endpoint through the injectable transport seam
(:mod:`deskpilot.providers.transport`), so the provider is exercised
end to end in tests with a stub transport and only ever talks to a
real server when a run is wired to one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from deskpilot.providers.base import ChatMessage, Completion, ModelCapabilities
from deskpilot.providers.transport import Transport, urllib_transport

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


def _count(data: Mapping[str, object], key: str) -> int:
    """Read a non-negative integer count from a reply, defaulting to 0."""
    value = data.get(key, 0)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RuntimeError(f"Ollama reply field {key!r} is not a count: {value!r}")
    return value


@dataclass(frozen=True, slots=True)
class OllamaConfig:
    """Connection and model selection for a local Ollama server."""

    model: str
    base_url: str = "http://localhost:11434"
    capabilities: ModelCapabilities | None = None
    temperature: float | None = None
    """Sampling temperature to request, or None to send none.

    Ollama applies its own default when no temperature is sent, so a
    run that needs deterministic sampling (an eval, a smoke) must ask
    for it explicitly — until this field existed the provider could
    not ask at all.
    """


class OllamaProvider:
    """A :class:`~deskpilot.providers.base.ModelProvider` over Ollama."""

    def __init__(self, config: OllamaConfig, *, transport: Transport | None = None) -> None:
        """Bind the provider to a local model configuration.

        ``transport`` is the HTTP seam; tests inject a stub, real runs
        use the stdlib default.
        """
        self._config = config
        self._transport = transport if transport is not None else urllib_transport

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
        """Complete a conversation against the local model.

        Raises :class:`RuntimeError` when no capability manifest was
        declared, when the transport fails, or when the reply does
        not carry a message with text content — a malformed reply is
        a model failure, never an empty completion.
        """
        _ = self.capabilities
        payload: dict[str, object] = {
            "model": self._config.model,
            "messages": [
                {"role": message.role, "content": message.content} for message in messages
            ],
            "stream": False,
        }
        options: dict[str, object] = {}
        if max_tokens is not None:
            options["num_predict"] = max_tokens
        if self._config.temperature is not None:
            options["temperature"] = self._config.temperature
        if options:
            payload["options"] = options
        url = f"{self._config.base_url.rstrip('/')}/api/chat"
        data = self._transport(url, payload, {})
        message = data.get("message")
        if not isinstance(message, dict):
            raise RuntimeError(f"Ollama reply carries no message object: {data!r}")
        content = message.get("content")
        if not isinstance(content, str):
            raise RuntimeError(f"Ollama reply message carries no text content: {message!r}")
        model = data.get("model")
        return Completion(
            text=content,
            model=model if isinstance(model, str) else self._config.model,
            tokens_in=_count(data, "prompt_eval_count"),
            tokens_out=_count(data, "eval_count"),
        )
