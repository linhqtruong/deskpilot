"""No-progress detector tests: repetition, frozen worlds, re-checks.

The detector's doctrine is under test: stalling is judged from the
observed revisions, never from the executor's claimed diff — an
observation with ``diff_changed=True`` and unmoved revisions is a
stall, because the world, not the report, decides.
"""

import pytest

from deskpilot.progress import (
    NoProgressDetector,
    StepObservation,
    action_key,
    detect_no_progress,
    observations_from_steps,
)
from deskpilot.trace import StepRecord


def _obs(key: str, before: int, after: int, *, diff_changed: bool = False) -> StepObservation:
    return StepObservation(
        key=key, revision_before=before, revision_after=after, diff_changed=diff_changed
    )


def test_action_key_normalises_its_parts():
    assert action_key("AX_Action", " The Save Button ", "Press Save") == action_key(
        "ax_action", "the save button", "press save"
    )


def test_a_moving_world_never_escalates():
    observations = [_obs("a", 1, 2), _obs("a", 2, 3), _obs("a", 3, 4)]
    assert detect_no_progress(observations, window=2) is None


def test_the_same_stalled_action_escalates_at_the_window():
    observations = [_obs("press", 5, 5), _obs("press", 5, 5), _obs("press", 5, 5)]
    assert detect_no_progress(observations, window=3) == 2


def test_stalls_accumulate_per_action_across_other_steps():
    observations = [
        _obs("press", 5, 5),
        _obs("type", 5, 6),  # real progress on a different action
        _obs("press", 6, 6),
        _obs("press", 6, 6),
    ]
    assert detect_no_progress(observations, window=3) == 3


def test_progress_on_an_action_clears_its_stall_count():
    observations = [
        _obs("press", 5, 5),
        _obs("press", 5, 6),  # the press finally lands
        _obs("press", 6, 6),
        _obs("press", 6, 6),
    ]
    assert detect_no_progress(observations, window=3) is None


def test_a_frozen_world_escalates_on_consecutive_stalls():
    observations = [_obs("a", 5, 5), _obs("b", 5, 5), _obs("c", 5, 5)]
    assert detect_no_progress(observations, window=3) == 2


def test_a_claimed_diff_does_not_clear_a_stall():
    observations = [
        _obs("press", 5, 5, diff_changed=True),
        _obs("press", 5, 5, diff_changed=True),
    ]
    assert detect_no_progress(observations, window=2) == 1


def test_window_must_be_positive():
    with pytest.raises(ValueError, match="at least 1"):
        detect_no_progress([], window=0)
    with pytest.raises(ValueError, match="at least 1"):
        NoProgressDetector(window=0)


def test_detector_escalation_is_sticky():
    detector = NoProgressDetector(window=2)
    assert detector.observe(_obs("press", 5, 5)) is False
    assert detector.observe(_obs("press", 5, 5)) is True
    assert detector.escalated
    assert detector.observe(_obs("press", 5, 6)) is True
    assert len(detector.observations) == 3


def test_observations_rebuild_from_trace_steps():
    steps = (
        StepRecord(
            step_index=0,
            ax_revision=10,
            plan_instruction="type the note",
            target_description="the Note body",
            action_kind="type_text",
            action_description="type the note",
            diff_changed=True,
        ),
        StepRecord(
            step_index=1,
            ax_revision=11,
            plan_instruction="press Save",
            target_description="the Save button",
            action_kind="ax_action",
            action_description="press Save",
            diff_changed=True,
        ),
        StepRecord(step_index=2, plan_instruction="final verification (finish gate)"),
    )
    observations = observations_from_steps(steps)
    assert len(observations) == 2  # the actionless gate record contributes none
    assert observations[0].revision_before == 10
    assert observations[0].revision_after == 11
    assert not observations[0].stalled
    # The last action step has no successor capture: judged stalled,
    # the conservative reading of a trace that ends mid-flight.
    assert observations[1].stalled
