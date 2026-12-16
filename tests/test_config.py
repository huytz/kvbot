"""Tests for config."""
import json
import os
import tempfile
import unittest

from kvbot.config import config_problems, load_config
from kvbot.core import ts_of
from kvbot.news import quiet
from tests.helpers import CFG, T0


class ConfigTest(unittest.TestCase):
    def test_db_path_follows_config_dir_and_trend_is_normalised(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config.json")
            with open(p, "w") as f:
                json.dump({"trend": " Down ", "db_path": "kvbot.db"}, f)
            cfg = load_config(p)
        self.assertEqual(cfg["db_path"], os.path.join(d, "kvbot.db"))
        self.assertEqual(cfg["trend"], "down")
        self.assertEqual(config_problems(cfg), [])

    def test_problems(self):
        cfg = dict(CFG, trend="dwn", events=[{"name": "CPI", "time_utc": "soon", "importance": 3}])
        self.assertEqual(len(config_problems(cfg)), 2)
        self.assertIsNone(quiet(T0, cfg))

    def test_event_without_zone_is_utc(self):
        self.assertEqual(ts_of("2027-01-13T13:30:00"), ts_of("2027-01-13T13:30:00Z"))
        cfg = dict(CFG, events=[{"name": "FED", "time_utc": "2027-01-27T19:00:00", "importance": 3, "fomc": True}])
        t = ts_of("2027-01-27T19:00:00Z")
        self.assertEqual(quiet(t + 89 * 60, cfg), "FED")
        self.assertIsNone(quiet(t + 91 * 60, cfg))


class PullbackConfigTest(unittest.TestCase):
    def test_bad_symbols_are_reported(self):
        self.assertTrue(config_problems(dict(CFG, pullback_symbols="BTCUSDT")))
        self.assertFalse(config_problems(dict(CFG)))
