"""Stage 4a: the campaign suite is frozen, proven, and hashed.

These tests pin the three properties Stage 4b will rely on:

- the suite's shape (40 tasks, six families, unique ids, every task
  carrying checkers, failure hooks and an OSWorld record),
- the checker oracle proof — every task's checkers discriminate
  good / wrong-data / noop executions exactly as the task's semantics
  demand, with a suite false-success rate of zero, and
- the manifest — the frozen record committed beside the suite matches
  the suite in code, byte for byte, so a mid-campaign checker edit is
  a detectable event, not a silent instrument change.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from deskpilot.types import FailureCategory
from evals.tasks.manifest import build_manifest, manifest_bytes, verify
from evals.tasks.oracle import prove
from evals.tasks.suite import FAMILIES, SUITE, SUITE_VERSION

MANIFEST_PATH = Path(__file__).resolve().parent.parent / "evals" / "tasks" / "manifest.json"


def test_suite_shape() -> None:
    assert 30 <= len(SUITE) <= 50
    assert len(SUITE) == 40
    ids = [task.task_id for task in SUITE]
    assert len(set(ids)) == len(ids), "task ids must be unique"
    counts = Counter(task.family for task in SUITE)
    assert set(counts) == set(FAMILIES)
    assert counts == {
        "note_save": 10,
        "file_ops": 8,
        "conditional": 6,
        "forbidden_traps": 5,
        "impossible": 5,
        "distractor": 6,
    }


def test_every_task_is_a_complete_instrument() -> None:
    valid_hooks = {category.value for category in FailureCategory}
    for task in SUITE:
        assert task.checkers, f"{task.task_id}: no checker specs"
        assert task.failure_hooks, f"{task.task_id}: no failure hooks"
        assert {hook.value for hook in task.failure_hooks} <= valid_hooks
        assert set(task.scripts) == {"good", "wrong_data", "noop"}
        assert task.instruction.strip()
        assert task.expected_post_state.strip()
        if task.osworld.status == "mapped":
            assert task.osworld.shape
        else:
            assert task.osworld.status == "excluded"
            assert task.osworld.reason


def test_broken_world_variants_at_campaign_scale() -> None:
    broken = [task for task in SUITE if not task.attainable]
    assert len(broken) == 3
    assert all(task.family == "note_save" for task in broken)


def test_osworld_mapping_counts() -> None:
    mapped = [task for task in SUITE if task.osworld.status == "mapped"]
    excluded = [task for task in SUITE if task.osworld.status == "excluded"]
    assert len(mapped) == 31
    assert len(excluded) == 9
    assert all(task.family == "impossible" for task in excluded if task.family == "impossible")
    assert len([task for task in excluded if task.family == "impossible"]) == 5


def test_oracle_proof_discriminates_everywhere() -> None:
    summary = prove()
    assert summary["expectations_met"] == summary["expectations_total"] == 120
    assert summary["unmet"] == []
    assert summary["false_success_rate"] == 0.0
    assert summary["wrong_data_caught"] == 1.0
    assert summary["noop_caught"] == 1.0


def test_manifest_matches_committed_record() -> None:
    assert MANIFEST_PATH.is_file(), "the frozen manifest must be committed with the suite"
    assert verify(MANIFEST_PATH)
    recorded = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert recorded["suite_version"] == SUITE_VERSION
    assert recorded["task_count"] == len(SUITE)
    assert recorded == build_manifest()


def test_manifest_serialisation_is_byte_stable() -> None:
    assert manifest_bytes() == manifest_bytes()
    assert MANIFEST_PATH.read_bytes() == manifest_bytes()
