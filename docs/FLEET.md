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

## Stress test: the summer 2023 emergencies

On **September 6, 2023 at about 7:25 pm CDT**, ERCOT declared an Energy
Emergency Alert Level 2, its first since Winter Storm Uri, with operating
reserves around **2.4 GW** at the time ([ERCOT](https://www.ercot.com/news/release/2023-09-06-ercot-has-initiated),
[POWER](https://www.powermag.com/ercot-issues-first-level-2-emergency-alert-since-winter-storm-uri/)).
The trigger wasn't the afternoon demand peak: it came as **solar faded** while
demand stayed high. EIA data for that evening shows solar falling from
10.4 GW (5-6 pm) to 1.5 GW (7-8 pm).

So the stress replay ranks evenings by **net load** (demand minus solar and
wind, from EIA-930) and measures EV load at the net-load peak.

```bash
ember fleet stress --year 2023 --top 10 --dates 2023-09-06
```

Price impact k = 1.85, the robust estimate from **2022** only (sensitivity
k = 4.37, 2022 OLS). Results: `results/fleet_stress_2023_1000000_k1.85.json`.

| Evening (2023) | Net-load peak | EV load at that hour: plug-in | coordinated | EV cost: plug-in | coordinated |
|---|---|---|---|---|---|
| Aug 25 | 70.4 GW, 7 pm | 4.68 GW | 0.07 GW | 211 ¢/kWh | 6.4 ¢/kWh |
| **Sep 6 (EEA2 declared 7:25 pm)** | **70.2 GW, 7 pm** | **4.71 GW** | **0.07 GW** | **204 ¢/kWh** | **5.8 ¢/kWh** |
| Aug 17 | 69.9 GW, 7 pm | 4.71 GW | 0.06 GW | 253 ¢/kWh | 6.8 ¢/kWh |
| Sep 7 | 69.2 GW, 7 pm | 4.72 GW | 0.07 GW | 129 ¢/kWh | 4.0 ¢/kWh |
| Aug 24 | 69.1 GW, 7 pm | 4.72 GW | 0.07 GW | 121 ¢/kWh | 5.1 ¢/kWh |
| *10-evening average* | | *4.74 GW* | *0.08 GW* | | |

![EV fleet load on the night of the Sept 6, 2023 emergency](img/fleet_2023-09-06.svg)

### What it shows

1. **Ranking by net load found the emergency on its own.** September 6 came out as the #2 most stressed evening of 2023, with its net-load peak in the 7-8 pm hour, the hour ERCOT declared EEA2. Ranking by gross demand puts the stress at 4-5 pm and misses it.
2. **Charging on plug-in lands in exactly that hour.** One million EVs plugging in after work would add ~4.7 GW at the net-load peak, about **twice the ~2.4 GW of operating reserves** ERCOT reported when it declared the emergency.
3. **Coordinated charging adds 0.07 GW in that hour**, and every car is still fully charged by morning. On Sep 6 it also kept the overnight EV peak at 3.9 GW vs 9.2 GW for uncoordinated price-chasing.
4. **Drivers feel it too.** Plug-in charging on these evenings pays real-time scarcity prices (121-253 ¢/kWh at wholesale); coordinated charging pays 4-7 ¢/kWh.
5. **Robust to the price-impact assumption:** at k = 4.37 the EV load at the net-load peak is unchanged (4.74 vs 0.08 GW), because coordinated cars stay out of those hours either way.

### Caveats

- **This is a scenario, not a counterfactual.** Texas had far fewer than 1M EVs in 2023, and the replay adds EV load on top of history without re-dispatching the grid.
- EIA-930 data is hourly, so "7 pm" means the 7-8 pm hour.
- A linear price impact understates scarcity, so the plug-in costs above are if anything conservative.

## Reproduce

```bash
ember fleet year --year 2025 --k 1.14 --chart docs/img/fleet_year_2025.svg
```
```bash
ember fleet night --date 2025-08-12 --chart docs/img/fleet_night.svg
```
```bash
ember fleet stress --year 2023 --top 10 --dates 2023-09-06
```

Missing data is downloaded and cached in `data/` automatically (ERCOT archives need
no key; EIA demand needs a free `EIA_API_KEY`). `--results` re-summarizes or
re-charts a saved run without simulating again.
