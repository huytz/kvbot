"""On-demand Elliott wave count of one symbol: Claude labels zigzag pivots, the rules are checked here."""

import os
import tempfile
import time
from datetime import datetime, timezone

from .claude import ask_claude
from .core import STEP, log, places, say, word
from .market import fetch_klines
from .trend import zigzag

FRAMES = {"1d": (300, "%Y-%m-%d"), "1w": (260, "%Y-%m-%d")}    # candles asked, date format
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
    "- In the texts name waves by their label and price, never by pivot number (#12).\n"
    "- confidence 0..1, honest: wave counts are subjective. Texts in {lang}, under 140 "
    "characters each.")

STEPS = {"type": "array", "maxItems": MAX_STEPS, "items": {
    "type": "object", "additionalProperties": False, "required": ["label", "price", "bars"],
    "properties": {"label": {"type": "string"}, "price": {"type": "number"}, "bars": {"type": "integer"}}}}

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["waves", "structure", "current_wave", "direction", "next", "invalidation",
                 "target", "alternate", "confidence", "projection", "alt_projection"],
    "properties": {
        "waves": {"type": "array", "minItems": 2, "maxItems": 12, "items": {
            "type": "object", "additionalProperties": False, "required": ["pivot", "label"],
            "properties": {"pivot": {"type": "integer"}, "label": {"type": "string", "enum": LABELS}}}},
        "structure": {"type": "string"}, "current_wave": {"type": "string"},
        "direction": {"type": "string", "enum": ["up", "down", "sideways"]},
        "next": {"type": "string"}, "invalidation": {"type": ["number", "null"]},
        "target": {"type": ["number", "null"]}, "alternate": {"type": "string"},
        "confidence": {"type": "number"}, "projection": STEPS, "alt_projection": STEPS,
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
    f = FRAMES[tf][1]
    day = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime(f)   # noqa: E731
    rows = "\n".join(f"{day(b[0])},{b[1]:.6g},{b[2]:.6g},{b[3]:.6g},{b[4]:.6g}" for b in bars[-220:])
    pts = "\n".join(f"#{i} {day(t)} {k} {p:.6g}" for i, (t, k, p) in enumerate(piv))
    return (f"Symbol: {sym}. Timeframe: {tf}. Last close: {bars[-1][4]:.6g}.\n\n"
            f"Zigzag pivots (number, date, H=high L=low, price); the last one is still open:\n{pts}\n\n"
            f"{tf} candles (date,open,high,low,close):\n{rows}\n")


def future(steps, last):
    """Projected turns that are drawable: rising candle counts, prices within 5x of the last one."""
    out, bars = [], 0
    for p in (steps if isinstance(steps, list) else [])[:MAX_STEPS]:
        price, b = p.get("price"), p.get("bars")
        if not (isinstance(price, (int, float)) and isinstance(b, int)) or isinstance(price, bool):
            break
        if not (last / 5 < price < last * 5 and bars < b <= AHEAD):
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
    out = {k: str(ans.get(k, "")).strip()[:160] for k in ("structure", "current_wave", "next", "alternate")}
    out["direction"] = ans.get("direction") if ans.get("direction") in ("up", "down", "sideways") else "sideways"
    for k in ("invalidation", "target"):
        v = ans.get(k)
        out[k] = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None
    c = ans.get("confidence")
    out["confidence"] = min(1.0, max(0.0, float(c))) if isinstance(c, (int, float)) else 0.0
    out["waves"] = waves
    out["projection"] = future(ans.get("projection"), piv[-1][2])
    out["alt_projection"] = future(ans.get("alt_projection"), piv[-1][2])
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
        view["alternate"] and f"🔀 {say('Alternate', 'Kịch bản khác')}: {view['alternate']}",
        (f"⚠️ {say('Rule check: BROKEN, ', 'Kiểm luật: VI PHẠM, ')}" + "; ".join(bad) if bad else
         f"✅ {say('Rule check: impulse rules hold', 'Kiểm luật: đúng luật sóng đẩy')}") + "\n"
        + say("ℹ️ A wave count is an opinion, not a signal", "ℹ️ Đếm sóng là nhận định, không phải tín hiệu")]))


def wave_chart(cfg, sym, tf, path, now=None):
    """Count the waves of `sym` on `tf` and draw them; returns the caption."""
    from .render import render_waves                              # matplotlib only when asked
    bars = fetch_klines(sym, tf, FRAMES[tf][0], int(now or time.time()), cfg["pullback_market"])
    piv, pct = pivots_for(bars)
    if len(piv) < MIN_PIVOTS:
        raise ValueError(say(f"only {len(piv)} swings on {tf}: too little history to count",
                             f"chỉ có {len(piv)} nhịp trên khung {tf}: quá ít dữ liệu để đếm"))
    view = clean(ask_claude(cfg, prompt(sym, tf, bars, piv),
                            SYSTEM.replace("{lang}", say("English", "Vietnamese")).replace("{ahead}", str(AHEAD)),
                            SCHEMA), piv)
    first = next(i for i, b in enumerate(bars) if b[0] >= view["waves"][0]["ts"])
    shown = bars[max(0, min(first - 12, len(bars) - 150)):]       # the count with its background
    at = {b[0]: i for i, b in enumerate(shown)}
    render_waves({
        "bars": shown, "step": STEP[tf], "digits": places(bars[-1][4]),
        "waves": [dict(w, x=at[w["ts"]]) for w in view["waves"] if w["ts"] in at],
        "invalidation": view["invalidation"], "target": view["target"], "up": view["direction"] != "down",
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
