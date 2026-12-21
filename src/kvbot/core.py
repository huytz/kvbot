"""Shared constants, logger and time/number helpers."""

import logging
from datetime import datetime, timedelta, timezone


TZ = timezone(timedelta(hours=7))
M15 = 900
H4 = 14400
D1 = 86400
STEP = {"1m": 60, "15m": M15, "1h": 3600, "4h": H4, "1d": D1}
OPEN = ("pending", "active")
log = logging.getLogger("kvbot")


def fmt(x, d=0):
    return f"{x:,.{d}f}"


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
