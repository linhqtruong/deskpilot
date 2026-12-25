"""The orchestrator: DeskPilot's thin perceive-plan-act-verify loop.

The orchestrator owns the loop and nothing else. It holds no planning,
grounding or verification logic of its own — each concern belongs to a
component behind an interface, injected at construction, so every
component can be tested and replaced in isolation. Component hierarchy
above the loop is deliberately absent: the strongest open design
removed it and gained measurably (README, Architecture).

The loop itself is implemented in Stage 3, once perception and the
executor exist. This module fixes the wiring and the contract now.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from deskpilot.types import Budget, RunResult, Task

if TYPE_CHECKING:
    from deskpilot.executor import ActionExecutor
    from deskpilot.grounder import Grounder
    from deskpilot.ledger import ConstraintLedger
    from deskpilot.perception.service import PerceptionService
    from deskpilot.planner import Planner
    from deskpilot.safety import SafetyGate
    from deskpilot.trace import TraceRecorder
    from deskpilot.verifier import Verifier


class Orchestrator:
    """Runs tasks by driving the injected components in a fixed loop."""

    def __init__(
        self,
        *,
        planner: Planner,
        perception: PerceptionService,
        grounder: Grounder,
        safety_gate: SafetyGate,
        executor: ActionExecutor,
        verifier: Verifier,
        ledger: ConstraintLedger,
        recorder: TraceRecorder | None = None,
        budget: Budget | None = None,
    ) -> None:
        """Wire the loop from its components.

        Args:
            planner: Decomposes tasks into criteria-bearing steps.
            perception: Captures state views for planning and checking.
            grounder: Resolves step targets to actionable locations.
            safety_gate: Classifies risk and issues approvals.
            executor: Performs actions and reports observed diffs.
            verifier: Judges step criteria against captured state.
            ledger: The run's constraint ledger.
            recorder: Trace recorder; when omitted, runs are untraced
                (the eval harness always supplies one).
            budget: Runaway protection; defaults to :class:`Budget`.
        """
        self._planner = planner
        self._perception = perception
        self._grounder = grounder
        self._safety_gate = safety_gate
        self._executor = executor
        self._verifier = verifier
        self._ledger = ledger
        self._recorder = recorder
        self._budget = budget if budget is not None else Budget()

    @property
    def budget(self) -> Budget:
        """The budget every run of this orchestrator is held to."""
        return self._budget

    def run(self, task: Task) -> RunResult:
        """Run ``task`` to a verified outcome and report the result.

        The loop: perceive, plan, then per step — ground, gate,
        execute, observe, verify — closing only when the final
        whole-task verification passes. Implemented in Stage 3.
        """
        raise NotImplementedError("Orchestrator.run is implemented in Stage 3 (agent loop)")
