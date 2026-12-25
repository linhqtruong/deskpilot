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

The bundle's launcher (``tools/launcher.c``) spawns this module with
the project's virtualenv interpreter. This module is deliberately
small: it asks the system — with the prompt option set, so the request
is registered — whether the process is trusted, appends one JSON line
to ``app/host_status.jsonl`` recording the answer, and exits ``0``
when trusted. When not trusted it stays alive for
:data:`_UNTRUSTED_DWELL_SECONDS` before exiting ``3``, so a permission
dialog, if the system presents one, has time to be seen and answered
by the owner at the console. It performs no automation itself; the
Stage 2 live proof stays a separate, separately gated step.

The launcher passes the bundle identity and the project root in the
environment (``DESKPILOT_BUNDLE_ID``, ``DESKPILOT_PROJECT_ROOT``); both
fall back to values derived from this file, so the module also runs
standalone during development.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

BUNDLE_ID = "com.linhtruong.deskpilot"
"""The bundle identifier of DeskPilot.app, pinned in its Info.plist."""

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


def status_path(root: Path | None = None) -> Path:
    """Where host launches append their status lines."""
    base = root if root is not None else project_root()
    return base / "app" / "host_status.jsonl"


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


def record_status(trusted: bool, *, root: Path | None = None) -> Path:
    """Append this launch's status line; return the file written."""
    path = status_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "timestamp": datetime.now(UTC).isoformat(),
        "trusted": trusted,
        "pid": os.getpid(),
        "bundle_id": bundle_id(),
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")
    return path


def main() -> int:
    """Request trust, record the answer, and exit by the contract."""
    trusted = request_trust()
    path = record_status(trusted)
    print(f"deskpilot host: trusted={trusted} (recorded in {path})")
    if trusted:
        return 0
    time.sleep(_UNTRUSTED_DWELL_SECONDS)
    return 3


if __name__ == "__main__":
    sys.exit(main())
