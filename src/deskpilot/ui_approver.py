"""The UI approver: needs-attention cards behind the Approver seam.

DESIGN §13.3 names this change: ``safety.Approver`` is a protocol
with a scripted implementation; the approval card is a second
implementation behind the same protocol, and no orchestrator change
is needed — that seam was built for this. UI phase U3 is that
implementation.

The contract, from DESIGN §7 and README principle 9:

- **Per call.** Every gated action gets its own card and its own
  decision. There is no "always allow", no session-wide grant, no
  remembered answer in v1 — per-click approval for everything
  trains rubber-stamping, and a permanent grant would train it
  faster. This class deliberately has no method that could grant
  one; the acceptance tests assert the approver is consulted again
  for the next gated action.
- **Exact.** The card shows the exact action, its resolved target,
  the gate's reason verbatim, and the criteria at stake — the plan
  step's success criteria, supplied by the run controller, which
  knows which step is executing. What will change if approved is
  stated in one sentence.
- **Deny is the default.** Deny is the card's initial keyboard
  focus in the window, and an unanswered card resolves
  deny-by-default at the approval window — never approval by
  silence. A denial is a normal outcome: the gate records it, the
  loop labels the run ``human_denied``, and the terminal view says
  the user declined.

Threading: ``decide`` is called from the run's worker thread (inside
the gated executor) and blocks until the UI answers or the window
elapses; the window answers through :meth:`UIApprover.answer` from
its own thread. The approver holds at most one pending card — the
loop executes one action at a time.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from deskpilot.types import Action, ApprovalDecision

DEFAULT_TIMEOUT_S = 60.0
"""The approval window: an unanswered card denies by default (§7).

Sixty seconds is the window's v1 value — long enough to read a
card and decide, short enough that an unattended run stops asking
and records the denial instead of hanging. It is a named constant,
not a behaviour buried in a wait call, so the surface and the
tests name the same number.
"""

_GATE_REASON_SUFFIX = " action requires approval before dispatch"
"""The gated executor's approval-reason shape (executor.py)."""


@dataclass(frozen=True, slots=True)
class ApprovalCard:
    """One approval request, rendered exactly (DESIGN §7).

    ``reason`` is the safety gate's own string, verbatim;
    ``risk_label`` is its first word-group (the risk class the gate
    named). ``criteria`` are the criteria at stake — the executing
    step's success criteria, which this action's verdict will be
    judged against.
    """

    sequence: int
    action_kind: str
    action_description: str
    target_description: str | None
    reason: str
    risk_label: str
    step_instruction: str | None
    criteria: tuple[str, ...]
    consequence: str


class UIApprover:
    """An :class:`~deskpilot.safety.Approver` the user answers.

    See the module docstring for the contract. ``timeout_s=None``
    waits indefinitely (tests that always answer use it); the
    window's default is :data:`DEFAULT_TIMEOUT_S`.
    """

    def __init__(self, *, timeout_s: float | None = DEFAULT_TIMEOUT_S) -> None:
        """Create an approver with no pending card and no history."""
        self._timeout_s = timeout_s
        self._lock = threading.Lock()
        self._answered = threading.Event()
        self._pending: ApprovalCard | None = None
        self._answer: bool | None = None
        self._sequence = 0
        self._context_step: str | None = None
        self._context_criteria: tuple[str, ...] = ()
        self.cards: list[ApprovalCard] = []
        self.decisions: list[ApprovalDecision] = []

    # -- context (supplied by the run controller) ---------------------------

    def set_context(self, step_instruction: str | None, criteria: tuple[str, ...]) -> None:
        """Name the executing step and its criteria for the next card."""
        with self._lock:
            self._context_step = step_instruction
            self._context_criteria = criteria

    def clear_context(self) -> None:
        """Drop the executing step's context (the action finished)."""
        self.set_context(None, ())

    # -- the window's side ----------------------------------------------------

    @property
    def pending(self) -> ApprovalCard | None:
        """The card currently awaiting an answer, if any."""
        with self._lock:
            return self._pending

    def answer(self, approved: bool) -> bool:
        """Answer the pending card; False when no card is pending."""
        with self._lock:
            if self._pending is None:
                return False
            self._answer = approved
        self._answered.set()
        return True

    # -- the Approver protocol --------------------------------------------------

    def decide(self, action: Action, *, reason: str) -> ApprovalDecision:
        """Present ``action`` on a card and wait for the decision."""
        with self._lock:
            self._sequence += 1
            target = action.target.description if action.target is not None else None
            description = action.description or action.kind.value
            consequence = f"DeskPilot will perform this action once: {description}"
            if target is not None:
                consequence += f" (target: {target})"
            consequence += ". This approval covers this single call only."
            card = ApprovalCard(
                sequence=self._sequence,
                action_kind=action.kind.value,
                action_description=description,
                target_description=target,
                reason=reason,
                risk_label=(
                    reason.removesuffix(_GATE_REASON_SUFFIX)
                    if reason.endswith(_GATE_REASON_SUFFIX)
                    else reason
                ),
                step_instruction=self._context_step,
                criteria=self._context_criteria,
                consequence=consequence,
            )
            self.cards.append(card)
            self._pending = card
            self._answer = None
            self._answered.clear()
        answered = self._answered.wait(self._timeout_s)
        with self._lock:
            self._pending = None
            if answered and self._answer is not None:
                approved = self._answer
                decision = ApprovalDecision(
                    approved=approved,
                    decided_by="user (UI approval card)",
                    reason=(
                        "approved once from the approval card"
                        if approved
                        else "denied from the approval card"
                    ),
                )
            else:
                decision = ApprovalDecision(
                    approved=False,
                    decided_by="ui-approver (unanswered)",
                    reason=(
                        "no answer within the approval window "
                        f"({self._timeout_s:g}s); denied by default"
                        if self._timeout_s is not None
                        else "card withdrawn without an answer; denied by default"
                    ),
                )
            self.decisions.append(decision)
            return decision


__all__ = ["DEFAULT_TIMEOUT_S", "ApprovalCard", "UIApprover"]
