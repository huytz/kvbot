"""Tests for trend."""
import unittest
from unittest import mock

from kvbot.core import D1, H4
from kvbot.journal import open_db
from kvbot.trend import check_view, effective_trend, refresh_trend, score_views, structure, swing_view, view_cfg, views_report, zigzag
from tests.helpers import CFG, T0, legs


class TrendTest(unittest.TestCase):
    def test_invalidation_latches_until_config_changes(self):
        db, sent = open_db(":memory:"), []
        send = lambda c, t: sent.append(t)
        cfg = dict(CFG, trend="down", invalidation_4h_close=100)
        h4 = [(T0, 90, 95, 85, 90, 1)]
        self.assertEqual(effective_trend(cfg, db, h4, send), "down")
        h4.append((T0 + H4, 90, 105, 90, 101, 1))
        self.assertEqual(effective_trend(cfg, db, h4, send), "unclear")
        h4.append((T0 + 2 * H4, 101, 101, 90, 92, 1))
        self.assertEqual(effective_trend(cfg, db, h4, send), "unclear")
        self.assertEqual(len(sent), 1)
        cfg["invalidation_4h_close"] = 110
        self.assertEqual(effective_trend(cfg, db, h4, send), "down")

    def test_null_invalidation_and_bad_trend(self):
        db = open_db(":memory:")
        h4 = [(T0, 90, 999, 85, 999, 1)]
        cfg = dict(CFG, trend="down", invalidation_4h_close=None)
        self.assertEqual(effective_trend(cfg, db, h4, None), "down")
        self.assertEqual(effective_trend(dict(cfg, trend="sideways"), db, h4, None), "unclear")


class AutoTrendTest(unittest.TestCase):
    def test_zigzag_and_structure(self):
        down = legs([100, 90, 95, 80, 86, 70, 73])
        piv = zigzag(down, 3.0)
        self.assertEqual([p[1] for p in piv], ["H", "L", "H", "L", "H", "L", "H"])
        self.assertEqual(structure(piv), "down")
        up = legs([70, 80, 76, 90, 85, 100, 97])
        self.assertEqual(structure(zigzag(up, 3.0)), "up")
        self.assertEqual(structure(zigzag(legs([100, 90, 100, 90, 100]), 3.0)), "unclear")

    def test_swing_view(self):
        b4 = legs([100, 90, 95, 80, 86, 70, 73])
        v = swing_view(b4, [], CFG)
        self.assertEqual((v["trend"], v["invalidation"]), ("down", 86))
        b1 = legs([70, 80, 76, 90, 85, 100, 97], D1)
        self.assertEqual(swing_view(b4, b1, dict(CFG, swing_pct_1d=3.0))["trend"], "unclear")

    def test_check_view(self):
        ok = check_view({"trend": "down", "invalidation_4h_close": 105, "reason": "x"}, 100)
        self.assertEqual((ok["trend"], ok["invalidation"], ok["source"]), ("down", 105, "claude"))
        self.assertIsNone(check_view({"trend": "unclear", "invalidation_4h_close": 5}, 100)["invalidation"])
        for bad in ({"trend": "down", "invalidation_4h_close": 95}, {"trend": "up", "invalidation_4h_close": 105},
                    {"trend": "up", "invalidation_4h_close": None}, {"trend": "sideways"},
                    {"trend": "down", "invalidation_4h_close": 500}):
            with self.assertRaises(ValueError):
                check_view(bad, 100)

    def test_refresh_falls_back_and_keeps_fresh_view(self):
        db, sent = open_db(":memory:"), []
        send = lambda c, t: sent.append(t)
        cfg = dict(CFG, trend="auto", trend_source="claude")
        b4 = legs([100, 90, 95, 80, 86, 70, 73])
        self.assertEqual(view_cfg(cfg, db)["trend"], "unclear")
        with mock.patch("kvbot.trend.ask_claude", side_effect=RuntimeError("boom")), mock.patch("kvbot.telegram.notify"):
            v = refresh_trend(cfg, db, b4, [], 1000, send)
        self.assertEqual((v["source"], v["trend"]), ("swing", "down"))
        good = {"trend": "up", "invalidation_4h_close": 60, "trend_4h": "up", "trend_1d": "up", "reason": "wave 3"}
        with mock.patch("kvbot.trend.ask_claude", return_value=good):
            v = refresh_trend(cfg, db, b4, [], 2000, send)
        self.assertEqual((v["source"], v["trend"]), ("claude", "up"))
        run = view_cfg(cfg, db, 2000)
        self.assertEqual((run["trend"], run["invalidation_4h_close"]), ("up", 60))
        with mock.patch("kvbot.trend.ask_claude", side_effect=RuntimeError("boom")), mock.patch("kvbot.telegram.notify"):
            self.assertEqual(refresh_trend(cfg, db, b4, [], 3000, send)["source"], "claude")
            late = 2000 + 7 * 3600
            self.assertEqual(refresh_trend(cfg, db, b4, [], late, send)["source"], "swing")
        self.assertEqual(len(sent), 3)
        self.assertEqual(view_cfg(cfg, db, late + 90000)["trend"], "unclear")
        self.assertEqual(view_cfg(dict(cfg, trend="down"), db)["trend"], "down")
        rows = db.execute("SELECT * FROM views ORDER BY ts").fetchall()     # kept view = no row
        self.assertEqual([(r["ts"], r["source"], r["trend"], r["swing_trend"]) for r in rows],
                         [(1000, "swing", "down", "down"), (2000, "claude", "up", "down"),
                          (late, "swing", "down", "down")])
        self.assertEqual(rows[1]["price"], b4[-1][4])

    def test_score_views(self):
        hour = 3600
        bars = [(T0 + k * hour, 0, 0, 0, 100 - k, 1.0) for k in range(30)]    # falls 1 an hour
        rows = [{"ts": T0, "source": "claude", "trend": "down", "invalidation": 105, "price": 100,
                 "swing_trend": "up"},
                {"ts": T0 + hour, "source": "claude", "trend": "unclear", "invalidation": None,
                 "price": 99, "swing_trend": "unclear"},
                {"ts": T0 + 2 * hour, "source": "swing", "trend": "down", "invalidation": 104,
                 "price": 98, "swing_trend": "down"}]
        sc = score_views(rows, bars)
        c, w = sc["claude"], sc["swing"]
        self.assertEqual((c["views"], c["unclear"], c["stopped"]), (2, 1, [0, 1]))
        self.assertEqual((c["h"][4]["n"], c["h"][4]["hit"]), (1, 1))
        self.assertAlmostEqual(c["h"][4]["sum"], 3.0)                # close 97 vs 100, called down
        self.assertEqual((w["views"], w["unclear"]), (3, 1))
        self.assertEqual((w["h"][4]["n"], w["h"][4]["hit"]), (2, 1))  # one up call lost, one down won
        text = views_report(rows, bars)
        self.assertIn("claude    +4h       1  100%   +3.00%", text)
        self.assertIn("swing     +4h       2   50%", text)
        self.assertIn("claude: 2 views, 1 unclear · swing: 3 views, 1 unclear", text)
        self.assertIn("Claude agrees with swing: 1/2", text)
        self.assertNotIn("<pre>", text)
        self.assertIn("<pre>Source", views_report(rows, bars, html=True))
        self.assertIn("No trend views", views_report([], []))
