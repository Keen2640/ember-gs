"""Standalone SVG charts for fleet results (rendered on GitHub, no JS needed).

Colors are the first four slots of a validated categorical palette (adjacent-pair
colorblind separation checked). Three of them sit below 3:1 contrast on white,
so every series is also direct-labeled and identity never depends on color alone.
"""

from __future__ import annotations

from datetime import date

import numpy as np

SERIES = [  # (strategy, label, color): fixed order, never cycled
    ("immediate", "Charge on plug-in", "#257de0"),
    ("timer", "Shared 11 pm timer", "#f47230"),
    ("greedy", "Each car optimizes alone", "#00b894"),
    ("coordinated", "Coordinated", "#f2a600"),
]
TEXT, TEXT2, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"
FONT = "-apple-system, Segoe UI, Helvetica, Arial, sans-serif"


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def night_svg(prof: dict[str, np.ndarray], day: date, cars: float, horizon_start_h: int = 15,
              subtitle: str | None = None) -> str:
    """Line chart of EV fleet load (GW) over one night, one line per strategy."""
    ev = {s: prof[s] - prof["base"] for s, _, _ in SERIES}
    W, H = 860, 440
    ml, mr, mt, mb = 64, 200, 70, 56
    pw, ph = W - ml - mr, H - mt - mb
    n = len(prof["base"])
    ymax = float(np.ceil(max(v.max() for v in ev.values()) + 0.5))

    def X(i):
        return ml + pw * i / (n - 1)

    def Y(v):
        return mt + ph * (1 - v / ymax)

    sub = subtitle or (f"{cars / 1e6:g} million EVs, real ERCOT demand and prices; "
                       "every strategy delivers 100% of each car's energy by departure")
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="{FONT}">',
        f'<rect width="{W}" height="{H}" fill="{SURFACE}"/>',
        (f'<text x="{ml}" y="28" font-size="17" font-weight="600" fill="{TEXT}">'
         f'EV fleet load on the Texas grid, night of {day:%b %d, %Y}</text>'),
        f'<text x="{ml}" y="50" font-size="13" fill="{TEXT2}">{_esc(sub)}</text>',
    ]
    step = 2 if ymax <= 12 else 4
    for v in range(0, int(ymax) + 1, step):
        y = Y(v)
        out.append(f'<line x1="{ml}" x2="{ml + pw}" y1="{y:.1f}" y2="{y:.1f}" stroke="{GRID}" stroke-width="1"/>')
        out.append(f'<text x="{ml - 10}" y="{y + 4:.1f}" font-size="12" fill="{TEXT2}" text-anchor="end">{v}</text>')
    out.append(f'<text x="18" y="{mt + ph / 2}" font-size="12" fill="{TEXT2}" '
               f'transform="rotate(-90 18 {mt + ph / 2})" text-anchor="middle">GW of EV charging</text>')
    for i in range(0, n, 8):
        hh = (horizon_start_h + i // 4) % 24
        out.append(f'<text x="{X(i):.1f}" y="{mt + ph + 22}" font-size="12" fill="{TEXT2}" text-anchor="middle">'
                   f'{hh % 12 or 12} {"am" if hh < 12 else "pm"}</text>')
    out.append(f'<line x1="{ml}" x2="{ml + pw}" y1="{mt + ph}" y2="{mt + ph}" stroke="{TEXT2}" stroke-width="1"/>')
    for s, _label, color in SERIES:
        pts = " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in enumerate(ev[s]))
        out.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round"/>')
    labels = sorted([Y(float(ev[s].max())), label, color, float(ev[s].max())] for s, label, color in SERIES)
    for k in range(1, len(labels)):
        labels[k][0] = max(labels[k][0], labels[k - 1][0] + 34)
    for y, label, color, pk in labels:
        lx = ml + pw + 14
        out.append(f'<rect x="{lx}" y="{y - 9:.1f}" width="10" height="10" rx="2" fill="{color}"/>')
        out.append(f'<text x="{lx + 16}" y="{y:.1f}" font-size="12.5" fill="{TEXT}">{_esc(label)}</text>')
        out.append(f'<text x="{lx + 16}" y="{y + 15:.1f}" font-size="12" fill="{TEXT2}">peak {pk:.1f} GW</text>')
    out.append("</svg>")
    return "\n".join(out)


def bars_svg(title: str, subtitle: str, metrics: list[tuple[str, str, dict[str, float]]]) -> str:
    """Small multiples: one horizontal bar panel per metric, the same four strategies in every panel.

    metrics: [(panel title, unit suffix, {strategy: value})]. Each panel has its own
    scale (no dual axes); values are printed at the bar ends in text color.
    """
    panel_w, bar_h, gap = 400, 18, 8
    label_w, pad = 170, 24
    rows = len(SERIES)
    panel_h = 34 + rows * (bar_h + gap)
    cols = 2
    W = 2 * pad + cols * panel_w + (cols - 1) * 24
    nrows = (len(metrics) + cols - 1) // cols
    H = 76 + nrows * (panel_h + 22) + 10
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="{FONT}">',
        f'<rect width="{W}" height="{H}" fill="{SURFACE}"/>',
        f'<text x="{pad}" y="30" font-size="17" font-weight="600" fill="{TEXT}">{_esc(title)}</text>',
        f'<text x="{pad}" y="52" font-size="13" fill="{TEXT2}">{_esc(subtitle)}</text>',
    ]
    for m, (ptitle, unit, values) in enumerate(metrics):
        x0 = pad + (m % cols) * (panel_w + 24)
        y0 = 76 + (m // cols) * (panel_h + 22)
        out.append(f'<text x="{x0}" y="{y0 + 14}" font-size="13" font-weight="600" fill="{TEXT}">{_esc(ptitle)}</text>')
        vmax = max(values.values()) or 1.0
        span = panel_w - label_w - 64
        for r, (s, label, color) in enumerate(SERIES):
            y = y0 + 28 + r * (bar_h + gap)
            v = values[s]
            w = max(2.0, span * v / vmax)
            out.append(f'<text x="{x0}" y="{y + 13}" font-size="12" fill="{TEXT2}">{_esc(label)}</text>')
            out.append(f'<rect x="{x0 + label_w}" y="{y}" width="{w:.1f}" height="{bar_h}" rx="4" fill="{color}"/>')
            out.append(f'<text x="{x0 + label_w + w + 6:.1f}" y="{y + 13}" font-size="12" fill="{TEXT}">'
                       f'{v:.2f}{_esc(unit)}</text>')
    out.append("</svg>")
    return "\n".join(out)
