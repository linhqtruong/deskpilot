"""Build (or verify) the Paper 03 paper-data export bundle.

The bundle lives at ``exports/1.0.0-paper-data/`` and gathers the
complete evaluation record Paper 03 is written from: the frozen task
suite and its oracle proof, the Stage 4b campaign record (summaries,
state, and every scored item's sealed artefacts), the seven Stage 3
smoke-generation records, the Stage 5 independent verification
record, and the figure set with its data.

Usage:
    python3 tools/build_export.py           # (re)build the bundle
    python3 tools/build_export.py --verify  # check it against its manifest

The manifest (``manifest.json`` in the bundle root) records the
sha256 and byte size of every bundled file; ``--verify`` recomputes
them and fails on any difference. Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPORT = ROOT / "exports" / "1.0.0-paper-data"
RESULTS = ROOT / "evals" / "results"

SUITE_FILES = [
    "__init__.py",
    "README.md",
    "checkers.py",
    "manifest.json",
    "manifest.py",
    "oracle.py",
    "oracle_proof.json",
    "suite.py",
    "world.py",
]
CAMPAIGN_FILES = ["SUMMARY.md", "summary.json", "campaign.json", "state.json", "campaign.log"]


def sha256_of(path: Path) -> str:
    """The sha256 hex digest of one file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_file(source: Path, target: Path) -> None:
    """Copy one file, creating parent directories."""
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def copy_tree(source: Path, target: Path) -> None:
    """Copy a directory tree, skipping bytecode caches."""
    for path in sorted(source.rglob("*")):
        if "__pycache__" in path.parts or path.is_dir():
            continue
        copy_file(path, target / path.relative_to(source))


def build() -> dict[str, object]:
    """Assemble the bundle and its manifest; return the manifest."""
    if EXPORT.exists():
        shutil.rmtree(EXPORT)
    EXPORT.mkdir(parents=True)

    for name in SUITE_FILES:
        copy_file(ROOT / "evals" / "tasks" / name, EXPORT / "suite" / name)
    for name in ["SUMMARY.md", "summary.json"]:
        copy_file(
            RESULTS / "stage4a-oracle-proof" / name, EXPORT / "suite" / "oracle-proof" / name
        )

    campaign_source = RESULTS / "stage4-campaign"
    for name in CAMPAIGN_FILES:
        copy_file(campaign_source / name, EXPORT / "campaign" / name)
    for task_dir in sorted(campaign_source.iterdir()):
        if task_dir.is_dir():
            copy_tree(task_dir, EXPORT / "campaign" / task_dir.name)

    for smoke_dir in sorted(RESULTS.glob("stage3*")):
        if smoke_dir.is_dir():
            copy_tree(smoke_dir, EXPORT / "smoke" / smoke_dir.name)

    for name in ["verification.json", "VERIFICATION.md"]:
        copy_file(
            RESULTS / "stage5-verification" / name, EXPORT / "verification" / name
        )

    figures = ROOT / "figures"
    for pattern in ["fig*.pdf", "fig*.png", "fig*.svg"]:
        for path in sorted(figures.glob(pattern)):
            copy_file(path, EXPORT / "figures" / path.name)
    copy_tree(figures / "data", EXPORT / "figures" / "data")
    copy_file(figures / "FIGURES.md", EXPORT / "figures" / "FIGURES.md")

    copy_file(ROOT / "tools" / "export_provenance.md", EXPORT / "provenance" / "README.md")

    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    ).stdout.strip()
    entries = []
    for path in sorted(EXPORT.rglob("*")):
        if path.is_dir() or path.name == "manifest.json":
            continue
        entries.append(
            {
                "path": path.relative_to(EXPORT).as_posix(),
                "sha256": sha256_of(path),
                "bytes": path.stat().st_size,
            }
        )
    manifest: dict[str, object] = {
        "export": "1.0.0-paper-data",
        "project": "08-automation-agent (DeskPilot)",
        "repository_head_at_build": head or "unknown",
        "file_count": len(entries),
        "total_bytes": sum(int(e["bytes"]) for e in entries),
        "files": entries,
    }
    (EXPORT / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def verify() -> list[str]:
    """Recompute the bundle against its manifest; return any problems."""
    manifest = json.loads((EXPORT / "manifest.json").read_text(encoding="utf-8"))
    problems: list[str] = []
    recorded = {entry["path"]: entry for entry in manifest["files"]}
    for relative, entry in recorded.items():
        path = EXPORT / relative
        if not path.exists():
            problems.append(f"missing: {relative}")
            continue
        if path.stat().st_size != entry["bytes"]:
            problems.append(f"size differs: {relative}")
        elif sha256_of(path) != entry["sha256"]:
            problems.append(f"sha256 differs: {relative}")
    for path in sorted(EXPORT.rglob("*")):
        if path.is_dir() or path.name == "manifest.json":
            continue
        if path.relative_to(EXPORT).as_posix() not in recorded:
            problems.append(f"unrecorded file: {path.relative_to(EXPORT).as_posix()}")
    return problems


def main() -> int:
    """Build or verify the export bundle."""
    if "--verify" in sys.argv:
        problems = verify()
        if problems:
            print(f"export verification FAIL ({len(problems)} problems)")
            for problem in problems:
                print(f"  {problem}")
            return 1
        manifest = json.loads((EXPORT / "manifest.json").read_text(encoding="utf-8"))
        print(
            f"export verification PASS: {manifest['file_count']} files, "
            f"{manifest['total_bytes']} bytes, all hashes match"
        )
        return 0
    manifest = build()
    problems = verify()
    print(
        f"export built: {manifest['file_count']} files, {manifest['total_bytes']} bytes "
        f"at {EXPORT}"
    )
    if problems:
        print(f"post-build verification FAIL: {problems}")
        return 1
    print("post-build verification PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
