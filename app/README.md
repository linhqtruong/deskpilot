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
  the project checkout — and *spawns* (never execs, so the child
  keeps the bundle as its responsible process) the project's
  `.venv` interpreter running `deskpilot.app_host`.
- `deskpilot.app_host` calls `AXIsProcessTrustedWithOptions` with
  the prompt option set, appends one JSON line
  (`timestamp`, `trusted`, `pid`, `bundle_id`) to
  `app/host_status.jsonl`, and exits `0` when trusted. When not
  trusted it stays alive ~20 seconds — long enough for a permission
  dialog to be seen at the console — then exits `3`. It performs no
  automation; the Stage 2 live proof remains a separate, separately
  gated step.

## Build and launch

```sh
make app            # or: bash tools/build_app.sh
open app/DeskPilot.app
cat app/host_status.jsonl
```

The built bundle and `host_status.jsonl` are build/runtime
artifacts and are gitignored; the committed sources are
`tools/launcher.c`, `tools/build_app.sh`, `app/Info.plist`, and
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
