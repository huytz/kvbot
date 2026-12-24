"""Data for the 15m chart image and sending it."""

import os
import tempfile

from .core import fmt, H4, local_time, log, M15, OPEN, places, say
from .market import Series
from .telegram import CAPTION_MAX, push, telegram_photo, tg_ready
from .news import QUIET_BEFORE, big_events
from .strategies.keyvolume import zones


TREND_TEXT = {"down": "4h down", "up": "4h up", "unclear": "4h unclear"}
STATUS_TEXT = {"pending": "pending", "active": "active"}
NEWS_AHEAD = 12 * 3600                                  # news this far ahead is drawn


def chart_data(cfg, db, bars, trend):
    """Everything the chart shows, computed with the same rules as the signals."""
    win = bars[-cfg["window"]:]
    s = Series(win)
    off = max(0, s.n - int(cfg["chart_bars"]))          # first visible candle
    last = s.c[-1]
    kv = {i - off: s.r[i] for i in range(off, s.n) if s.r[i] and s.r[i] >= cfg["kv_ratio"]}
    zs = []
    for lo, hi, i, kind in zones(s, cfg):
        if kind != "origin" or i - off not in kv:
            continue
        after = s.c[i + 1:]
        used = any(c > hi for c in after) if s.c[i] < s.o[i] else any(c < lo for c in after)
        zs.append({"lo": lo, "hi": hi, "x": i - off, "used": used})   # used = closed through
    zs = sorted(zs, key=lambda z: abs((z["lo"] + z["hi"]) / 2 - last))[:5]
    rec = db.execute("SELECT * FROM signals WHERE status IN (?,?) "
                     "ORDER BY signal_ts DESC LIMIT 1", OPEN).fetchone()
    now = win[-1][0] + M15
    d = {"bars": win[off:], "kv": kv, "zones": zs, "status": "STAND ASIDE",
         "title": f"{cfg['symbol']} M15 · Key Volume",
         "footer": f"Number on a bar = volume vs the 20-candle average (≥ {fmt(cfg['kv_ratio'], 1)}x "
                   f"is Key Volume). Times in UTC+7. Not investment advice."}
    if rec:
        d["status"] = f"{rec['side'].upper()} {STATUS_TEXT[rec['status']]}"
        d.update(entry=rec["entry"], sl=rec["sl"], tp=rec["tp"], side=rec["side"])
        at = [k for k in range(s.n) if s.t[k] + M15 == rec["signal_ts"]]
        d["sfp_x"] = at[0] - off if at else None
    d["subtitle"] = f"{d['status']} · {TREND_TEXT.get(trend, trend)} · {local_time(now)}"
    nxt, t0, d["news"] = [], win[off][0], []
    for t, end, name, _ in big_events(cfg["events"]):
        start = t - QUIET_BEFORE
        if now <= t <= now + 2 * 86400:
            nxt.append((t, name))
        if end > t0 and start <= now + NEWS_AHEAD:               # quiet window on the chart
            d["news"].append({"x0": (start - t0) / M15, "x": (t - t0) / M15,
                              "x1": (end - t0) / M15, "label": f"{name} {local_time(t, '%H:%M')}"})
    if nxt:
        t, name = min(nxt)
        d["note"] = f"Waiting for {name} {local_time(t)}"
    return d


def draw_chart(cfg, db, bars, trend, path):
    from . import render as kvchart                                               # needs matplotlib
    return kvchart.render(chart_data(cfg, db, bars, trend), path)


def send_chart(cfg, db, bars, trend, caption):
    """Send the chart to Telegram; a missing matplotlib only costs the picture."""
    if not (cfg["chart"] and tg_ready(cfg)):
        return False
    try:
        with tempfile.TemporaryDirectory() as tmp:
            return telegram_photo(cfg, draw_chart(cfg, db, bars, trend, os.path.join(tmp, "kv.png")),
                                  caption)
    except ImportError:
        log.warning("matplotlib is not installed: chart skipped (pip install -r requirements.txt)")
    except Exception as e:                                       # noqa: BLE001
        log.error("chart failed: %s: %s", type(e).__name__, e)
    return False


GUIDE_R, POSITION_BARS = 2.0, 150                       # reward box when there is no target


