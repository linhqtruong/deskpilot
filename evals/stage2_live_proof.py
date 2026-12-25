"""The Stage 2 live proof: one guarded pass against a real app.

The pass, kept under roughly thirty seconds of screen time: open a
throwaway TextEdit document from the project's own results area,
perceive its window through the real accessibility backend, focus the
text area, type a known string with the executor's raw keyboard path,
save with Cmd+S, and judge the saved file with a Stage 1 state
checker. TextEdit is then closed and quit, and the run's trace is
sealed beside the file it produced.

The pass is *preflight-gated* and the gate is the point: it runs only
when this process holds the macOS Accessibility permission, the
screen is unlocked, and TextEdit is not already running (the owner's
own documents are never touched). When any check fails the script
prints the evidence and exits with status 2, having touched nothing
on screen. It makes exactly one attempt; there is no retry loop.

    python -m evals.stage2_live_proof
"""

from __future__ import annotations

import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

PROOF_TEXT = "DeskPilot stage 2 live proof."
"""The known string the pass types and the checker then demands."""

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_RESULTS_DIR = _PROJECT_ROOT / "evals" / "results" / "stage2-live"


def _preflight() -> list[str]:
    """Return the reasons the live pass must not run (empty = go)."""
    problems: list[str] = []
    from deskpilot.perception.macos_ax import accessibility_trusted

    if not accessibility_trusted():
        problems.append(
            "AXIsProcessTrusted() is false for this process: the macOS "
            "Accessibility permission is not granted to the hosting "
            "application, so AX reads fail with kAXErrorAPIDisabled "
            "(-25204) and synthetic events are dropped. Grant it in "
            "System Settings > Privacy & Security > Accessibility."
        )
    try:
        import Quartz

        session = Quartz.CGSessionCopyCurrentDictionary()
        if session is not None and bool(session.get("CGSSessionScreenIsLocked", False)):
            problems.append("the screen is locked (CGSSessionScreenIsLocked)")
    except Exception as exc:
        problems.append(f"could not read the session dictionary: {exc}")
    try:
        import AppKit

        workspace = AppKit.NSWorkspace.sharedWorkspace()
        for app in workspace.runningApplications():
            if str(app.bundleIdentifier() or "") == "com.apple.TextEdit":
                problems.append(
                    "TextEdit is already running; the proof refuses to touch the owner's documents"
                )
                break
    except Exception as exc:
        problems.append(f"could not enumerate running applications: {exc}")
    return problems


def _now_iso() -> str:
    """The current UTC time as an ISO-8601 string."""
    return datetime.now(UTC).isoformat()


def _run_pass() -> int:
    """Execute the single live pass; return the process exit status."""
    from deskpilot.executor import DesktopExecutor
    from deskpilot.macos_input import QuartzRawInput
    from deskpilot.perception.macos_ax import MacAXBackend
    from deskpilot.trace import RunFooter, RunHeader, StepRecord, TraceRecorder
    from deskpilot.types import Action, ActionKind, CostAccounting, Outcome
    from evals.checkers import FileContentEqualsChecker

    workspace = _RESULTS_DIR / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    proof_file = workspace / "proof.txt"
    proof_file.write_text("", encoding="utf-8")

    backend = MacAXBackend()
    executor = DesktopExecutor(ax_backend=backend, raw_input=QuartzRawInput())
    recorder = TraceRecorder(_RESULTS_DIR / "trace.jsonl")
    recorder.start(
        RunHeader(
            task_id="stage2-live-proof",
            instruction="type the proof string into a throwaway TextEdit document and save",
            provider_id="none",
            model_id="scripted",
            host="mac-m1",
            started_at=_now_iso(),
            config={"stage": "2", "backend": "macos-ax"},
        )
    )
    step = 0

    def record(action: Action, summary: str, *, ok: bool) -> None:
        nonlocal step
        recorder.append_step(
            StepRecord(
                step_index=step,
                state_summary=summary,
                action_kind=action.kind.value,
                action_description=action.description,
                diff_changed=ok,
                diff_summary=summary,
            )
        )
        step += 1

    passed = False
    try:
        subprocess.run(["open", "-a", "TextEdit", str(proof_file)], check=True, timeout=15)
        snapshot = None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            candidate = backend.capture_snapshot()
            if "TextEdit" in candidate.app_name and candidate.find(role="AXTextArea"):
                snapshot = candidate
                break
            time.sleep(0.25)
        if snapshot is None:
            print("LIVE PROOF FAILED: TextEdit window/text area never appeared in the AX tree")
            return 1
        text_area = snapshot.find(role="AXTextArea")
        assert text_area is not None
        backend.focus(text_area.handle)
        focus_action = Action(kind=ActionKind.AX_ACTION, description="focus the text area")
        record(focus_action, f"focused text area at {text_area.handle}", ok=True)

        type_action = Action(
            kind=ActionKind.TYPE_TEXT,
            text=PROOF_TEXT,
            description="type the proof string with raw keyboard input",
        )
        type_result = executor.execute(type_action)
        record(type_action, type_result.diff.summary, ok=type_result.ok)
        if not type_result.ok:
            print(f"LIVE PROOF FAILED: typing failed: {type_result.error}")
            return 1

        save_action = Action(
            kind=ActionKind.KEY_PRESS,
            text="cmd+s",
            description="save the document",
        )
        save_result = executor.execute(save_action)
        record(save_action, save_result.diff.summary, ok=save_result.ok)
        time.sleep(0.5)

        check = FileContentEqualsChecker("proof.txt", PROOF_TEXT).check(workspace)
        passed = check.passed
        print(f"checker {check.checker}: {'PASS' if check.passed else 'FAIL'} - {check.detail}")
    finally:
        recorder.seal(
            RunFooter(
                outcome=Outcome.SUCCESS if passed else Outcome.FAILURE,
                steps_taken=recorder.step_count,
                cost=CostAccounting(),
                finished_at=_now_iso(),
            )
        )
        # Leave nothing behind: close the document window, then quit the
        # TextEdit instance this pass launched (preflight proved the app
        # was not running before, so quitting touches nothing of the
        # owner's).
        try:
            executor.execute(
                Action(kind=ActionKind.KEY_PRESS, text="cmd+w", description="close the window")
            )
            import AppKit

            for app in AppKit.NSWorkspace.sharedWorkspace().runningApplications():
                if str(app.bundleIdentifier() or "") == "com.apple.TextEdit":
                    app.terminate()
        except Exception:
            pass
    print("LIVE PROOF PASSED" if passed else "LIVE PROOF FAILED")
    return 0 if passed else 1


def main() -> int:
    """Preflight, then either skip with evidence or run the one pass."""
    problems = _preflight()
    if problems:
        print("STAGE 2 LIVE PROOF: SKIPPED (preflight gate)")
        for problem in problems:
            print(f"  - {problem}")
        return 2
    return _run_pass()


if __name__ == "__main__":
    sys.exit(main())
