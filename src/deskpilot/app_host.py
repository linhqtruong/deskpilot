"""The DeskPilot app host: the process the bundled app launches.

DeskPilot ships as a bundled macOS application (``app/DeskPilot.app``,
built by ``tools/build_app.sh``) because macOS attributes the
Accessibility permission to a process's *responsible* process: tools
spawned by an unbundled parent (a terminal, a bare interpreter) are
attributed to that parent, and on this machine no unbundled parent has
been able to acquire the grant at all — the request returns ``False``
silently and nothing ever appears in the Accessibility list (four
remote attempts, December 2026, including one on a fresh boot). A
bundled app with its own identity is the vehicle that can hold the
grant, and the product needs the bundle anyway for its UI stage.

Two processes make the request on every launch, so their identities
can be compared. The bundle's native launcher
(``tools/launcher.c``) asks first, as the bundle's own executable,
and logs a line with ``stage`` ``"launcher"``; this module — spawned
by the launcher, with the bundle as its responsible process — asks
again and logs ``stage`` ``"host"``. Each line records the answer,
the pid, the bundle identity, and how long the call took (a call
that blocks is evidence a dialog was presented).

Status lines go to ``~/Library/Logs/DeskPilot/host_status.jsonl`` —
deliberately outside the project checkout. The checkout lives in a
SynologyDrive folder, and that folder's file-access TCC prompt gated
the old in-project log write: a Stage 2.5 launch looked blocked on
the Accessibility request when it was actually blocked on the log.
``DESKPILOT_LOG_DIR`` overrides the directory (tests, development).

The host exits ``0`` when trusted. When not trusted it stays alive
for :data:`_UNTRUSTED_DWELL_SECONDS` before exiting ``3``, so a
permission dialog, if the system presents one, has time to be seen
and answered by the owner at the console. It performs no automation
itself; the Stage 2 live proof stays a separate, separately gated
step.

That exit contract is the *headless* behaviour. In UI mode —
``--ui``, or any launch by the bundle, which is how the app is
opened — the contract is the one DESIGN §13.1 names: record the
status, then serve the UI for the app's lifetime. The trust
request and its status line are identical in both modes; only the
exit is replaced, and only in UI mode. ``--headless`` forces the
exit contract even under the bundle, for grant diagnosis.

The launcher passes the bundle identity and the project root in the
environment (``DESKPILOT_BUNDLE_ID``, ``DESKPILOT_PROJECT_ROOT``);
both fall back to values derived from this file, so the module also
runs standalone during development.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

BUNDLE_ID = "com.linhtruong.deskpilot"
"""The bundle identifier of DeskPilot.app, pinned in its Info.plist."""

LOG_DIR_ENV = "DESKPILOT_LOG_DIR"
"""Environment variable overriding the status log directory."""

_UNTRUSTED_DWELL_SECONDS = 20.0
"""How long an untrusted host stays alive so a dialog can be seen."""


def bundle_id() -> str:
    """The bundle identifier the launcher claims for this process."""
    return os.environ.get("DESKPILOT_BUNDLE_ID", BUNDLE_ID)


def project_root() -> Path:
    """The project root: the launcher's word first, else this file's."""
    override = os.environ.get("DESKPILOT_PROJECT_ROOT")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2]


def log_dir() -> Path:
    """The directory the status log lives in.

    ``~/Library/Logs/DeskPilot`` by default — outside the project
    checkout, so the SynologyDrive file-access prompt can no longer
    gate the write (see the module docstring).
    """
    override = os.environ.get(LOG_DIR_ENV)
    if override:
        return Path(override)
    return Path.home() / "Library" / "Logs" / "DeskPilot"


def status_path(base: Path | None = None) -> Path:
    """Where launches append their status lines."""
    directory = base if base is not None else log_dir()
    return directory / "host_status.jsonl"


def request_trust() -> bool:
    """Ask whether this process holds the Accessibility permission.

    The prompt option is set, so the call also registers the request
    with the system — the registration is what makes the hosting app
    eligible to appear in the Accessibility settings list.
    """
    import ApplicationServices

    prompt_key = getattr(
        ApplicationServices, "kAXTrustedCheckOptionPrompt", "AXTrustedCheckOptionPrompt"
    )
    options = {prompt_key: True}
    return bool(ApplicationServices.AXIsProcessTrustedWithOptions(options))


def record_status(
    trusted: bool,
    *,
    stage: str = "host",
    elapsed_ms: float | None = None,
    base: Path | None = None,
) -> Path:
    """Append one launch's status line; return the file written."""
    path = status_path(base)
    path.parent.mkdir(parents=True, exist_ok=True)
    record: dict[str, object] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "trusted": trusted,
        "pid": os.getpid(),
        "bundle_id": bundle_id(),
        "stage": stage,
    }
    if elapsed_ms is not None:
        record["elapsed_ms"] = round(elapsed_ms, 1)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")
    return path


def record_ui_status(
    *,
    history_runs: int,
    integrity_failed: int,
    selected_task: str | None,
    selected_badge: str | None,
    base: Path | None = None,
) -> Path:
    """Append the UI launch's status line; return the file written.

    The line (stage ``"ui"``) records what the window opened with —
    how many recorded runs History listed, how many failed
    integrity, and which run was selected under what badge — the
    same evidence pattern as the launcher and host lines, so a UI
    launch can be verified from the log the way the grant launches
    were verified.
    """
    path = status_path(base)
    path.parent.mkdir(parents=True, exist_ok=True)
    record: dict[str, object] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "stage": "ui",
        "pid": os.getpid(),
        "bundle_id": bundle_id(),
        "history_runs": history_runs,
        "integrity_failed": integrity_failed,
        "selected_task": selected_task,
        "selected_badge": selected_badge,
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")
    return path


def _ui_requested(argv: Sequence[str]) -> bool:
    """Whether this launch serves the UI instead of exiting.

    ``--headless`` wins over everything (grant diagnosis under the
    bundle); ``--ui`` forces UI mode; otherwise the bundle's own
    launches — the launcher always sets ``DESKPILOT_BUNDLE_ID`` —
    are UI launches, and standalone invocations keep the headless
    contract.
    """
    if "--headless" in argv:
        return False
    if "--ui" in argv:
        return True
    return "DESKPILOT_BUNDLE_ID" in os.environ


def run_ui_mode(trusted: bool) -> int:
    """Serve the UI until the window closes (DESIGN §13.1).

    Imported lazily: the headless path never touches the UI
    framework, and tests can substitute this function.
    """
    from deskpilot.ui_app import run_ui

    return run_ui(trusted=trusted, root=project_root())


def main(argv: Sequence[str] | None = None) -> int:
    """Request trust, record the answer, then exit or serve the UI."""
    args = list(sys.argv[1:] if argv is None else argv)
    started = time.monotonic()
    trusted = request_trust()
    elapsed_ms = (time.monotonic() - started) * 1000.0
    path = record_status(trusted, elapsed_ms=elapsed_ms)
    print(f"deskpilot host: trusted={trusted} (recorded in {path})")
    if _ui_requested(args):
        return run_ui_mode(trusted)
    if trusted:
        return 0
    time.sleep(_UNTRUSTED_DWELL_SECONDS)
    return 3


if __name__ == "__main__":
    sys.exit(main())
