"""Key Volume + SFP signals on 15m candles."""

import bisect
from datetime import datetime, timedelta, timezone

from ..core import D1, H4, M15, OPEN, fmt, iso, local_day, log, ts_of
from ..market import Series, agg, check_bars, read_csv
from ..journal import book_line, filters_report, metrics_line, open_db, save, stats
from ..telegram import TRADE, notify
from ..news import quiet
from ..patterns import pattern_block
from ..trend import effective_trend, refresh_trend, view_cfg
from ..explain import signal_context


def key_volume(s, cfg):
    top = set(sorted(range(s.n), key=lambda i: s.v[i], reverse=True)[:cfg["kv_top_n"]])
    return [i for i in range(s.n) if (s.r[i] and s.r[i] >= cfg["kv_ratio"]) or i in top]


def zones(s, cfg):
    """Origin + extreme zone of every Key Volume candle: (lo, hi, src_idx, label)."""
    out, mx = [], cfg["zone_max_pct"] / 100
    for i in key_volume(s, cfg):
        o, h, l, c = s.o[i], s.h[i], s.l[i], s.c[i]
        ref = abs(c)
        if c < o:                                   # down candle (in this orientation)
            lo, hi = o, h
            if hi - lo > ref * mx:
                hi = lo + ref * mx
            out.append((lo, hi, i, "origin"))
            out.append((l, l + ref * 0.001, i, "extreme"))
        else:
            lo, hi = l, o
            if hi - lo > ref * mx:
                lo = hi - ref * mx
            out.append((lo, hi, i, "origin"))
            out.append((h - ref * 0.001, h, i, "extreme"))
    return [z for z in out if z[1] > z[0]]


def levels_above(s, zs, cfg, upto):
    """Resistance-type levels in this orientation: (price, valid_from_idx, label)."""
    lv, n = [], cfg["pivot_n"]
    for lo, hi, i, kind in zs:
        lv.append((hi, i + 1, f"KV {kind}"))
    for p in range(n, upto - n + 1):
        if all(s.h[p] > s.h[k] for k in range(p - n, p + n + 1) if k != p):
            lv.append((s.h[p], p + 1, "swing"))
    # previous UTC+7 day extreme
    day = local_day(s.t[upto])
    prev = [k for k in range(upto) if local_day(s.t[k]) == day - timedelta(days=1)]
    first_today = next((k for k in range(upto + 1) if local_day(s.t[k]) == day), upto)
    if prev:
        lv.append((max(s.h[k] for k in prev), first_today, "previous-day high"))
    return lv


def targets_below(s, zs, cfg, j, floor):
    """Support-type prices below `floor`, i.e. not reached yet by the current move."""
    out, n = [], cfg["pivot_n"]
    for lo, hi, i, kind in zs:
        if i < j:
            out.append(hi)
    for p in range(n, j - n + 1):
        if all(s.l[p] < s.l[k] for k in range(p - n, p + n + 1) if k != p):
            if min(s.l[p + 1:j + 1]) > s.l[p]:
                out.append(s.l[p])
    day = local_day(s.t[j])
    prev = [k for k in range(j) if local_day(s.t[k]) == day - timedelta(days=1)]
    if prev:
        out.append(min(s.l[k] for k in prev))
    return [p for p in out if p < floor]


def find_setups(bars, cfg, side, j=None):
    """Setups whose confirmation candle is bar j, best R/R first."""
    s = Series(bars, mirror=(side == "long"))
    j = s.n - 1 if j is None else j
    sign = -1 if side == "long" else 1
    zs = zones(Series(bars[:j + 1], mirror=(side == "long")), cfg)
    found = []
    buf = cfg["sl_buffer_pct"] / 100
    for sw in range(max(1, j - cfg["confirm_bars"]), j):
        for L, start, label in levels_above(s, zs, cfg, sw - 1):
            if start > sw - 1 or s.h[sw] <= L:
                continue
            if max(s.h[start:sw]) > L:                     # level already taken
                continue
            if s.c[sw] < L:
                cb = sw
            elif sw + 1 <= j and s.c[sw + 1] < L:
                cb = sw + 1
            else:
                continue
            wick = max(s.h[sw:cb + 1])
            sl = wick + abs(wick) * buf
            if not s.c[j] < s.l[sw]:
                continue
            if any(s.c[k] < s.l[sw] for k in range(sw + 1, j)):   # j must be the first confirm
                continue
            if any(s.c[k] > L for k in range(cb, j + 1)):
                continue
            if any(s.h[k] >= sl for k in range(sw + 1, j + 1)):
                continue
            e_hi = L
            e_lo = L - abs(L) * cfg["entry_depth_pct"] / 100
            entry = (e_lo + e_hi) / 2
            floor = min(e_lo, min(s.l[sw:j + 1]))           # TP must still be ahead of price
            cands = targets_below(s, zs, cfg, j, floor)
            if not cands:
                continue
            tp = max(cands)                                 # nearest
            rr = (entry - tp) / (sl - entry)
            kvr = max(x for x in (s.r[cb], s.r[j], 0) if x is not None)
            found.append({
                "side": side, "sweep_idx": sw, "confirm_idx": j, "level_label": label,
                "level": sign * L, "entry_lo": sign * (e_lo if sign > 0 else e_hi),
                "entry_hi": sign * (e_hi if sign > 0 else e_lo), "entry": sign * entry,
                "sl": sign * sl, "tp": sign * tp, "rr": round(rr, 2),
                "sl_pct": (sl - entry) / abs(entry) * 100, "kv_ratio": round(kvr, 2),
                "signal_ts": s.t[j] + M15, "price": bars[j][4],
            })
    found.sort(key=lambda x: -x["rr"])
    return found


