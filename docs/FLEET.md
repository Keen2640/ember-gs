# Fleet simulator: the herding problem

## Question

One EV following cheap hours saves its owner money and harms nobody. What
happens when **a million** EVs follow the same signal on the Texas grid?

## Data (all real, all public)

| Input | Source | Resolution |
|---|---|---|
| System demand | EIA-930 hourly demand for ERCOT (`ember.grid.eia.fetch_demand`) | hourly → 15 min |
| Day-ahead prices (what cars plan against) | ERCOT MIS report 13060, load zone `LZ_NORTH` | hourly → 15 min |
| Real-time prices (what energy actually costs) | ERCOT MIS report 13061 | 15 min |

## Fleet model

Each simulated car gets a plug-in time (≈18:30 ± 1.25 h), a departure time
(≈07:15 ± 0.75 h next day), an energy need (lognormal, median 18 kWh at the
battery) and a charger (55% 11.5 kW wall connector, 35% 7.7 kW, 10% 1.4 kW
outlet). Each simulated car represents `real_cars / sim_cars` real ones.
Every strategy must deliver **100%** of each car's energy inside its window,
and the tests check this for every strategy.

## Strategies

| Strategy | What each car does |
|---|---|
| `immediate` | full power from plug-in (today's default) |
| `timer` | waits for the same clock time, 23:00 (time-of-use plans, scheduled charging) |
| `greedy` | independently picks its cheapest day-ahead slots (individually optimal, collectively herding) |
| `coordinated` | decentralized coordination: an aggregator broadcasts a signal = day-ahead price + **k · fleet load**; each car privately re-optimizes with a proximal term; repeat to convergence (Gan, Topcu & Low, *IEEE Trans. Power Systems*, 2013) |

Each car's sub-problem (`sim._project`) is a box-and-sum constrained
quadratic program, solved exactly with KKT conditions plus bisection on one
multiplier and vectorized over all cars. The proximal weight is set above
N times the coupling's Lipschitz constant, so the simultaneous update
converges; a test checks the social objective falls monotonically. Cars only
share their planned load profile, never their constraints or location.

## Price impact `k`

`ember.fleet.impact.estimate` regresses the hourly day-ahead price on system
load with **month × hour-of-day fixed effects**, so the slope comes only from
load variation within the same month and hour, not from the daily cycle.

| Year | OLS ($/MWh per GW) | Robust, deviations clipped ±$50 |
|---|---|---|
| 2024 | 3.05 | **1.14** |
| 2025 | 1.66 | 1.19 |

The simulation of 2025 uses the **2024 robust value (1.14)**, so nothing is
fitted on the test year, with **3.0** as a sensitivity case. A linear slope
is a simplification: the real supply curve is convex and much steeper near
scarcity, so impacts during emergencies are understated.

## Result: one night (August 12, 2025, 1M EVs)

![EV fleet load](img/fleet_night.svg)

| Strategy | EV peak | EV energy cost | Energy served |
|---|---|---|---|
| immediate | 5.0 GW (adds 0.47 GW to the system peak) | 7.34 ¢/kWh | 100% |
| timer | 9.2 GW | 4.06 ¢/kWh | 100% |
| greedy | 9.1 GW | 3.97 ¢/kWh | 100% |
| **coordinated** | **5.2 GW (−43% vs greedy)** | **3.86 ¢/kWh** | 100% |

Coordination converged in 32 rounds.

## Result: full year 2025 (364 nights, 1M EVs)

Averages over every night of 2025 (worst night in brackets). Price impact
k = 1.14 $/MWh per GW, estimated on 2024 only. Raw per-night results:
`results/fleet_2025_1000000_k1.14.json`.

![Full-year averages](img/fleet_year_2025.svg)

| Strategy | EV peak | Largest EV 15-min ramp | Added to system peak | EV energy cost | Served |
|---|---|---|---|---|---|
| immediate | 5.02 GW (5.23) | 0.55 GW (0.66) | **+3.00 GW (+5.17)** | 5.38 ¢/kWh | 100% |
| timer (23:00) | 9.16 GW (9.28) | **8.94 GW (9.08)** | +0.89 GW (+6.24) | 3.51 ¢/kWh | 100% |
| greedy | 8.92 GW (9.25) | 6.40 GW (8.97) | +0.66 GW (+7.33) | 3.23 ¢/kWh | 100% |
| **coordinated** | **4.93 GW (8.72)** | **2.67 GW (7.83)** | **+0.49 GW (+4.19)** | **3.04 ¢/kWh** | 100% |

**Sensitivity, k = 3.0** (the 2024 OLS slope, closer to scarcity behaviour):
coordinated EV peak 3.60 GW, ramp 1.63 GW, cost 3.49 ¢/kWh vs greedy 8.92 GW,
6.40 GW, 4.23 ¢/kWh. The more prices react to load, the more coordination
is worth. (`results/fleet_2025_1000000_k3.0.json`)

### What the year shows

1. **Charging on plug-in adds about 3 GW to the evening system peak on an average night**, up to 5.2 GW. That's the cost of today's default.
2. **"Smart" but uncoordinated charging trades that for a new problem.** A shared timer drops ~9 GW onto the grid in one 15-minute step every night; independent price-chasing piles 8.9 GW into the cheapest slots.
3. **Coordination fixes both.** Versus independent price-chasing, it cuts the EV peak by **45%** and the largest EV ramp by **58%**, is **6% cheaper** for the cars (17% at k = 3.0) and 43% cheaper than charging on plug-in. Its EV peak was lower than greedy's on **all 364 nights**.
4. **Converges reliably:** median 33 rounds, max 85 (cap 200), on every night.
5. **Where it helps least:** the highest coordinated peaks were winter nights (Jan 19, Dec 1 2025) with a very deep, narrow price valley. Coordination still beat greedy there (8.7 vs 9.1 GW), but when prices are extremely cheap for a short window, concentrating load *is* close to optimal at k = 1.14. At k = 3.0 the Jan 19 peak falls to 5.5 GW.

## Reproduce

```bash
ember fleet year --year 2025 --k 1.14 --chart docs/img/fleet_year_2025.svg
```
```bash
ember fleet night --date 2025-08-12 --chart docs/img/fleet_night.svg
```

Missing data is downloaded and cached in `data/` automatically (ERCOT archives need
no key; EIA demand needs a free `EIA_API_KEY`). `--results` re-summarizes or
re-charts a saved run without simulating again.
