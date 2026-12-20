"""Tests for patterns."""
import os
import tempfile
import unittest
from unittest import mock

from kvbot.core import D1, H4, iso
from kvbot.journal import open_db
from kvbot.patterns import build_pattern, clean_patterns, line_at, pattern_chart, pattern_lines, settle_patterns
from kvbot.trend import refresh_trend
from tests.helpers import CFG, candles, legs, pattern


class PatternTest(unittest.TestCase):
    def test_patterns_are_cleaned_and_announced_once(self):
        db, sent = open_db(":memory:"), []
        send = lambda c, t: sent.append(t)
        cfg = dict(CFG, trend="auto", trend_source="claude")
        b4 = legs([100, 90, 95, 80, 86, 70, 73])
        pt = lambda k, price: {"time_utc": iso(b4[k][0]), "price": price}   # noqa: E731
        odd = {"kind": "other", "name": "Broadening top", "timeframe": "4h", "status": "forming",
               "direction": "bearish", "level": 95, "target": 60, "note": "wide swings",
               "anchors": [pt(12, 70), pt(0, 100), pt(20, 73), "junk"]}
        ans = {"trend": "up", "invalidation_4h_close": 60, "trend_4h": "up", "trend_1d": "up",
               "reason": "wave 3", "patterns": [odd, {"name": "broken"}, "junk"]}
        with mock.patch("kvbot.trend.ask_claude", return_value=ans), \
                mock.patch("kvbot.trend.send_pattern_charts") as charts:
            v = refresh_trend(cfg, db, b4, [], 1000, send)
            refresh_trend(cfg, db, b4, [], 2000, send)                  # same pattern: silent
            ans["patterns"] = [dict(odd, status="confirmed")]
            refresh_trend(cfg, db, b4, [], 3000, send)
            ans["patterns"] = []
            refresh_trend(cfg, db, b4, [], 4000, send)                  # gone: silent
        got = v["patterns"][0]
        self.assertEqual((got["name"], got["kind"]), ("Broadening top", "other"))
        self.assertEqual(got["anchors"], [[b4[0][0], 100.0], [b4[12][0], 70.0], [b4[20][0], 73.0]])  # sorted
        pats = [m for m in sent if m.startswith("📐 CHART PATTERN")]
        self.assertEqual(len(pats), 2)
        self.assertEqual(pats[0], "📐 CHART PATTERN (Claude)\n\n📉 Broadening top · bearish · ⏳ forming\n"
                         "⭐ Quality: not scored (free-form pattern)\n\n🎯 Entry: 95\n💰 Target: 60\n\n"
                         "🕓 Read on 4h, drawn on 4h\n📝 wide swings")
        self.assertIn("confirmed", pats[1])
        self.assertEqual(charts.call_count, 0)                          # signal_only: no pictures
        with mock.patch("kvbot.trend.ask_claude", return_value=dict(ans, patterns=[odd])), \
                mock.patch("kvbot.trend.send_pattern_charts") as charts:
            refresh_trend(dict(cfg, signal_only=False), db, b4, [], 5000, send)
        self.assertEqual(charts.call_count, 1)                          # signal_only off: sent
        self.assertEqual(clean_patterns(None), [])
        wrong = dict(odd, kind="bear_flag")                                # 3 anchors needed, shape kept
        self.assertEqual(clean_patterns([dict(wrong, anchors=[pt(0, 1)])])[0]["kind"], "other")

    def test_bear_flag_is_built_from_the_candles(self):
        flag = [71, 72.5, 71.5, 73, 72, 74, 73, 75, 74, 75.5, 74.5, 76]
        closes = [100] * 12 + [95, 90, 85, 80, 75, 70] + flag + [72, 68, 64, 60]
        bars = candles(closes, {k: 40.0 for k in range(12, 18)})
        pat = pattern("bear_flag", bars, 11, 17, 29)
        self.assertEqual((pat["name"], pat["direction"]), ("Bear flag", "bearish"))   # fixed by kind
        g = build_pattern(pat, bars)
        up, dn = g["fill"][:2], g["fill"][2:][::-1]
        self.assertTrue(all(line_at(dn, x) - 1e-9 <= bars[x][3] and bars[x][2] <= line_at(up, x) + 1e-9
                            for x in range(18, 30)))                       # band holds every candle
        self.assertAlmostEqual(up[1][1] - up[0][1], dn[1][1] - dn[0][1])   # parallel
        self.assertEqual((g["status"], g["break_x"]), ("confirmed", 30))
        self.assertAlmostEqual(g["stop"], 76.2)                            # highest high of the flag
        self.assertAlmostEqual(g["target"], g["level"] - (100.2 - 69.8))   # pole projected from the break
        self.assertEqual(g["checks"], [(True, "flag retraced 21% of the pole (limit 50%)"),
                                       (True, "pole volume 4.0x the flag's"),
                                       (False, "volume fades through the flag"),
                                       (False, "break candle volume 1.0x the average before it")])
        self.assertEqual(g["score"], 50)
        self.assertEqual([p[0] for p in g["phases"]], ["Flagpole", "Consolidation", "Breakout"])
        self.assertEqual(g["phases"][0][3], "high volume (2.6x)")
        loud = candles(closes, {**{k: 40.0 for k in range(12, 18)}, **{k: 4.0 for k in range(24, 30)},
                                     30: 30.0})                           # textbook volume
        late = dict(pattern("bear_flag", bars, 11, 17, 29), anchors=[[-H4, 1.0], [5, 1.0], [9, 1.0]])
        top = pattern("double_top", bars, 11, 17, 29)                 # a poor reading of the same candles
        kept = settle_patterns([top, late, pat], loud)
        self.assertEqual(kept, [pat])                                      # best score wins, old window dropped
        self.assertEqual((pat["status"], round(pat["stop"], 1), pat["score"]), ("confirmed", 76.2, 100))
        self.assertEqual(pat["others"], [f"Double top {top['score']}/100"])
        text = pattern_lines([pat])[0].split("\n")
        self.assertEqual(text[:2], ["📉 Bear flag · bearish · 🔔 confirmed", "⭐ Quality: 100/100"])
        self.assertIn("🛑 Stop: 76", text)
        self.assertIn("✅ pole volume 5.7x the flag's", text)
        self.assertEqual(text[-1], f"🔀 Other readings: Double top {top['score']}/100")
        again = pattern("bear_pennant", bars, 11, 17, 29)             # a tie keeps the previous reading
        self.assertEqual(settle_patterns([again], loud, [pat])[0]["name"],
                         "Bear flag" if build_pattern(again, loud)["score"] <= 100 else "")
        daily = dict(pat, timeframe="1d", anchors=[[t // D1 * D1, v] for t, v in pat["anchors"]])
        self.assertEqual(build_pattern(daily, bars)["status"], "confirmed")   # day anchors on 4h
        still = build_pattern(pat, bars[:30])                           # before the break
        self.assertEqual((still["status"], still["break_x"]), ("forming", None))

    def test_reversal_patterns_are_built_from_the_candles(self):
        hs = [80] * 6 + [84, 88, 92, 96, 100, 96, 92, 90, 95, 100, 105, 110, 105, 100, 95, 91,
                         94, 97, 100, 96, 92, 88, 84, 80]
        bars = candles(hs)
        g = build_pattern(pattern("head_and_shoulders", bars, 10, 13, 17, 21, 24), bars)
        self.assertEqual(g["status"], "confirmed")
        self.assertAlmostEqual(g["stop"], 100.2)                           # right shoulder
        self.assertAlmostEqual(g["level"] - g["target"], 110.2 - line_at([(13, 89.8), (21, 90.8)], 17))
        cup = [100, 100, 100, 96, 92, 89, 87, 86, 85, 85, 86, 87, 89, 92, 96, 100, 98, 96, 95, 96, 98]
        bars = candles([90] * 6 + cup + [101, 104])
        pat = pattern("cup_and_handle", bars, 8, 14, 21, 24)
        g = build_pattern(pat, bars)
        self.assertEqual((g["status"], round(g["stop"], 1)), ("confirmed", 94.8))   # handle low
        self.assertAlmostEqual(g["target"] - g["level"], 100.2 - 84.8)     # cup depth
        self.assertIn((True, "handle retraced 35% of the cup (limit 50%)"), g["checks"])
        self.assertEqual(build_pattern(pat, bars[:-2])["status"], "forming")
        try:
            import matplotlib  # noqa: F401
        except ImportError:
            self.skipTest("matplotlib is not installed")
        with tempfile.TemporaryDirectory() as d:
            path = pattern_chart(CFG, pat, bars, [], os.path.join(d, "p.png"))
            with open(path, "rb") as f:
                self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")
