"""F1 — the generation arc: successes and known false successes, gens 1-7.

The honesty tightening in one picture: raw successes peak at
generation 4 (5 of 8) in the same generation the first known false
success appears; the ladder then trades headline successes for
certified ones, and generations 6-7 hold zero false successes.
"""

import matplotlib.pyplot as plt
from common import rows, save_chart, style_axes
from style import ATTACK, DEFENSE, INK

data = rows("fig1_generation_arc.csv")
gens = [int(r["gen"]) for r in data]
succ = [int(r["successes"]) for r in data]
false_s = [int(r["known_false_successes"]) for r in data]
short = [
    "1\nblunt loop",
    "2\nverifier\nview",
    "3\nrole-aware\ngrounder",
    "4\nshared\nresolution",
    "5\ngate form\nfloor",
    "6\ncriteria\nsteering",
    "7\nplan\nvalidation",
]

fig, ax = plt.subplots(figsize=(7.0, 3.6))
ax.plot(gens, succ, "-o", color=DEFENSE, lw=1.6, ms=5, label="Successes (of 8 tasks)")
ax.plot(gens, false_s, "-s", color=ATTACK, lw=1.6, ms=5, label="Known false successes")
for x, y in zip(gens, succ, strict=True):
    ax.annotate(
        str(y),
        (x, y),
        textcoords="offset points",
        xytext=(0, 7),
        ha="center",
        fontsize=8,
        color=DEFENSE,
        fontweight="bold",
    )
for x, y in zip(gens, false_s, strict=True):
    ax.annotate(
        str(y),
        (x, y),
        textcoords="offset points",
        xytext=(0, -13),
        ha="center",
        fontsize=8,
        color=ATTACK,
        fontweight="bold",
    )
ax.set_xticks(gens)
ax.set_xticklabels(short, fontsize=7)
ax.set_ylim(-0.6, 6.4)
ax.set_yticks(range(0, 7))
ax.set_ylabel("Runs (of 8 smoke tasks)", color=INK)
ax.set_xlabel("Generation (identical 8 tasks, qwen3-vl:8b-instruct, temp 0)", color=INK)
ax.legend(loc="upper left", fontsize=7.5, frameon=False)
style_axes(ax)
fig.tight_layout()
save_chart(fig, "fig1-generation-arc")
print("F1 done")
