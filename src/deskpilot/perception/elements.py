"""The shared accessibility element model: snapshots of a window tree.

Perception backends (the real macOS AX backend, the scripted fake used
in tests) all speak in these values. An :class:`AXSnapshot` is one
capture of one application's front window: a flat, breadth-first list of
:class:`AXElement` values, each carrying a *stable handle* — the path
of child indices from the window root (``w``, ``w/0``, ``w/0/2`` …).
Handles are stable for an unchanged tree, so an action planned against
one snapshot can name its target exactly, and the executor can
re-resolve the same handle against the live tree and compare
fingerprints before it acts (the stale-state guard).

A snapshot's ``revision`` is a content hash of everything the snapshot
saw — app, window title, and every element's role, title, value and
frame. Identical trees share a revision; any visible change moves it.
That is what :attr:`~deskpilot.types.Action.based_on_revision` binds
to: observation-bound actions (BEAT_THEM.md, build-spec delta 2).
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

from deskpilot.types import StateView

if TYPE_CHECKING:
    from collections.abc import Mapping


EVIDENCE_MAX_ELEMENTS = 48
"""Default cap on elements rendered into a snapshot evidence view."""

EVIDENCE_MAX_TEXT_CHARS = 160
"""Default cap on each title or value rendered into an evidence view."""

EVIDENCE_MAX_CHARS = 8192
"""Default cap on the whole evidence view, in characters."""


def _bounded_text(text: str, max_chars: int) -> str:
    """Bound ``text`` deterministically, marking truncation with an ellipsis."""
    if len(text) <= max_chars:
        return text
    if max_chars <= 1:
        return "…"
    return text[: max_chars - 1] + "…"


def normalise_text(text: str) -> str:
    """Normalise a title or description for matching.

    Lower-cases, collapses runs of whitespace and strips surrounding
    quotes, so ``"  The  Save "`` and ``"the save"`` compare equal.
    Matching in the grounder, the verifier and the ledger all goes
    through this one function: three slightly different normalisers
    would be three different ideas of what "the same element" means.
    """
    return " ".join(text.strip().strip("\"'").lower().split())


@dataclass(frozen=True, slots=True)
class ElementFrame:
    """An element's rectangle in screen points (top-left origin)."""

    x: float
    y: float
    width: float
    height: float

    def to_dict(self) -> dict[str, object]:
        """Serialise to JSON-native values."""
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> ElementFrame:
        """Deserialise from :meth:`to_dict` output."""

        def num(key: str) -> float:
            value = data[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"frame field {key!r} must be a number, got {value!r}")
            return float(value)

        return cls(x=num("x"), y=num("y"), width=num("width"), height=num("height"))

    @property
    def centre(self) -> tuple[int, int]:
        """The frame's centre point, for coordinate-based actions."""
        return (int(self.x + self.width / 2), int(self.y + self.height / 2))


