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
            self.assertTrue(send_chart(CFG, self.db, self.bars, "down", "cap"))
        self.assertTrue(post.call_args[0][0].endswith("/sendPhoto"))
        self.assertIn("photo", post.call_args[1]["files"])
        self.assertFalse(send_chart(dict(CFG, chart=False), self.db, self.bars, "down", "cap"))
