#!/usr/bin/env bash
# Build app/DeskPilot.app, DeskPilot's bundled macOS host.
#
# The bundle is the vehicle for the macOS Accessibility grant: TCC
# attributes the permission to a process's responsible process, and
# on this machine no unbundled process (Terminal, a bare interpreter)
# has been able to acquire it — requests return False silently and
# nothing ever appears in the Accessibility list. The bundle's own
# launcher (tools/launcher.c, compiled here) makes the Accessibility
# request itself and spawns the project's interpreter running
# deskpilot.app_host, which makes its own request as the bundle's
# child; both log to ~/Library/Logs/DeskPilot/host_status.jsonl.
# See app/README.md.
#
# Signing is ad-hoc with the identifier pinned to the bundle id, so
# the identity is stable for a given build on this machine. Ad-hoc
# signing has real limits (no Apple-issued identity; grant
# persistence across rebuilds is not guaranteed) — they are spelled
# out in app/README.md.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUNDLE_ID="com.linhtruong.deskpilot"
BUNDLE="$PROJECT_ROOT/app/DeskPilot.app"
CONTENTS="$BUNDLE/Contents"

rm -rf "$BUNDLE"
mkdir -p "$CONTENTS/MacOS" "$CONTENTS/Resources"

cp "$PROJECT_ROOT/app/Info.plist" "$CONTENTS/Info.plist"
printf 'APPL????' > "$CONTENTS/PkgInfo"

# Tell the bundle where its project lives. The launcher reads
# Contents/Resources/project_root.txt at launch, so an installed
# copy (e.g. in /Applications) finds the project without having
# to live inside a dev folder.
printf '%s\n' "$PROJECT_ROOT" > "$CONTENTS/Resources/project_root.txt"

xcrun clang -O2 -Wall -Wextra -Werror \
    -framework ApplicationServices -framework CoreFoundation \
    -o "$CONTENTS/MacOS/DeskPilot" \
    "$PROJECT_ROOT/tools/launcher.c"

plutil -lint "$CONTENTS/Info.plist"

# Ad-hoc sign with the identifier pinned so TCC sees a stable
# bundle identity; --deep covers the single executable we ship.
codesign --force --deep --sign - --identifier "$BUNDLE_ID" "$BUNDLE"
codesign --verify --deep --strict --verbose=2 "$BUNDLE"

echo "Built $BUNDLE"
codesign -dvvv "$BUNDLE" 2>&1 | grep -E '^(Identifier|Authority|TeamIdentifier|Designated)' || true