def cost_r(st, cfg, stop):
    """Round-trip fees (and stop slippage) in R."""
    risk = abs(st["sl"] - st["entry"]) / st["entry"] * 100
    pct = cfg["fee_maker_pct"] + (cfg["fee_taker_pct"] + cfg["slippage_pct"] if stop else cfg["fee_maker_pct"])
    return pct / risk if risk else 0.0


def resolve(rec, bars, cfg):
    """Advance one record through closed bars after its signal."""
    st = dict(rec)
    short = st["side"] == "short"
    first = bisect.bisect_right(bars, st["signal_ts"] - M15, key=lambda b: b[0])
    for t, o, h, l, c, v in bars[first:]:
        close_ts = t + M15
        if close_ts <= st["signal_ts"]:
            continue
        now = iso(close_ts)
        hit_tp = l <= st["tp"] if short else h >= st["tp"]
        if st["status"] == "pending":
            reached = h >= st["entry"] if short else l <= st["entry"]
            if reached:
                st["status"], st["fill_time"] = "active", now
            elif hit_tp:
                st["status"], st["close_time"] = "missed", now
                break
            elif close_ts - st["signal_ts"] >= cfg["expiry_hours"] * 3600:
                st["status"], st["close_time"] = "expired", now
                break
        if st["status"] == "active":
            if now < st["fill_time"]:
                continue
            hit_sl = h >= st["sl"] if short else l <= st["sl"]
            if hit_sl:
                st.update(status="sl", result_r=round(-1 - cost_r(st, cfg, True), 3), close_time=now)
                break
            if hit_tp and now > st["fill_time"]:        # order unknown inside the fill bar
                st.update(status="tp", result_r=round(st["rr_planned"] - cost_r(st, cfg, False), 3),
                          close_time=now)
                break
    return st


def reject_reason(cfg, db, st):
    ts, side = st["signal_ts"], st["side"]
    if st["kv_ratio"] < cfg["vol_confirm"]:
        return "volume"
    if st["rr"] < cfg["min_rr"]:
        return "rr"
    if st["sl_pct"] < cfg["min_sl_pct"]:
        return "sl"
    ev = quiet(ts, cfg)
    if ev:
        return "quiet " + ev
    against = pattern_block(cfg, side)
    if against:
        return "pattern " + against
    for r in db.execute("SELECT entry, close_time FROM signals WHERE side=? AND status='sl'", (side,)):
        if ts - ts_of(r["close_time"]) <= cfg["repeat_hours"] * 3600 and \
                abs(r["entry"] - st["entry"]) / r["entry"] * 100 <= cfg["repeat_pct"]:
            return "repeat"
    live = [r for r in db.execute("SELECT signal_ts FROM signals WHERE status NOT IN ('missed','expired')")
            if local_day(r["signal_ts"]) == local_day(ts)]
    if len(live) >= cfg["max_per_day"]:
        return "max/day"
    return None


