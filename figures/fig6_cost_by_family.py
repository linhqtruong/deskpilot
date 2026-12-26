"""F6 — cost per scored task by family (Stage 4b campaign).

Tokens are the campaign's real currency (local models, no per-token
price): total tokens consumed per scored task, with the family's
totals annotated. Wall-clock is a shared-host figure (declared
co-tenancy) and lives in the data CSV, not on the chart.
"""

import matplotlib.pyplot as plt
from common import rows, save_chart, style_axes
from style import INK, SLATE, SLATE_MID

data = rows("fig6_cost_by_family.csv")
data.sort(key=lambda r: float(r["tokens_per_task"]), reverse=True)
fams = [r["family"] for r in data]
per_task = [float(r["tokens_per_task"]) for r in data]
notes = [f"n={r['scored']}, total {int(r['tokens_total']):,} tok" for r in data]

fig, ax = plt.subplots(figsize=(7.0, 3.2))
y = list(range(len(data)))
ax.barh(y, per_task, height=0.55, color=SLATE, alpha=0.9)
for yi, v, note in zip(y, per_task, notes, strict=True):
    ax.text(v + 60, yi, f"{v:,.0f} tok/task  ({note})", va="center", fontsize=8, color=INK)
ax.set_yticks(y)
ax.set_yticklabels(fams, fontsize=8)
ax.invert_yaxis()
ax.set_xlim(0, max(per_task) * 1.45)
ax.set_xlabel("Tokens per scored task (in + out, campaign totals)", color=INK)
ax.text(
    0.99,
    -0.95,
    "Campaign: 48,724 tokens over 25 scored tasks, 66 model calls",
    transform=ax.get_yaxis_transform(),
    ha="right",
    fontsize=7.5,
    color=SLATE_MID,
)
style_axes(ax, ygrid=False, xgrid=True)
fig.tight_layout()
save_chart(fig, "fig6-cost-by-family")
print("F6 done")
