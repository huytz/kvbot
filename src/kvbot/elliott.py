"""On-demand Elliott wave count of one symbol: Claude labels zigzag pivots, the rules are checked here."""

import os
import tempfile
import time
from datetime import datetime, timezone

from .claude import ask_claude
from .core import STEP, log, places, say, word
from .market import fetch_klines
from .patterns import line_at
from .trend import zigzag

CANDLES = 999                                                  # asked from Binance, one call
FRAMES = {"1d": (500, False), "1w": (CANDLES, True)}            # candles Claude reads, whole history drawn
SWING_PCTS = (6, 9, 13, 18, 25, 35, 50)                         # zigzag sizes tried, small first
MAX_PIVOTS, MIN_PIVOTS = 22, 5
LABELS = ["0", "1", "2", "3", "4", "5", "A", "B", "C", "W", "X", "Y"]
AHEAD, MAX_STEPS = 90, 6                                       # candles and turns drawn ahead

SYSTEM = (
    "You are an Elliott Wave analyst. You get closed candles of one crypto symbol (UTC, oldest "
    "first) and numbered zigzag pivots computed from them. Label the pivots that form the most "
    "relevant recent structure and answer with the structured output only.\n"
    "- Use only pivot numbers from the list; numbers must increase. Start the structure with "
    "label 0 (its origin). Impulse: 0 1 2 3 4 5. Correction: A B C or W X Y. A finished impulse "
    "may be followed by A B C. At most 12 labels; skip pivots that are sub-waves. When your "
    "text leans on the finished structure just before, label that one too and begin the "
    "current structure with a new 0.\n"
    "- Hard rules of an impulse: wave 2 never passes the start of wave 1, wave 3 is never the "
    "shortest of 1, 3 and 5, wave 4 never enters the price range of wave 1. Do not label an "
    "impulse that breaks them: call the move corrective or pick another count.\n"
    "- current_wave: the wave in progress after the last labelled pivot, e.g. 'wave 4 of an "
    "impulse up' or 'wave C of a zigzag down'. direction: where that wave is heading.\n"
    "- invalidation: the price that proves this count wrong (null if none). target: a "
    "reasonable objective of the current wave from Fibonacci relations (null if unclear).\n"
    "- next: what to expect after the current wave. alternate: the best other count.\n"
    "- projection: the path you expect from the last close under this count, as 2 to 6 future "
    "turning points in order. Each has label (the wave that ends there, like 4, 5, A, B, C), "
    "price (from Fibonacci relations of the labelled waves) and bars (candles after the last "
    "candle, rising, in proportion to the earlier waves, at most {ahead}). alt_projection: the "
    "same for the alternate count; it must differ visibly from the main path.\n"
    "- spot_low, spot_high: think as a long-term spot holder (no leverage, holding months to "
    "years): the best price zone to accumulate under this count, from where the correction "
    "should end, Fibonacci retracements and earlier demand. Both null when spot should not be "
    "bought at any nearby price. spot_note: why this zone and how to scale in.\n"
    "- In the texts name waves by their label and price, never by pivot number (#12).\n"
    "- confidence 0..1, honest: wave counts are subjective. Texts in {lang}, under 140 "
    "characters each.")

STEPS = {"type": "array", "maxItems": MAX_STEPS, "items": {
    "type": "object", "additionalProperties": False, "required": ["label", "price", "bars"],
    "properties": {"label": {"type": "string"}, "price": {"type": "number"}, "bars": {"type": "integer"}}}}

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["waves", "structure", "current_wave", "direction", "next", "invalidation",
                 "target", "alternate", "confidence", "projection", "alt_projection",
                 "spot_low", "spot_high", "spot_note"],
    "properties": {
        "waves": {"type": "array", "minItems": 2, "maxItems": 12, "items": {
            "type": "object", "additionalProperties": False, "required": ["pivot", "label"],
            "properties": {"pivot": {"type": "integer"}, "label": {"type": "string", "enum": LABELS}}}},
        "structure": {"type": "string"}, "current_wave": {"type": "string"},
        "direction": {"type": "string", "enum": ["up", "down", "sideways"]},
        "next": {"type": "string"}, "invalidation": {"type": ["number", "null"]},
        "target": {"type": ["number", "null"]}, "alternate": {"type": "string"},
        "confidence": {"type": "number"}, "projection": STEPS, "alt_projection": STEPS,
        "spot_low": {"type": ["number", "null"]}, "spot_high": {"type": ["number", "null"]},
        "spot_note": {"type": "string"},
    },
}


