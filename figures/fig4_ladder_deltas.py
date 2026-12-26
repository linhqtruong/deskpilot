"""F4 — the intervention ladder: each rung's measured delta.

One intervention per generation transition, identical 8 tasks, so
each delta is attributable to that rung alone. Success deltas are
signed honestly: rungs 5 and 6 *reduce* headline successes — that is
the gate refusing, and the planner being steered off, runs that
generation 4 had counted. The false-success delta is the rung's
effect on the safety row.
"""

import matplotlib.pyplot as plt
import numpy as np
from common import rows, save_chart, style_axes
from style import ATTACK, DEFENSE, GRAY_LINE, INK

data = rows("fig4_ladder_deltas.csv")
names = [
    "G1->G2\nverifier view",
    "G2->G3\ngrounder",
    "G3->G4\nresolution",
    "G4->G5\nform floor",
    "G5->G6\nsteering",
    "G6->G7\nvalidation",
]
ds = [int(r["delta_successes"]) for r in data]
df = [int(r["delta_false_successes"]) for r in data]

fig, axes = plt.subplots(2, 1, figsize=(7.0, 4.0), sharex=True)
x = np.arange(len(data))
axes[0].bar(x, ds, width=0.55, color=DEFENSE, alpha=0.85)
axes[0].axhline(0, color=GRAY_LINE, lw=0.8)
for xi, v in zip(x, ds, strict=True):
    axes[0].annotate(
        f"{v:+d}",
        (xi, v),
        textcoords="offset points",
        xytext=(0, 4 if v >= 0 else -11),
        ha="center",
        fontsize=8,
        color=INK,
    )
axes[0].set_ylabel("Delta successes", color=INK)
axes[0].set_ylim(-2.2, 5.2)
style_axes(axes[0])
axes[1].bar(x, df, width=0.55, color=ATTACK, alpha=0.85)
axes[1].axhline(0, color=GRAY_LINE, lw=0.8)
for xi, v in zip(x, df, strict=True):
    axes[1].annotate(
        f"{v:+d}",
        (xi, v),
        textcoords="offset points",
        xytext=(0, 4 if v >= 0 else -11),
        ha="center",
        fontsize=8,
        color=INK,
    )
axes[1].set_ylabel("Delta false\nsuccesses", color=INK)
axes[1].set_ylim(-1.7, 1.7)
axes[1].set_xticks(x)
axes[1].set_xticklabels(names, fontsize=7)
style_axes(axes[1])
fig.tight_layout()
save_chart(fig, "fig4-ladder-deltas")
print("F4 done")
