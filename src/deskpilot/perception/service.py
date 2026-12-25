"""The perception service: one state view from every provider.

Composes the registered providers under the accessibility-first
policy: the AX view is authoritative, and a screenshot is attached
only when the tree is insufficient for the step at hand. The merge
policy lands in Stage 2 with the providers it composes.
"""

from __future__ import annotations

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
        """Capture the merged state view for the current step."""
        raise NotImplementedError(
            "PerceptionService.capture is implemented in Stage 2 (perception)"
        )
