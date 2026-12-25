"""The AppKit front-end: the bundled host's window (DESIGN §4.1).

Thin by construction. Everything the window shows was derived by
:mod:`deskpilot.ui_shell` from the host status log, a provider
probe and the sealed traces, and every run rendering comes from
:mod:`deskpilot.ui_state` — this module only builds views,
forwards the user's selection, and runs the application loop. It
derives nothing itself, so the window cannot disagree with the
shell state it renders.

Phase scope (docs/ui/BUILD_PLAN.md, U1): the sidebar (Run /
History / Settings) with its two status lines, History complete
(run list, trace detail, integrity states, export), the Run
section's idle state with Run disabled-with-reason, and the
Settings section's status lines. The live task view is U2; the
settings surface is U4; live desktop mode (U5) stays unbuilt.

AppKit values are treated as Any at the boundary, like the other
platform modules (see the mypy overrides in pyproject.toml).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import AppKit
import objc

from deskpilot import app_host
from deskpilot.trace_bridge import HistoryEntry
from deskpilot.ui_shell import ShellState, build_shell

SELECT_TRACE_ENV = "DESKPILOT_UI_TRACE"
"""Dev hook: a trace path History opens selected (acceptance runs)."""


def _entry_badge(entry: HistoryEntry) -> str:
    """The badge a History row shows for one entry."""
    if entry.state is None:
        return "Integrity check failed"
    return entry.state.badge


def _entry_row(entry: HistoryEntry) -> str:
    """The one-line History row for one entry (DESIGN §6.1)."""
    when = entry.state.started_at if entry.state is not None else ""
    return f"{entry.label} — {_entry_badge(entry)} — {when}"


def _default_selection(shell: ShellState) -> HistoryEntry | None:
    """The entry History opens with: the dev hook's, else the newest."""
    wanted = os.environ.get(SELECT_TRACE_ENV)
    entries = shell.history.entries
    if wanted:
        for entry in entries:
            if str(entry.trace_path) == wanted:
                return entry
    return entries[0] if entries else None


def _text_view(text: str, *, frame: Any) -> Any:
    """A read-only, wrapping text view in a scroll view."""
    scroll = AppKit.NSScrollView.alloc().initWithFrame_(frame)
    scroll.setHasVerticalScroller_(True)
    scroll.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)
    view = AppKit.NSTextView.alloc().initWithFrame_(scroll.contentView().frame())
    view.setEditable_(False)
    view.setFont_(AppKit.NSFont.monospacedSystemFontOfSize_weight_(11.0, 0.0))
    view.setString_(text)
    view.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)
    scroll.setDocumentView_(view)
    return scroll


class _WindowDelegate(AppKit.NSObject):  # type: ignore[misc]  # NSObject is Any at the boundary
    """Builds the window's views and forwards user selection.

    One object serves as the buttons' target, the History table's
    data source and delegate, and the Export button's target —
    the whole of the front-end's behaviour, over the shell state.
    """

    shell: ShellState
    selected: HistoryEntry | None
    content: Any
    run_view: Any
    history_view: Any
    settings_view: Any
    table: Any
    detail: Any

    def initWithShell_selected_(self, shell: ShellState, selected: Any) -> Any:
        """Create the delegate over a built shell state."""
        self = objc.super(_WindowDelegate, self).init()
        if self is None:
            return None
        self.shell = shell
        self.selected = selected
        return self

    # -- section switching -------------------------------------------------

    def sectionClicked_(self, sender: Any) -> None:
        """Show the section whose sidebar button was clicked."""
        views = {
            0: self.run_view,
            1: self.history_view,
            2: self.settings_view,
        }
        for view in views.values():
            view.removeFromSuperview()
        chosen = views[int(sender.tag())]
        chosen.setFrame_(self.content.bounds())
        self.content.addSubview_(chosen)

    # -- history table ------------------------------------------------------

    def numberOfRowsInTableView_(self, table: Any) -> int:
        """The History row count: one per recorded run."""
        return len(self.shell.history.entries)

    def tableView_objectValueForTableColumn_row_(self, table: Any, column: Any, row: int) -> str:
        """The History row text for ``row``."""
        return _entry_row(self.shell.history.entries[row])

    def tableViewSelectionDidChange_(self, notification: Any) -> None:
        """Open the selected run in the detail view."""
        row = self.table.selectedRow()
        if row < 0:
            return
        self.selected = self.shell.history.entries[row]
        self._show_detail()

    def exportClicked_(self, sender: Any) -> None:
        """Export the selected run's audit bundle and say where."""
        if self.selected is None:
            return
        dest = app_host.log_dir() / "exports"
        bundle = self.shell.export(self.selected, dest)
        detail = self.shell.select(self.selected)
        self.detail.setString_(f"Exported audit bundle: {bundle}\n\n{detail.detail_text}")

    # -- construction --------------------------------------------------------

    def _show_detail(self) -> None:
        """Render the selected entry into the detail view."""
        if self.selected is None:
            self.detail.setString_(self.shell.history_empty_text or "")
            return
        self.detail.setString_(self.shell.select(self.selected).detail_text)

    def build_into(self, content: Any) -> None:
        """Build the three section views inside ``content``."""
        self.content = content
        bounds = content.bounds()
        self.run_view = self._build_run(bounds)
        self.history_view = self._build_history(bounds)
        self.settings_view = self._build_settings(bounds)
        content.addSubview_(self.run_view)

    def _build_run(self, bounds: Any) -> Any:
        """The Run section: idle state, Run disabled-with-reason."""
        state = self.shell.run_section
        lines = [
            state.mode_line,
            state.provider_label,
            self.shell.sidebar.provider.detail,
            "",
            f"Run is disabled. {state.run_disabled_reason}",
            "",
            "Recent runs:",
        ]
        lines.extend(f"  {_entry_row(entry)}" for entry in state.recent)
        if not state.recent:
            lines.append("  (none recorded yet)")
        view = AppKit.NSView.alloc().initWithFrame_(bounds)
        view.addSubview_(_text_view("\n".join(lines), frame=bounds))
        return view

    def _build_history(self, bounds: Any) -> Any:
        """The History section: run list over trace detail."""
        view = AppKit.NSView.alloc().initWithFrame_(bounds)
        width = bounds.size.width
        height = bounds.size.height
        list_frame = AppKit.NSMakeRect(0, height * 0.45, width, height * 0.55)
        scroll = AppKit.NSScrollView.alloc().initWithFrame_(list_frame)
        scroll.setHasVerticalScroller_(True)
        scroll.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)
        table = AppKit.NSTableView.alloc().initWithFrame_(scroll.contentView().frame())
        column = AppKit.NSTableColumn.alloc().initWithIdentifier_("run")
        column.setWidth_(width)
        table.addTableColumn_(column)
        table.setHeaderView_(None)
        table.setDataSource_(self)
        table.setDelegate_(self)
        scroll.setDocumentView_(table)
        view.addSubview_(scroll)
        self.table = table

        detail_frame = AppKit.NSMakeRect(0, 28, width, height * 0.45 - 28)
        detail_scroll = _text_view("", frame=detail_frame)
        self.detail = detail_scroll.documentView()
        view.addSubview_(detail_scroll)

        button = AppKit.NSButton.alloc().initWithFrame_(AppKit.NSMakeRect(width - 190, 0, 190, 26))
        button.setTitle_("Export audit bundle")
        button.setTarget_(self)
        button.setAction_("exportClicked:")
        view.addSubview_(button)

        if self.selected is not None:
            index = self.shell.history.entries.index(self.selected)
            table.selectRowIndexes_byExtendingSelection_(
                AppKit.NSIndexSet.indexSetWithIndex_(index), False
            )
        self._show_detail()
        return view

    def _build_settings(self, bounds: Any) -> Any:
        """The Settings section: the live status lines (U1 scope)."""
        view = AppKit.NSView.alloc().initWithFrame_(bounds)
        view.addSubview_(_text_view("\n".join(self.shell.settings_lines), frame=bounds))
        return view


