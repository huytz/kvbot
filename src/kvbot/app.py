"""The running bot: one pass per 15m close, housekeeping and the loop."""

import os
import threading
import time

import requests

from .core import M15, fmt, iso, local_day, local_time, log, say
from .core import word as tr
from .config import config_problems, load_config, save_key
from .market import fetch_klines
from .journal import book_line, meta_get, meta_set, metrics_line, stats
from .telegram import (TRADE, deliver, flush_outbox, ops, once_a_day, poll_commands, push, telegram,
                       telegram_photo, tg_ready)
from .elliott import FRAMES, send_wave_chart
from .news import all_events, big_events, news_followup, next_news_wake, refresh_calendar
from .trend import get_view, refresh_trend, view_cfg, views_report
from .strategies.keyvolume import run_pass
from .chart import TREND_TEXT, send_chart, send_signal
from .strategies.pullback import WARMUP, open_line, pb_stops, pullback_pass


def run_cfg(cfg, db, now):
    """Config one pass works with: stored trend view and every known event filled in."""
    return dict(view_cfg(cfg, db, now), events=all_events(cfg, db))


def report_config(cfg, db, problems):
    """Tell the user once when the config turns bad, and once when it is fine again."""
    text = "; ".join(problems)
    if text == meta_get(db, "cfg_error", ""):
        return
    meta_set(db, "cfg_error", text)
    ops(cfg, db, f"KV bot: config.json has problems – {text}" if text
        else "KV bot: config.json is valid again")


def reload_config(cfg, db):
    """Re-read the config file; keep the running config while the file is broken."""
    try:
        new = load_config(cfg["_path"])
        problems = config_problems(new)
    except Exception as e:                                       # noqa: BLE001
        new, problems = None, [f"cannot read the file ({e}), keeping the previous config"]
    report_config(cfg, db, problems)
    if new is not None and not problems:
        cfg.clear()
        cfg.update(new)


def weekly_views(cfg, db, now):
    """On Mondays, send how the recorded trend views scored against price."""
    rows = db.execute("SELECT * FROM views ORDER BY ts").fetchall()
    if not rows or local_day(now).weekday() != 0 or not tg_ready(cfg):
        return
    try:                                                         # table needs HTML: no outbox
        telegram(cfg, views_report(rows, fetch_klines(cfg["symbol"], "1h", 999, int(now)), html=True),
                 html=True)
    except Exception as e:                                       # noqa: BLE001
        log.error("views report failed: %s", e)


def daily_text(cfg, db):
    """The daily alive message: both books and the open pullback positions."""
    pb = db.execute("SELECT * FROM pullback WHERE status='open' ORDER BY entry_ts").fetchall()
    kv = f"15m Key Volume: {book_line(db)}, {stats(db)[3]} open · " if cfg["keyvolume"] else ""
    rows = [f"KV bot is running · {kv}4h pullback: {len(pb)} open"]
    return "\n".join(rows + ["  " + open_line(r) for r in pb])


def book_vi(done):
    wins, total = sum(t["result_r"] > 0 for t in done), sum(t["result_r"] for t in done)
    return (f"Đã đóng {len(done)} lệnh · thắng {wins * 100 // max(1, len(done))}% · tổng {total:+.2f}R"
            if done else "Chưa có lệnh nào đóng")


