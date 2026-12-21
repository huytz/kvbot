"""Auto trend: swing structure, the Claude view and its journal."""

import json
from datetime import datetime, timezone

from .core import D1, fmt, local_time, log, say
from .journal import meta_get, meta_set
from .telegram import once_a_day
from .claude import ask_claude
from .patterns import PATTERNS, POINT, clean_patterns, pattern_lines, send_pattern_charts, settle_patterns


def zigzag(bars, pct):
    """Alternating swing pivots (ts, "H"|"L", price); the last one is still open."""
    th, piv, d, hi, lo = pct / 100, [], 0, 0, 0
    for i in range(1, len(bars)):
        h, l = bars[i][2], bars[i][3]
        if d == 0:
            hi = i if h > bars[hi][2] else hi
            lo = i if l < bars[lo][3] else lo
            if bars[hi][2] >= bars[lo][3] * (1 + th) and hi != lo:
                d = 1 if hi > lo else -1
                first = lo if d == 1 else hi
                piv.append((bars[first][0], "L" if d == 1 else "H", bars[first][3 if d == 1 else 2]))
        elif d == 1:
            if h > bars[hi][2]:
                hi = i
            elif l <= bars[hi][2] * (1 - th):
                piv.append((bars[hi][0], "H", bars[hi][2]))
                d, lo = -1, min(range(hi + 1, i + 1), key=lambda k: bars[k][3])
        else:
            if l < bars[lo][3]:
                lo = i
            elif h >= bars[lo][3] * (1 + th):
                piv.append((bars[lo][0], "L", bars[lo][3]))
                d, hi = 1, max(range(lo + 1, i + 1), key=lambda k: bars[k][2])
    if d == 1:
        piv.append((bars[hi][0], "H", bars[hi][2]))
    elif d == -1:
        piv.append((bars[lo][0], "L", bars[lo][3]))
    return piv


def structure(piv):
    """down = lower highs and lower lows, up = the opposite, else unclear."""
    hs = [p[2] for p in piv if p[1] == "H"][-2:]
    ls = [p[2] for p in piv if p[1] == "L"][-2:]
    if len(hs) < 2 or len(ls) < 2:
        return "unclear"
    if hs[1] < hs[0] and ls[1] < ls[0]:
        return "down"
    if hs[1] > hs[0] and ls[1] > ls[0]:
        return "up"
    return "unclear"


def swing_view(b4, b1, cfg):
    """Rule-based trend: 4h structure, vetoed when the 1d structure points the other way."""
    p4, p1 = zigzag(b4, cfg["swing_pct_4h"]), zigzag(b1, cfg["swing_pct_1d"])
    t4, t1 = structure(p4), structure(p1)
    trend = t4 if t1 in (t4, "unclear") else "unclear"
    inv = None
    if trend != "unclear":
        want = "H" if trend == "down" else "L"
        done = [p[2] for p in p4[:-1] if p[1] == want]      # confirmed pivots only
        inv = done[-1] if done else None
        last = b4[-1][4]
        if inv is None or (inv <= last if trend == "down" else inv >= last):
            trend, inv = "unclear", None
    return {"trend": trend, "invalidation": inv, "trend_4h": t4, "trend_1d": t1,
            "source": "swing", "reason": "4h and 1d swing structure"}


