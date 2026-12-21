"""Shared constants, logger and time/number helpers."""

import logging
from datetime import datetime, timedelta, timezone


TZ = timezone(timedelta(hours=7))
M15 = 900
H4 = 14400
D1 = 86400
STEP = {"1m": 60, "15m": M15, "1h": 3600, "4h": H4, "1d": D1, "1w": 7 * D1}
OPEN = ("pending", "active")
log = logging.getLogger("kvbot")


def fmt(x, d=0):
    return f"{x:,.{d}f}"


LANG = ["en"]                                            # set from the config: en | vi
WORDS = {"up": "tăng", "down": "giảm", "unclear": "chưa rõ", "sideways": "đi ngang",
         "bullish": "tăng", "bearish": "giảm", "forming": "đang hình thành",
         "confirmed": "đã xác nhận", "failed": "thất bại", "pending": "chờ", "active": "đang chạy"}


def say(en, vi):
    """The text in the configured language."""
    return vi if LANG[0] == "vi" else en


def word(x):
    """A stored English keyword (up, bearish, forming ...) in the configured language."""
    return WORDS.get(x, x) if LANG[0] == "vi" else x


def places(x):
    """Decimals that keep a price readable: 46,926 · 59.44 · 0.1234 · 0.000123."""
    return 0 if x >= 100 else 2 if x >= 1 else 4 if x >= 0.01 else 6


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ts_of(text):
    """ISO time -> epoch seconds; a time without a zone is read as UTC."""
    d = datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def local_day(ts):
    return datetime.fromtimestamp(ts, TZ).date()


def local_time(ts, f="%H:%M %d/%m"):
    return datetime.fromtimestamp(ts, TZ).strftime(f)
