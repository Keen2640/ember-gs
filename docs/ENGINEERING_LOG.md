# Engineering log

Findings, dead ends and debugging notes. Interviewers ask about these.

## Day 1

**Terra is out; JPSS is in.** NASA announced Terra science collection ends
December 1, 2026, and both MODIS platforms are winding down, with Aqua's
projected end of science in 2027. NASA is steering users to VIIRS. The primary
targets are therefore NOAA-20 and NOAA-21 (VIIRS, X-band HRD at 7812 MHz,
15 Mbps), not Terra/Aqua.

**SNPP's TLEs in the NOAA bucket go stale in early November 2026**, and no
recent SNPP VIIRS SDRs appear there either. `ember passes` now warns when the
TLE is more than 7 days old. Treat SNPP as secondary.

**Orbital elements without CelesTrak.** NOAA publishes its operational TLEs as
tiny HDF5 files (`TLE-AUX/…/*.h5`, dataset `All_Data/TLE-AUX_All/Dataset_Array_0`)
in the public JPSS buckets. Using them keeps the whole system on AWS with no account.

**Cost reality check.** At an estimated $10/min, a typical 10–11 minute pass
plus 3 minutes of padding is about $125–140. The $100 credit doesn't cover a
full pass. Plan: build everything on synthetic and public data, apply for
research credits, and spend on a single well-chosen contact.

**PN randomizer bit order.** The first implementation produced
`FF 5A EA B2…` instead of the standard `FF 48 0E C0…`. Rather than guess, I
brute-forced every tap set / output bit / shift direction for an 8-bit LFSR and
matched the published sequence: output the LSB, feedback = s0⊕s3⊕s5⊕s7, shift
right. Now pinned by a unit test.

**Reed-Solomon dual basis.** CCSDS RS symbols are in Berlekamp's dual basis.
The conversion table built from the T matrix reproduces the published first
entries (00 7B AF D4 99 E2), which is also pinned by a test. The codec corrects
exactly 16 errors per codeword and flags all 24-error cases as uncorrectable.
It still has to be confirmed on real frames: real JPSS frames should decode
with mostly 0 corrections.

**Throughput.** The pure-Python decoder does about 2 Mbit/s, well short of the
15 Mbit/s link. That's expected for a reference implementation; the C++ port
(Day 3) is checked against it bit for bit.

**FIRMS baseline caveat.** FIRMS already has ultra-real-time coverage for the
US and Canada built on direct-readout stations. A fair "faster than FIRMS"
claim has to be measured elsewhere: Cape Town, Punta Arenas and Bahrain are
AWS sites covering fire-prone regions.

## Day 2: pivot to grid-aware EV charging

**Why the pivot.** Fires are rare; charging happens every day. ERCOT gives
public 15-minute prices, a 5-minute fuel mix and yearly archives, which is
enough to build and measure a real system immediately. The satellite pipeline
stays (GOES imagery will feed solar nowcasting).

**Load zones are listed twice.** The yearly archive has every load-zone price
under two settlement-point types: `LZ` and `LZEW` (energy-weighted). The first
parse produced 70,080 intervals for a 35,040-interval year. The dollar result
barely moved because the two series are nearly identical, but it was wrong.
The parser now filters on `LZ` by default and *raises* on duplicate
timestamps, so this can't come back silently.

**DST, the classic bug source.** ERCOT uses hour-ending Central Prevailing
Time with a "repeated hour" flag on the autumn DST day. Everything is
converted once to UTC interval starts (using `fold=1` for the repeated hour),
and a test pins the November 2, 2025 case.

**EIA returned 504s.** The v2 grid-monitor endpoint timed out repeatedly
(server side; the key itself was valid). The client retries with exponential
backoff, and live carbon comes from ERCOT's own 5-minute fuel mix, which is
fresher anyway.

**First backtest (2025, Dallas).** Off-peak scheduling alone saves 52% versus
charging at plug-in. A seasonal-naive forecast + exact optimizer adds 6.4% on
top. Perfect foresight would add 18.7%. Price data has 891 negative-price
intervals and a maximum of $3,735/MWh, so spikes dominate: a forecaster that
predicts *spike risk* (quantiles) matters more than one that nails the median.

## Day 3: Tesla integration

**Tesla approved the app** (`ember-gs`) with the minimum two scopes:
vehicle data and charging management. "Vehicle Commands" (unlock, remote
start) was deliberately left out, and the client also enforces an allowlist
of four charging commands, so a bug can't do anything else.

