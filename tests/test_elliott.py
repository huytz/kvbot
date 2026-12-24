"""Tests for kvbot/elliott.py."""
import os
import tempfile
import unittest
from unittest import mock

from kvbot import elliott
from kvbot.config import DEFAULTS
from kvbot.elliott import (caption, clean, find_patterns, future, pattern_line, pivots_for, rule_breaks,
                           send_wave_chart)

CFG = dict(DEFAULTS)
D1 = 86400


def bars_from(path):
    """Daily candles walking through the given closes, 10 candles per leg."""
    out, t, last = [], 1_700_000_000 - 1_700_000_000 % D1, path[0]
    for target in path[1:]:
        for k in range(1, 11):
            c = last + (target - last) * k / 10
            o = out[-1][4] if out else last
            out.append((t, o, max(o, c) * 1.002, min(o, c) * 0.998, c, 1.0))
            t += D1
        last = target
    return out


IMPULSE = [100, 150, 125, 220, 180, 260, 200]                   # 0 1 2 3 4 5 then a drop


class ElliottTest(unittest.TestCase):
    def waves(self, prices, labels="012345"):
        return [{"label": lab, "price": p} for lab, p in zip(labels, prices)]

    def test_impulse_rules(self):
        self.assertEqual(rule_breaks(self.waves([100, 150, 125, 220, 180, 260])), [])
        self.assertEqual(rule_breaks(self.waves([100, 150, 90, 220])), ["wave 2 passes the start of wave 1"])
        self.assertEqual(rule_breaks(self.waves([100, 150, 125, 220, 140, 260])),
                         ["wave 4 enters the range of wave 1"])
        self.assertEqual(rule_breaks(self.waves([100, 150, 125, 160, 152, 230])), ["wave 3 is the shortest"])
        self.assertEqual(rule_breaks(self.waves([260, 200, 230, 120, 150, 90])), [])      # impulse down
        self.assertEqual(rule_breaks(self.waves([260, 200, 270, 120])), ["wave 2 passes the start of wave 1"])
        self.assertEqual(rule_breaks(self.waves([1, 2, 3], "ABC")), [])

    def test_labels_must_point_at_real_pivots_in_order(self):
        piv = [(i * D1, "L" if i % 2 == 0 else "H", 10.0 + i) for i in range(6)]
        ans = {"waves": [{"pivot": 1, "label": "0"}, {"pivot": 9, "label": "1"}, {"pivot": 3, "label": "1"},
                         {"pivot": 2, "label": "2"}, {"pivot": 4, "label": "Z"}],
               "current_wave": "wave 2", "direction": "up", "invalidation": -5, "target": 20, "confidence": 3}
        view = clean(ans, piv)
        self.assertEqual([(w["pivot"], w["label"]) for w in view["waves"]], [(1, "0"), (3, "1")])
        self.assertEqual((view["invalidation"], view["target"], view["confidence"]), (None, 20.0, 1.0))
        self.assertIsNone(view["spot"])
        self.assertEqual(clean(dict(ans, spot_low=14, spot_high=12), piv)["spot"], (12.0, 14.0))
        self.assertIsNone(clean(dict(ans, spot_low=14, spot_high=900), piv)["spot"])
        with self.assertRaises(ValueError):
            clean({"waves": [{"pivot": 1, "label": "0"}]}, piv)

    def test_chart_and_caption_from_a_claude_answer(self):
        bars = bars_from(IMPULSE)
        piv, _ = pivots_for(bars)
        self.assertEqual([round(p[2]) for p in piv[:6]], [100, 150, 125, 220, 180, 261])
        ans = {"waves": [{"pivot": i, "label": str(i)} for i in range(6)], "structure": "impulse up done",
               "current_wave": "wave A of a correction", "direction": "down", "next": "B up, then C",
               "invalidation": 261, "target": 170, "alternate": "wave 4 of a larger impulse", "confidence": 0.55,
               "projection": [{"label": "A", "price": 185, "bars": 8}, {"label": "B", "price": 230, "bars": 20},
                              {"label": "C", "price": 160, "bars": 40}],
               "spot_low": 160, "spot_high": 175, "spot_note": "scale in thirds as C ends",
               "alt_projection": [{"label": "4", "price": 190, "bars": 10},
                                  {"label": "5", "price": 320, "bars": 45}]}
        sent = []
        with mock.patch.object(elliott, "fetch_klines", return_value=bars) as f, \
                mock.patch.object(elliott, "ask_claude", return_value=ans) as ask:
            send_wave_chart(CFG, "STRKUSDT", "1d",
                            lambda c, path, cap: sent.append((os.path.getsize(path), cap)) or True,
                            lambda c, text: sent.append(text))
        self.assertEqual(f.call_args[0][:2], ("STRKUSDT", "1d"))
        self.assertIn("#0 ", ask.call_args[0][1])
        size, cap = sent[0]
        self.assertGreater(size, 20_000)                          # a real image was drawn
        self.assertTrue(cap.startswith("🌊 Elliott count · STRK 1d · confidence 55%\n\n📍 Now: wave A of a correction (down 📉)"))
        self.assertIn("❌ Invalid above 261\n🎯 Target 170\n\n💰", cap)
        self.assertIn("✅ Rule check: impulse rules hold\nℹ️", cap)
        self.assertIn("💰 Spot (long-term hold): buy zone 160 – 175\nscale in thirds as C ends", cap)
        self.assertLess(len(cap), 1000)

    def test_only_a_drawable_path_ahead_is_kept(self):
        step = lambda label, price, bars: {"label": label, "price": price, "bars": bars}   # noqa: E731
        self.assertEqual([p["bars"] for p in future([step("4", 90, 5), step("5", 130, 30)])], [5, 30])
        self.assertEqual(len(future([step("4", 90, 5), step("5", 130, 5), step("A", 100, 9)])), 1)
        self.assertEqual(len(future([step("5", 900, 5)])), 1)                # far targets are drawn
        self.assertEqual(future([step("5", -1, 5)]), [])
        self.assertEqual(future([step("5", 130, 400)]), [])                 # too far ahead
        self.assertEqual(future(None), [])

    def test_double_bottom_and_cup_are_found_only_when_the_rules_hold(self):
        kinds = lambda path: [p["kind"] for p in find_patterns(bars_from(path))]   # noqa: E731
        self.assertEqual(kinds([300, 100, 200, 103, 150]), ["double_bottom"])
        self.assertEqual(kinds([300, 100, 200, 140, 170]), [])                    # second low too high
        self.assertEqual(kinds([300, 100, 200, 103, 90]), [])                     # floor lost
        self.assertEqual(kinds([100, 200, 130, 195, 175, 185]), ["cup_and_handle"])
        self.assertEqual(kinds([100, 200, 130, 195, 150, 160]), [])               # handle too deep
        self.assertEqual(kinds(IMPULSE), [])
        broke = find_patterns(bars_from([300, 100, 200, 103, 230]))[0]
        self.assertTrue(broke["done"])
        self.assertIn("breakout volume 1.0x", pattern_line(broke, lambda x: f"{x:,.0f}"))
        self.assertEqual([lab[2] for lab in broke["labels"]][-1], "break")
        wick = bars_from([300, 200, 250, 103, 150])                              # low 1 is one long wick
        t, o, h, l, c, v = wick[9]
        wick[9] = (t, o, h, 100.0, c, v)
        self.assertEqual(find_patterns(wick), [])
        pat = find_patterns(bars_from([300, 100, 200, 103, 150]))[0]
        self.assertEqual((round(pat["level"]), round(pat["target"]), pat["done"]), (200, 301, False))
        line = pattern_line(pat, lambda x: f"{x:,.0f}")
        self.assertTrue(line.startswith("🔂 Double bottom (forming): lows 100 / 103 · resistance 200 · target 30"))

    def test_a_failure_becomes_one_line(self):
        sent = []
        with mock.patch.object(elliott, "fetch_klines", side_effect=RuntimeError("no data")):
            send_wave_chart(CFG, "NOPEUSDT", "1w", lambda *a: sent.append(a) or True,
                            lambda c, text: sent.append(text))
        self.assertEqual(sent, ["No Elliott chart for NOPE 1w: no data"])

    def test_weekly_reads_all_of_spot_and_falls_back_to_the_perp(self):
        bars = bars_from(IMPULSE)
        with mock.patch.object(elliott, "fetch_klines", return_value=bars) as f:
            elliott.history(CFG, "CAKEUSDT", "1w", 0)
            elliott.history(CFG, "CAKEUSDT", "1d", 0)
        self.assertEqual([c[0][2:] for c in f.call_args_list], [(999, 0, "spot"), (300, 0, "perp")])
        with mock.patch.object(elliott, "fetch_klines", side_effect=[RuntimeError("no data"), bars]) as f:
            self.assertEqual(elliott.history(CFG, "NEWUSDT", "1w", 0), bars)
        self.assertEqual(f.call_args[0][4], "perp")
        many = [(i * 604800, 1, 2, 1, 1, 1) for i in range(400)]
        self.assertEqual(len(elliott.prompt("X", "1w", many, []).split("close):\n")[1].splitlines()), 400)
        self.assertEqual(len(elliott.prompt("X", "1d", many, []).split("close):\n")[1].splitlines()), 220)

    def test_broken_rules_are_said_in_the_caption(self):
        view = {"waves": [dict(w, pivot=i, ts=i, kind="H") for i, w in
                          enumerate(self.waves([100, 150, 90, 220]))],
                "structure": "", "current_wave": "wave 4", "direction": "up", "next": "", "alternate": "",
                "invalidation": None, "target": None, "confidence": 0.4}
        self.assertIn("⚠️ Rule check: BROKEN, wave 2 passes the start of wave 1", caption("BTCUSDT", "1w", view))


if __name__ == "__main__":
    unittest.main()
