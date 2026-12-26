"""F5 — the DeskPilot harness: core classes (UML class diagram).

The Stage 3 implementation's load-bearing classes, as documented in
README.md ("Core classes" and "The Stage 3 implementations behind
those interfaces") and present in src/deskpilot. Protocols are the
seams the loop is wired against; implementations sit beneath their
protocol on a shared inheritance trunk. Support classes (perception,
ledger, progress, trace, providers) form the bottom row; the
Orchestrator's dependencies on them are stated in the footnote
rather than drawn, to keep the diagram readable.
"""

from style import (
    DEFENSE_BG,
    GRAY_FILL,
    INK,
    SLATE,
    SLATE_MID,
    WHITE,
    arrow,
    box,
    label,
    new_fig,
    save,
)

W, H = 7.0, 6.5
fig, ax = new_fig(W, H)

label(ax, W / 2, 6.34, "DeskPilot harness — core classes", size=9.5, weight="bold")

COL_X = [0.05, 1.465, 2.88, 4.295, 5.71]
COL_W = 1.28


def class_box(x, y, w, h, name, lines, stereo=None, face=WHITE, name_size=7.2):
    box(ax, x, y, w, h, face=face, edge=SLATE, lw=0.9)
    cy = y + h
    if stereo:
        label(ax, x + w / 2, cy - 0.11, stereo, size=5.8, color=SLATE_MID)
        cy -= 0.13
    label(ax, x + w / 2, cy - 0.13, name, size=name_size, weight="bold")
    ly = cy - 0.27
    ax.plot([x + 0.05, x + w - 0.05], [ly + 0.075, ly + 0.075], color=SLATE_MID, lw=0.5)
    for line in lines:
        label(ax, x + 0.07, ly, line, size=6.1, color=INK, ha="left")
        ly -= 0.145


# --- Orchestrator -----------------------------------------------------------
class_box(
    2.50,
    5.52,
    2.00,
    0.56,
    "Orchestrator",
    ["run(task) -> Outcome", "plan validation + finish gate"],
    name_size=8,
)

# dependency bus into the protocol row
ax.plot([COL_X[0] + COL_W / 2, COL_X[4] + COL_W / 2], [5.38, 5.38], color=SLATE_MID, lw=0.9)
ax.plot([3.50, 3.50], [5.38, 5.52], color=SLATE_MID, lw=0.9)
for x in COL_X:
    arrow(ax, (x + COL_W / 2, 5.38), (x + COL_W / 2, 5.26), color=SLATE_MID, lw=0.9, ms=7)
label(ax, 6.42, 5.42, "depends on", size=6.0, color=SLATE_MID, ha="right")

# --- protocol row -------------------------------------------------------------
PROTOCOLS = [
    ("Planner", ["decompose() -> Plan"]),
    ("Grounder", ["resolve() -> Target"]),
    ("Verifier", ["verify() -> Verdict"]),
    ("ActionExecutor", ["execute() -> Result"]),
    ("SafetyGate", ["classify() -> Risk"]),
]
for x, (name, lines) in zip(COL_X, PROTOCOLS, strict=True):
    class_box(
        x, 4.72, COL_W, 0.52, name, lines, stereo="<<protocol>>", face=GRAY_FILL, name_size=7.4
    )

# --- implementations, on shared inheritance trunks ----------------------------
IMPLS = [
    [("ModelPlanner", "model-backed; steering"), ("ScriptedPlanner", "deterministic plans")],
    [
        ("LayeredGrounder", "AX first, vision on miss"),
        ("AXGrounder", "title -> role resolution"),
        ("VisionGrounder", "screenshot ground()"),
    ],
    [("StateVerifier", "deterministic gate"), ("ModelVerifier", "advisory only")],
    [
        ("DesktopExecutor", "AX actions; stale guard"),
        ("GatedExecutor", "safety-gated wrapper"),
        ("RecordingExecutor", "test double"),
    ],
    [("RuleBasedSafetyGate", "rules + approver")],
]
for col, impls in enumerate(IMPLS):
    x = COL_X[col]
    trunk_x = x + 0.075
    top_y = 4.56
    centers = []
    for j, (name, note) in enumerate(impls):
        box_top = top_y - j * 0.59
        size = 5.9 if name == "RuleBasedSafetyGate" else 6.7
        class_box(x + 0.16, box_top - 0.50, 1.12, 0.50, name, [note], name_size=size)
        centers.append(box_top - 0.25)
    # inheritance trunk: vertical line, ticks into each impl, hollow
    # triangle into the protocol's bottom edge.
    ax.plot([trunk_x, trunk_x], [centers[-1], 4.70], color=SLATE, lw=0.9)
    for cy in centers:
        ax.plot([trunk_x, x + 0.16], [cy, cy], color=SLATE, lw=0.9)
    tri_x, tri_y = trunk_x, 4.70
    ax.add_patch(
        __import__("matplotlib").patches.Polygon(
            [[tri_x - 0.07, tri_y], [tri_x + 0.07, tri_y], [tri_x, tri_y + 0.11]],
            closed=True,
            facecolor=WHITE,
            edgecolor=SLATE,
            lw=0.9,
            zorder=4,
        )
    )

# Approver protocol, under the safety column.
class_box(
    COL_X[4] + 0.16,
    2.90,
    1.12,
    0.62,
    "Approver",
    ["request(action)", "-> Decision"],
    stereo="<<protocol>>",
    face=GRAY_FILL,
    name_size=6.7,
)

# --- support row ---------------------------------------------------------------
SUPPORT = [
    ("PerceptionService", "snapshot() -> AXSnapshot"),
    ("ConstraintLedger", "violations(state)"),
    ("NoProgressDetector", "observe(step) -> escalated"),
    ("TraceRecorder", "append(record); hash chain"),
    ("ModelProvider", "complete(messages)"),
]
for x, (name, line) in zip(COL_X, SUPPORT, strict=True):
    stereo = "<<interface>>" if name == "ModelProvider" else None
    class_box(
        x,
        1.98,
        COL_W,
        0.62,
        name,
        [line],
        stereo=stereo,
        face=DEFENSE_BG if name == "TraceRecorder" else WHITE,
        name_size=7.0,
    )
label(ax, 6.98, 1.82, "OllamaProvider - APIProvider", size=6.1, color=SLATE_MID, ha="right")
label(ax, 6.98, 1.68, "MeteredProvider - FakeProvider", size=6.1, color=SLATE_MID, ha="right")

label(
    ax,
    W / 2,
    1.30,
    "Orchestrator depends on every protocol above and on the support classes below;",
    size=6.8,
    color=SLATE_MID,
)
label(
    ax,
    W / 2,
    1.14,
    "every run is recorded by TraceRecorder as a hash-chained, replayable trace.",
    size=6.8,
    color=SLATE_MID,
)
label(
    ax,
    W / 2,
    0.94,
    "GatedExecutor wraps a DesktopExecutor behind the SafetyGate; planners and the",
    size=6.8,
    color=SLATE_MID,
)
label(
    ax,
    W / 2,
    0.78,
    "model verifier call ModelProvider; the finish gate is the StateVerifier.",
    size=6.8,
    color=SLATE_MID,
)

save(fig, "fig5-harness-uml")
print("F5 done")
