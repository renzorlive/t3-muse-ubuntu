#!/bin/sh
# t3-muse Ubuntu fork installer. Readable, idempotent, no network.
# Usage: ./install.sh [--dry-run] | ./install.sh --uninstall [--purge]
set -eu

SRC=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
BRIDGE="$HOME/t3-muse-bridge"
TOOLS="$HOME/t3-muse-tools"
UNITS="$HOME/.config/systemd/user"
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
            "$UNITS/t3-muse-bridge-restart.service"
  run systemctl --user daemon-reload || true
  if [ "$PURGE" = 1 ]; then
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

# Refuse to swap code under a running bridge with queued requests.
if [ -d "$BRIDGE/inbox" ] && [ -n "$(ls -A "$BRIDGE/inbox" 2>/dev/null)" ]; then
  echo "inbox is not empty; let the bridge drain it before reinstalling" >&2
  exit 1
fi

run mkdir -p "$BRIDGE/inbox" "$BRIDGE/outbox" "$BRIDGE/done" \
             "$BRIDGE/restart-trigger" "$BRIDGE/approvals" "$TOOLS" "$UNITS"
run chmod 700 "$BRIDGE" "$BRIDGE/approvals"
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
if [ ! -f "$BRIDGE/notify.json" ]; then
  if [ "$DRY" = 1 ]; then echo "DRY: write default notify.json (sender=log)"
  else printf '{"sender": "log"}\n' > "$BRIDGE/notify.json"; chmod 600 "$BRIDGE/notify.json"; fi
fi
run systemctl --user daemon-reload
run systemctl --user enable --now t3-muse-bridge.service t3-muse-bridge-restart.path

echo "Installed. Verify: systemctl --user status t3-muse-bridge"
echo "Next manual steps (README): T3 Connect + MCP URL via secure channel,"
echo "Gadget pairing, set notify.json sender to local, issue t3a token."
