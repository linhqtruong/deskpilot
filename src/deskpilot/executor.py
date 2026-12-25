"""The action executor interface: performing actions on the machine.

The executor is the only component allowed to change the machine. It
prefers deterministic paths — accessibility actions and sandboxed
shell — over synthetic input (README design principle 5), and it
reports an observed state diff for every action so the loop never has
to take its own word for what happened.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from deskpilot.types import Action, ActionResult


@runtime_checkable
class ActionExecutor(Protocol):
    """Performs actions and reports their observed effects."""

    def execute(self, action: Action) -> ActionResult:
        """Perform ``action`` and report the observed state diff.

        Actions bound to a perception revision
        (:attr:`Action.based_on_revision`) are refused, not executed,
        when the live revision has moved on.
        """
        ...