def run_ui(*, trusted: bool, root: Path) -> int:
    """Build the shell state, open the window, serve until quit.

    Records the stage-``"ui"`` status line first (what the window
    opened with), then runs the application loop. Returns 0 when
    the user quits.
    """
    shell = build_shell(root, access_trusted=trusted)
    selected = _default_selection(shell)
    entries = shell.history.entries
    app_host.record_ui_status(
        history_runs=len(entries),
        integrity_failed=sum(1 for entry in entries if entry.integrity_failed),
        selected_task=(
            selected.state.task_id
            if selected is not None and selected.state is not None
            else (selected.label if selected is not None else None)
        ),
        selected_badge=_entry_badge(selected) if selected is not None else None,
    )

    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
    menu = AppKit.NSMenu.alloc().init()
    app_item = AppKit.NSMenuItem.alloc().init()
    menu.addItem_(app_item)
    app_menu = AppKit.NSMenu.alloc().init()
    quit_item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "Quit DeskPilot", "terminate:", "q"
    )
    app_menu.addItem_(quit_item)
    app_item.setSubmenu_(app_menu)
    app.setMainMenu_(menu)

    delegate = _WindowDelegate.alloc().initWithShell_selected_(shell, selected)
    frame = AppKit.NSMakeRect(0.0, 0.0, 1120.0, 720.0)
    window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        frame,
        AppKit.NSWindowStyleMaskTitled
        | AppKit.NSWindowStyleMaskClosable
        | AppKit.NSWindowStyleMaskMiniaturizable
        | AppKit.NSWindowStyleMaskResizable,
        AppKit.NSBackingStoreBuffered,
        False,
    )
    window.setTitle_("DeskPilot")
    window.center()

    content = window.contentView()
    sidebar = AppKit.NSView.alloc().initWithFrame_(AppKit.NSMakeRect(0, 0, 220, 720))
    sidebar.setAutoresizingMask_(AppKit.NSViewHeightSizable)
    for index, name in enumerate(shell.sections):
        button = AppKit.NSButton.alloc().initWithFrame_(
            AppKit.NSMakeRect(12, 660 - index * 34, 196, 28)
        )
        button.setTitle_(name)
        button.setTag_(index)
        button.setTarget_(delegate)
        button.setAction_("sectionClicked:")
        sidebar.addSubview_(button)
    status = AppKit.NSTextField.alloc().initWithFrame_(AppKit.NSMakeRect(12, 12, 196, 64))
    status.setEditable_(False)
    status.setBezeled_(False)
    status.setDrawsBackground_(False)
    status.setFont_(AppKit.NSFont.systemFontOfSize_(11.0))
    status.setStringValue_(f"{shell.sidebar.access_label}\n{shell.sidebar.provider.label}")
    sidebar.addSubview_(status)
    content.addSubview_(sidebar)

    main_area = AppKit.NSView.alloc().initWithFrame_(AppKit.NSMakeRect(220, 0, 900, 720))
    main_area.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)
    content.addSubview_(main_area)
    delegate.build_into(main_area)

    window.makeKeyAndOrderFront_(None)
    app.activateIgnoringOtherApps_(True)
    app.run()
    return 0


__all__ = ["SELECT_TRACE_ENV", "run_ui"]
