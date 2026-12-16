"""SQLite journal: schema, meta keys and trade statistics."""

import sqlite3

from .core import OPEN, fmt


SCHEMA = """CREATE TABLE IF NOT EXISTS signals(
 id TEXT PRIMARY KEY, side TEXT, signal_ts INTEGER, signal_time TEXT, zone TEXT,
 entry_lo REAL, entry_hi REAL, entry REAL, sl REAL, tp REAL, rr_planned REAL,
 status TEXT, fill_time TEXT, close_time TEXT, result_r REAL, trend TEXT,
 price_at_signal REAL, kv_ratio REAL);
CREATE TABLE IF NOT EXISTS skipped(
 id TEXT PRIMARY KEY, side TEXT, signal_ts INTEGER, signal_time TEXT, zone TEXT,
 entry_lo REAL, entry_hi REAL, entry REAL, sl REAL, tp REAL, rr_planned REAL,
 status TEXT, fill_time TEXT, close_time TEXT, result_r REAL, trend TEXT,
 price_at_signal REAL, kv_ratio REAL, reason TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT);
CREATE TABLE IF NOT EXISTS views(
 ts INTEGER PRIMARY KEY, source TEXT, trend TEXT, invalidation REAL, confidence REAL,
 price REAL, swing_trend TEXT, reason TEXT);
CREATE TABLE IF NOT EXISTS pullback(
 id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, side TEXT, entry_ts INTEGER, entry REAL,
 sl0 REAL, sl REAL, best REAL, last_ts INTEGER, sl_sent REAL, status TEXT,
 exit REAL, exit_ts INTEGER, result_r REAL);"""


def open_db(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def meta_get(db, k, default=None):
    row = db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return row["v"] if row else default


def meta_set(db, k, v):
    db.execute("INSERT OR REPLACE INTO meta VALUES(?, ?)", (k, str(v)))
    db.commit()


def save(db, r, table="signals"):
    cols = list(r.keys())
    db.execute(f"INSERT OR REPLACE INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
               [r[k] for k in cols])
    db.commit()


def stats(db):
    rows = db.execute("SELECT status, result_r FROM signals").fetchall()
    closed = [r for r in rows if r["status"] in ("tp", "sl")]
    wins = sum(1 for r in closed if r["status"] == "tp")
    total = sum(r["result_r"] or 0 for r in closed)
    opn = sum(1 for r in rows if r["status"] in OPEN)
    pct = round(100 * wins / len(closed)) if closed else 0
    return len(closed), pct, total, opn


def metrics(rows):
    """Closed trades -> (count, win %, total R, R per trade, max drawdown R)."""
    closed = sorted((r for r in rows if r["status"] in ("tp", "sl")), key=lambda r: r["close_time"])
    total = peak = dd = 0.0
    for r in closed:
        total += r["result_r"] or 0
        peak, dd = max(peak, total), max(dd, peak - total)
    n = len(closed)
    wins = sum(1 for r in closed if r["status"] == "tp")
    return n, round(100 * wins / n) if n else 0, total, total / n if n else 0.0, dd


def metrics_line(name, rows):
    n, pct, tot, avg, dd = metrics(rows)
    return f"{name:<12} {n:>4} closed · {pct:>3}% win · {tot:+7.2f}R · {avg:+.2f}R/trade · max DD {dd:.2f}R"


def filters_report(db, since=0):
    """Taken trades next to what each filter's skipped setups would have made."""
    taken = db.execute("SELECT * FROM signals WHERE signal_ts>=?", (since,)).fetchall()
    out = [metrics_line("taken", taken)]
    by = {}
    for r in db.execute("SELECT * FROM skipped WHERE signal_ts>=?", (since,)):
        by.setdefault(r["reason"].split()[0], []).append(r)
    out += [metrics_line("skip:" + k, v) for k, v in sorted(by.items())]
    return "\n".join(out)


def book_line(db):
    n, pct, tot, _ = stats(db)
    return f"Book {n} trades, {pct}% win, {'+' if tot >= 0 else '−'}{fmt(abs(tot), 1)}R"
