"""Tests for pullback."""
import unittest
from unittest import mock

from kvbot.core import H4
from kvbot.journal import meta_get, meta_set, open_db
from kvbot.strategies.pullback import WARMUP, backtest, pb_cost, pb_symbol, pullback_pass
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
        self.assertTrue(any("closed" in m for m in msgs) and any("entry" in m for m in msgs))
        self.assertLessEqual(db.execute("SELECT COUNT(*) FROM pullback WHERE status='open'").fetchone()[0], 1)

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
