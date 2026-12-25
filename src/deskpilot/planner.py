"""The planner interface: task decomposition with explicit criteria.

The planner decides *what to do*; it never decides *where exactly to
click* — that is the grounder's job. The split is deliberate (README
design principle 4): conflating the two was a defining weakness of the
first generation of computer-use agents.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from deskpilot.types import Plan, StateView, Task


@runtime_checkable
class Planner(Protocol):
    """Decomposes tasks into steps, each with success criteria."""

    def decompose(self, task: Task, state: StateView) -> Plan:
        """Break ``task`` into an ordered plan judged against ``state``.

        Every step in the returned plan carries the success criteria
        the verifier will later check, so "done" is defined before the
        first action is taken — never negotiated afterwards.
        """
        ...
