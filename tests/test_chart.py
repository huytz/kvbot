"""Tests for chart."""
import os
import tempfile
import unittest
from unittest import mock

from kvbot.chart import chart_data, draw_chart, send_chart
from kvbot.core import M15, iso
from kvbot.journal import open_db, save
from kvbot.market import read_csv
from tests.helpers import SAMPLE, CFG, short_rec


class ChartTest(unittest.TestCase):
    def setUp(self):
        self.bars = read_csv(SAMPLE)
        self.db = open_db(":memory:")

    def test_chart_data(self):
        d = chart_data(dict(CFG, chart_bars=120), self.db, self.bars, "down")
        self.assertEqual((len(d["bars"]), d["status"]), (120, "STAND ASIDE"))
        self.assertLessEqual(len(d["zones"]), 5)
        self.assertTrue(all(0 <= i < 120 and r >= 2.5 for i, r in d["kv"].items()))
        self.assertIn("4h down", d["subtitle"])
        last = self.bars[-1]
        save(self.db, short_rec(signal_ts=last[0] + M15, status="active"))
        d = chart_data(dict(CFG, chart_bars=120), self.db, self.bars, "down")
        self.assertEqual((d["status"], d["sfp_x"], d["sl"]), ("SHORT active", 119, 102.0))

    def test_news_window(self):
        t = self.bars[-1][0] + M15 + 2 * 3600                 # news 2 h after the last candle
        when = iso(t)
        cfg = dict(CFG, chart_bars=120, events=[{"name": "PPI", "time_utc": when, "importance": 3},
                                                {"name": "minor", "time_utc": when, "importance": 2}])
        d = chart_data(cfg, self.db, self.bars, "down")
        self.assertEqual(len(d["news"]), 1)
        e = d["news"][0]
        self.assertEqual((e["x0"], e["x"], e["x1"]), (124, 128, 132))
        self.assertTrue(e["label"].startswith("PPI "))

    def test_render_and_send(self):
        try:
            import matplotlib  # noqa: F401
        except ImportError:
            self.skipTest("matplotlib is not installed")
        with tempfile.TemporaryDirectory() as d:
            path = draw_chart(CFG, self.db, self.bars, "down", os.path.join(d, "c.png"))
            with open(path, "rb") as f:
                self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")
        with mock.patch("kvbot.telegram.requests.post", return_value=mock.Mock(ok=True)) as post:
            self.assertTrue(send_chart(dict(CFG, signal_only=False), self.db, self.bars, "down", "cap"))
        self.assertTrue(post.call_args[0][0].endswith("/sendPhoto"))
        self.assertIn("photo", post.call_args[1]["files"])
        self.assertFalse(send_chart(dict(CFG, chart=False), self.db, self.bars, "down", "cap"))

    def test_signal_goes_out_as_one_picture_message(self):
        try:
            import matplotlib  # noqa: F401
        except ImportError:
            self.skipTest("matplotlib is not installed")
        from kvbot.chart import position_data, send_signal
        from tests.helpers import walk
        bars = walk(400)
        c = bars[-1][4]
        for side, sl in (("short", c * 1.02), ("long", c * 0.98)):
            pos = {"symbol": "BTCUSDT", "side": side, "entry": c, "sl": sl}
            d = position_data(pos, bars)
            self.assertEqual(len(d["bars"]), 150)
            self.assertAlmostEqual(abs(d["target"] - c), 2 * abs(sl - c))
            self.assertEqual(d["target"] < c, side == "short")       # reward on the trade's side
            with mock.patch("kvbot.telegram.requests.post", return_value=mock.Mock(ok=True)) as post:
                self.assertTrue(send_signal(CFG, "[TRADE] SHORT BTC · 4h pullback\nEntry 1", pos, bars))
            self.assertEqual(post.call_count, 1)                     # one message: photo + caption
            self.assertTrue(post.call_args[0][0].endswith("/sendPhoto"))
            self.assertEqual(post.call_args[1]["data"]["caption"], "[TRADE] SHORT BTC · 4h pullback\nEntry 1")
        t0 = bars[-20][0]                                            # a follow-up: stop moved, then closed
        pos = {"symbol": "BTCUSDT", "side": "short", "entry": c, "sl0": c * 1.03, "sl": c * 0.99, "entry_ts": t0}
        d = position_data(pos, bars)
        self.assertEqual((d["box_x"], d["locked"], [m[2] for m in d["marks"]]), (130, True, ["stop"]))
        self.assertIn("stop moved", d["title"])
        d = position_data(dict(pos, exit=c * 0.99, r=0.33), bars)
        self.assertEqual((d["marks"][-1][2], d["sl_text"]), ("exit", ""))
        self.assertIn("+0.33R", d["marks"][-1][1])
        with mock.patch("kvbot.telegram.requests.post", return_value=mock.Mock(ok=True)) as post:
            self.assertTrue(send_signal(CFG, "[TRADE] SHORT BTC · 4h pullback\nClosed", dict(pos, exit=c, r=0), bars))
        self.assertTrue(post.call_args[0][0].endswith("/sendPhoto"))
        with mock.patch("kvbot.telegram.requests.post", return_value=mock.Mock(ok=True)) as post:
            send_signal(dict(CFG, chart=False), "[TRADE] SHORT BTC · 4h pullback", pos, bars)
            send_signal(CFG, "[TRADE] SHORT BTC · " + "x" * 1100, pos, bars)   # too long for a caption
        self.assertTrue(all(c[0][0].endswith("/sendMessage") for c in post.call_args_list))
        self.assertEqual(post.call_count, 2)

