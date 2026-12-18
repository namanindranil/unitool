#!/usr/bin/env bash
# Unitool as a macOS background service (a launchd agent for the signed-in user).
#
#   scripts/service.sh install     start at login, restart if it stops, logs in ~/Library/Logs/unitool
#   scripts/service.sh status      is it running, and on which port
#   scripts/service.sh restart     after pulling a new version (migrations run on start)
#   scripts/service.sh logs        follow the log
#   scripts/service.sh uninstall   stop it and remove the agent
#
# It runs run-local.sh from this checkout, with the PATH of the shell that installed it (so claude, node, git and
# docker are found). Only one copy runs: install refuses if something else already listens on the port.
set -euo pipefail

LABEL="com.unicommerce.unitool"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOGS="$HOME/Library/Logs/unitool"
PORT="${PORT:-8000}"
DOMAIN="gui/$(id -u)"
MAX_LOG_BYTES=$((50 * 1024 * 1024))

xml() { sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g' <<<"$1"; }

listening() { lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | head -1; }

loaded() { launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; }

case "${1:-}" in
  install)
    [[ -f "$ROOT/.env" ]] || { echo "Create $ROOT/.env first (see .env.example)."; exit 1; }
    if loaded; then echo "Already installed. Use: $0 restart"; exit 0; fi
    if pid="$(listening)" && [[ -n "$pid" ]]; then
      echo "Port $PORT is in use by process $pid. Stop that copy of Unitool first, so only one runs."; exit 1
    fi
    mkdir -p "$LOGS" "$(dirname "$PLIST")"
    cat >"$PLIST" <<PLISTEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$(xml "$ROOT/scripts/service.sh")</string>
    <string>run</string>
  </array>
  <key>WorkingDirectory</key><string>$(xml "$ROOT")</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>$(xml "$PATH")</string>
    <key>PORT</key><string>$PORT</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>ProcessType</key><string>Interactive</string>
</dict>
</plist>
PLISTEOF
    plutil -lint "$PLIST" >/dev/null
    launchctl bootstrap "$DOMAIN" "$PLIST"
    echo "Installed. Unitool starts now and at every login: http://localhost:$PORT"
    echo "Logs: $LOGS/unitool.log"
    ;;
  run)
    # Called by launchd. Rotate the log when it is large, then run Unitool with output appended to it.
    mkdir -p "$LOGS"
    if [[ -f "$LOGS/unitool.log" ]] && (( $(stat -f%z "$LOGS/unitool.log") > MAX_LOG_BYTES )); then
      mv -f "$LOGS/unitool.log" "$LOGS/unitool.log.1"
    fi
    exec >>"$LOGS/unitool.log" 2>&1
    echo "---- $(date '+%Y-%m-%d %H:%M:%S') starting Unitool on port $PORT"
    exec "$ROOT/run-local.sh"
    ;;
  status)
    if loaded; then
      launchctl print "$DOMAIN/$LABEL" | grep -E "^\s+(state|pid|last exit code) =" | sed 's/^\s*//'
    else
      echo "Not installed."
    fi
    if pid="$(listening)" && [[ -n "$pid" ]]; then echo "Listening on port $PORT (process $pid)"; else echo "Nothing listens on port $PORT"; fi
    ;;
  restart)
    loaded || { echo "Not installed. Use: $0 install"; exit 1; }
    launchctl kickstart -k "$DOMAIN/$LABEL"
    echo "Restarted."
    ;;
  logs)
    tail -n 100 -F "$LOGS/unitool.log"
    ;;
  uninstall)
    if loaded; then launchctl bootout "$DOMAIN/$LABEL"; fi
    rm -f "$PLIST"
    echo "Uninstalled. Unitool no longer starts on its own."
    ;;
  *)
    sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
    ;;
esac
