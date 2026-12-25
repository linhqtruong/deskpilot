"""The deterministic fake perception backend, for tests and demos.

A :class:`FakeAXBackend` serves a scripted element tree built from
:class:`FakeAXNode` values. Nothing here touches a GUI, a clock or the
network, so tests over it are exact: the same script produces the same
snapshot, the same handles and the same revision, every run. Tests
simulate a changing world by mutating nodes between capture and action
(``rename``, ``assign_value``, removing a child) — which is precisely
what the executor's stale-state guard exists to catch.

Every action the backend performs is recorded (``performed``,
``value_sets``, ``focused_handles``), so a test can prove not only
that the right action happened but that a blocked action *did not*.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from deskpilot.perception.ax import DEFAULT_NODE_BUDGET, walk_ax_tree
from deskpilot.perception.elements import AXElement, AXSnapshot

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


class FakeAXNode:
    """One scripted accessibility node; mutate it to move the world."""

    def __init__(
        self,
        *,
        role: str,
        title: str = "",
        value: str | None = None,
        frame: tuple[float, float, float, float] | None = None,
        actions: tuple[str, ...] = (),
        enabled: bool = True,
        focused: bool = False,
        children: Sequence[FakeAXNode] = (),
    ) -> None:
        """Create a node; ``children`` are adopted in order."""
        self._role = role
        self._title = title
        self._value = value
        self._frame = frame
        self._actions = actions
        self._enabled = enabled
        self._focused = focused
        self.children_list: list[FakeAXNode] = list(children)

    def role(self) -> str:
        """The node's role."""
        return self._role

    def title(self) -> str:
        """The node's title."""
        return self._title

    def value(self) -> str | None:
        """The node's value."""
        return self._value

    def frame(self) -> tuple[float, float, float, float] | None:
        """The node's frame."""
        return self._frame

    def actions(self) -> tuple[str, ...]:
        """The node's supported action names."""
        return self._actions

    def enabled(self) -> bool:
        """Whether the node is enabled."""
        return self._enabled

    def focused(self) -> bool:
        """Whether the node holds focus."""
        return self._focused

    def children(self) -> Sequence[FakeAXNode]:
        """The node's children, in order."""
        return tuple(self.children_list)

    def rename(self, title: str) -> None:
        """Change the node's title, as a live app re-labelling would."""
        self._title = title

    def assign_value(self, value: str | None) -> None:
        """Change the node's value, as a live app updating would."""
        self._value = value

    def set_focused(self, focused: bool) -> None:
        """Change the node's focus state."""
        self._focused = focused


class FakeAXBackend:
    """An :class:`~deskpilot.perception.ax.AXBackend` over a script."""

    def __init__(
        self,
        root: FakeAXNode,
        *,
        app_name: str = "FakeApp",
        window_title: str | None = "Fake Window",
        node_budget: int = DEFAULT_NODE_BUDGET,
    ) -> None:
        """Serve ``root`` as the front window of ``app_name``."""
        self._root = root
        self._app_name = app_name
        self._window_title = window_title
        self._node_budget = node_budget
        self._last_snapshot: AXSnapshot | None = None
        self.performed: list[tuple[str, str]] = []
        self.value_sets: list[tuple[str, str]] = []
        self.focused_handles: list[str] = []

    def _snapshot_now(self) -> AXSnapshot:
        elements, truncated = walk_ax_tree(self._root, node_budget=self._node_budget)
        return AXSnapshot(
            app_name=self._app_name,
            window_title=self._window_title,
            elements=elements,
            truncated=truncated,
            node_budget=self._node_budget,
        )

    def _node_at(self, handle: str) -> FakeAXNode | None:
        """Resolve ``handle`` against the current script, if it exists."""
        if not handle.startswith("w"):
            return None
        node = self._root
        for part in handle.split("/")[1:]:
            try:
                index = int(part)
            except ValueError:
                return None
            if index < 0 or index >= len(node.children_list):
                return None
            node = node.children_list[index]
        return node

    def capture_snapshot(self) -> AXSnapshot:
        """Capture and store a snapshot of the scripted tree."""
        self._last_snapshot = self._snapshot_now()
        return self._last_snapshot

    def last_snapshot(self) -> AXSnapshot | None:
        """The most recently stored snapshot, if any."""
        return self._last_snapshot

    def live_element(self, handle: str) -> AXElement | None:
        """Re-read ``handle`` from the script as it stands now."""
        return self._snapshot_now().element(handle)

    def current_revision(self) -> int:
        """The revision of the script as it stands now."""
        return self._snapshot_now().revision

    def perform_action(self, handle: str, action_name: str) -> None:
        """Record performing ``action_name`` on ``handle``.

        Raises :class:`KeyError` if the handle does not resolve or the
        element does not offer the action — the fake refuses what the
        real platform would refuse.
        """
        node = self._node_at(handle)
        if node is None:
            raise KeyError(f"no element at handle {handle!r}")
        if action_name not in node.actions():
            raise KeyError(f"element {handle!r} does not offer action {action_name!r}")
        self.performed.append((handle, action_name))

    def set_value(self, handle: str, value: str) -> None:
        """Set the scripted node's value and record the write."""
        node = self._node_at(handle)
        if node is None:
            raise KeyError(f"no element at handle {handle!r}")
        node.assign_value(value)
        self.value_sets.append((handle, value))

    def saved_values(self) -> Mapping[str, str | None] | None:
        """The saved document's values: a plain scripted backend has none.

        A bare :class:`FakeAXBackend` models no save semantics, so
        it records no saved document; scripted worlds with a save
        (the demo's notes world) override this with the values
        their save persisted.
        """
        return None

    def focus(self, handle: str) -> None:
        """Mark the scripted node focused and record the focus."""
        node = self._node_at(handle)
        if node is None:
            raise KeyError(f"no element at handle {handle!r}")

        def clear(current: FakeAXNode) -> None:
            current.set_focused(False)
            for child in current.children_list:
                clear(child)

        clear(self._root)
        node.set_focused(True)
        self.focused_handles.append(handle)
