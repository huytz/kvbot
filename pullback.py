"""EMA200 + RSI pullback on 4h candles, trailing 3 x ATR stop, no target.

Long: close above EMA200 and RSI(14) crosses back up through 40.
Short: close below EMA200 and RSI(14) crosses back down through 60.
Entry at the signal candle close. Stop beyond the last 6 candles' extreme
plus 0.5 x ATR, then trailed 3 x ATR from the best close. One position per symbol.
"""

EMA_N, RSI_N, ATR_N = 200, 14, 14
RSI_LONG, RSI_SHORT = 40, 60
STOP_ATR, TRAIL_ATR, LOOK = 0.5, 3.0, 5
WARMUP = EMA_N + 20


def ema(x, p=EMA_N):
    out, k, e = [None] * len(x), 2 / (p + 1), None
    for i, v in enumerate(x):
        e = v if e is None else e + k * (v - e)
        out[i] = e if i >= p - 1 else None
    return out


def rsi(x, p=RSI_N):
    out, ag, al = [None] * len(x), 0.0, 0.0
    for i in range(1, len(x)):
        d = x[i] - x[i - 1]
        g, ls = max(d, 0), max(-d, 0)
        if i <= p:
            ag, al = ag + g / p, al + ls / p
        else:
            ag, al = (ag * (p - 1) + g) / p, (al * (p - 1) + ls) / p
        if i >= p:
            out[i] = 100 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def atr(bars, p=ATR_N):
    out, a = [None] * len(bars), None
    for i in range(1, len(bars)):
        h, l, pc = bars[i][2], bars[i][3], bars[i - 1][4]
        tr = max(h - l, abs(h - pc), abs(l - pc))
        a = tr if a is None else (a * (p - 1) + tr) / p
        out[i] = a if i >= p else None
    return out


def indicators(bars):
    closes = [b[4] for b in bars]
    return ema(closes), rsi(closes), atr(bars)


def signal(bars, ind, j):
    """(side, stop) when candle j closes a pullback entry, else None."""
    E, R, A = ind
    if j < WARMUP or None in (E[j], R[j], R[j - 1], A[j]):
        return None
    c = bars[j][4]
    if c > E[j] and R[j - 1] < RSI_LONG <= R[j]:
        return "long", min(b[3] for b in bars[j - LOOK:j + 1]) - STOP_ATR * A[j]
    if c < E[j] and R[j - 1] > RSI_SHORT >= R[j]:
        return "short", max(b[2] for b in bars[j - LOOK:j + 1]) + STOP_ATR * A[j]
    return None


def open_pos(symbol, bars, j, side, stop):
    c = bars[j][4]
    return {"symbol": symbol, "side": side, "entry_ts": bars[j][0], "entry": c,
            "sl0": stop, "sl": stop, "best": c, "last_ts": bars[j][0]}


def advance(pos, bars, ind, j):
    """Move an open position through candle j: returns ('stop', price) or None."""
    long = pos["side"] == "long"
    t, o, h, l, c, v = bars[j]
    pos["last_ts"] = t
    if (l <= pos["sl"]) if long else (h >= pos["sl"]):
        return "stop", pos["sl"]
    A = ind[2][j]
    pos["best"] = max(pos["best"], c) if long else min(pos["best"], c)
    trail = pos["best"] - TRAIL_ATR * A if long else pos["best"] + TRAIL_ATR * A
    pos["sl"] = max(pos["sl"], trail) if long else min(pos["sl"], trail)
    return None


def result_r(pos, price, cost_pct=0.0):
    """R of a closed position after `cost_pct` (% of price) of round-trip costs."""
    sign = 1 if pos["side"] == "long" else -1
    risk = abs(pos["entry"] - pos["sl0"])
    return sign * (price - pos["entry"]) / risk - cost_pct / (risk / pos["entry"] * 100)


def backtest(symbol, bars, cost_pct=0.0):
    """Closed trades over `bars`: list of (entry_ts, side, r)."""
    ind, pos, out = indicators(bars), None, []
    for j in range(len(bars)):
        if pos:
            hit = advance(pos, bars, ind, j)
            if not hit:
                continue
            out.append((pos["entry_ts"], pos["side"], result_r(pos, hit[1], cost_pct)))
            pos = None
        s = signal(bars, ind, j)
        if s and s[1] != bars[j][4]:
            pos = open_pos(symbol, bars, j, *s)
    return out
