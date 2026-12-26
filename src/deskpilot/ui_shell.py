"""The window-independent shell state (DESIGN §4.1, §13).

The bundled host's window is a thin rendering of this state: the
sidebar's two permanent status lines (Access, Provider), the Run
section's idle state, the History section fed by
:class:`~deskpilot.trace_bridge.HistoryIndex`, and the Settings
section's placeholder. Keeping the state window-independent is
what lets the shell be tested without a display — and what keeps
the window honest: it can only show what this state derived from
the host status log, a provider probe, and the sealed traces.

Phase scope (docs/ui/BUILD_PLAN.md): History is complete (U1);
the Run section's idle state enables Run exactly when the provider
probe answers — an unreachable provider disables it with the reason
inline (DESIGN §12), and the live task view itself is
:mod:`deskpilot.ui_run` (U2). Settings is the U4 surface
(:mod:`deskpilot.ui_settings`): provider/model with the host's
digest, safety posture, the data statement, and the permissions
panel driven by the host status log — including Re-check and
provider switching, both of which re-derive this state rather than
editing it. No state here claims a capability those phases have
not built.
"""

from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from deskpilot import app_host
from deskpilot.replay import format_trace
from deskpilot.trace import load_trace
from deskpilot.trace_bridge import HistoryEntry, HistoryIndex, export_run
from deskpilot.ui_settings import SettingsState, build_settings, recheck_permissions

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

DEFAULT_PROVIDER_BASE = "http://Mac-M2.local:11434"
"""The live arm's Ollama endpoint: the model host on the local network.

Named by its Bonjour hostname rather than a raw LAN address, so the
default carries no network detail into public copies of this repo.
The recorded campaign runs pointed at the same host by its LAN
address; the endpoint is identical, only the name for it changed.
"""

DEFAULT_POSTURE_LINE = "Approvals: irreversible + external · Budget: 50 steps"
"""The Run screen's posture line for the practice wiring (§8)."""

DEFAULT_MODEL = "qwen3-vl:8b-instruct"
"""The model every recorded run in the results tree used."""

HISTORY_EMPTY_TEXT = (
    "Runs you complete or refuse will appear here, with the evidence for every verdict."
)
"""The History empty state (DESIGN §12), verbatim."""


@dataclass(frozen=True, slots=True)
class ProviderStatus:
    """The provider reachability probe's result, for the sidebar."""

    reachable: bool
    label: str
    detail: str
    model_digest: str | None = None


