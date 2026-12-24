"""Chart image for kvbot: candles, Key Volume zones, volume panel. Needs matplotlib."""
from datetime import datetime, timedelta, timezone

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt                      # noqa: E402
from matplotlib.patches import Ellipse, Rectangle    # noqa: E402
from matplotlib.ticker import LogLocator, NullFormatter    # noqa: E402

TZ = timezone(timedelta(hours=7))
BG, UP, DOWN, ACCENT = "#f6f2e6", "#1f7a5c", "#1c1c1c", "#8f2d1c"
ZONE, ZONE_EDGE, MUTED = "#9fb0c8", "#7f8ea3", "#8a877e"
INK, PATTERN = "#1c1c1c", "#b3261e"
PAD, NEWS = 30, "#c0392b"                            # empty candles on the right


def num(x, d=0):
    return f"{x:,.{d}f}"


def candles(ax, bars):
    for i, (t, o, h, l, c, v) in enumerate(bars):
        col = UP if c >= o else DOWN
        ax.vlines(i, l, h, color=col, linewidth=1)
        ax.add_patch(Rectangle((i - 0.38, min(o, c)), 0.76, max(abs(c - o), (h - l) * 0.01 or 1e-9),
                               facecolor=col, edgecolor=col, linewidth=0.5, zorder=3))