def position_data(pos, bars):
    """What the long/short picture of a 4h pullback signal shows; `bars` end at its last candle.

    At the entry the box sits right of the candles; later (stop moved, closed) it starts at the
    entry candle and shows the stop as it is now."""
    from .strategies.pullback import indicators, pb_name
    E, R, _ = indicators(bars)
    k = max(0, len(bars) - POSITION_BARS)
    sign = 1 if pos["side"] == "long" else -1
    risk = abs(pos["entry"] - pos.get("sl0", pos["sl"]))
    d = places(pos["entry"])
    t0 = pos.get("entry_ts", bars[-1][0])
    at = next((i for i, b in enumerate(bars[k:]) if b[0] >= t0), 0)
    later = pos.get("exit") is not None or bars[-1][0] > t0
    more = {}
    if later:
        state = say("closed", "đã đóng") if pos.get("exit") is not None else say("stop moved", "dời SL")
        marks = [(pos["sl0"], f"{say('First stop', 'SL ban đầu')} {fmt(pos['sl0'], d)}", "stop")] \
            if pos.get("sl0") not in (None, pos["sl"]) else []
        if pos.get("exit") is not None:
            marks.append((pos["exit"], f"{say('Closed', 'Đóng')} {fmt(pos['exit'], d)} · {pos['r']:+.2f}R", "exit"))
        more = {"box_x": at, "marks": marks, "locked": (pos["sl"] - pos["entry"]) * sign > 0,
                "title": f"{pos['side'].upper()} {pb_name(pos)} · 4h pullback · {state}",
                "subtitle": f"{pos['symbol']} 4h · {say('entry candle closed', 'nến vào lệnh đóng lúc')} "
                            f"{local_time(t0 + H4)}",
                "sl_text": "" if pos.get("exit") is not None else
                f"{say('Stop now', 'SL hiện tại')} {fmt(pos['sl'], d)}"}
    return {**position_base(pos, bars, k, E, R, sign, risk, d), **more}


def position_base(pos, bars, k, E, R, sign, risk, d):
    from .strategies.pullback import pb_name
    return {"bars": bars[k:], "ema": E[k:], "rsi": R[k:], "side": pos["side"], "digits": d,
            "entry": pos["entry"], "sl": pos["sl"], "target": pos["entry"] + sign * GUIDE_R * risk,
            "sl_text": f"{say('Stop', 'Cắt lỗ')} {fmt(pos['sl'], d)} ({risk / pos['entry'] * 100:.1f}%)",
            "target_text": f"{say(f'{GUIDE_R:.0f}R guide', f'Mốc {GUIDE_R:.0f}R')} "
                           f"{fmt(pos['entry'] + sign * GUIDE_R * risk, d)} "
                           f"· {say('no TP, stop trails', 'không TP, SL dời theo giá')}",
            "entry_text": say("Entry", "Vào"),
            "step": bars[1][0] - bars[0][0], "mark": f"{pos['symbol']}, 4h",
            "title": f"{pos['side'].upper()} {pb_name(pos)} · 4h pullback",
            "subtitle": f"{pos['symbol']} 4h · {say('entry candle closed', 'nến vào lệnh đóng lúc')} "
                        f"{local_time(bars[-1][0] + H4)}",
            "footer": say("Binance 4h candles, times in UTC+7. Green box = reward guide, red box = risk "
                          "to the stop. Signal only, not investment advice.",
                          "Nến 4h Binance, giờ UTC+7. Ô xanh = mốc lợi nhuận tham khảo, ô đỏ = rủi ro tới "
                          "điểm cắt lỗ. Chỉ là tín hiệu, không phải lời khuyên đầu tư.")}


def send_signal(cfg, text, pos=None, bars=None):
    """One signal = one Telegram message: the long/short picture with the text as its caption.
    True when it was sent (or there is nowhere to send it)."""
    if pos and cfg["chart"] and tg_ready(cfg) and len(text) <= CAPTION_MAX:
        try:
            from . import render as kvchart                                       # needs matplotlib
            with tempfile.TemporaryDirectory() as tmp:
                log.info("NOTIFY (with picture): %s", text)
                if telegram_photo(cfg, kvchart.render_position(position_data(pos, bars),
                                                               os.path.join(tmp, "pos.png")), text):
                    return True
        except Exception as e:                                   # noqa: BLE001
            log.error("position chart failed: %s: %s", type(e).__name__, e)
    return push(cfg, text)                                       # no picture: the text alone
