"""No-progress detection: catching the loop that is going nowhere.

The most common genuine failure in recent computer-use audits is
no-op repetition — the agent performs the same action, the world does
not change, and the agent performs it again until the budget is gone
(BEAT_THEM.md delta 4; README design principle 8). A step budget alone
cannot see it: a hundred distinct useless actions and the same useless
action a hundred times look identical to a counter.

The detector here judges from the *observed state*, never from the
executor's own claim: an observation is stalled when the
accessibility revision after the action equals the revision before
it. An executor can report ``diff.changed`` for a press that changed
nothing; the tree either moved or it did not.

Two patterns escalate, each at the configured ``window``:

- the *same action* (same kind, target and payload) stalls ``window``
  times across the run — repetition interleaved with other steps
  still counts, because flailing between two no-ops is not progress;
- *any* actions stall ``window`` times consecutively — the world is
  frozen under everything the agent tries.

Progress on an action clears that action's stall count. Escalation
is a stop-and-ask, not a retry with more enthusiasm: the loop ends
the run as ``needs_human``. Its primary failure label follows the
earliest-failure rule — ``no_progress`` itself when nothing failed
earlier, otherwise the earlier unresolved failure with
``no_progress`` recorded as a secondary category.

The detector consumes the same observations the trace records, and
:func:`detect_no_progress` re-runs the identical logic over a
recorded step sequence, so a sealed trace can be re-judged offline
with the same rule the live loop was held to.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from deskpilot.trace import StepRecord


def action_key(kind: str | None, target_description: str | None, detail: str | None) -> str:
    """The identity of an action for repetition purposes.

    Two actions are "the same action" when kind, target description
    and action description all match — exactly the fields a trace step
    records, so the live detector and the offline re-check over a
    sealed trace identify actions identically. The parts are
    normalised so trivial rewording by a replanner does not launder a
    repeated no-op into a fresh action.
    """
    return "|".join(
        part.strip().lower() for part in (kind or "", target_description or "", detail or "")
    )


@dataclass(frozen=True, slots=True)
class StepObservation:
    """One executed action, as the progress detector sees it.

    ``revision_before`` / ``revision_after`` are the accessibility
    revisions captured immediately around the action; the executor's
    claimed diff is carried for the record but never decides
    stalling — the revisions do.
    """

    key: str
    revision_before: int
    revision_after: int
    diff_changed: bool = False

    @property
    def stalled(self) -> bool:
        """Whether the observed world did not move across the action."""
        return self.revision_after == self.revision_before


def detect_no_progress(observations: Sequence[StepObservation], *, window: int) -> int | None:
    """The index at which a no-progress pattern reaches ``window``.

    Returns the index of the observation that completes the pattern —
    the same action stalling ``window`` times in total, or any actions
    stalling ``window`` times consecutively — or ``None`` when no
    observation does. ``window`` below 1 is a configuration error.
    """
    if window < 1:
        raise ValueError(f"no-progress window must be at least 1, got {window}")
    stall_counts: dict[str, int] = {}
    consecutive_stalls = 0
    for index, observation in enumerate(observations):
        if observation.stalled:
            stall_counts[observation.key] = stall_counts.get(observation.key, 0) + 1
            consecutive_stalls += 1
            if stall_counts[observation.key] >= window or consecutive_stalls >= window:
                return index
        else:
            stall_counts[observation.key] = 0
            consecutive_stalls = 0
    return None


class NoProgressDetector:
    """The live detector the loop feeds, one observation per action."""

    def __init__(self, *, window: int) -> None:
        """Create a detector with the given escalation ``window``."""
        if window < 1:
            raise ValueError(f"no-progress window must be at least 1, got {window}")
        self._window = window
        self._observations: list[StepObservation] = []
        self._escalated_at: int | None = None

    @property
    def window(self) -> int:
        """How many stalls of a pattern trigger escalation."""
        return self._window

    @property
    def observations(self) -> tuple[StepObservation, ...]:
        """Every observation fed so far, in order."""
        return tuple(self._observations)

    @property
    def escalated(self) -> bool:
        """Whether escalation has triggered."""
        return self._escalated_at is not None

    def observe(self, observation: StepObservation) -> bool:
        """Feed one executed action; return True when escalation is due.

        Once escalation has triggered it stays triggered: the loop is
        expected to stop at the first True, and a detector that quietly
        reset itself would let a stuck run resume.
        """
        self._observations.append(observation)
        if self._escalated_at is None:
            self._escalated_at = detect_no_progress(self._observations, window=self._window)
        return self._escalated_at is not None


def observations_from_steps(steps: Sequence[StepRecord]) -> tuple[StepObservation, ...]:
    """Rebuild detector observations from recorded trace steps.

    A step's ``ax_revision`` is the revision its action was planned
    against; the following step's revision is the world the action
    left behind. The last step has no successor capture, so its
    after-revision is its own — it can only be judged stalled, which
    is the conservative reading of a trace that ends mid-flight.
    Steps without an action contribute no observation.
    """
    action_steps = [step for step in steps if step.action_kind is not None]
    observations: list[StepObservation] = []
    for index, step in enumerate(action_steps):
        before = step.ax_revision if step.ax_revision is not None else 0
        if index + 1 < len(action_steps):
            following = action_steps[index + 1].ax_revision
            after = following if following is not None else before
        else:
            after = before
        observations.append(
            StepObservation(
                key=action_key(step.action_kind, step.target_description, step.action_description),
                revision_before=before,
                revision_after=after,
                diff_changed=step.diff_changed,
            )
        )
    return tuple(observations)
