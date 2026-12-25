"""The Settings surface: provider, posture, data, permissions.

Window-independent state for UI phase U4 (DESIGN §8, §9.2), in the
pattern U0–U2 established: the window renders this state and
forwards actions to it; it derives nothing itself.

The permissions panel is the honest centre. On this machine the
measured reality (Stages 2.5–2.9, DESIGN §9.1) is that DeskPilot's
ad-hoc-signed identity is answered by tccd at preflight with
*Unknown* — ``promptingPolicy 0``, "does not allow prompting" — so
**no dialog will ever appear, no entry is created in System
Settings → Accessibility, and there is nothing for the user to
toggle**. The panel says exactly that, in plain language, and
invites the user to verify the absence themselves (*Open System
Settings*) rather than asking for trust. *Re-check* re-runs the
host's own trust request and reads the fresh status line — the
same measurement every launch records in ``host_status.jsonl``.

Provider state is probed, never assumed: an unreachable provider
is a shown state that disables Run with its reason inline (DESIGN
§12), and switching provider means probing the new one — the UI
never substitutes another provider silently. The model digest is
shown where the host reports one: this project has already been
bitten by same-name/different-digest hosts, and the UI does not
hide the difference.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from deskpilot import app_host
from deskpilot.types import Budget

if TYPE_CHECKING:
    from collections.abc import Callable

    from deskpilot.ui_shell import ProviderStatus

DATA_STATEMENT = (
    "No telemetry. Nothing leaves this machine except what an API "
    "provider arm is explicitly configured to send. Traces are "
    "user-visible files in the project's eval results tree — never "
    "a hidden database — and retention is manual."
)
"""The data statement (DESIGN §8), surfaced in the product."""

PERMISSIONS_GRANTED_BODY = (
    "DeskPilot can see and control this Mac's accessibility tree. Live desktop mode is available."
)
"""The granted panel's body (DESIGN §9.2)."""

PERMISSIONS_NOT_GRANTED_BODY = (
    "macOS answered DeskPilot's request without showing a prompt "
    "and without adding an entry in System Settings, because this "
    "build is ad-hoc signed. There is nothing to switch on in "
    "System Settings — the entry does not exist. A Developer "
    "ID-signed build is the known path to a grant; that step is "
    "the owner's decision and is currently parked."
)
"""The not-granted panel's body (DESIGN §9.2), the measured reality."""

PERMISSIONS_BUTTONS = ("Open System Settings → Accessibility", "Re-check")
"""The panel's buttons: verify it yourself, and measure again."""

LIVE_DESKTOP_REASON = (
    "Live desktop is disabled: Accessibility is not granted, so "
    "there is no live tree to perceive. Practice desktop — the "
    "simulated desktop the measured programme runs on — is the "
    "available mode. (UI phase U5 builds live mode if the grant "
    "ever resolves.)"
)
"""Why the Live desktop toggle is disabled, stated beside it."""


@dataclass(frozen=True, slots=True)
class PermissionsPanel:
    """The Accessibility panel's state (DESIGN §9.2).

    ``state`` is ``granted`` or ``not_granted_no_prompt`` — the two
    states this machine can be in. (A *denied* state exists in the
    design for a future signed build a user refuses; an ad-hoc
    build cannot be denied, because it is never asked.)
    """

    state: str
    headline: str
    body: str
    detail: str
    buttons: tuple[str, ...] = PERMISSIONS_BUTTONS


def read_access_record(base: Path | None = None) -> tuple[bool | None, str]:
    """The latest trust answer in the host status log, with detail.

    Returns ``(None, ...)`` when no launch has been recorded. The
    detail names the check's time and stage, so the panel shows
    *when* its state was measured — a stale answer is not dressed
    as a fresh one.
    """
    path = app_host.status_path(base)
    if not path.exists():
        return None, "No host launch has been recorded yet."
    trusted: bool | None = None
    detail = "No host launch has been recorded yet."
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict) and isinstance(record.get("trusted"), bool):
            trusted = bool(record["trusted"])
            detail = (
                f"Last host check {record.get('timestamp', 'at an unknown time')} "
                f"(stage {record.get('stage', 'host')}): Accessibility "
                f"{'granted' if trusted else 'not granted'} "
                f"for {record.get('bundle_id', app_host.BUNDLE_ID)}."
            )
    return trusted, detail


