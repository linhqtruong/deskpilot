"""The model-provider interface and its capability manifest.

Every provider declares a capability manifest at construction —
vision, grounding, tool calling, context window — which the loop
validates before a run starts (model-swap contract, BEAT_THEM.md
delta 10). Grounding behaviour differs measurably between models, so
an undeclared model is an uncalibrated one, and uncalibrated models do
not run.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


def parse_json_object(text: str) -> Mapping[str, object]:
    """Extract one JSON object from a model completion.

    Model-backed components (the planner, the verifier, vision
    grounding) all speak JSON to their models, and models pad: prose
    around the object, code fences, a preamble. The rule here is
    strict about the object and lenient about the wrapping — the
    first balanced ``{...}`` span must parse as a JSON object, or
    :class:`ValueError` is raised and the caller treats the reply as
    the model failure it is. A reply that merely *mentions* the right
    fields in prose is not a plan, a verdict or a coordinate.
    """
    start = text.find("{")
    if start < 0:
        raise ValueError("completion contains no JSON object")
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                raw = text[start : index + 1]
                try:
                    parsed = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"completion's JSON span does not parse: {exc}") from exc
                if not isinstance(parsed, dict):
                    raise ValueError("completion's JSON span is not an object")
                return parsed
    raise ValueError("completion contains an unterminated JSON object")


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
