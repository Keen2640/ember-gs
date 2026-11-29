"""Render the fleet-load chart for one night as a standalone SVG (docs/img/fleet_night.svg).

Line chart, one axis: EV fleet load (GW) over the night for each strategy.
Colors are the first four slots of the validated reference categorical palette
(adjacent-pair CVD checked); every series is also direct-labeled, so identity
never depends on color alone.
"""

import argparse
import os
from datetime import date

import numpy as np

from ember.fleet import run, sim
from ember.grid.ercot import PriceSeries, concat

SERIES = [  # (strategy, label, color): fixed order, never cycled
    ("immediate", "Charge on plug-in", "#257de0"),
    ("timer", "Shared 11 pm timer", "#f47230"),
    ("greedy", "Each car optimizes alone", "#00b894"),
    ("coordinated", "Coordinated", "#f2a600"),
]
TEXT, TEXT2, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"

p = argparse.ArgumentParser()
p.add_argument("--day", default="2025-08-12")
p.add_argument("--cars", type=float, default=1_000_000)
p.add_argument("--k", type=float, default=1.14)
p.add_argument("--out", default="docs/img/fleet_night.svg")
a = p.parse_args()
day = date.fromisoformat(a.day)

L = lambda n: PriceSeries.load(f"data/{n}.npz")
rt = concat([L(f"ercot_LZ_NORTH_{y}") for y in (2024, 2025)])
dam = concat([L(f"ercot_dam_LZ_NORTH_{y}") for y in (2024, 2025)])
d = np.load("data/eia_ERCO_demand_2024_2025.npz")
gd = run.GridData.build(rt, dam, d["start_utc"], d["mw"])
cfg = sim.FleetConfig(real_cars=a.cars, sim_cars=20000)
prof = run.profiles(gd, day, cfg, a.k)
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


out = [(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
       f'font-family="-apple-system, Segoe UI, Helvetica, Arial, sans-serif">'),
       f'<rect width="{W}" height="{H}" fill="{SURFACE}"/>',
       (f'<text x="{ml}" y="28" font-size="17" font-weight="600" fill="{TEXT}">'
       f'EV fleet load on the Texas grid, night of {day:%b %d, %Y}</text>'),
       (f'<text x="{ml}" y="50" font-size="13" fill="{TEXT2}">{a.cars / 1e6:g} million EVs, real ERCOT demand and prices; '
       f'every strategy delivers 100% of each car\'s energy by departure</text>')]
# gridlines + y labels
step = 2 if ymax <= 12 else 4
for v in range(0, int(ymax) + 1, step):
    y = Y(v)
    out.append(f'<line x1="{ml}" x2="{ml + pw}" y1="{y:.1f}" y2="{y:.1f}" stroke="{GRID}" stroke-width="1"/>')
    out.append(f'<text x="{ml - 10}" y="{y + 4:.1f}" font-size="12" fill="{TEXT2}" text-anchor="end">{v}</text>')
out.append(f'<text x="18" y="{mt + ph / 2}" font-size="12" fill="{TEXT2}" transform="rotate(-90 18 {mt + ph / 2})" '
           f'text-anchor="middle">GW of EV charging</text>')
# x labels every 2 hours (horizon starts 15:00 local)
for i in range(0, n, 8):
    hh = (15 + i // 4) % 24
    out.append(f'<text x="{X(i):.1f}" y="{mt + ph + 22}" font-size="12" fill="{TEXT2}" text-anchor="middle">'
               f'{hh % 12 or 12} {"am" if hh < 12 else "pm"}</text>')
out.append(f'<line x1="{ml}" x2="{ml + pw}" y1="{mt + ph}" y2="{mt + ph}" stroke="{TEXT2}" stroke-width="1"/>')
# series
for s, label, color in SERIES:
    pts = " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in enumerate(ev[s]))
    out.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round"/>')
# direct labels at the right, spaced so they never collide, each tied to its peak value
labels = []
for s, label, color in SERIES:
    pk = float(ev[s].max())
    labels.append([Y(pk), s, label, color, pk])
labels.sort()
for k in range(1, len(labels)):
    labels[k][0] = max(labels[k][0], labels[k - 1][0] + 34)
for y, _s, label, color, pk in labels:
    lx = ml + pw + 14
    out.append(f'<rect x="{lx}" y="{y - 9:.1f}" width="10" height="10" rx="2" fill="{color}"/>')
    out.append(f'<text x="{lx + 16}" y="{y:.1f}" font-size="12.5" fill="{TEXT}">{label}</text>')
    out.append(f'<text x="{lx + 16}" y="{y + 15:.1f}" font-size="12" fill="{TEXT2}">peak {pk:.1f} GW</text>')
out.append("</svg>")
os.makedirs(os.path.dirname(a.out), exist_ok=True)
with open(a.out, "w") as f:
    f.write("\n".join(out))
print("wrote", a.out, {s: round(float(v.max()), 2) for s, v in ev.items()})
