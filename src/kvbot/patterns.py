"""Chart patterns named by Claude, drawn and scored from the candles."""

import os
import tempfile

from .core import D1, fmt, local_time, log, ts_of
from .telegram import telegram_photo, tg_ready


# kind: (label, fixed direction, number of anchors)
PATTERNS = {
    "bull_flag": ("Bull flag", "bullish", 3), "bear_flag": ("Bear flag", "bearish", 3),
    "bull_pennant": ("Bull pennant", "bullish", 3), "bear_pennant": ("Bear pennant", "bearish", 3),
    "head_and_shoulders": ("Head and shoulders", "bearish", 5),
    "inverse_head_and_shoulders": ("Inverse head and shoulders", "bullish", 5),
    "cup_and_handle": ("Cup and handle", "bullish", 4),
    "inverse_cup_and_handle": ("Inverse cup and handle", "bearish", 4),
    "double_top": ("Double top", "bearish", 3), "double_bottom": ("Double bottom", "bullish", 3),
    "triangle": ("Triangle", None, 2), "rising_wedge": ("Rising wedge", "bearish", 2),
    "falling_wedge": ("Falling wedge", "bullish", 2), "other": ("Pattern", None, 0),
}
POINT = {"type": "object", "additionalProperties": False, "required": ["time_utc", "price"],
         "properties": {"time_utc": {"type": "string"}, "price": {"type": "number"}}}


def clean_points(items, limit):
    """[[ts, price], ...] in time order; malformed points are dropped."""
    out = []
    for q in items if isinstance(items, list) else []:
        try:
            out.append([int(ts_of(q["time_utc"])), float(q["price"])])
        except Exception:                                        # noqa: BLE001
            continue
    return sorted(out)[:limit]


def clean_patterns(items):
    """Chart patterns from Claude's answer, malformed ones dropped."""
    out = []
    for p in items if isinstance(items, list) else []:
        try:
            tgt, kind = p.get("target"), str(p.get("kind", "other"))
            kind = kind if kind in PATTERNS else "other"
            label, fixed, count = PATTERNS[kind]
            anchors = clean_points(p.get("anchors"), 8)
            if len(anchors) != count and kind != "other":       # wrong shape: plain zigzag
                kind, fixed, label = "other", None, str(p["name"])[:40]
            out.append({"kind": kind, "name": label if kind != "other" else str(p["name"])[:40],
                        "timeframe": str(p["timeframe"])[:3], "status": str(p["status"])[:10],
                        "direction": fixed or str(p["direction"])[:8], "level": float(p["level"]),
                        "target": None if tgt is None else float(tgt), "stop": None,
                        "note": str(p.get("note", ""))[:120], "anchors": anchors})
        except Exception:                                        # noqa: BLE001
            continue
    return out[:3]


def pattern_lines(patterns):
    """One readable block per pattern, always with its quality score."""
    out = []
    for p in patterns:
        ruled = p.get("kind", "other") != "other" and "score" in p
        side = "📈" if p["direction"] == "bullish" else "📉"
        state = {"confirmed": "🔔", "forming": "⏳", "failed": "🚫"}.get(p["status"], "")
        rows = [f"{side} {p['name']} · {p['direction']} · {state} {p['status']}",
                f"⭐ Quality: {p['score']}/100" if ruled else "⭐ Quality: not scored (free-form pattern)",
                "",
                f"🎯 Entry: {fmt(p['level'])}"]
        rows += [f"🛑 Stop: {fmt(p['stop'])}"] if p.get("stop") is not None else []
        rows += [f"💰 Target: {fmt(p['target'])}"] if p["target"] is not None else []
        if p.get("checks"):
            rows += [""] + [("✅ " if ok else "❌ ") + text for ok, text in p["checks"]]
        rows += ["", f"🕓 Read on {p['timeframe']}, drawn on 4h"]
        rows += [f"📝 {p['note']}"] if p["note"] else []
        rows += [f"🔀 Other readings: {', '.join(p['others'])}"] if p.get("others") else []
        out.append("\n".join(rows))
    return out