@dataclass(frozen=True, slots=True)
class AXElement:
    """One element of an accessibility tree, as captured.

    ``value`` is deliberately *not* part of the element's identity:
    values change as a direct result of legitimate actions (typing
    into a field), so the stale-state guard identifies an element by
    its handle, role, title and frame — see :attr:`fingerprint`.
    """

    handle: str
    role: str
    title: str = ""
    value: str | None = None
    frame: ElementFrame | None = None
    actions: tuple[str, ...] = ()
    enabled: bool = True
    focused: bool = False
    depth: int = 0
    child_count: int = 0

    @property
    def fingerprint(self) -> str:
        """A short hash identifying this element, ignoring its value."""
        material = {
            "handle": self.handle,
            "role": self.role,
            "title": self.title,
            "frame": self.frame.to_dict() if self.frame is not None else None,
        }
        canonical = json.dumps(material, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict[str, object]:
        """Serialise to JSON-native values."""
        return {
            "handle": self.handle,
            "role": self.role,
            "title": self.title,
            "value": self.value,
            "frame": self.frame.to_dict() if self.frame is not None else None,
            "actions": list(self.actions),
            "enabled": self.enabled,
            "focused": self.focused,
            "depth": self.depth,
            "child_count": self.child_count,
        }


@dataclass(frozen=True, slots=True)
class AXSnapshot:
    """One capture of one application's front window tree."""

    app_name: str
    window_title: str | None
    elements: tuple[AXElement, ...]
    truncated: bool = False
    node_budget: int = 512

    @property
    def revision(self) -> int:
        """A content hash of the whole snapshot, as a non-negative int.

        Any change to the app, the window title, or any element's
        role, title, value, frame, actions or state changes the
        revision; an unchanged tree reproduces it exactly.
        """
        material = {
            "app": self.app_name,
            "window": self.window_title,
            "elements": [element.to_dict() for element in self.elements],
        }
        canonical = json.dumps(material, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode("utf-8")).digest()
        return int.from_bytes(digest[:8], "big") & ((1 << 63) - 1)

    def element(self, handle: str) -> AXElement | None:
        """The element named by ``handle``, or ``None`` if absent."""
        for element in self.elements:
            if element.handle == handle:
                return element
        return None

    def find(self, *, role: str | None = None, title: str | None = None) -> AXElement | None:
        """The first element matching ``role`` and/or ``title``, if any."""
        for element in self.elements:
            if role is not None and element.role != role:
                continue
            if title is not None and element.title != title:
                continue
            return element
        return None

    def summary(self) -> str:
        """A one-line human summary of what the snapshot saw."""
        window = self.window_title if self.window_title else "(untitled window)"
        roles = Counter(element.role for element in self.elements)
        role_part = ", ".join(
            f"{count} {role.removeprefix('AX')}" for role, count in roles.most_common(4)
        )
        text = f"{self.app_name} window {window!r}: {len(self.elements)} elements"
        if role_part:
            text += f" ({role_part})"
        if self.truncated:
            text += f" [tree truncated at budget {self.node_budget}]"
        return text

    def evidence(
        self,
        *,
        max_elements: int = EVIDENCE_MAX_ELEMENTS,
        max_text_chars: int = EVIDENCE_MAX_TEXT_CHARS,
        max_chars: int = EVIDENCE_MAX_CHARS,
    ) -> str:
        """A bounded evidence view: element titles and values, in order.

        The model step verifier judges criteria that name element
        titles and values, so the summary's role counts are not enough:
        this rendering carries the evidence those criteria refer to.
        It is deterministic and bounded on three axes — at most
        ``max_elements`` elements in snapshot (breadth-first) order,
        each title/value capped at ``max_text_chars``, and the whole
        rendering capped at ``max_chars`` — and every cap, when it
        binds, says so in the output rather than silently dropping
        elements.
        """
        if max_elements < 1 or max_text_chars < 1 or max_chars < 1:
            raise ValueError("evidence caps must all be at least 1")
        lines = [
            "Accessibility evidence (snapshot order; "
            f"at most {max_elements} elements, {max_text_chars} chars per title/value):"
        ]
        for element in self.elements[:max_elements]:
            title = _bounded_text(element.title, max_text_chars)
            value = (
                "(no value)"
                if element.value is None
                else repr(_bounded_text(element.value, max_text_chars))
            )
            lines.append(
                f"- handle={element.handle} role={element.role} title={title!r} "
                f"value={value} enabled={str(element.enabled).lower()} "
                f"focused={str(element.focused).lower()}"
            )
        omitted = len(self.elements) - min(len(self.elements), max_elements)
        if omitted:
            lines.append(f"- [{omitted} further elements omitted by the evidence element cap]")
        if self.truncated:
            lines.append(f"- [snapshot tree truncated at budget {self.node_budget}]")
        text = "\n".join(lines)
        if len(text) > max_chars:
            marker = f"\n[evidence truncated at {max_chars} characters]"
            text = text[: max_chars - len(marker)].rstrip() + marker
        return text

    def state_view(self) -> StateView:
        """This snapshot summarised as the loop's :class:`StateView`."""
        return StateView(
            ax_revision=self.revision,
            frontmost_app=self.app_name,
            window_title=self.window_title,
            element_count=len(self.elements),
            summary=self.summary(),
            evidence=self.evidence(),
        )

    def to_dict(self) -> dict[str, object]:
        """Serialise to JSON-native values (trace artifacts, debugging)."""
        return {
            "app_name": self.app_name,
            "window_title": self.window_title,
            "revision": self.revision,
            "truncated": self.truncated,
            "node_budget": self.node_budget,
            "elements": [element.to_dict() for element in self.elements],
        }
