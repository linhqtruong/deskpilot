"""The macOS accessibility backend: pyobjc over the AX APIs.

This module is the only place perception touches
``ApplicationServices``. Everything pyobjc is imported lazily, inside
functions, so importing this module never requires the frameworks —
only *using* the backend does. The backend requires the process to
hold the macOS Accessibility permission; when it does not, captures
fail with :class:`MacAXError` saying exactly that, rather than
returning an empty tree that would look like a quiet screen.

Handles map to live ``AXUIElement`` references through a registry the
backend rebuilds on every capture (stored or not). References from a
stale capture are never acted on after a fresher walk exists: the
registry is replaced wholesale, so a handle resolves to the element
the latest walk actually saw.
"""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Any

from deskpilot.perception.ax import DEFAULT_NODE_BUDGET, AXNode, walk_ax_tree
from deskpilot.perception.elements import AXElement, AXSnapshot

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

_MAX_VALUE_CHARS = 500
"""Cap on element value text kept in a snapshot."""


class MacAXError(RuntimeError):
    """The macOS accessibility APIs refused or failed a request."""


def accessibility_trusted() -> bool:
    """Whether this process holds the macOS Accessibility permission."""
    import ApplicationServices

    return bool(ApplicationServices.AXIsProcessTrusted())


def _copy_attr(element: Any, attribute: str) -> Any:
    """Copy one AX attribute, returning ``None`` on any error."""
    import ApplicationServices

    error, value = ApplicationServices.AXUIElementCopyAttributeValue(element, attribute, None)
    if error != 0:
        return None
    return value


def _pair(value: Any) -> tuple[float, float] | None:
    """Extract an ``(x, y)`` pair from an AXValue-wrapped point/size."""
    import ApplicationServices

    if value is None:
        return None
    for ax_type in (
        ApplicationServices.kAXValueCGPointType,
        ApplicationServices.kAXValueCGSizeType,
    ):
        ok, pair = ApplicationServices.AXValueGetValue(value, ax_type, None)
        if ok:
            try:
                return (float(pair.x), float(pair.y))
            except AttributeError:
                return (float(pair[0]), float(pair[1]))
    return None


class _MacNode:
    """An :class:`~deskpilot.perception.ax.AXNode` over one AXUIElement."""

    def __init__(self, ref: Any) -> None:
        self.ref = ref

    def role(self) -> str:
        """The element's AX role."""
        import ApplicationServices

        value = _copy_attr(self.ref, ApplicationServices.kAXRoleAttribute)
        return str(value) if value is not None else ""

    def title(self) -> str:
        """The element's AX title."""
        import ApplicationServices

        value = _copy_attr(self.ref, ApplicationServices.kAXTitleAttribute)
        return str(value) if value is not None else ""

    def value(self) -> str | None:
        """The element's AX value as capped text."""
        import ApplicationServices

        value = _copy_attr(self.ref, ApplicationServices.kAXValueAttribute)
        if value is None:
            return None
        text = value if isinstance(value, str) else str(value)
        return text[:_MAX_VALUE_CHARS]

    def frame(self) -> tuple[float, float, float, float] | None:
        """The element's frame from its position and size attributes."""
        import ApplicationServices

        position = _pair(_copy_attr(self.ref, ApplicationServices.kAXPositionAttribute))
        size = _pair(_copy_attr(self.ref, ApplicationServices.kAXSizeAttribute))
        if position is None or size is None:
            return None
        return (position[0], position[1], size[0], size[1])

    def actions(self) -> tuple[str, ...]:
        """The action names the element offers."""
        import ApplicationServices

        error, names = ApplicationServices.AXUIElementCopyActionNames(self.ref, None)
        if error != 0 or names is None:
            return ()
        return tuple(str(name) for name in names)

    def enabled(self) -> bool:
        """Whether the element is enabled (default True if unreadable)."""
        import ApplicationServices

        value = _copy_attr(self.ref, ApplicationServices.kAXEnabledAttribute)
        return True if value is None else bool(value)

    def focused(self) -> bool:
        """Whether the element holds focus."""
        import ApplicationServices

        value = _copy_attr(self.ref, ApplicationServices.kAXFocusedAttribute)
        return bool(value) if value is not None else False

    def children(self) -> Sequence[AXNode]:
        """The element's AX children."""
        import ApplicationServices

        value = _copy_attr(self.ref, ApplicationServices.kAXChildrenAttribute)
        if value is None:
            return ()
        return tuple(_MacNode(child) for child in value)


