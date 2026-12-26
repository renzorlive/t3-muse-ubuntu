#!/bin/sh
# t3-muse Ubuntu fork installer. Readable, idempotent, no network.
# Usage: ./install.sh [--dry-run] | ./install.sh --uninstall [--purge]
set -eu

SRC=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
BRIDGE="$HOME/t3-muse-bridge"
TOOLS="$HOME/t3-muse-tools"
UNITS="$HOME/.config/systemd/user"
DROPIN="$UNITS/t3-muse-bridge.service.d"
DRY=0; UNINSTALL=0; PURGE=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --uninstall) UNINSTALL=1 ;;
    --purge) PURGE=1 ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done

run() { if [ "$DRY" = 1 ]; then echo "DRY: $*"; else "$@"; fi; }

if [ "$(id -u)" = 0 ] && [ "$DRY" = 0 ]; then echo "refusing to run as root/sudo" >&2; exit 1; fi
case "$(uname -s)" in Linux) ;; *) echo "Ubuntu/Linux only" >&2; exit 1 ;; esac
command -v python3 >/dev/null || { echo "python3 not found" >&2; exit 1; }
command -v systemctl >/dev/null || { echo "systemctl not found" >&2; exit 1; }

if [ "$UNINSTALL" = 1 ]; then
  run systemctl --user disable --now t3-muse-bridge.service t3-muse-bridge-restart.path || true
  run rm -f "$UNITS/t3-muse-bridge.service" "$UNITS/t3-muse-bridge-restart.path" \
            "$UNITS/t3-muse-bridge-restart.service" "$DROPIN/t3cli.conf"
  if [ -d "$DROPIN" ]; then run rmdir --ignore-fail-on-non-empty "$DROPIN"; fi
  run systemctl --user daemon-reload || true
  if [ "$PURGE" = 1 ]; then
    if [ "$DRY" = 1 ]; then run rm -rf "$BRIDGE" "$TOOLS"; exit 0; fi
    printf 'Type purge to delete %s and %s: ' "$BRIDGE" "$TOOLS"
    read -r word
    [ "$word" = purge ] || { echo "aborted"; exit 1; }
    run rm -rf "$BRIDGE" "$TOOLS"
    echo "Purged. Note: any t3a session token stays valid in T3 until it"
    echo "expires or you revoke it in T3 Code settings."
  else
    echo "Units removed. Kept $BRIDGE and $TOOLS (use --purge to delete)."
  fi
  exit 0
fi

# The bridge needs the T3 CLI for t3w, issue-token and renew. Find it now and
# pin it in the unit; the mailbox cannot choose it.
T3CLI=${T3M_T3CLI:-}
if [ -z "$T3CLI" ]; then
  for c in "$HOME/.t3/bin/t3" "$HOME/.local/bin/t3" "$(command -v t3 || true)"; do
    if [ -f "$c" ] && [ -x "$c" ]; then T3CLI=$c; break; fi
  done
fi
case "$T3CLI" in
  "") echo "t3 CLI not found; set T3M_T3CLI=/absolute/path/to/t3" >&2; exit 1 ;;
  *[\"\\%]*) echo "unsupported character in t3 CLI path: $T3CLI" >&2; exit 1 ;;
  /*) ;;
  *) echo "t3 CLI path must be absolute: $T3CLI" >&2; exit 1 ;;
esac
if [ ! -f "$T3CLI" ] || [ ! -x "$T3CLI" ]; then
  echo "t3 CLI not found or not executable: $T3CLI" >&2; exit 1
fi
echo "Using t3 CLI: $T3CLI"

# Refuse to swap code under a running bridge with queued requests.
if [ -n "$(find "$BRIDGE/inbox" -name '*.json' 2>/dev/null)" ]; then
  echo "inbox is not empty; let the bridge drain it before reinstalling" >&2
  exit 1
fi

# Stop a running bridge before copying, so old code never runs new tools. It
# finishes its current request first.
if systemctl --user is-active --quiet t3-muse-bridge.service; then
  run systemctl --user stop t3-muse-bridge.service
fi

run mkdir -p "$BRIDGE/inbox" "$BRIDGE/outbox" "$BRIDGE/processing" "$BRIDGE/done" \
             "$BRIDGE/restart-trigger" "$BRIDGE/approvals" "$TOOLS" "$DROPIN"
run chmod 700 "$BRIDGE" "$BRIDGE/approvals" "$TOOLS"
for f in bridge.py notify.py approvals.py; do
  run install -m 644 "$SRC/bridge/$f" "$BRIDGE/$f"
done
for f in t3a.py t3r.py t3w.py; do
  run install -m 644 "$SRC/tools/$f" "$TOOLS/$f"
done
for u in t3-muse-bridge.service t3-muse-bridge-restart.path \
         t3-muse-bridge-restart.service; do
  run install -m 644 "$SRC/systemd/$u" "$UNITS/$u"
done
if [ "$DRY" = 1 ]; then echo "DRY: write $DROPIN/t3cli.conf"
else printf '[Service]\nEnvironment="T3M_T3CLI=%s"\n' "$T3CLI" > "$DROPIN/t3cli.conf"; fi
if [ ! -f "$BRIDGE/notify.json" ]; then
  if [ "$DRY" = 1 ]; then echo "DRY: write default notify.json (sender=log)"
  else printf '{"sender": "log"}\n' > "$BRIDGE/notify.json"; chmod 600 "$BRIDGE/notify.json"; fi
fi
run systemctl --user daemon-reload
# A path unit that hit its start limit stays failed until reset.
run systemctl --user reset-failed t3-muse-bridge.service t3-muse-bridge-restart.path \
    t3-muse-bridge-restart.service 2>/dev/null || true
run systemctl --user enable t3-muse-bridge.service t3-muse-bridge-restart.path
run systemctl --user restart t3-muse-bridge.service t3-muse-bridge-restart.path

echo "Installed. Verify: systemctl --user status t3-muse-bridge"
echo "Next manual steps (README): T3 Connect + MCP URL via secure channel,"
echo "Gadget pairing, set notify.json sender to local, issue t3a token."
