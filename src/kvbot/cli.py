"""Crypto signal bot: Key Volume SFP on BTCUSDT 15m, EMA200 + RSI pullback on 4h.

SIGNALS ONLY, NO ORDERS. No Binance API key needed.

Rules:
- Trend is set by hand in config ("down" / "up" / "unclear"), or "auto": every
  `trend_refresh_min` the local `claude` CLI reads the 1d and 4h candles, gives an
  Elliott view (trend + invalidation) and the bot follows it. If the CLI fails, or
  `trend_source` is "swing", a rule-based swing structure of 4h and 1d is used.
- A closed 4h candle beyond the invalidation latches the trend to "unclear" until
  the trend or the invalidation changes. Only with-trend setups are reported.
- Setup = sweep of a level (Key Volume zone edge, swing high/low with N bars each
  side, previous-day high/low) + close back on the sweep candle or the next one
  + a confirmation close beyond the sweep candle's opposite extreme within
  `confirm_bars` candles, with no close back beyond the level and no SL touch.
- Selectivity: volume >= 1.5x avg20 on close-back or confirm candle, R/R >= 1.5 to
  the NEAREST level price has not reached yet, SL distance >= 0.2%, no repeat soon
  after an SL near the same entry, at most 3 live signals per UTC+7 day (missed and
  expired ones do not count), nothing inside a news quiet window.
- News: `events` in the config, plus (events_source "claude") a calendar the local
  `claude` CLI looks up on the web. The bot warns before a level-3 release and, with
  "claude", sends the published figures a few minutes after it.
- Journal in SQLite. A signal fills when price reaches `entry` (middle of the entry
  zone) and TP is never counted on the fill candle. Records are resolved candle by
  candle (fill, TP, SL, missed, expired); every change of state is sent to Telegram.
- Candles missed while the machine slept or data failed are replayed on the next
  pass (up to `catchup_bars`). Unsent Telegram messages are queued and retried.

Modes:
  python -m kvbot                 run forever, once after every 15m close
  python -m kvbot --once          one pass, then exit (for cron)
  python -m kvbot --trend         refresh the auto trend now and print it
  python -m kvbot --views         score the recorded trend views against price
  python -m kvbot --patterns f.png draw the chart patterns of the stored view
  python -m kvbot --telegram-test check the token, find the chat id, send a test
  python -m kvbot --chart f.png   draw the current chart into a PNG file
  python -m kvbot --replay f.csv  walk a CSV of 15m candles bar by bar and print
                                  every signal and the final statistics
  python -m kvbot --filters       skipped setups followed as if taken, per filter
  python -m kvbot --pullback      open and closed 4h pullback positions
  python -m kvbot --pullback-replay f.csv  backtest the 4h pullback strategy"""

import argparse
import json
import logging
import logging.handlers
import os
import sys
import time

from .core import log
from .config import config_problems, load_config
from .market import fetch_klines
from .journal import filters_report, open_db
from .telegram import notify, telegram_test, tg_ready
from .patterns import pattern_chart
from .trend import get_view, refresh_trend, swing_view, views_report
from .strategies.keyvolume import replay
from .chart import draw_chart
from .strategies.pullback import pullback_replay, pullback_report
from .app import loop, once, report_config, run_cfg


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--replay", metavar="CSV")
    ap.add_argument("--holdout", type=int, default=30, metavar="PCT")
    ap.add_argument("--filters", action="store_true")
    ap.add_argument("--pullback", action="store_true")
    ap.add_argument("--pullback-replay", metavar="CSV")
    ap.add_argument("--trend", action="store_true")
    ap.add_argument("--views", action="store_true")
    ap.add_argument("--patterns", metavar="PNG")
    ap.add_argument("--telegram-test", action="store_true")
    ap.add_argument("--chart", metavar="PNG")
    ap.add_argument("--log-file", metavar="PATH", help="log here, rotated at 5 MB (3 old files kept)")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=[
        logging.handlers.RotatingFileHandler(a.log_file, maxBytes=5_000_000, backupCount=3,
                                             encoding="utf-8")] if a.log_file else None)
    cfg = load_config(a.config)
    if a.replay:
        replay(cfg, a.replay, a.holdout)
        return
    if a.pullback_replay:
        pullback_replay(cfg, a.pullback_replay, a.holdout)
        return
    if a.telegram_test:
        return telegram_test(cfg)
    db = open_db(cfg["db_path"])
    if not tg_ready(cfg):
        log.warning("Telegram is not configured: signals go to the log only")
    report_config(cfg, db, config_problems(cfg))
    if a.chart:
        now = int(time.time())
        bars = fetch_klines(cfg["symbol"], "15m", cfg["window"], now)
        run = run_cfg(cfg, db, now)
        print(draw_chart(run, db, bars, run["trend"], a.chart))
    elif a.patterns:
        now, base = int(time.time()), os.path.splitext(a.patterns)[0]
        b4 = fetch_klines(cfg["symbol"], "4h", 200, now)
        b1 = fetch_klines(cfg["symbol"], "1d", 200, now)
        pats = (get_view(db) or {}).get("patterns", [])
        for k, pat in enumerate(pats):
            print(pattern_chart(cfg, pat, b4, b1, f"{base}{'-%d' % (k + 1) if k else ''}.png"))
        if not pats:
            print("No pattern in the stored view.")
    elif a.filters:
        print(filters_report(db))
    elif a.pullback:
        print(pullback_report(db))
    elif a.views:
        rows = db.execute("SELECT * FROM views ORDER BY ts").fetchall()
        bars = fetch_klines(cfg["symbol"], "1h", 999, int(time.time())) if rows else []
        print(views_report(rows, bars))
    elif a.trend:
        now = int(time.time())
        b4 = fetch_klines(cfg["symbol"], "4h", 200, now)
        b1 = fetch_klines(cfg["symbol"], "1d", 200, now)
        view = refresh_trend(cfg, db, b4, b1, now, lambda c, t: notify(c, t, db))
        print(json.dumps({"view": view, "swing": swing_view(b4, b1, cfg)}, ensure_ascii=False, indent=2))
    elif a.once:
        once(cfg, db)
    else:
        loop(cfg, db)


if __name__ == "__main__":
    sys.exit(main())