def permissions_panel(trusted: bool | None, detail: str) -> PermissionsPanel:
    """The panel for one measured trust answer."""
    if trusted:
        return PermissionsPanel(
            state="granted",
            headline="Accessibility: Granted",
            body=PERMISSIONS_GRANTED_BODY,
            detail=detail,
        )
    return PermissionsPanel(
        state="not_granted_no_prompt",
        headline="Accessibility: Not granted — no prompt available",
        body=PERMISSIONS_NOT_GRANTED_BODY,
        detail=detail,
    )


def _real_recheck() -> bool:
    """Re-run the host's trust request and record the fresh line."""
    trusted = app_host.request_trust()
    app_host.record_status(trusted)
    return trusted


def recheck_permissions(
    recheck: Callable[[], bool] | None = None,
    *,
    base: Path | None = None,
) -> PermissionsPanel:
    """Re-measure the grant and return the fresh panel.

    ``recheck`` is injectable for tests; the real one is the host's
    own request — the same call every launch makes — followed by
    reading the status line it recorded.
    """
    (recheck or _real_recheck)()
    trusted, detail = read_access_record(base)
    return permissions_panel(trusted, detail)


@dataclass(frozen=True, slots=True)
class SettingsState:
    """Everything the Settings section renders (DESIGN §8, §9.2)."""

    provider_id: str
    provider_base: str
    model: str
    model_digest: str | None
    provider_reachable: bool
    provider_detail: str
    posture_line: str
    data_statement: str
    trace_location: str
    permissions: PermissionsPanel
    live_desktop_enabled: bool
    live_desktop_reason: str
    lines: tuple[str, ...]


def build_settings(
    *,
    project_root: Path,
    provider: ProviderStatus,
    provider_base: str,
    model: str,
    access_trusted: bool | None,
    access_detail: str = "",
    budget: Budget | None = None,
    approval_threshold: str = "irreversible + external",
) -> SettingsState:
    """Derive the Settings state from the probe and the grant record."""
    budget = budget or Budget(max_steps=50, max_wall_clock_s=900.0, no_progress_window=4)
    panel = permissions_panel(access_trusted, access_detail)
    posture_line = f"Approvals: {approval_threshold} · Budget: {budget.max_steps} steps"
    digest = provider.model_digest
    granted = panel.state == "granted"
    lines = (
        "Provider & model",
        "  Provider: Ollama — local, the default. (An API model is a "
        "comparison arm: it sends screen content and task text to "
        "the provider — not local.)",
        f"  Model: {model} @ {provider_base}",
        f"  Digest: {digest if digest else 'not reported by the host'}",
        f"  Status: {'reachable' if provider.reachable else 'unreachable'} — {provider.detail}",
        "  Temperature: 0 (fixed for eval integrity; shown, not hidden)",
        "",
        "Safety posture",
        f"  {posture_line}",
        f"  Budget detail: {budget.max_steps} steps · "
        f"{budget.max_wall_clock_s:g}s wall clock · "
        f"no-progress window {budget.no_progress_window}",
        "",
        "Data",
        f"  Traces: {project_root / 'evals' / 'results'}",
        f"  {DATA_STATEMENT}",
        "",
        "Permissions",
        f"  {panel.headline}",
        f"  {panel.body}",
        f"  {panel.detail}",
        "",
        "Desktop mode",
        "  Live desktop: enabled" if granted else f"  {LIVE_DESKTOP_REASON}",
        "  Practice desktop: available — the simulated desktop the "
        "measured programme runs on, labelled as such on every run.",
    )
    return SettingsState(
        provider_id="ollama",
        provider_base=provider_base,
        model=model,
        model_digest=digest,
        provider_reachable=provider.reachable,
        provider_detail=provider.detail,
        posture_line=posture_line,
        data_statement=DATA_STATEMENT,
        trace_location=str(project_root / "evals" / "results"),
        permissions=panel,
        live_desktop_enabled=granted,
        live_desktop_reason="" if granted else LIVE_DESKTOP_REASON,
        lines=lines,
    )


__all__ = [
    "DATA_STATEMENT",
    "LIVE_DESKTOP_REASON",
    "PERMISSIONS_BUTTONS",
    "PERMISSIONS_GRANTED_BODY",
    "PERMISSIONS_NOT_GRANTED_BODY",
    "PermissionsPanel",
    "SettingsState",
    "build_settings",
    "permissions_panel",
    "read_access_record",
    "recheck_permissions",
]
