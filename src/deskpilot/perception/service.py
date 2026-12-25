"""The perception service: one state view from every provider.

Composes the registered providers under the accessibility-first
policy (README design principle 3): providers are consulted in
priority order and the first view with a usable tree is
authoritative. "Usable" means more than a lone window root — a window
with no elements inside it is a canvas the tree cannot describe, so
the fallback is consulted for it too. A screenshot is therefore
captured only when the accessibility tree is empty or root-only —
a canvas app, a game, a tree the system refused to expose — which
keeps the common path cheap and reserves the vision fallback for
when it is genuinely needed. When no provider sees elements, the
returned view still carries whatever the fallback produced (a
screenshot reference) so the loop can escalate to vision grounding
instead of flying blind.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from deskpilot.types import StateView

if TYPE_CHECKING:
    from collections.abc import Sequence

    from deskpilot.perception.base import PerceptionProvider


class PerceptionService:
    """Presents every perception provider as a single capture call."""

    def __init__(self, providers: Sequence[PerceptionProvider]) -> None:
        """Compose ``providers`` in priority order (AX first)."""
        self._providers = tuple(providers)

    @property
    def providers(self) -> tuple[PerceptionProvider, ...]:
        """The composed providers, in priority order."""
        return self._providers

    def capture(self) -> StateView:
        """Capture the merged state view for the current step.

        Raises :class:`RuntimeError` when no providers are registered:
        a service that can see nothing must say so, not fabricate an
        empty view.
        """
        if not self._providers:
            raise RuntimeError("PerceptionService has no providers registered")
        views: list[StateView] = []
        for provider in self._providers:
            view = provider.capture()
            if view.element_count > 1:
                return view
            views.append(view)
        merged = views[0]
        for fallback in views[1:]:
            if fallback.screenshot_ref is not None:
                merged = replace(
                    merged,
                    screenshot_ref=fallback.screenshot_ref,
                    summary=f"{merged.summary}; fallback: {fallback.summary}",
                )
                break
        return merged
