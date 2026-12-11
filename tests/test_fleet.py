import numpy as np
import pytest

from ember.fleet import sim


def small_fleet(n=300, slots=40, seed=0, scale=1000.0):
    cfg = sim.FleetConfig(real_cars=n * scale, sim_cars=n, plug_mean_h=18, plug_std_h=0.5,
                          depart_mean_h=4, depart_std_h=0.3, energy_median_kwh=10, seed=seed)
    # horizon 15:00 -> 01:00+... (slots of 15 min); departures are clipped to the horizon
    return sim.make_fleet(cfg, 15.0, slots, np.random.default_rng(seed))


def price_curve(slots=40):
    t = np.arange(slots)
    return 40 + 20 * np.cos(2 * np.pi * t / slots)  # cheap in the middle of the horizon


def test_fleet_constraints_are_respected_by_every_strategy():
    f = small_fleet()
    p = price_curve()
    xs = {
        "immediate": sim.immediate(f),
        "timer": sim.timer(f, start_slot=20),
        "greedy": sim.greedy(f, p),
        "coordinated": sim.coordinated(f, p, k_per_gw=5.0)[0],
    }
    for name, x in xs.items():
        assert (x >= -1e-9).all(), name
        assert (x <= f.cap + 1e-9).all(), name  # never charge outside the plug-in window or above the charger
        assert np.allclose(x.sum(axis=1), f.need, atol=1e-6), name  # every car gets its energy
        assert sim.served(x, f) == pytest.approx(1.0)


def test_immediate_charges_from_plug_in():
    f = small_fleet(n=5)
    x = sim.immediate(f)
    for i in range(5):
        first = np.flatnonzero(x[i] > 0)[0]
        assert first == f.plug[i]


def test_greedy_herds_into_the_cheapest_slots():
    f = small_fleet(n=500)
    p = price_curve()
    ev = sim.greedy(f, p).sum(axis=0)
    # most of the energy lands in very few slots
    top = np.sort(ev)[::-1]
    assert top[:6].sum() > 0.5 * ev.sum()


def test_coordination_flattens_the_herd_and_lowers_social_cost():
    f = small_fleet(n=500)
    p = price_curve()
    k = 5.0
    xg = sim.greedy(f, p)
    xc, trace = sim.coordinated(f, p, k_per_gw=k, start=xg)
    w = f.scale * sim.KWH_SLOT_TO_GW
    evg, evc = xg.sum(axis=0) * w, xc.sum(axis=0) * w

    def social(ev):
        return p @ ev + 0.5 * k * ev @ ev

    assert evc.max() < evg.max()  # lower EV peak
    assert social(evc) <= social(evg) + 1e-9  # lower total cost including price impact
    assert trace.max_change_gw[-1] < 1e-3  # converged


def test_coordination_objective_decreases_monotonically():
    f = small_fleet(n=400, seed=2)
    _, trace = sim.coordinated(f, price_curve(), k_per_gw=8.0)
    obj = np.array(trace.objective)
    assert (np.diff(obj) <= 1e-6 * np.abs(obj[:-1]).max()).all()


def test_coordination_with_zero_impact_matches_greedy_cost():
    f = small_fleet(n=200, seed=3)
    p = price_curve()
    xg = sim.greedy(f, p)
    xc, _ = sim.coordinated(f, p, k_per_gw=1e-9, start=xg, max_iter=5)
    assert p @ xc.sum(axis=0) == pytest.approx(p @ xg.sum(axis=0), rel=1e-6)


def test_projection_solves_box_and_energy_constraints():
    rng = np.random.default_rng(0)
    cap = rng.uniform(0, 3, (50, 20))
    need = cap.sum(axis=1) * rng.uniform(0.1, 0.9, 50)
    y = rng.uniform(0, 2, (50, 20))
    s = rng.normal(0, 1, 20)
    x = sim._project(y, s, 2.0, cap, need)
    assert np.allclose(x.sum(axis=1), need, atol=1e-6)
    assert (x >= -1e-12).all() and (x <= cap + 1e-12).all()


