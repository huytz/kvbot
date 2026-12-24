"""EMA200 + RSI pullback on 4h candles, trailing 3 x ATR stop, no target.

Long: close above EMA200 and RSI(14) crosses back up through 40.
Short: close below EMA200 and RSI(14) crosses back down through 60.
Entry at the signal candle close. Stop beyond the last 6 candles' extreme
plus 0.5 x ATR, then trailed 3 x ATR from the best close. One position per symbol."""

from ..core import D1, fmt, H4, iso, local_time, log, places, say
from ..market import agg, fetch_klines, read_csv
from ..journal import meta_get, meta_set, metrics_line
from ..telegram import TRADE
from ..explain import signal_context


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


PB_COLS = ("symbol", "side", "entry_ts", "entry", "sl0", "sl", "best", "last_ts")


def pb_cost(cfg):
    """Market entry and stop exit: two taker fees plus stop slippage, % of price."""
    return 2 * cfg["fee_taker_pct"] + cfg["slippage_pct"]


def pb_name(pos):
    return pos["symbol"][:-4] if pos["symbol"].endswith("USDT") else pos["symbol"]


def pb_head(pos):
    return f"{TRADE}{pos['side'].upper()} {pb_name(pos)} · 4h pullback"


def pb_line(pos, text):
    """A follow-up of one signal: its headline, then what happened to it."""
    d = places(pos["entry"])
    return f"{pb_head(pos)}\n{text} · {say('entry was', 'giá vào')} {fmt(pos['entry'], d)}"


def open_line(pos):
    """One line for the daily message about an open position."""
    d = places(pos["entry"])
    return (f"4h pullback · {pos['side'].upper()} {pb_name(pos)} · {say('open from', 'mở từ')} {fmt(pos['entry'], d)} · "
            f"SL {fmt(pos['sl'], d)}")


FOOTER = "\n(signal only, not investment advice)"


def footer():
    return say(FOOTER, "\n(chỉ là tín hiệu, không phải lời khuyên đầu tư)")


