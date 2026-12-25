"""The accessibility-tree perception provider (Stage 2).

Reads the macOS accessibility (AX) tree of the frontmost application:
element roles, labels and frames, summarised into a
:class:`~deskpilot.types.StateView` carrying the AX revision that
actions are then bound to.
"""

from __future__ import annotations

from deskpilot.types import StateView


class AXTreeProvider:
    """Captures state from the macOS accessibility tree."""

    def capture(self) -> StateView:
        """Capture the frontmost app's AX tree as a state view."""
        raise NotImplementedError("AXTreeProvider.capture is implemented in Stage 2 (perception)")
