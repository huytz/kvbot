#!/bin/bash
# Run KV bot in the background on macOS with launchd (like systemd on Linux).
#   scripts/kvbotctl.sh start      install and run in the background; restarts at login or if the bot dies
#   scripts/kvbotctl.sh stop       stop (it still starts again at the next login)
#   scripts/kvbotctl.sh restart    restart (after a code change)
#   scripts/kvbotctl.sh status     state and the last log lines
#   scripts/kvbotctl.sh logs       follow the log (Ctrl+C to quit)
#   scripts/kvbotctl.sh uninstall  stop and remove it; it no longer starts by itself
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.kvbot"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"
LOG="$DIR/logs/kvbot.log"

loaded() { launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; }

xml() { printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }

prepare() {
  [ -f "$DIR/config.json" ] || { echo "Missing $DIR/config.json (cp config.example.json config.json)"; exit 1; }
  [ -x "$DIR/.venv/bin/python" ] || python3 -m venv "$DIR/.venv"
  "$DIR/.venv/bin/python" -c "import kvbot, requests, matplotlib" 2>/dev/null \
    || "$DIR/.venv/bin/python" -m pip install -q -e "$DIR"
  mkdir -p "$DIR/logs" "$HOME/Library/LaunchAgents"
  # PATH must include the claude command: launchd does not read shell profiles.
  cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$(xml "$DIR/.venv/bin/python")</string>
    <string>-m</string>
    <string>kvbot</string>
    <string>--config</string>
    <string>$(xml "$DIR/config.json")</string>
    <string>--log-file</string>
    <string>$(xml "$LOG")</string>
  </array>
  <key>WorkingDirectory</key><string>$(xml "$DIR")</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>$(xml "$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin")</string>
    <key>HOME</key><string>$(xml "$HOME")</string>
    <key>PYTHONUNBUFFERED</key><string>1</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$(xml "$DIR/logs/launchd.log")</string>
  <key>StandardErrorPath</key><string>$(xml "$DIR/logs/launchd.log")</string>
</dict>
</plist>
PLIST
  plutil -lint "$PLIST" >/dev/null
}

show() {
  if loaded; then
    launchctl print "$DOMAIN/$LABEL" | grep -E '^\s*(state|pid|last exit code) =' | sed 's/^[[:space:]]*/  /'
  else
    echo "  not running (not loaded into launchd)"
  fi
}

case "${1:-}" in
  start)
    prepare
    if loaded; then launchctl bootout "$DOMAIN/$LABEL"; sleep 1; fi
    launchctl bootstrap "$DOMAIN" "$PLIST"
    echo "KV bot is running in the background. Log: $LOG"
    show ;;
  stop)
    if loaded; then launchctl bootout "$DOMAIN/$LABEL"; echo "Stopped."; else echo "The bot is not running."; fi ;;
  restart)
    if loaded; then launchctl kickstart -k "$DOMAIN/$LABEL"; echo "Restarted."; show
    else "$0" start; fi ;;
  status)
    show
    [ -f "$LOG" ] && { echo "--- last log lines:"; tail -n 8 "$LOG"; } ;;
  logs)
    exec tail -n 50 -f "$LOG" ;;
  uninstall)
    if loaded; then launchctl bootout "$DOMAIN/$LABEL"; fi
    rm -f "$PLIST"
    echo "Removed. The log and kvbot.db are kept." ;;
  *)
    sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
