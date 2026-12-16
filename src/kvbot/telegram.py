"""Telegram messages, photos, the retry outbox and setup checks."""

import json
import os
import time

import requests

from .core import local_day, log
from .journal import meta_get, meta_set


def telegram(cfg, text, html=False):
    """Send one message, True on success. Never logs the URL: it holds the token."""
    url = f"https://api.telegram.org/bot{cfg['telegram_token']}/sendMessage"
    data = {"chat_id": cfg["telegram_chat_id"], "text": text[:4000]}
    if html:
        data["parse_mode"] = "HTML"
    for attempt in range(2):
        try:
            r = requests.post(url, data=data, timeout=15)
            if r.ok:
                return True
            log.error("telegram rejected: HTTP %s %s", r.status_code, r.text[:200])
            if r.status_code < 500 and r.status_code != 429:
                return False
        except requests.RequestException as e:
            log.error("telegram failed: %s", type(e).__name__)
        time.sleep(2)
    return False


def telegram_photo(cfg, path, caption=""):
    """Send one image, True on success. Never logs the URL: it holds the token."""
    url = f"https://api.telegram.org/bot{cfg['telegram_token']}/sendPhoto"
    try:
        with open(path, "rb") as f:
            r = requests.post(url, data={"chat_id": cfg["telegram_chat_id"], "caption": caption[:1000]},
                              files={"photo": f}, timeout=30)
        if r.ok:
            return True
        log.error("telegram photo rejected: HTTP %s %s", r.status_code, r.text[:200])
    except requests.RequestException as e:
        log.error("telegram photo failed: %s", type(e).__name__)
    return False


def tg_api(cfg, method, wait=0):
    """GET a Bot API method -> (ok, result or error text). Never shows the token."""
    try:
        r = requests.get(f"https://api.telegram.org/bot{cfg['telegram_token']}/{method}",
                         params={"timeout": wait} if wait else None, timeout=15 + wait)
        data = r.json()
    except requests.RequestException as e:
        return False, f"network error ({type(e).__name__})"
    except ValueError:
        return False, f"HTTP {r.status_code}"
    return bool(data.get("ok")), data.get("result") if data.get("ok") else data.get("description", "?")


def telegram_chats(updates):
    """Chats that have written to the bot: {chat_id: display name}."""
    chats = {}
    for u in updates:
        for key in ("message", "edited_message", "channel_post", "my_chat_member"):
            chat = (u.get(key) or {}).get("chat")
            if chat:
                name = chat.get("title") or chat.get("username") or chat.get("first_name") or "?"
                chats[str(chat["id"])] = f"{name} ({chat.get('type', '?')})"
    return chats


def telegram_test(cfg):
    """Check the token, find the chat id if it is missing, send a test message."""
    if not cfg["telegram_token"]:
        print("No token yet. Create a bot with @BotFather (/newbot), then put the token in "
              "telegram_token in config.json or set the TELEGRAM_TOKEN environment variable.")
        return 1
    ok, me = tg_api(cfg, "getMe")
    if not ok:
        print(f"Token rejected: {me}")
        return 1
    print(f"Token OK: bot @{me.get('username')}")
    if not cfg["telegram_chat_id"]:
        ok, updates = tg_api(cfg, "getUpdates")
        chats = telegram_chats(updates) if ok else {}
        if ok and not chats:                             # wait for the user to write now
            print(f"Waiting 60 seconds for a message to @{me.get('username')}: send /start "
                  f"to the bot now (in a group: /start@{me.get('username')})...", flush=True)
            for _ in range(2):
                ok, updates = tg_api(cfg, "getUpdates", wait=30)
                chats = telegram_chats(updates) if ok else {}
                if chats or not ok:
                    break
        if not ok:
            print(f"Could not read the bot's messages: {updates}")
            return 1
        if not chats:
            print(f"Still no message. Check you wrote to @{me.get('username')} and that no other "
                  f"program is using this token, then run again.")
            return 1
        if len(chats) > 1:
            print("Several chats found, put one id into telegram_chat_id in config.json:")
            for cid, name in chats.items():
                print(f"  {cid}  {name}")
            return 1
        cid, name = next(iter(chats.items()))
        cfg["telegram_chat_id"] = cid
        if cfg.get("_path") and os.path.exists(cfg["_path"]):
            with open(cfg["_path"], encoding="utf-8") as f:
                raw = json.load(f)
            raw["telegram_chat_id"] = cid
            with open(cfg["_path"], "w", encoding="utf-8") as f:
                f.write(json.dumps(raw, indent=2, ensure_ascii=False) + "\n")
            os.chmod(cfg["_path"], 0o600)
            print(f"Wrote telegram_chat_id = {cid} ({name}) to {cfg['_path']}")
        else:
            print(f"Chat id: {cid} ({name}). Set TELEGRAM_CHAT_ID={cid}")
    if telegram(cfg, f"KV bot: Telegram is connected ({cfg['symbol']}, signals only)."):
        print("Test message sent. Check Telegram.")
        return 0
    print("Test message failed, see the error above (usually a wrong chat id or no /start yet).")
    return 1


def tg_ready(cfg):
    return bool(cfg["telegram_token"] and cfg["telegram_chat_id"])


def notify(cfg, text, db=None):
    """Send to Telegram; with a db, undelivered messages are queued for retry."""
    log.info("NOTIFY: %s", text)
    if not tg_ready(cfg):
        return
    if telegram(cfg, text) or db is None:
        return
    db.execute("INSERT INTO outbox(text) VALUES(?)", (text,))
    db.execute("DELETE FROM outbox WHERE id NOT IN (SELECT id FROM outbox ORDER BY id DESC LIMIT 50)")
    db.commit()


def flush_outbox(cfg, db):
    if not tg_ready(cfg):
        return
    for row in db.execute("SELECT id, text FROM outbox ORDER BY id").fetchall():
        if not telegram(cfg, "[resent] " + row["text"]):
            return
        db.execute("DELETE FROM outbox WHERE id=?", (row["id"],))
        db.commit()


def once_a_day(cfg, db, key, text):
    """Send `text` at most once per UTC+7 day for this key."""
    today = str(local_day(time.time()))
    if meta_get(db, key) == today:
        return False
    meta_set(db, key, today)
    notify(cfg, text, db)
    return True
