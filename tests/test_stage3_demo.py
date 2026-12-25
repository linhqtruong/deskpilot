"""Stage 3 demo tests: the loop's two end-to-end scenarios.

The success scenario must close as a verified success with a sealed,
replayable trace; the stuck scenario must end escalated to a human,
in far fewer actions than its budget, with the earliest failure
(verification_failure) primary and the no-progress escalation
recorded as secondary — and must never claim the success the state
does not show.
"""

from pathlib import Path

from deskpilot.replay import format_trace
from deskpilot.trace import load_trace
from deskpilot.types import FailureCategory, Outcome
from evals.stage3_demo import (
    NOTE_TEXT,
    SAVE_HANDLE,
    build_world,
    main,
    run_stuck_scenario,
    run_success_scenario,
)


def test_success_scenario_closes_verified_and_replays(tmp_path: Path):
    trace_path, result, world = run_success_scenario(tmp_path)
    assert result.outcome is Outcome.SUCCESS
    assert result.steps_taken == 2
    assert world.value_sets[0][1] == NOTE_TEXT
    assert len(world.performed) == 1
    trace = load_trace(trace_path)
    assert trace.sealed
    assert trace.header.task_id == "stage3-success"
    assert trace.footer is not None
    assert trace.footer.outcome is Outcome.SUCCESS
    # Every recorded verdict passed, including the finish gate's.
    assert all(step.verdict_passed for step in trace.steps if step.verdict_passed is not None)
    assert (tmp_path / "ledger.json").is_file()
    rendered = format_trace(trace, source=str(trace_path))
    assert "Integrity: OK" in rendered


def test_stuck_scenario_escalates_and_never_claims_success(tmp_path: Path):
    trace_path, result, world = run_stuck_scenario(tmp_path)
    assert result.outcome is Outcome.NEEDS_HUMAN
    assert result.failure is not None
    assert result.failure.category is FailureCategory.VERIFICATION_FAILURE
    assert result.failure.secondary_categories == (FailureCategory.NO_PROGRESS,)
    # Five actions: type, press, press, replan, type, press — the
    # detector fired on the last press, nowhere near the 50 budget.
    assert result.steps_taken == 5
    # The note text was typed; the note was never saved.
    assert world.value_sets[0][1] == NOTE_TEXT
    trace = load_trace(trace_path)
    assert trace.sealed
    assert trace.footer is not None
    assert trace.footer.outcome is Outcome.NEEDS_HUMAN
    assert trace.footer.failure is not None
    assert trace.footer.failure.category is FailureCategory.VERIFICATION_FAILURE
    assert trace.footer.failure.secondary_categories == (FailureCategory.NO_PROGRESS,)
    rendered = format_trace(trace, source=str(trace_path))
    assert "Integrity: OK" in rendered


def test_demo_main_runs_both_scenarios(tmp_path: Path):
    assert main(["--out", str(tmp_path)]) == 0
    assert (tmp_path / "success" / "trace.jsonl").is_file()
    assert (tmp_path / "stuck" / "trace.jsonl").is_file()


def test_working_world_records_the_saved_document_on_save():
    world = build_world(broken_save=False)
    assert world.saved_values() is None
    world.capture_snapshot()
    world.set_value("w/0", NOTE_TEXT)
    world.perform_action(SAVE_HANDLE, "AXPress")
    saved = world.saved_values()
    assert saved is not None
    assert saved["w/0"] == NOTE_TEXT


def test_broken_world_records_no_saved_document():
    # The press is performed and recorded; nothing is persisted.
    # The typed text lives in the editor only — the distinction
    # saved-value criteria exist to judge.
    world = build_world(broken_save=True)
    world.capture_snapshot()
    world.set_value("w/0", NOTE_TEXT)
    world.perform_action(SAVE_HANDLE, "AXPress")
    assert len(world.performed) == 1
    assert world.saved_values() is None
