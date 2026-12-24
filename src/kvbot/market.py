"""Binance candles, CSV candles and candle arrays."""

import csv
import time

import requests

from .core import M15, STEP, iso, log


BASES = {"spot": (["https://api.binance.com", "https://data-api.binance.vision"], "/api/v3/klines"),
         "perp": (["https://fapi.binance.com"], "/fapi/v1/klines")}       # USDT-margined futures


def fetch_klines(symbol, interval, limit, now, market="spot"):
    step = STEP[interval]
    last_err = None
    bases, path = BASES[market]
    for base in bases:
        for attempt in range(2):
            try:
                r = requests.get(f"{base}{path}", timeout=15, params={
                    "symbol": symbol, "interval": interval, "limit": min(limit + 1, 1000)})
                r.raise_for_status()
                rows = [(int(k[0]) // 1000, float(k[1]), float(k[2]), float(k[3]),
                         float(k[4]), float(k[5])) for k in r.json()]
                rows = [b for b in rows if b[0] + step <= now]          # closed only
                check_bars(rows, step)
                return rows[-limit:]
            except Exception as e:                                  # noqa: BLE001
                if getattr(getattr(e, "response", None), "status_code", None) == 400:
                    raise RuntimeError(f"no data: {e}") from e      # unknown symbol: a retry cannot help
                last_err = e
                log.warning("fetch %s %s failed: %s", base, interval, e)
                time.sleep(3)
    raise RuntimeError(f"no data: {last_err}")


def check_bars(rows, step):
    if len(rows) < 30:
        raise ValueError("too few bars")
    for a, b in zip(rows, rows[1:]):
        if b[0] - a[0] != step:
            raise ValueError(f"gap at {iso(a[0])}")
    for t, o, h, l, c, v in rows:
        if h < max(o, c) or l > min(o, c):
            raise ValueError(f"bad bar {iso(t)}")


def read_csv(path):
    rows = []
    with open(path) as f:
        for r in csv.reader(f):
            if r and r[0].strip().isdigit():
                rows.append((int(r[0]), *map(float, r[1:6])))
    return rows


def agg(bars, step):
    """Complete `step`-second candles built from 15m candles (for --replay)."""
    buckets = {}
    for b in bars:
        buckets.setdefault(b[0] - b[0] % step, []).append(b)
    out = []
    for k in sorted(buckets):
        g = buckets[k]
        if len(g) == step // M15:
            out.append((k, g[0][1], max(x[2] for x in g), min(x[3] for x in g),
                        g[-1][4], sum(x[5] for x in g)))
    return out


class Series:
    """Candle arrays. mirror=True flips prices so long logic = short logic."""

    def __init__(self, bars, mirror=False):
        self.t = [b[0] for b in bars]
        self.v = [b[5] for b in bars]
        if mirror:
            self.o = [-b[1] for b in bars]
            self.h = [-b[3] for b in bars]
            self.l = [-b[2] for b in bars]
            self.c = [-b[4] for b in bars]
        else:
            self.o = [b[1] for b in bars]
            self.h = [b[2] for b in bars]
            self.l = [b[3] for b in bars]
            self.c = [b[4] for b in bars]
        self.n = len(bars)
        self.r = [None] * self.n
        for i in range(20, self.n):
            avg = sum(self.v[i - 20:i]) / 20
            self.r[i] = self.v[i] / avg if avg > 0 else None
