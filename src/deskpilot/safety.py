"""The safety gate interface: risk classification and approvals.

Every action passes the gate before the executor sees it. Routine
actions flow; irreversible or external-facing actions stop for an
approval bound to the exact call — task, action, target and the
observed-state hash it was approved against — so any state change
invalidates the approval (BEAT_THEM.md delta 5). Per-click approval for
*everything* is explicitly not the design: it trains rubber-stamping,
the failure mode the oversight literature measures.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from deskpilot.types import Action, ApprovalDecision, RiskLevel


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