CLAUDE_SYSTEM = (
    "You are an Elliott Wave analyst for a crypto signal bot. You get closed 1d and 4h "
    "candles (UTC, oldest first) and zigzag pivots computed from them. Count the waves on "
    "1d, then on 4h inside that picture, and answer with the structured output only.\n"
    "- trend: the side a 15m with-trend trader should take in the next hours. Use 'unclear' "
    "when the count is ambiguous, when confidence is below 0.5, or when the 4h move looks "
    "like a late-stage correction against the 1d trend.\n"
    "- invalidation_4h_close: the 4h closing price that proves the 4h count wrong. It must "
    "be ABOVE the last close for 'down' and BELOW it for 'up'; null for 'unclear'.\n"
    "- Respect the hard rules: wave 2 never retraces past the start of wave 1, wave 3 is "
    "never the shortest, wave 4 does not enter wave 1 territory in an impulse.\n"
    "- A previous view may be given. Keep its trend and invalidation unless price has "
    "invalidated it or a clearly better count exists: the bot must not flip-flop.\n"
    "- count_1d, count_4h: one short sentence each. reason: {lang}, at most 200 characters.\n"
    "- patterns: classical chart patterns that are clearly visible on 4h or 1d. timeframe = "
    "where you read it; it is always drawn on 4h candles, so every anchor must lie inside the "
    "4h data given. Give up to 3 candidate readings; when the same candles can be read two ways "
    "(say a flag or a head and shoulders) give both, because the program scores every reading "
    "against price and volume rules and keeps the best. The "
    "most important first. Give an empty list when none is clear: never force a pattern. You "
    "only name the pattern and mark its anchor candles; the program draws it and works out "
    "entry, stop and target from the candles. kind and its anchors, in time order "
    "(time_utc must be the time of a candle in the data, price its high or low):\n"
    "  bull_flag, bear_flag, bull_pennant, bear_pennant: [pole start, pole end, last candle "
    "still inside the consolidation]. The pole is one sharp move; the consolidation is small, "
    "drifts against the pole and must retrace less than 50% of it (ideally under 38%).\n"
    "  head_and_shoulders, inverse_head_and_shoulders: [left shoulder, neckline point, head, "
    "neckline point, right shoulder]. Shoulders at similar prices, head beyond both.\n"
    "  cup_and_handle, inverse_cup_and_handle: [left rim, cup bottom, right rim, handle "
    "extreme]. A rounded cup, then a handle that retraces less than half of it.\n"
    "  double_top, double_bottom: [first extreme, middle swing, second extreme].\n"
    "  triangle, rising_wedge, falling_wedge: [first candle, last candle] of the formation.\n"
    "  other: 2 to 8 turning points; also give level and target yourself.\n"
    "name = the usual name of the pattern. status, level and target are only used for kind "
    "'other'; give your best estimate otherwise. direction = the side the pattern is expected "
    "to break. note = {lang}, at most 120 characters, the key dates or prices.")
CLAUDE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["trend_1d", "trend_4h", "trend", "invalidation_4h_close",
                 "count_1d", "count_4h", "confidence", "reason", "patterns"],
    "properties": {
        "trend_1d": {"type": "string", "enum": ["up", "down", "unclear"]},
        "trend_4h": {"type": "string", "enum": ["up", "down", "unclear"]},
        "trend": {"type": "string", "enum": ["up", "down", "unclear"]},
        "invalidation_4h_close": {"type": ["number", "null"]},
        "count_1d": {"type": "string"}, "count_4h": {"type": "string"},
        "confidence": {"type": "number"}, "reason": {"type": "string"},
        "patterns": {"type": "array", "maxItems": 3, "items": {
            "type": "object", "additionalProperties": False,
            "required": ["kind", "name", "timeframe", "status", "direction", "level", "target",
                         "note", "anchors"],
            "properties": {
                "kind": {"type": "string", "enum": list(PATTERNS)},
                "name": {"type": "string"}, "timeframe": {"type": "string", "enum": ["4h", "1d"]},
                "status": {"type": "string", "enum": ["forming", "confirmed", "failed"]},
                "direction": {"type": "string", "enum": ["bullish", "bearish"]},
                "level": {"type": "number"}, "target": {"type": ["number", "null"]},
                "note": {"type": "string"},
                "anchors": {"type": "array", "maxItems": 8, "items": POINT}}}},
    },
}


def claude_prompt(cfg, b4, b1, prev):
    def table(bars, n, tf):
        f = "%Y-%m-%d" if tf == "1d" else "%Y-%m-%d %H:%M"
        return "\n".join(f"{datetime.fromtimestamp(b[0], timezone.utc).strftime(f)},"
                         f"{b[1]:.6g},{b[2]:.6g},{b[3]:.6g},{b[4]:.6g}" for b in bars[-n:])

    def pivots(bars, pct, tf):
        f = "%Y-%m-%d" if tf == "1d" else "%Y-%m-%d %H:%M"
        return " | ".join(f"{datetime.fromtimestamp(t, timezone.utc).strftime(f)} {k} {p:.6g}"
                          for t, k, p in zigzag(bars, pct)[-14:])

    old = "none"
    if prev:
        old = json.dumps({k: prev.get(k) for k in ("trend", "invalidation", "count_1d", "count_4h")},
                         ensure_ascii=False)
    return (f"Symbol: {cfg['symbol']}. Last 4h close: {b4[-1][4]:.6g}.\n"
            f"Previous view: {old}\n\n"
            f"1d zigzag pivots ({cfg['swing_pct_1d']}%): {pivots(b1, cfg['swing_pct_1d'], '1d')}\n"
            f"4h zigzag pivots ({cfg['swing_pct_4h']}%): {pivots(b4, cfg['swing_pct_4h'], '4h')}\n\n"
            f"1d candles (date,open,high,low,close):\n{table(b1, 150, '1d')}\n\n"
            f"4h candles (time,open,high,low,close):\n{table(b4, 120, '4h')}\n")


