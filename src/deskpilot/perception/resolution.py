"""Element resolution: the one service that answers "which element?".

Two components used to answer that question separately, and the seam
between their answers is where a measured failure lived (Stage 3
live-model smoke, generation 3): the grounder resolved a description
like ``"the TextArea"`` by role, while the deterministic finish gate
looked success-criteria elements up **by title only** — so runs that
did the work correctly were refused at the gate with "no element
titled 'the TextArea'". Resolution is therefore a single service
now, called by both:

- :class:`~deskpilot.grounder.AXGrounder` resolves plan targets
  through :func:`resolve_element` (after its own snapshot/revision
  guards), translating refusals into
  :class:`~deskpilot.grounder.GroundingError`.
- :class:`~deskpilot.verifier.StateVerifier` resolves the element
  references in finish-gate criteria through the same function, so a
  criterion and a plan step that name the same element in the same
  words resolve to the same element — or refuse the same way.

Resolution order: title matching first — exact, then containment,
with role words in the description (``"the Save button"``) understood
as descriptions of the element, not part of its title — and only
when that fails, role resolution, when the description names a role
(``"the TextArea"``). Two rules keep matching honest:

- **Window context is context.** A phrase like ``"in the Demo Notes
  window"`` names the snapshot itself, never one element inside it,
  so it is stripped from the description before matching — otherwise
  containment matching binds ``"the TextArea in the Demo Notes
  window"`` to the *window element*, whose title is a fragment of
  the description (generation 3 set the window's value four times
  that way).
- **Containment prefers the most specific match.** When several
  titles containment-match a description, the winner is ranked by
  match direction (a title that *contains* the description's key
  beats a title that is merely a fragment of it), then by depth in
  the tree (a child beats its container), then by title length. A
  window root therefore never wins over a child element that matches
  the target phrase.

Every outcome records its path — ``"title"`` / ``"role"`` /
``"refused-ambiguous"`` / ``"refused-unresolved"`` — so traces and
verdicts can hold the resolution mix accountable. A refusal is never
a guess: an ambiguous reference names its candidates and declines.
"""

from __future__ import annotations

from dataclasses import dataclass

from deskpilot.perception.elements import AXElement, AXSnapshot, normalise_text

RESOLUTION_TITLE = "title"
"""Resolution path: the description matched an element's title."""

RESOLUTION_ROLE = "role"
"""Resolution path: the description named a role, resolved by role."""

RESOLUTION_REFUSED_AMBIGUOUS = "refused-ambiguous"
"""Resolution path: a role reference stayed ambiguous; refused."""

RESOLUTION_REFUSED_UNRESOLVED = "refused-unresolved"
"""Resolution path: no element matched the description; refused."""


class ResolutionRefused(Exception):
    """A description could not be resolved to exactly one element.

    ``resolution_path`` names the refusal's outcome —
    ``"refused-ambiguous"`` when a role reference matched several
    elements and no qualifier distinguished them,
    ``"refused-unresolved"`` when nothing matched — or is ``None``
    for a description too empty to resolve at all.
    """

    def __init__(self, message: str, *, resolution_path: str | None = None) -> None:
        """Carry the refusal's message and, when known, its path."""
        super().__init__(message)
        self.resolution_path = resolution_path


@dataclass(frozen=True, slots=True)
class ResolvedElement:
    """One element, resolved from a description, with its path."""

    element: AXElement
    resolution_path: str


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


def _strip_window_context(words: list[str]) -> list[str]:
    """Drop a trailing "in the … window" segment from ``words``.

    Window context names the snapshot itself, never one element
    inside it, so it cannot be part of a target phrase. Mirrors the
    role parser's long-standing treatment: everything from the
    ``"in"`` that introduces ``"window"`` — or from ``"window"``
    itself when no ``"in"`` introduces it — to the end is context.
    """
    if "window" not in words:
        return words
    cut = words.index("window")
    probe = cut
    while probe > 0 and words[probe - 1] != "in":
        probe -= 1
    if probe > 0 and words[probe - 1] == "in":
        cut = probe - 1
    return words[:cut]


def _candidate_keys(target: str) -> list[str]:
    """The title keys to try for ``target``, most specific first.

    The description with its leading article and any window-context
    segment removed, then the same with a trailing role word removed:
    ``"the Save button"`` tries ``"save button"`` and then ``"save"``;
    ``"the TextArea in the Demo Notes window"`` tries ``"textarea"``.
    """
    base = normalise_text(target)
    if base.startswith("the "):
        base = base[len("the ") :]
    words = _strip_window_context(base.split())
    if words:
        base = " ".join(words)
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
    rest = _strip_window_context(words[:start] + words[start + length :])
    ordinal: int | None = None
    qualifier_words: list[str] = []
    for word in rest:
        if ordinal is None and word in _ORDINALS:
            ordinal = _ORDINALS[word]
        elif word not in _QUALIFIER_STOPWORDS:
            qualifier_words.append(word)
    return _RoleReference(role=role, qualifier=" ".join(qualifier_words), ordinal=ordinal)


