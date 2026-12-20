"""Tests for telegram."""
import json
import os
import tempfile
import unittest
from unittest import mock

import requests

from kvbot.config import load_config
from kvbot.journal import open_db
from kvbot.telegram import flush_outbox, notify, telegram, telegram_test, tg_api
from tests.helpers import CFG as BASE

CFG = dict(BASE, signal_only=False)                    # plain sender; the guard has its own test


class TelegramTest(unittest.TestCase):
    def test_token_never_logged(self):
        err = requests.ConnectionError("Max retries exceeded with url: /botSECRET-TOKEN/sendMessage")
        with mock.patch("kvbot.telegram.requests.post", side_effect=err), \
                mock.patch("kvbot.telegram.time.sleep"), self.assertLogs("kvbot", "ERROR") as logs:
            self.assertFalse(telegram(CFG, "hi"))
        self.assertNotIn("SECRET-TOKEN", "\n".join(logs.output))

    def test_rejected_message_is_a_failure(self):
        resp = mock.Mock(ok=False, status_code=401, text='{"ok":false,"description":"Unauthorized"}')
        with mock.patch("kvbot.telegram.requests.post", return_value=resp), self.assertLogs("kvbot", "ERROR"):
            self.assertFalse(telegram(CFG, "hi"))

    def test_outbox_retries(self):
        db = open_db(":memory:")
        with mock.patch("kvbot.telegram.telegram", return_value=False):
            notify(CFG, "signal", db)
        self.assertEqual(db.execute("SELECT count(*) FROM outbox").fetchone()[0], 1)
        sent = []
        with mock.patch("kvbot.telegram.telegram", lambda c, t: sent.append(t) or True):
            flush_outbox(CFG, db)
        self.assertEqual(sent, ["signal · resent, delayed"])
        self.assertEqual(db.execute("SELECT count(*) FROM outbox").fetchone()[0], 0)


class TelegramSetupTest(unittest.TestCase):
    @staticmethod
    def api(answers):
        def fake(url, params=None, timeout=None):
            return mock.Mock(status_code=200, json=lambda: answers[url.rsplit("/", 1)[1]])
        return fake

    def run_test(self, cfg, answers, sent=True):
        lines = []
        with mock.patch("kvbot.telegram.requests.get", self.api(answers)), \
                mock.patch("kvbot.telegram.telegram", return_value=sent) as tg, \
                mock.patch("builtins.print", lambda *a, **k: lines.append(" ".join(map(str, a)))):
            code = telegram_test(cfg)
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
                cfg = load_config(p)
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
        with mock.patch("kvbot.telegram.requests.get", side_effect=err):
            ok, msg = tg_api(CFG, "getMe")
        self.assertFalse(ok)
        self.assertNotIn("SECRET-TOKEN", msg)
