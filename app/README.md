# DeskPilot.app — the bundled host

`DeskPilot.app` is DeskPilot's macOS application bundle. It exists,
for now, for one reason: **it is the vehicle for the macOS
Accessibility grant**, and it is also the host the UI stage will
grow into.

## Why a bundle at all

macOS (TCC) attributes the Accessibility permission to a process's
*responsible process*. Code run from an unbundled parent — Terminal,
a bare Homebrew interpreter — is attributed to that parent, and on
this machine (macOS 27.3) no unbundled process has been able to
acquire the grant at all: `AXIsProcessTrustedWithOptions` with the
prompt option returns `False` silently, no dialog ever appears, the
Accessibility settings list has no "+" button and stays empty, and
`tccutil reset` does not re-arm the request. That was established
over four remote attempts in December 2026, including one on a fresh
boot with the owner logged in at the physical console. Bundled apps
with their own identity do hold grants on this machine, so DeskPilot
gets one.

## How it works

- `tools/build_app.sh` assembles the bundle from sources in this
  repository: `app/Info.plist` (bundle id
  `com.linhtruong.deskpilot`) and a small native launcher compiled
  from `tools/launcher.c`.
- The launcher is the bundle's own executable. It derives the
  project root from its own path — the bundle is therefore
  **location-bound**: it only works at `app/DeskPilot.app` inside
  the project checkout. Before spawning anything, the launcher
  makes the Accessibility request itself — so the asking process
  is unambiguously the bundle's own executable — and appends a
  JSON status line with `stage` `"launcher"`. It then *spawns*
  (never execs, so the child keeps the bundle as its responsible
  process) the project's `.venv` interpreter running
  `deskpilot.app_host`.
- `deskpilot.app_host` calls `AXIsProcessTrustedWithOptions` with
  the prompt option set, and appends its own status line (`stage`
  `"host"`). Headless (a standalone invocation, or `--headless`
  under the bundle), it exits `0` when trusted; when not trusted
  it stays alive ~20 seconds — long enough for a permission
  dialog to be seen at the console — then exits `3`. In UI mode
  (`--ui`, or any bundle launch — the launcher sets
  `DESKPILOT_BUNDLE_ID`) the exit contract is replaced, per
  `docs/ui/DESIGN.md` §13.1: the host records the same status
  line, appends a `stage` `"ui"` line recording what the window
  opened with, and serves the UI for the app's lifetime. The
  trust request and its logging are identical in both modes; the
  Stage 2 live proof remains a separate, separately gated step
  (`evals/stage2_live_proof.py` keeps its own gate).
- Status lines (`timestamp`, `trusted`, `pid`, `bundle_id`,
  `stage`, `elapsed_ms`) go to
  `~/Library/Logs/DeskPilot/host_status.jsonl` — **outside the
  project checkout, on purpose**: the checkout lives in a
  SynologyDrive folder, and that folder's file-access TCC prompt
  gated the old in-project log write, which made a Stage 2.5
  launch look blocked on the Accessibility request when it was
  actually blocked on the log (see the investigation section
  below). The old `app/host_status.jsonl` still in the folder is
  the frozen Stage 2.5 record; nothing writes there any more.

## Build and launch

```sh
make app            # or: bash tools/build_app.sh
open app/DeskPilot.app
cat ~/Library/Logs/DeskPilot/host_status.jsonl
```

The built bundle is a build artifact and is gitignored; the
status log lives outside the checkout (above) and is runtime
output. The committed sources are `tools/launcher.c`,
`tools/build_app.sh`, `app/Info.plist`, and
`src/deskpilot/app_host.py`.

## Signing — and its limits, honestly

The bundle is **ad-hoc signed** (`codesign --sign -`) with the
identifier pinned to `com.linhtruong.deskpilot`. That gives this
machine a stable identity to attach the grant to for a given build,
but ad-hoc signing is not an Apple-issued identity:

- There is no certificate and no Team ID behind the signature.
  Measured on the first build (December 2026): the designated
  requirement macOS generated for this ad-hoc signature is the
  binary's **cdhash** (`codesign -d -r-` prints
  `designated => cdhash H"..."`), not the bundle identifier.
- TCC keys grants to the designated requirement, so the grant
  attaches to *this exact build*: **any rebuild changes the cdhash
  and the grant does not carry over** — after a rebuild, the app
  must be granted again. Treat the built bundle as frozen once it
  holds the grant.
