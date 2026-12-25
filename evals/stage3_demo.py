"""The Stage 3 demo: the agent loop, end to end, on the simulator.

Two scenarios drive the *full* loop — planner, ledger, layered
grounder, gated executor, state verifier, no-progress detector,
finish gate — over the deterministic fake desktop. No model runs:
the planner is scripted and the world is the Stage 2 fake backend
with one reactive rule.

1. **Success.** A note-taking task: type into the note body, press
   Save, and the world marks the note saved. Every step's criteria
   are checked against the observed state, the finish gate re-checks
   them all, and the run closes as a verified success.
2. **Stuck.** The same task against a world whose Save button is
   broken: the press is performed, nothing changes, the agent retries
   and replans — and the no-progress detector escalates to a human
   instead of looping until the budget is gone. The run never claims
   success, because the state never shows the note saved: the
   false-success shape, caught by construction.

Both traces are sealed and replay with the Stage 1 replay tool::

    python -m evals.stage3_demo --out /tmp/stage3-demo
    python -m deskpilot.replay /tmp/stage3-demo/success/trace.jsonl

The demo is a driver, not a test: it asserts the invariants it
demonstrates and raises if one breaks. The unit tests live in
``tests/test_stage3_demo.py``.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from deskpilot.executor import DesktopExecutor, GatedExecutor
from deskpilot.grounder import AXGrounder, LayeredGrounder
from deskpilot.ledger import ConstraintLedger
from deskpilot.orchestrator import Orchestrator
from deskpilot.perception.ax import AXTreeProvider
from deskpilot.perception.fake import FakeAXBackend, FakeAXNode
from deskpilot.perception.service import PerceptionService
from deskpilot.planner import ScriptedPlanner
from deskpilot.safety import RuleBasedSafetyGate, ScriptedApprover
from deskpilot.trace import TraceRecorder
from deskpilot.types import (
    ActionKind,
    Budget,
    FailureCategory,
    Outcome,
    Plan,
    PlanStep,
    RunResult,
    Task,
)
from deskpilot.verifier import StateVerifier

if TYPE_CHECKING:
    from collections.abc import Sequence

NOTE_TEXT = "hello from stage 3"
"""The text both scenarios type into the fake note."""

SAVE_HANDLE = "w/1"
"""The Save button's handle in the scripted window (child 1 of the root)."""


class NotesWorld(FakeAXBackend):
    """A fake notes window whose Save button works — or does not.

    Pressing Save sets the status element's value to ``"Saved"``
    and records the saved document — every element's value as the
    save persisted it, the durable state a saved-value criterion
    reads — unless the world was built broken, in which case the
    press is recorded and the world pointedly does not change: no
    status flip, no saved document. The stuck scenario's whole
    point, and the false-success scenarios': in the broken world
    the note's text sits in the editor, live as can be, and was
    never saved.
    """

    def __init__(self, root: FakeAXNode, *, status: FakeAXNode, broken_save: bool) -> None:
        """Serve ``root``; ``status`` is the node Save updates."""
        super().__init__(root, app_name="DemoNotes", window_title="Demo Notes")
        self._status = status
        self._broken_save = broken_save
        self._saved_values: dict[str, str | None] | None = None

    def perform_action(self, handle: str, action_name: str) -> None:
        """Record the action; a working Save marks and persists the note."""
        super().perform_action(handle, action_name)
        if handle == SAVE_HANDLE and not self._broken_save:
            self._status.assign_value("Saved")
            snapshot = self._snapshot_now()
            self._saved_values = {element.handle: element.value for element in snapshot.elements}

    def saved_values(self) -> dict[str, str | None] | None:
        """The saved document's values by handle, once a save persisted them."""
        if self._saved_values is None:
            return None
        return dict(self._saved_values)


def build_world(*, broken_save: bool) -> NotesWorld:
    """Build the demo's scripted notes window."""
    text_area = FakeAXNode(role="AXTextArea", title="Note body", value="")
    save = FakeAXNode(
        role="AXButton", title="Save", actions=("AXPress",), frame=(10.0, 40.0, 60.0, 24.0)
    )
    status = FakeAXNode(role="AXStaticText", title="Status", value="Not saved")
    window = FakeAXNode(role="AXWindow", title="Demo Notes", children=[text_area, save, status])
    return NotesWorld(window, status=status, broken_save=broken_save)


