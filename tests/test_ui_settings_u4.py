"""U4 acceptance: Settings + the permissions surface.

On this machine the panel must render the measured reality
(BUILD_PLAN U4): Not granted, no prompt available, the ad-hoc
explanation, no Settings entry promised. Provider switching probes
the new endpoint and never substitutes: an unreachable choice
disables Run with the inline reason and stays chosen.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from deskpilot import app_host
from deskpilot.ui_settings import (
    LIVE_DESKTOP_REASON,
    build_settings,
    permissions_panel,
    read_access_record,
    recheck_permissions,
)
from deskpilot.ui_shell import ProviderStatus, build_shell, probe_ollama

RESULTS = Path(__file__).resolve().parents[1] / "evals" / "results"
GEN6 = RESULTS / "stage3-live-smoke-steering"


def _reachable(digest: str | None = "sha256:deadbeef") -> ProviderStatus:
    return ProviderStatus(
        reachable=True,
        label="Provider: fake-1 @ fake-host",
        detail="fake probe: reachable",
        model_digest=digest,
    )


def test_panel_renders_the_measured_reality_not_granted(tmp_path: Path) -> None:
    settings = build_settings(
        project_root=tmp_path,
        provider=_reachable(),
        provider_base="http://fake-host:11434",
        model="fake-1",
        access_trusted=False,
        access_detail="Last host check: not granted.",
    )
    panel = settings.permissions
    assert panel.state == "not_granted_no_prompt"
    assert panel.headline == "Accessibility: Not granted — no prompt available"
    assert "ad-hoc signed" in panel.body
    assert "nothing to switch on in System Settings" in panel.body
    assert "entry does not exist" in panel.body
    assert "parked" in panel.body
    assert panel.buttons == ("Open System Settings → Accessibility", "Re-check")
    # The Live desktop toggle is disabled with its reason (§9.2/U5 stub).
    assert settings.live_desktop_enabled is False
    assert settings.live_desktop_reason == LIVE_DESKTOP_REASON
    joined = "\n".join(settings.lines)
    assert "Live desktop is disabled" in joined
    assert "Practice desktop: available" in joined


def test_panel_granted_state(tmp_path: Path) -> None:
    panel = permissions_panel(True, "This launch's own check: granted.")
    assert panel.state == "granted"
    assert "Live desktop mode is available" in panel.body
    settings = build_settings(
        project_root=tmp_path,
        provider=_reachable(),
        provider_base="http://fake-host:11434",
        model="fake-1",
        access_trusted=True,
        access_detail="granted",
    )
    assert settings.live_desktop_enabled is True
    assert settings.live_desktop_reason == ""


def test_digest_is_shown_and_its_absence_is_stated(tmp_path: Path) -> None:
    with_digest = build_settings(
        project_root=tmp_path,
        provider=_reachable("sha256:abc123"),
        provider_base="http://fake-host:11434",
        model="fake-1",
        access_trusted=False,
    )
    assert with_digest.model_digest == "sha256:abc123"
    assert "Digest: sha256:abc123" in "\n".join(with_digest.lines)
    without = build_settings(
        project_root=tmp_path,
        provider=_reachable(None),
        provider_base="http://fake-host:11434",
        model="fake-1",
        access_trusted=False,
    )
    assert "Digest: not reported by the host" in "\n".join(without.lines)


def test_access_record_reads_the_status_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(app_host.LOG_DIR_ENV, str(tmp_path))
    trusted, detail = read_access_record()
    assert trusted is None
    app_host.record_status(False, base=tmp_path)
    trusted, detail = read_access_record()
    assert trusted is False
    assert "not granted" in detail
    app_host.record_status(True, base=tmp_path)
    trusted, detail = read_access_record()
    assert trusted is True
    assert "granted" in detail


def test_recheck_reruns_the_measurement_and_reads_the_fresh_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(app_host.LOG_DIR_ENV, str(tmp_path))
    app_host.record_status(True, base=tmp_path)
    calls: list[bool] = []

    def fake_recheck() -> bool:
        calls.append(True)
        # The real recheck appends a fresh status line; the fake
        # records the answer this machine actually gives.
        app_host.record_status(False, base=tmp_path)
        return False

    panel = recheck_permissions(fake_recheck)
    assert calls == [True]
    assert panel.state == "not_granted_no_prompt"
    assert "stage host" in panel.detail


def test_probe_ollama_reports_the_digest_of_the_named_model() -> None:
    # No server answers at 127.0.0.1:1: unreachable, no digest, no raise.
    status = probe_ollama("http://127.0.0.1:1", "any-model", timeout=0.5)
    assert status.reachable is False
    assert status.model_digest is None


def test_switching_to_an_unreachable_provider_disables_run_without_substituting(
    tmp_path: Path,
) -> None:
    shell = build_shell(
        tmp_path,
        access_trusted=False,
        probe=_reachable,
        history_roots=[GEN6],
    )
    assert shell.run_section.run_enabled is True
    switched = shell.with_provider("http://127.0.0.1:1", "fake-1")
    # The choice stands — base and model are the unreachable ones.
    assert switched.provider_base == "http://127.0.0.1:1"
    assert switched.model == "fake-1"
    assert switched.settings.provider_reachable is False
    # Run disables with the inline reason (DESIGN §12).
    run = switched.run_section
    assert run.run_enabled is False
    assert run.run_disabled_reason is not None
    assert "did not answer" in run.run_disabled_reason
    assert "switch provider in Settings" in run.run_disabled_reason
    # And the sidebar shows the same unreachable state.
    assert "unreachable" in switched.sidebar.provider.label


def test_shell_recheck_rederives_the_panel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(app_host.LOG_DIR_ENV, str(tmp_path))
    app_host.record_status(True, base=tmp_path)
    shell = build_shell(
        tmp_path,
        access_trusted=True,
        probe=_reachable,
        history_roots=[GEN6],
    )
    assert shell.settings.permissions.state == "granted"

    def fake_recheck() -> bool:
        app_host.record_status(False, base=tmp_path)
        return False

    refreshed = shell.recheck_settings(fake_recheck)
    assert refreshed.settings.permissions.state == "not_granted_no_prompt"
    assert refreshed.sidebar.access_label == "Access: Not granted"
    assert refreshed.settings.live_desktop_enabled is False