def fit_band(bars, a, b, parallel):
    """Upper and lower trendlines over candles a..b that hold every high and low."""
    xs = list(range(a, b + 1))
    mx = sum(xs) / len(xs)
    var = sum((x - mx) ** 2 for x in xs)

    def slope(col):
        my = sum(bars[x][col] for x in xs) / len(xs)
        return sum((x - mx) * (bars[x][col] - my) for x in xs) / var if var else 0.0

    kh, kl = slope(2), slope(3)
    if parallel:
        kh = kl = (kh + kl) / 2
    up = max(bars[x][2] - kh * (x - a) for x in xs)             # intercepts at candle a
    dn = min(bars[x][3] - kl * (x - a) for x in xs)
    return [(a, up), (b, up + kh * (b - a))], [(a, dn), (b, dn + kl * (b - a))]


def line_at(ln, x):
    (x0, y0), (x1, y1) = ln[0], ln[-1]
    return y0 + (y1 - y0) * (x - x0) / ((x1 - x0) or 1)


def swings(bars, a, b, thr):
    """Zigzag of highs and lows over candles a..b; a swing must travel at least thr."""
    pts, d, hi, lo = [], 0, (a, bars[a][2]), (a, bars[a][3])
    for x in range(a + 1, b + 1):
        h, l = bars[x][2], bars[x][3]
        if d >= 0 and h > hi[1]:
            hi = (x, h)
        if d <= 0 and l < lo[1]:
            lo = (x, l)
        if d >= 0 and hi[1] - l >= thr and hi[0] < x:
            pts.append(hi)
            d, lo = -1, (x, l)
        elif d <= 0 and h - lo[1] >= thr and lo[0] < x:
            pts.append(lo)
            d, hi = 1, (x, h)
    if d:
        pts.append(hi if d > 0 else lo)
    return pts


