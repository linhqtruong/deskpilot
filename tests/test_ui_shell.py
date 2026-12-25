"""U1 acceptance (shell side): sidebar status, idle Run, History.

The shell is derived from the host status log, an injected
provider probe (fake here; the probe is the shell's only network)
and the real recorded traces of the generation-6 suite.
"""

from collections.abc import Callable
from pathlib import Path

import pytest

from deskpilot import app_host
from deskpilot.ui_shell import (
    DEFAULT_POSTURE_LINE,
    HISTORY_EMPTY_TEXT,
    ProviderStatus,
    ShellState,
    build_shell,
    probe_ollama,
)

RESULTS = Path(__file__).resolve().parents[1] / "evals" / "results"
GEN6 = RESULTS / "stage3-live-smoke-steering"


def _reachable() -> ProviderStatus:
    return ProviderStatus(
        reachable=True,
        label="Provider: fake-1 @ fake-host",
        detail="fake probe: reachable",
    )


def _unreachable() -> ProviderStatus:
    return ProviderStatus(
        reachable=False,
        label="Provider: unreachable — fake-1 @ fake-host",
        detail="fake probe: did not answer",
    )


def _shell(
    tmp_path: Path,
    *,
    access_trusted: bool | None = False,
    probe: Callable[[], ProviderStatus] = _reachable,
    history_roots: list[Path] | None = None,
) -> ShellState:
    return build_shell(
        tmp_path,
        access_trusted=access_trusted,
        probe=probe,
        history_roots=history_roots if history_roots is not None else [GEN6],
    )


def test_sidebar_status_lines(tmp_path: Path) -> None:
    shell = _shell(tmp_path)
    assert shell.sidebar.access_label == "Access: Not granted"
    assert shell.sidebar.provider.label == "Provider: fake-1 @ fake-host"
    assert shell.sections == ("Run", "History", "Settings")


def test_run_section_idle_state_enabled_when_provider_answers(
    tmp_path: Path,
) -> None:
    shell = _shell(tmp_path)
    run = shell.run_section
    assert run.mode_line == "Practice desktop — Accessibility not granted"
    assert run.run_enabled is True
    assert run.run_disabled_reason is None
    assert run.posture_line == DEFAULT_POSTURE_LINE
    assert len(run.recent) == 3
    assert shell.history_empty_text is None


def test_run_section_disabled_with_reason_when_provider_unreachable(
    tmp_path: Path,
) -> None:
    shell = _shell(tmp_path, probe=_unreachable)
    run = shell.run_section
    assert run.run_enabled is False
    assert run.run_disabled_reason is not None
    assert "did not answer" in run.run_disabled_reason


def test_run_section_mode_line_when_granted(tmp_path: Path) -> None:
    shell = _shell(tmp_path, access_trusted=True)
    assert shell.sidebar.access_label == "Access: Granted"
    assert shell.run_section.mode_line == "Live desktop"


def test_provider_unreachable_is_a_shown_state(tmp_path: Path) -> None:
    shell = _shell(tmp_path, probe=_unreachable)
    assert shell.sidebar.provider.reachable is False
    assert "unreachable" in shell.sidebar.provider.label
    assert shell.run_section.provider_label == shell.sidebar.provider.label


def test_history_selection_shows_the_refusal(tmp_path: Path) -> None:
    shell = _shell(tmp_path)
    broken = next(
        entry for entry in shell.history.entries if entry.label == "smoke-note-save-broken"
    )
    detail = shell.select(broken)
    assert "Not certified — Refused" in detail.detail_text
    assert "Finish gate REFUSED" in detail.detail_text
    assert "no saved document is recorded" in detail.detail_text
    assert "Integrity: OK" in detail.detail_text


def test_history_selection_quarantines_an_integrity_failure(
    tmp_path: Path,
) -> None:
    import json
    import shutil

    run_dir = tmp_path / "runs" / "smoke-note-save-broken"
    shutil.copytree(GEN6 / "smoke-note-save-broken", run_dir)
    trace_path = run_dir / "trace.jsonl"
    lines = trace_path.read_text(encoding="utf-8").splitlines()
    envelope = json.loads(lines[0])
    envelope["payload"]["instruction"] = "rewritten history"
    lines[0] = json.dumps(envelope)
    trace_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    shell = _shell(tmp_path, history_roots=[tmp_path / "runs"])
    (entry,) = shell.history.entries
    detail = shell.select(entry)
    assert detail.detail_text.startswith("Integrity check failed")
    assert "rewritten history" not in detail.detail_text
    assert "hello from stage 3" not in detail.detail_text


def test_empty_history_state(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    shell = _shell(tmp_path, history_roots=[empty])
    assert shell.history.entries == ()
    assert shell.history_empty_text == HISTORY_EMPTY_TEXT
    assert shell.run_section.recent == ()


def test_access_falls_back_to_the_status_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(app_host.LOG_DIR_ENV, str(tmp_path))
    app_host.record_status(True, base=tmp_path)
    shell = build_shell(
        tmp_path,
        access_trusted=None,
        probe=_reachable,
        history_roots=[GEN6],
    )
    assert shell.sidebar.access_label == "Access: Granted"
    assert "Last host check" in shell.sidebar.access_detail


def test_probe_ollama_reports_unreachable_without_raising() -> None:
    status = probe_ollama("http://127.0.0.1:1", "any-model", timeout=0.5)
    assert status.reachable is False
    assert "unreachable" in status.label


def test_settings_lines_carry_the_live_status(tmp_path: Path) -> None:
    shell = _shell(tmp_path)
    joined = "\n".join(shell.settings_lines)
    # The U4 surface: provider/model, posture, data, permissions.
    assert "Status: reachable — fake probe: reachable" in joined
    assert "Approvals: irreversible + external" in joined
    assert "No telemetry" in joined
    assert "Not granted — no prompt available" in joined
    assert "ad-hoc signed" in joined
    assert shell.settings.permissions.state == "not_granted_no_prompt"
    assert shell.run_section.posture_line == shell.settings.posture_line
