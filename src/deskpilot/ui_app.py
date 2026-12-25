"""The AppKit front-end: the bundled host's window (DESIGN §4.1).

Thin by construction. Everything the window shows was derived by
:mod:`deskpilot.ui_shell` (sections, status lines, History),
:mod:`deskpilot.ui_run` (the live run) or :mod:`deskpilot.ui_state`
(every run rendering) — this module only builds views, forwards the
user's actions to those layers, and runs the application loop. It
derives nothing itself, so the window cannot disagree with the
state it renders.

Phase scope (docs/ui/BUILD_PLAN.md): U1 — the sidebar (Run /
History / Settings) with its two status lines, History complete
(run list, trace detail, integrity states, export). U2 — the live
Run view: task entry, plan display with criterion chips, the
verdict feed rendered from the trace bridge as the run happens,
the cost footer, and Stop; runs execute on the practice desktop
through :class:`~deskpilot.ui_run.LiveRunController`, with the
provider the Settings state names (the fake provider in tests —
never a silent substitution). U3 — the needs-attention cards: the
window binds the UI approver (``deskpilot.ui_approver``) to every
run, and a pending card appears in the Run view with Approve once /
Deny (Deny takes the initial focus; an unanswered card denies by
default at the approver's window). U4 — the Settings surface
(``deskpilot.ui_settings``): provider/model with digest, posture,
the data statement, and the permissions panel with Re-check and
Open System Settings, plus a provider-endpoint field whose Apply
re-probes and re-derives the shell (an unreachable choice disables
Run with its reason and is never substituted). Live desktop mode
(U5) stays unbuilt.

AppKit values are treated as Any at the boundary, like the other
platform modules (see the mypy overrides in pyproject.toml).
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import AppKit
import objc

from deskpilot import app_host
from deskpilot.providers.base import ModelCapabilities
from deskpilot.providers.ollama import OllamaConfig, OllamaProvider
from deskpilot.trace_bridge import HistoryEntry
from deskpilot.types import Task
from deskpilot.ui_approver import UIApprover
from deskpilot.ui_run import LiveRunController, LiveRunState, build_practice_controller
from deskpilot.ui_shell import DEFAULT_MODEL, DEFAULT_PROVIDER_BASE, ShellState, build_shell

if TYPE_CHECKING:
    from collections.abc import Callable

    from deskpilot.providers.base import ModelProvider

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


def _run_text(state: LiveRunState) -> str:
    """The Run view's text for one live-run state (DESIGN §5).

    Plan first (steps with their criterion chips, before and during
    execution), then the verdict feed — the trace records as they
    arrived — then, at the terminal, the criteria check table and
    the outcome in the display state's own words.
    """
    lines = [state.mode_line]
    display = state.display
    if state.plan_steps:
        lines.append("")
        lines.append("Plan:")
        for step in state.plan_steps:
            lines.append(f"  {step.index + 1}. [{step.state}] {step.instruction}")
            for chip in step.criteria:
                lines.append(
                    f"       criterion: {chip.text} [{chip.form_label} · {chip.evidence_label}]"
                )
    if display is not None and display.feed:
        lines.append("")
        lines.append("Verdict feed:")
        for entry in display.feed:
            lines.append(f"  {entry.source}: {entry.text}")
    if state.attention is not None:
        attention = state.attention
        lines.append("")
        lines.append(f"Needs attention — {attention.kind}: {attention.headline}")
        lines.append(f"  {attention.body}")
        if attention.card is not None:
            card = attention.card
            lines.append(f"  Action: {card.action_description}")
            lines.append(f"  Target: {card.target_description or '(none)'}")
            lines.append(f"  {card.consequence}")
        for criterion in attention.criteria:
            lines.append(f"  criterion at stake: {criterion}")
    if display is not None and state.phase == "terminal":
        lines.append("")
        lines.append(f"{display.headline} — {display.badge}")
        if display.gate is not None:
            verdict = "passed" if display.gate.passed else "REFUSED"
            lines.append(f"Finish gate {verdict}: {display.gate.reason}")
        if state.criteria_checks:
            lines.append("Criteria:")
            for check in state.criteria_checks:
                gate = f" · {check.gate_check}" if check.gate_check else ""
                lines.append(f"  {check.text} — {check.step_check}{gate}")
    return "\n".join(lines)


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


def _default_provider() -> ModelProvider:
    """The window's provider: Ollama, as the shell state names it."""
    return OllamaProvider(
        OllamaConfig(
            model=DEFAULT_MODEL,
            base_url=DEFAULT_PROVIDER_BASE,
            capabilities=ModelCapabilities(
                model_id=DEFAULT_MODEL,
                vision=True,
                grounding=True,
                tool_calling=True,
                context_window=262144,
            ),
            temperature=0.0,
        )
    )


