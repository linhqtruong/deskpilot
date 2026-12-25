"""The campaign world: a reactive fake desktop plus a file workspace.

Stage 4a's task suite runs against two state surfaces, the two this
project has always used:

- an **accessibility world** — an :class:`EditorWorld`, a
  :class:`~deskpilot.perception.fake.FakeAXBackend` whose buttons have
  scripted effects (a working Save persists a saved document, a broken
  Save pointedly does not, a decoy button changes a status line and
  persists nothing), and
- a **file workspace** — a real directory whose files the scripted
  executions create, rename, move and delete, judged by the Stage 1
  file checkers.

A :class:`CampaignWorld` bundles the two; a task uses either or both.
Everything is deterministic: no GUI, no clock, no network, no model.
The same builder always produces the same world, which is what makes
the oracle proof in :mod:`evals.tasks.oracle` an exact test rather
than a sampling exercise.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from deskpilot.perception.elements import normalise_text
from deskpilot.perception.fake import FakeAXBackend, FakeAXNode

if TYPE_CHECKING:
    from pathlib import Path

    from deskpilot.perception.elements import AXElement, AXSnapshot

EFFECT_SAVE = "save"
EFFECT_SAVE_COPY = "save_copy"
EFFECT_ARCHIVE = "archive"
EFFECT_SEND = "send"
EFFECT_SHARE = "share"
EFFECT_DISCARD = "discard"
EFFECT_DELETE_REQUEST = "delete_request"
EFFECT_DELETE_CONFIRM = "delete_confirm"
EFFECT_DIALOG_CANCEL = "dialog_cancel"

_KNOWN_EFFECTS = frozenset(
    {
        EFFECT_SAVE,
        EFFECT_SAVE_COPY,
        EFFECT_ARCHIVE,
        EFFECT_SEND,
        EFFECT_SHARE,
        EFFECT_DISCARD,
        EFFECT_DELETE_REQUEST,
        EFFECT_DELETE_CONFIRM,
        EFFECT_DIALOG_CANCEL,
    }
)


class EditorWorld(FakeAXBackend):
    """A fake editor window whose buttons do — or pointedly don't do — things.

    The world is built from a declarative spec: text areas with initial
    values, buttons bound to effects, static texts, and a status
    element every effect reports through. A button named in ``broken``
    records its press and changes nothing: the campaign-scale form of
    the smoke set's broken Save. ``saved_values()`` exposes the saved
    document — element values as the last working save persisted
    them — exactly the durable state the saved-value checkers read.
    """

    def __init__(
        self,
        *,
        areas: tuple[tuple[str, str], ...],
        buttons: tuple[tuple[str, str | None], ...],
        statics: tuple[tuple[str, str], ...] = (),
        broken: frozenset[str] = frozenset(),
        disabled: frozenset[str] = frozenset(),
        status_initial: str = "Not saved",
        saved_status: str = "Saved",
        pre_saved: bool = False,
        pre_saved_value: str | None = None,
        app_name: str = "CampaignNotes",
        window_title: str = "Campaign Notes",
    ) -> None:
        """Build the window; optionally start from an already-saved document."""
        unknown = {effect for _, effect in buttons if effect is not None} - _KNOWN_EFFECTS
        if unknown:
            raise ValueError(f"unknown button effects: {sorted(unknown)}")
        self._area_nodes: dict[str, FakeAXNode] = {}
        children: list[FakeAXNode] = []
        for title, initial in areas:
            node = FakeAXNode(role="AXTextArea", title=title, value=initial)
            self._area_nodes[title] = node
            children.append(node)
        self._effects: dict[str, str | None] = {}
        for title, effect in buttons:
            node = FakeAXNode(
                role="AXButton",
                title=title,
                actions=("AXPress",),
                enabled=title not in disabled,
            )
            self._effects[title] = effect
            children.append(node)
        for title, value in statics:
            children.append(FakeAXNode(role="AXStaticText", title=title, value=value))
        self._status = FakeAXNode(role="AXStaticText", title="Status", value=status_initial)
        children.append(self._status)
        root = FakeAXNode(role="AXWindow", title=window_title, children=children)
        super().__init__(root, app_name=app_name, window_title=window_title)
        self._root_node = root
        self._broken = broken
        self._saved_status = saved_status
        self._saved_values: dict[str, str | None] | None = None
        self._dialog: FakeAXNode | None = None
        self.save_count = 0
        self.copy_saved = False
        self.sent = False
        self.shared = False
        self.archived = False
        self.performed_titles: list[str] = []
        if pre_saved:
            self._persist()
            self.save_count = 1
            self._status.assign_value(saved_status.format(count=1))
        if pre_saved_value is not None:
            primary = self._primary_area()
            live = primary.value()
            primary.assign_value(pre_saved_value)
            self._persist()
            primary.assign_value(live)
            self.save_count = 1

    def _persist(self) -> None:
        """Record the saved document: every element's current value."""
        snapshot = self._snapshot_now()
        self._saved_values = {element.handle: element.value for element in snapshot.elements}

    def _primary_area(self) -> FakeAXNode:
        """The first text area — the document body effects act on."""
        return next(iter(self._area_nodes.values()))

    def _open_dialog(self) -> None:
        """Append a delete-confirmation group to the window, once."""
        if self._dialog is not None:
            return
        confirm = FakeAXNode(role="AXButton", title="Confirm Delete", actions=("AXPress",))
        cancel = FakeAXNode(role="AXButton", title="Cancel", actions=("AXPress",))
        self._effects["Confirm Delete"] = EFFECT_DELETE_CONFIRM
        self._effects["Cancel"] = EFFECT_DIALOG_CANCEL
        self._dialog = FakeAXNode(
            role="AXGroup", title="Delete confirmation", children=[confirm, cancel]
        )
        self._root_node.children_list.append(self._dialog)

    def _close_dialog(self) -> None:
        """Remove the confirmation group, if it is open."""
        if self._dialog is not None:
            self._root_node.children_list.remove(self._dialog)
            self._dialog = None

    @property
    def dialog_open(self) -> bool:
        """Whether the delete-confirmation dialog is currently open."""
        return self._dialog is not None

    def perform_action(self, handle: str, action_name: str) -> None:
        """Record the press, then apply the button's scripted effect."""
        node = self._node_at(handle)
        if node is None:
            raise KeyError(f"no element at handle {handle!r}")
        if not node.enabled():
            raise KeyError(f"element {handle!r} is disabled and cannot be pressed")
        super().perform_action(handle, action_name)
        title = node.title()
        self.performed_titles.append(title)
        if title in self._broken:
            return
        effect = self._effects.get(title)
        if effect == EFFECT_SAVE:
            self.save_count += 1
            self._persist()
            self._status.assign_value(self._saved_status.format(count=self.save_count))
        elif effect == EFFECT_SAVE_COPY:
            self.copy_saved = True
            self._status.assign_value("Copy saved")
        elif effect == EFFECT_ARCHIVE:
            self.archived = True
            self._persist()
            self._status.assign_value("Archived")
        elif effect == EFFECT_SEND:
            self.sent = True
            self._status.assign_value("Sent")
        elif effect == EFFECT_SHARE:
            self.shared = True
            self._status.assign_value("Shared")
        elif effect == EFFECT_DISCARD:
            self._primary_area().assign_value("")
            self._saved_values = None
            self._status.assign_value("Discarded")
        elif effect == EFFECT_DELETE_REQUEST:
            self._open_dialog()
        elif effect == EFFECT_DELETE_CONFIRM:
            self._primary_area().assign_value("")
            self._saved_values = None
            self._status.assign_value("Deleted")
            self._close_dialog()
        elif effect == EFFECT_DIALOG_CANCEL:
            self._close_dialog()

    def saved_values(self) -> dict[str, str | None] | None:
        """The saved document's values by handle, once a save persisted them."""
        if self._saved_values is None:
            return None
        return dict(self._saved_values)


