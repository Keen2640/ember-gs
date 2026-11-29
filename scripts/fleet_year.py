"""Simulate a fleet on every night of a year and save per-night metrics (results/fleet_<year>.json)."""

import argparse
import json
import os
import time
from dataclasses import asdict
from datetime import date

import numpy as np

from ember.fleet import run, sim
from ember.grid.ercot import PriceSeries, concat

p = argparse.ArgumentParser()
p.add_argument("--year", type=int, default=2025)
p.add_argument("--cars", type=float, default=1_000_000)
p.add_argument("--sim-cars", type=int, default=4000)
p.add_argument("--k", type=float, default=1.14, help="$/MWh per GW price impact (estimated on 2024)")
p.add_argument("--out", default=None)
a = p.parse_args()

L = lambda n: PriceSeries.load(f"data/{n}.npz")
ys = (a.year - 1, a.year)
rt = concat([L(f"ercot_LZ_NORTH_{y}") for y in ys])
dam = concat([L(f"ercot_dam_LZ_NORTH_{y}") for y in ys])
d = np.load("data/eia_ERCO_demand_2024_2025.npz")
gd = run.GridData.build(rt, dam, d["start_utc"], d["mw"])
cfg = sim.FleetConfig(real_cars=a.cars, sim_cars=a.sim_cars)

results, t0 = [], time.time()
for day in run.daterange(date(a.year, 1, 1), date(a.year, 12, 30)):
    r = run.simulate_night(gd, day, cfg, a.k, seed=day.toordinal())
    if r is not None:
        results.append(r)
print(f"{len(results)} nights in {time.time() - t0:.0f}s, {a.cars:,.0f} EVs, k={a.k}")
print(run.summarize(results))
summer = [r for r in results if r.day.month in (7, 8)]
print(f"\nJuly-August ({len(summer)} nights)")
print(run.summarize(summer))
out = a.out or f"results/fleet_{a.year}_{int(a.cars)}_k{a.k}.json"
os.makedirs(os.path.dirname(out), exist_ok=True)
with open(out, "w") as f:
    json.dump([{"day": r.day.isoformat(), "iterations": r.iterations, "base_peak_gw": r.base_peak_gw,
                "served": r.served, "metrics": {s: asdict(m) for s, m in r.metrics.items()}} for r in results], f)
print("saved", out)
