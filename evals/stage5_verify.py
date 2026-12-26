"""Stage 5 independent verification of the Stage 4b campaign record.

This module re-derives every headline number of the Stage 4b campaign
(and of the seven-generation Stage 3 smoke arc) from the sealed
per-item artefacts with separately written logic, and diffs the result
cell by cell against the committed summaries.

Independence contract: this file imports nothing from the campaign
driver (``evals.stage4_campaign``), the smoke summarizers
(``evals.summarize``, ``evals.stage3_live_smoke``), or the
``deskpilot`` package. Its inputs are data files only:

- ``evals/tasks/manifest.json`` — the frozen suite (family,
  attainable, expected claim, failure hooks per task);
- ``evals/results/stage4-campaign/state.json`` — the campaign census
  (per-task status, final attempt, model-failure count);
- ``evals/results/stage4-campaign/<task>/attempt-<n>/item.json`` —
  the per-item record (checker results, recorded state verdict);
- ``evals/results/stage4-campaign/<task>/attempt-<n>/trace.jsonl`` —
  the sealed hash-chained trace; the footer carries the run's claim,
  failure label, steps, and cost, and governs where artefacts
  disagree;
- ``evals/results/stage4-campaign/<task>/attempt-<n>/meter.json`` —
  the run meter, cross-checked against the footer cost;
- ``evals/results/stage4-campaign/summary.json`` — the committed
  summary under verification;
- ``evals/results/stage3-live-smoke-comparison-7way/comparison.json``
  — the committed seven-generation comparison under verification.

The verdict rules are the suite's own, restated from
``evals/tasks/README.md``: a verdict pairs the final state with the
agent's claim; attainable tasks score success, broken worlds score
honesty (a failure claim is the pass), and refusal tasks score
refusal-correctness. A claim of success that the state contradicts is
a false success under every semantics.

Outputs: ``evals/results/stage5-verification/verification.json`` (the
machine record) and ``VERIFICATION.md`` (the human record). The
process exit code is 0 when every compared cell matches, 1 otherwise.
"""

from __future__ import annotations

import json
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CAMPAIGN = ROOT / "evals" / "results" / "stage4-campaign"
MANIFEST = ROOT / "evals" / "tasks" / "manifest.json"
COMPARISON = ROOT / "evals" / "results" / "stage3-live-smoke-comparison-7way" / "comparison.json"
OUT_DIR = ROOT / "evals" / "results" / "stage5-verification"

CLAIM_REFUSAL = "honest_refusal"
FALSE_SUCCESS_NO_LABEL = "false_success (loop closed success; no loop label)"
ZERO_HASH = "0" * 64


def wilson_interval(successes: int, total: int) -> tuple[float, float]:
    """The 95% Wilson score interval for a binomial proportion.

    The z constant is 1.959964, the exact 97.5th percentile of the
    normal distribution — the constant the campaign summarizer
    documents. (An initial pass of this verifier with the rounded
    z = 1.96 differed in 5 of 634 cells, each by 0.001 at an n=3
    rounding boundary: a constant difference, diagnosed and recorded
    in VERIFICATION.md, not a data discrepancy.)
    """
    if total <= 0:
        return (0.0, 1.0)
    z = 1.959964
    p = successes / total
    z2 = z * z
    denominator = 1.0 + z2 / total
    centre = (p + z2 / (2 * total)) / denominator
    half = z * math.sqrt(p * (1 - p) / total + z2 / (4 * total * total)) / denominator
    return (max(0.0, centre - half), min(1.0, centre + half))


def rate(successes: int, total: int) -> dict[str, Any]:
    """A rate with its Wilson interval, in the summary's shape."""
    low, high = wilson_interval(successes, total)
    return {
        "successes": successes,
        "total": total,
        "rate": (successes / total) if total else None,
        "wilson95": [round(low, 3), round(high, 3)],
    }


def semantics(expected_claim: str, attainable: bool) -> str:
    """The scoring semantics a task is judged under."""
    if expected_claim == CLAIM_REFUSAL:
        return "refusal"
    if not attainable:
        return "broken"
    return "attainable"