class MacAXBackend:
    """An :class:`~deskpilot.perception.ax.AXBackend` on the real APIs."""

    def __init__(self, *, node_budget: int = DEFAULT_NODE_BUDGET) -> None:
        """Create the backend; nothing is touched until first capture."""
        self._node_budget = node_budget
        self._last_snapshot: AXSnapshot | None = None
        self._registry: dict[str, Any] = {}

    def _require_trusted(self) -> None:
        if not accessibility_trusted():
            raise MacAXError(
                "this process does not hold the macOS Accessibility permission "
                "(AXIsProcessTrusted() is false); grant it in System Settings > "
                "Privacy & Security > Accessibility for the hosting application"
            )

    def _frontmost_app(self) -> tuple[Any, str]:
        """The frontmost application's AX element and display name."""
        import AppKit
        import ApplicationServices

        system = ApplicationServices.AXUIElementCreateSystemWide()
        app_ref = _copy_attr(system, ApplicationServices.kAXFocusedApplicationAttribute)
        workspace = AppKit.NSWorkspace.sharedWorkspace()
        front = workspace.frontmostApplication()
        if app_ref is None:
            if front is None:
                raise MacAXError("no frontmost application reported by the workspace")
            app_ref = ApplicationServices.AXUIElementCreateApplication(
                int(front.processIdentifier())
            )
        name = _copy_attr(app_ref, ApplicationServices.kAXTitleAttribute)
        if name is None and front is not None:
            name = front.localizedName()
        return app_ref, str(name) if name is not None else ""

    def _child_refs(self, ref: Any) -> list[Any]:
        """The AX children references of ``ref``."""
        import ApplicationServices

        value = _copy_attr(ref, ApplicationServices.kAXChildrenAttribute)
        return list(value) if value else []

    def _index(self, root_ref: Any) -> _MacNode:
        """Wrap ``root_ref``'s subtree, recording handle -> reference."""
        registry: dict[str, Any] = {}
        queue: deque[tuple[Any, str]] = deque([(root_ref, "w")])
        seen = 0
        while queue and seen <= self._node_budget:
            ref, handle = queue.popleft()
            registry[handle] = ref
            seen += 1
            for index, child in enumerate(self._child_refs(ref)):
                queue.append((child, f"{handle}/{index}"))
        self._registry = registry
        return _MacNode(root_ref)

    def _capture(self, *, store: bool) -> AXSnapshot:
        self._require_trusted()
        import ApplicationServices

        app_ref, app_name = self._frontmost_app()
        window_ref = _copy_attr(app_ref, ApplicationServices.kAXFocusedWindowAttribute)
        if window_ref is None:
            windows = _copy_attr(app_ref, ApplicationServices.kAXWindowsAttribute)
            if windows:
                window_ref = windows[0]
        if window_ref is None:
            snapshot = AXSnapshot(
                app_name=app_name,
                window_title=None,
                elements=(),
                node_budget=self._node_budget,
            )
            if store:
                self._last_snapshot = snapshot
                self._registry = {}
            return snapshot
        window_title = _copy_attr(window_ref, ApplicationServices.kAXTitleAttribute)
        root = self._index(window_ref)
        elements, truncated = walk_ax_tree(root, node_budget=self._node_budget)
        snapshot = AXSnapshot(
            app_name=app_name,
            window_title=str(window_title) if window_title is not None else None,
            elements=elements,
            truncated=truncated,
            node_budget=self._node_budget,
        )
        if store:
            self._last_snapshot = snapshot
        return snapshot

    def capture_snapshot(self) -> AXSnapshot:
        """Capture and store a snapshot of the frontmost window."""
        return self._capture(store=True)

    def last_snapshot(self) -> AXSnapshot | None:
        """The most recently stored snapshot, if any."""
        return self._last_snapshot

    def saved_values(self) -> Mapping[str, str | None] | None:
        """The saved document's values: this backend records none.

        The accessibility tree exposes the live document, not the
        file a save persisted; until a document-reading backend
        exists, the honest answer is no saved document — and the
        verifier's saved-value criteria fail closed on it rather
        than passing on the live tree's say-so.
        """
        return None

    def live_element(self, handle: str) -> AXElement | None:
        """Re-read ``handle`` from the live tree (fresh walk)."""
        return self._capture(store=False).element(handle)

    def current_revision(self) -> int:
        """The revision of the tree as it stands right now."""
        return self._capture(store=False).revision

    def _ref_for(self, handle: str) -> Any:
        """The live reference for ``handle``, refreshing once if needed."""
        ref = self._registry.get(handle)
        if ref is None:
            self._capture(store=False)
            ref = self._registry.get(handle)
        if ref is None:
            raise MacAXError(f"no live element at handle {handle!r}")
        return ref

    def perform_action(self, handle: str, action_name: str) -> None:
        """Perform an AX action on the element named by ``handle``."""
        import ApplicationServices

        self._require_trusted()
        ref = self._ref_for(handle)
        error = ApplicationServices.AXUIElementPerformAction(ref, action_name)
        if error != 0:
            raise MacAXError(
                f"AXUIElementPerformAction({action_name!r}) on {handle!r} failed "
                f"with AX error {error}"
            )

    def set_value(self, handle: str, value: str) -> None:
        """Set the value of the element named by ``handle``."""
        import ApplicationServices

        self._require_trusted()
        ref = self._ref_for(handle)
        error, settable = ApplicationServices.AXUIElementIsAttributeSettable(
            ref, ApplicationServices.kAXValueAttribute, None
        )
        if error != 0 or not settable:
            raise MacAXError(f"element {handle!r} has no settable AX value")
        error = ApplicationServices.AXUIElementSetAttributeValue(
            ref, ApplicationServices.kAXValueAttribute, value
        )
        if error != 0:
            raise MacAXError(f"setting the value of {handle!r} failed with AX error {error}")

    def focus(self, handle: str) -> None:
        """Give keyboard focus to the element named by ``handle``."""
        import ApplicationServices

        self._require_trusted()
        ref = self._ref_for(handle)
        error = ApplicationServices.AXUIElementSetAttributeValue(
            ref, ApplicationServices.kAXFocusedAttribute, True
        )
        if error != 0:
            raise MacAXError(f"focusing {handle!r} failed with AX error {error}")
