"""Chart image for kvbot: candles, Key Volume zones, volume panel. Needs matplotlib."""
from datetime import datetime, timedelta, timezone

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt                      # noqa: E402
from matplotlib.patches import Ellipse, Rectangle    # noqa: E402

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