def status_text(cfg, db, word="/status"):
    """Answer to a command from the chat: what is open, the closed book, when the bot last ran."""
    if word == "/help":
        return say(
            "/status: open signals, closed results and the last run. Signals arrive by themselves.\n"
            "/list: the watched symbols · /add STRK · /remove STRK\n"
            "/check STRK: an Elliott wave count chart of any symbol (1d; /check STRK 1w for weekly)",
            "/status: lệnh đang mở, kết quả đã đóng và lần chạy gần nhất. Tín hiệu tự gửi về.\n"
            "/list: các mã đang theo dõi · /add STRK · /remove STRK\n"
            "/check STRK: hình đếm sóng Elliott của một mã bất kỳ (khung 1d; /check STRK 1w cho khung tuần)")
    rows = db.execute("SELECT * FROM pullback ORDER BY entry_ts").fetchall()
    opn = [open_line(r) for r in rows if r["status"] == "open"]
    done = [{"status": "tp" if r["result_r"] > 0 else "sl", "result_r": r["result_r"],
             "close_time": str(r["exit_ts"])} for r in rows if r["status"] == "closed"]
    last = int(meta_get(db, "last_pass", 0))
    view = get_view(db) if cfg["trend"] == "auto" else None
    return "\n".join(
        [f"{say('Status · last run', 'Trạng thái · chạy gần nhất')} "
         f"{local_time(last) if last else say('never', 'chưa chạy')} · "
         f"{len(db.execute('SELECT 1 FROM outbox').fetchall())} {say('message(s) waiting', 'tin đang chờ gửi')}"]
        + (opn or [say("No open signal", "Không có lệnh mở")]) + [say(" ".join(metrics_line("closed", done).split()), book_vi(done))]
        + ([f"{say('Trend view of', 'Xu hướng')} {cfg['symbol']}: {tr(view['trend'])} ({view['source']}, "
            f"{local_time(view['ts'])})"] if view else []))


MAX_SYMBOLS = 15


def watchlist(cfg, db, word, arg):
    """/list, /add SYM, /remove SYM: edit pullback_symbols in the config file from the chat."""
    syms = list(cfg["pullback_symbols"])
    if word == "/list":
        return say("Watching (4h pullback): ", "Đang theo dõi (4h pullback): ") + ", ".join(syms)
    sym = symbol_of(arg)
    if not sym:
        return f"{say('Usage', 'Cách dùng')}: {word} STRK"
    if word == "/add":
        if sym in syms:
            return say(f"{sym} is already watched", f"{sym} đã có trong danh sách")
        if len(syms) >= MAX_SYMBOLS:
            return say(f"The list is full ({MAX_SYMBOLS} symbols): /remove one first",
                       f"Danh sách đã đầy ({MAX_SYMBOLS} mã): /remove bớt một mã trước")
        try:
            bars = fetch_klines(sym, "4h", 999, int(time.time()), cfg["pullback_market"])
        except Exception:                                # noqa: BLE001
            return say(f"{sym} was not found on Binance ({cfg['pullback_market']}): not added",
                       f"Không tìm thấy {sym} trên Binance ({cfg['pullback_market']}): chưa thêm")
        if len(bars) < WARMUP + 10:
            return say(f"{sym} has only {len(bars)} 4h candles, EMA200 needs {WARMUP + 10}: not added",
                       f"{sym} mới có {len(bars)} nến 4h, EMA200 cần {WARMUP + 10}: chưa thêm")
        syms.append(sym)
        note = say(f"Added {sym}: watched from the next 4h close. Not backtested, treat its signals with care",
                   f"Đã thêm {sym}: theo dõi từ lần đóng nến 4h kế tiếp. Chưa backtest, cẩn trọng với tín hiệu")
    else:
        if sym not in syms:
            return say(f"{sym} is not in the list", f"{sym} không có trong danh sách")
        if db.execute("SELECT 1 FROM pullback WHERE symbol=? AND status='open'", (sym,)).fetchone():
            return say(f"{sym} has an open signal: remove it after that closes",
                       f"{sym} đang có lệnh mở: bỏ sau khi lệnh đóng")
        if len(syms) == 1:
            return say("The last symbol cannot be removed", "Không thể bỏ mã cuối cùng")
        syms.remove(sym)
        note = say(f"Removed {sym}", f"Đã bỏ {sym}")
    if not cfg.get("_path") or not os.path.exists(cfg["_path"]):
        return say("No config file to save to: nothing changed", "Không có file cấu hình để lưu: chưa đổi gì")
    save_key(cfg["_path"], "pullback_symbols", syms)
    cfg["pullback_symbols"] = syms
    return f"{note}\n{say('Watching', 'Đang theo dõi')}: " + ", ".join(syms)