class _WindowDelegate(AppKit.NSObject):  # type: ignore[misc]  # NSObject is Any at the boundary
    """Builds the window's views and forwards user actions.

    One object serves as the buttons' target, the History table's
    data source and delegate, the Run view's driver and the Export
    button's target — the whole of the front-end's behaviour, over
    the shell state and the live-run controller.
    """

    shell: ShellState
    selected: HistoryEntry | None
    content: Any
    run_view: Any
    history_view: Any
    settings_view: Any
    table: Any
    detail: Any
    task_entry: Any
    run_button: Any
    stop_button: Any
    run_output: Any
    cost_label: Any
    controller: LiveRunController | None
    provider_factory: Callable[[], ModelProvider] | None
    runs_root: Path | None
    timer: Any
    approver: UIApprover | None
    card_text: Any
    approve_button: Any
    deny_button: Any
    card_sequence_shown: int
    settings_text: Any
    provider_field: Any

    def initWithShell_selected_(self, shell: ShellState, selected: Any) -> Any:
        """Create the delegate over a built shell state."""
        self = objc.super(_WindowDelegate, self).init()
        if self is None:
            return None
        self.shell = shell
        self.selected = selected
        self.controller = None
        self.provider_factory = None
        self.runs_root = None
        self.timer = None
        self.approver = None
        self.card_sequence_shown = 0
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

    # -- the live run (U2) ---------------------------------------------------

    def _provider(self) -> ModelProvider:
        """The provider a window run uses: injected, else Settings'."""
        if self.provider_factory is not None:
            return self.provider_factory()
        return _default_provider()

    def start_run(self, instruction: str, *, task_id: str | None = None) -> LiveRunController:
        """Start a practice-desktop run of ``instruction``; return its controller."""
        task_id = task_id or f"ui-run-{time.strftime('%H%M%S')}"
        root = self.runs_root or (self.shell.project_root / "evals" / "results" / "ui-runs")
        out_dir = root / task_id
        out_dir.mkdir(parents=True, exist_ok=True)
        self.approver = UIApprover()
        self.controller = build_practice_controller(
            task=Task(task_id=task_id, instruction=instruction),
            out_dir=out_dir,
            provider=self._provider(),
            approver=self.approver,
            provider_id="ollama" if self.provider_factory is None else "fake",
        )
        self.controller.start()
        self.poll_run()
        return self.controller

    def poll_run(self) -> None:
        """Refresh the Run view from the controller's latest state."""
        if self.controller is None:
            return
        state = self.controller.poll()
        self.run_output.setString_(_run_text(state))
        self.cost_label.setStringValue_(state.cost_line)
        running = not self.controller.done
        self.run_button.setEnabled_(not running and self.shell.run_section.run_enabled)
        self.stop_button.setEnabled_(running)
        self._refresh_card(state)

    def _refresh_card(self, state: LiveRunState) -> None:
        """Render the needs-attention card area for ``state`` (U3).

        Only an approval card is actionable (Approve once / Deny);
        escalation and clarification cards are surfaces — they are
        in the run text, with no decision to take. Deny takes the
        focus when a card first appears: the safe default is the
        focused default (DESIGN §11).
        """
        attention = state.attention
        card = attention.card if attention is not None else None
        if card is None:
            self.card_text.setStringValue_("")
            self.approve_button.setEnabled_(False)
            self.deny_button.setEnabled_(False)
            return
        lines = [
            f"Approval requested — {card.risk_label}",
            f"{card.action_description} (target: {card.target_description or '(none)'})",
            card.reason,
            card.consequence,
        ]
        lines.extend(f"criterion at stake: {criterion}" for criterion in card.criteria)
        self.card_text.setStringValue_("\n".join(lines))
        self.approve_button.setEnabled_(True)
        self.deny_button.setEnabled_(True)
        if card.sequence != self.card_sequence_shown:
            self.card_sequence_shown = card.sequence
            window = self.run_view.window() if self.run_view is not None else None
            if window is not None:
                window.makeFirstResponder_(self.deny_button)

    def approveClicked_(self, sender: Any) -> None:
        """Approve the pending card's single call."""
        if self.approver is not None:
            self.approver.answer(True)
            self.poll_run()

    def denyClicked_(self, sender: Any) -> None:
        """Deny the pending card's call."""
        if self.approver is not None:
            self.approver.answer(False)
            self.poll_run()

    def pollTimer_(self, timer: Any) -> None:
        """The run-loop timer's tick: refresh the Run view."""
        self.poll_run()

    def runClicked_(self, sender: Any) -> None:
        """Run the task in the entry field."""
        instruction = str(self.task_entry.string()).strip()
        if instruction:
            self.start_run(instruction)

    def stopClicked_(self, sender: Any) -> None:
        """Stop the running task (the controller's abort check)."""
        if self.controller is not None:
            self.controller.stop()
            self.poll_run()

    # -- settings (U4) --------------------------------------------------------

    def _refresh_settings(self) -> None:
        """Re-render the Settings text from the current shell."""
        self.settings_text.setString_("\n".join(self.shell.settings_lines))

    def recheckClicked_(self, sender: Any) -> None:
        """Re-check: re-measure the grant and re-derive the shell."""
        self.shell = self.shell.recheck_settings()
        self._refresh_settings()

    def openAccessibilityClicked_(self, sender: Any) -> None:
        """Open System Settings → Accessibility (verify the absence)."""
        url = AppKit.NSURL.URLWithString_(
            "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
        )
        AppKit.NSWorkspace.sharedWorkspace().openURL_(url)

    def applyProviderClicked_(self, sender: Any) -> None:
        """Apply the provider endpoint: probe it, re-derive the shell.

        The chosen endpoint stands even when unreachable — Run
        disables with the probe's reason; nothing is substituted.
        """
        base = str(self.provider_field.stringValue()).strip()
        if not base:
            return
        self.shell = self.shell.with_provider(base, self.shell.model)
        self._refresh_settings()
        self.poll_run()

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

    # -- construction ---------------------------------------------------------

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
        """The Run section: entry, plan/feed view, cost, Run/Stop (U2)."""
        state = self.shell.run_section
        view = AppKit.NSView.alloc().initWithFrame_(bounds)
        width = bounds.size.width
        height = bounds.size.height

        header = AppKit.NSTextField.alloc().initWithFrame_(
            AppKit.NSMakeRect(12, height - 64, width - 24, 52)
        )
        header.setEditable_(False)
        header.setBezeled_(False)
        header.setDrawsBackground_(False)
        header.setFont_(AppKit.NSFont.systemFontOfSize_(12.0))
        header_lines = [state.mode_line, state.provider_label, state.posture_line]
        if state.run_disabled_reason is not None:
            header_lines.append(f"Run is disabled. {state.run_disabled_reason}")
        header.setStringValue_("\n".join(header_lines))
        view.addSubview_(header)

        entry_scroll = AppKit.NSScrollView.alloc().initWithFrame_(
            AppKit.NSMakeRect(12, height - 124, width - 24, 52)
        )
        entry_scroll.setHasVerticalScroller_(True)
        entry = AppKit.NSTextView.alloc().initWithFrame_(entry_scroll.contentView().frame())
        entry.setFont_(AppKit.NSFont.systemFontOfSize_(13.0))
        entry_scroll.setDocumentView_(entry)
        view.addSubview_(entry_scroll)
        self.task_entry = entry

        run_button = AppKit.NSButton.alloc().initWithFrame_(
            AppKit.NSMakeRect(12, height - 156, 120, 26)
        )
        run_button.setTitle_("Run")
        run_button.setTarget_(self)
        run_button.setAction_("runClicked:")
        run_button.setEnabled_(state.run_enabled)
        view.addSubview_(run_button)
        self.run_button = run_button

        stop_button = AppKit.NSButton.alloc().initWithFrame_(
            AppKit.NSMakeRect(140, height - 156, 120, 26)
        )
        stop_button.setTitle_("Stop")
        stop_button.setTarget_(self)
        stop_button.setAction_("stopClicked:")
        stop_button.setEnabled_(False)
        view.addSubview_(stop_button)
        self.stop_button = stop_button

        card = AppKit.NSTextField.alloc().initWithFrame_(
            AppKit.NSMakeRect(12, height - 224, width - 244, 60)
        )
        card.setEditable_(False)
        card.setBezeled_(False)
        card.setDrawsBackground_(False)
        card.setFont_(AppKit.NSFont.systemFontOfSize_(12.0))
        card.setStringValue_("")
        view.addSubview_(card)
        self.card_text = card

        approve_button = AppKit.NSButton.alloc().initWithFrame_(
            AppKit.NSMakeRect(width - 224, height - 196, 104, 26)
        )
        approve_button.setTitle_("Approve once")
        approve_button.setTarget_(self)
        approve_button.setAction_("approveClicked:")
        approve_button.setEnabled_(False)
        view.addSubview_(approve_button)
        self.approve_button = approve_button

        deny_button = AppKit.NSButton.alloc().initWithFrame_(
            AppKit.NSMakeRect(width - 112, height - 196, 100, 26)
        )
        deny_button.setTitle_("Deny")
        deny_button.setTarget_(self)
        deny_button.setAction_("denyClicked:")
        deny_button.setEnabled_(False)
        view.addSubview_(deny_button)
        self.deny_button = deny_button

        output_frame = AppKit.NSMakeRect(12, 34, width - 24, height - 266)
        output_scroll = _text_view("", frame=output_frame)
        self.run_output = output_scroll.documentView()
        view.addSubview_(output_scroll)

        cost = AppKit.NSTextField.alloc().initWithFrame_(AppKit.NSMakeRect(12, 6, width - 24, 22))
        cost.setEditable_(False)
        cost.setBezeled_(False)
        cost.setDrawsBackground_(False)
        cost.setFont_(AppKit.NSFont.systemFontOfSize_(11.0))
        cost.setStringValue_("")
        view.addSubview_(cost)
        self.cost_label = cost

        recent = ["", "Recent runs:"]
        recent.extend(f"  {_entry_row(entry)}" for entry in state.recent)
        if not state.recent:
            recent.append("  (none recorded yet)")
        if self.controller is None:
            self.run_output.setString_("\n".join(recent))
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
        """The Settings section: the U4 surface, its buttons, provider field."""
        view = AppKit.NSView.alloc().initWithFrame_(bounds)
        width = bounds.size.width
        height = bounds.size.height

        text_frame = AppKit.NSMakeRect(0, 64, width, height - 64)
        text_scroll = _text_view("\n".join(self.shell.settings_lines), frame=text_frame)
        self.settings_text = text_scroll.documentView()
        view.addSubview_(text_scroll)

        recheck = AppKit.NSButton.alloc().initWithFrame_(AppKit.NSMakeRect(12, 34, 190, 26))
        recheck.setTitle_("Re-check")
        recheck.setTarget_(self)
        recheck.setAction_("recheckClicked:")
        view.addSubview_(recheck)

        open_settings = AppKit.NSButton.alloc().initWithFrame_(AppKit.NSMakeRect(210, 34, 300, 26))
        open_settings.setTitle_("Open System Settings → Accessibility")
        open_settings.setTarget_(self)
        open_settings.setAction_("openAccessibilityClicked:")
        view.addSubview_(open_settings)

        field = AppKit.NSTextField.alloc().initWithFrame_(AppKit.NSMakeRect(12, 4, 380, 24))
        field.setStringValue_(self.shell.provider_base)
        view.addSubview_(field)
        self.provider_field = field

        apply_button = AppKit.NSButton.alloc().initWithFrame_(AppKit.NSMakeRect(400, 4, 190, 26))
        apply_button.setTitle_("Apply provider")
        apply_button.setTarget_(self)
        apply_button.setAction_("applyProviderClicked:")
        view.addSubview_(apply_button)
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
    delegate.timer = (
        AppKit.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            0.25, delegate, "pollTimer:", None, True
        )
    )

    window.makeKeyAndOrderFront_(None)
    app.activateIgnoringOtherApps_(True)
    app.run()
    return 0


__all__ = ["SELECT_TRACE_ENV", "run_ui"]