- Gatekeeper on any other machine will not trust the bundle
  (`spctl` assesses it as rejected; it launches here because it was
  built locally and carries no quarantine flag).

The upgrade path, when the app needs to leave this machine or the
grant must provably survive rebuilds, is a Developer ID Application
certificate: its designated requirement (identifier + team) is
stable across rebuilds by construction.

## The Accessibility investigation — state of play

What four remote rounds (December 2026) and two instrumented
builds have established on this machine (macOS 27.3):

**Ruled out** — each was tested and did not change the outcome:

- Unbundled callers: Terminal, a bare Homebrew interpreter, and
  the bundled Python.app all return `False` silently.
- A fresh boot with the owner logged in at the physical console.
- The multi-display setup: external monitors were disconnected
  and the result was the same on the single built-in display.
- `tccutil reset Accessibility` for Terminal (the only identity
  it had been applied to before Stage 2.6).
- The bundle-with-Python-child identity (Stage 2.5): the host's
  request returned `False` and no settings-list entry appeared.
  That launch's apparent "block" was the status-log write being
  gated by a SynologyDrive file-access prompt — a measurement
  artifact, designed out in Stage 2.6 by moving the log.

**Stage 2.6 — the launcher asks, the bundle id is reset, the log
moves.** Three changes in one iteration: the status log moved to
`~/Library/Logs/DeskPilot/`; the native launcher makes the
request itself before spawning; and `tccutil reset Accessibility
com.linhtruong.deskpilot` was run before the test launch (output:
"Successfully reset Accessibility approval status for
com.linhtruong.deskpilot"). Measured result (Dec 25, 2026;
launch at 09:47:51 UTC):

- Launcher (the bundle's own executable, pid 2766):
  `trusted: false` — the call returned in **19.4 ms**.
- Host (the Python child, pid 2768): `trusted: false`,
  175.2 ms.
- Both processes exited at the end of the host's designed 20 s
  dwell and not a moment later: nothing blocked anywhere.
- The tccd log proves attribution is *not* the problem: both
  requests were evaluated with subject
  `com.linhtruong.deskpilot` — the child's request carries the
  bundle as its responsible process — and tccd answered
  `REPLY: (0)` to the launcher's request in ~5 ms.
- No dialog presented, and afterwards the system TCC database
  holds **no row at all** for `com.linhtruong.deskpilot` — no
  grant, no denial, no registration. (Other apps do have rows,
  allowed and denied; DeskPilot is simply absent.)

**Conclusion so far:** a clean negative. Making the request
from the bundle's own native executable, after a bundle-id
reset, with an unconfounded log, changes nothing on this
machine: the request is answered `False` immediately, silently,
and without leaving a record. Why tccd replies at once instead
of presenting the prompt — or recording a denial, as it has for
other apps — is **not yet explained**. Candidate factors, none
yet tested: the ad-hoc signature (Developer ID is the upgrade
path noted above); something about how macOS 27 handles
prompt-based registration for an app with no prior TCC
footprint; the missing
`com.apple.private.tcc.manager.check-by-audit-token` entitlement
that tccd's log remarks on (an Apple-private entitlement an
ad-hoc build cannot hold). The next move is the owner's call.

