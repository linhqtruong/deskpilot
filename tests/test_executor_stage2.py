"""Stage 2 executor tests: the stale-state guard, the gate, recording.

The guard tests are the stage's proof bar: each one arranges for the
world to move between capture and action, and proves the executor
refused *and dispatched nothing*. The gate tests prove a denial never
reaches the inner executor.
"""

from pathlib import Path

from deskpilot.executor import DesktopExecutor, GatedExecutor, RecordingExecutor
from deskpilot.perception.elements import AXSnapshot
from deskpilot.perception.fake import FakeAXBackend, FakeAXNode
from deskpilot.safety import RuleBasedSafetyGate, ScriptedApprover
from deskpilot.trace import TraceRecorder, load_trace
from deskpilot.types import (
    Action,
    ActionKind,
    ActionResult,
    CostAccounting,
    GroundedTarget,
    GroundingLayer,
    RiskLevel,
    StateDiff,
)

TEXT_HANDLE = "w/0"
SAVE_HANDLE = "w/1"
DELETE_HANDLE = "w/2"


def build_world() -> tuple[FakeAXBackend, FakeAXNode, FakeAXNode]:
    text_area = FakeAXNode(role="AXTextArea", title="Body", value="")
    save = FakeAXNode(
        role="AXButton", title="Save", actions=("AXPress",), frame=(10.0, 10.0, 50.0, 20.0)
    )
    delete = FakeAXNode(role="AXButton", title="Delete file", actions=("AXPress",))
    window = FakeAXNode(role="AXWindow", title="Demo", children=[text_area, save, delete])
    return FakeAXBackend(window), save, delete


def target(snapshot: AXSnapshot, handle: str, description: str = "target") -> GroundedTarget:
    element = snapshot.element(handle)
    assert element is not None
    return GroundedTarget(
        description=description,
        layer=GroundingLayer.ACCESSIBILITY,
        ax_path=handle,
    )


class RecordingRawInput:
    def __init__(self):
        self.calls: list[tuple] = []

    def move_to(self, x, y):
        self.calls.append(("move_to", x, y))

    def click(self, x, y):
        self.calls.append(("click", x, y))

    def drag(self, x1, y1, x2, y2):
        self.calls.append(("drag", x1, y1, x2, y2))

    def scroll(self, x, y, delta_y):
        self.calls.append(("scroll", x, y, delta_y))

    def type_text(self, text):
        self.calls.append(("type_text", text))

    def key_press(self, keys):
        self.calls.append(("key_press", keys))


def press_action(snapshot: AXSnapshot, handle: str = SAVE_HANDLE, **overrides) -> Action:
    fields = {
        "kind": ActionKind.AX_ACTION,
        "target": target(snapshot, handle),
        "text": "AXPress",
        "based_on_revision": snapshot.revision,
        "description": "press the button",
    }
    fields.update(overrides)
    return Action(**fields)


def test_executable_action_kinds_follow_the_configured_backends():
    backend, _save, _delete = build_world()
    assert DesktopExecutor(ax_backend=backend).executable_action_kinds() == (
        ActionKind.AX_ACTION,
        ActionKind.TYPE_TEXT,
        ActionKind.WAIT,
    )
    raw = RecordingRawInput()
    assert DesktopExecutor(raw_input=raw).executable_action_kinds() == (
        ActionKind.CLICK,
        ActionKind.TYPE_TEXT,
        ActionKind.KEY_PRESS,
        ActionKind.SCROLL,
        ActionKind.WAIT,
    )
    both = DesktopExecutor(ax_backend=backend, raw_input=raw).executable_action_kinds()
    assert ActionKind.AX_ACTION in both and ActionKind.KEY_PRESS in both
    assert ActionKind.SHELL not in both and ActionKind.APPLESCRIPT not in both
    gated = GatedExecutor(
        DesktopExecutor(ax_backend=backend), RuleBasedSafetyGate(ScriptedApprover(True))
    )
    assert gated.executable_action_kinds() == (
        ActionKind.AX_ACTION,
        ActionKind.TYPE_TEXT,
        ActionKind.WAIT,
    )


def test_ax_press_dispatches_after_the_guard_passes():
    backend, _save, _delete = build_world()
    snapshot = backend.capture_snapshot()
    result = DesktopExecutor(ax_backend=backend).execute(press_action(snapshot))
    assert result.ok
    assert backend.performed == [(SAVE_HANDLE, "AXPress")]
    assert result.diff.changed
    assert result.diff.details["handle"] == SAVE_HANDLE


