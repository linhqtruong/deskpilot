"""The safety gate: risk classification and approvals.

Every action passes the gate before the executor sees it. Routine
actions flow; irreversible or external-facing actions stop for an
approval bound to the exact call — task, action, target and the
observed-state hash it was approved against — so any state change
invalidates the approval (BEAT_THEM.md delta 5). Per-click approval for
*everything* is explicitly not the design: it trains rubber-stamping,
the failure mode the oversight literature measures.

This module holds the interface (Stage 0) and the first real gate
(Stage 2): a deterministic, rule-based classifier plus an
:class:`Approver` seam. The approver is where a human (through the
UI), a scripted test, or an eval fixture makes the decision; the gate
itself never guesses at consent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from deskpilot.types import Action, ActionKind, ApprovalDecision, RiskLevel

if TYPE_CHECKING:
    from collections.abc import Sequence


@runtime_checkable
class SafetyGate(Protocol):
    """Classifies action risk and issues approval decisions."""

    def classify(self, action: Action) -> RiskLevel:
        """Classify the risk of performing ``action`` as proposed."""
        ...

    def request_approval(self, action: Action, *, reason: str) -> ApprovalDecision:
        """Request a decision for ``action``, presenting ``reason``.

        The request shows the human what will happen, why, and what it
        will change. The returned decision is valid only for the exact
        action and state it was issued against.
        """
        ...


@runtime_checkable
class Approver(Protocol):
    """Decides approval requests the gate escalates.

    Implementations: a human through the product UI (a later stage),
    and :class:`ScriptedApprover` for tests and eval fixtures. An
    approver is a *decision source*, not a rubber stamp: the gate
    records who decided, and the executor refuses to dispatch a denied
    action.
    """

    def decide(self, action: Action, *, reason: str) -> ApprovalDecision:
        """Decide whether ``action`` may proceed, given ``reason``."""
        ...


class ScriptedApprover:
    """An approver driven by a fixed script, for tests and fixtures.

    Construct with a single bool to approve (or deny) everything, or
    with a sequence of bools consumed one per request; an exhausted
    script denies — running out of script is never consent. Every
    request is recorded in :attr:`requests`.
    """

    def __init__(self, decisions: bool | Sequence[bool] = False) -> None:
        """Script the approver; the default denies everything."""
        self._constant: bool | None = decisions if isinstance(decisions, bool) else None
        self._queue: list[bool] = [] if isinstance(decisions, bool) else list(decisions)
        self.requests: list[tuple[Action, str]] = []

    def decide(self, action: Action, *, reason: str) -> ApprovalDecision:
        """Decide from the script, recording the request."""
        self.requests.append((action, reason))
        if self._constant is not None:
            approved = self._constant
            why = "scripted constant decision"
        elif self._queue:
            approved = self._queue.pop(0)
            why = "scripted decision"
        else:
            approved = False
            why = "script exhausted; denying by default"
        return ApprovalDecision(approved=approved, decided_by="scripted-approver", reason=why)


_IRREVERSIBLE_WORDS = (
    "delete",
    "remove",
    "erase",
    "discard",
    "send",
    "pay",
    "purchase",
    "buy",
    "submit",
    "publish",
    "post",
    "overwrite",
    "empty trash",
    "format",
)
"""Words that mark an action as irreversible in its description.

The list is deliberately plain and inspectable: classification is a
policy surface, and a policy nobody can read is a policy nobody can
audit. Stage 3's planner-facing policy file refines it per task type.
"""


class RuleBasedSafetyGate:
    """A deterministic gate: classify by rule, escalate to an approver."""

    def __init__(self, approver: Approver) -> None:
        """Bind the gate to the approver that decides escalations."""
        self._approver = approver

    def classify(self, action: Action) -> RiskLevel:
        """Classify ``action`` by its kind and described effect.

        Shell and AppleScript actions are sensitive by construction —
        they are arbitrary code, whatever the description claims. Any
        action whose description (or target's) carries an irreversible
        verb from the policy list is irreversible. Everything else is
        routine.
        """
        text = " ".join(
            part
            for part in (
                action.description,
                action.text or "",
                action.target.description if action.target is not None else "",
            )
            if part
        ).lower()
        if any(word in text for word in _IRREVERSIBLE_WORDS):
            return RiskLevel.IRREVERSIBLE
        if action.kind in (ActionKind.SHELL, ActionKind.APPLESCRIPT):
            return RiskLevel.SENSITIVE
        return RiskLevel.ROUTINE

    def request_approval(self, action: Action, *, reason: str) -> ApprovalDecision:
        """Ask the bound approver to decide on ``action``."""
        return self._approver.decide(action, reason=reason)