**Stage 2.7 — the /Applications install-location test
(Dec 25, 2026).** The hypothesis, from the pane's own text
("Accessibility apps you install will appear here"): DeskPilot
had only ever run from the project folder, while CuaDriver.app
— which holds a grant on this machine — lives in
`/Applications`. Method: `cp -R app/DeskPilot.app
/Applications/DeskPilot.app` (the project-folder build
untouched, still the canonical artifact). The copy verifies:
`codesign --verify --deep --strict` reports "valid on disk"
and "satisfies its Designated Requirement", bundle id
`com.linhtruong.deskpilot`, ad-hoc signature as built.
`tccutil reset Accessibility com.linhtruong.deskpilot` was
re-run before the launch ("Successfully reset Accessibility
approval status for com.linhtruong.deskpilot", exit 0). Launch
via `open /Applications/DeskPilot.app` (exit 0), observed
35 s.

Measured result: **the test never reached TCC.** No new lines
appeared in `~/Library/Logs/DeskPilot/host_status.jsonl`, no
DeskPilot process was alive at +10 s, and no TCC database row
appeared — because the /Applications copy never made a
request. Run directly, its launcher prints `DeskPilot:
unexpected bundle location:
/Applications/DeskPilot.app/Contents/MacOS/DeskPilot` and
exits 126 *before* the AX call, before logging, before
spawning: `tools/launcher.c` derives the project root by
stripping five path components from its own executable path —
an assumption that the bundle lives at
`<root>/app/DeskPilot.app` — and refuses any other location.
The `open` launch (exit 0, then nothing) is consistent with
the same immediate exit.

So the install-location hypothesis is **still untested**:
Stage 2.7 measured a property of our own launcher, not of
tccd. Testing it for real requires a launcher change — accept
an installed location and supply the project root explicitly —
which is a build decision for the owner, not a measurement
tweak. The /Applications copy remains in place,
signature-valid, as the test fixture.

**Stage 2.8 — the launcher asks first, from anywhere; the
/Applications test, for real (Dec 25, 2026).** The launcher
was fixed so location no longer gates the request
(`tools/launcher.c`): the `AXIsProcessTrustedWithOptions`
call and its `stage:"launcher"` log line now happen *first*,
unconditionally, before any setup that can fail. The project
root — needed only to find the interpreter — is resolved
afterwards, in order: `DESKPILOT_PROJECT_ROOT` when set;
`Contents/Resources/project_root.txt` inside the bundle
(written by `tools/build_app.sh` at build time), which is how
an installed copy finds its project without living inside a
dev folder; and the legacy five-component derivation as a
last resort. If none resolves, the launcher exits 126 —
after the request and the log line, never before.

The resolution order was exercised live, beyond the two main
launches: with `DESKPILOT_PROJECT_ROOT=/tmp` the
/Applications launcher stopped at `/tmp/.venv/bin/python`
(exit 127), proving the environment beats the bundle config;
a scratch bundle in the legacy `<root>/app/` shape with its
`project_root.txt` removed resolved its scratch root by the
legacy derivation (exit 127 at the missing interpreter),
proving the fallback still works. Both probes logged their
launcher request first, as designed.

Method for the main test: rebuilt (`make app`; gates green —
67 tests, ruff clean, mypy strict clean), the /Applications
copy refreshed from the new build and re-verified
(`codesign --verify --deep --strict`), and
`tccutil reset Accessibility com.linhtruong.deskpilot`
re-run before each launch ("Successfully reset Accessibility
approval status for com.linhtruong.deskpilot", exit 0). Both
bundles were launched via `open` and observed for ~26 s.

Measured results:

- *Project-folder bundle:* launcher line `trusted: false`,
  `elapsed_ms: 15.8`; host line `trusted: false`,
  `elapsed_ms: 160.3`. Processes alive at +3 s and +12 s
  (the host's designed 20 s untrusted dwell), gone by +26 s.
  No TCC row afterwards.
- */Applications bundle:* launcher line `trusted: false`,
  `elapsed_ms: 20.6`; host line `trusted: false`,
  `elapsed_ms: 160.8`. The launcher demonstrably ran from
  `/Applications/DeskPilot.app/Contents/MacOS/DeskPilot`,
  resolved the project root from its bundled
  `project_root.txt`, and spawned the host. Same dwell
  pattern, gone by +26 s. No TCC row afterwards.

**Conclusion: the install-location hypothesis is now
genuinely closed.** Running from /Applications — the
location the pane's own text points at, and where the
grant-holding CuaDriver.app lives — changes nothing: the
request is answered `False` in ~20 ms, no dialog presents
(a presented prompt would hold the call open), and no TCC
record is created. Combined with everything ruled out in
Stages 2.5–2.7, the refusal on this machine is not about
who asks, from where, or from which folder. The remaining
untested candidates stand as listed in Stage 2.6: the
ad-hoc signature (Developer ID is the documented upgrade
path), macOS 27's prompt-registration behavior for an app
with no prior TCC footprint, and the Apple-private
`check-by-audit-token` entitlement an ad-hoc build cannot
hold. The next move remains the owner's call.

**Stage 2.9 — the four settling diagnostics (Dec 25, 2026).**
External audits (Copilot + Gemini) converged on a pre-prompt
eligibility rejection, leading hypothesis: the ad-hoc identity.
Four checks settled the points both auditors flagged as
unverified:

1. **Control queries — the CuaDriver contrast is TRUE.**
   System TCC DB (`/Library/Application
   Support/com.apple.TCC/TCC.db`, read with `sqlite3
   -readonly`, no sudo needed) holds **19** Accessibility
   rows. `com.trycua.driver` is among them:
   `kTCCServiceAccessibility | com.trycua.driver | client_type
   0 | auth_value 2 (allowed) | auth_reason 4` — and it also
   holds `kTCCServiceScreenCapture` at 2/4.
   `com.linhtruong.deskpilot` has **no row in any service**.
   The per-user TCC DB does not exist on this macOS 27.3
   build: `~/Library/Application Support/com.apple.TCC/` is
   absent (checked as the user and under `sudo -n`; Spotlight
   finds only the system DB). Accessibility rows live in the
   system DB here.
2. **No MDM, no profiles.** `profiles list` (user): "There
   are no configuration profiles installed for user 'vision'".
   `sudo -n profiles list` (system domain): none. `sudo -n
   profiles show -type enrollment`: "Device Enrollment
   configuration: (null)". `profiles status -type enrollment`:
   "Enrolled via DEP: No / MDM enrollment: No". The
   profile-suppression theory is dead.
3. **The decision log gives the REASON.** Fresh project-folder
   launch (Dec 25, 03:19:12 MST; launcher pid 4441, host pid
   4443), `/usr/bin/log show` on tccd, msgID 4441.1. The
   REQUEST_MSG carries `preflight=true`. The chain, verbatim
   in substance: the `check-by-audit-token` entitlement remark
   (logged as an Error) → `SecStaticCodeCheckValidity() static
   code … : anchor apple; status: -67050` → `For
   com.linhtruong.deskpilot: matches platform requirements:
   No` → `promptingPolicyForIdentity: … promptPolicy = 0;
   isApplePlatformBinary = 0` → `Service
   kTCCServiceAccessibility does not allow prompting;
   returning Unknown` → `AUTHREQ_RESULT: … authValue=1,
   authReason=5` → REPLY_MSG with `preflight_unknown=true`.
   The host's request (msgID 4443.1) ends identically
   (authValue=1, authReason=5). So the refusal is a preflight
   **Unknown**: with promptPolicy 0 the service never prompts
   and never writes a row — which is why the app reads False
   in ~15 ms and leaves no footprint.
4. **The minimal diagnostic app fails identically.** AXDiag
   (scratch build in `~/deskpilot-diag/`, bundle id
   `com.linhtruong.axdiag`): a from-scratch Cocoa app — real
   window, frontmost activation, ~60 s designed lifetime —
   ad-hoc signed exactly as DeskPilot is
   (`codesign --force --deep --sign - --identifier …`),
   copied to /Applications, launched via `open` (Dec 25,
   03:20:50 MST, pid 4599). Result line: `trusted: false,
   elapsed_ms: 3.1`; process alive at +10 s; no prompt; **no
   TCC row afterwards** (Accessibility count still 19). Its
   tccd chain (msgID 4599.3) is line-for-line the same:
   `anchor apple; status: -67050`, `matches platform
   requirements: No`, `promptPolicy = 0`, `Service
   kTCCServiceAccessibility does not allow prompting;
   returning Unknown`, `authValue=1, authReason=5`. It exited
   on its own at ~60 s as designed. (The /Applications AXDiag
   copy remains as a fixture alongside DeskPilot's.)

**Verdict (decision tree, second branch):** the gate is not
DeskPilot's bundle, launcher, install location, or process
shape — a minimal known-good windowed, frontmost app from
/Applications with an ad-hoc identity hits the identical
pre-prompt rejection, with the identical reason chain in
tccd's log. What tccd evaluates and rejects is the identity
itself: the static-code check it records (`anchor apple`,
status -67050) is one an ad-hoc signature cannot pass, after
which promptPolicy is 0 and the Accessibility service answers
preflight Unknown without prompting or recording. The
decisive remaining test is a **Developer ID-signed build** —
the one untested change that alters the identity tccd
evaluates, and the documented upgrade path from Stage 2.5.
That step is the owner's decision; the investigation stops
here, with the mechanism named from tccd's own log.
