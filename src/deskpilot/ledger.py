"""The constraint ledger: a task's constraints and established facts.

Agents lose runs by forgetting constraints mid-task — the failure
OSWorld 2.0's analysis names explicitly. The ledger takes constraints
out of the model's context window and makes them a durable artefact
the planner and verifier re-read every step (BEAT_THEM.md delta 3).

Stage 0 provides the in-memory core. The versioned on-disk artefact,
with per-step diff-checked restatement, arrives with the agent loop in
Stage 3.
"""

from __future__ import annotations

from deskpilot.types import StateView


class ConstraintLedger:
    """An append-only record of constraints and facts for one task."""

    def __init__(self) -> None:
        """Create an empty ledger."""
        self._constraints: list[str] = []
        self._facts: list[str] = []

    def add_constraint(self, constraint: str) -> None:
        """Record a constraint the run must respect from now on."""
        self._constraints.append(constraint)

    def record_fact(self, fact: str) -> None:
        """Record a fact established during the run, with its provenance."""
        self._facts.append(fact)

    @property
    def constraints(self) -> tuple[str, ...]:
        """Every constraint recorded so far, in the order recorded."""
        return tuple(self._constraints)

    @property
    def facts(self) -> tuple[str, ...]:
        """Every fact recorded so far, in the order recorded."""
        return tuple(self._facts)

    def violations(self, state: StateView) -> tuple[str, ...]:
        """List the constraints that ``state`` currently violates.

        Violation checking needs the perception semantics of Stage 2;
        the interface is fixed now so the loop is written against it.
        """
        raise NotImplementedError(
            "ConstraintLedger.violations is implemented with perception in Stage 2"
        )