def check_view(ans, last):
    """Validate Claude's answer against the last 4h close; raises ValueError when unusable."""
    trend, inv = ans.get("trend"), ans.get("invalidation_4h_close")
    if trend not in ("up", "down", "unclear"):
        raise ValueError(f"unknown trend: {trend!r}")
    if trend == "unclear":
        inv = None
    elif isinstance(inv, bool) or not isinstance(inv, (int, float)):
        raise ValueError("missing invalidation")
    elif not (last < inv <= last * 1.3 if trend == "down" else last * 0.7 <= inv < last):
        raise ValueError(f"invalidation {inv} is on the wrong side of price {last}")
    return {"trend": trend, "invalidation": inv, "trend_4h": ans.get("trend_4h"),
            "trend_1d": ans.get("trend_1d"), "count_4h": str(ans.get("count_4h", ""))[:300],
            "count_1d": str(ans.get("count_1d", ""))[:300], "confidence": ans.get("confidence"),
            "source": "claude", "reason": str(ans.get("reason", ""))[:200],
            "patterns": clean_patterns(ans.get("patterns"))}


def get_view(db):
    raw = meta_get(db, "trend_view")
    return json.loads(raw) if raw else None


def refresh_trend(cfg, db, b4, b1, now, send):
    """Recompute the auto trend, store it, and tell the user when it changed."""
    prev = get_view(db)
    meta_set(db, "trend_checked", int(now))
    view = None
    if cfg["trend_source"] == "claude":
        try:
            view = check_view(ask_claude(cfg, claude_prompt(cfg, b4, b1, prev),
                                         CLAUDE_SYSTEM.replace("{lang}", say("English", "Vietnamese")),
                                         CLAUDE_SCHEMA),
                              b4[-1][4])
            settle_patterns(view["patterns"], b4, (prev or {}).get("patterns", []))
        except Exception as e:                                   # noqa: BLE001
            log.error("claude trend failed: %s", e)
            fresh = prev and prev.get("source") == "claude" and \
                now - prev["ts"] < cfg["trend_max_age_hours"] * 3600
            once_a_day(cfg, db, "last_claude_notice",
                       f"KV bot: no analysis from the Claude CLI ({str(e)[:100]}). "
                       + ("Keeping the previous view." if fresh else "Using swing structure for now."))
            if fresh:
                return prev
    swing = swing_view(b4, b1, cfg)
    view = view or swing
    view["ts"] = int(now)
    db.execute("INSERT OR REPLACE INTO views VALUES(?,?,?,?,?,?,?,?)",      # journal for --views
               (int(now), view["source"], view["trend"], view["invalidation"], view.get("confidence"),
                b4[-1][4], swing["trend"], view["reason"]))
    if not prev or (prev["trend"], prev["invalidation"]) != (view["trend"], view["invalidation"]):
        side = "above" if view["trend"] == "down" else "below"
        tail = f" · invalid on a 4h close {side} {fmt(view['invalidation'])}" \
            if view["invalidation"] is not None else ""
        send(cfg, f"Trend ({view['source']}): {prev['trend'] if prev else '—'} → {view['trend']}"
                  f"{tail} · 1d {view['trend_1d']}, 4h {view['trend_4h']} · {view['reason']}")
    key = lambda v: sorted((p["name"].lower(), p["status"])                    # noqa: E731
                           for p in (v or {}).get("patterns", []))
    if view.get("patterns") and key(view) != key(prev):         # new or changed pattern
        send(cfg, "📐 CHART PATTERN (Claude)\n\n" + "\n\n".join(pattern_lines(view["patterns"])))
        if not cfg["signal_only"]:                              # pictures are context too
            send_pattern_charts(cfg, view["patterns"], b4, b1)
    meta_set(db, "trend_view", json.dumps(view, ensure_ascii=False))
    return view


HORIZONS = (4, 12, 24)                                  # hours after a view