def symbol_of(arg):
    sym = arg.upper()
    sym = sym if sym.endswith("USDT") else sym + "USDT"
    return sym if arg and sym.isalnum() and len(sym) <= 20 else None


DRAWING = threading.Lock()                               # one Elliott chart at a time


def start_wave_chart(cfg, sym, tf):
    """Draw the Elliott chart in the background (the Claude call takes a minute or two)."""
    if not DRAWING.acquire(blocking=False):
        return say("Elliott chart: another one is being drawn, ask again in a minute",
                   "Hình sóng Elliott: đang vẽ một hình khác, hỏi lại sau một phút")

    def work(c=dict(cfg)):
        try:
            send_wave_chart(c, sym, tf, lambda c, path, cap: telegram_photo(c, path, cap, reply=True),
                            lambda c, text: telegram(c, text, reply=True))
        finally:
            DRAWING.release()

    threading.Thread(target=work, daemon=True).start()
    return None                                          # the picture follows by itself


def check(cfg, db, arg):
    """/check SYM [1d|1w]: an Elliott count chart of any symbol; the picture is the whole answer."""
    parts = arg.split()
    sym, tf = symbol_of(parts[0] if parts else ""), (parts[1].lower() if len(parts) > 1 else "1d")
    if not sym or tf not in FRAMES:
        return say("Usage: /check STRK or /check STRK 1w", "Cách dùng: /check STRK hoặc /check STRK 1w")
    return start_wave_chart(cfg, sym, tf)


def command(cfg, db, word, arg=""):
    """Answer one chat command."""
    if word == "/check":
        return check(cfg, db, arg)
    if word in ("/list", "/add", "/remove"):
        return watchlist(cfg, db, word, arg)
    return status_text(cfg, db, word)


def ping(cfg):
    """Dead-man's switch: tell the monitoring address that this pass ended well."""
    if not cfg["healthcheck_url"]:
        return
    try:
        requests.get(cfg["healthcheck_url"], timeout=10)
    except requests.RequestException as e:
        log.warning("healthcheck ping failed: %s", type(e).__name__)


def housekeeping(cfg, db, trend, bars=None):
    """Daily alive message and a warning when no level-3 event is left in the calendar."""
    now = time.time()
    hb = cfg["heartbeat_hour"]
    if hb is not None and 0 <= hb <= int(local_time(now, "%H")):
        if once_a_day(cfg, db, "last_heartbeat", daily_text(cfg, db)) and bars and not cfg["signal_only"]:
            send_chart(cfg, db, bars, trend, f"{cfg['symbol']} M15 · {TREND_TEXT.get(trend, trend)}")
            weekly_views(cfg, db, now)
    if cfg["events_source"] == "claude":                  # the calendar is looked up for us
        return
    future = any(t > now for t, *_ in big_events(cfg["events"]))
    flag = meta_get(db, "events_empty", "0")
    if not future and flag != "1":
        meta_set(db, "events_empty", "1")
        ops(cfg, db, "KV bot: no level-3 news left, the quiet window is off. "
                     "Update events in config.json.")
    elif future and flag == "1":
        meta_set(db, "events_empty", "0")


