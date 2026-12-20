"""Why-lines under a signal: what the trend view, its pattern and the calendar say about it."""

from .core import fmt, local_time
from .news import all_events, big_events
from .trend import get_view

NEWS_AHEAD = 24 * 3600                                  # level-3 news this far ahead is named
SIDES = {"up": "long", "down": "short", "bullish": "long", "bearish": "short"}


def verdict(way, side):
    """How a direction (up, down, bullish, bearish, other) sits with a long or short."""
    if way not in SIDES:
        return "neutral"
    return "agrees" if SIDES[way] == side else "⚠ AGAINST this signal"


def signal_context(cfg, db, side, now):
    """Lines for a signal of `side` on cfg['symbol'], from the stored view and the calendar."""
    out, view = [], get_view(db) if cfg["trend"] == "auto" else None
    if view:
        inv = view.get("invalidation")
        edge = "above" if view["trend"] == "down" else "below"
        out.append(f"• Trend view ({view['source']}): {view['trend']} · 1d {view.get('trend_1d', '?')}, "
                   f"4h {view.get('trend_4h', '?')}"
                   + (f" · invalid on a 4h close {edge} {fmt(inv)}" if inv is not None else "")
                   + f" → {verdict(view['trend'], side)}")
        out += [f"  {view['reason']}"] if view.get("reason") else []
        for p in (view.get("patterns") or [])[:1]:
            score = f" · quality {p['score']}/100" if "score" in p else ""
            out.append(f"• Pattern: {p['name']} · {p['direction']} · {p['status']}{score}"
                       f" → {verdict(p['direction'], side)}")
    elif cfg["trend"] in SIDES:
        out.append(f"• Trend (config): {cfg['trend']} → {verdict(cfg['trend'], side)}")
    ahead = sorted((t, name) for t, _, name, _ in big_events(all_events(cfg, db))
                   if now <= t <= now + NEWS_AHEAD)
    if ahead:
        out.append(f"• News: {ahead[0][1]} at {local_time(ahead[0][0])} (level 3)")
    return out