def score_views(rows, bars):
    """Did price follow each recorded view? rows = views table, bars = closed 1h candles."""
    close = {b[0]: b[4] for b in bars}
    out = {}
    for name, pick in (("claude", lambda r: r["trend"] if r["source"] == "claude" else None),
                       ("swing", lambda r: r["swing_trend"])):
        st = {"views": 0, "unclear": 0, "stopped": [0, 0],
              "h": {h: {"n": 0, "hit": 0, "sum": 0.0} for h in HORIZONS}}
        for r in rows:
            trend = pick(r)
            if trend is None:
                continue
            st["views"] += 1
            if trend not in ("up", "down"):
                st["unclear"] += 1
                continue
            sign = 1 if trend == "up" else -1
            for h in HORIZONS:
                t = (r["ts"] + h * 3600) // 3600 * 3600 - 3600      # last 1h candle closed by then
                if t in close:
                    ret = (close[t] / r["price"] - 1) * 100 * sign
                    x = st["h"][h]
                    x["n"], x["hit"], x["sum"] = x["n"] + 1, x["hit"] + (ret > 0), x["sum"] + ret
            day = [close[t] for t in range(r["ts"] // 3600 * 3600, r["ts"] + D1, 3600) if t in close]
            if name == "claude" and r["invalidation"] is not None and len(day) >= 23:
                hit = any(c > r["invalidation"] if trend == "down" else c < r["invalidation"] for c in day)
                st["stopped"] = [st["stopped"][0] + hit, st["stopped"][1] + 1]
        out[name] = st
    return out


def views_report(rows, bars, html=False):
    """Scores as a fixed-width table; html=True wraps it in <pre> for Telegram."""
    if not rows:
        return "No trend views recorded yet (they are logged at every auto-trend refresh)."
    sc = score_views(rows, bars)
    table = [f"{'Source':<6}  {'After':>5}  {'Scored':>6}  {'Hit':>4}  {'Avg':>7}"]
    for name, st in sc.items():
        for h, x in st["h"].items():
            hit = f"{round(100 * x['hit'] / x['n'])}%" if x["n"] else "–"
            avg = f"{x['sum'] / x['n']:+.2f}%" if x["n"] else "–"
            table.append(f"{name:<6}  {f'+{h}h':>5}  {x['n']:>6}  {hit:>4}  {avg:>7}")
    table = "\n".join(table)
    cl = [r for r in rows if r["source"] == "claude"]
    stop = sc["claude"]["stopped"]
    lines = [f"Trend views · {local_time(rows[0]['ts'], '%d/%m')}–{local_time(rows[-1]['ts'], '%d/%m')} "
             f"(UTC+7) · {len(rows)} recorded",
             f"<pre>{table}</pre>" if html else table,
             "Hit = price moved the called way. Avg = mean move that way.",
             " · ".join(f"{n}: {st['views']} views, {st['unclear']} unclear" for n, st in sc.items())]
    if stop[1]:
        lines.append(f"Invalidation crossed within 24h: {stop[0]}/{stop[1]}")
    if cl:
        lines.append(f"Claude agrees with swing: {sum(r['trend'] == r['swing_trend'] for r in cl)}/{len(cl)}")
    lines.append("Under ~100 scored views this is noise.")
    return "\n".join(lines)


def view_cfg(cfg, db, now=None):
    """Config with trend and invalidation filled in from the stored view when trend=auto."""
    if cfg["trend"] != "auto":
        return cfg
    view = get_view(db)
    if not view or (now is not None and now - view["ts"] > 86400):      # too old to trust
        return dict(cfg, trend="unclear", invalidation_4h_close=None)
    return dict(cfg, trend=view["trend"], invalidation_4h_close=view["invalidation"],
                pattern=(view.get("patterns") or [None])[0])


def effective_trend(cfg, db, bars4h, send):
    """Config trend, latched to "unclear" once a 4h candle closes past the invalidation."""
    trend, inv = cfg["trend"], cfg["invalidation_4h_close"]
    if trend not in ("down", "up"):
        return "unclear"
    key = f"{trend}:{inv}"
    raw = meta_get(db, "trend_state", "{}")
    st = json.loads(raw)
    if st.get("key") != key:                    # config changed -> arm again
        st = {"key": key, "since": None, "broken": False}
    if inv is not None and bars4h and not st["broken"]:
        if st["since"] is None:
            st["since"] = bars4h[-1][0]         # the last closed candle counts too
        for b in bars4h:
            if b[0] >= st["since"] and (b[4] > inv if trend == "down" else b[4] < inv):
                st["broken"] = True
                send(cfg, f"KV bot: a 4h candle closed at {fmt(b[4])}, beyond the invalidation "
                          f"{fmt(inv)}. Trend is now unclear: no signals until the trend or "
                          f"invalidation_4h_close changes.")
                break
    new = json.dumps(st)
    if new != raw:
        meta_set(db, "trend_state", new)
    return "unclear" if st["broken"] else trend