**The market already forecasts tonight.** ERCOT publishes next-day hourly
day-ahead prices around 13:30 CT, so an evening plan can be built on the
market's own forecast instead of the seasonal-naive one. The page for the
next day exists before it's published, just empty, and the parser returns
nothing rather than crashing.

**Cost discipline.** Tesla meters API calls; wake-ups are the most expensive.
`status` never wakes the car, and a persistent per-month budget refuses calls
past the caps.

## Day 4: can ML beat the market?

**Protocol first.** Every model choice was made on 2024 (train Jan-Sep,
validate Oct-Dec), then tested once on 2025. Without that discipline it's
easy to tune on the test year and report a number that won't hold up.

**Day-ahead beats seasonal naive** (+8.5% vs +6.3% over off-peak on 2025).
The market's forecast is better than "same as last week."

**Direct ML lost to day-ahead** (+5.9%). Switching the target to the
*residual* (real-time minus day-ahead), with shrinkage toward day-ahead, won
validation (+12.7% vs +9.7%) but only ties day-ahead on test (+8.7% vs +8.5%).

**MPC made things worse.** Re-planning every 15 minutes with the latest
real-time/day-ahead gap carried forward lost 4.5-9% on validation for every
persistence value. ERCOT spikes are short and mean-revert, and a 15-minute
settlement price arrives after the spike. Model selection picked "ignore it"
(ρ = 0). The code and tests stay so the result is reproducible, and 5-minute
prices are the next thing to try.

**Takeaway.** For one car, the day-ahead plan is close to the best
achievable; the remaining headroom is noise you can't see coming. The
leverage is at fleet scale, where everyone following the same cheap hours
creates a new peak.

## Day 5: fleet simulator and the herding problem

**Real demand, not a guess.** EIA-930 gives hourly ERCOT demand; the 2024
peak in the data (85.5 GW, August 20) matches ERCOT's reported record, a quick
check that hour labelling and units are right.

**Price impact estimated, not assumed.** The slope of price vs load uses
month x hour fixed effects, so it isn't just "afternoons cost more." Plain OLS
is pulled around by scarcity spikes (3.05 in 2024 vs 1.66 in 2025); the
clipped estimate is stable (1.14 vs 1.19). The 2025 simulation uses the 2024
value only.

**Herding shows up immediately.** With 1M cars, independent price-chasing puts
9.1 GW of charging into a few 15-minute slots; a shared 23:00 timer produces
a 9.2 GW cliff. Coordination spreads the same energy to a 5.2 GW peak and is
*cheaper* for the cars, because it accounts for the price impact of their own
load.

**Solver details that mattered.** Each car's sub-problem is a box + sum
constrained QP solved exactly by bisection on one multiplier, vectorized over
20,000 cars. The proximal weight has to exceed N x Lipschitz, or the
simultaneous update oscillates; a test pins monotone descent of the
objective.

**Lost a run.** The first full-year simulation died when the cloud machine
restarted, leaving empty output files. Long jobs now run as tracked
background tasks, and results are written to `results/` and committed.

**Lint caught something real at 11:55 pm.** Newer ruff flags implicit string
concatenation inside lists (a classic missing-comma bug). The commit was
blocked until it was fixed.

## Day 6: the emergency replay changed what "stress" means

**First attempt measured the wrong moment.** The replay ranked 2023 evenings by
gross demand and measured EV load at the demand peak, 4-5 pm, when most cars
aren't plugged in yet (0.25-1.2 GW). But the Sept 6, 2023 emergency was
declared at 7:25 pm. The mismatch was the clue.

**Net load is the real signal.** Solar fell from 10.4 GW to 1.5 GW between
5 and 8 pm that evening while demand stayed near 80 GW. Pulling solar and
wind from EIA-930 and ranking by demand minus renewables put Sep 6 at #2 for
the year, peaking in the 7-8 pm hour, with no hint given to the code.

**Result.** 1M EVs charging on plug-in add ~4.7 GW in the net-load peak hour,
about twice the ~2.4 GW of reserves ERCOT reported at the declaration;
coordinated charging adds 0.07 GW. The price-impact slope for the 2023 replay
was estimated on 2022 only, and the result doesn't change at the higher
sensitivity value.

**Small consistency fix found on the way.** EIA labels hourly data by the hour
*ending*; the demand fetcher already converted to hour starts but the fuel-mix
fetcher didn't. Both now do the same thing.
