"""Why-lines under a signal: what the trend view, its pattern and the calendar say about it."""

from .core import fmt, local_time, say, word
from .news import all_events, big_events
from .trend import get_view

NEWS_AHEAD = 24 * 3600                                  # level-3 news this far ahead is named
SIDES = {"up": "long", "down": "short", "bullish": "long", "bearish": "short"}


def verdict(way, side):
    """How a direction (up, down, bullish, bearish, other) sits with a long or short."""
    if way not in SIDES:
        return say("neutral", "trung lập")
    return say("agrees", "đồng thuận") if SIDES[way] == side else \
        say("⚠ AGAINST this signal", "⚠ NGƯỢC tín hiệu này")


def signal_context(cfg, db, side, now):
    """Lines for a signal of `side` on cfg['symbol'], from the stored view and the calendar."""
    out, view = [], get_view(db) if cfg["trend"] == "auto" else None
    if view:
        inv = view.get("invalidation")
        edge = say("above", "trên") if view["trend"] == "down" else say("below", "dưới")
        out.append(f"• {say('Trend view', 'Xu hướng')} ({view['source']}): {word(view['trend'])} · "
                   f"1d {word(view.get('trend_1d', '?'))}, 4h {word(view.get('trend_4h', '?'))}"
                   + (f" · {say('invalid on a 4h close', 'sai nếu nến 4h đóng')} {edge} {fmt(inv)}"
                      if inv is not None else "")
                   + f" → {verdict(view['trend'], side)}")
        out += [f"  {view['reason']}"] if view.get("reason") else []
        for p in (view.get("patterns") or [])[:1]:
            score = f" · {say('quality', 'chất lượng')} {p['score']}/100" if "score" in p else ""
            out.append(f"• {say('Pattern', 'Mẫu hình')}: {p['name']} · {word(p['direction'])} · "
                       f"{word(p['status'])}{score}"
                       f" → {verdict(p['direction'], side)}")
    elif cfg["trend"] in SIDES:
        out.append(f"• {say('Trend (config)', 'Xu hướng (cấu hình)')}: {word(cfg['trend'])} → "
                   f"{verdict(cfg['trend'], side)}")
    ahead = sorted((t, name) for t, _, name, _ in big_events(all_events(cfg, db))
                   if now <= t <= now + NEWS_AHEAD)
    if ahead:
        out.append(f"• {say('News', 'Tin tức')}: {ahead[0][1]} {say('at', 'lúc')} {local_time(ahead[0][0])} "
                   f"({say('level 3', 'mức 3')})")
    return out