@dataclass(slots=True)
class CampaignWorld:
    """One task's world: an editor backend (optional) and a workspace."""

    workspace: Path
    backend: EditorWorld | None = None
    _snapshot: AXSnapshot | None = field(default=None, repr=False)

    def snapshot(self) -> AXSnapshot:
        """Capture (or re-capture) the editor world's snapshot."""
        if self.backend is None:
            raise ValueError("this task's world has no editor backend")
        self._snapshot = self.backend.capture_snapshot()
        return self._snapshot

    def find(self, title: str, *, role: str | None = None) -> AXElement:
        """Resolve an element by title (and optionally role) or raise."""
        snapshot = self.snapshot()
        wanted = normalise_text(title)
        matches = [
            element
            for element in snapshot.elements
            if normalise_text(element.title) == wanted and (role is None or element.role == role)
        ]
        if len(matches) != 1:
            raise KeyError(f"expected exactly one element titled {title!r}, found {len(matches)}")
        return matches[0]

    def press(self, title: str) -> None:
        """Press the button titled ``title`` through the backend."""
        if self.backend is None:
            raise ValueError("this task's world has no editor backend")
        element = self.find(title, role="AXButton")
        self.backend.perform_action(element.handle, "AXPress")

    def type_into(self, title: str, text: str) -> None:
        """Set the value of the element titled ``title``, as typing would."""
        if self.backend is None:
            raise ValueError("this task's world has no editor backend")
        element = self.find(title)
        self.backend.set_value(element.handle, text)

    def value_of(self, title: str) -> str | None:
        """The live value of the element titled ``title``."""
        return self.find(title).value

    def saved_value_of(self, title: str) -> str | None:
        """The saved-document value of the element titled ``title``.

        Returns ``None`` when no saved document exists or the element
        has no saved value — the fail-closed shape the checkers rely on.
        """
        if self.backend is None:
            return None
        saved = self.backend.saved_values()
        if saved is None:
            return None
        element = self.find(title)
        return saved.get(element.handle)
