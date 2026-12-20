"""Tests for news."""
import json
import unittest
from unittest import mock

from kvbot.app import run_cfg
from kvbot.core import ts_of
from kvbot.journal import meta_set, open_db
from kvbot.news import all_events, auto_events, news_followup, next_news_wake, quiet, refresh_calendar
from tests.helpers import CFG


class NewsTest(unittest.TestCase):
    def setUp(self):
        self.db, self.sent = open_db(":memory:"), []
        self.send = lambda c, t: self.sent.append(t)
        self.cfg = dict(CFG, events_source="claude", events=[], signal_only=False)
        self.now = ts_of("2026-12-15T09:00:00Z")

    def test_calendar_is_cleaned_stored_and_announced(self):
        raw = {"events": [
            {"name": "US PPI", "time_utc": "2026-12-15T13:30:00Z", "importance": 3, "fomc": False,
             "forecast": "0.2%", "previous": "0.3%"},
            {"name": "Retail", "time_utc": "2026-12-16T13:30:00Z", "importance": 2},
            {"name": "bad time", "time_utc": "tomorrow", "importance": 3},
            {"name": "too far", "time_utc": "2027-03-01T00:00:00Z", "importance": 3},
            {"name": "weird", "time_utc": "2026-12-16T10:00:00Z", "importance": 9}]}
        with mock.patch("kvbot.news.ask_claude", return_value=raw) as ask:
            refresh_calendar(self.cfg, self.db, self.now, self.send)
            refresh_calendar(self.cfg, self.db, self.now, self.send)
        self.assertEqual(ask.call_args[0][4], "WebSearch")
        self.assertEqual([e["name"] for e in auto_events(self.db)], ["US PPI", "Retail"])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("20:30 15/12", self.sent[0])
        run = run_cfg(self.cfg, self.db, self.now)
        self.assertEqual(quiet(ts_of("2026-12-15T13:00:00Z"), run), "US PPI")
        self.assertEqual(all_events(dict(self.cfg, events_source="manual"), self.db), [])

    def test_calendar_failure_keeps_old_events(self):
        meta_set(self.db, "auto_events", json.dumps({"ts": 1, "events": [{"name": "X", "importance": 3,
                    "time_utc": "2026-12-15T13:30:00Z"}]}))
        with mock.patch("kvbot.news.ask_claude", side_effect=RuntimeError("boom")), \
                mock.patch("kvbot.telegram.notify"), self.assertLogs("kvbot", "ERROR"):
            refresh_calendar(self.cfg, self.db, self.now, self.send)
        self.assertEqual(len(auto_events(self.db)), 1)

    def test_pre_alert_then_result(self):
        t = ts_of("2026-12-15T13:30:00Z")
        cfg = dict(self.cfg, events=[{"name": "PPI", "time_utc": "2026-12-15T13:30:00Z", "importance": 3,
                                      "forecast": "0.2%"}])
        with mock.patch("kvbot.news.ask_claude") as ask:
            news_followup(cfg, self.db, t - 4000, self.send)
            self.assertEqual(self.sent, [])
            news_followup(cfg, self.db, t - 1800, self.send)
            news_followup(cfg, self.db, t - 900, self.send)
            self.assertEqual(len(self.sent), 1)
            self.assertIn("21:30", self.sent[0])
            news_followup(cfg, self.db, t + 20, self.send)
            self.assertFalse(ask.called)
            ask.return_value = {"released": False, "actual": ""}
            news_followup(cfg, self.db, t + 200, self.send)
            self.assertEqual(len(self.sent), 1)
            ask.return_value = {"released": True, "actual": "0.4%", "forecast": "0.2%", "previous": "0.3%",
                                "summary": "Above forecast."}
            news_followup(cfg, self.db, t + 1100, self.send)
            news_followup(cfg, self.db, t + 2000, self.send)
        self.assertEqual((len(self.sent), ask.call_count), (2, 2))
        self.assertIn("actual 0.4%", self.sent[1])

    def test_gives_up_after_four_tries_and_manual_mode_never_asks(self):
        t = ts_of("2026-12-15T13:30:00Z")
        ev = [{"name": "PPI", "time_utc": "2026-12-15T13:30:00Z", "importance": 3}]
        with mock.patch("kvbot.news.ask_claude", return_value={"released": False}) as ask:
            for k in range(6):
                news_followup(dict(self.cfg, events=ev), self.db, t + 200 + k * 900, self.send)
            self.assertEqual(ask.call_count, 4)
            self.assertIn("no figures found", self.sent[-1])
            news_followup(dict(self.cfg, events=ev, events_source="manual"), open_db(":memory:"),
                             t + 200, self.send)
            self.assertEqual(ask.call_count, 4)

    def test_wake_just_after_release(self):
        t = ts_of("2026-12-15T13:30:00Z")
        cfg = dict(self.cfg, events=[{"name": "PPI", "time_utc": "2026-12-15T13:30:00Z", "importance": 3}])
        self.assertEqual(next_news_wake(cfg, t - 100, t + 920), t + 170)
        self.assertEqual(next_news_wake(cfg, t + 200, t + 920), t + 920)
        self.assertEqual(next_news_wake(dict(cfg, events_source="manual"), t - 100, t + 920), t + 920)
