#!/usr/bin/env python3
"""Tests for kvbot. Run: python3 -m unittest -v test_kvbot"""
import json
import os
import tempfile
import unittest
from unittest import mock

import requests

import kvbot as kv

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = dict(kv.DEFAULTS, telegram_token="SECRET-TOKEN", telegram_chat_id="1")
T0 = 1_800_000_000 - 1_800_000_000 % kv.H4


def bar(i, h, l, c=None):
    c = (h + l) / 2 if c is None else c
    return (T0 + i * kv.M15, c, h, l, c, 1.0)


def short_rec(**kw):
    rec = {"id": "x", "side": "short", "signal_ts": T0, "entry_lo": 99.0, "entry_hi": 101.0,
           "entry": 100.0, "sl": 102.0, "tp": 96.0, "rr_planned": 2.0, "status": "pending",
           "fill_time": None, "close_time": None, "result_r": None}
    rec.update(kw)
    return rec


class ResolveTest(unittest.TestCase):
    def test_edge_touch_is_not_a_fill(self):
        st = kv.resolve(short_rec(), [bar(0, 99.5, 98)], CFG)
        self.assertEqual(st["status"], "pending")

    def test_fill_at_entry_then_tp(self):
        st = kv.resolve(short_rec(), [bar(0, 100.5, 99), bar(1, 99, 95.5)], CFG)
        self.assertEqual((st["status"], st["result_r"]), ("tp", 2.0))

    def test_tp_on_fill_bar_is_not_counted(self):
        st = kv.resolve(short_rec(), [bar(0, 100.5, 95)], CFG)
        self.assertEqual(st["status"], "active")
        again = kv.resolve(st, [bar(0, 100.5, 95)], CFG)
        self.assertEqual(again["status"], "active")

    def test_sl_on_fill_bar(self):
        st = kv.resolve(short_rec(), [bar(0, 102.5, 99)], CFG)
        self.assertEqual((st["status"], st["result_r"]), ("sl", -1.0))

    def test_missed_and_expired(self):
        self.assertEqual(kv.resolve(short_rec(), [bar(0, 99, 95)], CFG)["status"], "missed")
        flat = [bar(i, 99, 98) for i in range(97)]
        self.assertEqual(kv.resolve(short_rec(), flat, CFG)["status"], "expired")

    def test_long_mirror(self):
        rec = short_rec(side="long", sl=98.0, tp=104.0)
        st = kv.resolve(rec, [bar(0, 101, 99.5), bar(1, 104.5, 101)], CFG)
        self.assertEqual(st["status"], "tp")


class TrendTest(unittest.TestCase):
    def test_invalidation_latches_until_config_changes(self):
        db, sent = kv.open_db(":memory:"), []
        send = lambda c, t: sent.append(t)
        cfg = dict(CFG, trend="down", invalidation_4h_close=100)
        h4 = [(T0, 90, 95, 85, 90, 1)]
        self.assertEqual(kv.effective_trend(cfg, db, h4, send), "down")
        h4.append((T0 + kv.H4, 90, 105, 90, 101, 1))
        self.assertEqual(kv.effective_trend(cfg, db, h4, send), "unclear")
        h4.append((T0 + 2 * kv.H4, 101, 101, 90, 92, 1))
        self.assertEqual(kv.effective_trend(cfg, db, h4, send), "unclear")
        self.assertEqual(len(sent), 1)
        cfg["invalidation_4h_close"] = 110
        self.assertEqual(kv.effective_trend(cfg, db, h4, send), "down")

    def test_null_invalidation_and_bad_trend(self):
        db = kv.open_db(":memory:")
        h4 = [(T0, 90, 999, 85, 999, 1)]
        cfg = dict(CFG, trend="down", invalidation_4h_close=None)
        self.assertEqual(kv.effective_trend(cfg, db, h4, None), "down")
        self.assertEqual(kv.effective_trend(dict(cfg, trend="sideways"), db, h4, None), "unclear")


