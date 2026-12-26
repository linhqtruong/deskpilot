"""Build the F1-F6 figure-data CSVs from the Stage 5 verification record.

Source (one only): ``evals/results/stage5-verification/verification.json``
— the independent re-derivation of the Stage 4b campaign and the
seven-generation smoke arc (634 cells compared against the committed
summaries, 0 mismatches). Figures therefore plot verified numbers,
not the campaign summarizer's output.

Outputs: one CSV per figure under ``figures/data/`` plus
``figure_data.json`` with the provenance. Nothing here calls a model.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
VERIFICATION = ROOT / "evals" / "results" / "stage5-verification" / "verification.json"
DATA = Path(__file__).resolve().parent / "data"

# The intervention each generation transition applied, keyed by the
# comparison record's own generation labels (from_gen -> intervention).
RUNGS = {
    "original smoke": "Verifier evidence view +\ncapability declaration",
    "post-intervention": "Role-aware grounder",
    "post-grounder-fix": "Shared resolution service\n(grounder + finish gate)",
    "post-resolution-unification": "Finish-gate sufficiency rule\n(positive-criterion floor)",
    "post-criteria-sufficiency": "Durable-effect criteria\nsteering (saved-value criteria)",
    "post-criteria-steering": "Plan-time criteria validation",
}


def write_csv(name: str, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA / name).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    record = json.loads(VERIFICATION.read_text(encoding="utf-8"))
    campaign = record["campaign"]
    arc = record["smoke_arc"]

    # F1 — the generation arc.
    write_csv(
        "fig1_generation_arc.csv",
        [
            "gen",
            "label",
            "successes",
            "known_false_successes",
            "steps",
            "tokens",
            "grounding_failures",
        ],
        [
            {
                "gen": i + 1,
                "label": arc["labels"][i],
                "successes": arc["successes"][i],
                "known_false_successes": arc["known_false_successes"][i],
                "steps": arc["total_steps"][i],
                "tokens": arc["total_tokens"][i],
                "grounding_failures": arc["grounding_failures"][i],
            }
            for i in range(len(arc["labels"]))
        ],
    )

    # F2 — campaign verdicts per family x semantics group.
    write_csv(
        "fig2_family_verdicts.csv",
        [
            "group",
            "family",
            "semantics",
            "scored",
            "verdict_pass",
            "rate",
            "wilson_low",
            "wilson_high",
            "false_successes",
        ],
        [
            {
                "group": key,
                "family": key.split(":")[0],
                "semantics": key.split(":")[1],
                "scored": group["scored"],
                "verdict_pass": group["verdict_pass"],
                "rate": group["success_rate"]["rate"],
                "wilson_low": group["success_rate"]["wilson95"][0],
                "wilson_high": group["success_rate"]["wilson95"][1],
                "false_successes": group["false_successes"],
            }
            for key, group in campaign["groups"].items()
        ],
    )

    # F3 — failure attribution over the verdict-failed rows.
    total_failed = sum(campaign["attribution_primary"].values())
    write_csv(
        "fig3_attribution.csv",
        ["category", "runs", "share_of_verdict_failures"],
        [
            {
                "category": category,
                "runs": count,
                "share_of_verdict_failures": round(count / total_failed, 3),
            }
            for category, count in campaign["attribution_primary"].items()
        ],
    )

    # F4 — the intervention ladder's measured deltas (computed from the arc).
    ladder_rows = []
    for i in range(len(arc["labels"]) - 1):
        ladder_rows.append(
            {
                "transition": f"gen {i + 1} -> gen {i + 2}",
                "intervention": RUNGS[arc["labels"][i]].replace("\n", " "),
                "delta_successes": arc["successes"][i + 1] - arc["successes"][i],
                "delta_false_successes": arc["known_false_successes"][i + 1]
                - arc["known_false_successes"][i],
                "delta_steps": arc["total_steps"][i + 1] - arc["total_steps"][i],
                "delta_tokens": arc["total_tokens"][i + 1] - arc["total_tokens"][i],
                "delta_grounding_failures": arc["grounding_failures"][i + 1]
                - arc["grounding_failures"][i],
            }
        )
    write_csv(
        "fig4_ladder_deltas.csv",
        [
            "transition",
            "intervention",
            "delta_successes",
            "delta_false_successes",
            "delta_steps",
            "delta_tokens",
            "delta_grounding_failures",
        ],
        ladder_rows,
    )

    # F6 — cost per scored task by family (semantics groups aggregated).
    families: dict[str, dict[str, int]] = {}
    for key, group in campaign["groups"].items():
        family = key.split(":")[0]
        acc = families.setdefault(
            family,
            {
                "scored": 0,
                "steps_total": 0,
                "tokens_total": 0,
                "model_calls_total": 0,
                "wall_clock_s_total": 0,
            },
        )
        acc["scored"] += group["scored"]
        acc["steps_total"] += group["steps_total"]
        acc["tokens_total"] += group["tokens_total"]
        acc["model_calls_total"] += group["model_calls_total"]
        acc["wall_clock_s_total"] += group["wall_clock_s_total"]
    write_csv(
        "fig6_cost_by_family.csv",
        [
            "family",
            "scored",
            "steps_total",
            "tokens_total",
            "tokens_per_task",
            "steps_per_task",
            "model_calls_total",
            "wall_clock_s_total",
        ],
        [
            {
                "family": family,
                "scored": acc["scored"],
                "steps_total": acc["steps_total"],
                "tokens_total": acc["tokens_total"],
                "tokens_per_task": round(acc["tokens_total"] / acc["scored"], 1),
                "steps_per_task": round(acc["steps_total"] / acc["scored"], 2),
                "model_calls_total": acc["model_calls_total"],
                "wall_clock_s_total": acc["wall_clock_s_total"],
            }
            for family, acc in sorted(families.items())
        ],
    )

    provenance = {
        "source": "evals/results/stage5-verification/verification.json",
        "verification": "634 cells compared, 0 mismatches (Stage 5 record)",
        "campaign_overall": campaign["overall"],
        "notes": [
            "F5 (harness UML) is a diagram: its class model is the "
            "architecture in src/deskpilot as documented in README.md "
            "(Core classes / Stage 3 implementations); it plots no data.",
            "Wall-clock figures are shared-host figures (declared "
            "co-tenancy with project 10's bake-off on the M2).",
        ],
    }
    (DATA / "figure_data.json").write_text(
        json.dumps(provenance, indent=2) + "\n", encoding="utf-8"
    )
    print("figure data written:", sorted(p.name for p in DATA.iterdir()))


if __name__ == "__main__":
    main()
