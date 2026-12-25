"""Tests for the app host's status contract (no real TCC calls)."""

import json
from pathlib import Path

import pytest

from deskpilot import app_host


def _only_record(root: Path) -> dict[str, object]:
    lines = app_host.status_path(root).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    return json.loads(lines[0])


def test_record_status_appends_json_line(tmp_path: Path) -> None:
    path = app_host.record_status(True, root=tmp_path)
    assert path == tmp_path / "app" / "host_status.jsonl"
    record = _only_record(tmp_path)
    assert record["trusted"] is True
    assert record["bundle_id"] == app_host.BUNDLE_ID
    assert isinstance(record["pid"], int)
    assert isinstance(record["timestamp"], str)


def test_record_status_appends_rather_than_overwrites(tmp_path: Path) -> None:
    app_host.record_status(False, root=tmp_path)
    app_host.record_status(True, root=tmp_path)
    lines = app_host.status_path(tmp_path).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2


def test_bundle_id_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DESKPILOT_BUNDLE_ID", "com.example.override")
    assert app_host.bundle_id() == "com.example.override"


def test_project_root_env_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DESKPILOT_PROJECT_ROOT", str(tmp_path))
    assert app_host.project_root() == tmp_path


def test_main_trusted_exits_zero(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DESKPILOT_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(app_host, "request_trust", lambda: True)
    assert app_host.main() == 0
    assert _only_record(tmp_path)["trusted"] is True


def test_main_untrusted_dwells_and_exits_three(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DESKPILOT_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(app_host, "request_trust", lambda: False)
    monkeypatch.setattr(app_host, "_UNTRUSTED_DWELL_SECONDS", 0.0)
    assert app_host.main() == 3
    assert _only_record(tmp_path)["trusted"] is False