def _containment_match(elements: list[AXElement], key: str) -> AXElement | None:
    """The most specific containment match for ``key`` among ``elements``.

    A title matches when it contains the key or is contained in it.
    Specificity ranks by direction first — a title that contains the
    key is a fuller name for the target than a title that is merely
    a fragment of the description (the shape by which a window's
    title used to win) — then by depth (a child beats its
    container), then by title length, with snapshot order breaking
    remaining ties.
    """
    best: AXElement | None = None
    best_rank: tuple[int, int, int] | None = None
    for element in elements:
        title = normalise_text(element.title)
        if not title:
            continue
        if key in title:
            direction = 1
        elif title in key:
            direction = 0
        else:
            continue
        rank = (direction, element.depth, len(title))
        if best_rank is None or rank > best_rank:
            best = element
            best_rank = rank
    return best


def _resolve_by_role(
    snapshot: AXSnapshot, target: str, reference: _RoleReference
) -> ResolvedElement:
    """Resolve a role reference against the snapshot's elements.

    Candidates are the snapshot's elements of the named role,
    enabled ones preferred (the title path's convention). A title
    qualifier narrows them by the same containment rule the title
    path uses; an ordinal then picks by snapshot order. Exactly
    one surviving candidate resolves; several surviving candidates
    are an ambiguity refusal — resolution never guesses which of
    them the description meant.
    """
    where = f"in {snapshot.app_name} window {snapshot.window_title!r}"
    pool = [element for element in snapshot.elements if element.role == reference.role]
    if not pool:
        raise ResolutionRefused(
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
            raise ResolutionRefused(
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
            raise ResolutionRefused(
                f"no accessibility element matches {target!r} {where}: "
                f"the ordinal names candidate {reference.ordinal} of "
                f"{len(candidates)} {reference.role} elements",
                resolution_path=RESOLUTION_REFUSED_UNRESOLVED,
            )
        return ResolvedElement(element=candidates[index], resolution_path=RESOLUTION_ROLE)
    if len(candidates) == 1:
        return ResolvedElement(element=candidates[0], resolution_path=RESOLUTION_ROLE)
    named = ", ".join(f"{element.handle} ({element.title!r})" for element in candidates)
    raise ResolutionRefused(
        f"target {target!r} is ambiguous {where}: {len(candidates)} "
        f"{reference.role} elements match and no qualifier distinguishes "
        f"them ({named}); refusing to guess",
        resolution_path=RESOLUTION_REFUSED_AMBIGUOUS,
    )


def resolve_element(snapshot: AXSnapshot, description: str) -> ResolvedElement:
    """Resolve ``description`` to exactly one element of ``snapshot``.

    Title matching first — exact, then containment, enabled elements
    preferred at each pass, the most specific containment match
    winning — and only when that fails, role resolution, when the
    description names a role. Raises :class:`ResolutionRefused`
    when no path resolves the description to exactly one element.
    """
    keys = _candidate_keys(description)
    if not keys:
        raise ResolutionRefused("cannot resolve an empty target description")
    elements = list(snapshot.elements)
    for key in keys:
        for element in elements:
            if element.enabled and normalise_text(element.title) == key:
                return ResolvedElement(element=element, resolution_path=RESOLUTION_TITLE)
        for element in elements:
            if normalise_text(element.title) == key:
                return ResolvedElement(element=element, resolution_path=RESOLUTION_TITLE)
    for key in keys:
        for pool in ([e for e in elements if e.enabled], elements):
            match = _containment_match(pool, key)
            if match is not None:
                return ResolvedElement(element=match, resolution_path=RESOLUTION_TITLE)
    reference = _parse_role_reference(description)
    if reference is not None:
        return _resolve_by_role(snapshot, description, reference)
    raise ResolutionRefused(
        f"no accessibility element matches {description!r} "
        f"in {snapshot.app_name} window {snapshot.window_title!r}",
        resolution_path=RESOLUTION_REFUSED_UNRESOLVED,
    )


__all__ = [
    "RESOLUTION_REFUSED_AMBIGUOUS",
    "RESOLUTION_REFUSED_UNRESOLVED",
    "RESOLUTION_ROLE",
    "RESOLUTION_TITLE",
    "ResolutionRefused",
    "ResolvedElement",
    "resolve_element",
]
