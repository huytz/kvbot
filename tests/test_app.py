"""Tests for app."""
import os
import tempfile
import unittest
from unittest import mock

from kvbot.app import housekeeping, once, reload_config, status_text
from kvbot.config import config_problems
from kvbot.telegram import deliver, ops, poll_commands
from kvbot.config import load_config
from kvbot.journal import meta_set, open_db
from kvbot.market import read_csv
from tests.helpers import SAMPLE, CFG


class ReloadTest(unittest.TestCase):
    def test_broken_file_keeps_running_config(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config.json")
            with open(p, "w") as f:
                f.write('{"trend": "up"}')
            cfg, db, sent = load_config(p), open_db(":memory:"), []
            with open(p, "w") as f:
                f.write('{"trend": ')
            with mock.patch("kvbot.app.ops", lambda c, db, t: sent.append(t)):
                reload_config(cfg, db)
                reload_config(cfg, db)
                self.assertEqual((cfg["trend"], len(sent)), ("up", 1))
                with open(p, "w") as f:
                    f.write('{"trend": "down"}')
                reload_config(cfg, db)
            self.assertEqual((cfg["trend"], len(sent)), ("down", 2))


class OnceTest(unittest.TestCase):
    def setUp(self):
        self.bars = read_csv(SAMPLE)

    def test_only_trades_reach_telegram(self):
        db, sent = open_db(":memory:"), []
        cfg = dict(CFG, heartbeat_hour=0, events_source="claude")
        db.execute("INSERT INTO pullback(symbol, side, entry_ts, entry, sl0, sl, best, last_ts, sl_sent, "
                   "status) VALUES('BTCUSDT','short',1,46926,47967,47967,46926,1,47967,'open')")
        with mock.patch("kvbot.telegram.telegram", lambda c, t, html=False: sent.append(t) or True), \
                mock.patch("kvbot.app.send_chart") as chart:
            deliver(cfg, db, "Trend (claude): unclear → up")
            deliver(cfg, db, "📐 CHART PATTERN (Claude)\n\nTriangle")
            deliver(cfg, db, "CPI is due at 20:30")
            self.assertEqual(sent, [])                            # context is never a message
            deliver(cfg, db, "[TRADE] SHORT BTC · 4h pullback\nStop moved to 47,500")
            housekeeping(cfg, db, "up", bars=[1])                 # daily line: log only
            ops(cfg, db, "KV bot: cannot fetch price data")       # errors: log only
            self.assertEqual(sent, ["[TRADE] SHORT BTC · 4h pullback\nStop moved to 47,500"])
            loud = dict(cfg, signal_only=False)
            meta_set(db, "last_heartbeat", "")
            housekeeping(loud, db, "up")
            deliver(loud, db, "Trend (claude): up → down")
        self.assertEqual(sent[1:], ["KV bot is running · 4h pullback: 1 open\n"
                                    "  4h pullback · SHORT BTC · open from 46,926 · SL 47,967",
                                    "[CONTEXT] Trend (claude): up → down"])
        chart.assert_not_called()

    def test_status_command_is_answered_for_the_configured_chat_only(self):
        import time as real
        db, sent, calls = open_db(":memory:"), [], []
        db.execute("INSERT INTO pullback(symbol, side, entry_ts, entry, sl0, sl, best, last_ts, sl_sent, "
                   "status) VALUES('BTCUSDT','short',1,46926,47967,47967,46926,1,47967,'open')")
        ups = [{"update_id": 7, "message": {"text": "/status", "chat": {"id": 999}}},
               {"update_id": 8, "message": {"text": "/status@kvbot now", "chat": {"id": 1}}},
               {"update_id": 9, "message": {"text": "hello", "chat": {"id": 1}}}]

        def get(url, params=None, timeout=None):
            calls.append(params)
            real.sleep(0.01)
            return mock.Mock(ok=True, json=lambda: {"result": ups if len(calls) == 2 else []})

        with mock.patch("kvbot.telegram.requests.get", get), \
                mock.patch("kvbot.telegram.telegram", lambda c, t, html=False, reply=False: sent.append(t) or True):
            poll_commands(CFG, db, real.time() + 0.15, lambda w, a: status_text(CFG, db, w))
        self.assertEqual(calls[0]["offset"], -1)                  # first run: the backlog is skipped
        self.assertEqual(calls[-1]["offset"], 10)
        self.assertEqual(len(sent), 1)                            # the other chat gets no answer
        self.assertIn("4h pullback · SHORT BTC · open from 46,926 · SL 47,967", sent[0])
        self.assertIn("closed 0 closed", sent[0])
        self.assertTrue(status_text(CFG, db, "/help").startswith("/status"))

    def test_new_config_keys_are_checked(self):
        self.assertEqual(config_problems(CFG), [])
        bad = config_problems(dict(CFG, pullback_market="swap", healthcheck_url="http://x", fee_taker_pct=-1))
        self.assertEqual(len(bad), 3)

    def test_nothing_but_a_signal_can_reach_telegram(self):
        """Every producer of messages runs against the real senders; only signals hit the wire."""
        from kvbot.strategies.keyvolume import replay
        from kvbot.strategies.pullback import pb_symbol, WARMUP
        from kvbot.telegram import SIGNAL, flush_outbox, notify, telegram, telegram_photo
        from kvbot.trend import refresh_trend
        from tests.helpers import walk
        db, wire = open_db(":memory:"), []
        cfg = dict(CFG, heartbeat_hour=0, events_source="claude", trend="down", keyvolume=True)
        post = lambda url, data=None, files=None, timeout=None: wire.append(      # noqa: E731
            data.get("text") or data.get("caption")) or mock.Mock(ok=True)
        png = os.path.join(tempfile.mkdtemp(), "x.png")
        with open(png, "wb") as f:
            f.write(b"png")
        with mock.patch("kvbot.telegram.requests.post", post):
            for text in ("Trend (claude): up → down", "📐 CHART PATTERN (Claude)\n\nTriangle",
                         "CPI is due at 20:30", "KV bot: cannot fetch price data"):
                deliver(cfg, db, text), notify(cfg, text, db), ops(cfg, db, text)
                telegram(cfg, text), telegram_photo(cfg, png, text)
            housekeeping(cfg, db, "up", bars=[1])
            refresh_trend(dict(cfg, trend="auto", trend_source="swing"), db, walk(300), walk(300), 1000,
                          lambda c, t: deliver(c, db, t))
            self.assertEqual(wire, [])                            # none of that is a signal
            bars, pdb = walk(), open_db(":memory:")
            meta_set(pdb, "pb_last_X", bars[WARMUP - 1][0])
            for k in range(WARMUP, len(bars)):                    # 4h pullback: entries and follow-ups
                for m in pb_symbol(cfg, pdb, "X", bars[:k + 1]):
                    telegram(cfg, m)
            flush_outbox(cfg, pdb)                                # ... and their delayed copies
            kv = []
            with mock.patch("builtins.print", lambda *a, **k: kv.append(a[-1] if a else "")):
                replay(cfg, SAMPLE)                               # 15m Key Volume, when switched on
            for m in [x for x in kv if isinstance(x, str) and "[TRADE]" in x]:
                telegram(cfg, m[m.index("[TRADE]"):].replace(" | ", "\n"))
            telegram(cfg, status_text(cfg, db), reply=True)       # the answer to /status
        self.assertGreater(len(wire), 40)
        signals, kinds = wire[:-1], set()
        for m in signals:
            self.assertTrue(SIGNAL.match(m), m)
            kinds.add(m.split("\n")[1].split(" ")[0] + ("+" if "resent" in m.split("\n")[0] else ""))
        self.assertTrue({"Entry", "Stop", "Closed", "Entry+", "TP"} <= kinds, kinds)
        self.assertTrue(wire[-1].startswith("Status · "))

    def test_m15_strategy_is_off_by_default(self):
        db, bars = open_db(":memory:"), self.bars[-150:]
        cfg = dict(CFG, heartbeat_hour=-1, pullback=False)
        with mock.patch("kvbot.app.fetch_klines", lambda s, i, n, now: bars), \
                mock.patch("kvbot.app.run_pass") as kv, mock.patch("kvbot.telegram.telegram"):
            once(cfg, db)
        kv.assert_not_called()

    def test_once_replays_missed_bars(self):
        db, calls = open_db(":memory:"), []
        bars = self.bars[-150:]

        def fake_pass(cfg, db_, b, b4, send=None, j=None, tag=""):
            calls.append((j, tag))
            return "down", [], []

        cfg = dict(CFG, heartbeat_hour=-1, catchup_bars=16, pullback=False, keyvolume=True)
        with mock.patch("kvbot.app.fetch_klines", lambda s, i, n, now: bars), \
                mock.patch("kvbot.app.run_pass", fake_pass), mock.patch("kvbot.telegram.telegram"):
            once(cfg, db)
            self.assertEqual([c[0] for c in calls], [149])
            once(cfg, db)
            self.assertEqual(len(calls), 1)
            meta_set(db, "last_bar", bars[146][0])
            once(cfg, db)
        self.assertEqual([c[0] for c in calls], [149, 147, 148, 149])
        self.assertTrue(calls[1][1].startswith("[catch-up"))
        self.assertEqual(calls[3][1], "")


class WatchStopsTest(unittest.TestCase):
    def test_stops_are_checked_each_minute_until_the_next_pass(self):
        from kvbot import app
        clock = [900_000.0]
        with mock.patch.object(app.time, "time", lambda: clock[0]), \
                mock.patch.object(app, "poll_commands",
                                  side_effect=lambda c, d, until, a: clock.__setitem__(0, until)), \
                mock.patch.object(app, "pb_stops", side_effect=[None, RuntimeError("x"), None]) as stops:
            app.watch_stops({"pullback": True}, None, 900_000 + 200)
        self.assertEqual([c[0][2] for c in stops.call_args_list], [900_065, 900_125, 900_185])
        self.assertEqual(clock[0], 900_200)


class WatchlistTest(unittest.TestCase):
    def test_add_and_remove_edit_the_config_file_only(self):
        import json
        from kvbot import app
        from kvbot.config import load_config
        from kvbot.strategies.pullback import WARMUP
        db = open_db(":memory:")
        bars = [(i * 14400, 1, 1, 1, 1, 1.0) for i in range(WARMUP + 10)]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            with open(path, "w") as f:
                json.dump({"telegram_token": "T", "pullback_symbols": ["BTCUSDT"]}, f)
            cfg = load_config(path)
            def read():
                with open(path, encoding="utf-8") as f:
                    return json.load(f)
            with mock.patch.object(app, "fetch_klines", return_value=bars) as f:
                self.assertIn("Added STRKUSDT", app.command(cfg, db, "/add", "strk"))
                self.assertEqual(f.call_args[0][0], "STRKUSDT")
                self.assertIn("already", app.command(cfg, db, "/add", "STRKUSDT"))
                f.return_value = bars[:50]
                self.assertIn("not added", app.command(cfg, db, "/add", "NEW"))
                f.side_effect = RuntimeError("no data")
                self.assertIn("not found", app.command(cfg, db, "/add", "NOPE"))
            self.assertIn("Usage", app.command(cfg, db, "/add", "a/b"))
            self.assertEqual(read(), {"telegram_token": "T", "pullback_symbols": ["BTCUSDT", "STRKUSDT"]})
            self.assertEqual(cfg["pullback_symbols"], ["BTCUSDT", "STRKUSDT"])
            self.assertEqual(app.command(cfg, db, "/list"), "Watching (4h pullback): BTCUSDT, STRKUSDT")
            db.execute("INSERT INTO pullback(symbol, side, entry_ts, entry, sl0, sl, best, last_ts, "
                       "sl_sent, status) VALUES('STRKUSDT','short',1,2,3,3,2,1,3,'open')")
            self.assertIn("open signal", app.command(cfg, db, "/remove", "STRK"))
            db.execute("UPDATE pullback SET status='closed'")
            self.assertIn("Removed STRKUSDT", app.command(cfg, db, "/remove", "STRK"))
            self.assertIn("not in the list", app.command(cfg, db, "/remove", "STRK"))
            self.assertIn("last symbol", app.command(cfg, db, "/remove", "BTC"))
            self.assertEqual(read()["pullback_symbols"], ["BTCUSDT"])
            self.assertEqual(config_problems(load_config(path)), [])

    def test_check_answers_with_the_elliott_picture_only(self):
        from kvbot import app
        db = open_db(":memory:")
        with mock.patch.object(app, "send_wave_chart") as draw:
            self.assertIsNone(app.command(CFG, db, "/check", "strk 1W"))   # no text: the picture is it
            for _ in range(200):
                if draw.called and app.DRAWING.acquire(blocking=False):
                    app.DRAWING.release()
                    break
                __import__("time").sleep(0.01)
        self.assertEqual(draw.call_args[0][1:3], ("STRKUSDT", "1w"))
        app.DRAWING.acquire()
        try:
            self.assertIn("another one is being drawn", app.command(CFG, db, "/check", "btc"))
        finally:
            app.DRAWING.release()
        self.assertTrue(app.command(CFG, db, "/check", "").startswith("Usage: /check STRK"))
        self.assertTrue(app.command(CFG, db, "/check", "strk 5m").startswith("Usage"))