def test_stale_guard_refuses_a_renamed_element_and_dispatches_nothing():
    backend, save, _delete = build_world()
    snapshot = backend.capture_snapshot()
    action = press_action(snapshot)
    save.rename("Save draft")
    result = DesktopExecutor(ax_backend=backend).execute(action)
    assert not result.ok
    assert result.error is not None and "stale state" in result.error
    assert backend.performed == []


def test_stale_guard_refuses_a_vanished_element():
    text_area = FakeAXNode(role="AXTextArea", title="Body", value="")
    save = FakeAXNode(role="AXButton", title="Save", actions=("AXPress",))
    delete = FakeAXNode(role="AXButton", title="Delete file", actions=("AXPress",))
    window = FakeAXNode(role="AXWindow", title="Demo", children=[text_area, save, delete])
    backend = FakeAXBackend(window)
    snapshot = backend.capture_snapshot()
    action = press_action(snapshot, handle=DELETE_HANDLE)
    del window.children_list[2]
    result = DesktopExecutor(ax_backend=backend).execute(action)
    assert not result.ok
    assert result.error is not None and "stale state" in result.error
    assert backend.performed == []


def test_stale_guard_refuses_a_moved_revision():
    backend, _save, _delete = build_world()
    snapshot = backend.capture_snapshot()
    action = press_action(snapshot, based_on_revision=snapshot.revision + 999)
    result = DesktopExecutor(ax_backend=backend).execute(action)
    assert not result.ok
    assert result.error is not None and "stale state" in result.error
    assert backend.performed == []


def test_set_value_through_the_tree_reports_the_observed_diff():
    backend, _save, _delete = build_world()
    snapshot = backend.capture_snapshot()
    action = Action(
        kind=ActionKind.TYPE_TEXT,
        target=target(snapshot, TEXT_HANDLE),
        text="hello",
        based_on_revision=snapshot.revision,
        description="type into the body",
    )
    result = DesktopExecutor(ax_backend=backend).execute(action)
    assert result.ok
    assert backend.value_sets == [(TEXT_HANDLE, "hello")]
    assert result.diff.details["value_before"] == ""
    assert result.diff.details["value_after"] == "hello"
    assert result.diff.changed


def test_type_text_without_a_target_uses_raw_input():
    raw = RecordingRawInput()
    action = Action(kind=ActionKind.TYPE_TEXT, text="abc", description="type")
    result = DesktopExecutor(raw_input=raw).execute(action)
    assert result.ok
    assert raw.calls == [("type_text", "abc")]


def test_click_with_coordinates_uses_raw_input():
    raw = RecordingRawInput()
    action = Action(
        kind=ActionKind.CLICK,
        target=GroundedTarget(description="a point", layer=GroundingLayer.VISION, x=5, y=6),
        description="click a point",
    )
    result = DesktopExecutor(raw_input=raw).execute(action)
    assert result.ok
    assert raw.calls == [("click", 5, 6)]


def test_click_with_only_an_ax_target_falls_back_to_axpress():
    backend, _save, _delete = build_world()
    snapshot = backend.capture_snapshot()
    action = Action(
        kind=ActionKind.CLICK,
        target=target(snapshot, SAVE_HANDLE),
        based_on_revision=snapshot.revision,
        description="click Save",
    )
    result = DesktopExecutor(ax_backend=backend).execute(action)
    assert result.ok
    assert backend.performed == [(SAVE_HANDLE, "AXPress")]


def test_key_press_and_scroll_use_raw_input():
    raw = RecordingRawInput()
    executor = DesktopExecutor(raw_input=raw)
    save = executor.execute(Action(kind=ActionKind.KEY_PRESS, text="cmd+s", description="save"))
    scroll = executor.execute(
        Action(
            kind=ActionKind.SCROLL,
            target=GroundedTarget(description="list", layer=GroundingLayer.VISION, x=3, y=4),
            text="5",
            description="scroll the list",
        )
    )
    assert save.ok and scroll.ok
    assert raw.calls == [("key_press", "cmd+s"), ("scroll", 3, 4, 5)]