def probe_ollama(
    base: str = DEFAULT_PROVIDER_BASE,
    model: str = DEFAULT_MODEL,
    *,
    timeout: float = 2.0,
) -> ProviderStatus:
    """Probe an Ollama host's reachability; never raises, never substitutes.

    The probe reads ``/api/tags`` only. An unreachable host is a
    *state the sidebar shows* (DESIGN §12), not an error to hide
    and never a reason to fall back to another provider.
    """
    host = base.removeprefix("http://").removeprefix("https://")
    try:
        with urllib.request.urlopen(f"{base}/api/tags", timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # the probe reports; it never propagates
        return ProviderStatus(
            reachable=False,
            label=f"Provider: unreachable — {model} @ {host}",
            detail=f"Ollama at {host} did not answer ({exc}). Runs need "
            "a model: check the host, or switch provider in Settings.",
        )
    models = [item for item in payload.get("models", []) if isinstance(item, dict)]
    names = [item.get("name") for item in models]
    digest: str | None = None
    for item in models:
        if item.get("name") == model and isinstance(item.get("digest"), str):
            digest = str(item["digest"])
    if model in names:
        detail = f"Ollama at {host} answers; {model} is installed."
    else:
        detail = f"Ollama at {host} answers; {model} is not in its model list."
    return ProviderStatus(
        reachable=True,
        label=f"Provider: {model} @ {host}",
        detail=detail,
        model_digest=digest,
    )


@dataclass(frozen=True, slots=True)
class SidebarStatus:
    """The sidebar's two permanent status lines (DESIGN §4.1)."""

    access_label: str
    access_detail: str
    provider: ProviderStatus


@dataclass(frozen=True, slots=True)
class RunSectionState:
    """The Run section's idle state (DESIGN §4.3).

    Run is enabled exactly when the provider probe answered: a run
    needs a model, and an unreachable provider is a shown state
    with its reason inline (DESIGN §12) — never a silent
    substitution of another provider.
    """

    mode_line: str
    provider_label: str
    run_enabled: bool
    run_disabled_reason: str | None
    recent: tuple[HistoryEntry, ...]
    posture_line: str = ""


@dataclass(frozen=True, slots=True)
class RunDetailState:
    """One History entry opened: display state plus replay text.

    For an integrity-failed entry, ``detail_text`` is the break
    report and nothing else — no content from the trace is
    rendered as fact (DESIGN §12).
    """

    entry: HistoryEntry
    detail_text: str


class ShellState:
    """The whole window's state, derived once at launch.

    Built from the project root: History scans
    ``evals/results``; the Access line comes from the host's own
    measurement when the host passes it, else from the last line
    of the host status log; the Provider line comes from the
    injected probe (the real Ollama probe by default).
    """

    def __init__(
        self,
        *,
        project_root: Path,
        sidebar: SidebarStatus,
        history: HistoryIndex,
        settings: SettingsState,
        provider_base: str = DEFAULT_PROVIDER_BASE,
        model: str = DEFAULT_MODEL,
    ) -> None:
        """Assemble the shell from its derived parts."""
        self._project_root = project_root
        self._sidebar = sidebar
        self._history = history
        self._settings = settings
        self._provider_base = provider_base
        self._model = model

    @property
    def project_root(self) -> Path:
        """The project this shell serves."""
        return self._project_root

    @property
    def sidebar(self) -> SidebarStatus:
        """The sidebar status lines."""
        return self._sidebar

    @property
    def history(self) -> HistoryIndex:
        """The History index the window lists."""
        return self._history

    @property
    def settings(self) -> SettingsState:
        """The Settings surface's state (U4)."""
        return self._settings

    @property
    def provider_base(self) -> str:
        """The provider endpoint the shell's probe measured."""
        return self._provider_base

    @property
    def model(self) -> str:
        """The model the shell's probe measured."""
        return self._model

    @property
    def sections(self) -> tuple[str, ...]:
        """The sidebar's sections, in order (DESIGN §4.1)."""
        return ("Run", "History", "Settings")

    @property
    def run_section(self) -> RunSectionState:
        """The Run section's idle state."""
        granted = self._sidebar.access_label == "Access: Granted"
        provider = self._sidebar.provider
        return RunSectionState(
            mode_line=(
                "Live desktop" if granted else "Practice desktop — Accessibility not granted"
            ),
            provider_label=provider.label,
            run_enabled=provider.reachable,
            run_disabled_reason=None if provider.reachable else provider.detail,
            recent=self._history.entries[:3],
            posture_line=self._settings.posture_line,
        )

    @property
    def history_empty_text(self) -> str | None:
        """The empty-state text when no runs are recorded (§12)."""
        return HISTORY_EMPTY_TEXT if not self._history.entries else None

    @property
    def settings_lines(self) -> tuple[str, ...]:
        """The Settings section's content: the U4 surface's lines."""
        return self._settings.lines

    def with_provider(
        self,
        base: str,
        model: str,
        *,
        probe: Callable[[str, str], ProviderStatus] = probe_ollama,
    ) -> ShellState:
        """A new shell probed against a user-chosen provider endpoint.

        Switching provider means probing the new endpoint — the
        result may be unreachable, in which case Run disables with
        the reason (DESIGN §12). The chosen endpoint is kept either
        way: an unreachable provider is never silently replaced by
        another one.
        """
        provider = probe(base, model)
        sidebar = SidebarStatus(
            access_label=self._sidebar.access_label,
            access_detail=self._sidebar.access_detail,
            provider=provider,
        )
        settings = build_settings(
            project_root=self._project_root,
            provider=provider,
            provider_base=base,
            model=model,
            access_trusted=self._sidebar.access_label == "Access: Granted",
            access_detail=self._sidebar.access_detail,
        )
        return ShellState(
            project_root=self._project_root,
            sidebar=sidebar,
            history=self._history,
            settings=settings,
            provider_base=base,
            model=model,
        )

    def recheck_settings(self, recheck: Callable[[], bool] | None = None) -> ShellState:
        """A new shell whose permissions panel was freshly measured.

        The Re-check button's action: the host's trust request runs
        again (``deskpilot.ui_settings.recheck_permissions``) and
        the panel — and the sidebar's Access line — are re-derived
        from the fresh status line.
        """
        panel = recheck_permissions(recheck)
        granted = panel.state == "granted"
        sidebar = SidebarStatus(
            access_label="Access: Granted" if granted else "Access: Not granted",
            access_detail=panel.detail,
            provider=self._sidebar.provider,
        )
        settings = build_settings(
            project_root=self._project_root,
            provider=self._sidebar.provider,
            provider_base=self._provider_base,
            model=self._model,
            access_trusted=granted,
            access_detail=panel.detail,
        )
        return ShellState(
            project_root=self._project_root,
            sidebar=sidebar,
            history=self._history,
            settings=settings,
            provider_base=self._provider_base,
            model=self._model,
        )

    def select(self, entry: HistoryEntry) -> RunDetailState:
        """Open one History entry: its display state, as replay text."""
        if entry.integrity_failed or entry.state is None:
            where = f" at record {entry.integrity_seq}" if entry.integrity_seq is not None else ""
            return RunDetailState(
                entry=entry,
                detail_text=(
                    f"Integrity check failed{where}: {entry.integrity_error}\n\n"
                    "Nothing else from this trace is shown: a trace that "
                    "cannot be verified is never rendered as results."
                ),
            )
        trace = load_trace(entry.trace_path)
        lines = [
            f"{entry.state.headline} — {entry.state.badge}",
            f"Task: {entry.state.task_id} — {entry.state.instruction}",
            (
                f"Provider {entry.state.provider_id} — model "
                f"{entry.state.model_id} — host {entry.state.host}"
            ),
        ]
        if entry.state.gate is not None:
            verdict = "passed" if entry.state.gate.passed else "REFUSED"
            lines.append(f"Finish gate {verdict}: {entry.state.gate.reason}")
        if entry.state.false_success and entry.state.checker is not None:
            lines.append(
                f"State checker ({entry.state.checker.checker}): {entry.state.checker.detail}"
            )
        if entry.state.failure_plain is not None:
            lines.append(f"Failure: {entry.state.failure_plain} — {entry.state.failure_note}")
        lines.append("")
        lines.append(format_trace(trace, source=str(entry.trace_path)))
        return RunDetailState(entry=entry, detail_text="\n".join(lines))

    def export(self, entry: HistoryEntry, dest_root: Path) -> Path:
        """Export one run's audit bundle (DESIGN §6.2)."""
        return export_run(entry.run_dir, dest_root)


def _recorded_access() -> tuple[bool, str]:
    """The latest host status line's trust answer, if one exists."""
    path = app_host.status_path()
    if not path.exists():
        return False, "No host launch has been recorded yet."
    trusted = False
    detail = "No host launch has been recorded yet."
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict) and isinstance(record.get("trusted"), bool):
            trusted = bool(record["trusted"])
            detail = (
                f"Last host check {record.get('timestamp', 'at an unknown time')}: "
                f"Accessibility {'granted' if trusted else 'not granted'} "
                f"for {record.get('bundle_id', app_host.BUNDLE_ID)}."
            )
    return trusted, detail