def once(cfg, db):
    flush_outbox(cfg, db)
    now = int(time.time())
    extra = max(0, int(cfg["catchup_bars"]))
    auto = cfg["trend"] == "auto"
    first = auto and get_view(db) is None
    due = auto and now - int(meta_get(db, "trend_checked", 0)) >= cfg["trend_refresh_min"] * 60
    send = lambda c, t: deliver(c, db, t)                        # noqa: E731
    try:
        bars = fetch_klines(cfg["symbol"], "15m", min(cfg["window"] + extra, 999), now)
        bars4h = fetch_klines(cfg["symbol"], "4h", 200 if auto else 60, now)
        bars1d = fetch_klines(cfg["symbol"], "1d", 200, now) if first or due else None
    except Exception as e:                                       # noqa: BLE001
        log.error("data failure: %s", e)
        once_a_day(cfg, db, "last_failure_notice", "KV bot: cannot fetch price data")
        return
    last = int(meta_get(db, "last_bar", 0))
    todo = [j for j in range(len(bars)) if bars[j][0] > last]
    if not last:
        todo = todo[-1:]                                  # first run: no history to catch up
    if len(todo) > extra + 1:
        log.warning("%d missed candles are too old to replay", len(todo) - extra - 1)
        todo = todo[-(extra + 1):]
    if first:                                             # no view yet: need one to trade
        refresh_trend(cfg, db, bars4h, bars1d, now, send)
    run = run_cfg(cfg, db, now)
    trend = run["trend"]
    new = done = 0
    for j in todo:
        late = j < len(bars) - 1
        when = local_time(bars[j][0] + M15, "%H:%M")
        if cfg["keyvolume"]:
            trend, a, b = run_pass(run, db, bars, bars4h, send=send,
                                   j=j, tag=f"[catch-up {when}] " if late else "")
            new, done = new + len(a), done + len(b)
        meta_set(db, "last_bar", bars[j][0])
    if new:                                               # picture of the new setup
        send_chart(run, db, bars, trend, f"{TRADE}{cfg['symbol']} M15 · new signal")
    if cfg["pullback"]:
        pullback_pass(cfg, db, now, push, send_signal)
        pb_stops(cfg, db, now, push, send_signal)
    if due and not first:                                 # after the signals: it can be slow
        refresh_trend(cfg, db, bars4h, bars1d, now, send)
    if cfg["events_source"] == "claude" and \
            now - int(meta_get(db, "calendar_checked", 0)) >= cfg["calendar_refresh_hours"] * 3600:
        refresh_calendar(cfg, db, now, send)
    run = run_cfg(cfg, db, now)                           # calendar may have changed
    news_followup(run, db, time.time(), send)
    housekeeping(run, db, trend, bars)
    n, pct, tot, opn = stats(db)
    meta_set(db, "last_pass", now)
    ping(cfg)
    log.info("%s close %s · trend %s · bars %d · new %d · closed %d · book %d closed %d%% %+.2fR %d open",
             iso(bars[-1][0] + M15), fmt(bars[-1][4]), trend, len(todo), new, done, n, pct, tot, opn)


def loop(cfg, db):
    log.info("KV bot started for %s (signals only, no orders)", cfg["symbol"])
    while True:                                          # first pass right at start-up
        try:
            reload_config(cfg, db)
            once(cfg, db)
        except Exception as e:                           # noqa: BLE001
            log.exception("pass failed")
            once_a_day(cfg, db, "last_crash_notice",
                       f"KV bot: a pass failed ({type(e).__name__}), see the log")
        now = time.time()
        nxt = (int(now) // M15 + 1) * M15 + 20          # 20 s after each 15m close
        nxt = next_news_wake(run_cfg(cfg, db, now), now, nxt)   # or just after level-3 news
        watch_stops(cfg, db, max(now + 1, nxt))


def watch_stops(cfg, db, until):
    """Wait for the next pass; each minute check open pullback stops on 1m candles."""
    while True:
        now = time.time()
        if now >= until:
            return
        wake = min(until, (int(now) // 60 + 1) * 60 + 5)   # 5 s after each 1m close
        poll_commands(cfg, db, wake, lambda word, arg: command(cfg, db, word, arg))
        if wake < until and cfg["pullback"]:
            try:
                pb_stops(cfg, db, int(time.time()), push, send_signal)
            except Exception:                            # noqa: BLE001
                log.exception("stop check failed")
