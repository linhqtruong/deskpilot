"""U1 acceptance (window side): the front-end over the shell state.

The delegate is constructed for real (AppKit objects, no display
server needed for view construction) over the generation-6 suite:
the History table must carry the shell's rows, and opening the
broken-Save run must put the refusal — the gate's own words — in
the detail view. These tests exist because the live launch caught
two pyobjc init errors the shell tests could not see.
"""

from pathlib import Path

import AppKit

from deskpilot.trace_bridge import HistoryEntry
from deskpilot.ui_app import _entry_row, _WindowDelegate
from deskpilot.ui_shell import ProviderStatus, build_shell

RESULTS = Path(__file__).resolve().parents[1] / "evals" / "results"
GEN6 = RESULTS / "stage3-live-smoke-steering"


def _delegate() -> _WindowDelegate:
    shell = build_shell(
        RESULTS.parent.parent,
        access_trusted=False,
        probe=lambda: ProviderStatus(True, "Provider: fake", "fake probe"),
        history_roots=[GEN6],
    )
    broken = next(
        entry for entry in shell.history.entries if entry.label == "smoke-note-save-broken"
    )
    delegate = _WindowDelegate.alloc().initWithShell_selected_(shell, broken)
    assert delegate is not None
    return delegate


def test_history_table_rows_come_from_the_shell() -> None:
    delegate = _delegate()
    assert delegate.numberOfRowsInTableView_(None) == 8
    rows = [delegate.tableView_objectValueForTableColumn_row_(None, None, row) for row in range(8)]
    assert all(" — " in row for row in rows)
    broken_row = next(row for row in rows if "smoke-note-save-broken" in row)
    assert "Refused" in broken_row


def test_detail_view_opens_on_the_refusal() -> None:
    delegate = _delegate()
    content = AppKit.NSView.alloc().initWithFrame_(AppKit.NSMakeRect(0, 0, 900, 720))
    delegate.build_into(content)
    assert delegate.table.numberOfRows() == 8
    detail = str(delegate.detail.string())
    assert "Not certified — Refused" in detail
    assert "no saved document is recorded" in detail
    assert "Integrity: OK" in detail


def test_entry_row_for_an_integrity_failure() -> None:
    entry = HistoryEntry(
        run_dir=GEN6 / "smoke-note-save-broken",
        trace_path=GEN6 / "smoke-note-save-broken" / "trace.jsonl",
        label="smoke-note-save-broken",
        state=None,
        integrity_error="record hash does not match its contents",
        integrity_seq=1,
        duration_s=None,
    )
    assert "Integrity check failed" in _entry_row(entry)
