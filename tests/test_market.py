"""Tests for market."""
import unittest

from kvbot.core import H4
from kvbot.market import agg, read_csv
from tests.helpers import SAMPLE


class AggTest(unittest.TestCase):
    def setUp(self):
        self.bars = read_csv(SAMPLE)

    def test_agg_4h(self):
        h4 = agg(self.bars, H4)
        self.assertGreater(len(h4), 5)
        first = [b for b in self.bars if h4[0][0] <= b[0] < h4[0][0] + H4]
        self.assertEqual((h4[0][1], h4[0][4]), (first[0][1], first[-1][4]))
