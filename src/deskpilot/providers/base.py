"""The model-provider interface and its capability manifest.

Every provider declares a capability manifest at construction —
vision, grounding, tool calling, context window — which the loop
validates before a run starts (model-swap contract, BEAT_THEM.md
delta 10). Grounding behaviour differs measurably between models, so
an undeclared model is an uncalibrated one, and uncalibrated models do
not run.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Sequence


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """One message in a provider conversation."""

    role: str
    content: str


@dataclass(frozen=True, slots=True)
class Completion:
    """A provider's reply, with the accounting the trace requires."""

    text: str
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0


@dataclass(frozen=True, slots=True)
class ModelCapabilities:
    """What a model can be trusted with, declared up front."""

    model_id: str
    vision: bool
    grounding: bool
    tool_calling: bool
    context_window: int


@runtime_checkable
class ModelProvider(Protocol):
    """One interface behind every brain the loop can use."""

    @property
    def capabilities(self) -> ModelCapabilities:
        """The declared capabilities of the attached model."""
        ...

    def complete(
        self, messages: Sequence[ChatMessage], *, max_tokens: int | None = None
    ) -> Completion:
        """Complete a conversation and return the reply with accounting."""
        ...