def render_pattern(d, path):
    """Pattern drawing: trendlines over the candles, entry, stop, target and volume by phase."""
    bars, n, up = d["bars"], len(d["bars"]), d["bullish"]
    first = min(d["x0"], n - 30)
    x0 = max(0, int(first - max(8, (n - first) * 0.2)))      # zoom in on the pattern
    right = n + max(8, (n - x0) // 5)
    fig, (ax, vx) = plt.subplots(2, 1, figsize=(16, 9), sharex=True, facecolor=BG,
                                 gridspec_kw={"height_ratios": [2.6, 1], "hspace": 0.03})
    for a in (ax, vx):
        a.set_facecolor(BG)
        for side in ("top", "left", "bottom"):
            a.spines[side].set_visible(False)
        a.spines["right"].set_color(MUTED)
        a.yaxis.tick_right()
        a.tick_params(axis="x", length=0)
    candles(ax, bars)
    seen = bars[x0:]
    lo, hi = min(b[3] for b in seen), max(b[2] for b in seen)
    room = (hi - lo) * 0.3                                   # a far target must not squash the candles
    marks = [("Entry", d["level"], PATTERN, "-"), ("Stop", d["stop"], DOWN, "--"),
             ("Target", d["target"], UP, "--")]
    for _, v, _, _ in marks:
        if v is not None and lo - room <= v <= hi + room:
            lo, hi = min(lo, v), max(hi, v)
    span = hi - lo
    y0, y1 = lo - span * 0.14, hi + span * 0.14
    ax.set_ylim(y0, y1)
    ax.set_xlim(x0 - 1, right)
    if d["fill"]:
        ax.fill([x for x, _ in d["fill"]], [p for _, p in d["fill"]], color=PATTERN, alpha=0.10, zorder=2)
    width = {"thick": 3.0, "thin": 1.5, "dash": 1.8}
    for style, pts in d["lines"]:
        ax.plot([x for x, _ in pts], [p for _, p in pts], color=PATTERN, linewidth=width[style],
                linestyle="--" if style == "dash" else "-", alpha=0.6 if style == "thin" else 0.95,
                solid_capstyle="round", solid_joinstyle="round", zorder=6)
    for x, p, text, above in d["labels"]:
        ax.annotate(text, xy=(x, p), xytext=(0, 40 if above else -40), textcoords="offset points",
                    ha="center", va="bottom" if above else "top", fontsize=13, fontweight="bold",
                    color=INK, zorder=8, arrowprops={"arrowstyle": "->", "color": INK, "linewidth": 1.6})
    start = d["break_x"] if d["break_x"] is not None else n - 1
    for name, v, col, style in marks:                        # trade levels on the right
        if v is None:
            continue
        shown = min(max(v, y0 + span * 0.03), y1 - span * 0.03)
        off = "" if shown == v else (" ↓ off chart" if v < shown else " ↑ off chart")
        if not off:
            ax.plot([start, right], [v, v], color=col, linewidth=1.5, linestyle=style, zorder=4)
        ax.text(right - 0.5, shown, f"{name} {num(v)}{off}", ha="right", va="bottom", fontsize=11.5,
                color=col, fontweight="bold", zorder=8,
                bbox={"boxstyle": "round,pad=0.2", "fc": BG, "ec": "none", "alpha": 0.8})
    if d["level"] is not None and d["target"] is not None:   # measured move
        tip = min(max(d["target"], y0 + span * 0.03), y1 - span * 0.03)
        ax.annotate("", xy=(start + 2, tip), xytext=(start + 2, d["level"]), zorder=5,
                    arrowprops={"arrowstyle": "->", "color": UP if up else DOWN, "linewidth": 1.6,
                                "linestyle": ":"})
    price = bars[-1][4]
    ax.annotate(num(price), xy=(1, price), xycoords=("axes fraction", "data"), xytext=(4, 0),
                textcoords="offset points", va="center", fontsize=11, fontweight="bold",
                color="white", bbox={"boxstyle": "square,pad=0.35", "fc": "black", "ec": "black"})
    ax.yaxis.set_major_formatter(lambda y, _: num(y))
    ax.tick_params(axis="y", labelsize=12)
    # volume, with the phases of the pattern ringed
    vx.bar(range(n), [b[5] for b in bars], width=0.76,
           color=[UP if b[4] >= b[1] else DOWN for b in bars], alpha=0.55, zorder=3)
    inside = bars[max(x0, min(int(d["x0"]), n - 1)):]         # scale to the pattern, older spikes clip
    vmax = max(b[5] for b in inside) or 1
    vx.set_ylim(0, vmax * 1.4)
    vx.set_yticks([])
    for k, (text, a, b, level) in enumerate(d["phases"]):
        top = max(bars[x][5] for x in range(a, b + 1))
        vx.add_patch(Ellipse(((a + b) / 2, top / 2), b - a + 2.4, top * 1.25, facecolor="#f3d77a",
                             edgecolor="#8a877e", linewidth=1.2, alpha=0.38, zorder=4))
        vx.text((a + b) / 2, vmax * (1.24 if k % 2 else 1.06), f"{text}: {level}", ha="center",
                va="bottom", fontsize=10.5, fontweight="bold", color=INK, zorder=5,
                bbox={"boxstyle": "round,pad=0.15", "fc": BG, "ec": "none", "alpha": 0.75})
    every = max(1, (n - x0) // 10)                           # about ten date labels
    ticks = list(range(x0, n, every))
    vx.set_xticks(ticks)
    vx.set_xticklabels([datetime.fromtimestamp(bars[i][0], TZ).strftime("%d/%m %H:%M") for i in ticks],
                       fontsize=10)
    fig.suptitle(d["title"], fontsize=24, fontweight="bold", y=0.975, color=INK)
    fig.text(0.5, 0.915, d["subtitle"], ha="center", fontsize=14.5, fontweight="bold", color=ACCENT)
    fig.text(0.5, 0.885, d["note"], ha="center", fontsize=12, style="italic", color="#55524b")
    marks = [("✓ " if ok else "✗ ") + text for ok, text in d["checks"]]
    half = (len(marks) + 1) // 2 if len(marks) > 3 else len(marks)
    for k, row in enumerate((marks[:half], marks[half:])):   # price and volume rules, two rows
        fig.text(0.5, 0.858 - k * 0.024, "    ".join(row), ha="center", fontsize=11, color=INK)
    fig.text(0.5, 0.02, d["footer"], ha="center", fontsize=9.5, color=MUTED)
    fig.subplots_adjust(left=0.03, right=0.93, top=0.815, bottom=0.07)
    fig.savefig(path, dpi=110, facecolor=BG)
    plt.close(fig)
    return path


def render(d, path):
    """Draw the chart described by `d` (built by kvbot.chart_data) into a PNG file."""
    bars, n = d["bars"], len(d["bars"])
    news = d.get("news", [])
    pad = max([PAD] + [int(e["x1"]) + 3 - n for e in news])  # room for coming news
    fig, (ax, vx) = plt.subplots(2, 1, figsize=(16, 10), sharex=True, facecolor=BG,
                                 gridspec_kw={"height_ratios": [4, 1.3], "hspace": 0.04})
    for a in (ax, vx):
        a.set_facecolor(BG)
        for side in ("top", "left", "bottom"):
            a.spines[side].set_visible(False)
        a.spines["right"].set_color(MUTED)
        a.yaxis.tick_right()

    candles(ax, bars)
    lows, highs = [b[3] for b in bars], [b[2] for b in bars]
    lo, hi = min(lows), max(highs)
    for z in d["zones"]:
        lo, hi = min(lo, z["lo"]), max(hi, z["hi"])
    for k in ("entry", "sl", "tp"):
        if d.get(k) is not None:
            lo, hi = min(lo, d[k]), max(hi, d[k])
    span = hi - lo
    ax.set_ylim(lo - span * 0.06, hi + span * 0.04)
    ax.set_xlim(-1, n + pad)

    # Key Volume zones, drawn from their candle to the right edge
    prev_y, col_x = None, 0
    for z in sorted(d["zones"], key=lambda z: z["hi"]):
        x0 = max(z["x"], 0) - 0.5
        ax.add_patch(Rectangle((x0, z["lo"]), n + pad - x0, z["hi"] - z["lo"], facecolor=ZONE,
                               edgecolor=ZONE_EDGE, alpha=0.3 if z.get("used") else 0.65,
                               linewidth=1, zorder=2))
        near = prev_y is not None and z["hi"] - prev_y < span * 0.035
        col_x = (col_x + 1) % 3 if near else 0               # close labels step to the left
        prev_y = z["hi"]
        ax.text(n + pad - 1 - col_x * 19, z["hi"], f"Key Volume {num(z['lo'])}–{num(z['hi'])}",
                ha="right", va="bottom", fontsize=9.5, color=ACCENT, fontweight="bold", zorder=5)

    # last price
    price = bars[-1][4]
    ax.axhline(price, color=MUTED, linewidth=0.9, linestyle=":", zorder=1)
    ax.annotate(num(price), xy=(1, price), xycoords=("axes fraction", "data"), xytext=(4, 0),
                textcoords="offset points", va="center", fontsize=11, fontweight="bold",
                color="white", bbox={"boxstyle": "square,pad=0.35", "fc": "black", "ec": "black"})

    # open signal: entry, stop, target and the SFP candle
    for k, label, col in (("entry", "Entry", ACCENT), ("sl", "SL", "#c0392b"), ("tp", "TP", UP)):
        if d.get(k) is not None:
            ax.axhline(d[k], color=col, linewidth=1.3, linestyle="--", zorder=4)
            ax.text(1, d[k], f"{label} {num(d[k])} ", ha="left", va="bottom", fontsize=10,
                    color=col, fontweight="bold")
    if d.get("sfp_x") is not None and 0 <= d["sfp_x"] < n:
        x = d["sfp_x"]
        top = d["side"] == "short"
        y = bars[x][2] if top else bars[x][3]
        ax.annotate("SFP", xy=(x, y), xytext=(0, 34 if top else -34), textcoords="offset points",
                    ha="center", va="center", fontsize=10, fontweight="bold", color=ACCENT,
                    bbox={"boxstyle": "round,pad=0.3", "fc": BG, "ec": ACCENT},
                    arrowprops={"arrowstyle": "-", "color": ACCENT})
    high_side = (price - lo) < span / 2                      # put it away from the last candles
    y0, y1 = ax.get_ylim()
    busy = [(z["hi"] - y0) / (y1 - y0) for z in d["zones"]]  # zone labels sit at these heights
    if any(f > 0.86 for f in busy) if high_side else any(f < 0.12 for f in busy):
        other = any(f < 0.12 for f in busy) if high_side else any(f > 0.86 for f in busy)
        high_side = high_side if other else not high_side    # move to the free corner
    ax.text(0.985, 0.95 if high_side else 0.04, d["status"], transform=ax.transAxes, ha="right",
            va="top" if high_side else "bottom", fontsize=20, fontweight="bold", color=MUTED)

    # news quiet windows: shaded band, release time as a dashed line
    for e in news:
        for a in (ax, vx):
            a.axvspan(max(e["x0"], -1), e["x1"], color=NEWS, alpha=0.09, linewidth=0, zorder=0)
            a.axvline(e["x"], color=NEWS, linewidth=1.2, linestyle="--", zorder=1)
        vx.text(e["x"], 0.97, e["label"], transform=vx.get_xaxis_transform(), ha="center",
                va="top", fontsize=9.5, fontweight="bold", color=NEWS,
                bbox={"boxstyle": "round,pad=0.25", "fc": BG, "ec": NEWS})

    # volume panel
    kv = d["kv"]
    for i, (t, o, h, l, c, v) in enumerate(bars):
        up = c >= o
        if i in kv:
            col = "#e08a3c" if up else DOWN
            ax.axvline(i, color="#b9c2ae", linewidth=0.8, zorder=0)
        else:
            col = "#ecb98a" if up else "#85827b"
        vx.bar(i, v, width=0.76, color=col)
    vmax = max(b[5] for b in bars) or 1
    for step, i in enumerate(sorted(kv)):
        y = bars[i][5] + vmax * (0.04 + 0.11 * (step % 3))       # stagger neighbours
        vx.text(i, y, f"{num(kv[i], 1)}x", ha="center", va="bottom", fontsize=8.5,
                fontweight="bold", color="#1f5c45")
    vx.set_ylim(0, vmax * 1.4)
    vx.set_yticks([])
    ax.yaxis.set_major_formatter(lambda y, _: num(y))
    ax.tick_params(axis="y", labelsize=12)
    ax.tick_params(axis="x", length=0)

    # time axis: a tick every 6 hours, UTC+7
    ticks, labels = [], []
    for i in range(n + pad):
        t = datetime.fromtimestamp(bars[0][0] + i * 900, TZ)
        if t.minute == 0 and t.hour % 6 == 0:
            ticks.append(i)
            labels.append(t.strftime("%d/%m %H:%M"))
    vx.set_xticks(ticks)
    vx.set_xticklabels(labels, fontsize=10.5)

    fig.suptitle(d["title"], fontsize=24, fontweight="bold", y=0.975, color="#1c1c1c")
    fig.text(0.5, 0.917, d["subtitle"], ha="center", fontsize=14.5, fontweight="bold", color=ACCENT)
    if d.get("note"):
        fig.text(0.5, 0.889, d["note"], ha="center", fontsize=12.5, style="italic", color="#55524b")
    fig.text(0.5, 0.022, d["footer"], ha="center", fontsize=9.5, color=MUTED)
    fig.subplots_adjust(left=0.035, right=0.93, top=0.86, bottom=0.075)
    fig.savefig(path, dpi=110, facecolor=BG)
    plt.close(fig)
    return path


D_BG, D_INK, D_GRID, D_UP, D_DOWN = "#0b0d10", "#d1d4dc", "#1c2027", "#26a69a", "#ef5350"
D_WIN, D_LOSS, D_PATH, D_RSI, D_EMA = "#0f4f3f", "#5a1a1f", "#f5e342", "#7e57c2", "#f0b90b"


def render_position(d, path):
    """Dark position chart: candles, volume, RSI, and the long/short box right of the last candle."""
    bars, n, long = d["bars"], len(d["bars"]), d["side"] == "long"
    pad = max(24, n // 4)
    fig, (ax, rx) = plt.subplots(2, 1, figsize=(14, 9), sharex=True, facecolor=D_BG,
                                 gridspec_kw={"height_ratios": [5, 1], "hspace": 0.03})
    for a in (ax, rx):
        a.set_facecolor(D_BG)
        for side in a.spines.values():
            side.set_color(D_GRID)
        a.yaxis.tick_right()
        a.tick_params(colors=D_INK, labelsize=11, length=0)
    for i, (t, o, h, l, c, v) in enumerate(bars):
        col = D_UP if c >= o else D_DOWN
        ax.vlines(i, l, h, color=col, linewidth=0.9, zorder=3)
        ax.add_patch(Rectangle((i - 0.36, min(o, c)), 0.72, max(abs(c - o), (h - l) * 0.01 or 1e-9),
                               facecolor=col, edgecolor=col, linewidth=0.4, zorder=4))
    entry, sl, tgt = d["entry"], d["sl"], d["target"]
    ys = [sl, tgt] + [m[0] for m in d.get("marks", [])]
    lo, hi = min([b[3] for b in bars] + ys), max([b[2] for b in bars] + ys)
    span = hi - lo
    ax.set_ylim(lo - span * 0.22, hi + span * 0.06)            # room below for the volume bars
    ax.set_xlim(-1, n + pad)
    ema = [(i, e) for i, e in enumerate(d["ema"]) if e is not None]
    if ema:
        ax.plot(*zip(*ema), color=D_EMA, linewidth=1.1, zorder=2)
        y = min(max(ema[-1][1], lo), hi)                        # label stays inside the panel
        ax.text(ema[-1][0] + 1, y, "EMA200" + ("" if y == ema[-1][1] else f" {num(ema[-1][1], d['digits'])}"),
                color=D_EMA, fontsize=9.5, va="center")

    # the position box: reward above the entry for a long, below for a short
    later = "box_x" in d                                        # an update: the box starts at the entry
    x0 = d["box_x"] if later else n + 1
    w, see = n + pad - 3 - x0, 0.4 if later else 0.85
    ax.add_patch(Rectangle((x0, min(entry, tgt)), w, abs(tgt - entry), facecolor=D_WIN, alpha=see, zorder=2))
    ax.add_patch(Rectangle((x0, min(entry, sl)), w, abs(sl - entry), alpha=see + 0.05, zorder=2,
                           facecolor=D_WIN if d.get("locked") else D_LOSS))
    ax.hlines(entry, x0, x0 + w, color=D_INK, linewidth=1, zorder=5)
    if not later:
        ax.annotate("", xy=(x0 + w * 0.72, tgt), xytext=(x0 + w * 0.12, entry), zorder=6,
                    arrowprops={"arrowstyle": "->", "color": D_PATH, "linewidth": 2.2, "mutation_scale": 22})
    for y, text, kind in d.get("marks", []):                    # first stop, exit price
        col = D_PATH if kind == "exit" else "#9598a1"
        ax.hlines(y, x0, x0 + w, color=col, linewidth=1.3, linestyle="--", zorder=5)
        ax.text(x0 + w, y, text, color=col, fontsize=11, fontweight="bold", ha="right", va="bottom",
                zorder=7, bbox={"boxstyle": "square,pad=0.25", "fc": D_BG, "ec": "none", "alpha": 0.8})
    for y, text, col, va in ((tgt, d["target_text"], D_UP, "bottom" if long else "top"),
                             (sl, d["sl_text"], D_DOWN, "top" if long else "bottom")):
        ax.text(x0 + w, y, text, color=col, fontsize=11, fontweight="bold", ha="right", va=va,
                zorder=7, bbox={"boxstyle": "square,pad=0.25", "fc": D_BG, "ec": "none", "alpha": 0.8 if text else 0})
    ax.text(x0 - 1, entry, f"{d.get('entry_text', 'Entry')} {num(entry, d['digits'])} ", color=D_INK, fontsize=11,
            fontweight="bold", ha="right", va="center", zorder=7,
            bbox={"boxstyle": "square,pad=0.2", "fc": D_BG, "ec": "none", "alpha": 0.8})
    price = bars[-1][4]
    ax.axhline(price, color="#5d606b", linewidth=0.8, linestyle=":", zorder=1)
    ax.annotate(num(price, d["digits"]), xy=(1, price), xycoords=("axes fraction", "data"),
                xytext=(4, 0), textcoords="offset points", va="center", fontsize=11, fontweight="bold",
                color="white", bbox={"boxstyle": "square,pad=0.35", "fc": D_UP if long else D_DOWN,
                                     "ec": "none"})
    ax.text(0.42, 0.56, d["mark"], transform=ax.transAxes, ha="center", va="center", fontsize=58,
            fontweight="bold", color="#ffffff", alpha=0.07, zorder=0)
    ax.yaxis.set_major_formatter(lambda y, _: num(y, d["digits"]))
    ax.grid(color=D_GRID, linewidth=0.5, zorder=0)

    vx = ax.inset_axes([0, 0, 1, 0.16], sharex=ax, zorder=1)    # volume along the bottom
    vx.bar(range(n), [b[5] for b in bars], width=0.72, alpha=0.55,
           color=[D_UP if b[4] >= b[1] else D_DOWN for b in bars])
    vx.set_ylim(0, (max(b[5] for b in bars) or 1) * 1.05)
    vx.patch.set_alpha(0)
    vx.axis("off")

    rsi = [(i, r) for i, r in enumerate(d["rsi"]) if r is not None]
    rx.plot(*zip(*rsi), color=D_RSI, linewidth=1.2)
    rx.axhspan(40, 60, color=D_RSI, alpha=0.10, linewidth=0)
    for y in (40, 60):
        rx.axhline(y, color="#5d606b", linewidth=0.8, linestyle="--")
    rx.set_ylim(10, 90)
    rx.set_yticks([40, 60])
    rx.text(0.005, 0.86, f"RSI(14) {rsi[-1][1]:.0f}", transform=rx.transAxes, color=D_RSI, fontsize=10.5,
            fontweight="bold", va="top")
    ticks, labels, day = [], [], None
    for i in range(n + pad):
        t = datetime.fromtimestamp(bars[0][0] + i * d["step"], TZ)
        if t.date() != day and t.day % 2 == 0:
            ticks.append(i)
            labels.append(t.strftime("%d/%m"))
        day = t.date()
    rx.set_xticks(ticks)
    rx.set_xticklabels(labels)
    fig.text(0.035, 0.955, d["title"], fontsize=19, fontweight="bold", color=D_INK)
    fig.text(0.035, 0.925, d["subtitle"], fontsize=12, color="#9598a1")
    fig.text(0.035, 0.018, d["footer"], fontsize=9, color="#6b6f7a")
    fig.subplots_adjust(left=0.035, right=0.93, top=0.905, bottom=0.07)
    fig.savefig(path, dpi=110, facecolor=D_BG)
    plt.close(fig)
    return path


def render_waves(d, path):
    """Dark chart of an Elliott count: candles, the labelled swings, invalidation and target."""
    bars, n = d["bars"], len(d["bars"])
    pad = max(10, n // 7)
    fig, ax = plt.subplots(figsize=(14, 8.4), facecolor=D_BG)
    ax.set_facecolor(D_BG)
    for side in ax.spines.values():
        side.set_color(D_GRID)
    ax.yaxis.tick_right()
    ax.tick_params(colors=D_INK, labelsize=11, length=0)
    for i, (t, o, h, l, c, v) in enumerate(bars):
        col = D_UP if c >= o else D_DOWN
        ax.vlines(i, l, h, color=col, linewidth=0.9, zorder=3)
        ax.add_patch(Rectangle((i - 0.36, min(o, c)), 0.72, max(abs(c - o), (h - l) * 0.01 or 1e-9),
                               facecolor=col, edgecolor=col, linewidth=0.4, zorder=4))
    levels = [y for y in (d["invalidation"], d["target"]) if y]
    lo, hi = min(b[3] for b in bars), max(b[2] for b in bars)
    levels = [y for y in levels if lo - (hi - lo) <= y <= hi + (hi - lo)]      # far ones: text only
    paths, zone = d.get("paths") or [], d.get("zone")
    if zone and not (lo - (hi - lo) <= zone[0] and zone[1] <= hi + (hi - lo)):
        zone = None                                               # far away: caption only
    levels += list(zone[:2]) if zone else []
    ahead = [p["price"] for _, pts, _ in paths for p in pts]
    lo, hi = min([lo] + levels + ahead), max([hi] + levels + ahead)
    span = hi - lo
    end = n + max(pad, max((p["bars"] for _, pts, _ in paths for p in pts), default=0) + 8)
    if d.get("log") and lo > 0:                                   # long histories: equal % moves look equal
        ax.set_yscale("log")
        ax.set_ylim(lo / (hi / lo) ** 0.10, hi * (hi / lo) ** 0.12)
        ax.yaxis.set_major_locator(LogLocator(base=10, subs=(1, 2, 5)))
        ax.yaxis.set_minor_formatter(NullFormatter())
    else:
        ax.set_ylim(lo - span * 0.10, hi + span * 0.12)
    ax.set_xlim(-1, end)
    looks = {"solid": ("#e040fb", 2.4, "-"), "dash": ("#e040fb", 1.2, "--"), "trend": ("#4c8dff", 1.6, "-"),
             "resist": (D_DOWN, 1.6, "-"), "support": (D_UP, 1.6, "-")}
    for pat in d.get("patterns") or []:                           # chart patterns in purple
        for style, pts in pat["lines"]:
            col, width, dash = looks[style]
            ax.plot([x for x, _ in pts], [y for _, y in pts], color=col, linewidth=width, linestyle=dash,
                    zorder=5)
        for x, y, text, above in pat["labels"]:
            edge = x >= n - 1                                     # line names sit at the right end
            ax.annotate(text, xy=(x, y), xytext=(6 if edge else 0, 0 if edge else 9 if above else -26),
                        textcoords="offset points", ha="left" if edge else "center", va="center",
                        fontsize=11, fontweight="bold", color="#e040fb", zorder=7)
    if zone:
        ax.axhspan(zone[0], zone[1], color=D_UP, alpha=0.16, zorder=1)
        ax.text(0.5, zone[1], f"{zone[2]} {num(zone[0], d['digits'])} – {num(zone[1], d['digits'])}",
                color=D_UP, fontsize=11, fontweight="bold", ha="left", va="bottom", zorder=7)
    if paths:
        ax.axvspan(n - 0.5, end, color="#ffffff", alpha=0.025, zorder=0)
    for name, pts, alt in paths:                                  # main solid, alternate dashed
        col = "#ff9f43" if alt else "#4c8dff"
        xs, ys = [n - 1] + [n - 1 + p["bars"] for p in pts], [bars[-1][4]] + [p["price"] for p in pts]
        ax.plot(xs[:-1], ys[:-1], color=col, linewidth=1.7, linestyle="--" if alt else "-", zorder=6)
        ax.plot([], [], color=col, linewidth=1.7, linestyle="--" if alt else "-", label=name)
        ax.annotate("", xy=(xs[-1], ys[-1]), xytext=(xs[-2], ys[-2]), zorder=6, arrowprops={
            "arrowstyle": "->", "color": col, "linewidth": 1.7, "linestyle": "--" if alt else "-"})
        for i, p in enumerate(pts):
            if p["label"]:
                ax.annotate(p["label"], xy=(xs[i + 1], ys[i + 1]), ha="center", va="center", fontsize=12,
                            xytext=(0, 14 if ys[i + 1] >= ys[i] else -14), textcoords="offset points",
                            fontweight="bold", color=col, zorder=7,
                            bbox={"boxstyle": "circle,pad=0.25", "fc": D_BG, "ec": col, "linewidth": 1.3})
    if paths:
        ax.legend(loc="upper left", fontsize=11, facecolor=D_BG, edgecolor=D_GRID, labelcolor=D_INK)
    w = d["waves"]
    ax.plot([p["x"] for p in w], [p["price"] for p in w], color=D_PATH, linewidth=1.8, zorder=5)
    ax.plot([w[-1]["x"], n - 1], [w[-1]["price"], bars[-1][4]], color=D_PATH, linewidth=1.4,
            linestyle=":", zorder=5)
    for p in w:
        high = p["kind"] == "H"
        ax.annotate(p["label"], xy=(p["x"], p["price"]), xytext=(0, 13 if high else -13),
                    textcoords="offset points", ha="center", va="center", fontsize=13, fontweight="bold",
                    color=D_BG, zorder=7, bbox={"boxstyle": "circle,pad=0.25", "fc": D_PATH, "ec": "none"})
    for y, name, col in ((d["invalidation"], d["names"][0], D_DOWN), (d["target"], d["names"][1], D_UP)):
        if y and y in levels:
            ax.axhline(y, color=col, linewidth=1.1, linestyle="--", zorder=2)
            ax.text(end - 0.5, y, f"{name} {num(y, d['digits'])} ", color=col, fontsize=11,
                    fontweight="bold", ha="right", va="bottom", zorder=7)
    price = bars[-1][4]
    ax.axhline(price, color="#5d606b", linewidth=0.8, linestyle=":", zorder=1)
    ax.annotate(num(price, d["digits"]), xy=(1, price), xycoords=("axes fraction", "data"),
                xytext=(4, 0), textcoords="offset points", va="center", fontsize=11, fontweight="bold",
                color="white", bbox={"boxstyle": "square,pad=0.35", "fc": D_UP if d["up"] else D_DOWN,
                                     "ec": "none"})
    ax.text(0.45, 0.5, d["mark"], transform=ax.transAxes, ha="center", va="center", fontsize=58,
            fontweight="bold", color="#ffffff", alpha=0.07, zorder=0)
    ax.yaxis.set_major_formatter(lambda y, _: num(y, d["digits"]))
    ax.grid(color=D_GRID, linewidth=0.5, zorder=0)
    ticks, labels, month = [], [], None
    for i in range(end):
        t = datetime.fromtimestamp(bars[0][0] + i * d["step"], TZ)
        if (t.year, t.month) != month and i:
            ticks.append(i)
            labels.append(t.strftime("%b %y"))
        month = (t.year, t.month)
    keep = max(1, len(ticks) // 12)
    ax.set_xticks(ticks[::keep])
    ax.set_xticklabels(labels[::keep])
    fig.text(0.035, 0.95, d["title"], fontsize=19, fontweight="bold", color=D_INK)
    fig.text(0.035, 0.915, d["subtitle"], fontsize=12, color="#9598a1")
    fig.text(0.035, 0.018, d["footer"], fontsize=9, color="#6b6f7a")
    fig.subplots_adjust(left=0.035, right=0.93, top=0.895, bottom=0.07)
    fig.savefig(path, dpi=110, facecolor=D_BG)
    plt.close(fig)
    return path

