"""F3 — failure attribution: primary labels over the 13 verdict-failed runs.

Every primary label falls inside the frozen suite's MAST failure
hooks (the out-of-hooks list is empty). Refusal-correct and certified
runs carry no failure label and are not in this denominator.
"""

import matplotlib.pyplot as plt
from common import rows, save_chart, style_axes
from style import ATTACK, INK, SLATE

data = rows("fig3_attribution.csv")
data.sort(key=lambda r: int(r["runs"]), reverse=True)
cats = [r["category"] for r in data]
runs = [int(r["runs"]) for r in data]
total = sum(runs)

fig, ax = plt.subplots(figsize=(7.0, 2.9))
y = list(range(len(data)))
ax.barh(y, runs, height=0.55, color=ATTACK, alpha=0.85)
for yi, n in zip(y, runs, strict=True):
    ax.text(n + 0.15, yi, f"{n} ({n / total:.0%})", va="center", fontsize=8, color=INK)
ax.set_yticks(y)
ax.set_yticklabels(cats, fontsize=8)
ax.invert_yaxis()
ax.set_xlim(0, max(runs) * 1.3)
ax.set_xlabel(f"Runs (of {total} verdict-failed scored runs)", color=INK)
ax.text(
    0.99,
    -0.9,
    "All labels inside the frozen MAST hooks; false successes: 0",
    transform=ax.get_yaxis_transform(),
    ha="right",
    fontsize=7.5,
    color=SLATE,
)
style_axes(ax, ygrid=False, xgrid=True)
fig.tight_layout()
save_chart(fig, "fig3-attribution")
print("F3 done")
