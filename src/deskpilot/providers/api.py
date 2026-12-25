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
from deskpilot.providers.transport import Transport, urllib_transport

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


def _usage_count(usage: Mapping[str, object], key: str) -> int:
    """Read a non-negative integer count from a reply's usage object."""
    value = usage.get(key, 0)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RuntimeError(f"API reply usage field {key!r} is not a count: {value!r}")
    return value


@dataclass(frozen=True, slots=True)
class APIConfig:
    """Endpoint and model selection for a hosted model API."""

    model: str
    base_url: str
    api_key_env: str
    capabilities: ModelCapabilities | None = None


class APIProvider:
    """A :class:`~deskpilot.providers.base.ModelProvider` over an API."""

    def __init__(self, config: APIConfig, *, transport: Transport | None = None) -> None:
        """Bind the provider to an API configuration.

        ``transport`` is the HTTP seam; tests inject a stub, real runs
        use the stdlib default.
        """
        self._config = config
        self._transport = transport if transport is not None else urllib_transport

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
        """Complete a conversation against the hosted model.

        Speaks the OpenAI-style ``/chat/completions`` shape. The API
        key is read from the environment at call time (see
        :attr:`api_key`) and sent as a bearer token — it is never
        stored on the provider. Raises :class:`RuntimeError` when no
        capability manifest was declared, when the key is unset, when
        the transport fails, or when the reply carries no text choice.
        """
        _ = self.capabilities
        payload: dict[str, object] = {
            "model": self._config.model,
            "messages": [
                {"role": message.role, "content": message.content} for message in messages
            ],
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        url = f"{self._config.base_url.rstrip('/')}/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        data = self._transport(url, payload, headers)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise RuntimeError(f"API reply carries no choices: {data!r}")
        first = choices[0]
        if not isinstance(first, dict):
            raise RuntimeError(f"API reply choice is not an object: {first!r}")
        message = first.get("message")
        if not isinstance(message, dict):
            raise RuntimeError(f"API reply choice carries no message: {first!r}")
        content = message.get("content")
        if not isinstance(content, str):
            raise RuntimeError(f"API reply message carries no text content: {message!r}")
        usage = data.get("usage")
        tokens_in = tokens_out = 0
        if isinstance(usage, dict):
            tokens_in = _usage_count(usage, "prompt_tokens")
            tokens_out = _usage_count(usage, "completion_tokens")
        model = data.get("model")
        return Completion(
            text=content,
            model=model if isinstance(model, str) else self._config.model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )
