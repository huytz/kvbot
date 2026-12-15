#!/bin/bash
# Chạy KV bot trên máy (chỉ báo tín hiệu, không đặt lệnh). Đóng cửa sổ Terminal = dừng bot.
cd "$(dirname "$0")" || exit 1
if [ -f .reset_db ]; then rm -f kvbot.db kvbot.db-journal .reset_db; fi
# Dùng venv riêng: Python của Homebrew không cho pip cài vào hệ thống.
[ -x .venv/bin/python ] || python3 -m venv .venv || exit 1
.venv/bin/python -c "import requests" 2>/dev/null \
  || .venv/bin/python -m pip install -q -r requirements.txt || exit 1
echo "KV bot đang chạy... (Ctrl+C để dừng)"
exec .venv/bin/python kvbot.py