def test_projection_is_optimal_against_random_feasible_points():
    rng = np.random.default_rng(1)
    cap = np.full((1, 8), 2.0)
    need = np.array([6.0])
    y = rng.uniform(0, 2, (1, 8))
    s = rng.normal(0, 1, 8)
    beta = 1.5
    x = sim._project(y, s, beta, cap, need)

    def f(z):
        return s @ z + beta / 2 * np.sum((z - y[0]) ** 2)

    best = f(x[0])
    for _ in range(3000):
        z = rng.uniform(0, 2, 8)
        z = z / z.sum() * 6.0
        if (z <= 2.0).all():
            assert f(z) >= best - 1e-9


def test_evaluate_units():
    f = small_fleet(n=10, scale=100_000)  # 1M cars represented
    x = sim.immediate(f)
    base = np.full(x.shape[1], 50.0)
    m = sim.evaluate(x, f, base, np.full(x.shape[1], 30.0), k_per_gw=0.0)
    # energy: sum of kWh per sim car * scale -> MWh
    assert m.energy_mwh == pytest.approx(x.sum() * f.scale / 1000)
    assert m.cents_per_kwh == pytest.approx(3.0)
    assert m.peak_increase_gw == pytest.approx(m.peak_total_gw - 50.0)


# --- price impact estimation ----------------------------------------------------------

def test_impact_recovers_known_slope_despite_daily_pattern():
    from ember.fleet.impact import estimate
    from ember.grid.ercot import PriceSeries

    rng = np.random.default_rng(0)
    hours = 24 * 120
    t = np.datetime64("2025-01-01T06:00:00") + np.arange(hours) * np.timedelta64(1, "h")
    hod = (np.arange(hours) % 24)
    load_mw = 50_000 + 15_000 * np.sin(2 * np.pi * (hod - 9) / 24) + rng.normal(0, 3000, hours)
    # strong time-of-day price pattern unrelated to load, plus a true slope of 2 $/MWh per GW
    price = 30 + 20 * np.cos(2 * np.pi * hod / 24) + 2.0 * load_mw / 1000 + rng.normal(0, 2, hours)
    dam = PriceSeries("T", t, price)
    est = estimate(dam, t, load_mw, year=2025)
    assert est.k_ols == pytest.approx(2.0, abs=0.1)
    assert est.k_robust == pytest.approx(2.0, abs=0.1)
    assert est.n_hours > 2000


# --- CLI helpers: JSON round trip, charts, averages -------------------------------------

def _fake_results():
    from datetime import date

    from ember.fleet import run

    def m(peak, cost):
        return sim.NightMetrics(peak_total_gw=60 + peak, peak_increase_gw=peak / 10, ev_peak_gw=peak,
                                max_ramp_gw_per_15min=3.0, ev_ramp_gw_per_15min=peak / 2,
                                cost_usd=cost * 1000, energy_mwh=1000.0)

    return [run.NightResult(day=date(2025, 8, d), served={s: 1.0 for s in run.STRATEGIES}, iterations=30,
                            base_peak_gw=80.0,
                            metrics={"immediate": m(5, 70), "timer": m(9, 40), "greedy": m(9, 39),
                                     "coordinated": m(5, 38)}) for d in (1, 2)]


def test_results_json_round_trip():
    from ember.fleet import run

    res = _fake_results()
    back = run.from_json(run.to_json(res))
    assert back[0].day == res[0].day and back[1].metrics["greedy"] == res[1].metrics["greedy"]


def test_averages_and_bars_chart_are_valid_svg():
    import xml.etree.ElementTree as ET

    from ember.fleet import chart, run

    avg = run.averages(_fake_results())
    assert avg["coordinated"]["cents_per_kwh"] == pytest.approx(3.8)
    svg = chart.bars_svg("t & t", "sub", [("Peak", " GW", {s: v["ev_peak_gw"] for s, v in avg.items()})])
    root = ET.fromstring(svg)  # well-formed XML (ampersand escaped)
    texts = "".join(root.itertext())
    for _, label, _ in chart.SERIES:
        assert label in texts  # every strategy labelled, never color-only


def test_night_chart_labels_every_series():
    import xml.etree.ElementTree as ET
    from datetime import date

    from ember.fleet import chart

    n = 80
    prof = {"base": np.full(n, 50.0)}
    for i, (s, _, _) in enumerate(chart.SERIES):
        prof[s] = 50.0 + np.sin(np.arange(n) / 10 + i) + 2
    root = ET.fromstring(chart.night_svg(prof, date(2025, 8, 12), 1e6))
    assert len(root.findall("{http://www.w3.org/2000/svg}polyline")) == 4
    assert "Coordinated" in "".join(root.itertext())


