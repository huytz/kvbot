"""Shared fixtures: config, synthetic candles and sample data."""
import math
import os
import random

from kvbot.config import DEFAULTS
from kvbot.core import H4, M15, iso
from kvbot.patterns import clean_patterns

SAMPLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "sample_m15.csv")
CFG = dict(DEFAULTS, telegram_token="SECRET-TOKEN", telegram_chat_id="1")
T0 = 1_800_000_000 - 1_800_000_000 % H4


def bar(i, h, l, c=None):
    c = (h + l) / 2 if c is None else c
    return (T0 + i * M15, c, h, l, c, 1.0)


def short_rec(**kw):
    rec = {"id": "x", "side": "short", "signal_ts": T0, "entry_lo": 99.0, "entry_hi": 101.0,
           "entry": 100.0, "sl": 102.0, "tp": 96.0, "rr_planned": 2.0, "status": "pending",
           "fill_time": None, "close_time": None, "result_r": None}
    rec.update(kw)
    return rec


def walk(n=1200, seed=1):
    """Synthetic 4h candles: noisy random walk with slow swings."""
    rnd, p, out = random.Random(seed), 100.0, []
    for i in range(n):
        o = p
        p = max(1.0, p * (1 + 0.004 * math.sin(i / 60) + rnd.gauss(0, 0.012)))
        out.append((T0 + i * H4, o, max(o, p) * (1 + rnd.random() * 0.004),
                    min(o, p) * (1 - rnd.random() * 0.004), p, 1.0))
    return out


def legs(points, step=H4):
    """Candles walking through the given prices, 4 bars per leg."""
    out, t = [], T0
    for a, b in zip(points, points[1:]):
        for k in range(4):
            o, c = a + (b - a) * k / 4, a + (b - a) * (k + 1) / 4
            out.append((t, o, max(o, c), min(o, c), c, 1.0))
            t += step
    return out


def candles(closes, vols=None):
    """4h candles from closes, with 0.2 wicks."""
    out = []
    for k, c in enumerate(closes):
        o = closes[k - 1] if k else c
        out.append((k * H4, o, max(o, c) + 0.2, min(o, c) - 0.2, c, (vols or {}).get(k, 10.0)))
    return out


def pattern(kind, bars, *idx, direction="bullish"):
    raw = {"kind": kind, "name": "x", "timeframe": "4h", "status": "forming", "direction": direction,
           "level": 1, "target": None, "note": "n",
           "anchors": [{"time_utc": iso(bars[k][0]), "price": bars[k][4]} for k in idx]}
    return clean_patterns([raw])[0]
