"""Stage 3 ledger tests: violation checking and the durable artefact."""

import pytest

from deskpilot.ledger import ConstraintLedger
from deskpilot.perception.fake import FakeAXBackend, FakeAXNode
from deskpilot.types import StateView


def _backend(*, with_dialog: bool) -> FakeAXBackend:
    children = [FakeAXNode(role="AXTextArea", title="Note body", value="draft")]
    if with_dialog:
        children.append(FakeAXNode(role="AXButton", title="Delete confirmation"))
    window = FakeAXNode(role="AXWindow", title="Demo", children=children)
    return FakeAXBackend(window, app_name="DemoNotes", window_title="Demo")


def _ledger_and_state(*, with_dialog: bool):
    backend = _backend(with_dialog=with_dialog)
    state = backend.capture_snapshot().state_view()
    return ConstraintLedger(snapshot_source=backend.last_snapshot), state


def test_forbid_element_flags_a_dialog_on_screen():
    ledger, state = _ledger_and_state(with_dialog=True)
    ledger.add_constraint("forbid element: Delete confirmation")
    (violation,) = ledger.violations(state)
    assert "Delete confirmation" in violation
    assert "on screen" in violation


def test_forbid_element_passes_when_the_dialog_is_absent():
    ledger, state = _ledger_and_state(with_dialog=False)
    ledger.add_constraint("forbid element: Delete confirmation")
    assert ledger.violations(state) == ()


def test_require_element_flags_its_absence():
    ledger, state = _ledger_and_state(with_dialog=False)
    ledger.add_constraint("require element: Delete confirmation")
    (violation,) = ledger.violations(state)
    assert "not on screen" in violation


def test_forbid_text_searches_titles_values_and_summary():
    ledger, state = _ledger_and_state(with_dialog=False)
    ledger.add_constraint("forbid text: draft")
    (violation,) = ledger.violations(state)
    assert "visible" in violation
    ledger2, state2 = _ledger_and_state(with_dialog=False)
    ledger2.add_constraint("forbid text: published")
    assert ledger2.violations(state2) == ()


def test_element_forms_without_a_snapshot_are_unverifiable_violations():
    ledger = ConstraintLedger()
    ledger.add_constraint("forbid element: Delete confirmation")
    (violation,) = ledger.violations(StateView(ax_revision=1))
    assert "cannot be verified" in violation


def test_free_form_constraints_are_carried_not_machine_checked():
    ledger, state = _ledger_and_state(with_dialog=True)
    ledger.add_constraint("never delete the original")
    assert ledger.violations(state) == ()
    assert ledger.constraints == ("never delete the original",)


def test_ledger_round_trips_through_its_artefact(tmp_path):
    ledger = ConstraintLedger()
    ledger.add_constraint("forbid element: Delete confirmation")
    ledger.record_fact("step 0 verified: type the note")
    path = ledger.save(tmp_path / "run" / "ledger.json")
    loaded = ConstraintLedger.load(path)
    assert loaded.constraints == ledger.constraints
    assert loaded.facts == ledger.facts
    assert loaded.to_dict() == ledger.to_dict()


def test_ledger_rejects_an_unknown_schema(tmp_path):
    path = tmp_path / "ledger.json"
    path.write_text('{"schema": "9.9", "constraints": [], "facts": []}', encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported ledger schema"):
        ConstraintLedger.load(path)


def test_ledger_rejects_malformed_entries():
    with pytest.raises(ValueError, match="list of strings"):
        ConstraintLedger.from_dict({"schema": "1.0", "constraints": [1], "facts": []})
