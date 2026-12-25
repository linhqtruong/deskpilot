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
  descriptions of the element, not part of its title. When title
  matching fails and the description names a *role* (``"the
  TextArea"``), a role-resolution path resolves against the snapshot's
  elements by role, narrowed by the description's qualifiers; a role
  reference that stays ambiguous is refused, never guessed. Every
  resolution and refusal records the path that produced it
  (``"title"`` / ``"role"`` / ``"refused-ambiguous"`` /
  ``"refused-unresolved"``) so the trace can count them.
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

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from deskpilot.perception.elements import AXElement, AXSnapshot, normalise_text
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


RESOLUTION_TITLE = "title"
"""Resolution path: the description matched an element's title."""

RESOLUTION_ROLE = "role"
"""Resolution path: the description named a role, resolved by role."""

RESOLUTION_REFUSED_AMBIGUOUS = "refused-ambiguous"
"""Resolution path: a role reference stayed ambiguous; refused."""

RESOLUTION_REFUSED_UNRESOLVED = "refused-unresolved"
"""Resolution path: no element matched the description; refused."""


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


_ROLE_PHRASES: tuple[tuple[str, str], ...] = (
    ("text area", "AXTextArea"),
    ("textarea", "AXTextArea"),
    ("text field", "AXTextField"),
    ("textfield", "AXTextField"),
    ("static text", "AXStaticText"),
    ("statictext", "AXStaticText"),
    ("check box", "AXCheckBox"),
    ("checkbox", "AXCheckBox"),
    ("radio button", "AXRadioButton"),
    ("radiobutton", "AXRadioButton"),
    ("menu item", "AXMenuItem"),
    ("menuitem", "AXMenuItem"),
    ("button", "AXButton"),
    ("link", "AXLink"),
    ("slider", "AXSlider"),
    ("tab", "AXTab"),
    ("window", "AXWindow"),
    ("image", "AXImage"),
    ("group", "AXGroup"),
)
"""Role phrases a description may use, mapped to accessibility roles.

Both the spaced form (``"text area"``) and the squashed form a model
produces when it copies the AX role name (``"TextArea"``, which
normalisation lower-cases to ``"textarea"``) are listed: the two are
the same reference in different orthographies.
"""

_ORDINALS: dict[str, int] = {
    "first": 0,
    "second": 1,
    "third": 2,
    "fourth": 3,
    "fifth": 4,
    "last": -1,
}
"""Ordinal qualifiers, as indices into a candidate list (-1 = last)."""

_QUALIFIER_STOPWORDS = frozenset({"the", "a", "an", "element"})
"""Words in a description that qualify nothing and are dropped."""


@dataclass(frozen=True, slots=True)
class _RoleReference:
    """A role reference parsed out of a target description."""

    role: str
    qualifier: str = ""
    ordinal: int | None = None


def _parse_role_reference(target: str) -> _RoleReference | None:
    """Parse the role reference in ``target``, if it names a role.

    The longest role phrase appearing as contiguous words wins (ties
    go to the earlier phrase in the table, then the earlier position).
    The words around the phrase are the qualifier, cleaned of
    articles, the generic noun ``"element"`` and any ``"in the …
    window"`` segment — window context names the snapshot itself,
    never one element inside it, so it cannot distinguish candidates.
    An ordinal word among the qualifier words is extracted as an
    index. Returns ``None`` when no role phrase appears at all.
    """
    text = normalise_text(target)
    if text.startswith("the "):
        text = text[len("the ") :]
    words = text.split()
    best: tuple[int, int, str] | None = None
    for phrase, role in _ROLE_PHRASES:
        parts = phrase.split()
        for start in range(len(words) - len(parts) + 1):
            if words[start : start + len(parts)] == parts:
                if best is None or len(parts) > best[1]:
                    best = (start, len(parts), role)
                break
    if best is None:
        return None
    start, length, role = best
    rest = words[:start] + words[start + length :]
    if "window" in rest:
        cut = rest.index("window")
        probe = cut
        while probe > 0 and rest[probe - 1] != "in":
            probe -= 1
        if probe > 0 and rest[probe - 1] == "in":
            cut = probe - 1
        rest = rest[:cut]
    ordinal: int | None = None
    qualifier_words: list[str] = []
    for word in rest:
        if ordinal is None and word in _ORDINALS:
            ordinal = _ORDINALS[word]
        elif word not in _QUALIFIER_STOPWORDS:
            qualifier_words.append(word)
    return _RoleReference(role=role, qualifier=" ".join(qualifier_words), ordinal=ordinal)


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
    )