def build_shell(
    project_root: Path,
    *,
    access_trusted: bool | None = None,
    probe: Callable[[], ProviderStatus] | None = None,
    history_roots: Sequence[Path] | None = None,
) -> ShellState:
    """Derive the shell state for ``project_root``.

    ``access_trusted`` is the host's own just-measured answer when
    the host launches the UI; standalone launches fall back to the
    status log. ``probe`` defaults to the real Ollama probe; tests
    inject a fake — the probe is the only network the shell does.
    """
    if access_trusted is None:
        trusted, access_detail = _recorded_access()
    else:
        trusted = access_trusted
        access_detail = (
            "This launch's own Accessibility check: "
            f"{'granted' if trusted else 'not granted'} "
            f"for {app_host.BUNDLE_ID}."
        )
    provider = (probe or probe_ollama)()
    sidebar = SidebarStatus(
        access_label="Access: Granted" if trusted else "Access: Not granted",
        access_detail=access_detail,
        provider=provider,
    )
    roots = history_roots or (project_root / "evals" / "results",)
    settings = build_settings(
        project_root=project_root,
        provider=provider,
        provider_base=DEFAULT_PROVIDER_BASE,
        model=DEFAULT_MODEL,
        access_trusted=trusted,
        access_detail=access_detail,
    )
    return ShellState(
        project_root=project_root,
        sidebar=sidebar,
        history=HistoryIndex.scan(roots),
        settings=settings,
    )


__all__ = [
    "DEFAULT_MODEL",
    "DEFAULT_POSTURE_LINE",
    "DEFAULT_PROVIDER_BASE",
    "HISTORY_EMPTY_TEXT",
    "ProviderStatus",
    "RunSectionState",
    "RunDetailState",
    "ShellState",
    "SidebarStatus",
    "build_shell",
    "probe_ollama",
]
