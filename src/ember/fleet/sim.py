"""Fleet-scale EV charging on the Texas grid: the herding problem and decentralized coordination.

One car following cheap hours is harmless. A million cars following the *same*
cheap hours create their own peak, a cliff-edge ramp, and higher prices: the
herding problem. This module simulates a heterogeneous fleet over real ERCOT
nights (real system demand from EIA, real day-ahead and real-time prices) and
compares:

  immediate    charge at full power on plug-in (today's default)
  timer        everyone starts at the same off-peak time (TOU plans, Tesla scheduled charging)
  greedy       each car independently picks the cheapest day-ahead slots (smart, but herds)
  coordinated  decentralized coordination (Gan, Topcu & Low, IEEE Trans. Power Systems 2013):
               an aggregator broadcasts a price signal that includes the price impact of
               the fleet's own load; every car privately re-optimizes against it with a
               proximal term; repeat until convergence. Cars share only their planned
               profile, never their schedule constraints or location.

Price impact: a linear supply-curve slope ``k`` ($/MWh per GW of extra load),
estimated from ERCOT data with month x hour fixed effects (see docs/FLEET.md).
EV load shifts each interval's price by k * EV_GW.

Units: per-car energy x[i, t] in kWh per 15-minute slot. Fleet power in GW =
sum_i x[i, t] * 4 / 1e6, times the scale factor (real cars per simulated car).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

SLOT_H = 0.25
KWH_SLOT_TO_GW = 4.0 / 1e6  # kWh in one 15-min slot -> GW


@dataclass
class FleetConfig:
    real_cars: float = 1_000_000  # fleet size being represented
    sim_cars: int = 20_000  # cars actually simulated (each stands for real_cars / sim_cars)
    plug_mean_h: float = 18.5  # local clock hour
    plug_std_h: float = 1.25
    depart_mean_h: float = 7.25  # next morning
    depart_std_h: float = 0.75
    energy_median_kwh: float = 18.0
    energy_sigma: float = 0.6  # lognormal spread
    charger_kw: tuple[float, ...] = (11.5, 7.7, 1.4)  # wall connector, 32 A, 120 V outlet
    charger_share: tuple[float, ...] = (0.55, 0.35, 0.10)
    efficiency: float = 0.9
    timer_start_h: float = 23.0
    seed: int = 0

    @property
    def scale(self) -> float:
        return self.real_cars / self.sim_cars


@dataclass
class Fleet:
    """Per-car constraints on a night horizon of T slots."""

    cap: np.ndarray  # (N, T) max grid kWh per slot (0 when not plugged in)
    need: np.ndarray  # (N,) grid kWh required by departure
    plug: np.ndarray  # (N,) first available slot
    depart: np.ndarray  # (N,) first unavailable slot
    scale: float


def make_fleet(cfg: FleetConfig, horizon_start_h: float, n_slots: int, rng: np.random.Generator | None = None) -> Fleet:
    """Sample a fleet. horizon_start_h is the local clock hour of slot 0 (e.g. 15.0)."""
    rng = rng or np.random.default_rng(cfg.seed)
    n = cfg.sim_cars
    plug_h = rng.normal(cfg.plug_mean_h, cfg.plug_std_h, n)
    dep_h = rng.normal(cfg.depart_mean_h, cfg.depart_std_h, n) + 24.0
    plug = np.clip(np.round((plug_h - horizon_start_h) / SLOT_H), 0, n_slots - 1).astype(int)
    depart = np.clip(np.round((dep_h - horizon_start_h) / SLOT_H), 1, n_slots).astype(int)
    depart = np.maximum(depart, plug + 1)
    kw = rng.choice(np.array(cfg.charger_kw), size=n, p=np.array(cfg.charger_share))
    cap_slot = kw * SLOT_H
    slots = np.arange(n_slots)
    avail = (slots[None, :] >= plug[:, None]) & (slots[None, :] < depart[:, None])
    cap = avail * cap_slot[:, None]
    energy = rng.lognormal(np.log(cfg.energy_median_kwh), cfg.energy_sigma, n)
    need = np.minimum(energy / cfg.efficiency, cap.sum(axis=1))  # can't exceed what the window allows
    return Fleet(cap, need, plug, depart, cfg.scale)


# --- strategies -------------------------------------------------------------------

def _fill_by_order(fleet: Fleet, order_key: np.ndarray) -> np.ndarray:
    """Each car fills its own slots in increasing order_key (per car) until its need is met."""
    key = np.where(fleet.cap > 0, order_key, np.inf)
    order = np.argsort(key, axis=1, kind="stable")
    cap_sorted = np.take_along_axis(fleet.cap, order, axis=1)
    cum = np.cumsum(cap_sorted, axis=1)
    prev = cum - cap_sorted
    take_sorted = np.clip(fleet.need[:, None] - prev, 0, cap_sorted)
    x = np.zeros_like(fleet.cap)
    np.put_along_axis(x, order, take_sorted, axis=1)
    return x


def immediate(fleet: Fleet) -> np.ndarray:
    t = fleet.cap.shape[1]
    return _fill_by_order(fleet, np.broadcast_to(np.arange(t, dtype=float), fleet.cap.shape))


def timer(fleet: Fleet, start_slot: int) -> np.ndarray:
    """Everyone waits for the same clock time, then charges at full power (falls back if too late)."""
    t = fleet.cap.shape[1]
    s = np.arange(t, dtype=float)
    key = np.where(s >= start_slot, s - start_slot, 1e6 - s)  # before the timer only as a last resort
    return _fill_by_order(fleet, np.broadcast_to(key, fleet.cap.shape))


def greedy(fleet: Fleet, price: np.ndarray) -> np.ndarray:
    """Each car independently minimizes cost against the same day-ahead price (herding)."""
    jitter = np.arange(len(price)) * 1e-9  # deterministic tie-break: earlier first
    return _fill_by_order(fleet, np.broadcast_to(price + jitter, fleet.cap.shape))


def _project(y: np.ndarray, s: np.ndarray, beta: float, cap: np.ndarray, need: np.ndarray, iters: int = 60) -> np.ndarray:
    """Per car: argmin_x  s.x + beta/2 ||x - y||^2  s.t. 0 <= x <= cap, sum(x) = need.

    KKT gives x_t = clip(y_t - (s_t - lam)/beta, 0, cap_t), with the scalar lam
    found by bisection so the energy constraint holds. Vectorized over all cars.
    """
    base = y - s[None, :] / beta
    lo = -np.max(np.abs(base), axis=1) * beta - beta * cap.max(axis=1) - 1.0
    hi = -lo
    for _ in range(iters):
        lam = 0.5 * (lo + hi)
        x = np.clip(base + lam[:, None] / beta, 0.0, cap)
        too_much = x.sum(axis=1) > need
        hi = np.where(too_much, lam, hi)
        lo = np.where(too_much, lo, lam)
    x = np.clip(base + (0.5 * (lo + hi))[:, None] / beta, 0.0, cap)
    # remove the tiny bisection residual proportionally to slack
    resid = need - x.sum(axis=1)
    slack = np.where(resid[:, None] > 0, cap - x, x)
    tot = slack.sum(axis=1)
    frac = np.divide(resid, tot, out=np.zeros_like(resid), where=tot > 0)
    return np.clip(x + frac[:, None] * slack, 0.0, cap)


@dataclass
class CoordinationTrace:
    iterations: int
    objective: list[float] = field(default_factory=list)
    max_change_gw: list[float] = field(default_factory=list)


def coordinated(
    fleet: Fleet,
    price: np.ndarray,
    k_per_gw: float,
    base_gw: np.ndarray | None = None,
    peak_weight: float = 0.0,
    max_iter: int = 200,
    tol_gw: float = 1e-3,
    start: np.ndarray | None = None,
) -> tuple[np.ndarray, CoordinationTrace]:
    """Decentralized coordination (Gan-Topcu-Low style proximal best response).

    Aggregator signal for slot t:  s_t = price_t + k * EV_t  (+ peak_weight * (base_t + EV_t))
    i.e. the marginal cost of one more kWh *including* the fleet's own price impact.
    The fixed point minimizes  sum_t price_t*EV_t + k/2*EV_t^2 (+ peak term), the social optimum.
    """
    w = fleet.scale * KWH_SLOT_TO_GW  # GW per (kWh per slot) of one simulated car
    curv = k_per_gw + peak_weight
    # Proximal weight above N * Lipschitz keeps the simultaneous (Jacobi) update convergent
    beta = max(1.05 * fleet.cap.shape[0] * curv * w, 1e-9)
    x = greedy(fleet, price) if start is None else start
    trace = CoordinationTrace(0)
    base = np.zeros_like(price) if base_gw is None else base_gw
    for it in range(1, max_iter + 1):
        ev = x.sum(axis=0) * w
        s = (price + k_per_gw * ev + peak_weight * (base + ev)) * w  # $-per-GW units scaled per car
        x_new = _project(x, s, beta * w, fleet.cap, fleet.need)
        ev_new = x_new.sum(axis=0) * w
        change = float(np.max(np.abs(ev_new - ev)))
        x = x_new
        obj = float(price @ ev_new + 0.5 * k_per_gw * ev_new @ ev_new + 0.5 * peak_weight * (base + ev_new) @ (base + ev_new))
        trace.objective.append(obj)
        trace.max_change_gw.append(change)
        trace.iterations = it
        if change < tol_gw:
            break
    return x, trace


# --- metrics ---------------------------------------------------------------------

@dataclass
class NightMetrics:
    peak_total_gw: float  # max over the horizon of base + EV
    peak_increase_gw: float  # vs the base peak in the same horizon
    ev_peak_gw: float
    max_ramp_gw_per_15min: float  # largest upward 15-min step of base + EV
    ev_ramp_gw_per_15min: float  # largest upward 15-min step of the EV load alone
    cost_usd: float  # EV energy at real-time price + price impact
    energy_mwh: float
    ev_at_base_peak_gw: float = 0.0  # EV load in the interval of highest underlying demand
    ev_at_net_peak_gw: float = 0.0  # EV load at the peak of demand minus solar and wind (the real stress moment)
    net_peak_increase_gw: float = 0.0  # how much the EVs raise the net-load peak

    @property
    def cents_per_kwh(self) -> float:
        return 100.0 * self.cost_usd / (self.energy_mwh * 1000) if self.energy_mwh else 0.0


def evaluate(x: np.ndarray, fleet: Fleet, base_gw: np.ndarray, rt_price: np.ndarray, k_per_gw: float,
             net_gw: np.ndarray | None = None) -> NightMetrics:
    w = fleet.scale * KWH_SLOT_TO_GW
    ev = x.sum(axis=0) * w
    total = base_gw + ev
    paid = rt_price + k_per_gw * ev  # price impact of the fleet's own load
    energy_mwh = ev.sum() * SLOT_H * 1000  # GW * h -> MWh
    return NightMetrics(
        peak_total_gw=float(total.max()),
        peak_increase_gw=float(total.max() - base_gw.max()),
        ev_peak_gw=float(ev.max()),
        max_ramp_gw_per_15min=float(np.max(np.diff(total))),
        ev_ramp_gw_per_15min=float(np.max(np.diff(ev))),
        cost_usd=float(paid @ ev * SLOT_H * 1000),
        energy_mwh=float(energy_mwh),
        ev_at_base_peak_gw=float(ev[int(np.argmax(base_gw))]),
        ev_at_net_peak_gw=float(ev[int(np.argmax(net_gw))]) if net_gw is not None else 0.0,
        net_peak_increase_gw=float((net_gw + ev).max() - net_gw.max()) if net_gw is not None else 0.0,
    )


def served(x: np.ndarray, fleet: Fleet) -> float:
    """Fraction of required energy delivered (should be 1.0 for every strategy)."""
    return float(x.sum() / fleet.need.sum())
