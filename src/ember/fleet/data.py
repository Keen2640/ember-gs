"""Load (and cache) everything the fleet simulator needs for a set of years.

Per year: ERCOT real-time and day-ahead prices for one load zone (public MIS
archives, no key) and EIA-930 hourly ERCOT demand (free EIA_API_KEY). Every
file is cached under ``data/`` so a rerun is offline.
"""

from __future__ import annotations

import os
import sys

import numpy as np

from ..grid.ercot import PriceSeries, concat, download_dam_year, download_year
from .run import GridData


def _cached(path: str, fetch):
    if os.path.exists(path):
        return PriceSeries.load(path)
    print(f"downloading {os.path.basename(path)}...", file=sys.stderr)
    s = fetch()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    s.save(path)
    return s


def prices(years: list[int], zone: str = "LZ_NORTH", data_dir: str = "data") -> tuple[PriceSeries, PriceSeries]:
    rt = [_cached(os.path.join(data_dir, f"ercot_{zone}_{y}.npz"), lambda y=y: download_year(y, zone)) for y in years]
    dam = [_cached(os.path.join(data_dir, f"ercot_dam_{zone}_{y}.npz"), lambda y=y: download_dam_year(y, zone))
           for y in years]
    return concat(rt), concat(dam)


def demand(years: list[int], data_dir: str = "data") -> tuple[np.ndarray, np.ndarray]:
    """Hourly ERCOT demand (start_utc, MW) covering the given years, plus a day either side."""
    ts, mw = [], []
    for y in years:
        path = os.path.join(data_dir, f"eia_ERCO_demand_{y}.npz")
        if not os.path.exists(path):
            legacy = os.path.join(data_dir, "eia_ERCO_demand_2024_2025.npz")  # earlier combined cache
            lo, hi = np.datetime64(f"{y - 1}-12-31T00:00"), np.datetime64(f"{y + 1}-01-02T00:00")
            if y in (2024, 2025) and os.path.exists(legacy):
                d = np.load(legacy)
                m = (d["start_utc"] >= lo) & (d["start_utc"] < hi)
                t, v = d["start_utc"][m], d["mw"][m]
            else:
                from ..grid.eia import fetch_demand

                print(f"downloading EIA demand {y}...", file=sys.stderr)
                rows = fetch_demand(start=f"{y - 1}-12-31T00", end=f"{y + 1}-01-02T00")
                t = np.array([np.datetime64(r[0].replace(tzinfo=None), "s") for r in rows])
                v = np.array([r[1] for r in rows])
            os.makedirs(data_dir, exist_ok=True)
            np.savez_compressed(path, start_utc=t, mw=v)
        d = np.load(path)
        ts.append(d["start_utc"])
        mw.append(d["mw"])
    t = np.concatenate(ts)
    v = np.concatenate(mw)
    t, idx = np.unique(t, return_index=True)  # overlapping edge days
    return t, v[idx]


def renewables(years: list[int], data_dir: str = "data") -> tuple[np.ndarray, np.ndarray]:
    """Hourly ERCOT solar + wind generation (start_utc, MW) from EIA-930, cached per year."""
    ts, mw = [], []
    for y in years:
        path = os.path.join(data_dir, f"eia_ERCO_solar_wind_{y}.npz")
        if not os.path.exists(path):
            from ..grid.eia import fetch_fuel_mix

            print(f"downloading EIA solar + wind {y}...", file=sys.stderr)
            rows = fetch_fuel_mix(start=f"{y - 1}-12-31T00", end=f"{y + 1}-01-02T00", fuel_types=("SUN", "WND"))
            total: dict[np.datetime64, float] = {}
            for t, _fuel, v in rows:
                k = np.datetime64(t.replace(tzinfo=None), "s")
                total[k] = total.get(k, 0.0) + v
            keys = sorted(total)
            os.makedirs(data_dir, exist_ok=True)
            np.savez_compressed(path, start_utc=np.array(keys), mw=np.array([total[k] for k in keys]))
        d = np.load(path)
        ts.append(d["start_utc"])
        mw.append(d["mw"])
    t = np.concatenate(ts)
    v = np.concatenate(mw)
    t, idx = np.unique(t, return_index=True)
    return t, v[idx]


def grid_data(years: list[int], zone: str = "LZ_NORTH", data_dir: str = "data", net_load: bool = False) -> GridData:
    """Prices + demand for the years; with net_load=True also solar + wind, so stress = demand - renewables."""
    rt, dam = prices(years, zone, data_dir)
    t, mw = demand(years, data_dir)
    renew = renewables(years, data_dir) if net_load else None
    return GridData.build(rt, dam, t, mw, renew)
