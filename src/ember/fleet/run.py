"""Run fleet strategies over real ERCOT nights."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

import numpy as np

from ..charging import forecast as fc
from ..grid.ercot import CENTRAL, PriceSeries
from . import sim

HORIZON_START = time(15, 0)  # local
N_SLOTS = 80  # 20 hours: 15:00 -> 11:00 next day
STRATEGIES = ("immediate", "timer", "greedy", "coordinated")


def _hourly_to_grid(g: fc.Grid, start_utc: np.ndarray, mw: np.ndarray) -> np.ndarray:
    out = np.full(len(g.rt), np.nan)
    idx = ((start_utc - g.t0) / np.timedelta64(15, "m")).astype(int)
    for k in range(4):
        j = idx + k
        ok = (j >= 0) & (j < len(out))
        out[j[ok]] = mw[ok] / 1000.0
    return out


@dataclass
class GridData:
    grid: fc.Grid  # real-time + day-ahead on a 15-min grid
    load_gw: np.ndarray  # same grid, system demand in GW (hourly, step-expanded)
    net_gw: np.ndarray | None = None  # demand minus solar and wind, if loaded

    @classmethod
    def build(cls, rt: PriceSeries, dam: PriceSeries, load_start_utc: np.ndarray, load_mw: np.ndarray,
              renewables: tuple[np.ndarray, np.ndarray] | None = None) -> GridData:
        g = fc.Grid.build(rt, dam)
        load = _hourly_to_grid(g, load_start_utc, load_mw)
        net = None
        if renewables is not None:
            net = load - _hourly_to_grid(g, renewables[0], renewables[1])
        return cls(g, load, net)


@dataclass
class NightResult:
    day: date
    metrics: dict[str, sim.NightMetrics]
    served: dict[str, float]
    iterations: int
    base_peak_gw: float


def night_window(gd: GridData, day: date) -> tuple[int, int] | None:
    start = datetime.combine(day, HORIZON_START, tzinfo=CENTRAL).astimezone(timezone.utc)
    a = gd.grid.slot(start)
    b = a + N_SLOTS
    if a < 0 or b > len(gd.load_gw):
        return None
    for arr in (gd.grid.rt[a:b], gd.grid.dam[a:b], gd.load_gw[a:b]):
        if np.isnan(arr).any():
            return None
    return a, b


def simulate_night(gd: GridData, day: date, cfg: sim.FleetConfig, k_per_gw: float, seed: int = 0) -> NightResult | None:
    w = night_window(gd, day)
    if w is None:
        return None
    a, b = w
    base, dam, rt = gd.load_gw[a:b], gd.grid.dam[a:b], gd.grid.rt[a:b]
    rng = np.random.default_rng(seed)
    fleet = sim.make_fleet(cfg, HORIZON_START.hour + HORIZON_START.minute / 60, N_SLOTS, rng)
    timer_slot = round((cfg.timer_start_h - HORIZON_START.hour) / sim.SLOT_H)
    xs = {
        "immediate": sim.immediate(fleet),
        "timer": sim.timer(fleet, timer_slot),
        "greedy": sim.greedy(fleet, dam),
    }
    xs["coordinated"], trace = sim.coordinated(fleet, dam, k_per_gw, start=xs["greedy"])
    net = gd.net_gw[a:b] if gd.net_gw is not None and not np.isnan(gd.net_gw[a:b]).any() else None
    return NightResult(
        day=day,
        metrics={s: sim.evaluate(x, fleet, base, rt, k_per_gw, net_gw=net) for s, x in xs.items()},
        served={s: sim.served(x, fleet) for s, x in xs.items()},
        iterations=trace.iterations,
        base_peak_gw=float(base.max()),
    )


def profiles(gd: GridData, day: date, cfg: sim.FleetConfig, k_per_gw: float, seed: int = 0) -> dict[str, np.ndarray]:
    """Base load and each strategy's total load (GW) for one night, for plotting."""
    a, b = night_window(gd, day)
    base, dam = gd.load_gw[a:b], gd.grid.dam[a:b]
    fleet = sim.make_fleet(cfg, HORIZON_START.hour, N_SLOTS, np.random.default_rng(seed))
    w = fleet.scale * sim.KWH_SLOT_TO_GW
    timer_slot = round((cfg.timer_start_h - HORIZON_START.hour) / sim.SLOT_H)
    xs = {"immediate": sim.immediate(fleet), "timer": sim.timer(fleet, timer_slot), "greedy": sim.greedy(fleet, dam)}
    xs["coordinated"], _ = sim.coordinated(fleet, dam, k_per_gw, start=xs["greedy"])
    out = {"base": base.copy(), "dam": dam.copy()}
    for s, x in xs.items():
        out[s] = base + x.sum(axis=0) * w
    return out


