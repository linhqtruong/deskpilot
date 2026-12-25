"""The in-loop verifier interface: judging steps against state.

The verifier is independent of the components that acted: the model
that performed a step never grades it (README design principle 6).
Its verdicts are advisory to the loop — the *binding* judgement of a
run comes from the eval harness's state-based checkers
(:mod:`evals.checkers`), which is what makes completion
evidence-gated rather than self-asserted.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from deskpilot.types import StateView, Verdict

if TYPE_CHECKING:
    from collections.abc import Sequence


@runtime_checkable
class Verifier(Protocol):
    """Judges whether stated criteria hold in a captured state."""

    def verify(self, criteria: Sequence[str], state: StateView) -> Verdict:
        """Check each of ``criteria`` against the machine ``state``.

        A verdict must cite its evidence. A verdict that cannot be
        grounded in the state is a failed verdict, not a passed one.
        """
        ...
