"""The vision perception provider (Stage 2).

The fallback layer: screenshots, and coordinate grounding for targets
the accessibility tree cannot resolve. Vision is the last resort, not
the default — every use is recorded in the trace so the grounding-layer
mix stays measurable.
"""

from __future__ import annotations

from deskpilot.types import StateView


class VisionProvider:
    """Captures screenshots and grounds targets within them."""

    def capture(self) -> StateView:
        """Capture a screenshot as a state view."""
        raise NotImplementedError("VisionProvider.capture is implemented in Stage 2 (perception)")

    def ground(self, screenshot_ref: str, target: str) -> tuple[int, int]:
        """Locate ``target`` in the screenshot named by ``screenshot_ref``.

        Returns the target's centre coordinates in screenshot pixels.
        """
        raise NotImplementedError("VisionProvider.ground is implemented in Stage 2 (perception)")
