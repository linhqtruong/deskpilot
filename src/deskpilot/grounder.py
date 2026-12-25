"""The grounder: resolving descriptions to actionable targets.

The grounder decides *where exactly*; it never decides *what to do*.
It consults the accessibility tree first and falls back to vision only
when the tree cannot resolve the target (README design principle 3),
and it reports which layer resolved each target so the trace can hold
the layer mix accountable.

Element resolution itself — title matching, role resolution, the
refusals — lives in :mod:`deskpilot.perception.resolution`, the one
service every component that answers "which element?" calls (the
finish gate's deterministic verifier included). The grounder owns
the parts that are grounding-specific: which snapshot a description
may resolve against (the one the state view summarises — a plan made
against a different world must re-perceive, not ground), and the
translation of resolution outcomes into grounded targets and
:class:`GroundingError` refusals.

Stage 3 implementations:

- :class:`AXGrounder` resolves against the last captured snapshot of
  an AX backend through the shared resolver, and carries the resolved
  element's offered action names on the target, so the loop can
  check a planned action against what the element offers *before*
  executing it.
- :class:`VisionGrounder` resolves through a screenshot and the
  vision provider's model-backed :meth:`VisionProvider.ground`.
- :class:`LayeredGrounder` composes the two in the project's policy
  order: accessibility first, vision only on a miss *and* only when
  the state actually carries a screenshot to ground against.

A grounder that cannot resolve its target raises
:class:`GroundingError`. It never guesses coordinates: a wrong click
is worse than no click.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from deskpilot.perception.elements import AXElement
from deskpilot.perception.resolution import (
    RESOLUTION_REFUSED_AMBIGUOUS,
    RESOLUTION_REFUSED_UNRESOLVED,
    RESOLUTION_ROLE,
    RESOLUTION_TITLE,
    ResolutionRefused,
    resolve_element,
)
from deskpilot.types import GroundedTarget, GroundingLayer, StateView

if TYPE_CHECKING:
    from deskpilot.perception.ax import AXBackend
    from deskpilot.perception.vision import VisionProvider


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


class GroundingError(Exception):
    """A target description could not be resolved against the state.

    ``resolution_path`` names the resolution outcome that produced
    the refusal — ``"refused-ambiguous"`` when a role reference
    matched several elements and no qualifier distinguished them,
    ``"refused-unresolved"`` when nothing matched — or is ``None``
    for failures that are not resolution outcomes at all (no
    snapshot captured, a state view from another revision).
    """

    def __init__(self, message: str, *, resolution_path: str | None = None) -> None:
        """Carry the refusal's message and, when known, its path."""
        super().__init__(message)
        self.resolution_path = resolution_path


def _to_target(description: str, element: AXElement, resolution_path: str) -> GroundedTarget:
    """Build the grounded target for a resolved accessibility element."""
    x = y = None
    if element.frame is not None:
        x, y = element.frame.centre
    return GroundedTarget(
        description=description,
        layer=GroundingLayer.ACCESSIBILITY,
        ax_path=element.handle,
        x=x,
        y=y,
        confidence=1.0,
        resolution_path=resolution_path,
        element_actions=element.actions,
    )


class AXGrounder:
    """Resolves targets against the accessibility tree's last snapshot."""

    def __init__(self, backend: AXBackend) -> None:
        """Bind the grounder to the backend perception captures through."""
        self._backend = backend

    def resolve(self, target: str, state: StateView) -> GroundedTarget:
        """Resolve ``target`` in the snapshot ``state`` was captured from.

        Resolution itself is the shared service's
        (:func:`~deskpilot.perception.resolution.resolve_element`):
        title matching first, then role resolution, refusals never
        guesses. Raises :class:`GroundingError` when no snapshot
        exists, when the snapshot is not the one the state view
        summarises (the plan was made against a different world), or
        when no path resolves the description.
        """
        snapshot = self._backend.last_snapshot()
        if snapshot is None:
            raise GroundingError(
                f"cannot resolve {target!r}: no accessibility snapshot has been captured"
            )
        if snapshot.revision != state.ax_revision:
            raise GroundingError(
                f"cannot resolve {target!r}: the state view is revision "
                f"{state.ax_revision} but the last captured snapshot is revision "
                f"{snapshot.revision}; re-perceive before grounding"
            )
        try:
            resolved = resolve_element(snapshot, target)
        except ResolutionRefused as refused:
            raise GroundingError(str(refused), resolution_path=refused.resolution_path) from refused
        return _to_target(target, resolved.element, resolved.resolution_path)


class VisionGrounder:
    """Resolves targets in a screenshot, through the vision provider."""

    def __init__(self, vision: VisionProvider) -> None:
        """Bind the grounder to the vision provider that grounds."""
        self._vision = vision

    def resolve(self, target: str, state: StateView) -> GroundedTarget:
        """Resolve ``target`` against ``state``'s screenshot.

        Raises :class:`GroundingError` when the state carries no
        screenshot — vision grounding without an image is guessing —
        or when the provider's grounding fails.
        """
        if state.screenshot_ref is None:
            raise GroundingError(
                f"cannot vision-ground {target!r}: the state view carries no screenshot"
            )
        try:
            x, y = self._vision.ground(state.screenshot_ref, target)
        except RuntimeError as exc:
            raise GroundingError(f"vision grounding failed for {target!r}: {exc}") from exc
        return GroundedTarget(
            description=target,
            layer=GroundingLayer.VISION,
            x=x,
            y=y,
        )


class LayeredGrounder:
    """Accessibility first, vision as fallback: the project's policy order."""

    def __init__(self, primary: Grounder, fallback: Grounder | None = None) -> None:
        """Compose ``primary`` (accessibility) over ``fallback`` (vision)."""
        self._primary = primary
        self._fallback = fallback

    def resolve(self, target: str, state: StateView) -> GroundedTarget:
        """Resolve via the primary; fall back only on a miss with an image.

        The fallback is consulted only when the primary could not
        resolve the target *and* the state carries a screenshot —
        vision is the expensive, imprecise layer, and reaching for it
        when there is nothing to look at would only hide the miss.
        """
        try:
            return self._primary.resolve(target, state)
        except GroundingError:
            if self._fallback is None or state.screenshot_ref is None:
                raise
            return self._fallback.resolve(target, state)


__all__ = [
    "RESOLUTION_REFUSED_AMBIGUOUS",
    "RESOLUTION_REFUSED_UNRESOLVED",
    "RESOLUTION_ROLE",
    "RESOLUTION_TITLE",
    "AXGrounder",
    "Grounder",
    "GroundingError",
    "LayeredGrounder",
    "VisionGrounder",
]