def summarize(results: list[NightResult]) -> str:
    hdr = (f"{'strategy':<12} {'EV peak GW':>10} {'worst':>6} {'EV ramp GW/15m':>15} {'worst':>6} "
           f"{'sys peak +GW':>12} {'worst':>6} {'EV ¢/kWh':>9} {'served':>7}")
    lines = [hdr]
    for s in STRATEGIES:
        m = [r.metrics[s] for r in results]
        cost = sum(x.cost_usd for x in m)
        energy = sum(x.energy_mwh for x in m)
        ev_peak = [x.ev_peak_gw for x in m]
        ramp = [x.ev_ramp_gw_per_15min for x in m]
        inc = [x.peak_increase_gw for x in m]
        lines.append(
            f"{s:<12} {np.mean(ev_peak):10.2f} {max(ev_peak):6.2f} {np.mean(ramp):15.2f} {max(ramp):6.2f} "
            f"{np.mean(inc):12.2f} {max(inc):6.2f} {100 * cost / (energy * 1000):9.2f} "
            f"{min(r.served[s] for r in results):7.1%}"
        )
    return "\n".join(lines)


def daterange(first: date, last: date):
    d = first
    while d <= last:
        yield d
        d += timedelta(days=1)


def run_range(gd: GridData, first: date, last: date, cfg: sim.FleetConfig, k_per_gw: float) -> list[NightResult]:
    """Simulate every night in [first, last] that has complete data (each night gets its own seed)."""
    out = []
    for day in daterange(first, last):
        r = simulate_night(gd, day, cfg, k_per_gw, seed=day.toordinal())
        if r is not None:
            out.append(r)
    return out


def to_json(results: list[NightResult]) -> list[dict]:
    from dataclasses import asdict

    return [{"day": r.day.isoformat(), "iterations": r.iterations, "base_peak_gw": r.base_peak_gw,
             "served": r.served, "metrics": {s: asdict(m) for s, m in r.metrics.items()}} for r in results]


def from_json(rows: list[dict]) -> list[NightResult]:
    return [NightResult(day=date.fromisoformat(r["day"]),
                        metrics={s: sim.NightMetrics(**m) for s, m in r["metrics"].items()},
                        served=r["served"], iterations=r["iterations"], base_peak_gw=r["base_peak_gw"])
            for r in rows]


def averages(results: list[NightResult]) -> dict[str, dict[str, float]]:
    """Per-strategy averages used in charts and docs."""
    out = {}
    for s in STRATEGIES:
        m = [r.metrics[s] for r in results]
        energy = sum(x.energy_mwh for x in m)
        out[s] = {
            "ev_peak_gw": float(np.mean([x.ev_peak_gw for x in m])),
            "ev_ramp_gw": float(np.mean([x.ev_ramp_gw_per_15min for x in m])),
            "peak_increase_gw": float(np.mean([x.peak_increase_gw for x in m])),
            "cents_per_kwh": 100 * sum(x.cost_usd for x in m) / (energy * 1000),
        }
    return out


def tightest_nights(gd: GridData, first: date, last: date, n: int, by: str = "net") -> list[tuple[date, float, datetime]]:
    """The n nights in [first, last] with the highest stress in the horizon.

    by="net" ranks by peak net load (demand minus solar and wind; needs renewables),
    by="gross" by peak demand. Returns (day, peak GW, time of the peak in UTC), highest first.
    """
    series = gd.net_gw if by == "net" else gd.load_gw
    if series is None:
        raise ValueError("net load needs renewables: build GridData with net_load=True")
    rows = []
    for day in daterange(first, last):
        w = night_window(gd, day)
        if w is None or np.isnan(series[w[0]:w[1]]).any():
            continue
        a, b = w
        i = int(np.argmax(series[a:b]))
        t = gd.grid.slot_time(a + i).astype(datetime).replace(tzinfo=timezone.utc)
        rows.append((day, float(series[a + i]), t))
    rows.sort(key=lambda r: -r[1])
    return rows[:n]
