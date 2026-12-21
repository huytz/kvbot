"""Telegram messages, photos, the retry outbox and setup checks."""

import json
import os
import re
import time

import requests

from .core import local_day, log, say
from .journal import meta_get, meta_set


SIGNAL = re.compile(r"\[TRADE\] (LONG|SHORT) \S+ · ")   # how every signal message starts


def blocked(cfg, text):
    """With signal_only, anything that is not one LONG or SHORT signal stays off Telegram."""
    if not cfg.get("signal_only") or SIGNAL.match(text):
        return False
    log.warning("not a signal, kept off Telegram: %s", text[:80])
    return True


def telegram(cfg, text, html=False, reply=False):
    """Send one message, True on success. Never logs the URL: it holds the token.
    `reply` marks an answer to the user's own command, the only non-signal that may go out."""
    if not reply and blocked(cfg, text):
        return True                                              # handled: nothing to retry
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


def telegram_photo(cfg, path, caption="", reply=False):
    """Send one image, True on success. Never logs the URL: it holds the token."""
    if not reply and blocked(cfg, caption):
        return True
    url = f"https://api.telegram.org/bot{cfg['telegram_token']}/sendPhoto"
    try:
        with open(path, "rb") as f:
            r = requests.post(url, data={"chat_id": cfg["telegram_chat_id"], "caption": caption[:CAPTION_MAX]},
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
    if telegram(cfg, f"KV bot: Telegram is connected ({cfg['symbol']}, signals only).", reply=True):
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


TRADE, CONTEXT = "[TRADE] ", "[CONTEXT] "
CAPTION_MAX = 1000                                      # Telegram caps captions at 1024


def context(cfg, db, text):
    """Background, not a trade: logged only, or sent with a tag when signal_only is off."""
    if cfg["signal_only"]:
        return log.info("CONTEXT: %s", text)
    notify(cfg, CONTEXT + text, db)


def ops(cfg, db, text):
    """The bot's own status and errors: logged only when signal_only is on."""
    if cfg["signal_only"]:
        return log.warning("STATUS: %s", text)
    notify(cfg, text, db)


def deliver(cfg, db, text):
    """Route one message: tagged trades go out, anything else is context."""
    notify(cfg, text, db) if text.startswith(TRADE) else context(cfg, db, text)


def push(cfg, text):
    """Send one message that is already in the outbox: True when it can be dropped from there."""
    log.info("NOTIFY: %s", text)
    return telegram(cfg, text) if tg_ready(cfg) else True


def resent(text):
    """Mark a delayed message on its first line, so the headline stays the signal."""
    head, _, rest = text.partition("\n")
    return head + say(" · resent, delayed", " · gửi lại, bị trễ") + ("\n" + rest if rest else "")


COMMANDS = ("/status", "/help", "/list", "/add", "/remove", "/check")


def poll_commands(cfg, db, until, answer):
    """Wait until `until`, answering commands from the configured chat meanwhile."""
    while True:
        left = until - time.time()
        if left <= 0:
            return
        if not (cfg["commands"] and tg_ready(cfg)):
            return time.sleep(left)
        wait = int(min(25, max(1, left)))
        try:
            offset = meta_get(db, "tg_offset")
            r = requests.get(f"https://api.telegram.org/bot{cfg['telegram_token']}/getUpdates",
                             params={"timeout": wait, "offset": int(offset) if offset else -1,
                                     "allowed_updates": json.dumps(["message"])}, timeout=wait + 15)
            updates = r.json().get("result", []) if r.ok else None
            if not r.ok:                                         # e.g. 409: another reader
                log.warning("telegram commands refused: %s %s", r.status_code, r.text[:200])
        except (requests.RequestException, ValueError) as e:
            log.warning("telegram commands failed: %s", type(e).__name__)   # never the URL
            updates = None
        if updates is None:
            time.sleep(min(30, max(0, until - time.time())))
            continue
        for u in updates:
            msg = u.get("message") or {}
            words = str(msg.get("text", "")).split()[:3]
            word = words[0].split("@")[0] if words else ""
            mine = str((msg.get("chat") or {}).get("id")) == str(cfg["telegram_chat_id"])
            if offset and mine and word in COMMANDS:             # backlog is skipped
                log.info("COMMAND: %s", " ".join([word] + words[1:]))
                text = answer(word, " ".join(words[1:]))
                if text:                                         # None: the answer comes later
                    telegram(cfg, text, reply=True)
        if updates:
            meta_set(db, "tg_offset", updates[-1]["update_id"] + 1)
        elif not offset:
            meta_set(db, "tg_offset", 1)                         # nothing waiting: start from now


def flush_outbox(cfg, db):
    if not tg_ready(cfg):
        return
    for row in db.execute("SELECT id, text FROM outbox ORDER BY id").fetchall():
        if not telegram(cfg, resent(row["text"])):
            return
        db.execute("DELETE FROM outbox WHERE id=?", (row["id"],))
        db.commit()


def once_a_day(cfg, db, key, text):
    """Send `text` at most once per UTC+7 day for this key."""
    today = str(local_day(time.time()))
    if meta_get(db, key) == today:
        return False
    meta_set(db, key, today)
    ops(cfg, db, text)
    return True
