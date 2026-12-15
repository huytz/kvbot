#!/bin/bash
# Chạy KV bot nền trên macOS bằng launchd (tương đương systemd trên Linux).
#   ./kvbotctl.sh start      cài và chạy nền; tự chạy lại khi đăng nhập hoặc khi bot chết
#   ./kvbotctl.sh stop       dừng (vẫn tự chạy lại ở lần đăng nhập sau)
#   ./kvbotctl.sh restart    khởi động lại (sau khi sửa code)
#   ./kvbotctl.sh status     trạng thái và vài dòng log cuối
#   ./kvbotctl.sh logs       xem log liên tục (Ctrl+C để thoát)
#   ./kvbotctl.sh uninstall  dừng và gỡ hẳn, không tự chạy lại nữa
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
LABEL="com.kvbot"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"
LOG="$DIR/logs/kvbot.log"

loaded() { launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; }

xml() { printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }

prepare() {
  [ -f "$DIR/config.json" ] || { echo "Thiếu $DIR/config.json (cp config.example.json config.json)"; exit 1; }
  [ -x "$DIR/.venv/bin/python" ] || python3 -m venv "$DIR/.venv"
  "$DIR/.venv/bin/python" -c "import requests, matplotlib" 2>/dev/null \
    || "$DIR/.venv/bin/python" -m pip install -q -r "$DIR/requirements.txt"
  mkdir -p "$DIR/logs" "$HOME/Library/LaunchAgents"
  # PATH phải có thư mục chứa lệnh claude: launchd không đọc file cấu hình của shell.
  cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$(xml "$DIR/.venv/bin/python")</string>
    <string>$(xml "$DIR/kvbot.py")</string>
    <string>--config</string>
    <string>$(xml "$DIR/config.json")</string>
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
  <key>StandardOutPath</key><string>$(xml "$LOG")</string>
  <key>StandardErrorPath</key><string>$(xml "$LOG")</string>
</dict>
</plist>
PLIST
  plutil -lint "$PLIST" >/dev/null
}

show() {
  if loaded; then
    launchctl print "$DOMAIN/$LABEL" | grep -E '^\s*(state|pid|last exit code) =' | sed 's/^[[:space:]]*/  /'
  else
    echo "  chưa chạy (chưa nạp vào launchd)"
  fi
}

case "${1:-}" in
  start)
    prepare
    if loaded; then launchctl bootout "$DOMAIN/$LABEL"; sleep 1; fi
    launchctl bootstrap "$DOMAIN" "$PLIST"
    echo "KV bot đang chạy nền. Log: $LOG"
    show ;;
  stop)
    if loaded; then launchctl bootout "$DOMAIN/$LABEL"; echo "Đã dừng."; else echo "Bot không chạy."; fi ;;
  restart)
    if loaded; then launchctl kickstart -k "$DOMAIN/$LABEL"; echo "Đã khởi động lại."; show
    else "$0" start; fi ;;
  status)
    show
    [ -f "$LOG" ] && { echo "--- log cuối:"; tail -n 8 "$LOG"; } ;;
  logs)
    exec tail -n 50 -f "$LOG" ;;
  uninstall)
    if loaded; then launchctl bootout "$DOMAIN/$LABEL"; fi
    rm -f "$PLIST"
    echo "Đã gỡ. Log và kvbot.db vẫn giữ nguyên." ;;
  *)
    sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
