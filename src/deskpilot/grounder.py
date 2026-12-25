"""The grounder: resolving descriptions to actionable targets.

The grounder decides *where exactly*; it never decides *what to do*.
It consults the accessibility tree first and falls back to vision only
when the tree cannot resolve the target (README design principle 3),
and it reports which layer resolved each target so the trace can hold
the layer mix accountable.

Stage 3 implementations:

- :class:`AXGrounder` resolves against the last captured snapshot of
  an AX backend — exact title matches first, then containment, with
  role words in the description (``"the Save button"``) understood as
  descriptions of the element, not part of its title.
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

from deskpilot.perception.elements import AXElement, normalise_text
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
    """A target description could not be resolved against the state."""


_ROLE_SUFFIXES = (
    "text area",
    "text field",
    "menu item",
    "radio button",
    "check box",
    "button",
    "field",
    "checkbox",
    "link",
    "tab",
    "slider",
    "item",
)
"""Role words a description may end with that are not part of a title."""


def _candidate_keys(target: str) -> list[str]:
    """The title keys to try for ``target``, most specific first.

    The description with its leading article removed, then the same
    with a trailing role word removed: ``"the Save button"`` tries
    ``"save button"`` and then ``"save"``.
    """
    base = normalise_text(target)
    if base.startswith("the "):
        base = base[len("the ") :]
    keys = [base]
    for suffix in _ROLE_SUFFIXES:
        if base.endswith(f" {suffix}"):
            keys.append(base[: -len(suffix) - 1])
            break
    return [key for key in keys if key]


def _to_target(description: str, element: AXElement) -> GroundedTarget:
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
    )


class AXGrounder:
    """Resolves targets against the accessibility tree's last snapshot."""

    def __init__(self, backend: AXBackend) -> None:
        """Bind the grounder to the backend perception captures through."""
        self._backend = backend

    def resolve(self, target: str, state: StateView) -> GroundedTarget:
        """Resolve ``target`` in the snapshot ``state`` was captured from.

        Raises :class:`GroundingError` when no snapshot exists, when
        the snapshot is not the one the state view summarises (the
        plan was made against a different world), or when no element
        matches — exactly, then by containment, enabled elements
        preferred at each pass.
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
        keys = _candidate_keys(target)
        if not keys:
            raise GroundingError("cannot resolve an empty target description")
        elements = snapshot.elements
        for key in keys:
            for element in elements:
                if element.enabled and normalise_text(element.title) == key:
                    return _to_target(target, element)
            for element in elements:
                if normalise_text(element.title) == key:
                    return _to_target(target, element)
        for key in keys:
            for element in elements:
                title = normalise_text(element.title)
                if title and element.enabled and (key in title or title in key):
                    return _to_target(target, element)
            for element in elements:
                title = normalise_text(element.title)
                if title and (key in title or title in key):
                    return _to_target(target, element)
        raise GroundingError(
            f"no accessibility element matches {target!r} "
            f"in {snapshot.app_name} window {snapshot.window_title!r}"
        )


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
    "AXGrounder",
    "Grounder",
    "GroundingError",
    "LayeredGrounder",
    "VisionGrounder",
]
