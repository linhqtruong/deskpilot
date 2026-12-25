# Project 08 — Automation AI Agent (from scratch)

Status: SPEC scaffold, Dec 24, 2026. Competitor teardown in progress (research
launched Dec 24, 23:37 MT). Build starts immediately after Papers 01 and 02
finish, per Linh's decision Dec 24, 23:38 MT. Architecture sections are filled
in from the teardown — no coding before the teardown exists.

## Purpose

A desktop automation AI agent (computer-use agent) built as:
1. A public GitHub portfolio project for Linh's Senior AI Engineer job search.
2. The experimental platform for Paper 03: "Where Computer-Use Agents Fail:
   A Failure-Attribution and Intervention Study on Real Desktop Workflows"
   (MAST failure taxonomy + intervention arms, measured on real tasks).

## Hard constraints (Linh, Dec 24, 2026)

- **From scratch.** The agent's code is original, written for this project:
  its own agent loop, perception, grounding, planning, and action layers.
- **No Claude Desktop, no Claude tooling.** The project must not be built on,
  wrapped around, or dependent on Claude Desktop, Anthropic's computer-use
  tooling or reference implementations, or any vendor's proprietary agent
  runtime. Competitors are teardown targets — studied and beaten, not used.
- **Local-first models.** Primary models are open-weight, served locally via
  Ollama (Qwen-VL class), consistent with projects 06 and 07. Any hosted-model
  comparison arm is a dated reference point, never the foundation.
- **Pluggable model provider (decided Dec 24, 2026).** The agent loop talks to
  models through one provider interface: local Ollama is the default and the
  foundation; an API endpoint (any vendor) can be slotted in by configuration
  for comparison runs and for users who prefer it. An API model is only a
  brain behind our own loop — never a vendor agent runtime or tooling, which
  the from-scratch constraint forbids. The paper's local-vs-frontier comparison
  runs both through the SAME harness and loop.
- **Capability target (Linh, Dec 24, 2026):** a general computer-control work
  agent in Beacon's shape — perceive the screen (macOS accessibility tree +
  screenshots), plan, act (mouse, keyboard, apps, files, sandboxed shell),
  and verify its own work. macOS first (teardown: the unoccupied niche).
- **Safety:** the agent acts only on Linh's own machines and accounts, in the
  project's own test environments. No third-party systems as test targets.
- **Verification bar (the program standard):** full test suite, live runs on
  the fleet, every reported number computed by script from saved traces.
  "Runs perfectly" means verified, not asserted.
- **GitHub push is pre-authorized by Linh for this project** (Dec 24, 2026).
  Repo creation itself is gated on Linh's web-UI repo creation or
  `gh auth login` on the M1 (the Muse GitHub App cannot create repos).

## Design inputs (pending)

- [x] Competitor teardown report — DONE Dec 24, 2026: TEARDOWN.md (landscape,
      benchmarks, architecture) + BEAT_THEM.md (deep beat-them dive: per-system
      limits, ranked user complaints, beat-them matrix, spec delta) in this
      folder. Both are binding design inputs.
- [x] Architecture spec derived from the teardown — DONE: the README's
      architecture is the spec (perception: accessibility tree first, vision
      fallback; planner/grounder split; independent state-based verifier +
      finish gate; risk-gated HITL approvals; no-progress detection before
      retry). Implemented in Stage 2 (perception + executor) and Stage 3
      (the agent loop), Dec 25, 2026.
- [x] Eval design: real desktop workflow task suite, MAST labeling, intervention
      arms — mirroring the Paper 01/02 QA chain so the paper writes from
      exports only. DONE Stage 4a (Dec 25, 2026): the frozen 40-task
      suite lives in evals/tasks/ (six families, MAST failure hooks per
      task, checker oracle proof 120/120 with false-success rate
      0.000, hashed manifest, campaign protocol in evals/tasks/README.md).
      Intervention arms remain Stage 5.

## Sequencing

UPDATED (Linh, Dec 24, 2026, 23:44 MT): the build starts NOW, in parallel with
project 07's Stage 4 — early stages are light; heavy eval runs queue behind
Stage 4's fleet use. First deliverable is the detailed README.md (design +
diagrams + workflow), which Linh reviews and decides on before the staged
build proceeds. Then: staged build, parent-verified like 06/07 -> eval runs ->
GitHub push -> Paper 03 drafted from eval exports.

## Product requirements (Linh, Dec 24, 2026, 23:58 MT — the build GO)

1. **World-class, principal-level code quality.** Clean architecture per the
   README's component design, full type annotations, a real test suite, lint
   clean, documented public interfaces. This repo is a hiring artifact: it
   must read like a principal engineer wrote it.
2. **Beat the competitors — by the BEAT_THEM.md spec, not by assertion.**
   The advantages we claim are the ones the beat-them matrix marks earnable:
   local-by-default privacy, macOS-native depth, evidence-gated completion,
   false-success rate and cost-per-successful-task published from our own
   harness, hash-chained audit traces. Claims ship only with measurements.
3. **Professional, beautiful UI.** DeskPilot ships a real product UI, not a
   CLI demo: a macOS control surface with task console, live progress and
   trace viewing, and approval dialogs that show what/why/effect. The UI is
   its own build stage with a design pass first (layout, typography, states)
   — it is part of the product, not an afterthought.
4. **The paper is in the plan.** Paper 03 (failure attribution + interventions)
   is written from this project's eval exports, and on completion it is
   **published on LinhTruong.com** (a publications page built to Google
   Scholar's inclusion spec, per the program's dissemination machinery) and
   claimed on Linh's Scholar profile, alongside the arXiv/venue route in the
   dissemination plan. The eval harness therefore captures paper-grade data
   from day one: sealed traces, failure labels, intervention arms, and the
   day-one metrics from BEAT_THEM.md (false-success rate, first-failure
   category, recovery rate, cost-per-successful-task).
