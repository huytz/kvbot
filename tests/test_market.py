"""Tests for market."""
import unittest
from unittest import mock

from kvbot.core import H4
from kvbot.market import agg, fetch_klines, read_csv
from tests.helpers import SAMPLE


class AggTest(unittest.TestCase):
    def setUp(self):
        self.bars = read_csv(SAMPLE)

    def test_agg_4h(self):
        h4 = agg(self.bars, H4)
        self.assertGreater(len(h4), 5)
        first = [b for b in self.bars if h4[0][0] <= b[0] < h4[0][0] + H4]
        self.assertEqual((h4[0][1], h4[0][4]), (first[0][1], first[-1][4]))

    def test_perp_candles_come_from_the_futures_api(self):
        rows = [[(1_800_000_000 + i * 900) * 1000, "1", "2", "0.5", "1.5", "10"] for i in range(40)]
        ok = mock.Mock(json=lambda: rows)
        with mock.patch("kvbot.market.requests.get", return_value=ok) as get:
            bars = fetch_klines("BTCUSDT", "15m", 30, 1_800_000_000 + 40 * 900, "perp")
            self.assertEqual(get.call_args[0][0], "https://fapi.binance.com/fapi/v1/klines")
            fetch_klines("BTCUSDT", "15m", 30, 1_800_000_000 + 40 * 900)
            self.assertEqual(get.call_args[0][0], "https://api.binance.com/api/v3/klines")
        self.assertEqual((len(bars), bars[-1][4]), (30, 1.5))


    def test_an_unknown_symbol_is_not_retried(self):
        import requests
        bad = requests.HTTPError("400 Bad Request", response=mock.Mock(status_code=400))
        with mock.patch("kvbot.market.requests.get", return_value=mock.Mock(raise_for_status=mock.Mock(
                side_effect=bad))) as get, mock.patch("kvbot.market.time.sleep") as nap:
            with self.assertRaises(RuntimeError):
                fetch_klines("NOPEUSDT", "1w", 30, 1_800_000_000)
        self.assertEqual((get.call_count, nap.call_count), (1, 0))
