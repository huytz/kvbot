"""Tests for app."""
import os
import tempfile
import unittest
from unittest import mock

from kvbot.app import once, reload_config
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
            with mock.patch("kvbot.app.notify", lambda c, t, db=None: sent.append(t)):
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

    def test_once_replays_missed_bars(self):
        db, calls = open_db(":memory:"), []
        bars = self.bars[-150:]

        def fake_pass(cfg, db_, b, b4, send=None, j=None, tag=""):
            calls.append((j, tag))
            return "down", [], []

        cfg = dict(CFG, heartbeat_hour=-1, catchup_bars=16, pullback=False)
        with mock.patch("kvbot.app.fetch_klines", lambda s, i, n, now: bars), \
                mock.patch("kvbot.app.run_pass", fake_pass), mock.patch("kvbot.app.notify"):
            once(cfg, db)
            self.assertEqual([c[0] for c in calls], [149])
            once(cfg, db)
            self.assertEqual(len(calls), 1)
            meta_set(db, "last_bar", bars[146][0])
            once(cfg, db)
        self.assertEqual([c[0] for c in calls], [149, 147, 148, 149])
        self.assertTrue(calls[1][1].startswith("[catch-up"))
        self.assertEqual(calls[3][1], "")