def pivots_for(bars):
    """Zigzag pivots at the smallest swing size that leaves a countable number of them."""
    piv = []
    for pct in SWING_PCTS:
        piv = zigzag(bars, pct)
        if len(piv) <= MAX_PIVOTS:
            break
    return piv[-MAX_PIVOTS:], pct


def prompt(sym, tf, bars, piv):
    day = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d")   # noqa: E731
    rows = "\n".join(f"{day(b[0])},{b[1]:.6g},{b[2]:.6g},{b[3]:.6g},{b[4]:.6g}" for b in bars[-FRAMES[tf][0]:])
    pts = "\n".join(f"#{i} {day(t)} {k} {p:.6g}" for i, (t, k, p) in enumerate(piv))
    return (f"Symbol: {sym}. Timeframe: {tf}. Last close: {bars[-1][4]:.6g}.\n\n"
            f"Zigzag pivots (number, date, H=high L=low, price); the last one is still open:\n{pts}\n\n"
            f"{tf} candles (date,open,high,low,close):\n{rows}\n")


def future(steps):
    """Projected turns that are drawable: rising candle counts, prices above zero."""
    out, bars = [], 0
    for p in (steps if isinstance(steps, list) else [])[:MAX_STEPS]:
        price, b = p.get("price"), p.get("bars")
        if not (isinstance(price, (int, float)) and isinstance(b, int)) or isinstance(price, bool):
            break
        if not (price > 0 and bars < b <= AHEAD):
            break
        out.append({"label": str(p.get("label", "")).strip()[:4], "price": float(price), "bars": b})
        bars = b
    return out


def clean(ans, piv):
    """Keep labels that point at real pivots in rising order; texts trimmed."""
    waves, last = [], -1
    for w in ans.get("waves") or []:
        i = w.get("pivot")
        if isinstance(i, int) and last < i < len(piv) and w.get("label") in LABELS:
            waves.append({"pivot": i, "label": w["label"], "ts": piv[i][0], "kind": piv[i][1],
                          "price": piv[i][2]})
            last = i
    if len(waves) < 2:
        raise ValueError("no usable wave labels")
    out = {k: str(ans.get(k, "")).strip()[:160] for k in ("structure", "current_wave", "next", "alternate",
                                                           "spot_note")}
    out["direction"] = ans.get("direction") if ans.get("direction") in ("up", "down", "sideways") else "sideways"
    for k in ("invalidation", "target"):
        v = ans.get(k)
        out[k] = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None
    c = ans.get("confidence")
    out["confidence"] = min(1.0, max(0.0, float(c))) if isinstance(c, (int, float)) else 0.0
    out["waves"] = waves
    last, zone = piv[-1][2], [ans.get("spot_low"), ans.get("spot_high")]
    ok = all(isinstance(v, (int, float)) and not isinstance(v, bool) and last / 5 < v < last * 5 for v in zone)
    out["spot"] = (float(min(zone)), float(max(zone))) if ok else None
    out["projection"] = future(ans.get("projection"))
    out["alt_projection"] = future(ans.get("alt_projection"))
    return out


def rule_breaks(waves):
    """Hard impulse rules broken by the last 0-1-2-3-4-5 run in the labels (empty = fine)."""
    start = max((i for i, w in enumerate(waves) if w["label"] == "0"), default=None)
    if start is None:
        return []
    p = {}
    for w in waves[start:]:
        if w["label"] not in "012345" or int(w["label"]) != len(p):
            break
        p[len(p)] = w["price"]
    if len(p) < 3:
        return []
    s = 1 if p[1] > p[0] else -1                                  # +1: impulse up
    out = []
    if (p[2] - p[0]) * s <= 0:
        out.append("wave 2 passes the start of wave 1")
    if 3 in p and (p[3] - p[1]) * s <= 0:
        out.append("wave 3 does not pass the end of wave 1")
    if 4 in p and (p[4] - p[1]) * s <= 0:
        out.append("wave 4 enters the range of wave 1")
    if 5 in p and abs(p[3] - p[2]) < min(abs(p[1] - p[0]), abs(p[5] - p[4])):
        out.append("wave 3 is the shortest")
    return out


BREAKS_VI = {"wave 2 passes the start of wave 1": "sóng 2 vượt qua gốc sóng 1",
             "wave 3 does not pass the end of wave 1": "sóng 3 không vượt đỉnh sóng 1",
             "wave 4 enters the range of wave 1": "sóng 4 chồng lên vùng giá sóng 1",
             "wave 3 is the shortest": "sóng 3 ngắn nhất"}


