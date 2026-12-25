"""The frozen suite manifest: the suite as data, hashed.

The manifest is the campaign's contract. It serialises every task's
frozen definition — instruction, constraints, checker specs, expected
post-state, failure hooks, OSWorld mapping — into canonical JSON and
hashes it. Stage 4b loads the manifest before any run and refuses to
start if the suite in code no longer matches the frozen hash: a
checker edited mid-campaign is a different instrument, and the
campaign's numbers must never silently mix two instruments.

Regenerate (only with a version bump in :mod:`evals.tasks.suite`)::

    python -m evals.tasks.manifest --write evals/tasks/manifest.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING

from evals.tasks.suite import SUITE, SUITE_VERSION

if TYPE_CHECKING:
    from collections.abc import Sequence


def build_manifest() -> dict[str, object]:
    """Build the manifest dict from the suite in code."""
    tasks = [task.to_record() for task in SUITE]
    canonical = json.dumps(tasks, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {
        "suite_version": SUITE_VERSION,
        "task_count": len(tasks),
        "tasks_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "tasks": tasks,
    }


def manifest_bytes() -> bytes:
    """The manifest's canonical serialisation, byte-stable across runs."""
    return (json.dumps(build_manifest(), indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def verify(path: Path) -> bool:
    """Whether the manifest at ``path`` matches the suite in code exactly."""
    try:
        recorded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return bool(recorded == build_manifest())


def main(argv: Sequence[str] | None = None) -> int:
    """Write or verify the manifest, per the flags given."""
    parser = argparse.ArgumentParser(
        prog="evals.tasks.manifest",
        description="Write or verify the frozen campaign suite manifest.",
    )
    parser.add_argument("--write", type=Path, default=None, help="write the manifest here")
    parser.add_argument("--verify", type=Path, default=None, help="verify this manifest")
    args = parser.parse_args(argv)
    if args.write is not None:
        args.write.write_bytes(manifest_bytes())
        manifest = build_manifest()
        print(
            f"manifest written: {manifest['task_count']} tasks, sha256 {manifest['tasks_sha256']}"
        )
        return 0
    if args.verify is not None:
        ok = verify(args.verify)
        print(f"manifest {'matches' if ok else 'DOES NOT MATCH'} the suite in code")
        return 0 if ok else 1
    parser.error("one of --write or --verify is required")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