def test_wait_and_shell_refusal():
    executor = DesktopExecutor()
    waited = executor.execute(Action(kind=ActionKind.WAIT, text="0.01", description="wait a beat"))
    assert waited.ok
    refused = executor.execute(
        Action(kind=ActionKind.SHELL, command=("ls",), description="list files")
    )
    assert not refused.ok
    assert refused.error is not None and "not implemented in Stage 2" in refused.error


def test_missing_backends_are_refused_not_improvised():
    executor = DesktopExecutor()
    click = executor.execute(
        Action(
            kind=ActionKind.CLICK,
            target=GroundedTarget(description="a point", layer=GroundingLayer.VISION, x=1, y=2),
            description="click",
        )
    )
    assert not click.ok
    press = executor.execute(
        Action(
            kind=ActionKind.AX_ACTION,
            target=GroundedTarget(
                description="a button",
                layer=GroundingLayer.ACCESSIBILITY,
                ax_path="w/0",
            ),
            text="AXPress",
            description="press",
        )
    )
    assert not press.ok


class RecordingInner:
    def __init__(self):
        self.actions: list[Action] = []

    def execute(self, action: Action) -> ActionResult:
        self.actions.append(action)
        return ActionResult(ok=True, diff=StateDiff(changed=True, summary="inner executed"))


def _irreversible_action() -> Action:
    return Action(
        kind=ActionKind.AX_ACTION,
        target=GroundedTarget(
            description="the Delete file button",
            layer=GroundingLayer.ACCESSIBILITY,
            ax_path=DELETE_HANDLE,
        ),
        text="AXPress",
        description="delete the file permanently",
    )


def test_gate_denial_provably_prevents_dispatch():
    inner = RecordingInner()
    gate = RuleBasedSafetyGate(ScriptedApprover(False))
    result = GatedExecutor(inner, gate).execute(_irreversible_action())
    assert not result.ok
    assert result.error == "approval_denied"
    assert inner.actions == []


def test_gate_approval_allows_dispatch():
    inner = RecordingInner()
    gate = RuleBasedSafetyGate(ScriptedApprover(True))
    result = GatedExecutor(inner, gate).execute(_irreversible_action())
    assert result.ok
    assert len(inner.actions) == 1


def test_gate_lets_routine_actions_flow_without_an_approval():
    inner = RecordingInner()
    approver = ScriptedApprover(False)
    gate = RuleBasedSafetyGate(approver)
    action = Action(
        kind=ActionKind.CLICK,
        target=GroundedTarget(description="a point", layer=GroundingLayer.VISION, x=1, y=1),
        description="click a point",
    )
    result = GatedExecutor(inner, gate).execute(action)
    assert result.ok
    assert len(inner.actions) == 1
    assert approver.requests == []


def test_rule_based_classification():
    gate = RuleBasedSafetyGate(ScriptedApprover(False))
    for phrase in ("delete the export", "send the email", "pay the invoice", "submit the form"):
        action = Action(kind=ActionKind.CLICK, description=phrase)
        assert gate.classify(action) is RiskLevel.IRREVERSIBLE, phrase
    routine = Action(kind=ActionKind.CLICK, description="open the export folder")
    assert gate.classify(routine) is RiskLevel.ROUTINE
    shell = Action(kind=ActionKind.SHELL, command=("ls",), description="list files")
    assert gate.classify(shell) is RiskLevel.SENSITIVE


def test_recording_executor_writes_step_records(tmp_path: Path):
    from deskpilot.trace import RunFooter, RunHeader
    from deskpilot.types import Outcome

    backend, _save, _delete = build_world()
    snapshot = backend.capture_snapshot()
    recorder = TraceRecorder(tmp_path / "trace.jsonl")
    recorder.start(
        RunHeader(
            task_id="t-rec",
            instruction="press save",
            provider_id="none",
            model_id="scripted",
            host="fake",
            started_at="2026-01-01T00:00:00Z",
        )
    )
    executor = RecordingExecutor(DesktopExecutor(ax_backend=backend), recorder)
    result = executor.execute(press_action(snapshot))
    assert result.ok
    recorder.seal(
        RunFooter(
            outcome=Outcome.SUCCESS,
            steps_taken=1,
            cost=CostAccounting(),
            finished_at="2026-01-01T00:00:01Z",
        )
    )
    trace = load_trace(tmp_path / "trace.jsonl")
    assert len(trace.steps) == 1
    step = trace.steps[0]
    assert step.action_kind == "ax_action"
    assert step.ax_revision == snapshot.revision
    assert "performed AXPress" in step.diff_summary
