"""The perception provider interface: one capture, one state view."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from deskpilot.types import StateView


@runtime_checkable
class PerceptionProvider(Protocol):
    """Captures a state view from one perception source."""

    def capture(self) -> StateView:
        """Capture the current state from this provider's source."""
        ...
