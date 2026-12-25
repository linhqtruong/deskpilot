"""The grounder interface: resolving descriptions to actionable targets.

The grounder decides *where exactly*; it never decides *what to do*.
It consults the accessibility tree first and falls back to vision only
when the tree cannot resolve the target (README design principle 3),
and it reports which layer resolved each target so the trace can hold
the layer mix accountable.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from deskpilot.types import GroundedTarget, StateView


@runtime_checkable
class Grounder(Protocol):
    """Resolves target descriptions against a captured state view."""

    def resolve(self, target: str, state: StateView) -> GroundedTarget:
        """Resolve ``target`` (e.g. "the Export button") within ``state``.

        The returned target names the grounding layer that produced it.
        A grounder that cannot resolve the target raises rather than
        guessing coordinates: a wrong click is worse than no click.
        """
        ...