class AXGrounder:
    """Resolves targets against the accessibility tree's last snapshot."""

    def __init__(self, backend: AXBackend) -> None:
        """Bind the grounder to the backend perception captures through."""
        self._backend = backend

    def resolve(self, target: str, state: StateView) -> GroundedTarget:
        """Resolve ``target`` in the snapshot ``state`` was captured from.

        Resolution order: title matching first — exact, then
        containment, enabled elements preferred at each pass — and
        only when that fails, role resolution, when the description
        names a role. Raises :class:`GroundingError` when no snapshot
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
        keys = _candidate_keys(target)
        if not keys:
            raise GroundingError("cannot resolve an empty target description")
        elements = snapshot.elements
        for key in keys:
            for element in elements:
                if element.enabled and normalise_text(element.title) == key:
                    return _to_target(target, element, RESOLUTION_TITLE)
            for element in elements:
                if normalise_text(element.title) == key:
                    return _to_target(target, element, RESOLUTION_TITLE)
        for key in keys:
            for element in elements:
                title = normalise_text(element.title)
                if title and element.enabled and (key in title or title in key):
                    return _to_target(target, element, RESOLUTION_TITLE)
            for element in elements:
                title = normalise_text(element.title)
                if title and (key in title or title in key):
                    return _to_target(target, element, RESOLUTION_TITLE)
        reference = _parse_role_reference(target)
        if reference is not None:
            return self._resolve_by_role(target, snapshot, reference)
        raise GroundingError(
            f"no accessibility element matches {target!r} "
            f"in {snapshot.app_name} window {snapshot.window_title!r}",
            resolution_path=RESOLUTION_REFUSED_UNRESOLVED,
        )

    def _resolve_by_role(
        self, target: str, snapshot: AXSnapshot, reference: _RoleReference
    ) -> GroundedTarget:
        """Resolve a role reference against the snapshot's elements.

        Candidates are the snapshot's elements of the named role,
        enabled ones preferred (the title path's convention). A title
        qualifier narrows them by the same containment rule the title
        path uses; an ordinal then picks by snapshot order. Exactly
        one surviving candidate resolves; several surviving candidates
        are an ambiguity refusal — the grounder never guesses which
        of them the planner meant.
        """
        where = f"in {snapshot.app_name} window {snapshot.window_title!r}"
        pool = [element for element in snapshot.elements if element.role == reference.role]
        if not pool:
            raise GroundingError(
                f"no accessibility element matches {target!r} {where}: "
                f"the snapshot holds no {reference.role} element",
                resolution_path=RESOLUTION_REFUSED_UNRESOLVED,
            )
        enabled = [element for element in pool if element.enabled]
        if enabled:
            pool = enabled
        candidates = pool
        if reference.qualifier:
            qualifier = reference.qualifier
            candidates = [
                element
                for element in pool
                if (title := normalise_text(element.title))
                and (qualifier == title or qualifier in title or title in qualifier)
            ]
            if not candidates:
                raise GroundingError(
                    f"no accessibility element matches {target!r} {where}: "
                    f"no {reference.role} element carries the qualifier "
                    f"{reference.qualifier!r}",
                    resolution_path=RESOLUTION_REFUSED_UNRESOLVED,
                )
        if reference.ordinal is not None:
            index = reference.ordinal
            if index < 0:
                index += len(candidates)
            if not 0 <= index < len(candidates):
                raise GroundingError(
                    f"no accessibility element matches {target!r} {where}: "
                    f"the ordinal names candidate {reference.ordinal} of "
                    f"{len(candidates)} {reference.role} elements",
                    resolution_path=RESOLUTION_REFUSED_UNRESOLVED,
                )
            return _to_target(target, candidates[index], RESOLUTION_ROLE)
        if len(candidates) == 1:
            return _to_target(target, candidates[0], RESOLUTION_ROLE)
        named = ", ".join(f"{element.handle} ({element.title!r})" for element in candidates)
        raise GroundingError(
            f"target {target!r} is ambiguous {where}: {len(candidates)} "
            f"{reference.role} elements match and no qualifier distinguishes "
            f"them ({named}); refusing to guess",
            resolution_path=RESOLUTION_REFUSED_AMBIGUOUS,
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