def run_pass(cfg, db, bars, bars4h, send=notify, j=None, tag=""):
    """bars = closed 15m candles; j = index treated as the latest closed bar."""
    j = len(bars) - 1 if j is None else j
    upto = bars[:j + 1]
    now_ts = bars[j][0] + M15
    h4 = [b for b in bars4h or [] if b[0] + H4 <= now_ts]
    closed, opened = [], []

    # 1. resolve open records, and skipped setups as if they had been taken
    for rec in db.execute("SELECT * FROM signals WHERE status IN (?,?)", OPEN).fetchall():
        new = resolve(rec, upto, cfg)
        if dict(rec) != new:
            save(db, new)
            if new["status"] not in OPEN:
                closed.append(new)
    for rec in db.execute("SELECT * FROM skipped WHERE status IN (?,?)", OPEN).fetchall():
        new = resolve(rec, upto, cfg)
        if dict(rec) != new:
            save(db, new, "skipped")

    # 2. first with-trend setup on the last closed bar that passes every filter
    trend = effective_trend(cfg, db, h4, send)
    side = {"down": "short", "up": "long"}.get(trend)
    if side and len(upto) > 40:
        for st in find_setups(upto[-cfg["window"]:], cfg, side):
            ts = st["signal_ts"]
            rid = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y%m%d-%H%M-") + side
            rec = {"id": rid, "side": side, "signal_ts": ts, "signal_time": iso(ts),
                   "zone": f"{st['level_label']} {fmt(st['level'])}",
                   "entry_lo": round(st["entry_lo"], 2), "entry_hi": round(st["entry_hi"], 2),
                   "entry": round(st["entry"], 2), "sl": round(st["sl"], 2), "tp": round(st["tp"], 2),
                   "rr_planned": st["rr"], "status": "pending", "fill_time": None,
                   "close_time": None, "result_r": None, "trend": trend,
                   "price_at_signal": st["price"], "kv_ratio": st["kv_ratio"]}
            if db.execute("SELECT 1 FROM signals WHERE id=?", (rid,)).fetchone():
                break
            reason = reject_reason(cfg, db, st)
            if reason:
                log.info("weak %s setup at %s skipped (%s)", side, iso(ts), reason)
                if not db.execute("SELECT 1 FROM skipped WHERE id=?", (rid,)).fetchone():
                    save(db, dict(rec, reason=reason), "skipped")   # first reason only
                continue
            db.execute("DELETE FROM skipped WHERE id=?", (rid,))
            save(db, rec)
            opened.append(rec)
            break

    # 3. notifications: every message is one signal, headline first
    late = f" · {tag.strip()}" if tag else ""
    for r in closed:
        text = {"tp": f"TP +{fmt(r['result_r'] or 0, 2)}R", "sl": "SL −1R",
                "missed": "Cancelled: price reached TP before the fill"}.get(
                    r["status"], f"Cancelled: not filled within {cfg['expiry_hours']}h")
        send(cfg, f"{TRADE}{r['side'].upper()} {cfg['symbol'][:-4]} · 15m Key Volume{late}\n"
                  f"{text} · entry was {fmt(r['entry'])} · {book_line(db)}")
    for r in opened:                                             # one message per signal
        why = [f"• Setup: swing failure at {r['zone']} · Key Volume {fmt(r['kv_ratio'], 1)}x the "
               f"20-candle average"] + signal_context(cfg, db, r["side"], now_ts)
        send(cfg, "\n".join([
            f"{TRADE}{r['side'].upper()} {cfg['symbol'][:-4]} · 15m Key Volume{late}",
            f"Entry {fmt(r['entry'])} (zone {fmt(r['entry_lo'])}–{fmt(r['entry_hi'])}) · "
            f"SL {fmt(r['sl'])} · TP {fmt(r['tp'])} · R/R {fmt(r['rr_planned'], 1)} · pending",
            "", "Why this signal"] + why + ["(signal only, not investment advice)"]))
    return trend, opened, closed


def replay(cfg, path, holdout=30):
    bars = read_csv(path)
    check_bars(bars, M15)
    bars4h, bars1d = agg(bars, H4), agg(bars, D1)
    db = open_db(":memory:")
    show = lambda c, t: print("  >>", t.replace("\n", " | "))     # noqa: E731
    swing, seen = dict(cfg, trend_source="swing"), 0            # replay never calls Claude
    for j in range(40, len(bars)):
        now = bars[j][0] + M15
        if cfg["trend"] == "auto":
            c4 = [b for b in bars4h if b[0] + H4 <= now]
            if len(c4) != seen and c4:                          # a new 4h candle closed
                seen = len(c4)
                c1 = [b for b in bars1d if b[0] + D1 <= now]
                refresh_trend(swing, db, c4[-200:], c1[-200:], now, show)
        run_pass(view_cfg(cfg, db), db, bars, bars4h, send=show, j=j)
    print("\nRECORDS")
    for r in db.execute("SELECT * FROM signals ORDER BY signal_ts"):
        print(f"  {r['id']}  {r['zone']:<28} entry {fmt(r['entry'])} sl {fmt(r['sl'])} "
              f"tp {fmt(r['tp'])} rr {r['rr_planned']} -> {r['status']} {r['result_r'] or ''}")
    n, pct, tot, opn = stats(db)
    print(f"STATS  {n} closed · {pct}% win · {tot:+.2f}R · {opn} open")
    cut = (bars[0][0] + (bars[-1][0] - bars[0][0]) * (100 - holdout) // 100) // M15 * M15
    rows = db.execute("SELECT * FROM signals").fetchall()
    print(f"\nSPLIT  tune before {iso(cut)}, holdout ({holdout}%) after; tune on the first part only")
    print("  " + metrics_line("tune", [r for r in rows if r["signal_ts"] < cut]))
    print("  " + metrics_line("holdout", [r for r in rows if r["signal_ts"] >= cut]))
    print("\nFILTERS  skipped setups followed as if taken (whole period)")
    print("  " + filters_report(db).replace("\n", "\n  "))
