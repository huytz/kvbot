"""The running bot: one pass per 15m close, housekeeping and the loop."""

import time

import requests

from .core import M15, fmt, iso, local_day, local_time, log
from .config import config_problems, load_config
from .market import fetch_klines
from .journal import book_line, meta_get, meta_set, metrics_line, stats
from .telegram import TRADE, deliver, flush_outbox, ops, once_a_day, poll_commands, push, telegram, tg_ready
from .news import all_events, big_events, news_followup, next_news_wake, refresh_calendar
from .trend import get_view, refresh_trend, view_cfg, views_report
from .strategies.keyvolume import run_pass
from .chart import TREND_TEXT, send_chart, send_signal
from .strategies.pullback import open_line, pb_stops, pullback_pass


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


def status_text(cfg, db, word="/status"):
    """Answer to a command from the chat: what is open, the closed book, when the bot last ran."""
    if word == "/help":
        return "/status: open signals, closed results and the last run. Signals arrive by themselves."
    rows = db.execute("SELECT * FROM pullback ORDER BY entry_ts").fetchall()
    opn = [open_line(r) for r in rows if r["status"] == "open"]
    done = [{"status": "tp" if r["result_r"] > 0 else "sl", "result_r": r["result_r"],
             "close_time": str(r["exit_ts"])} for r in rows if r["status"] == "closed"]
    last = int(meta_get(db, "last_pass", 0))
    view = get_view(db) if cfg["trend"] == "auto" else None
    return "\n".join(
        [f"Status · last run {local_time(last) if last else 'never'} · "
         f"{len(db.execute('SELECT 1 FROM outbox').fetchall())} message(s) waiting"]
        + (opn or ["No open signal"]) + [" ".join(metrics_line("closed", done).split())]
        + ([f"Trend view of {cfg['symbol']}: {view['trend']} ({view['source']}, "
            f"{local_time(view['ts'])})"] if view else []))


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
        pb_stops(cfg, db, now, push)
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
        poll_commands(cfg, db, wake, lambda word: status_text(cfg, db, word))
        if wake < until and cfg["pullback"]:
            try:
                pb_stops(cfg, db, int(time.time()), push)
            except Exception:                            # noqa: BLE001
                log.exception("stop check failed")