class ConfigTest(unittest.TestCase):
    def test_db_path_follows_config_dir_and_trend_is_normalised(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config.json")
            with open(p, "w") as f:
                json.dump({"trend": " Down ", "db_path": "kvbot.db"}, f)
            cfg = kv.load_config(p)
        self.assertEqual(cfg["db_path"], os.path.join(d, "kvbot.db"))
        self.assertEqual(cfg["trend"], "down")
        self.assertEqual(kv.config_problems(cfg), [])

    def test_problems(self):
        cfg = dict(CFG, trend="dwn", events=[{"name": "CPI", "time_utc": "soon", "importance": 3}])
        self.assertEqual(len(kv.config_problems(cfg)), 2)
        self.assertIsNone(kv.quiet(T0, cfg))

    def test_event_without_zone_is_utc(self):
        self.assertEqual(kv.ts_of("2027-01-13T13:30:00"), kv.ts_of("2027-01-13T13:30:00Z"))
        cfg = dict(CFG, events=[{"name": "FED", "time_utc": "2027-01-27T19:00:00", "importance": 3, "fomc": True}])
        t = kv.ts_of("2027-01-27T19:00:00Z")
        self.assertEqual(kv.quiet(t + 89 * 60, cfg), "FED")
        self.assertIsNone(kv.quiet(t + 91 * 60, cfg))

    def test_broken_file_keeps_running_config(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config.json")
            with open(p, "w") as f:
                f.write('{"trend": "up"}')
            cfg, db, sent = kv.load_config(p), kv.open_db(":memory:"), []
            with open(p, "w") as f:
                f.write('{"trend": ')
            with mock.patch.object(kv, "notify", lambda c, t, db=None: sent.append(t)):
                kv.reload_config(cfg, db)
                kv.reload_config(cfg, db)
                self.assertEqual((cfg["trend"], len(sent)), ("up", 1))
                with open(p, "w") as f:
                    f.write('{"trend": "down"}')
                kv.reload_config(cfg, db)
            self.assertEqual((cfg["trend"], len(sent)), ("down", 2))


class TelegramTest(unittest.TestCase):
    def test_token_never_logged(self):
        err = requests.ConnectionError("Max retries exceeded with url: /botSECRET-TOKEN/sendMessage")
        with mock.patch.object(kv.requests, "post", side_effect=err), \
                mock.patch.object(kv.time, "sleep"), self.assertLogs("kvbot", "ERROR") as logs:
            self.assertFalse(kv.telegram(CFG, "hi"))
        self.assertNotIn("SECRET-TOKEN", "\n".join(logs.output))

    def test_rejected_message_is_a_failure(self):
        resp = mock.Mock(ok=False, status_code=401, text='{"ok":false,"description":"Unauthorized"}')
        with mock.patch.object(kv.requests, "post", return_value=resp), self.assertLogs("kvbot", "ERROR"):
            self.assertFalse(kv.telegram(CFG, "hi"))

    def test_outbox_retries(self):
        db = kv.open_db(":memory:")
        with mock.patch.object(kv, "telegram", return_value=False):
            kv.notify(CFG, "signal", db)
        self.assertEqual(db.execute("SELECT count(*) FROM outbox").fetchone()[0], 1)
        sent = []
        with mock.patch.object(kv, "telegram", lambda c, t: sent.append(t) or True):
            kv.flush_outbox(CFG, db)
        self.assertEqual(sent, ["[resent] signal"])
        self.assertEqual(db.execute("SELECT count(*) FROM outbox").fetchone()[0], 0)


class SampleDataTest(unittest.TestCase):
    def setUp(self):
        self.bars = kv.read_csv(os.path.join(HERE, "sample_m15.csv"))

    def test_tp_is_always_ahead_of_price(self):
        seen = 0
        for side in ("short", "long"):
            for j in range(60, len(self.bars)):
                for st in kv.find_setups(self.bars[:j + 1], kv.DEFAULTS, side):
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

    def test_agg_4h(self):
        h4 = kv.agg(self.bars, kv.H4)
        self.assertGreater(len(h4), 5)
        first = [b for b in self.bars if h4[0][0] <= b[0] < h4[0][0] + kv.H4]
        self.assertEqual((h4[0][1], h4[0][4]), (first[0][1], first[-1][4]))

    def test_once_replays_missed_bars(self):
        db, calls = kv.open_db(":memory:"), []
        bars = self.bars[-150:]

        def fake_pass(cfg, db_, b, b4, send=None, j=None, tag=""):
            calls.append((j, tag))
            return "down", [], []

        cfg = dict(CFG, heartbeat_hour=-1, catchup_bars=16)
        with mock.patch.object(kv, "fetch_klines", lambda s, i, n, now: bars), \
                mock.patch.object(kv, "run_pass", fake_pass), mock.patch.object(kv, "notify"):
            kv.once(cfg, db)
            self.assertEqual([c[0] for c in calls], [149])
            kv.once(cfg, db)
            self.assertEqual(len(calls), 1)
            kv.meta_set(db, "last_bar", bars[146][0])
            kv.once(cfg, db)
        self.assertEqual([c[0] for c in calls], [149, 147, 148, 149])
        self.assertTrue(calls[1][1].startswith("[catch-up"))
        self.assertEqual(calls[3][1], "")


class AutoTrendTest(unittest.TestCase):
    @staticmethod
    def legs(points, step=kv.H4):
        """Candles walking through the given prices, 4 bars per leg."""
        out, t = [], T0
        for a, b in zip(points, points[1:]):
            for k in range(4):
                o, c = a + (b - a) * k / 4, a + (b - a) * (k + 1) / 4
                out.append((t, o, max(o, c), min(o, c), c, 1.0))
                t += step
        return out

    def test_zigzag_and_structure(self):
        down = self.legs([100, 90, 95, 80, 86, 70, 73])
        piv = kv.zigzag(down, 3.0)
        self.assertEqual([p[1] for p in piv], ["H", "L", "H", "L", "H", "L", "H"])
        self.assertEqual(kv.structure(piv), "down")
        up = self.legs([70, 80, 76, 90, 85, 100, 97])
        self.assertEqual(kv.structure(kv.zigzag(up, 3.0)), "up")
        self.assertEqual(kv.structure(kv.zigzag(self.legs([100, 90, 100, 90, 100]), 3.0)), "unclear")

    def test_swing_view(self):
        b4 = self.legs([100, 90, 95, 80, 86, 70, 73])
        v = kv.swing_view(b4, [], CFG)
        self.assertEqual((v["trend"], v["invalidation"]), ("down", 86))
        b1 = self.legs([70, 80, 76, 90, 85, 100, 97], kv.D1)
        self.assertEqual(kv.swing_view(b4, b1, dict(CFG, swing_pct_1d=3.0))["trend"], "unclear")

    def test_check_view(self):
        ok = kv.check_view({"trend": "down", "invalidation_4h_close": 105, "reason": "x"}, 100)
        self.assertEqual((ok["trend"], ok["invalidation"], ok["source"]), ("down", 105, "claude"))
        self.assertIsNone(kv.check_view({"trend": "unclear", "invalidation_4h_close": 5}, 100)["invalidation"])
        for bad in ({"trend": "down", "invalidation_4h_close": 95}, {"trend": "up", "invalidation_4h_close": 105},
                    {"trend": "up", "invalidation_4h_close": None}, {"trend": "sideways"},
                    {"trend": "down", "invalidation_4h_close": 500}):
            with self.assertRaises(ValueError):
                kv.check_view(bad, 100)

    def test_ask_claude_parses_cli_output(self):
        out = json.dumps({"is_error": False, "result": "{}", "structured_output": {"trend": "up"}})
        done = mock.Mock(returncode=0, stdout=out, stderr="")
        with mock.patch.object(kv.shutil, "which", return_value="/bin/claude"), \
                mock.patch.object(kv.subprocess, "run", return_value=done) as run:
            self.assertEqual(kv.ask_claude(CFG, "data"), {"trend": "up"})
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertEqual(run.call_args[1]["input"], "data")
        bad = mock.Mock(returncode=1, stdout=json.dumps({"is_error": True, "result": "Not logged in"}))
        with mock.patch.object(kv.shutil, "which", return_value="/bin/claude"), \
                mock.patch.object(kv.subprocess, "run", return_value=bad), self.assertRaises(RuntimeError):
            kv.ask_claude(CFG, "data")

    def test_refresh_falls_back_and_keeps_fresh_view(self):
        db, sent = kv.open_db(":memory:"), []
        send = lambda c, t: sent.append(t)
        cfg = dict(CFG, trend="auto", trend_source="claude")
        b4 = self.legs([100, 90, 95, 80, 86, 70, 73])
        self.assertEqual(kv.view_cfg(cfg, db)["trend"], "unclear")
        with mock.patch.object(kv, "ask_claude", side_effect=RuntimeError("boom")), mock.patch.object(kv, "notify"):
            v = kv.refresh_trend(cfg, db, b4, [], 1000, send)
        self.assertEqual((v["source"], v["trend"]), ("swing", "down"))
        good = {"trend": "up", "invalidation_4h_close": 60, "trend_4h": "up", "trend_1d": "up", "reason": "wave 3"}
        with mock.patch.object(kv, "ask_claude", return_value=good):
            v = kv.refresh_trend(cfg, db, b4, [], 2000, send)
        self.assertEqual((v["source"], v["trend"]), ("claude", "up"))
        run = kv.view_cfg(cfg, db, 2000)
        self.assertEqual((run["trend"], run["invalidation_4h_close"]), ("up", 60))
        with mock.patch.object(kv, "ask_claude", side_effect=RuntimeError("boom")), mock.patch.object(kv, "notify"):
            self.assertEqual(kv.refresh_trend(cfg, db, b4, [], 3000, send)["source"], "claude")
            late = 2000 + 7 * 3600
            self.assertEqual(kv.refresh_trend(cfg, db, b4, [], late, send)["source"], "swing")
        self.assertEqual(len(sent), 3)
        self.assertEqual(kv.view_cfg(cfg, db, late + 90000)["trend"], "unclear")
        self.assertEqual(kv.view_cfg(dict(cfg, trend="down"), db)["trend"], "down")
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
        sc = kv.score_views(rows, bars)
        c, w = sc["claude"], sc["swing"]
        self.assertEqual((c["views"], c["unclear"], c["stopped"]), (2, 1, [0, 1]))
        self.assertEqual((c["h"][4]["n"], c["h"][4]["hit"]), (1, 1))
        self.assertAlmostEqual(c["h"][4]["sum"], 3.0)                # close 97 vs 100, called down
        self.assertEqual((w["views"], w["unclear"]), (3, 1))
        self.assertEqual((w["h"][4]["n"], w["h"][4]["hit"]), (2, 1))  # one up call lost, one down won
        text = kv.views_report(rows, bars)
        self.assertIn("claude    +4h       1  100%   +3.00%", text)
        self.assertIn("swing     +4h       2   50%", text)
        self.assertIn("claude: 2 views, 1 unclear · swing: 3 views, 1 unclear", text)
        self.assertIn("Claude agrees with swing: 1/2", text)
        self.assertNotIn("<pre>", text)
        self.assertIn("<pre>Source", kv.views_report(rows, bars, html=True))
        self.assertIn("No trend views", kv.views_report([], []))


class TelegramSetupTest(unittest.TestCase):
    @staticmethod
    def api(answers):
        def fake(url, params=None, timeout=None):
            return mock.Mock(status_code=200, json=lambda: answers[url.rsplit("/", 1)[1]])
        return fake

    def run_test(self, cfg, answers, sent=True):
        lines = []
        with mock.patch.object(kv.requests, "get", self.api(answers)), \
                mock.patch.object(kv, "telegram", return_value=sent) as tg, \
                mock.patch("builtins.print", lambda *a, **k: lines.append(" ".join(map(str, a)))):
            code = kv.telegram_test(cfg)
        return code, "\n".join(lines), tg

    def test_finds_chat_id_and_saves_it(self):
        upd = [{"message": {"chat": {"id": 4242, "type": "private", "first_name": "Sam"}}},
               {"edited_message": {"chat": {"id": 4242, "type": "private", "first_name": "Sam"}}}]
        answers = {"getMe": {"ok": True, "result": {"username": "kv_bot"}},
                   "getUpdates": {"ok": True, "result": upd}}
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config.json")
            with open(p, "w") as f:
                json.dump({"telegram_token": "SECRET-TOKEN", "trend": "auto"}, f)
            with mock.patch.dict(os.environ, {}, clear=True):
                cfg = kv.load_config(p)
            code, out, tg = self.run_test(cfg, answers)
            with open(p) as f:
                saved = json.load(f)
            mode = os.stat(p).st_mode & 0o777
        self.assertEqual((code, saved["telegram_chat_id"], saved["trend"], mode), (0, "4242", "auto", 0o600))
        self.assertEqual(tg.call_args[0][0]["telegram_chat_id"], "4242")
        self.assertNotIn("SECRET-TOKEN", out)

    def test_failures_are_explained(self):
        cfg = dict(CFG, telegram_chat_id="", _path=None)
        self.assertEqual(self.run_test(dict(cfg, telegram_token=""), {})[0], 1)
        bad = {"getMe": {"ok": False, "description": "Unauthorized"}}
        code, out, _ = self.run_test(cfg, bad)
        self.assertEqual(code, 1)
        self.assertIn("Unauthorized", out)
        me = {"ok": True, "result": {"username": "kv_bot"}}
        code, out, _ = self.run_test(cfg, {"getMe": me, "getUpdates": {"ok": True, "result": []}})
        self.assertEqual(code, 1)
        self.assertIn("60 seconds", out)
        two = [{"message": {"chat": {"id": 1, "type": "private", "first_name": "A"}}},
               {"message": {"chat": {"id": -5, "type": "group", "title": "G"}}}]
        code, out, tg = self.run_test(dict(cfg), {"getMe": me, "getUpdates": {"ok": True, "result": two}})
        self.assertEqual((code, tg.called), (1, False))
        self.assertIn("-5", out)
        code, _, _ = self.run_test(dict(cfg, telegram_chat_id="1"), {"getMe": me}, sent=False)
        self.assertEqual(code, 1)

    def test_network_error_hides_token(self):
        err = requests.ConnectionError("url: /botSECRET-TOKEN/getMe")
        with mock.patch.object(kv.requests, "get", side_effect=err):
            ok, msg = kv.tg_api(CFG, "getMe")
        self.assertFalse(ok)
        self.assertNotIn("SECRET-TOKEN", msg)


class ChartTest(unittest.TestCase):
    def setUp(self):
        self.bars = kv.read_csv(os.path.join(HERE, "sample_m15.csv"))
        self.db = kv.open_db(":memory:")

    def test_chart_data(self):
        d = kv.chart_data(dict(CFG, chart_bars=120), self.db, self.bars, "down")
        self.assertEqual((len(d["bars"]), d["status"]), (120, "STAND ASIDE"))
        self.assertLessEqual(len(d["zones"]), 5)
        self.assertTrue(all(0 <= i < 120 and r >= 2.5 for i, r in d["kv"].items()))
        self.assertIn("4h down", d["subtitle"])
        last = self.bars[-1]
        kv.save(self.db, short_rec(signal_ts=last[0] + kv.M15, status="active"))
        d = kv.chart_data(dict(CFG, chart_bars=120), self.db, self.bars, "down")
        self.assertEqual((d["status"], d["sfp_x"], d["sl"]), ("SHORT active", 119, 102.0))

    def test_news_window(self):
        t = self.bars[-1][0] + kv.M15 + 2 * 3600                 # news 2 h after the last candle
        iso = kv.iso(t)
        cfg = dict(CFG, chart_bars=120, events=[{"name": "PPI", "time_utc": iso, "importance": 3},
                                                {"name": "minor", "time_utc": iso, "importance": 2}])
        d = kv.chart_data(cfg, self.db, self.bars, "down")
        self.assertEqual(len(d["news"]), 1)
        e = d["news"][0]
        self.assertEqual((e["x0"], e["x"], e["x1"]), (124, 128, 132))
        self.assertTrue(e["label"].startswith("PPI "))

    def test_render_and_send(self):
        try:
            import kvchart  # noqa: F401
        except ImportError:
            self.skipTest("matplotlib is not installed")
        with tempfile.TemporaryDirectory() as d:
            path = kv.draw_chart(CFG, self.db, self.bars, "down", os.path.join(d, "c.png"))
            with open(path, "rb") as f:
                self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")
        with mock.patch.object(kv.requests, "post", return_value=mock.Mock(ok=True)) as post:
            self.assertTrue(kv.send_chart(CFG, self.db, self.bars, "down", "cap"))
        self.assertTrue(post.call_args[0][0].endswith("/sendPhoto"))
        self.assertIn("photo", post.call_args[1]["files"])
        self.assertFalse(kv.send_chart(dict(CFG, chart=False), self.db, self.bars, "down", "cap"))


class NewsTest(unittest.TestCase):
    def setUp(self):
        self.db, self.sent = kv.open_db(":memory:"), []
        self.send = lambda c, t: self.sent.append(t)
        self.cfg = dict(CFG, events_source="claude", events=[])
        self.now = kv.ts_of("2026-12-15T09:00:00Z")

    def test_calendar_is_cleaned_stored_and_announced(self):
        raw = {"events": [
            {"name": "US PPI", "time_utc": "2026-12-15T13:30:00Z", "importance": 3, "fomc": False,
             "forecast": "0.2%", "previous": "0.3%"},
            {"name": "Retail", "time_utc": "2026-12-16T13:30:00Z", "importance": 2},
            {"name": "bad time", "time_utc": "tomorrow", "importance": 3},
            {"name": "too far", "time_utc": "2027-03-01T00:00:00Z", "importance": 3},
            {"name": "weird", "time_utc": "2026-12-16T10:00:00Z", "importance": 9}]}
        with mock.patch.object(kv, "ask_claude", return_value=raw) as ask:
            kv.refresh_calendar(self.cfg, self.db, self.now, self.send)
            kv.refresh_calendar(self.cfg, self.db, self.now, self.send)
        self.assertEqual(ask.call_args[0][4], "WebSearch")
        self.assertEqual([e["name"] for e in kv.auto_events(self.db)], ["US PPI", "Retail"])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("20:30 15/12", self.sent[0])
        run = kv.run_cfg(self.cfg, self.db, self.now)
        self.assertEqual(kv.quiet(kv.ts_of("2026-12-15T13:00:00Z"), run), "US PPI")
        self.assertEqual(kv.all_events(dict(self.cfg, events_source="manual"), self.db), [])

    def test_calendar_failure_keeps_old_events(self):
        kv.meta_set(self.db, "auto_events", json.dumps({"ts": 1, "events": [{"name": "X", "importance": 3,
                    "time_utc": "2026-12-15T13:30:00Z"}]}))
        with mock.patch.object(kv, "ask_claude", side_effect=RuntimeError("boom")), \
                mock.patch.object(kv, "notify"), self.assertLogs("kvbot", "ERROR"):
            kv.refresh_calendar(self.cfg, self.db, self.now, self.send)
        self.assertEqual(len(kv.auto_events(self.db)), 1)

    def test_pre_alert_then_result(self):
        t = kv.ts_of("2026-12-15T13:30:00Z")
        cfg = dict(self.cfg, events=[{"name": "PPI", "time_utc": "2026-12-15T13:30:00Z", "importance": 3,
                                      "forecast": "0.2%"}])
        with mock.patch.object(kv, "ask_claude") as ask:
            kv.news_followup(cfg, self.db, t - 4000, self.send)
            self.assertEqual(self.sent, [])
            kv.news_followup(cfg, self.db, t - 1800, self.send)
            kv.news_followup(cfg, self.db, t - 900, self.send)
            self.assertEqual(len(self.sent), 1)
            self.assertIn("21:30", self.sent[0])
            kv.news_followup(cfg, self.db, t + 20, self.send)
            self.assertFalse(ask.called)
            ask.return_value = {"released": False, "actual": ""}
            kv.news_followup(cfg, self.db, t + 200, self.send)
            self.assertEqual(len(self.sent), 1)
            ask.return_value = {"released": True, "actual": "0.4%", "forecast": "0.2%", "previous": "0.3%",
                                "summary": "Above forecast."}
            kv.news_followup(cfg, self.db, t + 1100, self.send)
            kv.news_followup(cfg, self.db, t + 2000, self.send)
        self.assertEqual((len(self.sent), ask.call_count), (2, 2))
        self.assertIn("actual 0.4%", self.sent[1])

    def test_gives_up_after_four_tries_and_manual_mode_never_asks(self):
        t = kv.ts_of("2026-12-15T13:30:00Z")
        ev = [{"name": "PPI", "time_utc": "2026-12-15T13:30:00Z", "importance": 3}]
        with mock.patch.object(kv, "ask_claude", return_value={"released": False}) as ask:
            for k in range(6):
                kv.news_followup(dict(self.cfg, events=ev), self.db, t + 200 + k * 900, self.send)
            self.assertEqual(ask.call_count, 4)
            self.assertIn("no figures found", self.sent[-1])
            kv.news_followup(dict(self.cfg, events=ev, events_source="manual"), kv.open_db(":memory:"),
                             t + 200, self.send)
            self.assertEqual(ask.call_count, 4)

    def test_wake_just_after_release(self):
        t = kv.ts_of("2026-12-15T13:30:00Z")
        cfg = dict(self.cfg, events=[{"name": "PPI", "time_utc": "2026-12-15T13:30:00Z", "importance": 3}])
        self.assertEqual(kv.next_news_wake(cfg, t - 100, t + 920), t + 170)
        self.assertEqual(kv.next_news_wake(cfg, t + 200, t + 920), t + 920)
        self.assertEqual(kv.next_news_wake(dict(cfg, events_source="manual"), t - 100, t + 920), t + 920)


if __name__ == "__main__":
    unittest.main()
