"""Estimate how much the ERCOT price moves per GW of extra system demand.

Model: price_h = a_(month, hour) + k * load_h + noise, i.e. a linear slope k
($/MWh per GW) after removing each (month, hour-of-day) mean. The fixed effects
stop the estimate from just learning that afternoons are pricier than nights;
k only uses variation in load *within* the same month and hour.

Two estimates are reported: plain OLS, which scarcity spikes can dominate, and
a robust version with price deviations clipped to +/- clip $/MWh. The fleet
simulator uses the robust slope from an earlier year (no peeking at the test
year), with the OLS value as a sensitivity case.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timezone

import numpy as np

from ..grid.ercot import CENTRAL, PriceSeries


@dataclass
class ImpactEstimate:
    year: int
    n_hours: int
    k_ols: float
    k_robust: float


def _demean_by_group(x: np.ndarray, groups: np.ndarray) -> np.ndarray:
    out = x.astype(float).copy()
    for g in np.unique(groups):
        m = groups == g
        out[m] -= out[m].mean()
    return out


def estimate(
    dam: PriceSeries, load_start_utc: np.ndarray, load_mw: np.ndarray, year: int, clip: float = 50.0
) -> ImpactEstimate:
    """Slope of hourly day-ahead price vs system load (GW) with month x hour fixed effects."""
    price_at = dict(zip(dam.start_utc.tolist(), dam.price))  # hourly price = first 15-min slot of the hour
    load_gw, price, months, hours = [], [], [], []
    for t, mw in zip(load_start_utc, load_mw):
        p = price_at.get(t.astype("datetime64[s]").tolist())
        if p is None:
            continue
        local = t.astype("datetime64[s]").astype(object).replace(tzinfo=timezone.utc).astimezone(CENTRAL)
        if local.year != year:
            continue
        load_gw.append(mw / 1000.0)
        price.append(p)
        months.append(local.month)
        hours.append(local.hour)
    if len(load_gw) < 24 * 30:
        raise ValueError(f"not enough overlapping hours for {year}: {len(load_gw)}")
    g = np.array(months) * 100 + np.array(hours)
    lx = _demean_by_group(np.array(load_gw), g)
    py = _demean_by_group(np.array(price), g)
    denom = float(lx @ lx)
    return ImpactEstimate(
        year=year,
        n_hours=len(lx),
        k_ols=float(lx @ py) / denom,
        k_robust=float(lx @ np.clip(py, -clip, clip)) / denom,
    )