def test_demand_loader_slices_legacy_cache(tmp_path):
    from ember.fleet import data

    t = np.datetime64("2023-12-30T00:00") + np.arange(24 * 800) * np.timedelta64(1, "h")
    np.savez_compressed(tmp_path / "eia_ERCO_demand_2024_2025.npz", start_utc=t.astype("datetime64[s]"),
                        mw=np.arange(len(t), dtype=float))
    ts, mw = data.demand([2024], str(tmp_path))
    assert len(mw) == len(ts)
    assert ts[0] == np.datetime64("2023-12-31T00:00:00") and ts[-1] < np.datetime64("2025-01-02T00:00:00")
    assert (np.diff(ts) > np.timedelta64(0, "s")).all()
    assert (tmp_path / "eia_ERCO_demand_2024.npz").exists()  # per-year cache written


# --- net load (demand minus solar and wind) -------------------------------------------

def test_evaluate_net_load_metrics():
    f = small_fleet(n=50, slots=40)
    x = sim.immediate(f)
    base = np.full(40, 60.0)
    net = np.linspace(40.0, 50.0, 40)
    net[30] = 55.0  # the net-load peak (solar gone, demand still high)
    m = sim.evaluate(x, f, base, np.full(40, 30.0), 0.0, net_gw=net)
    ev = x.sum(axis=0) * f.scale * sim.KWH_SLOT_TO_GW
    assert m.ev_at_net_peak_gw == pytest.approx(ev[30])
    assert m.net_peak_increase_gw == pytest.approx((net + ev).max() - 55.0)
    m0 = sim.evaluate(x, f, base, np.full(40, 30.0), 0.0)  # without renewables the fields stay 0
    assert m0.ev_at_net_peak_gw == 0.0 and m0.net_peak_increase_gw == 0.0


def _grid_with_renewables(days=5):
    from ember.fleet import run
    from ember.grid.ercot import PriceSeries

    n15 = 96 * days
    t15 = np.datetime64("2023-08-01T05:00:00") + np.arange(n15) * np.timedelta64(15, "m")
    rt = PriceSeries("RT", t15, np.full(n15, 30.0))
    dam = PriceSeries("DAM", t15.copy(), np.full(n15, 30.0))
    th = np.datetime64("2023-08-01T05:00:00") + np.arange(24 * days) * np.timedelta64(1, "h")
    local_h = (np.arange(24 * days)) % 24  # t0 = 00:00 CDT
    demand = 50_000 + 20_000 * np.exp(-((local_h - 17) / 3.0) ** 2)  # gross peak 5 pm
    solar = 15_000 * np.clip(np.sin(np.pi * (local_h - 7) / 12), 0, None)  # sets at 7 pm
    return run.GridData.build(rt, dam, th, demand, (th, solar)), local_h


def test_net_load_peak_is_after_sunset_not_at_gross_peak():
    from datetime import date

    from ember.fleet import run
    from ember.grid.ercot import CENTRAL

    gd, _ = _grid_with_renewables()
    assert gd.net_gw is not None and np.nanmax(gd.load_gw - gd.net_gw) == pytest.approx(15.0, abs=0.01)
    (_, gross_pk, t_gross), = run.tightest_nights(gd, date(2023, 8, 2), date(2023, 8, 2), 1, by="gross")
    (_, net_pk, t_net), = run.tightest_nights(gd, date(2023, 8, 2), date(2023, 8, 2), 1, by="net")
    assert t_gross.astimezone(CENTRAL).hour == 17
    assert t_net.astimezone(CENTRAL).hour >= 18  # the squeeze comes as solar fades
    assert net_pk < gross_pk


def test_tightest_nights_needs_renewables_for_net():
    from datetime import date

    from ember.fleet import run

    gd, _ = _grid_with_renewables()
    gd.net_gw = None
    with pytest.raises(ValueError):
        run.tightest_nights(gd, date(2023, 8, 2), date(2023, 8, 3), 1, by="net")