def build_pattern(pat, bars):
    """Drawing and trade levels of one pattern, from the candles; x = candle index."""
    n = len(bars)
    g = {"lines": [], "fill": None, "labels": [], "phases": [], "checks": [], "break_x": None,
         "level": pat.get("level"), "stop": pat.get("stop"), "target": pat.get("target"),
         "status": pat.get("status", "forming"), "x0": 0}
    kind = pat.get("kind", "other")
    anchors = pat.get("anchors") or pat.get("path") or []
    if n < 10 or not anchors:
        return g
    t0, step = bars[0][0], bars[1][0] - bars[0][0]
    xs = [min(max(round((t - t0) / step), 0), n - 1) for t, _ in anchors]
    d = 1 if pat.get("direction") == "bullish" else -1          # side of the expected break
    hi, lo = (lambda x: bars[x][2]), (lambda x: bars[x][3])
    vol = lambda a, b: sum(bars[x][5] for x in range(a, b + 1)) / (b - a + 1)   # noqa: E731

    day = round(D1 / step) if pat.get("timeframe") == "1d" else 0   # a 1d anchor spans 6 candles

    def snap(x, top):
        """Nearest real extreme around an anchor: (index, price)."""
        rng = range(max(0, x - (0 if day else 2)), min(n - 1, x + (day - 1 if day else 2)) + 1)
        i = max(rng, key=lambda k: hi(k) if top else -lo(k))
        return i, hi(i) if top else lo(i)

    def tag(text, pt, above):
        g["labels"].append((pt[0], pt[1], text, above))

    def phase(text, a, b):
        g["phases"].append([text, a, b, vol(a, b)])

    def check(ok, text):
        g["checks"].append((bool(ok), text))

    def fade(a, b, what):
        if b - a >= 5:
            check(vol((a + b) // 2 + 1, b) < vol(a, (a + b) // 2), f"volume fades through {what}")

    def finish(edge, end, stop, measure, tail=None, quiet=None):
        """Breakout scan after candle `end`, then entry, stop, target and the breakout leg."""
        g["status"], bx = "forming", None
        for x in range(end + 1, n):
            c = bars[x][4]
            if d * (c - line_at(edge, x)) > 0:
                g["status"], bx = "confirmed", x
                break
            if d * (c - stop) < 0:
                g["status"] = "failed"
                break
        at = bx if bx is not None else n - 1
        level = line_at(edge, at)
        g.update(level=level, stop=stop, target=level + d * measure, break_x=bx, x0=xs[0])
        if at > edge[-1][0]:
            g["lines"].append(("dash", [edge[-1], (at, level)]))
        if bx is None:
            return
        for x in range(bx + 1, n):                               # after the break: stopped or played out
            if d * (bars[x][4] - stop) < 0:
                g["status"] = "failed"
                break
            if d * ((hi(x) if d > 0 else lo(x)) - g["target"]) >= 0:
                g["status"] = "done"
                break
        if quiet:
            r = bars[bx][5] / (vol(*quiet) or 1)
            check(r >= 1.2, f"break candle volume {r:.1f}x the average before it")
        far = max(range(bx, n), key=lambda k: hi(k) if d > 0 else -lo(k))
        leg = [(bx, level), (far, hi(far) if d > 0 else lo(far))]
        g["lines"].append(("thick", ([tail] if tail else []) + leg))
        if not tail:                                             # reversal shapes are crowded there
            tag("Breakout" if d > 0 else "Breakdown", leg[0], d < 0)
        phase("Breakout", bx, min(n - 1, bx + 2))

    try:
        if kind == "other" or sorted(set(xs)) != xs:
            pts = [(x, hi(x) if abs(p - hi(x)) <= abs(p - lo(x)) else lo(x))
                   for x, (_, p) in zip(xs, anchors)]
            g["lines"].append(("thick", pts))
            g["x0"] = xs[0]
        elif kind.endswith(("flag", "pennant")):
            s, e = snap(xs[0], d < 0), snap(xs[1], d > 0)
            f = min(max(xs[2] + max(day - 1, 0), e[0] + 2), n - 1)
            if not s[0] < e[0] < f:
                raise ValueError("anchors out of order")
            near = s[1] + d * abs(s[1] - e[1]) * 0.15           # pole starts where the move does
            k = max(x for x in range(s[0], e[0]) if d * ((lo(x) if d > 0 else hi(x)) - near) <= 0)
            s = (k, lo(k) if d > 0 else hi(k))
            up, dn = fit_band(bars, e[0] + 1, f, kind.endswith("flag"))
            edge, other = (up, dn) if d > 0 else (dn, up)
            height = abs(s[1] - e[1])
            stop = min(lo(x) for x in range(e[0] + 1, f + 1)) if d > 0 else \
                max(hi(x) for x in range(e[0] + 1, f + 1))
            g["lines"] += [("thick", [s, e]), ("thick", up), ("thick", dn)]
            g["fill"] = [up[0], up[1], dn[1], dn[0]]
            zig = swings(bars, e[0], f, (line_at(up, e[0] + 1) - line_at(dn, e[0] + 1)) * 0.4)
            if len(zig) >= 2:
                g["lines"].append(("thin", [e] + [z for z in zig if z[0] > e[0]]))
            tag("Flagpole", ((s[0] + e[0]) / 2, (s[1] + e[1]) / 2), d > 0)    # on the empty side
            mid = (e[0] + 1 + f) / 2
            tag("Flag" if kind.endswith("flag") else "Pennant", (mid, line_at(other, mid)), d < 0)
            phase("Flagpole", s[0], e[0])
            phase("Consolidation", e[0] + 1, f)
            back = abs(stop - e[1]) / height * 100 if height else 0
            check(back <= 50, f"flag retraced {back:.0f}% of the pole (limit 50%)")
            ratio = vol(s[0], e[0]) / (vol(e[0] + 1, f) or 1)
            check(ratio >= 1.2, f"pole volume {ratio:.1f}x the flag's")
            fade(e[0] + 1, f, "the flag")
            finish(edge, f, stop, height, quiet=(e[0] + 1, f))
        elif kind.endswith("head_and_shoulders"):
            top = d < 0
            ls, nl, h, nr, rs = (snap(xs[0], top), snap(xs[1], not top), snap(xs[2], top),
                                 snap(xs[3], not top), snap(xs[4], top))
            if not ls[0] < nl[0] < h[0] < nr[0] < rs[0]:
                raise ValueError("anchors out of order")
            x_in = max(0, ls[0] - (nl[0] - ls[0]))
            neck = [(x_in, line_at([nl, nr], x_in)), nr]
            g["lines"] += [("thick", [neck[0], (rs[0], line_at(neck, rs[0]))]),
                           ("thick", [neck[0], ls, nl, h, nr, rs])]
            for text, pt in (("Left shoulder", ls), ("Head", h), ("Right shoulder", rs)):
                tag(text, pt, top)
            tag("Neckline", nl, not top)
            phase("Left shoulder", x_in, nl[0])
            phase("Head", nl[0] + 1, nr[0])
            phase("Right shoulder", nr[0] + 1, rs[0])
            lean = (nr[1] - nl[1]) * d                           # neckline must not lean with the break
            tall = abs(h[1] - line_at(neck, h[0]))
            check(lean <= 0, "neckline flat or leaning against the break")
            check(d * (h[1] - ls[1]) < 0 and d * (h[1] - rs[1]) < 0, "head beyond both shoulders")
            check(abs(ls[1] - rs[1]) <= tall * 0.3, "shoulders at similar prices")
            check(vol(nr[0], rs[0]) < vol(x_in, nl[0]), "less volume on the right shoulder than the left")
            finish([neck[0], (rs[0], line_at(neck, rs[0]))], rs[0], rs[1], tall, rs,
                   quiet=(nr[0], rs[0]))
            g["x0"] = x_in
        elif kind.endswith("cup_and_handle"):
            top = d > 0
            lr, cb, rr, hl = snap(xs[0], top), snap(xs[1], not top), snap(xs[2], top), snap(xs[3], not top)
            if not lr[0] < cb[0] < rr[0] < hl[0]:
                raise ValueError("anchors out of order")
            cup = [(x, cb[1] + ((lr if x < cb[0] else rr)[1] - cb[1])
                    * ((x - cb[0]) / ((lr if x < cb[0] else rr)[0] - cb[0])) ** 2)
                   for x in range(lr[0], rr[0] + 1)]
            rim = [lr, (hl[0], line_at([lr, rr], hl[0]))]
            g["lines"] += [("thick", cup), ("thick", [rr, hl]), ("thick", rim)]
            tag("Cup", cb, not top)
            tag("Handle", hl, not top)
            phase("Cup", lr[0], rr[0])
            phase("Handle", rr[0] + 1, hl[0])
            depth = abs(rr[1] - cb[1])
            back = abs(rr[1] - hl[1]) / depth * 100 if depth else 0
            check(back <= 50, f"handle retraced {back:.0f}% of the cup (limit 50%)")
            check(abs(lr[1] - rr[1]) <= depth * 0.25, "rims at similar prices")
            third = (rr[0] - lr[0]) // 3
            if third >= 2:
                check(vol(lr[0] + third, rr[0] - third) < vol(lr[0], lr[0] + third - 1),
                      "volume dries up at the cup bottom")
            check(vol(rr[0] + 1, hl[0]) < vol(lr[0], rr[0]), "less volume in the handle than the cup")
            finish(rim, hl[0], hl[1], depth, hl, quiet=(rr[0] + 1, hl[0]))
        elif kind.startswith("double"):
            top = d < 0
            a, m, b = snap(xs[0], top), snap(xs[1], not top), snap(xs[2], top)
            if not a[0] < m[0] < b[0]:
                raise ValueError("anchors out of order")
            x_in = max(0, a[0] - (m[0] - a[0]))
            ext = max(a[1], b[1]) if top else min(a[1], b[1])
            g["lines"] += [("thick", [(x_in, m[1]), a, m, b]), ("thick", [(x_in, m[1]), (b[0], m[1])])]
            tag("Top 1" if top else "Bottom 1", a, top)
            tag("Top 2" if top else "Bottom 2", b, top)
            tag("Neckline", m, not top)
            phase("First", x_in, m[0])
            phase("Second", m[0] + 1, b[0])
            check(abs(a[1] - b[1]) <= abs(ext - m[1]) * 0.25, "both extremes at similar prices")
            check(vol(m[0] + 1, b[0]) < vol(x_in, m[0]), "less volume on the second than the first")
            finish([(x_in, m[1]), (b[0], m[1])], b[0], ext, abs(ext - m[1]), b, quiet=(m[0] + 1, b[0]))
            g["x0"] = x_in
        else:                                                    # triangle and wedges
            a, f = xs[0], min(xs[1] + max(day - 1, 0), n - 1)
            if f - a < 4:
                raise ValueError("formation too short")
            up, dn = fit_band(bars, a, f, False)
            edge, other = (up, dn) if d > 0 else (dn, up)
            g["lines"] += [("thick", up), ("thick", dn)]
            g["fill"] = [up[0], up[1], dn[1], dn[0]]
            tag(PATTERNS[kind][0], ((a + f) / 2, line_at(other, (a + f) / 2)), d < 0)
            phase("Formation", a, f)
            check(up[1][1] - dn[1][1] < up[0][1] - dn[0][1], "the range narrows")
            fade(a, f, "the formation")
            finish(edge, f, other[1][1], up[0][1] - dn[0][1], quiet=(a, f))
    except (ValueError, ZeroDivisionError, IndexError) as e:     # keep the plain zigzag
        log.warning("pattern %s not drawn by rule: %s", kind, e)
        g["lines"] = [("thick", [(x, bars[x][4]) for x in sorted(set(xs))])]
        g["checks"] = [(False, "anchors fit the pattern rules")]
    base = sum(b[5] for b in bars) / n or 1
    for ph in g["phases"]:                                       # volume against the window
        r = ph[3] / base
        ph[3] = f"{'high' if r >= 1.2 else 'low' if r <= 0.8 else 'average'} volume ({r:.1f}x)"
    g["score"] = round(100 * sum(ok for ok, _ in g["checks"]) / len(g["checks"])) if g["checks"] else 0
    return g


def settle_patterns(patterns, b4, prev=()):
    """Score every reading on price and volume rules and keep the best; the old one wins ties."""
    seen = []
    held = [q for q in prev if q.get("kind", "other") != "other"]   # only what the rules can re-check
    for pat in held + list(patterns):
        if not pat.get("anchors") or len(b4) < 10 or pat["anchors"][0][0] < b4[0][0]:
            continue                                             # cannot be drawn on 4h
        pat["score"] = 0
        if pat.get("kind", "other") != "other":
            g = build_pattern(pat, b4)
            if g["stop"] is None or g["status"] in ("failed", "done"):
                continue                                         # stopped out, or target reached
            pat.update(status=g["status"], level=g["level"], stop=g["stop"], target=g["target"],
                       score=g["score"], checks=g["checks"])
        seen.append(pat)
    seen.sort(key=lambda q: -q["score"])                         # stable: the previous reading first
    if seen:
        seen[0]["others"] = list(dict.fromkeys(f"{q['name']} {q['score']}/100" for q in seen[1:]
                                               if q["name"] != seen[0]["name"]))[:2]
    patterns[:] = seen[:1]
    return patterns


def pattern_chart(cfg, pat, b4, b1, path):
    """Draw one pattern on the candles of its own timeframe."""
    from . import render as kvchart                                               # needs matplotlib
    bars = b4                                                    # always the 4h candles
    step = bars[1][0] - bars[0][0]
    g = build_pattern(pat, bars)
    return kvchart.render_pattern(dict(
        g, bars=bars, bullish=pat.get("direction") == "bullish",
        title=f"{cfg['symbol']} 4h · {pat['name']}",
        subtitle=f"{g['status']} · {pat.get('direction', '')} · quality {g.get('score', 0)}/100 · "
                 + ("read on 1d · " if pat.get("timeframe") == "1d" else "") + local_time(bars[-1][0] + step),
        note=pat.get("note", ""),
        footer="Pattern named by Claude; lines, entry, stop and target computed from the candles. "
               "Times in UTC+7. Not investment advice."), path)


def send_pattern_charts(cfg, patterns, b4, b1):
    """One picture per pattern; failures only cost the picture."""
    if not (cfg["chart"] and tg_ready(cfg)):
        return
    for pat in patterns:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                telegram_photo(cfg, pattern_chart(cfg, pat, b4, b1, os.path.join(tmp, "p.png")),
                               "\n".join(pattern_lines([pat])[0].split("\n")[:2]))   # name and score
        except ImportError:
            log.warning("matplotlib is not installed: pattern chart skipped")
        except Exception as e:                                   # noqa: BLE001
            log.error("pattern chart failed: %s: %s", type(e).__name__, e)


def pattern_block(cfg, side):
    """Name of the confirmed, well-scored chart pattern that points against this side."""
    pat = cfg.get("pattern")
    if not (pat and cfg["pattern_filter"] and pat.get("status") == "confirmed"
            and pat.get("kind", "other") != "other" and pat.get("score", 0) >= cfg["pattern_min_score"]):
        return None
    against = "bearish" if side == "long" else "bullish"
    return pat["name"] if pat.get("direction") == against else None
