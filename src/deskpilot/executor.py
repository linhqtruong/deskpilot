"""The action executor: performing actions on the machine.

The executor is the only component allowed to change the machine. It
prefers deterministic paths — accessibility actions and sandboxed
shell — over synthetic input (README design principle 5), and it
reports an observed state diff for every action so the loop never has
to take its own word for what happened.

Stage 2 implements the desktop executor and its two wrappers:

- :class:`DesktopExecutor` performs AX actions, value sets, focus,
  and raw mouse/keyboard input against injected backends. Every
  AX-targeted action passes the **stale-state guard**: the target is
  re-resolved against the live tree immediately before acting, and
  the action is refused — with the reason recorded — if the element
  changed, vanished, or the tree's revision moved past the one the
  action was planned against (observation-bound actions,
  BEAT_THEM.md delta 2).
- :class:`GatedExecutor` puts the safety gate in front of any
  executor: actions at or above a risk threshold need an approval
  decision, and a denial provably prevents dispatch.
- :class:`RecordingExecutor` writes every action and its outcome to
  the run's trace through the Stage 1 recorder.

Shell and AppleScript actions are refused, explicitly, in this stage:
the sandboxed shell is a later stage's deliverable, and an executor
that silently improvised one would be worse than one that says no.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Callable

from deskpilot.types import (
    Action,
    ActionKind,
    ActionResult,
    RiskLevel,
    StateDiff,
)

if TYPE_CHECKING:
    from deskpilot.perception.ax import AXBackend
    from deskpilot.perception.elements import AXElement
    from deskpilot.safety import SafetyGate
    from deskpilot.trace import TraceRecorder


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


@runtime_checkable
class RawInputBackend(Protocol):
    """Synthetic mouse and keyboard input, behind one narrow seam.

    The macOS implementation posts ``CGEvent``s
    (:mod:`deskpilot.macos_input`); tests use a recording fake. Raw
    input is the fallback for targets the accessibility tree cannot
    address — it is never the first choice.
    """

    def move_to(self, x: int, y: int) -> None:
        """Move the pointer to ``(x, y)``."""
        ...

    def click(self, x: int, y: int) -> None:
        """Click the left button at ``(x, y)``."""
        ...

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> None:
        """Drag from ``(x1, y1)`` to ``(x2, y2)``."""
        ...

    def scroll(self, x: int, y: int, delta_y: int) -> None:
        """Scroll vertically by ``delta_y`` at ``(x, y)``."""
        ...

    def type_text(self, text: str) -> None:
        """Type ``text`` as keyboard input."""
        ...

    def key_press(self, keys: str) -> None:
        """Press a key combination such as ``"cmd+s"``."""
        ...


def _refused(reason: str) -> ActionResult:
    """A failed result for an action that was refused, not attempted."""
    return ActionResult(ok=False, diff=StateDiff(changed=False, summary=reason), error=reason)


class DesktopExecutor:
    """Performs actions through an AX backend and raw input.

    Either backend may be omitted; actions that need a missing
    backend are refused with the reason recorded, never improvised.
    """

    def __init__(
        self,
        *,
        ax_backend: AXBackend | None = None,
        raw_input: RawInputBackend | None = None,
    ) -> None:
        """Bind the executor to its backends."""
        self._ax_backend = ax_backend
        self._raw_input = raw_input

    def executable_action_kinds(self) -> tuple[ActionKind, ...]:
        """The action kinds this executor can actually perform.

        Derived from the backends it was built with — the declaration
        the planner is planned against (Stage 3 intervention,
        December 2026). An AX backend alone supports accessibility
        actions and AX value entry; coordinate/raw kinds (click,
        key_press, scroll) are declared only when a raw-input backend
        exists. ``click`` is *not* declared on the strength of its
        AX-target fallback: a grounded target that carries coordinates
        takes the raw path first, so without raw input a click is not
        reliably executable. ``wait`` needs no backend. Shell and
        AppleScript are refused by this executor and never declared.
        """
        kinds: list[ActionKind] = []
        if self._ax_backend is not None:
            kinds += [ActionKind.AX_ACTION, ActionKind.TYPE_TEXT]
        if self._raw_input is not None:
            kinds += [
                ActionKind.CLICK,
                ActionKind.TYPE_TEXT,
                ActionKind.KEY_PRESS,
                ActionKind.SCROLL,
            ]
        kinds.append(ActionKind.WAIT)
        return tuple(dict.fromkeys(kinds))

    def execute(self, action: Action) -> ActionResult:
        """Perform ``action``, guarding AX targets against stale state."""
        match action.kind:
            case ActionKind.AX_ACTION:
                return self._execute_ax_action(action)
            case ActionKind.CLICK:
                return self._execute_click(action)
            case ActionKind.TYPE_TEXT:
                return self._execute_type_text(action)
            case ActionKind.KEY_PRESS:
                return self._execute_key_press(action)
            case ActionKind.SCROLL:
                return self._execute_scroll(action)
            case ActionKind.WAIT:
                return self._execute_wait(action)
            case ActionKind.SHELL | ActionKind.APPLESCRIPT:
                return _refused(
                    f"{action.kind.value} actions are not implemented in Stage 2; "
                    "the sandboxed shell lands in a later stage"
                )

    # -- the stale-state guard -------------------------------------------

    def _resolve_guarded(
        self, action: Action, backend: AXBackend
    ) -> tuple[AXElement, AXElement] | ActionResult:
        """Re-resolve ``action``'s AX target against the live tree.

        Returns ``(expected, live)`` — the element as captured in the
        snapshot the action was planned from, and as it stands now —
        or a refusal result naming exactly why the action must not
        proceed: no snapshot, a moved revision, a vanished element,
        or a changed fingerprint.
        """
        target = action.target
        if target is None or target.ax_path is None:
            return _refused("action has no AX target handle")
        handle = target.ax_path
        snapshot = backend.last_snapshot()
        expected = snapshot.element(handle) if snapshot is not None else None
        if expected is None:
            return _refused(
                f"stale state: no element {handle!r} in the last captured snapshot; "
                "re-perceive before acting"
            )
        if action.based_on_revision is not None:
            if snapshot is not None and snapshot.revision != action.based_on_revision:
                return _refused(
                    f"stale state: action planned against revision "
                    f"{action.based_on_revision}, last capture is {snapshot.revision}"
                )
            live_revision = backend.current_revision()
            if live_revision != action.based_on_revision:
                return _refused(
                    f"stale state: the live tree moved to revision {live_revision} "
                    f"since the action was planned against {action.based_on_revision}; "
                    "re-perceive and re-plan"
                )
        live = backend.live_element(handle)
        if live is None:
            return _refused(f"stale state: element {handle!r} no longer exists in the live tree")
        if live.fingerprint != expected.fingerprint:
            return _refused(
                f"stale state: element {handle!r} changed since capture "
                f"(was {expected.role} {expected.title!r}, now {live.role} "
                f"{live.title!r}); refusing to act on a moved target"
            )
        return expected, live

    # -- AX actions --------------------------------------------------------

    def _execute_ax_action(self, action: Action) -> ActionResult:
        backend = self._ax_backend
        if backend is None:
            return _refused("action targets an AX element but no AX backend is configured")
        resolved = self._resolve_guarded(action, backend)
        if isinstance(resolved, ActionResult):
            return resolved
        _expected, live = resolved
        handle = live.handle
        name = action.text or "AXPress"
        try:
            backend.perform_action(handle, name)
        except Exception as exc:
            return _refused(f"AX action {name!r} on {handle!r} failed: {exc}")
        return ActionResult(
            ok=True,
            diff=StateDiff(
                changed=True,
                summary=f"performed {name} on {live.role} {live.title!r} at {handle}",
                details={"handle": handle, "fingerprint": live.fingerprint},
            ),
        )

    def _execute_type_text(self, action: Action) -> ActionResult:
        text = action.text
        if text is None:
            return _refused("type_text action carries no text")
        target = action.target
        if target is not None and target.ax_path is not None:
            backend = self._ax_backend
            if backend is None:
                return _refused("action targets an AX element but no AX backend is configured")
            resolved = self._resolve_guarded(action, backend)
            if isinstance(resolved, ActionResult):
                return resolved
            expected, _live = resolved
            handle = target.ax_path
            try:
                backend.set_value(handle, text)
            except Exception as exc:
                return _refused(f"setting the value of {handle!r} failed: {exc}")
            after = backend.live_element(handle)
            after_value = after.value if after is not None else None
            return ActionResult(
                ok=True,
                diff=StateDiff(
                    changed=after_value != expected.value,
                    summary=(
                        f"set the value of {expected.role} {expected.title!r} "
                        f"at {handle} via the accessibility tree"
                    ),
                    details={
                        "handle": handle,
                        "value_before": expected.value or "",
                        "value_after": after_value or "",
                    },
                ),
            )
        if self._raw_input is None:
            return _refused("type_text action has no AX target and no raw input backend")
        self._raw_input.type_text(text)
        return ActionResult(
            ok=True,
            diff=StateDiff(
                changed=False,
                summary="typed text via raw keyboard input (effect not directly observable)",
            ),
        )

    # -- raw input actions -------------------------------------------------

    def _observed(self, summary: str, dispatch: Callable[[], None]) -> ActionResult:
        """Run a raw-input dispatch, observing the tree revision around it."""
        backend = self._ax_backend
        before = backend.current_revision() if backend is not None else None
        try:
            dispatch()
        except Exception as exc:
            return _refused(f"raw input failed: {exc}")
        changed = False
        if backend is not None and before is not None:
            changed = backend.current_revision() != before
        return ActionResult(ok=True, diff=StateDiff(changed=changed, summary=summary))

    def _execute_click(self, action: Action) -> ActionResult:
        target = action.target
        if target is not None and target.x is not None and target.y is not None:
            if self._raw_input is None:
                return _refused("click action has coordinates but no raw input backend")
            x, y = target.x, target.y
            raw = self._raw_input
            return self._observed(
                f"clicked at ({x}, {y}) via raw input",
                lambda: raw.click(x, y),
            )
        if target is not None and target.ax_path is not None:
            press = Action(
                kind=ActionKind.AX_ACTION,
                target=target,
                text="AXPress",
                based_on_revision=action.based_on_revision,
                description=action.description,
            )
            return self._execute_ax_action(press)
        return _refused("click action has neither coordinates nor an AX target")

    def _execute_key_press(self, action: Action) -> ActionResult:
        keys = action.text
        if not keys:
            return _refused("key_press action carries no key combination")
        if self._raw_input is None:
            return _refused("key_press action has no raw input backend")
        raw = self._raw_input
        return self._observed(
            f"pressed {keys!r} via raw input",
            lambda: raw.key_press(keys),
        )

    def _execute_scroll(self, action: Action) -> ActionResult:
        if self._raw_input is None:
            return _refused("scroll action has no raw input backend")
        target = action.target
        point: tuple[int, int] | None = None
        if target is not None and target.x is not None and target.y is not None:
            point = (target.x, target.y)
        elif target is not None and target.ax_path is not None:
            backend = self._ax_backend
            if backend is None:
                return _refused("action targets an AX element but no AX backend is configured")
            resolved = self._resolve_guarded(action, backend)
            if isinstance(resolved, ActionResult):
                return resolved
            _expected, live = resolved
            if live.frame is not None:
                point = live.frame.centre
        if point is None:
            return _refused("scroll action has neither coordinates nor a framed AX target")
        try:
            delta_y = int(action.text) if action.text else -3
        except ValueError:
            return _refused(f"scroll action text {action.text!r} is not an integer delta")
        x, y = point
        raw = self._raw_input
        return self._observed(
            f"scrolled by {delta_y} at ({x}, {y}) via raw input",
            lambda: raw.scroll(x, y, delta_y),
        )

    def _execute_wait(self, action: Action) -> ActionResult:
        try:
            seconds = float(action.text) if action.text else 1.0
        except ValueError:
            return _refused(f"wait action text {action.text!r} is not a duration")
        seconds = min(max(seconds, 0.0), 60.0)
        time.sleep(seconds)
        return ActionResult(
            ok=True,
            diff=StateDiff(changed=False, summary=f"waited {seconds:.2f}s"),
        )


_RISK_RANK = {
    RiskLevel.ROUTINE: 0,
    RiskLevel.SENSITIVE: 1,
    RiskLevel.EXTERNAL: 2,
    RiskLevel.IRREVERSIBLE: 3,
}


class GatedExecutor:
    """An executor wrapper that routes every action through the gate.

    Actions classified at or above ``approval_threshold`` (external
    by default, which also catches irreversible) need an approval
    decision before the wrapped executor is invoked. A denial returns
    a failed result and the wrapped executor is *never called* — the
    property the gate's tests prove with a recording inner executor.
    """

    def __init__(
        self,
        inner: ActionExecutor,
        gate: SafetyGate,
        *,
        approval_threshold: RiskLevel = RiskLevel.EXTERNAL,
    ) -> None:
        """Wrap ``inner`` behind ``gate`` at ``approval_threshold``."""
        self._inner = inner
        self._gate = gate
        self._threshold = approval_threshold

    def executable_action_kinds(self) -> tuple[ActionKind, ...]:
        """The wrapped executor's declared kinds, when it declares any."""
        method = getattr(self._inner, "executable_action_kinds", None)
        if not callable(method):
            return ()
        declared = method()
        if not isinstance(declared, tuple):
            return ()
        return tuple(kind for kind in declared if isinstance(kind, ActionKind))

    def execute(self, action: Action) -> ActionResult:
        """Gate ``action``, then dispatch it if the gate allows."""
        risk = self._gate.classify(action)
        if _RISK_RANK[risk] >= _RISK_RANK[self._threshold]:
            decision = self._gate.request_approval(
                action, reason=f"{risk.value} action requires approval before dispatch"
            )
            if not decision.approved:
                reason = (
                    f"blocked by safety gate: {decision.decided_by} denied the "
                    f"{risk.value} action ({decision.reason})"
                )
                return ActionResult(
                    ok=False,
                    diff=StateDiff(changed=False, summary=reason),
                    error="approval_denied",
                )
        return self._inner.execute(action)


class RecordingExecutor:
    """An executor wrapper that records every action to the trace.

    Each executed action becomes one step record: the action's kind,
    target, grounding layer and planned revision, plus the observed
    diff (or the refusal reason). Sealing the trace stays the caller's
    job — the wrapper only appends.
    """

    def __init__(self, inner: ActionExecutor, recorder: TraceRecorder) -> None:
        """Wrap ``inner``, appending step records to ``recorder``."""
        self._inner = inner
        self._recorder = recorder
        self._next_index = 0

    def execute(self, action: Action) -> ActionResult:
        """Execute ``action`` through the inner executor and record it."""
        from deskpilot.trace import StepRecord

        result = self._inner.execute(action)
        target = action.target
        self._recorder.append_step(
            StepRecord(
                step_index=self._next_index,
                ax_revision=action.based_on_revision,
                target_description=target.description if target is not None else None,
                grounding_layer=target.layer.value if target is not None else None,
                action_kind=action.kind.value,
                action_description=action.description,
                diff_changed=result.diff.changed,
                diff_summary=result.diff.summary or (result.error or ""),
            )
        )
        self._next_index += 1
        return result
