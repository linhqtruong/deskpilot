"""The accessibility-tree perception provider.

The tree walk and the provider live here; the platform code that
produces nodes lives behind :class:`AXBackend` (the macOS backend in
:mod:`deskpilot.perception.macos_ax`, the scripted fake in
:mod:`deskpilot.perception.fake`). The walk is breadth-first with a
bounded node budget: a pathological window (a spreadsheet with ten
thousand cells) yields a truncated snapshot that *says* it is
truncated, never an unbounded capture.

The backend is also the executor's hands for accessibility actions:
it re-resolves handles against the live tree and performs AX actions,
which is what lets the executor verify an element immediately before
acting on it (the stale-state guard).
"""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from deskpilot.perception.elements import AXElement, AXSnapshot, ElementFrame
from deskpilot.types import StateView

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

DEFAULT_NODE_BUDGET = 512
"""Default cap on elements captured per snapshot."""


@runtime_checkable
class AXNode(Protocol):
    """One node of a live accessibility tree, as the walker reads it.

    Backends adapt their platform elements (macOS ``AXUIElement``
    references, scripted fake nodes) to this narrow read interface, so
    the walk, the handle assignment and the budget logic are written
    once and tested without a GUI.
    """

    def role(self) -> str:
        """The element's accessibility role (e.g. ``AXButton``)."""
        ...

    def title(self) -> str:
        """The element's title or label (``""`` when it has none)."""
        ...

    def value(self) -> str | None:
        """The element's value as text, or ``None`` when it has none."""
        ...

    def frame(self) -> tuple[float, float, float, float] | None:
        """The element's ``(x, y, width, height)``, or ``None``."""
        ...

    def actions(self) -> tuple[str, ...]:
        """The accessibility action names the element supports."""
        ...

    def enabled(self) -> bool:
        """Whether the element is enabled."""
        ...

    def focused(self) -> bool:
        """Whether the element holds keyboard focus."""
        ...

    def children(self) -> Sequence[AXNode]:
        """The element's children, in accessibility order."""
        ...


def walk_ax_tree(
    root: AXNode, *, node_budget: int = DEFAULT_NODE_BUDGET
) -> tuple[tuple[AXElement, ...], bool]:
    """Walk ``root`` breadth-first into a flat tuple of elements.

    Handles are child-index paths from the root: the root is ``w``,
    its children ``w/0``, ``w/1``, …, grandchildren ``w/0/2`` and so
    on. Returns the elements in breadth-first order and whether the
    walk was truncated by ``node_budget``.
    """
    elements: list[AXElement] = []
    queue: deque[tuple[AXNode, str, int]] = deque([(root, "w", 0)])
    truncated = False
    while queue:
        if len(elements) >= node_budget:
            truncated = True
            break
        node, handle, depth = queue.popleft()
        children = node.children()
        frame_raw = node.frame()
        elements.append(
            AXElement(
                handle=handle,
                role=node.role(),
                title=node.title(),
                value=node.value(),
                frame=ElementFrame(*frame_raw) if frame_raw is not None else None,
                actions=node.actions(),
                enabled=node.enabled(),
                focused=node.focused(),
                depth=depth,
                child_count=len(children),
            )
        )
        for index, child in enumerate(children):
            queue.append((child, f"{handle}/{index}", depth + 1))
    return tuple(elements), truncated


@runtime_checkable
class AXBackend(Protocol):
    """A live accessibility tree: capture, re-resolution, and actions.

    One backend instance owns one live session with the platform's
    accessibility APIs. Perception captures snapshots through it; the
    executor re-resolves and acts through it. ``live_element`` and
    ``current_revision`` always read the tree *fresh* — they are the
    stale-state guard's eyes — while :meth:`last_snapshot` returns the
    most recent stored capture, the one actions were planned against.
    """

    def capture_snapshot(self) -> AXSnapshot:
        """Capture and store a fresh snapshot of the front window."""
        ...

    def last_snapshot(self) -> AXSnapshot | None:
        """The most recently stored snapshot, if any."""
        ...

    def live_element(self, handle: str) -> AXElement | None:
        """Re-read the element named by ``handle`` from the live tree.

        Returns ``None`` when the handle no longer resolves — the
        element vanished, or the window it belonged to is gone.
        """
        ...

    def current_revision(self) -> int:
        """The revision of the tree as it stands right now."""
        ...

    def perform_action(self, handle: str, action_name: str) -> None:
        """Perform the AX action ``action_name`` on ``handle``.

        Raises if the handle does not resolve or the platform refuses
        the action; the executor turns that into a failed result.
        """
        ...

    def set_value(self, handle: str, value: str) -> None:
        """Set the value of the element named by ``handle``."""
        ...

    def focus(self, handle: str) -> None:
        """Give keyboard focus to the element named by ``handle``."""
        ...

    def saved_values(self) -> Mapping[str, str | None] | None:
        """The saved document's element values, by handle, if recorded.

        The saved document is the state a save persisted — the
        durable counterpart of the live tree. Returns ``None`` when
        this backend records no saved document (nothing has been
        saved through it, or the platform exposes no saved state
        to it); a mapping from element handle to the value that
        element held in the saved document otherwise. The state
        verifier's saved-value criteria read exactly this, and
        fail closed when it is ``None``: unsaved is unverified.
        """
        ...


class AXTreeProvider:
    """Captures state from the macOS accessibility tree.

    With no backend supplied, the real macOS backend is created lazily
    on first capture, so importing this module — or constructing the
    provider in a test — never touches the platform APIs.
    """

    def __init__(self, backend: AXBackend | None = None) -> None:
        """Bind the provider to ``backend`` (macOS backend if omitted)."""
        self._backend = backend

    @property
    def backend(self) -> AXBackend:
        """The backend captures go through, created on first use."""
        if self._backend is None:
            from deskpilot.perception.macos_ax import MacAXBackend

            self._backend = MacAXBackend()
        return self._backend

    def capture(self) -> StateView:
        """Capture the frontmost app's AX tree as a state view."""
        return self.backend.capture_snapshot().state_view()

    def capture_snapshot(self) -> AXSnapshot:
        """Capture the frontmost app's AX tree as a full snapshot."""
        return self.backend.capture_snapshot()
