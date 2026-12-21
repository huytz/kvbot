"""Defaults, loading and checking config.json."""

import json
import os

from .core import ts_of, LANG


DEFAULTS = {
    "symbol": "BTCUSDT",
    "telegram_token": "",
    "telegram_chat_id": "",
    "db_path": "kvbot.db",           # relative paths are next to the config file
    "trend": "down",                 # down | up | unclear | auto
    "invalidation_4h_close": 57300,  # 4h close beyond this -> "unclear"; null = off
    "trend_source": "claude",        # auto mode: claude (local CLI) | swing (rules)
    "trend_refresh_min": 60,         # auto mode: minutes between two analyses
    "trend_max_age_hours": 6,        # Claude view kept this long while the CLI fails
    "claude_bin": "claude",          # name on PATH or absolute path of the CLI
    "claude_model": "claude-opus-5-5",
    "claude_timeout": 300,
    "swing_pct_4h": 3.0,             # zigzag reversal size on 4h, % of price
    "swing_pct_1d": 8.0,             # ... and on 1d
    "window": 400,                   # 15m candles analysed
    "kv_ratio": 2.5,                 # Key Volume: vol >= 2.5x avg of previous 20
    "kv_top_n": 5,                   # ... or among the N largest of the window
    "zone_max_pct": 0.5,             # max zone thickness, % of price
    "pivot_n": 3,                    # swing = N closed candles each side
    "confirm_bars": 4,
    "vol_confirm": 1.5,
    "min_rr": 1.5,
    "min_sl_pct": 0.2,
    "pattern_filter": True,          # a confirmed chart pattern blocks signals against it
    "pattern_min_score": 60,         # ... when its quality score is at least this
    "sl_buffer_pct": 0.05,           # SL = sweep wick + buffer
    "entry_depth_pct": 0.15,         # entry zone = level .. level -/+ this %
    "max_per_day": 3,
    "repeat_hours": 6,
    "repeat_pct": 0.3,
    "expiry_hours": 24,
    "keyvolume": False,              # 15m Key Volume + SFP signals: no edge after fees, off
    "pullback": True,                # 4h EMA200 + RSI pullback signals (strategies/pullback.py)
    "pullback_symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
    "pullback_market": "perp",       # candles of the pullback strategy: perp (futures) | spot
    "fee_maker_pct": 0.0,            # limit entry and TP fee, % of price; 0 = gross R
    "fee_taker_pct": 0.0,            # stop-loss fee, % of price
    "slippage_pct": 0.0,             # extra loss on the stop fill, % of price
    "catchup_bars": 16,              # missed 15m candles replayed on the next pass
    "heartbeat_hour": 8,             # UTC+7 hour of the daily "alive" message, -1 = off
    "signal_only": True,             # Telegram gets signals only; the rest explains them
    "commands": True,                # answer /status and /help from the configured chat
    "healthcheck_url": "",           # pinged after every good pass (dead-man's switch); "" = off
    "events_source": "manual",       # manual | claude (calendar and results by web search)
    "calendar_refresh_hours": 12,    # claude: hours between two calendar look-ups
    "language": "en",                # texts of signals and answers: en | vi
    "chart": True,                   # send a chart image with signals and the daily message
    "chart_bars": 150,               # 15m candles shown on the chart
    "events": [],                    # [{"name":"FED","time_utc":"2026-12-16T19:00:00Z","importance":3,"fomc":true}]
}


def load_config(path):
    cfg = dict(DEFAULTS)
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cfg.update(json.load(f))
    cfg["telegram_token"] = os.environ.get("TELEGRAM_TOKEN", cfg["telegram_token"])
    cfg["telegram_chat_id"] = os.environ.get("TELEGRAM_CHAT_ID", cfg["telegram_chat_id"])
    cfg["trend"] = str(cfg["trend"]).strip().lower()
    LANG[0] = cfg["language"] if cfg["language"] in ("en", "vi") else "en"
    db = str(cfg["db_path"])
    if path and db != ":memory:" and not os.path.isabs(db):
        cfg["db_path"] = os.path.join(os.path.dirname(os.path.abspath(path)), db)
    cfg["_path"] = path
    return cfg


def config_problems(cfg):
    """Human-readable list of config mistakes that would silence the bot."""
    out = []
    if cfg["trend"] not in ("down", "up", "unclear", "auto"):
        out.append(f"trend '{cfg['trend']}' is not valid (down / up / unclear / auto)")
    if cfg["trend_source"] not in ("claude", "swing"):
        out.append(f"trend_source '{cfg['trend_source']}' is not valid (claude / swing)")
    inv = cfg["invalidation_4h_close"]
    if inv is not None and (isinstance(inv, bool) or not isinstance(inv, (int, float))):
        out.append("invalidation_4h_close must be a number or null")
    if cfg["events_source"] not in ("manual", "claude"):
        out.append(f"events_source '{cfg['events_source']}' is not valid (manual / claude)")
    if cfg["language"] not in ("en", "vi"):
        out.append(f"language '{cfg['language']}' is not valid (en / vi)")
    syms = cfg["pullback_symbols"]
    if not isinstance(syms, list) or not all(isinstance(s, str) and s.isalnum() for s in syms):
        out.append("pullback_symbols must be a list of symbols like \"BTCUSDT\"")
    if cfg["pullback_market"] not in ("perp", "spot"):
        out.append(f"pullback_market '{cfg['pullback_market']}' is not valid (perp / spot)")
    url = cfg["healthcheck_url"]
    if not isinstance(url, str) or (url and not url.startswith("https://")):
        out.append("healthcheck_url must be an https:// address or empty")
    for key, lo, hi in (("fee_maker_pct", 0, 1), ("fee_taker_pct", 0, 1), ("slippage_pct", 0, 1),
                        ("trend_refresh_min", 15, 100000), ("calendar_refresh_hours", 1, 1000),
                        ("claude_timeout", 10, 3600), ("catchup_bars", 0, 900)):
        v = cfg[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            out.append(f"{key} must be a number from {lo} to {hi}")
    if not isinstance(cfg["events"], list):
        return out + ["events must be a list"]
    for ev in cfg["events"]:
        try:
            ts_of(ev["time_utc"])
        except Exception:                                        # noqa: BLE001
            out.append(f"malformed event: {json.dumps(ev, ensure_ascii=False)[:80]}")
    return out


def save_key(path, key, value):
    """Set one key in the config file, leaving the others as they are (atomic write)."""
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    raw[key] = value
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(raw, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.chmod(tmp, os.stat(path).st_mode)
    os.replace(tmp, path)