def double_bottom(bars, a, m, b):
    """Drawing of a double bottom: falling line, W, resistance, support, breakout and its volume."""
    n, tall, floor = len(bars), m[2] - min(a[2], b[2]), min(a[2], b[2])
    out = next((i for i in range(b[0] + 1, n) if bars[i][4] > m[2]), None)
    end = (out, bars[out][4]) if out else (n - 1, bars[-1][4])
    pre = max(range(max(0, 2 * a[0] - b[0]), a[0]), key=lambda i: bars[i][2])   # high before the fall
    fall = [(pre, bars[pre][2]), (m[0], m[2])]
    stop = min(n - 1, m[0] + (b[0] - a[0]))
    base = sum(x[5] for x in bars[a[0]:b[0] + 1]) / (b[0] - a[0] + 1)
    return {"kind": "double_bottom", "level": m[2], "target": m[2] + tall, "prices": (a[2], b[2]),
            "done": out is not None, "x0": pre,
            "volume": bars[out][5] / base if out and base else None,
            "lines": [("solid", [(a[0], a[2]), (m[0], m[2]), (b[0], b[2]), end]),
                      ("trend", [fall[0], (stop, line_at(fall, stop))]),
                      ("resist", [(a[0], m[2]), (n - 1, m[2])]), ("support", [(a[0], floor), (n - 1, floor)])],
            "labels": [(a[0], a[2], "1", False), (b[0], b[2], "2", False),
                       ((pre + m[0]) // 2, (bars[pre][2] + m[2]) / 2, "trend", True),
                       (n - 1, m[2], "neck", True), (n - 1, floor, "support", False)]
            + ([(out, bars[out][4], "break", True)] if out else [])}


def find_patterns(bars):
    """Live double bottom and cup and handle by fixed rules, largest swings first; x = candle index."""
    n, at, found = len(bars), {b[0]: i for i, b in enumerate(bars)}, {}
    high = lambda a, b: max((x[2] for x in bars[a:b]), default=0)            # noqa: E731
    low = lambda a, b: min((x[3] for x in bars[a:b]), default=float("inf"))  # noqa: E731
    held = lambda i, p: min(x[4] for x in bars[max(0, i - 2):i + 3]) <= p * 1.1   # closes, not a wick
    for pct in reversed(SWING_PCTS):
        piv = [(at[t], k, p) for t, k, p in zigzag(bars, pct)]
        lows = [q for q in piv if q[1] == "L"]
        for a, b in ((a, b) for k, b in reversed(list(enumerate(lows))) for a in reversed(lows[:k])):
            if "double_bottom" in found or b[0] < n - n // 3 or b[0] - a[0] < 10:
                continue
            top = max(range(a[0] + 1, b[0]), key=lambda x: bars[x][2])
            m, floor = (top, "H", bars[top][2]), min(a[2], b[2])
            tall = m[2] - floor
            gap = max(3, (b[0] - a[0]) // 5)                        # the peak sits between the lows
            if (tall >= floor * 0.1 and abs(a[2] - b[2]) <= min(tall * 0.2, floor * 0.04)
                    and a[0] + gap <= top <= b[0] - gap and held(a[0], a[2]) and held(b[0], b[2])
                    and low(a[0] + 1, b[0]) >= floor                        # no lower low between
                    and high(max(0, 2 * a[0] - b[0]), a[0]) > m[2]          # a fall came before
                    and low(b[0] + 1, n) >= floor * 0.97 and high(b[0] + 1, n) < m[2] + tall):
                found["double_bottom"] = double_bottom(bars, a, m, b)
        for j in range(len(piv) - 4, -1, -1):
            lr, cb, rr, hl = piv[j:j + 4]
            rim, deep, wide = min(lr[2], rr[2]), min(lr[2], rr[2]) - cb[2], rr[0] - lr[0]
            if ("cup_and_handle" not in found and [q[1] for q in (lr, cb, rr, hl)] == ["H", "L", "H", "L"]
                    and hl[0] >= n - n // 3 and wide >= 20 and 2 <= hl[0] - rr[0] <= wide // 2
                    and abs(lr[2] - rr[2]) <= deep * 0.25 and rr[2] - hl[2] <= deep * 0.5
                    and held(cb[0], cb[2]) and lr[0] + wide // 5 <= cb[0] <= rr[0] - wide // 5
                    and low(max(0, lr[0] - wide), lr[0]) < lr[2] - deep * 0.5   # a rise came before
                    and low(hl[0] + 1, n) >= hl[2] and high(hl[0] + 1, n) < rr[2] + deep):
                side = lambda x: lr if x < cb[0] else rr               # noqa: E731
                cup = [(x, cb[2] + (side(x)[2] - cb[2]) * ((x - cb[0]) / (side(x)[0] - cb[0])) ** 2)
                       for x in range(lr[0], rr[0] + 1)]
                found["cup_and_handle"] = {
                    "kind": "cup_and_handle", "level": rr[2], "target": rr[2] + deep, "prices": (rim, cb[2]),
                    "done": any(x[4] > rr[2] for x in bars[hl[0] + 1:]), "x0": lr[0],
                    "lines": [("solid", cup + [(hl[0], hl[2])]), ("dash", [(lr[0], rr[2]), (n - 1, rr[2])])],
                    "labels": [(cb[0], cb[2], "cup", False), (hl[0], hl[2], "handle", False),
                               ((lr[0] + rr[0]) // 2, rr[2], "rim", True)]}
    return list(found.values())


def pattern_line(pat, num):
    """One caption line for a pattern that passed the rules."""
    state = say("broken out", "đã phá vỡ") if pat["done"] else say("forming", "đang hình thành")
    a, b = pat["prices"]
    if pat["kind"] == "double_bottom":
        head = (f"🔂 {say('Double bottom', 'Hai đáy')} ({state}): {say('lows', 'đáy')} {num(a)} / {num(b)} · "
                f"{say('resistance', 'kháng cự')} {num(pat['level'])}")
    else:
        head = (f"☕ {say('Cup and handle', 'Cốc tay cầm')} ({state}): {say('rim', 'vành')} {num(a)} · "
                f"{say('cup low', 'đáy cốc')} {num(b)} · {say('breakout above', 'phá vỡ trên')} {num(pat['level'])}")
    vol = pat.get("volume") and say(f" · breakout volume {pat['volume']:.1f}x the pattern average",
                                    f" · khối lượng phá vỡ gấp {pat['volume']:.1f} lần trung bình mẫu")
    return f"{head} · {say('target', 'mục tiêu')} {num(pat['target'])}{vol or ''}"


def spot_line(view, num):
    """The long-term spot buy zone, or that there is none."""
    head = say("💰 Spot (long-term hold)", "💰 Spot (giữ dài hạn)")
    if not view.get("spot"):
        return view.get("spot_note") and f"{head}: {say('no buy zone now', 'chưa có vùng mua')}. {view['spot_note']}"
    lo, hi = view["spot"]
    zone = num(lo) if lo == hi else f"{num(lo)} – {num(hi)}"
    return "\n".join(filter(None, [f"{head}: {say('buy zone', 'vùng mua')} {zone}", view.get("spot_note")]))


def caption(sym, tf, view):
    d = places(view["waves"][-1]["price"])
    num = lambda x: f"{x:,.{d}f}"                                 # noqa: E731
    edge = {"up": say("below", "nếu xuống dưới"), "down": say("above", "nếu lên trên")}.get(
        view["direction"], say("at", "tại"))
    arrow = {"up": "📈", "down": "📉"}.get(view["direction"], "↔️")
    bad = [BREAKS_VI[b] if say("", "vi") else b for b in rule_breaks(view["waves"])]
    return "\n\n".join(filter(None, [
        f"🌊 {say('Elliott count', 'Đếm sóng Elliott')} · {sym[:-4]} {tf} · "
        f"{say('confidence', 'độ tin cậy')} {view['confidence']:.0%}",
        f"📍 {say('Now', 'Hiện tại')}: {view['current_wave']} ({word(view['direction'])} {arrow})",
        view["structure"] and f"🧱 {say('Structure', 'Cấu trúc')}: {view['structure']}",
        view["next"] and f"➡️ {say('Next', 'Tiếp theo')}: {view['next']}",
        "\n".join(filter(None, [
            view["invalidation"] and f"❌ {say('Invalid', 'Sai')} {edge} {num(view['invalidation'])}",
            view["target"] and f"🎯 {say('Target', 'Mục tiêu')} {num(view['target'])}"])),
        spot_line(view, num),
        "\n".join(pattern_line(p, num) for p in view.get("patterns") or []),
        view["alternate"] and f"🔀 {say('Alternate', 'Kịch bản khác')}: {view['alternate']}",
        (f"⚠️ {say('Rule check: BROKEN, ', 'Kiểm luật: VI PHẠM, ')}" + "; ".join(bad) if bad else
         f"✅ {say('Rule check: impulse rules hold', 'Kiểm luật: đúng luật sóng đẩy')}") + "\n"
        + say("ℹ️ A wave count is an opinion, not a signal", "ℹ️ Đếm sóng là nhận định, không phải tín hiệu")]))


def history(cfg, sym, tf, now):
    """Candles to count; spot is read first, its history is longer than the perp's."""
    if cfg["pullback_market"] != "spot":
        try:
            return fetch_klines(sym, tf, CANDLES, now, "spot")
        except RuntimeError:
            pass                                                  # no spot pair: the perp has it
    return fetch_klines(sym, tf, CANDLES, now, cfg["pullback_market"])


def wave_chart(cfg, sym, tf, path, now=None):
    """Count the waves of `sym` on `tf` and draw them; returns the caption."""
    from .render import render_waves                              # matplotlib only when asked
    bars = history(cfg, sym, tf, int(now or time.time()))
    piv, pct = pivots_for(bars)
    if len(piv) < MIN_PIVOTS:
        raise ValueError(say(f"only {len(piv)} swings on {tf}: too little history to count",
                             f"chỉ có {len(piv)} nhịp trên khung {tf}: quá ít dữ liệu để đếm"))
    view = clean(ask_claude(cfg, prompt(sym, tf, bars, piv),
                            SYSTEM.replace("{lang}", say("English", "Vietnamese")).replace("{ahead}", str(AHEAD)),
                            SCHEMA), piv)
    first = next(i for i, b in enumerate(bars) if b[0] >= view["waves"][0]["ts"])
    view["patterns"] = find_patterns(bars)
    whole = FRAMES[tf][1]
    cut = 0 if whole else max(0, min([first - 12, len(bars) - 150] + [p["x0"] - 8 for p in view["patterns"]]))
    shown = bars[cut:]                                            # the count with its background
    names = {"cup": say("Cup", "Cốc"), "handle": say("Handle", "Tay cầm"), "1": say("Bottom 1", "Đáy 1"),
             "2": say("Bottom 2", "Đáy 2"), "neck": say("Resistance", "Kháng cự"), "rim": say("Rim", "Vành cốc"),
             "support": say("Support", "Hỗ trợ"),
             "trend": say("Downtrend", "Xu hướng giảm"), "break": say("Breakout", "Điểm phá vỡ")}
    at = {b[0]: i for i, b in enumerate(shown)}
    render_waves({
        "bars": shown, "step": STEP[tf], "digits": places(bars[-1][4]), "log": whole,
        "waves": [dict(w, x=at[w["ts"]]) for w in view["waves"] if w["ts"] in at],
        "invalidation": view["invalidation"], "target": view["target"], "up": view["direction"] != "down",
        "patterns": [{"lines": [(st, [(x - cut, y) for x, y in pts]) for st, pts in p["lines"]],
                      "labels": [(x - cut, y, names[t], up) for x, y, t, up in p["labels"]]}
                     for p in view["patterns"]],
        "zone": view["spot"] and (*view["spot"], say("Spot buy zone", "Vùng mua spot")),
        "paths": [p for p in ((say("Main path", "Kịch bản chính"), view["projection"], False),
                              (say("Alternate", "Kịch bản phụ"), view["alt_projection"], True)) if p[1]],
        "title": f"{sym} · {tf} · {say('Elliott wave count', 'Đếm sóng Elliott')}",
        "mark": f"{sym}, {tf.upper()}", "names": (say("Invalidation", "Phủ định"), say("Target", "Mục tiêu")),
        "subtitle": f"{say('Now', 'Hiện tại')}: {view['current_wave']} · "
                    f"{say('confidence', 'độ tin cậy')} {view['confidence']:.0%}",
        "footer": say(f"Pivots: zigzag {pct}% · labels by Claude ({cfg['claude_model']}) · "
                      "the path ahead is a sketch, not a signal",
                      f"Đỉnh đáy: zigzag {pct}% · nhãn sóng do Claude ({cfg['claude_model']}) gắn · "
                      "đường dự phóng chỉ là phác hoạ, không phải tín hiệu"),
    }, path)
    return caption(sym, tf, view)


def send_wave_chart(cfg, sym, tf, photo, text):
    """Worker for /check: one chart, or one line saying why there is none."""
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        cap = wave_chart(cfg, sym, tf, path)
        sent = photo(cfg, path, cap)
        log.info("ELLIOTT %s %s: %s", sym, tf, "picture sent" if sent else "picture failed, text sent")
        if not sent:
            text(cfg, cap)
    except Exception as e:                                        # noqa: BLE001
        log.error("elliott %s %s failed: %s", sym, tf, e)
        text(cfg, f"{say('No Elliott chart for', 'Không vẽ được sóng Elliott cho')} {sym[:-4]} {tf}: {str(e)[:120]}")
    finally:
        if os.path.exists(path):
            os.unlink(path)
