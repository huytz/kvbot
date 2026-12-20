"""Tests for pullback."""
import unittest
from unittest import mock

import json

from kvbot.core import H4, iso
from kvbot.explain import signal_context, verdict
from kvbot.journal import meta_get, meta_set, open_db
from kvbot.core import M15
from kvbot.strategies.pullback import WARMUP, backtest, pb_cost, pb_stops, pb_symbol, pullback_pass
from kvbot.telegram import flush_outbox
from tests.helpers import CFG, walk


class PullbackTest(unittest.TestCase):
    def test_live_passes_match_the_backtest(self):
        bars, db = walk(), open_db(":memory:")
        cfg = dict(CFG, fee_taker_pct=0.05, slippage_pct=0.02)
        meta_set(db, "pb_last_X", bars[WARMUP - 1][0])
        msgs = []
        for k in range(WARMUP, len(bars)):
            msgs += pb_symbol(cfg, db, "X", bars[:k + 1])
        live = [(r["entry_ts"], r["side"], round(r["result_r"], 3)) for r in
                db.execute("SELECT * FROM pullback WHERE status='closed' ORDER BY entry_ts")]
        back = [(t, s, round(r, 3)) for t, s, r in backtest("X", bars, pb_cost(cfg))]
        self.assertGreater(len(back), 5)
        self.assertEqual(live, back)
        self.assertTrue(any("\nClosed at" in m for m in msgs) and any("\nEntry" in m for m in msgs))
        self.assertTrue(all(m.split(" ")[1] in ("LONG", "SHORT") and m.startswith("[TRADE] ") for m in msgs))
        self.assertLessEqual(db.execute("SELECT COUNT(*) FROM pullback WHERE status='open'").fetchone()[0], 1)

    def test_entry_is_one_message_with_its_explanation(self):
        bars, db, msgs = walk(), open_db(":memory:"), []
        db.execute("INSERT INTO meta VALUES('trend_view', ?)", (json.dumps(
            {"trend": "up", "invalidation": 90, "trend_1d": "down", "trend_4h": "up", "source": "claude",
             "reason": "wave 3", "ts": 1, "patterns": [{"name": "Triangle", "direction": "bearish",
                                                        "status": "forming", "score": 80}]}),))
        cfg = dict(CFG, trend="auto", events=[{"name": "CPI", "importance": 3,
                                               "time_utc": iso(bars[-1][0] + H4 + 3600)}])
        meta_set(db, "pb_last_X", bars[WARMUP - 1][0])
        for k in range(WARMUP, len(bars)):
            msgs += pb_symbol(cfg, db, "X", bars[:k + 1],
                              explain=lambda side, ts: signal_context(cfg, db, side, ts))
        short = [m for m in msgs if m.startswith("[TRADE] SHORT X · 4h pullback\nEntry")]
        long = [m for m in msgs if m.startswith("[TRADE] LONG X · 4h pullback\nEntry")]
        self.assertTrue(short and long)
        for m in short + long:
            rows = m.split("\n")
            self.assertTrue(rows[1].startswith("Entry ") and rows[3] == "Why this signal")
            self.assertIn("• Setup: 4h close", rows[4])
            self.assertIn("• Trend view (claude): up · 1d down, 4h up · invalid on a 4h close below 90", rows[5])
            self.assertEqual(rows[6], "  wave 3")
        self.assertTrue(all("below 90 → ⚠ AGAINST" in m and "80/100 → agrees" in m for m in short))
        self.assertTrue(all("below 90 → agrees" in m and "80/100 → ⚠ AGAINST" in m for m in long))
        self.assertTrue(signal_context(cfg, db, "long", bars[-1][0] + H4)[-1].startswith("• News: CPI at"))
        self.assertFalse(any("News" in x for x in signal_context(cfg, db, "long", bars[0][0])))
        self.assertEqual(verdict("unclear", "long"), "neutral")

    def test_pass_runs_once_per_4h_close(self):
        bars, db, sent = walk(), open_db(":memory:"), []
        now = bars[-1][0] + H4 + 60
        cfg = dict(CFG, pullback_symbols=["AAAUSDT", "BBBUSDT"])
        with mock.patch("kvbot.strategies.pullback.fetch_klines", return_value=bars) as f:
            pullback_pass(cfg, db, now, lambda c, t: sent.append(t))
            pullback_pass(cfg, db, now + 900, lambda c, t: sent.append(t))
        self.assertEqual(f.call_count, 2)                     # two symbols, first pass only
        self.assertEqual(meta_get(db, "pb_checked"), str(bars[-1][0]))
        self.assertTrue(meta_get(db, "pb_last_AAAUSDT") and meta_get(db, "pb_last_BBBUSDT"))


def first_entry(bars):
    """Index of the first candle of `bars` that opens a position."""
    db = open_db(":memory:")
    meta_set(db, "pb_last_X", bars[WARMUP - 1][0])
    return next(k for k in range(WARMUP, len(bars)) if pb_symbol(CFG, db, "X", bars[:k + 1]))


class DeliveryTest(unittest.TestCase):
    def test_one_failing_symbol_does_not_lose_the_others(self):
        bars, db, sent = walk(), open_db(":memory:"), []
        bars = bars[:first_entry(bars) + 1]                       # the last candle opens a position
        now = bars[-1][0] + H4 + 60
        cfg = dict(CFG, pullback_symbols=["AAAUSDT", "BBBUSDT"], chart=False)
        down = [True]

        def fetch(sym, tf, n, now_, market):
            if sym == "BBBUSDT" and down[0]:
                raise RuntimeError("no data")
            return bars

        with mock.patch("kvbot.strategies.pullback.fetch_klines", fetch):
            pullback_pass(cfg, db, now, lambda c, t: sent.append(t))
            self.assertEqual(len(sent), 1)                        # AAA went out although BBB failed
            self.assertIsNone(meta_get(db, "pb_checked"))
            down[0] = False
            pullback_pass(cfg, db, now + 900, lambda c, t: sent.append(t))
        self.assertEqual([m.split(" · ")[0].split()[-1] for m in sent], ["AAA", "BBB"])   # no repeat
        self.assertEqual(meta_get(db, "pb_checked"), str(bars[-1][0]))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 0)

    def test_unsent_signal_stays_in_the_outbox(self):
        bars, db, sent = walk(), open_db(":memory:"), []
        k = first_entry(bars)
        cfg = dict(CFG, pullback_symbols=["AAAUSDT"])
        with mock.patch("kvbot.strategies.pullback.fetch_klines", return_value=bars[:k + 1]):
            pullback_pass(cfg, db, bars[k][0] + H4 + 60, lambda c, t: False)       # Telegram is down
        self.assertEqual(db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 1)
        with mock.patch("kvbot.telegram.telegram", lambda c, t, html=False: sent.append(t) or True):
            flush_outbox(cfg, db)
        head = sent[0].split("\n")[0]
        self.assertTrue(head.startswith("[TRADE] ") and head.endswith("· 4h pullback · resent, delayed"))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 0)

    def test_catch_up_entry_is_marked_late(self):
        bars = walk()
        k = first_entry(bars)
        db = open_db(":memory:")
        meta_set(db, "pb_last_X", bars[k - 2][0])                 # the bot slept through 3 closes
        entry = next(m for m in pb_symbol(CFG, db, "X", bars[:k + 3]) if "\nEntry" in m)
        self.assertIn("4h pullback · LATE by 8h\n", entry)
        self.assertIn("• LATE: this candle closed at", entry)
        db = open_db(":memory:")
        meta_set(db, "pb_last_X", bars[k - 1][0])
        self.assertNotIn("LATE", pb_symbol(CFG, db, "X", bars[:k + 1])[0])

    def test_stop_is_seen_on_15m_candles(self):
        db, sent = open_db(":memory:"), []
        t0 = 1_800_000_000 - 1_800_000_000 % H4
        db.execute("INSERT INTO pullback(symbol, side, entry_ts, entry, sl0, sl, best, last_ts, sl_sent, "
                   "status) VALUES('BTCUSDT','short',?,100,102,101,99,?,101,'open')", (t0 - H4, t0))
        m15 = [(t0 + H4 - 30 * M15 + i * M15, 99, 100, 98, 99, 1.0) for i in range(34)]
        now = m15[-1][0] + M15
        with mock.patch("kvbot.strategies.pullback.fetch_klines", return_value=m15) as f:
            pb_stops(CFG, db, now, lambda c, t: sent.append(t))
            self.assertEqual(sent, [])                            # no candle reached 101
            m15[5] = (m15[5][0], 99, 150, 98, 99, 1.0)            # before this 4h candle: ignored
            pb_stops(CFG, db, now, lambda c, t: sent.append(t))
            self.assertEqual(sent, [])
            m15[-1] = (m15[-1][0], 99, 101.5, 98, 100, 1.0)
            pb_stops(CFG, db, now, lambda c, t: sent.append(t))
            pb_stops(CFG, db, now, lambda c, t: sent.append(t))   # already closed: nothing more
            self.assertEqual(f.call_args[0][4], "perp")
        self.assertEqual(len(sent), 1)
        self.assertTrue(sent[0].startswith("[TRADE] SHORT BTC · 4h pullback\nClosed at 101 · -0.50R"))
        row = db.execute("SELECT * FROM pullback").fetchone()
        self.assertEqual((row["status"], row["exit"], row["exit_ts"]), ("closed", 101, now))
        db.execute("UPDATE pullback SET status='open', last_ts=?", (t0 - H4,))   # 4h pass is behind
        with mock.patch("kvbot.strategies.pullback.fetch_klines", return_value=m15) as f:
            pb_stops(CFG, db, now, lambda c, t: sent.append(t))
        f.assert_not_called()

