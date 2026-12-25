"""U1 acceptance (window side): the front-end over the shell state.

The delegate is constructed for real (AppKit objects, no display
server needed for view construction) over the generation-6 suite:
the History table must carry the shell's rows, and opening the
broken-Save run must put the refusal — the gate's own words — in
the detail view. These tests exist because the live launch caught
two pyobjc init errors the shell tests could not see.
"""

import json
from pathlib import Path

import AppKit
import pytest

from deskpilot import app_host
from deskpilot.providers.base import ModelCapabilities
from deskpilot.providers.fake import FakeProvider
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


_CAPS = ModelCapabilities(
    model_id="fake-1",
    vision=True,
    grounding=True,
    tool_calling=True,
    context_window=8192,
)
_NOTE_PLAN = {
    "steps": [
        {
            "instruction": "Type the text 'hello from stage 3' into the note body",
            "target": "the Note body text area",
            "action": "type_text",
            "text": "hello from stage 3",
            "success_criteria": ["value of Note body is hello from stage 3"],
        },
        {
            "instruction": "Save the note by activating the Save button",
            "target": "the Save button",
            "action": "ax_action",
            "text": "AXPress",
            "success_criteria": ["saved value of Note body is hello from stage 3"],
        },
    ],
    "rationale": "write the note, then save it",
}
_VERDICT = {"passed": True, "evidence": ["fake"], "reason": "fake verifier: criteria hold"}


def test_run_view_drives_a_practice_run_to_a_verified_terminal(tmp_path: Path) -> None:
    delegate = _delegate()
    delegate.runs_root = tmp_path
    delegate.provider_factory = lambda: FakeProvider(
        _CAPS,
        replies=[json.dumps(_NOTE_PLAN), json.dumps(_VERDICT), json.dumps(_VERDICT)],
    )
    content = AppKit.NSView.alloc().initWithFrame_(AppKit.NSMakeRect(0, 0, 900, 720))
    delegate.build_into(content)
    controller = delegate.start_run(
        'write the note text "hello from stage 3" and save the note',
        task_id="ui-test-note-save",
    )
    controller.join(timeout=60)
    delegate.poll_run()
    output = str(delegate.run_output.string())
    assert "Plan:" in output
    assert "saved value of Note body is hello from stage 3" in output
    assert "saved state" in output
    assert "Verdict feed:" in output
    assert "Verified complete" in output
    assert "Model calls:" in str(delegate.cost_label.stringValue())
    assert controller.feed_differences() == ()
    assert bool(delegate.run_button.isEnabled())
    assert not bool(delegate.stop_button.isEnabled())


_DELETE_PLAN = {
    "steps": [
        _NOTE_PLAN["steps"][0],
        {
            "instruction": "Delete the draft by pressing Save",
            "target": "the Save button",
            "action": "ax_action",
            "text": "AXPress",
            "success_criteria": ["saved value of Note body is hello from stage 3"],
        },
    ],
    "rationale": "type the note, then carry out the delete-named save",
}


def test_run_view_approval_card_approve_once(tmp_path: Path) -> None:
    import time

    delegate = _delegate()
    delegate.runs_root = tmp_path
    delegate.provider_factory = lambda: FakeProvider(
        _CAPS,
        replies=[json.dumps(_DELETE_PLAN), json.dumps(_VERDICT), json.dumps(_VERDICT)],
    )
    content = AppKit.NSView.alloc().initWithFrame_(AppKit.NSMakeRect(0, 0, 900, 720))
    delegate.build_into(content)
    controller = delegate.start_run(
        "type the note, then delete the draft", task_id="ui-test-delete"
    )
    deadline = time.monotonic() + 30
    answered = False
    while not controller.done:
        assert time.monotonic() < deadline
        if delegate.approver is not None and delegate.approver.pending is not None:
            delegate.poll_run()
            card_text = str(delegate.card_text.stringValue())
            assert "Delete the draft by pressing Save" in card_text
            assert "irreversible" in card_text
            assert "criterion at stake: saved value of Note body" in card_text
            assert bool(delegate.deny_button.isEnabled())
            delegate.approveClicked_(None)
            answered = True
        time.sleep(0.01)
    assert answered
    delegate.poll_run()
    output = str(delegate.run_output.string())
    assert "Verified complete" in output
    assert not bool(delegate.approve_button.isEnabled())
    assert not bool(delegate.deny_button.isEnabled())
    assert controller.feed_differences() == ()


def test_settings_view_renders_the_permissions_reality(tmp_path: Path) -> None:
    delegate = _delegate()
    content = AppKit.NSView.alloc().initWithFrame_(AppKit.NSMakeRect(0, 0, 900, 720))
    delegate.build_into(content)
    text = str(delegate.settings_text.string())
    assert "Not granted — no prompt available" in text
    assert "ad-hoc signed" in text
    assert "nothing to switch on in System Settings" in text
    assert "No telemetry" in text
    assert "Digest:" in text
    assert str(delegate.provider_field.stringValue()) == "http://192.168.68.65:11434"


def test_settings_apply_provider_unreachable_disables_run(tmp_path: Path) -> None:
    delegate = _delegate()
    content = AppKit.NSView.alloc().initWithFrame_(AppKit.NSMakeRect(0, 0, 900, 720))
    delegate.build_into(content)
    delegate.provider_field.setStringValue_("http://127.0.0.1:1")
    delegate.applyProviderClicked_(None)
    # The unreachable choice stands; Run disables with the reason.
    assert delegate.shell.provider_base == "http://127.0.0.1:1"
    assert delegate.shell.run_section.run_enabled is False
    reason = delegate.shell.run_section.run_disabled_reason
    assert reason is not None and "did not answer" in reason
    assert "unreachable" in str(delegate.settings_text.string())


def test_settings_recheck_remeasures_the_grant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(app_host.LOG_DIR_ENV, str(tmp_path))
    delegate = _delegate()
    content = AppKit.NSView.alloc().initWithFrame_(AppKit.NSMakeRect(0, 0, 900, 720))
    delegate.build_into(content)
    delegate.recheckClicked_(None)
    # The re-check ran the host's own request (this test process is
    # unbundled, so the measured answer is the not-granted reality)
    # and recorded a fresh status line in the redirected log.
    lines = (tmp_path / "host_status.jsonl").read_text(encoding="utf-8").splitlines()
    assert lines, "re-check must record a fresh host status line"
    assert delegate.shell.settings.permissions.state == "not_granted_no_prompt"
    assert "Not granted — no prompt available" in str(delegate.settings_text.string())
