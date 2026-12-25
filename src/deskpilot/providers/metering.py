"""The metering provider wrapper: cost accounting for a run.

Cost per successful task is one of the program's headline metrics
(BEAT_THEM.md), and it can only be reported if every model call is
counted as it happens — not reconstructed afterwards. This wrapper
sits between the loop's components and the real provider, accumulates
calls, tokens and wall-clock time, and hands the orchestrator a
:class:`~deskpilot.types.CostAccounting` snapshot whenever it asks.
The wrapped provider's replies pass through untouched; metering
observes, it never interprets.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from deskpilot.providers.base import ChatMessage, Completion, ModelCapabilities
from deskpilot.types import CostAccounting

if TYPE_CHECKING:
    from collections.abc import Sequence

    from deskpilot.providers.base import ModelProvider


class MeteredProvider:
    """A :class:`~deskpilot.providers.base.ModelProvider` that counts its calls."""

    def __init__(self, inner: ModelProvider) -> None:
        """Wrap ``inner``; accounting starts at zero."""
        self._inner = inner
        self._model_calls = 0
        self._tokens_in = 0
        self._tokens_out = 0
        self._wall_clock_s = 0.0

    @property
    def inner(self) -> ModelProvider:
        """The wrapped provider."""
        return self._inner

    @property
    def capabilities(self) -> ModelCapabilities:
        """The wrapped provider's declared capabilities."""
        return self._inner.capabilities

    def complete(
        self, messages: Sequence[ChatMessage], *, max_tokens: int | None = None
    ) -> Completion:
        """Complete through the wrapped provider, metering the call.

        A call that raises is still a call: it is counted, with its
        wall-clock time, before the exception propagates — failed
        attempts are part of a run's true cost.
        """
        started = time.monotonic()
        try:
            completion = self._inner.complete(messages, max_tokens=max_tokens)
        finally:
            self._model_calls += 1
            self._wall_clock_s += time.monotonic() - started
        self._tokens_in += completion.tokens_in
        self._tokens_out += completion.tokens_out
        return completion

    def snapshot(self) -> CostAccounting:
        """The accumulated accounting since construction or :meth:`reset`."""
        return CostAccounting(
            model_calls=self._model_calls,
            tokens_in=self._tokens_in,
            tokens_out=self._tokens_out,
            wall_clock_s=self._wall_clock_s,
        )

    def reset(self) -> None:
        """Zero the accumulated accounting."""
        self._model_calls = 0
        self._tokens_in = 0
        self._tokens_out = 0
        self._wall_clock_s = 0.0
