"""The Stage 2 demo: perception and guarded execution, end to end.

A scripted run over the deterministic fake backend that exercises
everything Stage 2 built, in the order the real loop will use it:

1. perceive the window (accessibility tree, through the service);
2. set a text value through the tree (the deterministic path);
3. re-perceive, then press a button — bound to the fresh revision;
4. press again after the world changed underneath the plan — the
   stale-state guard refuses, and nothing is dispatched;
5. attempt an irreversible action — the safety gate escalates, the
   scripted approver denies, and the executor never sees the action.

Every step is recorded through the Stage 1 trace recorder, so the
sealed trace replays with the Stage 1 replay tool::

    python -m evals.stage2_demo --out /tmp/stage2-demo
    python -m deskpilot.replay /tmp/stage2-demo/trace.jsonl

The demo is a driver, not a test: it asserts the invariants it
demonstrates and raises if one breaks, so running it is itself a
check. The unit tests live in ``tests/test_stage2_demo.py``.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from deskpilot.executor import DesktopExecutor, GatedExecutor
from deskpilot.perception.ax import AXTreeProvider
from deskpilot.perception.elements import AXSnapshot
from deskpilot.perception.fake import FakeAXBackend, FakeAXNode
from deskpilot.perception.service import PerceptionService
from deskpilot.safety import RuleBasedSafetyGate, ScriptedApprover
from deskpilot.trace import RunFooter, RunHeader, StepRecord, TraceRecorder
from deskpilot.types import (
    Action,
    ActionKind,
    ActionResult,
    CostAccounting,
    GroundedTarget,
    GroundingLayer,
    Outcome,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

NOTE_TEXT = "hello from the stage 2 demo"
"""The text the demo types into the fake note."""


def build_backend() -> tuple[FakeAXBackend, FakeAXNode]:
    """Build the demo's scripted world; returns backend and Save node."""
    text_area = FakeAXNode(role="AXTextArea", title="Note body", value="")
    save = FakeAXNode(
        role="AXButton", title="Save", actions=("AXPress",), frame=(10.0, 40.0, 60.0, 24.0)
    )
    delete = FakeAXNode(
        role="AXButton",
        title="Delete note",
        actions=("AXPress",),
        frame=(80.0, 40.0, 90.0, 24.0),
    )
    window = FakeAXNode(role="AXWindow", title="Demo Notes", children=[text_area, save, delete])
    backend = FakeAXBackend(window, app_name="DemoNotes", window_title="Demo Notes")
    return backend, save


def _target(snapshot: AXSnapshot, *, role: str, title: str) -> GroundedTarget:
    """Resolve a demo target from a snapshot, or raise if it is absent."""
    element = snapshot.find(role=role, title=title)
    if element is None:
        raise RuntimeError(f"demo target {role} {title!r} not in snapshot")
    return GroundedTarget(
        description=f"the {title} {role}",
        layer=GroundingLayer.ACCESSIBILITY,
        ax_path=element.handle,
    )


def _now_iso() -> str:
    """The current UTC time as an ISO-8601 string."""
    return datetime.now(UTC).isoformat()