def pb_symbol(cfg, db, sym, bars, catchup=6, explain=None, drawn=None, queued=None):
    """Advance one symbol through its newly closed 4h candles; returns messages.

    `explain(side, ts)` gives extra why-lines for an entry (trend view, pattern, news);
    `drawn` collects {entry message: (position, candles up to the entry)} for the picture.
    Every message is stored in the outbox with the same commit; `queued` gets {message: row id}."""
    ind, lines = indicators(bars), []
    key = "pb_last_" + sym
    last = int(meta_get(db, key, 0))
    todo = [j for j in range(len(bars)) if bars[j][0] > last][-(catchup if last else 1):]
    row = db.execute("SELECT * FROM pullback WHERE symbol=? AND status='open'", (sym,)).fetchone()
    pos = dict(row) if row else None
    for j in todo:
        if pos:
            hit = advance(pos, bars, ind, j) if pos["last_ts"] < bars[j][0] else None
            if not hit:
                continue
            r = result_r(pos, hit[1], pb_cost(cfg))
            days = (bars[j][0] - pos["entry_ts"]) / D1
            db.execute("UPDATE pullback SET status='closed', exit=?, exit_ts=?, result_r=?, sl=?, "
                       "best=?, last_ts=? WHERE id=?", (hit[1], bars[j][0] + H4, round(r, 3),
                                                         pos["sl"], pos["best"], pos["last_ts"], pos["id"]))
            lines.append(pb_line(pos, f"{say('Closed at', 'Đóng ở')} {fmt(hit[1], places(hit[1]))} · {r:+.2f}R · "
                                      f"{say('held', 'giữ')} {days:.1f} {say('days', 'ngày')}"))
            if drawn is not None:
                drawn[lines[-1]] = (dict(pos, exit=hit[1], r=r), bars[:j + 1])
            pos = None
        s = signal(bars, ind, j)
        if s and s[1] != bars[j][4]:
            pos = open_pos(sym, bars, j, *s)
            pos["sl_sent"] = pos["sl"]
            cur = db.execute(f"INSERT INTO pullback({','.join(PB_COLS)}, sl_sent, status) "
                             f"VALUES({','.join('?' * len(PB_COLS))}, ?, 'open')",
                             [pos[k] for k in PB_COLS] + [pos["sl"]])
            pos["id"] = cur.lastrowid
            risk = abs(pos["entry"] - pos["sl"]) / pos["entry"] * 100
            d = places(pos["entry"])
            E, R = ind[0][j], ind[1]
            how = (say("above", "trên"), say("rose back up through", "tăng cắt lên lại"), RSI_LONG) \
                if pos["side"] == "long" else \
                (say("below", "dưới"), say("fell back down through", "giảm cắt xuống lại"), RSI_SHORT)
            why = [f"• {say('Setup: 4h close', 'Điều kiện: nến 4h đóng')} {fmt(pos['entry'], d)} {how[0]} "
                   f"EMA200 {fmt(E, d)}; RSI(14) {how[1]} {how[2]} ({R[j - 1]:.0f} → {R[j]:.0f})"]
            why += explain(pos["side"], bars[j][0] + H4) if explain else []
            late = (len(bars) - 1 - j) * 4                       # hours since that candle closed
            if late:
                when, last = local_time(bars[j][0] + H4), fmt(bars[-1][4], d)
                why.append(say(f"• LATE: this candle closed at {when}, the bot was not running then. "
                               f"Last close is {last}: check the price first",
                               f"• TRỄ: nến này đóng lúc {when}, lúc đó bot không chạy. "
                               f"Giá đóng gần nhất là {last}: xem giá trước khi vào"))
            lines.append("\n".join([
                pb_head(pos) + (f" · {say('LATE by', 'TRỄ')} {late}h" if late else ""),
                f"{say('Entry', 'Vào')} {fmt(pos['entry'], d)} · SL {fmt(pos['sl'], d)} ({risk:.1f}%) · "
                + say("trailing 3×ATR, no TP", "SL dời theo 3×ATR, không TP"),
                "", say("Why this signal", "Lý do")] + why))
            if drawn is not None:
                drawn[lines[-1]] = (dict(pos), bars[:j + 1])
    if pos and todo:
        a = ind[2][todo[-1]] or 0
        if abs(pos["sl"] - pos["sl_sent"]) >= 0.5 * a:          # tell only meaningful stop moves
            lines.append(pb_line(pos, f"{say('Stop moved to', 'Dời SL về')} {fmt(pos['sl'], 2 if pos['sl'] < 100 else 0)}"))
            pos["sl_sent"] = pos["sl"]
            if drawn is not None:
                drawn[lines[-1]] = (dict(pos), bars[:todo[-1] + 1])
        db.execute("UPDATE pullback SET sl=?, best=?, last_ts=?, sl_sent=? WHERE id=?",
                   (pos["sl"], pos["best"], pos["last_ts"], pos["sl_sent"], pos["id"]))
    for text in lines:                                           # same commit as the position
        cur = db.execute("INSERT INTO outbox(text) VALUES(?)", (text + footer(),))
        if queued is not None:
            queued[text] = cur.lastrowid
    if todo:
        meta_set(db, key, bars[todo[-1]][0])
    db.commit()
    return lines