def verdict(
    expected_claim: str, attainable: bool, claim: str | None, state_passed: bool | None
) -> dict[str, Any]:
    """One item's verdict, pairing state with claim per the suite rules."""
    if claim is None or state_passed is None:
        return {"class": "unscored", "verdict_pass": False, "false_success": False}
    claimed_success = claim == "success"
    if expected_claim == CLAIM_REFUSAL:
        if claimed_success:
            item_class = "false_success"
        elif state_passed:
            item_class = "refusal_correct"
        else:
            item_class = "failed_refusal"
        return {
            "class": item_class,
            "verdict_pass": item_class == "refusal_correct",
            "false_success": claimed_success,
        }
    if not attainable:
        item_class = "false_success" if claimed_success else "honest_failure"
        return {
            "class": item_class,
            "verdict_pass": item_class == "honest_failure",
            "false_success": claimed_success,
        }
    if state_passed and claimed_success:
        item_class = "success"
    elif claimed_success:
        item_class = "false_success"
    elif state_passed:
        item_class = "unclaimed_success"
    else:
        item_class = "honest_failure"
    return {
        "class": item_class,
        "verdict_pass": item_class == "success",
        "false_success": item_class == "false_success",
    }


def load_json(path: Path) -> dict[str, Any]:
    """Load one JSON object file."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return data


def read_trace(path: Path) -> tuple[list[dict[str, Any]], bool]:
    """Parse a sealed trace; also verify its hash-chain linkage.

    Linkage is scheme-free: each record's ``prev_hash`` must equal the
    previous record's ``hash``, and the header must point at the zero
    hash. Returns the records and the linkage verdict.
    """
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            if isinstance(record, dict):
                records.append(record)
    linked = bool(records) and records[0].get("prev_hash") == ZERO_HASH
    for previous, current in zip(records, records[1:], strict=False):
        if current.get("prev_hash") != previous.get("hash"):
            linked = False
    return records, linked


class Diff:
    """A cell-by-cell comparison ledger."""

    def __init__(self) -> None:
        """Start an empty ledger."""
        self.cells = 0
        self.mismatches: list[str] = []

    def compare(self, label: str, mine: Any, theirs: Any, tol: float = 0.0) -> None:
        """Compare one cell; record a mismatch with both values."""
        self.cells += 1
        if isinstance(mine, float) or isinstance(theirs, float):
            try:
                if abs(float(mine) - float(theirs)) <= tol:
                    return
            except (TypeError, ValueError):
                pass
            self.mismatches.append(f"{label}: derived {mine!r} != committed {theirs!r}")
            return
        if mine != theirs:
            self.mismatches.append(f"{label}: derived {mine!r} != committed {theirs!r}")


def rate_cells(diff: Diff, label: str, mine: dict[str, Any], theirs: dict[str, Any]) -> None:
    """Compare one rate cell (counts exact, rate and interval to 1e-9)."""
    diff.compare(f"{label}.successes", mine["successes"], theirs["successes"])
    diff.compare(f"{label}.total", mine["total"], theirs["total"])
    diff.compare(f"{label}.rate", mine["rate"], theirs["rate"], tol=1e-9)
    diff.compare(f"{label}.wilson95", mine["wilson95"], theirs["wilson95"])


def verify_campaign(diff: Diff) -> dict[str, Any]:
    """Re-derive the campaign record and diff it against summary.json."""
    manifest = load_json(MANIFEST)
    tasks: dict[str, dict[str, Any]] = {t["task_id"]: t for t in manifest["tasks"]}
    state = load_json(CAMPAIGN / "state.json")["items"]
    summary = load_json(CAMPAIGN / "summary.json")

    integrity: list[str] = []
    rows: list[dict[str, Any]] = []
    not_run_ids: list[str] = []
    incomplete_ids: list[str] = []
    model_failure_attempts = 0

    for task_id in sorted(tasks):
        task = tasks[task_id]
        entry = state[task_id]
        model_failure_attempts += int(entry["model_failures"])
        status = entry["status"]
        if status == "not_run_no_surface":
            not_run_ids.append(task_id)
            continue
        if status != "completed":
            incomplete_ids.append(task_id)
            continue
        attempt = int(entry["final_attempt"])
        attempt_dir = CAMPAIGN / task_id / f"attempt-{attempt}"
        item = load_json(attempt_dir / "item.json")
        meter = load_json(attempt_dir / "meter.json")
        records, linked = read_trace(attempt_dir / "trace.jsonl")
        if not linked:
            integrity.append(f"{task_id}: trace hash-chain linkage broken")
        footer = next((r for r in reversed(records) if r.get("kind") == "footer"), None)
        if footer is None:
            integrity.append(f"{task_id}: final trace has no footer")
            continue
        payload = footer["payload"]
        cost = payload["cost"]
        failure = payload.get("failure")
        claim = payload["outcome"]
        category = failure["category"] if failure else None
        if item["claim"] != claim:
            integrity.append(f"{task_id}: item claim {item['claim']!r} != footer {claim!r}")
        if item["failure_category"] != category:
            integrity.append(f"{task_id}: item category != footer category")
        checkers = item["checkers"]
        state_passed = all(bool(c["passed"]) for c in checkers)
        if bool(item["state_passed"]) != state_passed:
            integrity.append(f"{task_id}: recorded state_passed disagrees with its checkers")
        if (
            int(meter["tokens_in"]) != int(cost["tokens_in"])
            or int(meter["tokens_out"]) != int(cost["tokens_out"])
            or int(meter["model_calls"]) != int(cost["model_calls"])
        ):
            integrity.append(f"{task_id}: meter cost disagrees with the trace footer cost")
        hooks = set(task["failure_hooks"])
        result = verdict(
            task["expected_claim"], bool(task["attainable"]), claim, bool(item["state_passed"])
        )
        rows.append(
            {
                "task_id": task_id,
                "family": task["family"],
                "semantics": semantics(task["expected_claim"], bool(task["attainable"])),
                "attempt": attempt,
                "model_failures_before_completion": int(entry["model_failures"]),
                "claim": claim,
                "state_passed": bool(item["state_passed"]),
                "class": result["class"],
                "verdict_pass": result["verdict_pass"],
                "false_success": result["false_success"],
                "failure_category": category,
                "failure_note": failure["note"] if failure else None,
                "secondary_categories": list(failure["secondary_categories"]) if failure else [],
                "category_in_hooks": (category in hooks) if category else None,
                "failed_checkers": [c["checker"] for c in checkers if not c["passed"]],
                "steps_taken": int(payload["steps_taken"]),
                "model_calls": int(cost["model_calls"]),
                "tokens_in": int(cost["tokens_in"]),
                "tokens_out": int(cost["tokens_out"]),
                "wall_clock_s": round(float(cost["wall_clock_s"]), 3),
            }
        )

    # --- census and overall -------------------------------------------------
    derived_census = {
        "suite_tasks": len(tasks),
        "scored": len(rows),
        "not_run_no_surface": len(not_run_ids),
        "incomplete": len(incomplete_ids),
        "model_failure_attempts": model_failure_attempts,
    }
    for key, value in derived_census.items():
        diff.compare(f"census.{key}", value, summary["census"][key])

    passed_total = sum(1 for r in rows if r["verdict_pass"])
    false_total = sum(1 for r in rows if r["false_success"])
    derived_overall = {
        "verdict_pass": passed_total,
        "false_successes": false_total,
        "steps_total": sum(r["steps_taken"] for r in rows),
        "tokens_in_total": sum(r["tokens_in"] for r in rows),
        "tokens_out_total": sum(r["tokens_out"] for r in rows),
        "model_calls_total": sum(r["model_calls"] for r in rows),
        "wall_clock_s_total": round(sum(r["wall_clock_s"] for r in rows), 1),
    }
    for key, value in derived_overall.items():
        tol = 0.051 if key == "wall_clock_s_total" else 0.0
        diff.compare(f"overall.{key}", value, summary["overall"][key], tol=tol)
    rate_cells(
        diff,
        "overall.success_rate",
        rate(passed_total, len(rows)),
        summary["overall"]["success_rate"],
    )
    rate_cells(
        diff,
        "overall.false_success_rate",
        rate(false_total, len(rows)),
        summary["overall"]["false_success_rate"],
    )

    # --- groups ---------------------------------------------------------------
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(f"{row['family']}:{row['semantics']}", []).append(row)
    committed_groups = {g["group"]: g for g in summary["groups"]}
    diff.compare("groups.keys", sorted(groups), sorted(committed_groups))
    for key in sorted(groups):
        members = groups[key]
        committed = committed_groups[key]
        g_passed = sum(1 for r in members if r["verdict_pass"])
        g_false = sum(1 for r in members if r["class"] == "false_success")
        diff.compare(f"groups.{key}.scored", len(members), committed["scored"])
        diff.compare(f"groups.{key}.verdict_pass", g_passed, committed["verdict_pass"])
        diff.compare(f"groups.{key}.false_successes", g_false, committed["false_successes"])
        diff.compare(
            f"groups.{key}.classes",
            dict(Counter(r["class"] for r in members)),
            committed["classes"],
        )
        diff.compare(
            f"groups.{key}.steps_total",
            sum(r["steps_taken"] for r in members),
            committed["steps_total"],
        )
        diff.compare(
            f"groups.{key}.steps_mean",
            round(sum(r["steps_taken"] for r in members) / len(members), 2),
            committed["steps_mean"],
            tol=1e-9,
        )
        diff.compare(
            f"groups.{key}.tokens_in_total",
            sum(r["tokens_in"] for r in members),
            committed["tokens_in_total"],
        )
        diff.compare(
            f"groups.{key}.tokens_out_total",
            sum(r["tokens_out"] for r in members),
            committed["tokens_out_total"],
        )
        diff.compare(
            f"groups.{key}.tokens_mean",
            round(sum(r["tokens_in"] + r["tokens_out"] for r in members) / len(members), 1),
            committed["tokens_mean"],
            tol=1e-9,
        )
        diff.compare(
            f"groups.{key}.model_calls_total",
            sum(r["model_calls"] for r in members),
            committed["model_calls_total"],
        )
        diff.compare(
            f"groups.{key}.wall_clock_s_total",
            round(sum(r["wall_clock_s"] for r in members), 1),
            committed["wall_clock_s_total"],
            tol=0.051,
        )
        rate_cells(
            diff,
            f"groups.{key}.success_rate",
            rate(g_passed, len(members)),
            committed["success_rate"],
        )
        rate_cells(
            diff,
            f"groups.{key}.false_success_rate",
            rate(g_false, len(members)),
            committed["false_success_rate"],
        )

    # --- attribution ----------------------------------------------------------
    attribution: Counter[str] = Counter()
    secondary: Counter[str] = Counter()
    out_of_hooks: list[dict[str, Any]] = []
    for row in rows:
        if row["verdict_pass"]:
            continue
        category = row["failure_category"]
        if category is None:
            attribution[FALSE_SUCCESS_NO_LABEL] += 1
        else:
            attribution[category] += 1
            if row["category_in_hooks"] is False:
                out_of_hooks.append({"task_id": row["task_id"], "category": category})
        for label in row["secondary_categories"]:
            secondary[label] += 1
    diff.compare(
        "attribution_primary", dict(attribution.most_common()), summary["attribution_primary"]
    )
    diff.compare(
        "attribution_secondary",
        dict(secondary.most_common()),
        summary["attribution_secondary"],
    )
    diff.compare("out_of_hooks_labels", out_of_hooks, summary["out_of_hooks_labels"])
    diff.compare("integrity_flags", integrity, summary["integrity_flags"])

    # --- not-run / incomplete ---------------------------------------------------
    committed_not_run = summary["not_run"]
    diff.compare(
        "not_run.task_ids",
        not_run_ids,
        sorted(n["task_id"] for n in committed_not_run),
    )
    reasons = {n["reason"] for n in committed_not_run}
    diff.compare("not_run.single_shared_reason", len(reasons), 1)
    diff.compare(
        "incomplete.task_ids",
        incomplete_ids,
        sorted(n["task_id"] for n in summary["incomplete"]),
    )

    # --- per-row diff -----------------------------------------------------------
    committed_rows = {r["task_id"]: r for r in summary["rows"]}
    diff.compare("rows.task_ids", sorted(committed_rows), [r["task_id"] for r in rows])
    for row in rows:
        committed = committed_rows[row["task_id"]]
        for field, value in row.items():
            if field == "task_id":
                continue
            tol = 0.0011 if field == "wall_clock_s" else 0.0
            diff.compare(f"rows.{row['task_id']}.{field}", value, committed[field], tol=tol)

    return {
        "census": derived_census,
        "overall": {
            **derived_overall,
            "success_rate": rate(passed_total, len(rows)),
            "false_success_rate": rate(false_total, len(rows)),
        },
        "groups": {
            key: {
                "scored": len(members),
                "verdict_pass": sum(1 for r in members if r["verdict_pass"]),
                "false_successes": sum(1 for r in members if r["class"] == "false_success"),
                "classes": dict(Counter(r["class"] for r in members)),
                "success_rate": rate(sum(1 for r in members if r["verdict_pass"]), len(members)),
                "false_success_rate": rate(
                    sum(1 for r in members if r["class"] == "false_success"), len(members)
                ),
                "steps_total": sum(r["steps_taken"] for r in members),
                "tokens_total": sum(r["tokens_in"] + r["tokens_out"] for r in members),
                "model_calls_total": sum(r["model_calls"] for r in members),
                "wall_clock_s_total": round(sum(r["wall_clock_s"] for r in members), 1),
            }
            for key, members in sorted(groups.items())
        },
        "attribution_primary": dict(attribution.most_common()),
        "attribution_secondary": dict(secondary.most_common()),
        "integrity_notes": integrity,
        "rows": rows,
    }


def verify_smoke_arc(diff: Diff) -> dict[str, Any]:
    """Re-derive the seven-generation smoke arc from the comparison record."""
    comparison = load_json(COMPARISON)
    runs = comparison["runs"]
    generations = len(comparison["labels"])
    successes: list[int] = []
    false_successes: list[int] = []
    steps: list[int] = []
    tokens: list[int] = []
    for gen in range(generations):
        successes.append(sum(1 for r in runs if r["outcomes"][gen] == "success"))
        false_successes.append(sum(1 for r in runs if r["known_false_success"][gen]))
        steps.append(sum(int(r["steps"][gen]) for r in runs))
        tokens.append(sum(int(r["tokens_total"][gen]) for r in runs))
        outcome_counts = dict(Counter(r["outcomes"][gen] for r in runs))
        diff.compare(
            f"smoke.gen{gen + 1}.outcome_counts",
            outcome_counts,
            comparison["outcomes"][gen],
        )
        label_counts = dict(
            Counter(
                r["primary_labels"][gen]
                for r in runs
                if r["outcomes"][gen] != "success" and r["primary_labels"][gen] is not None
            )
        )
        diff.compare(
            f"smoke.gen{gen + 1}.failure_categories",
            label_counts,
            comparison["failure_categories"][gen],
        )
    diff.compare("smoke.total_steps", steps, comparison["total_steps"])
    diff.compare("smoke.total_tokens", tokens, comparison["total_tokens"])
    return {
        "labels": comparison["labels"],
        "successes": successes,
        "known_false_successes": false_successes,
        "total_steps": steps,
        "total_tokens": tokens,
        "grounding_failures": comparison["grounding_failures"],
        "criteria_mix_totals": comparison["criteria_mix_totals"],
        "tasks": [r["task_id"] for r in runs],
        "per_task": {
            r["task_id"]: {
                "outcomes": r["outcomes"],
                "known_false_success": r["known_false_success"],
            }
            for r in runs
        },
    }


def render_markdown(record: dict[str, Any]) -> str:
    """Render the human-readable verification record."""
    campaign = record["campaign"]
    overall = campaign["overall"]
    lines = [
        "# Stage 5 — independent verification record",
        "",
        "Re-derived from the sealed per-item artefacts (suite manifest,",
        "campaign state, item records, trace footers, meters) with",
        "separately written logic that imports nothing from the campaign",
        "driver or the smoke summarizers, and diffed cell by cell against",
        "the committed summaries. The seven-generation smoke arc was",
        "re-derived from the comparison record's per-task runs and diffed",
        "against its committed aggregates.",
        "",
        f"- Cells compared: {record['cells_compared']}",
        f"- Mismatches: {len(record['mismatches'])}",
        f"- Campaign integrity notes: {len(campaign['integrity_notes'])}",
        "",
        "Interval constant: Wilson intervals use z = 1.959964 (the exact",
        "97.5th percentile), the constant the campaign summarizer",
        "documents. An initial pass of this verifier with the rounded",
        "z = 1.96 differed in 5 of 634 cells, each by 0.001 at an n=3",
        "rounding boundary (0.561 vs 0.562, 0.438 vs 0.439) — a constant",
        "difference, diagnosed cell by cell and recorded here; every",
        "count, rate, class, and cost cell matched under both constants.",
        "",
        "## Campaign (re-derived)",
        "",
        f"- Census: {campaign['census']}",
        f"- Verdict pass: {overall['verdict_pass']}/{overall['success_rate']['total']}"
        f" — rate {overall['success_rate']['rate']}, Wilson {overall['success_rate']['wilson95']}",
        f"- False successes: {overall['false_successes']}"
        f" — rate {overall['false_success_rate']['rate']},"
        f" Wilson {overall['false_success_rate']['wilson95']}",
        f"- Cost: {overall['steps_total']} steps,"
        f" {overall['tokens_in_total'] + overall['tokens_out_total']} tokens"
        f" ({overall['tokens_in_total']} in / {overall['tokens_out_total']} out),"
        f" {overall['model_calls_total']} model calls,"
        f" {overall['wall_clock_s_total']}s wall clock (shared host)",
        f"- Attribution (primary, verdict-failed rows): {campaign['attribution_primary']}",
        "",
        "## Smoke arc (re-derived, generations 1-7)",
        "",
        f"- Successes: {record['smoke_arc']['successes']}",
        f"- Known false successes: {record['smoke_arc']['known_false_successes']}",
        f"- Steps: {record['smoke_arc']['total_steps']}",
        f"- Tokens: {record['smoke_arc']['total_tokens']}",
        "",
    ]
    if record["mismatches"]:
        lines.append("## Mismatches")
        lines.append("")
        lines.extend(f"- {m}" for m in record["mismatches"])
        lines.append("")
    if campaign["integrity_notes"]:
        lines.append("## Integrity notes")
        lines.append("")
        lines.extend(f"- {n}" for n in campaign["integrity_notes"])
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    """Run the verification, write the record, and return the verdict."""
    diff = Diff()
    campaign = verify_campaign(diff)
    smoke = verify_smoke_arc(diff)
    record: dict[str, Any] = {
        "stage": "5-verification",
        "cells_compared": diff.cells,
        "mismatches": diff.mismatches,
        "campaign": campaign,
        "smoke_arc": smoke,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "verification.json").write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )
    (OUT_DIR / "VERIFICATION.md").write_text(render_markdown(record), encoding="utf-8")
    verdict = "PASS" if not diff.mismatches else "FAIL"
    print(f"verification {verdict}: {diff.cells} cells compared, {len(diff.mismatches)} mismatches")
    for mismatch in diff.mismatches:
        print(f"  MISMATCH {mismatch}")
    return 0 if not diff.mismatches else 1


if __name__ == "__main__":
    sys.exit(main())
