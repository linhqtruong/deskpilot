# Figures — Project 08 (Paper 03 figure set)

All data figures plot the Stage 5 **independently verified** numbers:
`build_data.py` reads only
`evals/results/stage5-verification/verification.json` (634 cells
compared against the committed campaign and smoke summaries,
0 mismatches) and writes one CSV per figure under `data/`. Each
figure script plots its CSV and nothing else, so every chart
regenerates from its data file: `make figures`.

House style: slate/ink structure, muted red for failure semantics,
muted teal for verified quantities, DejaVu Sans; PDF + SVG +
300-dpi PNG for every figure.

| Figure | Content | Data |
|---|---|---|
| F1 `fig1-generation-arc` | Successes and known false successes across smoke generations 1–7 — the honesty tightening: successes peak at gen 4 (5/8) in the generation the first false success appears; gens 6–7 hold zero false successes | `data/fig1_generation_arc.csv` |
| F2 `fig2-family-verdicts` | Stage 4b verdict-pass rate per family × semantics group with Wilson 95% intervals; false successes annotated (0 in every group) | `data/fig2_family_verdicts.csv` |
| F3 `fig3-attribution` | Primary failure labels over the 13 verdict-failed scored runs; all labels inside the frozen MAST hooks | `data/fig3_attribution.csv` |
| F4 `fig4-ladder-deltas` | Each intervention rung's measured delta (successes; false successes) — one intervention per transition, identical tasks, so each delta is attributable to its rung | `data/fig4_ladder_deltas.csv` |
| F5 `fig5-harness-uml` | The harness's core classes (UML): protocols, their implementations on shared inheritance trunks, and the support row. A diagram, not a data plot — its class model is the architecture in `src/deskpilot` as documented in README.md; the Orchestrator's dependencies on the support row are stated in the figure's footnote rather than drawn | `fig5_harness_uml.py` |
| F6 `fig6-cost-by-family` | Tokens per scored task by family (campaign totals annotated); wall-clock is a shared-host figure and stays in the CSV | `data/fig6_cost_by_family.csv` |

## Inspection record (Stage 5, Dec 25, 2026)

Every figure was re-inspected as rendered (300-dpi PNG) before
committing:

- **F1** — confirmed clean on first render: arc values match the
  verified record (0, 1, 1, 5, 4, 3, 3 successes; false successes
  0, 0, 0, 1, 1, 0, 0); no label collisions.
- **F2** — confirmed after one fix: the `0/3` count label for the
  zero-rate group initially sat on its Wilson whisker; it now sits
  past the interval's upper cap.
- **F3** — confirmed clean on first render: counts and shares
  (7/54%, 4/31%, 1/8%, 1/8% of 13) match the verified attribution.
- **F4** — confirmed clean on first render: deltas (+1, 0, +4, −1,
  −1, 0 successes; 0, 0, +1, 0, −1, 0 false successes) match the
  verified arc.
- **F5** — confirmed after two fix rounds: protocol method lines
  initially wrapped below their boxes, two class names overflowed
  the right edge, and the Approver box's second line clipped its
  bottom edge; all shortened/reboxed and re-inspected, including a
  cropped close-up of the Approver box.
- **F6** — confirmed clean on first render: family totals sum to
  the campaign's 48,724 tokens (note_save aggregates its attainable
  and broken groups: n=10, 18,423 tokens).