def run_demo(out_dir: Path) -> tuple[Path, FakeAXBackend]:
    """Run the scripted demo into ``out_dir``; return trace and backend."""
    backend, save_node = build_backend()
    service = PerceptionService((AXTreeProvider(backend),))
    approver = ScriptedApprover([False])
    executor = GatedExecutor(DesktopExecutor(ax_backend=backend), RuleBasedSafetyGate(approver))
    recorder = TraceRecorder(out_dir / "trace.jsonl")
    recorder.start(
        RunHeader(
            task_id="stage2-demo",
            instruction="type a note, save it, survive a stale plan, refuse a delete",
            provider_id="none",
            model_id="scripted",
            host="fake-backend",
            started_at=_now_iso(),
            config={"stage": "2", "backend": "fake"},
        )
    )
    step_index = 0

    def record_perception(snapshot: AXSnapshot, instruction: str) -> None:
        nonlocal step_index
        recorder.append_step(
            StepRecord(
                step_index=step_index,
                state_summary=snapshot.summary(),
                ax_revision=snapshot.revision,
                plan_instruction=instruction,
            )
        )
        step_index += 1

    def record_action(action: Action, result: ActionResult) -> None:
        nonlocal step_index
        recorder.append_step(
            StepRecord(
                step_index=step_index,
                ax_revision=action.based_on_revision,
                plan_instruction=action.description,
                target_description=(
                    action.target.description if action.target is not None else None
                ),
                grounding_layer=(action.target.layer.value if action.target is not None else None),
                action_kind=action.kind.value,
                action_description=action.description,
                diff_changed=result.diff.changed,
                diff_summary=result.diff.summary,
            )
        )
        step_index += 1

    # 1-2. Perceive, then type into the text area through the tree.
    service.capture()
    snapshot = backend.last_snapshot()
    assert snapshot is not None
    record_perception(snapshot, "perceive the Demo Notes window")
    type_action = Action(
        kind=ActionKind.TYPE_TEXT,
        target=_target(snapshot, role="AXTextArea", title="Note body"),
        text=NOTE_TEXT,
        based_on_revision=snapshot.revision,
        description="type the note text into the note body",
    )
    type_result = executor.execute(type_action)
    record_action(type_action, type_result)
    assert type_result.ok, type_result.error

    # 3. Re-perceive (the value set moved the revision), then press Save.
    service.capture()
    snapshot = backend.last_snapshot()
    assert snapshot is not None
    record_perception(snapshot, "re-perceive before pressing Save")
    save_action = Action(
        kind=ActionKind.AX_ACTION,
        target=_target(snapshot, role="AXButton", title="Save"),
        text="AXPress",
        based_on_revision=snapshot.revision,
        description="press Save to keep the note",
    )
    save_result = executor.execute(save_action)
    record_action(save_action, save_result)
    assert save_result.ok, save_result.error

    # 4. The world changes; the old plan's press must be refused as stale.
    save_node.rename("Save draft")
    stale_result = executor.execute(save_action)
    record_action(save_action, stale_result)
    assert not stale_result.ok and stale_result.error is not None
    assert "stale state" in stale_result.error

    # 5. Re-perceive; the delete is irreversible and the approver denies.
    service.capture()
    snapshot = backend.last_snapshot()
    assert snapshot is not None
    record_perception(snapshot, "re-perceive before the delete attempt")
    delete_action = Action(
        kind=ActionKind.AX_ACTION,
        target=_target(snapshot, role="AXButton", title="Delete note"),
        text="AXPress",
        based_on_revision=snapshot.revision,
        description="delete the note permanently",
    )
    delete_result = executor.execute(delete_action)
    record_action(delete_action, delete_result)
    assert delete_result.error == "approval_denied"

    # The invariants the demo exists to show.
    assert backend.value_sets and backend.value_sets[0][1] == NOTE_TEXT
    assert len(backend.performed) == 1, backend.performed
    assert len(approver.requests) == 1

    trace_path = recorder.seal(
        RunFooter(
            outcome=Outcome.SUCCESS,
            steps_taken=recorder.step_count,
            cost=CostAccounting(wall_clock_s=0.0),
            finished_at=_now_iso(),
        )
    )
    return trace_path, backend


def main(argv: Sequence[str] | None = None) -> int:
    """Run the demo and print the replay of its sealed trace."""
    parser = argparse.ArgumentParser(
        prog="stage2-demo",
        description="Run the Stage 2 perception/executor demo over the fake backend.",
    )
    parser.add_argument("--out", type=Path, required=True, help="directory for the trace")
    args = parser.parse_args(argv)
    trace_path, _backend = run_demo(args.out)
    from deskpilot.replay import format_trace
    from deskpilot.trace import load_trace

    print(format_trace(load_trace(trace_path), source=str(trace_path)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
