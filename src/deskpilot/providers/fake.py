"""The fake model provider: a deterministic brain for tests.

Stage 3 builds the agent loop against this provider, never against a
live model: replies come from a fixed script (consumed in order) or
from a responder callable that inspects the conversation — enough for
a test to play a planner that emits a real plan, a verifier that lies,
or a grounding model that answers with coordinates, all exactly
reproducibly. Every call is recorded in :attr:`FakeProvider.calls`.

Token accounting is a deterministic stand-in (whitespace-split word
counts), labelled as such: the fake exists to test the loop's logic,
and a test that asserted real tokenisation would be testing the wrong
thing. An exhausted script raises rather than improvising a reply —
a test that runs out of script has a bug, and it should fail loudly.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from deskpilot.providers.base import ChatMessage, Completion, ModelCapabilities

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


class FakeProvider:
    """A :class:`~deskpilot.providers.base.ModelProvider` with scripted replies."""

    def __init__(
        self,
        capabilities: ModelCapabilities,
        *,
        replies: Sequence[str] = (),
        responder: Callable[[Sequence[ChatMessage]], str] | None = None,
    ) -> None:
        """Script the provider with canned ``replies`` or a ``responder``.

        Exactly one reply source may be given; a responder takes
        precedence when both are supplied is *not* allowed — ambiguity
        in a test double is how tests start passing for the wrong
        reason.
        """
        if replies and responder is not None:
            raise ValueError("FakeProvider takes a reply script or a responder, not both")
        self._capabilities = capabilities
        self._replies = list(replies)
        self._responder = responder
        self.calls: list[tuple[ChatMessage, ...]] = []

    @property
    def capabilities(self) -> ModelCapabilities:
        """The declared capabilities this fake was constructed with."""
        return self._capabilities

    def complete(
        self, messages: Sequence[ChatMessage], *, max_tokens: int | None = None
    ) -> Completion:
        """Answer from the script or responder, recording the call."""
        self.calls.append(tuple(messages))
        if self._responder is not None:
            text = self._responder(messages)
        elif self._replies:
            text = self._replies.pop(0)
        else:
            raise RuntimeError(
                "FakeProvider reply script is exhausted and no responder was given; "
                "the test asked the model more questions than it scripted answers for"
            )
        tokens_in = sum(len(message.content.split()) for message in messages)
        tokens_out = len(text.split())
        return Completion(
            text=text,
            model=self._capabilities.model_id,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )
