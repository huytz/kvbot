"""Tests for keyvolume."""
import unittest
from unittest import mock

from kvbot.config import DEFAULTS
from kvbot.core import M15
from kvbot.journal import filters_report, metrics, open_db
from kvbot.market import read_csv
from kvbot.patterns import build_pattern, settle_patterns
from kvbot.strategies.keyvolume import find_setups, reject_reason, resolve, run_pass
from tests.helpers import SAMPLE, CFG, T0, bar, candles, pattern, short_rec


class ResolveTest(unittest.TestCase):
    def test_edge_touch_is_not_a_fill(self):
        st = resolve(short_rec(), [bar(0, 99.5, 98)], CFG)
        self.assertEqual(st["status"], "pending")

    def test_fill_at_entry_then_tp(self):
        st = resolve(short_rec(), [bar(0, 100.5, 99), bar(1, 99, 95.5)], CFG)
        self.assertEqual((st["status"], st["result_r"]), ("tp", 2.0))

    def test_tp_on_fill_bar_is_not_counted(self):
        st = resolve(short_rec(), [bar(0, 100.5, 95)], CFG)
        self.assertEqual(st["status"], "active")
        again = resolve(st, [bar(0, 100.5, 95)], CFG)
        self.assertEqual(again["status"], "active")

    def test_sl_on_fill_bar(self):
        st = resolve(short_rec(), [bar(0, 102.5, 99)], CFG)
        self.assertEqual((st["status"], st["result_r"]), ("sl", -1.0))

    def test_missed_and_expired(self):
        self.assertEqual(resolve(short_rec(), [bar(0, 99, 95)], CFG)["status"], "missed")
        flat = [bar(i, 99, 98) for i in range(97)]
        self.assertEqual(resolve(short_rec(), flat, CFG)["status"], "expired")

    def test_long_mirror(self):
        rec = short_rec(side="long", sl=98.0, tp=104.0)
        st = resolve(rec, [bar(0, 101, 99.5), bar(1, 104.5, 101)], CFG)
        self.assertEqual(st["status"], "tp")


class SkippedTest(unittest.TestCase):
    def test_bars_before_the_signal_are_ignored(self):
        st = resolve(short_rec(signal_ts=T0 + M15), [bar(0, 100.5, 95), bar(1, 100.5, 99)], CFG)
        self.assertEqual(st["status"], "active")

    def test_fees_come_off_the_result(self):
        cfg = dict(CFG, fee_maker_pct=0.02, fee_taker_pct=0.05, slippage_pct=0.03)
        tp = resolve(short_rec(), [bar(0, 100.5, 99), bar(1, 99, 95.5)], cfg)
        sl = resolve(short_rec(), [bar(0, 102.5, 99)], cfg)
        self.assertEqual((tp["result_r"], sl["result_r"]), (1.98, -1.05))

    def test_metrics_drawdown(self):
        rows = [{"status": s, "result_r": r, "close_time": str(i)} for i, (s, r) in
                enumerate([("tp", 2.0), ("sl", -1.0), ("sl", -1.0), ("tp", 3.0), ("expired", None)])]
        self.assertEqual(metrics(rows), (4, 50, 3.0, 0.75, 2.0))

    def test_rejected_setup_is_followed_as_if_taken(self):
        db = open_db(":memory:")
        st = {"signal_ts": T0 + M15, "side": "short", "level_label": "KV", "level": 101.0,
              "entry_lo": 99.0, "entry_hi": 101.0, "entry": 100.0, "sl": 102.0, "tp": 96.0,
              "rr": 2.0, "price": 99.0, "kv_ratio": 1.0, "sl_pct": 2.0}
        bars = [bar(i, 99, 98) for i in range(41)] + [bar(41, 100.5, 99), bar(42, 99, 95)]
        with mock.patch("kvbot.strategies.keyvolume.find_setups", lambda *a: [st]), \
                mock.patch("kvbot.strategies.keyvolume.effective_trend", lambda *a: "down"):
            run_pass(CFG, db, bars, [], send=lambda *a: None, j=40)
            run_pass(CFG, db, bars, [], send=lambda *a: None, j=42)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM signals").fetchone()[0], 0)
        row = db.execute("SELECT * FROM skipped").fetchone()
        self.assertEqual((row["reason"], row["status"], row["result_r"]), ("volume", "tp", 2.0))
        self.assertIn("skip:volume", filters_report(db))


class SampleDataTest(unittest.TestCase):
    def setUp(self):
        self.bars = read_csv(SAMPLE)

    def test_tp_is_always_ahead_of_price(self):
        seen = 0
        for side in ("short", "long"):
            for j in range(60, len(self.bars)):
                for st in find_setups(self.bars[:j + 1], DEFAULTS, side):
                    seen += 1
                    move = self.bars[st["sweep_idx"]:j + 1]
                    if side == "short":
                        self.assertLess(st["tp"], min(b[3] for b in move))
                        self.assertLess(st["tp"], st["entry"])
                        self.assertGreater(st["sl"], st["entry"])
                    else:
                        self.assertGreater(st["tp"], max(b[2] for b in move))
                        self.assertGreater(st["tp"], st["entry"])
                        self.assertLess(st["sl"], st["entry"])
        self.assertGreater(seen, 0)


class PatternFilterTest(unittest.TestCase):
    def test_confirmed_pattern_blocks_signals_against_it(self):
        db = open_db(":memory:")
        st = {"signal_ts": 1_000_000, "side": "long", "kv_ratio": 9, "rr": 9, "sl_pct": 9, "entry": 100.0}
        pat = {"kind": "head_and_shoulders", "name": "Head and shoulders", "direction": "bearish",
               "status": "confirmed", "score": 80}
        cfg = dict(CFG, events=[], pattern=pat)
        self.assertEqual(reject_reason(cfg, db, st), "pattern Head and shoulders")
        self.assertIsNone(reject_reason(cfg, db, dict(st, side="short")))          # with the pattern
        for weak in ({"status": "forming"}, {"score": 59}, {"kind": "other"}):
            self.assertIsNone(reject_reason(dict(cfg, pattern=dict(pat, **weak)), db, st))
        self.assertIsNone(reject_reason(dict(cfg, pattern_filter=False), db, st))
        self.assertIsNone(reject_reason(dict(CFG, events=[]), db, st))             # no pattern at all
        hs = [80] * 6 + [84, 88, 92, 96, 100, 96, 92, 90, 95, 100, 105, 110, 105, 100, 95, 91,
                         94, 97, 100, 96, 92, 88, 84, 80]
        ran = candles(hs + [76, 72, 68, 64])                                     # past the target
        g = build_pattern(pattern("head_and_shoulders", ran, 10, 13, 17, 21, 24), ran)
        self.assertEqual(g["status"], "done")
        self.assertEqual(settle_patterns([pattern("head_and_shoulders", ran, 10, 13, 17, 21, 24)], ran), [])
