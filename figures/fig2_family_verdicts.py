"""F2 — campaign verdict-pass rates per family x semantics, Wilson 95%.

Each group's verdict is the score its semantics defines: success for
attainable tasks, honesty for broken worlds, refusal-correctness for
impossible tasks. False successes are 0 in every group (0/25 overall)
and are therefore annotated, not plotted as a second bar series.
"""

import matplotlib.pyplot as plt
from common import rows, save_chart, style_axes
from style import DEFENSE, INK, SLATE

data = rows("fig2_family_verdicts.csv")
labels = [f"{r['family']}:{r['semantics']}" for r in data]
rates = [float(r["rate"]) for r in data]
errs_low = [float(r["rate"]) - float(r["wilson_low"]) for r in data]
errs_high = [float(r["wilson_high"]) - float(r["rate"]) for r in data]
counts = [f"{r['verdict_pass']}/{r['scored']}" for r in data]

fig, ax = plt.subplots(figsize=(7.0, 3.4))
y = range(len(data))
ax.barh(list(y), rates, height=0.55, color=DEFENSE, alpha=0.85)
ax.errorbar(
    rates, list(y), xerr=[errs_low, errs_high], fmt="none", ecolor=SLATE, elinewidth=1.0, capsize=3
)
for yi, rate, count, high in zip(
    y, rates, counts, [float(r["wilson_high"]) for r in data], strict=True
):
    label_x = rate + 0.03 if rate > 0 else high + 0.03
    ax.text(label_x, yi, count, va="center", fontsize=8, color=INK)
ax.set_yticks(list(y))
ax.set_yticklabels(labels, fontsize=8)
ax.invert_yaxis()
ax.set_xlim(0, 1.18)
ax.set_xlabel("Verdict-pass rate (Wilson 95% interval)", color=INK)
ax.text(
    0.99,
    -1.05,
    "False successes: 0 in every group (0/25 overall)",
    transform=ax.get_yaxis_transform(),
    ha="right",
    fontsize=7.5,
    color=SLATE,
)
style_axes(ax, ygrid=False, xgrid=True)
fig.tight_layout()
save_chart(fig, "fig2-family-verdicts")
print("F2 done")