def note_plan() -> Plan:
    """The two-step plan both scenarios run."""
    return Plan(
        steps=(
            PlanStep(
                index=0,
                instruction="type the note text into the note body",
                success_criteria=(f"value of Note body is {NOTE_TEXT}",),
                target="the Note body text area",
                action=ActionKind.TYPE_TEXT,
                text=NOTE_TEXT,
            ),
            PlanStep(
                index=1,
                instruction="press Save to keep the note",
                success_criteria=("value of Status is Saved",),
                target="the Save button",
                action=ActionKind.AX_ACTION,
                text="AXPress",
            ),
        ),
        rationale="write the note, then save it, checking the state after each step",
    )


def build_loop(world: NotesWorld, out_dir: Path, *, budget: Budget | None = None) -> Orchestrator:
    """Wire the full Stage 3 loop over ``world``, tracing into ``out_dir``."""
    service = PerceptionService((AXTreeProvider(world),))
    gate = RuleBasedSafetyGate(ScriptedApprover(True))
    executor = GatedExecutor(DesktopExecutor(ax_backend=world), gate)
    ledger = ConstraintLedger(snapshot_source=world.last_snapshot)
    return Orchestrator(
        planner=ScriptedPlanner(note_plan()),
        perception=service,
        grounder=LayeredGrounder(AXGrounder(world)),
        safety_gate=gate,
        executor=executor,
        verifier=StateVerifier(world),
        ledger=ledger,
        recorder=TraceRecorder(out_dir / "trace.jsonl"),
        budget=budget,
        provider_id="scripted",
        model_id="scripted",
        host="fake-backend",
    )


def _task(task_id: str) -> Task:
    """The task both scenarios receive."""
    return Task(
        task_id=task_id,
        instruction="write the note text and save the note",
        constraints=("forbid element: Delete confirmation",),
    )


def run_success_scenario(out_dir: Path) -> tuple[Path, RunResult, NotesWorld]:
    """Run the note task against a working world; return trace, result, world."""
    world = build_world(broken_save=False)
    orchestrator = build_loop(world, out_dir)
    result = orchestrator.run(_task("stage3-success"))
    assert result.outcome is Outcome.SUCCESS, result
    assert result.trace_path is not None
    return Path(result.trace_path), result, world


def run_stuck_scenario(out_dir: Path) -> tuple[Path, RunResult, NotesWorld]:
    """Run the note task against a broken Save; the detector must escalate."""
    world = build_world(broken_save=True)
    orchestrator = build_loop(world, out_dir, budget=Budget(max_steps=50, no_progress_window=4))
    result = orchestrator.run(_task("stage3-stuck"))
    assert result.outcome is Outcome.NEEDS_HUMAN, result
    assert result.failure is not None
    # Earliest-failure rule (Stage 3 intervention): the Save press
    # executed and its step verdict failed before the detector
    # escalated, so verification_failure is primary and no_progress
    # is the recorded secondary fact.
    assert result.failure.category is FailureCategory.VERIFICATION_FAILURE
    assert result.failure.secondary_categories == (FailureCategory.NO_PROGRESS,)
    assert result.trace_path is not None
    return Path(result.trace_path), result, world


def main(argv: Sequence[str] | None = None) -> int:
    """Run both scenarios and print their replays and verdicts."""
    parser = argparse.ArgumentParser(
        prog="stage3-demo",
        description="Run the Stage 3 agent-loop scenarios over the fake desktop.",
    )
    parser.add_argument("--out", type=Path, required=True, help="directory for the traces")
    args = parser.parse_args(argv)
    from deskpilot.replay import format_trace
    from deskpilot.trace import load_trace

    success_trace, success, _world = run_success_scenario(args.out / "success")
    print(format_trace(load_trace(success_trace), source=str(success_trace)))
    print(f"scenario outcome: {success.outcome.value} in {success.steps_taken} actions")
    print()
    stuck_trace, stuck, _world = run_stuck_scenario(args.out / "stuck")
    print(format_trace(load_trace(stuck_trace), source=str(stuck_trace)))
    print(
        f"scenario outcome: {stuck.outcome.value} in {stuck.steps_taken} actions "
        f"(budget was 50; the detector stopped the loop)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