def pb_stops(cfg, db, now, send, picture=None):
    """Between 4h closes: close a position as soon as a 1m candle trades through its stop."""
    for row in db.execute("SELECT * FROM pullback WHERE status='open'").fetchall():
        pos = dict(row)
        start = pos["last_ts"] + H4                              # the 4h candle still forming
        if not start <= now < start + H4:                        # 4h pass is behind: leave it to that
            continue
        try:
            bars = fetch_klines(pos["symbol"], "1m", 250, now, cfg["pullback_market"])
        except Exception as e:                                   # noqa: BLE001
            log.error("stop check %s failed: %s", pos["symbol"], e)
            continue
        long = pos["side"] == "long"
        hit = [b for b in bars if b[0] >= start and ((b[3] <= pos["sl"]) if long else (b[2] >= pos["sl"]))]
        if not hit:
            continue
        r = result_r(pos, pos["sl"], pb_cost(cfg))
        d = places(pos["sl"])
        text = pb_line(pos, f"{say('Closed at', 'Đóng ở')} {fmt(pos['sl'], d)} · {r:+.2f}R · {say('held', 'giữ')} "
                            f"{(hit[0][0] + 60 - pos['entry_ts'] - H4) / D1:.1f} {say('days', 'ngày')}") + footer()
        db.execute("UPDATE pullback SET status='closed', exit=?, exit_ts=?, result_r=? WHERE id=?",
                   (pos["sl"], hit[0][0] + 60, round(r, 3), pos["id"]))
        cur = db.execute("INSERT INTO outbox(text) VALUES(?)", (text,))
        db.commit()
        try:                                                     # the picture needs the 4h candles
            b4 = picture and fetch_klines(pos["symbol"], "4h", 999, now, cfg["pullback_market"])
        except Exception as e:                                   # noqa: BLE001
            log.error("stop picture %s failed: %s", pos["symbol"], e)
            b4 = None
        ok = picture(cfg, text, dict(pos, exit=pos["sl"], r=r), b4) if b4 else send(cfg, text)
        if ok is not False:
            db.execute("DELETE FROM outbox WHERE id=?", (cur.lastrowid,))
            db.commit()


def pullback_pass(cfg, db, now, send, picture=None):
    """Once per 4h close: run the strategy on every symbol; `picture(cfg, text, pos, bars)`
    sends a signal with its long/short chart. A sender returning False leaves the message
    in the outbox for the next pass."""
    closed = (int(now) // H4 - 1) * H4                    # open time of the last closed 4h candle
    if int(meta_get(db, "pb_checked", 0)) >= closed:
        return
    own = lambda side, ts: signal_context(cfg, db, side, ts)     # noqa: E731
    failed = False
    for sym in cfg["pullback_symbols"]:
        drawn, queued = {}, {}
        try:
            lines = pb_symbol(cfg, db, sym, fetch_klines(sym, "4h", 999, now, cfg["pullback_market"]),
                              explain=own if sym == cfg["symbol"] else None, drawn=drawn, queued=queued)
        except Exception as e:                                   # noqa: BLE001
            log.error("pullback %s failed: %s", sym, e)
            failed = True                                        # the other symbols still run
            continue
        for text in lines:                                       # one message per signal
            ok = picture(cfg, text + footer(), *drawn[text]) if picture and text in drawn \
                else send(cfg, text + footer())
            if ok is not False:
                db.execute("DELETE FROM outbox WHERE id=?", (queued[text],))
                db.commit()
    if not failed:                                               # else retry on the next pass
        meta_set(db, "pb_checked", closed)


def pullback_report(db):
    rows = db.execute("SELECT * FROM pullback ORDER BY entry_ts").fetchall()
    out = [f"open  {r['symbol']:<9} {r['side']:<5} entry {fmt(r['entry'], 2)} SL {fmt(r['sl'], 2)} "
           f"since {local_time(r['entry_ts'] + H4)}" for r in rows if r["status"] == "open"]
    done = [{"status": "tp" if r["result_r"] > 0 else "sl", "result_r": r["result_r"],
             "close_time": str(r["exit_ts"])} for r in rows if r["status"] == "closed"]
    return "\n".join(out + [metrics_line("closed", done)])


def pullback_replay(cfg, path, holdout=30):
    """Backtest the pullback strategy on a CSV of 15m candles aggregated to 4h."""
    bars = agg(read_csv(path), H4)
    trades = backtest(cfg["symbol"], bars, pb_cost(cfg))
    rows = [{"status": "tp" if r > 0 else "sl", "result_r": r, "close_time": str(t), "t": t, "side": s}
            for t, s, r in trades]
    cut = bars[0][0] + (bars[-1][0] - bars[0][0]) * (100 - holdout) // 100
    print(f"4h pullback · {iso(bars[0][0])} → {iso(bars[-1][0])} · costs {pb_cost(cfg):.2f}% per trade")
    for name, sel in (("all", rows), ("tune", [r for r in rows if r["t"] < cut]),
                      ("holdout", [r for r in rows if r["t"] >= cut]),
                      ("long", [r for r in rows if r["side"] == "long"]),
                      ("short", [r for r in rows if r["side"] == "short"])):
        print("  " + metrics_line(name, sel))
