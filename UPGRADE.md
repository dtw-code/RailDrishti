# RailDrishti — upgrade feasibility assessment and phased plan

Prepared 18 Dec 2026, against the repository at commit `e6fcf27` (checkpoint A5
closed, frontend public). **Nothing in the deployment has been modified.** This
document is for review and approval; implementation starts only after that.

Every claim below is labelled:

- **VERIFIED** — I ran it, fetched it, or read it in the live docs today.
- **ASSUMED** — a reasonable inference I have *not* proven. Each one names the
  checkpoint that proves or kills it.
- **PROPOSED** — a design decision for you to approve or reject.

---

## 0. Executive summary

The upgrade is feasible, and it is cheaper and lower-risk than it looks — but
for a reason that is not in your brief.

**The Hugging Face dataset is nationwide, station-level, and updated daily.**
One 1.5 MB Parquet file holds every reporting stop of ~7,900 trains, with
scheduled *and* actual arrival and departure times, per-stop arrival and
departure delay minutes, reporting flags, and a status field that distinguishes
`completed`, `cancelled`, `partially_cancelled`, `diverted`, `incomplete` and
`not_started`. Features 1, 2 and 5 — the detailed performance report, the
recent-reliability recommender, and nationwide coverage — can be built from
that file alone, with **zero RailRadar quota and zero external calls on the
request path**.

That changes the shape of the whole upgrade. RailRadar drops from "required
integration" to "optional gap-filler", which is the right place for a 500
requests/month quota to sit. Open-Meteo stays, and the national rail weather
grid turns out to be small enough to pre-fetch whole.

Three things you should know before approving:

1. **The fog warning layer has never worked in the API.** VERIFIED today:
   `gatetime/warnings.py:100` reads `weather["station"]`, the weather artefact's
   column is `waypoint`, so every `/search` raises `KeyError`, the adapter
   catches it, and the response carries `sources_failed: ["weather"]` and a
   `source_error` notice instead of a fog warning. The project's headline
   thesis is, right now, a one-line bug away from being visible. The A5 report's
   "four route-level warnings" are three data-status notices and the historical
   association — no fog warning among them.
2. **RailRadar does not document a per-station *arrival* delay for a past run.**
   VERIFIED in the live docs: `GET /v1/trains/{n}/live?date=` returns a `route[]`
   with `scheduledArrival`, `scheduledDeparture`, `actualDeparture` and
   `delayDeparture` — but no `actualArrival` or `delayArrival` in any example.
   Your feature 1 asks for arrival *and* departure delay at each station.
   **Hugging Face has both; RailRadar, as documented, has only departure.**
   This settles your instruction to "verify that RailRadar provides the required
   station-level historical data before implementing the feature": as documented,
   it does not, and the feature must be built on Hugging Face.
3. **The deployed request path is deliberately network-free, and I propose
   keeping it that way.** `GATETIME_OFFLINE=1` is set on the function and
   `weather.fetching_allowed()` refuses a fetch inside Lambda regardless. A3
   proved no public request opens a socket. Letting a public, unauthenticated
   endpoint trigger upstream fetches would hand a stranger your RailRadar quota
   and your Open-Meteo rate limit. The design below keeps every upstream call in
   a local build script, exactly as A1 did, and adds **no new AWS resource
   type**.

---

## 1. What the data actually supports

### 1.1 Hugging Face `pjay-in/indian-railways-delays` — VERIFIED today

Probed directly against `main` (not the viewer), 18 Dec 2026:

| fact | value |
| --- | --- |
| daily files | 67, `data/2026/10/2026-10-10` → `data/2026/12/2026-12-17` |
| latest commit | `2539816`, pushed 2026-12-17 19:00 UTC |
| one gap in the daily series | 2026-10-25 → 2026-10-28 (two missing days) |
| Kaggle config | 368 files, 2025-02-08 → 2026-02-10 |
| **coverage gap** | **Feb 2026 → Oct 2026 has no data at all** |
| file size | median 1.57 MB, max 2.71 MB |
| rows per file | ~153,000–158,000 |
| distinct trains per file | 7,684–7,931 |
| distinct station codes per file | ~8,580 |
| stops per run | median 18, p90 33, max 119 |

**The file for date *D* holds the runs that finished on *D*.** VERIFIED: the
2026-12-17 file contains `start_date` values 12-14 … 12-17, and train 12229
appears in it exactly once, with `start_date` 2026-12-16 (it departs Lucknow at
night and arrives in Delhi next morning). Checking four consecutive files
returned exactly one run of 12229 per file, each one day earlier.

**Consequence for feature 2:** "the four most recent completed trips" of a daily
train needs **four consecutive daily files, ~6 MB**. A weekly train needs files
spanning four weeks. This is the single most important sizing fact in the
upgrade, and it is why the recent-trips index is built once per day rather than
per request.

**Reporting completeness is partial and must be shown, never interpolated.**
VERIFIED on 2026-12-17: `actual_arrival` is non-null on **60.8%** of stop rows;
`arrival_reported` is `True` on 95,953 rows and `False` on 61,932. Your brief's
"missing records" category is not an edge case — it is two fifths of the rows.

A worked example, read straight out of the file — this is feature 1 in one
query, and it is exactly the story your brief asks for:

```
12229 LUCKNOW MAIL, start_date 2026-12-16, status completed
  seq station   scheduled_arrival       actual_arrival     arr_delay  dep_delay
   1  LKO                   —                     —              —          0
   2  HRI       2026-12-16 23:34       2026-12-17 00:24         50         50
   3  SPN       2026-12-17 00:34       2026-12-17 02:15        101        107
   4  BE        2026-12-17 01:37       2026-12-17 03:43        126        124
   5  RMU       2026-12-17 02:28       2026-12-17 04:49        141        141
   6  MB        2026-12-17 03:25       2026-12-17 05:29        124        125   <- 17 min recovered
   7  HPU       2026-12-17 04:55       2026-12-17 07:31        156        154
   8  GZB       2026-12-17 06:01       2026-12-17 08:41        160        161
   9  NDLS      2026-12-17 07:00       2026-12-17 10:09        189          —
```

Note also that this route — LKO, HRI, SPN, BE, RMU, MB, HPU, GZB, NDLS — shares
**only LKO, GZB and NDLS** with the eight waypoints hard-coded in
`gatetime/config.py`. Route geography must come from the data per train, not
from the corridor constant. That constant stays for the frozen v2 routes.

**The delay decomposition the brief asks for is well defined.** For consecutive
reporting stops *i*, *i+1*:

- running gain/loss between stations = `arr_delay[i+1] − dep_delay[i]`
- halt gain/loss at a station = `dep_delay[i] − arr_delay[i]`
- "time recovered" = the sum of the negative terms; "additional delay
  accumulated" = the sum of the positive terms.

A null on either side breaks the chain. PROPOSED: emit an explicit
`{"segment": "SPN→BE", "status": "not_reported"}` rather than bridging the gap.

### 1.2 RailRadar — VERIFIED in the live docs today

Docs are at `https://railradar.in/docs` (the `api/docs` and `docs.railradar.in`
hosts in older notes are 404 and NXDOMAIN respectively). 28 endpoints, all GET
except the two journey-planner POSTs.

| what the brief needs | endpoint | verdict |
| --- | --- | --- |
| timetable discovery between stations | `GET /v1/trains/between/{from}/{to}` | **usable.** Returns `from.departure`, `to.arrival`, day offsets, `train.runDays`, `runningDaysBitmap`, `distance`, `totalHaltsBetween`. 1 request |
| full schedule + station coordinates | `GET /v1/trains/{number}` | **usable and high value.** `route[]` carries `station {code, name, lat, lng}`, `arrival`, `departure`, day offsets, `distance`. One request yields a train's entire route geography |
| missing journey records | `GET /v1/trains/{n}/live?date=` | **partial.** Past dates accepted, `403 HISTORICAL_NOT_INCLUDED` beyond 30 days. `route[]` has `scheduledArrival`, `scheduledDeparture`, `actualDeparture`, `delayDeparture`, `provenance` — **no documented `actualArrival` / arrival delay** |
| cancellations and diversions | `GET /v1/trains/exceptions` | **usable, best value in the API.** Network-wide in one request, with `summary{}` |
| per-station historical averages | `GET /v1/trains/{n}/delay` | usable; `arrivalDelayMinutes` / `departureDelayMinutes` per stop, `punctualityPercentage`. **Averaging window is not stated in the docs** — so it cannot be described to a user as "last N days" |
| station coordinates in bulk | `GET /v1/lookup/stations` | **not usable for geography.** Returns a flat `{code: name}` dictionary only — no lat/lng |

Quota, VERIFIED: free tier **500 requests/month, 30/minute**, counted from the
billing-period start, not the calendar month. Every request on a valid key
counts whatever its status code; 401 and 403 do not count. Headers:
`X-RateLimit-Limit-Month`, `X-RateLimit-Remaining-Month`,
`X-RateLimit-Limit-Min`, `X-RateLimit-Remaining-Min`. No `Retry-After`
documented. No overage charges.

**There is no RailRadar key anywhere in this project.** VERIFIED: no `.env`, no
`RAILRADAR_API_KEY` in the environment, and the deployed function's environment
holds none — `/search` already reports `"RailRadar": {"ok": false, "reason":
"no API key"}`. So **no RailRadar claim in this repository has ever been tested
against the live API.** Treat every RailRadar row above as documentation, not
behaviour, until U1 spends one request to confirm it.

### 1.3 Open-Meteo — VERIFIED today, by request

I ran both hosts rather than reading about them:

- **25 coordinates in one request works.** `historical-forecast-api`, 25
  comma-separated lat/lon pairs spanning Lucknow to Karnataka, 8 hourly
  variables, 2026-12-14 → 2026-12-17: **HTTP 200, 25 location objects, 96 hours
  each, 138 KB.** The docs do not state a maximum number of locations; 25 is now
  a measured floor, not an assumption.
- **Recent past is available.** The same request returned data through
  2026-12-17, so the historical-forecast host is current to within about a day.
  The docs do not state the lag; this measurement is the only evidence.
- **The live forecast host serves visibility over India.** `api.open-meteo.com`
  with `forecast_days=7&past_days=2`: 216 hourly values, `visibility` non-null
  on all 216, units `m`.
- Free tier, VERIFIED on the pricing page: 600/min, 5,000/hour, 10,000/day,
  300,000/month, no API key, CC BY 4.0 attribution required, non-commercial only.
  Counting rule quoted: "Requests for data covering more than 10 weather
  variables or extending over a period of more than 2 weeks for a single
  location are considered multiple API calls." **The rule for multiple
  locations is not stated** — ASSUMED to scale with location count; U1 measures
  it by watching for 429s.

**The national rail weather grid is small.** VERIFIED by computation over the
8,697 stations that have coordinates:

| grid | distinct cells nationwide |
| --- | --- |
| 0.25° (~25 km) | **2,082** |
| 0.5° (~50 km) | **843** |

And per train run (2026-12-17 file, 8,061 runs): median 18 stops collapse to a
**median of 5 distinct 0.25° cells**, p90 18, p99 41. So one Open-Meteo request
of ≤25 coordinates covers a typical route outright, and snapping to a grid makes
the cache shared between every train on the same corridor.

Sizing the artefact from the existing one (149,184 rows in 1.54 MB = **10.3
bytes/row**, VERIFIED): a national 0.5° grid over 4 past days + 7 forecast days
is 843 × 264 h = 222,552 rows ≈ **2.3 MB**. At 0.25°, ≈ **5.7 MB**. Both are
fine for an S3 artefact loaded once per container. ASSUMED: compression holds at
roughly 10 bytes/row for the wider grid — U1 measures it.

### 1.4 Station geography — VERIFIED, and short of the brief

`datameet/railways` is CC0 but the file in the old notes (`stations.geojson`)
is 404; the live path is **`stations.json`, 1.86 MB, 8,990 features, 8,697 with
both a code and coordinates**. Spot-checked against the plan's own fixtures:
LKO `26.8307, 80.9253`, NDLS `28.6423, 77.2200`, CNB `26.4542, 80.3510` — all
correct.

Measured against the station codes the rail data actually uses (2026-12-17):

| measure | coverage |
| --- | --- |
| distinct station codes matched | **88.2%** (7,561 of 8,576) |
| stop *rows* matched | **93.4%** |
| trains whose **every** stop has coordinates | **57.9%** |

Ahmedabad (`AMD`) is among the misses, so this is staleness, not obscurity.

**Consequence:** "weather warnings wherever station coordinates are available"
(your feature 5) means, with datameet alone, about 93% of stops and *full* route
coverage for only ~58% of trains. PROPOSED: datameet first (free, offline,
bundled), and `GET /v1/trains/{number}` to fill a route's gaps — one RailRadar
request per train, cached permanently, since station coordinates do not change.
Stations still without coordinates are rendered as "no weather data for this
stop", never silently dropped.

---

## 2. What already exists and is reusable

| component | reuse |
| --- | --- |
| `gatetime/raildata.py` | **the loader pattern, not the function.** `load_stops()` hard-filters to 16 corridor codes and concatenates every file. The new work needs per-train and per-pair reads from a few recent files; same `hf_hub_download` + `filters=` pushdown, new entry points. Pushdown measured at **0.11 s for one train out of 158k rows** |
| `gatetime/weather.py` | **`add_fog_flags` verbatim**, `fetch_hourly` with a waypoint dict passed in (it already accepts one). `fetching_allowed()` is the guardrail the new ingest must respect — the build script sets `GATETIME_ALLOW_FETCH=1`, the serving path never does |
| `gatetime/warnings.py` | **the `Warning` dataclass and the four claim kinds verbatim.** This is the single most valuable thing in the repository for this upgrade: `FORECAST` vs `HISTORICAL` vs `OBSERVED` vs `DATA_STATUS` is exactly the distinction your brief asks for when it says not to present weather as a confirmed cause |
| `gatetime/context.py` | **the dedupe + per-train relevance machinery verbatim.** `applies_to_train()` already recomputes relevance from a train's own stations and window |
| `gatetime/cachestore.py` | **verbatim.** Kind-keyed TTLs (`gt:<kind>:<parts>`), epoch-seconds expiry, expired-is-absent on read, cache-failure-is-a-miss. New kinds slot into `TTL_BY_KIND` |
| `api/artefacts.py` | **the manifest pattern verbatim.** New artefacts are new `SERVING` entries |
| `api/engine.py` | **the two-load-path pattern verbatim**; new stores get the same precomputed/history split |
| `gatetime/tier1.py`, `tier2.py` | **frozen, untouched.** Feature 4 is these engines as they stand |
| `web/` | 22.7 KB, five files, no build step, no npm. Extend in place; the no-build property is worth protecting |

**Not reusable:** `config.WAYPOINTS`, `ORIGIN_STATIONS`, `DEST_STATIONS` and
`DELHI_APPROACH` are corridor constants. They stay, unchanged, serving the v2
routes. Nothing new reads them.

---

## 3. Architecture

### 3.1 The one decision everything else follows from

**PROPOSED: the public request path continues to make zero outbound calls.**

Every upstream fetch — Hugging Face, Open-Meteo, RailRadar — happens in a local
build script that writes artefacts to S3, exactly as checkpoint A1 did. Lambda
reads S3 and DynamoDB and nothing else.

Why this and not a bounded synchronous fetch:

- The endpoint is public and unauthenticated, and CORS is not authentication
  (A3 proved this in a real browser). A fetch on the request path means a
  stranger with `curl` can spend your 500 RailRadar requests in under a minute,
  and `X-RateLimit-Remaining-Month` gives you no way to get them back.
- The function's timeout is **15 s** (VERIFIED). Open-Meteo's own client
  timeout in this repo is 120 s across four tries.
- A1–A5's central evidence — byte-identical local and deployed responses — only
  holds because both read the same frozen artefacts.

**Cost of the decision, stated plainly:** the "live weather forecast" of feature
3 is as fresh as the last artefact build, not as fresh as the request. With a
daily build that is up to 24 h old; the response must say so, with the fetch
timestamp, and the frontend must show it. ASSUMED: a 24-hour-old fog forecast is
still useful for a journey 1–7 days out. That is a judgement; say so in the UI.

**Rejected, and why:** an EventBridge-scheduled ingest Lambda. It would make the
data self-refreshing, but it adds a schedule, a second function, a second IAM
grant and a second log group, and `CLAUDE.md` forbids "scheduled jobs beyond
those the plan justifies". A `py -3.11 scripts/NN_build_upgrade_artefacts.py`
run before the demo justifies nothing new. If you want it automated later, it is
one checkpoint of its own, after this upgrade lands.

### 3.2 New data flow

```
LOCAL BUILD (scripts/, run by hand, GATETIME_ALLOW_FETCH=1)
  HF daily files (last ~10)          ──┐
  datameet stations.json             ──┼─> station master  -> S3  (~250 KB)
  RailRadar /trains/{n} for gaps  (opt)─┘
  HF daily files                     ──-> recent_trips.parquet -> S3  (~6-10 MB)
  Open-Meteo historical+forecast     ──-> weather_grid.parquet -> S3  (~3-6 MB)
  RailRadar /trains/exceptions (opt) ──-> exceptions.json  -> S3  (~100 KB)

REQUEST PATH (Lambda, no network beyond S3/DynamoDB)
  /trains/{n}/performance  <- recent_trips + weather_grid + station master
  /recommend               <- recent_trips + station master (+ tier1 where covered)
  /search /reassess /replay /health  <- UNCHANGED, contract 2.0, byte-identical
```

### 3.3 New modules (PROPOSED)

| file | responsibility |
| --- | --- |
| `gatetime/stations.py` | the station master: code → name, lat, lon, source. Built from datameet, gap-filled from RailRadar, bundled as an artefact |
| `gatetime/recent.py` | recent completed journeys: per-train stop sequences, the delay decomposition, trip selection ("four most recent *completed*", not four calendar days) |
| `gatetime/perf.py` | feature 1's report object: per-station delays, accumulation, recovery, the progression series, and the matched weather rows |
| `gatetime/reliability.py` | feature 2's recommender: observed success rate against a deadline, median / worst recent delay, buffer, and the separate buckets for cancelled, diverted and missing |
| `gatetime/wxgrid.py` | grid snapping, the national grid build, and point-in-time matching of a stop's actual (or scheduled) passage hour to a grid cell-hour |
| `api/upgrade.py` | the new routes, kept out of `api/main.py` so the frozen routes stay auditable |
| `gatetime/connect.py` | **added 19 Dec (§14)** — feature 6: multi-train journey reconstruction in chronological alignment, and the per-connection and whole-journey counts |

`gatetime/warnings.py` gains fog warnings for an arbitrary route — and the
`station`/`waypoint` defect is fixed there, with a regression assertion.

### 3.4 API contract

`CLAUDE.md`: "API contract is **v2** and frozen". I am taking that literally.

**PROPOSED:** the four existing routes keep `contract_version: "2.0"` and stay
byte-identical, asserted by the existing suite. The new routes declare
`contract_version: "3.0"`. The API serves two contract versions at once, keyed
by route; v2's five rules continue to govern the v2 routes, and v3 inherits all
five plus the NaN→null serialisation rule.

New routes:

| route | method | purpose |
| --- | --- | --- |
| `/trains/{train_number}/performance` | GET | feature 1. `days` (default 3, max 7) |
| `/recommend` | GET | features 2 + 4. `from`, `to`, `date`, `deadline`, `last_mile_min` |
| `/stations` | GET | typeahead over the station master. `q`, `limit` |

Station validation on the new routes is against the **station master**, not
`ORIGIN_STATIONS` / `DEST_STATIONS`. `_check_station` is not modified; a new
validator lives in `api/upgrade.py`.

`/recommend` returns recent and historical reliability as **two sibling blocks
that are never combined**:

```json
{ "contract_version": "3.0",
  "trains": [
    { "train_number": "12229", "train_name": "LUCKNOW MAIL",
      "recent": { "trips_considered": 4, "met_deadline": 3,
                  "observed_success_rate": "3 of 4",
                  "median_delay_min": 124.0, "worst_delay_min": 189.0,
                  "buffer_min": 51.0,
                  "trips": [ {"start_date": "2026-12-16", "delay_min": 189.0,
                              "met": false, "outcome": "completed"} ],
                  "excluded": { "cancelled": 0, "diverted": 0,
                                "partially_cancelled": 0, "no_record": 1 } },
      "historical": { "available": true, "n_runs": 297, "p_miss": 0.176,
                      "median_delay": 5.0, "range_low": -1.0,
                      "range_high": 78.6, "verdict": "Risky",
                      "engine": "tier1", "coverage": "validated_corridor" },
      "warnings": [], "context_refs": ["ctx_1"] } ] }
```

Four rules the new contract adds, each asserted in its checkpoint:

1. **`recent` and `historical` are never merged into one score.** There is no
   weighted blend, no composite index, and no field that mixes them. Your brief
   asks for this and the validation record (PLAN.md §9c/§9d) demands it.
2. **`observed_success_rate` is a string of the form "k of n", not a
   probability.** A float invites a reader to treat 4 trips as a 75%
   probability. If a float is ever needed it is named
   `observed_success_fraction` and carries `n` beside it everywhere.
3. **`historical.available: false` never blocks `recent`.** A train outside the
   validated corridor gets a full recent block and an explicit
   `"coverage": "outside_validated_history"`.
4. **A weather warning never appears inside `recent` or `historical`.** It lives
   in `warnings` / `context`, carries `kind: "forecast"` or
   `"historical_association"`, and no numeric field anywhere is derived from it.
   This is `CLAUDE.md`'s "a warning never changes a number", carried into v3.

### 3.5 Recommendation logic — PROPOSED, deliberately dull

> Among trains with at least 3 of 4 recent trips meeting the deadline, pick the
> one with the largest median buffer. If none reaches 3 of 4, say so plainly and
> rank by median buffer without recommending any.

No weights, no composite score, no tuned thresholds — your brief forbids
arbitrary weighted scoring, and nothing here has been validated. Ties and
near-ties are shown, not broken silently.

---

## 4. Cost and quota

### 4.1 AWS — VERIFIED state today

Account `801356803040`, `ap-southeast-2`. One Lambda `gatetime-api`
(python3.12, 1769 MB, **15 s timeout**, 64.4 MB zip, `/tmp` 512 MB, no reserved
concurrency), one bucket `gatetime-artefacts-801356803040`, one table
`gatetime-cache` (on-demand, **capped at 10 read / 10 write units**, 0 items),
one HTTP API, one Amplify app. Account concurrency ceiling **10**. Unzipped
code-size limit 250 MB; the package is 64 MB.

| change | cost | note |
| --- | --- | --- |
| +4 artefacts in S3 (~10–17 MB) | **< $0.01/month** | lifecycle policy as per `CLAUDE.md`; no new bucket |
| Lambda reads them at cold start | **~$0** under 1M requests | but see the risk below |
| new routes, same function | **~$0** | no new function, no new log group |
| DynamoDB | **~$0** | new cache kinds only |
| Amplify | unchanged | more JS in the same five files, still no build |
| **new AWS resource types** | **none** | the whole point |

Total marginal AWS cost: **well under $1 against the $160 credit balance**,
and the `CLAUDE.md` $10 development ceiling is not threatened.

**The real AWS risk is not money, it is the 15 s timeout.** Adding ~10–17 MB of
artefact downloads to a cold start, on a function whose `/search` already costs
~1.8 s end to end, could push a cold `/recommend` past 15 s. PROPOSED
mitigation, in order: load the new artefacts **lazily, per route** (so
`/health` and `/search` are untouched); keep `recent_trips.parquet` narrow
(the ~12 columns actually used, recent days only); and if a cold
`/recommend` still exceeds ~8 s, raise the timeout to 29 s — a configuration
change, not a new resource, and the gateway's integration timeout allows it.
U2 measures this before U4 touches anything.

### 4.2 External APIs

| source | per artefact build | monthly at 1 build/day |
| --- | --- | --- |
| Hugging Face | ~10 file downloads, ~15 MB | free, unmetered; anonymous rate limits apply — ASSUMED adequate, U1 confirms |
| Open-Meteo 0.5° national grid | **34 requests** (843 cells ÷ 25) | ~1,020/month against 300,000 | 
| Open-Meteo 0.25° national grid | 84 requests | ~2,520/month |
| datameet | 1 download, 1.86 MB | effectively never (coordinates do not change) |
| **RailRadar — the whole upgrade** | **0 required** | — |
| RailRadar, optional enrichment | ≤ 30/build, floored at 300 remaining | ≤ 150/month if used sparingly |

RailRadar's role, PROPOSED and bounded:

- `GET /v1/trains/exceptions` — 1 request, network-wide cancellations, highest
  value per request in the API.
- `GET /v1/trains/{number}` — only for trains whose route has coordinate gaps,
  cached **permanently** (no TTL), hard-capped per build.
- `GET /v1/trains/between/{from}/{to}` — only to catch trains that did not run
  in the recent window (a weekly service on a day the index does not cover).
- `GET /v1/trains/{n}/live?date=` — **not used.** It cannot supply the arrival
  delays feature 1 needs, and 30 days is less history than Hugging Face gives
  for free.
- `config.RAILRADAR_MONTHLY_FLOOR = 300` is already in the repo and is enforced
  by the build script, which refuses to spend below it and logs
  `X-RateLimit-Remaining-Month` on every call.

---

## 5. Impact on completed checkpoints

| checkpoint | impact |
| --- | --- |
| A0 guardrails | none |
| A1 S3 artefacts | **additive.** New keys in `SERVING`; existing five untouched |
| A2 Lambda | **code change + possible timeout change.** Byte-identical-envelope assertion must still pass for the four v2 routes |
| A3 API Gateway | **three new routes.** The gateway declares routes explicitly, so each needs adding; an undeclared path must keep 404-ing with no Lambda invoked. Throttle 5/5 and burst 5 unchanged |
| A4 DynamoDB | **additive.** New kinds in `TTL_BY_KIND`; the 10/10 unit cap must be re-checked against any new per-request reads |
| A5 Amplify | **frontend change, no infrastructure change.** No build step must be introduced; `config.js` ↔ `app.json` URL assertion must still hold |
| T1 / T2 engines | **none. Frozen and untouched**, per `CLAUDE.md` |
| T3 contract v2 | **not modified.** New routes carry a new version; the five v2 rules keep governing the v2 routes |
| Regression suite `00`, `11`–`16` | must stay green, unchanged, at every checkpoint |

**The one unavoidable regression risk:** fixing the `station`/`waypoint` defect
*changes the `/search` response* — `sources_failed` empties and real fog
warnings appear where a `source_error` notice used to be. That is a bug fix the
project wants, but it breaks any stored fixture of the old envelope. PROPOSED:
fix it in U2, re-record the affected assertions in the same commit, and state
the before/after in the checkpoint report rather than quietly re-baselining.

---

## 6. Phased plan — four checkpoints

Each has a script under `scripts/`, runs its own assertions, and is committed
only when green, alongside the full regression suite. **U1–U3 touch no AWS
resource and cost nothing. Only U4 deploys, and only with your approval and a
pre-deployment report.**

> **Amended 19 Dec 2026.** A fifth checkpoint, **U5 — multi-train journey
> feasibility**, was added after U3 closed and is specified in full in §14. It
> is local, costs nothing and creates no AWS resource, and §14.9 proposes
> running it **before** the U4 deployment so there is one deployment rather
> than two. U1, U2, U2b and U3 are closed; U4 is written and awaiting approval.

### U1 — data foundation (local, no AWS, no deploy)

`scripts/29_checkpoint_U1.py`

Builds: the station master, the recent-trips index, the national weather grid,
and — if a RailRadar key is provided — exactly the handful of calls needed to
confirm the documented behaviour.

**Acceptance criteria**

1. Station master holds ≥ 8,500 codes with coordinates; LKO, NDLS, CNB, MB, BE,
   HPU, GZB match the values recorded in §1.4 to 4 decimal places.
2. Coordinate coverage is **measured and reported, not asserted to a target**:
   % of codes, % of stop rows, % of trains with a complete route. The report
   must state the figure, and the figure must not be rounded up.
3. Recent-trips index covers ≥ 7,500 distinct trains and ≥ 8,000 distinct
   station codes; every row carries `status`, both reporting flags, and both
   delay columns.
4. **Leak-free, per `CLAUDE.md`:** every trip in the index is `status ==
   "completed"` **and** has a recorded arrival at its final stop. An assertion
   fails the build if any trip is selected on start date alone. This defect has
   been found twice in this project; the assertion is non-negotiable.
5. "Four most recent completed trips" is proven on at least one daily train and
   one non-daily train, showing it is not four calendar days.
6. Weather grid build issues the measured number of requests (≤ 90), logs each
   response status, and the artefact's measured size is recorded. Any 429 fails
   the checkpoint rather than being retried into submission.
7. Artefact total ≤ 20 MB, and each file's size is recorded in the manifest.
8. **RailRadar:** either (a) no key, and the checkpoint records "untested" for
   every RailRadar claim, or (b) a key, and ≤ 5 requests confirm —
   `/trains/{n}` returns `lat`/`lng` per stop, `/trains/{n}/live?date=` does or
   does not carry `actualArrival`, and `X-RateLimit-Remaining-Month` is logged
   before and after. **The §1.2 arrival-delay finding is documentation until
   this runs.**

*Fallback if HF rate-limits anonymous downloads:* authenticate with a read-only
HF token, or commit the ten daily files' extract as a fixture. Either way the
demo must run with the network unplugged.

### U2 — the two new engines (local, no AWS, no deploy)

`scripts/30_checkpoint_U2.py`

**Acceptance criteria**

1. The 12229 / 2026-12-16 report in §1.1 reproduces exactly: 9 stops, arrival
   delays 50 → 189, the 17-minute recovery at MB identified as recovery, and
   accumulation and recovery summing to the end-to-end delay.
2. Unreported stops appear as explicit gaps. An assertion fails if any
   segment's delay is interpolated across a null.
3. Weather is matched to each stop's **actual** passage time where reported and
   its scheduled time otherwise, and the response says which it used per stop.
4. **No weather value reaches any numeric field.** A test mutates the weather
   grid to dense fog at every cell-hour and asserts every number in both new
   responses is bit-identical, and only `warnings` changes. This is the
   `CLAUDE.md` rule, tested rather than trusted.
5. `recent` and `historical` blocks are independently computed: a test removes
   the Tier 1 artefact entirely and asserts `recent` is unchanged and
   `historical.available` is `false`.
6. Cancelled, diverted, partially-cancelled and no-record trips are counted in
   `excluded` and **never** in `trips_considered`.
7. The `station`/`waypoint` defect is fixed, `sources_failed` is empty on a
   `/search` with weather present, and a real fog warning is produced for a
   recorded foggy date. The before/after envelope diff is recorded.
8. Cold-path timing measured locally: artefact load + one `/recommend` over
   ≥ 10 candidate trains, reported in seconds. **If it exceeds 8 s, U4's plan
   must include the timeout change.**
9. Full regression suite (`00`, `11`–`16`) green, and the four v2 routes
   byte-identical apart from the fog fix in (7).

### U3 — API and frontend (local, no AWS, no deploy)

`scripts/31_checkpoint_U3.py`

**Acceptance criteria**

1. Three new routes answer under `uvicorn`; all four v2 routes still answer
   `contract_version: "2.0"` and byte-identically.
2. New routes accept arbitrary station codes validated against the station
   master, and reject unknown codes with 422 naming the code.
3. `observed_success_rate` is a string; a test greps the whole response for any
   float field that mixes recent and historical evidence and fails if one
   exists.
4. The `+` encoding rule holds on every new route: `%2B05%3A30` present, no
   bare `+`, and the unencoded form refused with 422 — the A5 assertion,
   re-run against the new query builders in `web/query.js`.
5. Frontend still has **no build step and no npm dependency**, and
   `config.js` still equals `aws/amplify/app.json`.
6. The station-wise delay graph renders from the API's own series, is readable
   at 375 px, and shows gaps as gaps.
7. Every weather element on the page carries its fetch timestamp and the words
   that it is a model forecast, not a measurement, and is not presented as a
   cause of any delay.
8. `/recommend` renders a recommendation, the "k of n" phrasing, and the
   excluded buckets as separate rows.

### U4 — deploy (**requires explicit approval and a pre-deployment report**)

`scripts/32_deploy_U4.py` + `scripts/33_verify_U4.py`

Before anything: the `CLAUDE.md` pre-deployment report — authentication status,
account plan, remaining credits, active budgets, IAM permissions, proposed
resources, estimated deployment and monthly cost, overrun scenarios, cleanup
procedure. Every new object recorded with its teardown command.

**Acceptance criteria**

1. New artefacts in the existing bucket under existing prefixes; **no new
   bucket, table, function, schedule or role.** Any IAM change derived from the
   **live** policy, asserted statement by statement, previous version retained
   as rollback.
2. Three new routes declared on the existing HTTP API; an undeclared path still
   404s at the gateway with **no Lambda invoked**; throttle still 5/5.
3. Deployed responses byte-identical to local for all seven routes.
4. **The request path still opens no socket.** The A3 test re-run with
   `socket.socket` raising: every route answers 200.
5. Cold `/recommend` and cold `/trains/{n}/performance` both complete inside the
   function timeout, with the measured durations recorded.
6. CORS unchanged; the Amplify origin still the only non-dev origin.
7. Cost reported as of deployment, gross and net, with credits before and after.
8. Teardown verified: the new artefacts' delete commands run in a dry run, and
   `scripts/27_teardown_a5.py` still subtracts rather than overwrites.

---

## 7. What I am deliberately not doing

- **Email notifications and EventBridge (A7).** Your brief deprioritises them
  and `CLAUDE.md` says to cut A7 first.
- **Nationwide Tier 1 history.** The Kaggle config is 368 files with
  reconstructed arrivals, null reporting flags and no cancellations, and there
  is **no data at all between Feb and Oct 2026** (VERIFIED §1.1). Building
  nationwide distributions on it would extend a *validated* engine onto
  unvalidated data. Feature 4 therefore stays inside the corridor coverage it
  was validated on — which is what your brief asks for.
- **Any change to Tier 1 or Tier 2.** Frozen.
- **RailRadar `/journeys/plan`.** PLAN.md §4 already rejected wrapping it.
- **Automatic polling of anything.** No scheduler, no background refresh, no
  retry loop against a metered API.

---

## 8. Open questions — answered 18 Dec 2026

| question | decision |
| --- | --- |
| Weather grid resolution | **0.5°**, kept configurable in `config.WX_GRID_DEG`, limitations documented there and printed by the checkpoint |
| Primary source for recent performance | **Hugging Face.** RailRadar stays optional, for retrospective gap-filling only |
| Incremental refresh | **required.** The index is one file per collection day and a rerun refetches nothing; *where* the refresh runs is settled before U4 |
| Tier 1 / Tier 2 | **preserved, untouched** |
| The weather adapter defect | fixed in **U2**, with full regression |
| Genuine live reassessment | **a separate integration requirement**, not part of this upgrade |
| Contract versioning (§3.4) | still open — proposal stands: v2 routes keep `"2.0"`, new routes declare `"3.0"` |
| Timeout (15 s → 29 s) | still open — decided at U4 on U2's measurement |

---

## 9. U1 result — the data foundation is in place (18 Dec 2026)

`scripts/29_checkpoint_U1.py`: **38 checks green, 4 stated limitations.** Full
regression suite (`00`, `11`–`16`) green alongside it, **7 of 7, zero failures**.

**Entirely local.** No AWS call, no AWS resource, no upload, no change to the
deployed stack. Outbound requests went to Hugging Face, `raw.githubusercontent.com`
and Open-Meteo only, and only because the build script sets
`GATETIME_ALLOW_FETCH` itself — `gatetime.weather.fetching_allowed()` still
refuses everywhere else, Lambda included. **RailRadar quota spent: zero.**

### Artefacts

| artefact | size | what it is |
| --- | --- | --- |
| `stations.parquet` | 0.35 MB | 9,923 codes → name, lat, lon, source |
| `weather_grid.parquet` | 1.77 MB | 829 cells × 336 hours, 278,544 rows |
| `recent/2026-12-08…17.parquet` | 16.97 MB | 10 collection days, 1,565,618 stop rows |
| **total** | **19.10 MB** | largest single file 1.77 MB |

### Coverage — measured, not targeted

| measure | figure |
| --- | --- |
| trains in the index | **10,222** |
| distinct station codes | **8,606** |
| runs in the index | **81,625** |
| completed runs | **75,532** |
| station codes with coordinates | 8,697 of 9,923 — **87.6%** |
| stop rows with coordinates | **93.6%** of 1,565,618 |
| **trains located end to end** | **56.5%** |
| stops matched to a weather hour (200-run sample) | **92.9%** |
| arrival / departure delay non-null | **62.4%** of stop rows |
| stop sequences that are whole runs (seq 1..n) | 99.50% |

Outcome buckets, which the API presents separately and never averages:
**completed 75,532 · cancelled 2,529 · partially cancelled 1,373 ·
incomplete 1,126 · not started 518 · diverted 335 · no record 212.**

### Freshness

Newest collection file **2026-12-17**, newest completed run **2026-12-17** —
**one day behind today**, over a contiguous 10-day window. A rerun **fetched 0
files and reused 10**, so daily incremental update is demonstrated, not
asserted.

### Weather

829 cells at 0.5° for 7,582 located stations, fetched in **34 requests** of 25
coordinates — against a free allowance of 10,000/day. One forecast-host request
carries past and future, so the grid spans **2026-12-11 00:00 → 2026-12-24
23:00**: 7 days back for feature 1 and 7 forward for feature 3, from one
artefact and one model family. Visibility has real dynamic range — **minimum
40 m**, median 9,360 m — so the fog signal survives the grid.

A typical route's **17 stops collapse to 2 grid cells**, which is what makes one
fetch serve a whole corridor.

### Two defects this checkpoint found

1. **`groupby().last()` took the last non-null value of each column
   independently.** A run whose final station never reported was handed an
   *earlier* station's `actual_arrival` and that station's delay, and scored as
   completed on evidence from the middle of the route — the same shape of leak
   this project has already been bitten by twice. Found by U1.3's *constructed*
   case, which blanks the final arrival of a real completed run and asserts the
   trip is reclassified. Fixed with `drop_duplicates(keep="last")`, which keeps
   the row and its nulls. **212 runs moved from `completed` to `no_record`.**
   The same NaN-skipping trap was fixed in `eligible_trains` and
   `pair_timetable` before it could bite.
2. **The "not four calendar days" check was sampling the busiest trains**, which
   are daily by definition and can only ever span four days. Recomputed over
   every train: **1,115 of 7,891** trains with four completed trips needed more
   than four calendar days, the widest spanning **10 days** — train 11754's four
   most recent completed trips are 16, 14, 12 and 7 December, with one
   `incomplete` run excluded in between.

### Stated limitations

1. **43.5% of trains have at least one stop with no known coordinate.** Those
   stops get no weather and must render as gaps — never a neighbour's reading.
   `datameet` is ~2016 vintage and misses Ahmedabad, so this is staleness, not
   obscurity. RailRadar `/v1/trains/{number}` would close it at one request per
   train, cached permanently; that path is built in U2 only if a key exists.
2. **At 0.5° a cell is ~56 km across**, so two stations up to ~78 km apart can
   share one reading, and the median located station sits **21.3 km** from the
   point its weather was read at. A reading describes a stretch of route, never
   a platform, and the UI must say so.
3. **No `RAILRADAR_API_KEY` is present**, so every RailRadar claim in §1.2
   remains documentation rather than behaviour — including the central finding
   that `/v1/trains/{n}/live?date=` carries no `actualArrival`. Nothing in U1
   depends on it.
4. **A rerun that reuses the weather grid does not re-prove the request count.**
   The 34 requests were measured on the build run; `--verify` issues none and
   says so rather than implying it re-checked.

### Not yet done, carried into U2

- The `station` / `waypoint` weather-adapter defect is **not** fixed yet. It
  belongs to U2, per your decision, and `/search` still reports
  `sources_failed: ["weather"]` until then.
- Cold-path timing for `/recommend` is a U2 measurement.
- Genuine live reassessment is a separate integration requirement and is not in
  scope for U1–U4.

---

## 10. U2 result — both new engines, and the weather defect closed (18 Dec 2026)

`scripts/30_checkpoint_U2.py`: **48 checks green, zero failures, 2 stated
limitations.** Full regression suite (`00`, `11`–`16`) green, 7 of 7. Local
only, and run with `GATETIME_OFFLINE=1` so an accidental fetch would raise
rather than quietly succeed on this machine and fail in Lambda.

### The reference run, reproduced arithmetically

Train 12229, 16 December, LKO → NDLS, nine stops:

| | accumulated | recovered | net |
| --- | --- | --- | --- |
| measured | **210.0 min** | **21.0 min** | **189.0 min** |

and `210.0 − 21.0 = 189.0 = 189.0 − 0.0`, the destination's arrival delay less
the origin's departure delay. The identity closes, so "delay accumulated" and
"time recovered" are two halves of one fact rather than two estimates. The
worst stretch is `HRI→SPN` at **+51 min**; the recovery is `RMU→MB` at
**−17 min**, which is the one the brief's example asks for.

Visibility along that run, matched to each **actual** passage hour: 5,280 m at
Lucknow, then **160 m at Rampur, 140 m at Moradabad, 80 m at Hapur, 140 m at
Ghaziabad**, where the delay grew from 141 to 189. Shown beside the delays,
labelled a forecast model rather than a measurement, and — by the test below —
incapable of moving any number.

### A warning never changes a number — tested, not trusted

The whole report is rebuilt against a grid mutated to **10 m visibility and
weather code 45 at every cell-hour**. With the weather fields stripped, the two
reports are identical; with them kept, the readings differ (160 m → 10 m), so
the test is not vacuous. The recommender contains no weather key at all.

### Recent and historical, independently computed

Removing the Tier 1 artefact entirely leaves **every recent block byte-identical**
and the same train recommended; each historical block then says plainly that it
is absent. A train outside the validated corridor gets `p_miss: null` and
`coverage: "outside_validated_history"`, never a number. `observed_success_rate`
is the string `"4 of 4"`. No field named score, combined, weighted, overall or
composite exists anywhere in the response.

Excluded outcomes are counted in their own buckets and never in
`trips_considered` — 15127 with one cancellation, 14003 with three and
therefore **"no completed trips"** rather than a zero.

### Gaps stay gaps

A real run with mid-route reporting gaps (13031, 10 December, 235 unreported
segments) has the identity **withdrawn** rather than fudged. Blanking one
arrival on the reference run produces exactly the two segments it touches —
`SPN→BE` and `BE halt` — and the station stays in the progression series
carrying a null, so a chart can draw the gap. A terminus's missing departure
and an origin's missing arrival are classified `structural`, not missing: before
that distinction existed the identity failed on every complete run.

### Three defects found and fixed

1. **The weather adapter had two layers, not one.** Resolving `station` vs
   `waypoint` only moved the exception from `KeyError` to `TypeError`: the
   artefact's timestamps are tz-naive and a journey window is tz-aware. Both are
   fixed, `/search` now reports `sources_failed: []`, the generic
   `source_error` notice is gone, and a recorded foggy night (25 Dec 2025)
   produces a real **severe** fog warning declaring itself a forecast. The
   defect survived because the T2.4 checkpoint hand-built a frame with a
   `station` column — the test and the artefact disagreed on the schema and
   nothing compared them. U2 asserts against the real artefacts, both of them.
2. **Rebasing a schedule onto `start_date` was wrong for any train boarded
   mid-route.** 20503 and 20505, the Dibrugarh–New Delhi Rajdhanis, reach
   Lucknow at stops 23 and 25 — **two days after their own start date** — while
   the Lucknow→Delhi leg is 7.7 hours. The old rebasing put their arrival two
   days after the traveller asked to travel, gave a slack of **−26 hours**, and
   returned a confident "Don't take" for a train that does the leg before lunch.
   The new engine anchors on the **departure from the traveller's own station**
   and adds the leg's own duration, so every candidate now shows a 7.7–9.4 h
   leg. **The same defect is present in the frozen v2 `/search`** — see the
   decision needed below.
3. **The weather grid was built eagerly and cost 9.05 s.** A dict of all 278,544
   (cell, hour) records was materialised at construction, to answer questions
   about routes touching a median of two cells. Now built one cell at a time:
   **9.05 s → 0.32 s.**

### Cold-path timing, and the timeout question answered

The request path must not read the whole index — concatenating ten collection
files is **7.4–16.3 s**, against a function timeout of 15 s, to answer a
question about one train. `load_for_pair` and `load_for_train` push the
predicate into the Parquet reader, and are asserted to return **identical**
answers to the full load.

| path | cold |
| --- | --- |
| `/recommend` (10 trains) | **2.69 s** — base artefacts 0.90 s + pair load 1.33 s + assess 0.45 s |
| `/trains/{n}/performance` (3 journeys) | **2.21 s** |

Both are inside the 8 s bar, so **U4 does not need the 15 s → 29 s timeout
change.** That open question is closed.

### Stated limitations

1. **These are developer-machine seconds with a warm page cache.** Lambda pulls
   the artefacts from S3 into `/tmp` on a cold container, so U4 must re-measure
   there rather than carry these numbers over.
2. **The corridor weather artefact ends 2026-12-17**, so a v2 `/search` for a
   later journey date has no forecast hours in its window and shows no fog
   warning — correctly, rather than by failing. The U1 grid reaches to
   2026-12-24 and is what the new routes read.

### Decision needed before U3

**The `start_date` rebasing defect exists in the frozen v2 `/search`.**
`api.engine.candidates` applies a `start_date` day offset, so the two Rajdhanis
are listed with an arrival two days out and are scored against a negative slack.
The A5 report saw the symptom — "the Rajdhanis at 13:38 two days later" — and
read it as a chart-scaling problem, which is why the ruler measures slack rather
than clock time. It is a wrong number on a public endpoint, not a layout quirk.

Three options, none taken without your say-so:

1. **Fix it in v2.** It changes `/search` numbers for mid-route trains, so the
   byte-identical assertion is re-baselined and the contract's "frozen" claim
   takes an explicit, recorded exception.
2. **Leave v2 as it is** and let `/recommend` be the correct surface, with v2
   documented as corridor-origin-only.
3. **Restrict v2's candidate list** to trains whose origin stop is the search
   origin, which removes the wrong rows without changing any surviving number.

---

## 11. U2b — the boarding-station anchor: one explicit exception to the v2 freeze

Approved 18 Dec 2026 as Option 1. `scripts/31_rebuild_timetable.py`: **6 checks
green**, impact measured in `data/u2b_impact.json`. Regression suite green, 7 of
7. U1 re-verified (35 checks), U2 re-run (48 checks). Local only; no AWS change.

### The defect

Both surfaces re-dated a recorded run by the day offset between its `start_date`
and its scheduled arrival. **`start_date` is the date the train left its own
origin, which is not the date the passenger boards.** For any train joined
mid-route the two differ by whole days, and the offset was added on top of the
requested journey date — so the arrival landed one or two days after the
passenger intended to travel, the slack went deeply negative, and Tier 1 was
asked, correctly, about a deadline that had already passed.

The clearest case: **20503 and 20505**, the Dibrugarh–New Delhi Rajdhanis, call
at Lucknow at stops 23 and 25 — two days after their own start date — while the
Lucknow→Delhi leg is **7 h 43 m**. The old arithmetic returned a confident
"Don't take" for a train that does the leg before lunch. The A5 report saw the
symptom ("the Rajdhanis at 13:38 two days later") and recorded it as a
chart-scaling quirk; it was a wrong number on a public endpoint.

### The correction

`gatetime/schedule.py` is now the single definition, used by both the frozen v2
`/search` and the new `/recommend`, because the defect came from having the
arithmetic in one place and the assumption in another. The `start_date` offset
is **not used at all**. The leg is anchored on the scheduled departure from the
**passenger's own boarding station**, moved to the requested journey date, and
the arrival is that plus the leg's own duration:

```
departure = journey_date + time_of_day(sched_departure_at_boarding_station)
arrival   = departure + (sched_arrival − sched_departure)
```

The duration is invariant, so a genuinely overnight leg still lands on the next
day and a genuinely multi-day leg still lands days out — those days now come
from the journey rather than from where the train happened to start. A boarding
stop that records no scheduled departure falls back to the arrival and says so
(`rebase_note: "arrival_anchored_no_scheduled_departure"`), rather than
silently anchoring on the worse value.

`timetable.parquet` now carries `sched_departure`. An artefact without it is
**refused at cold start** with the rebuild command named, rather than served:
the alternative is a function that quietly returns a wrong arrival for every
mid-route train. **Deploy order at U4 therefore matters — artefacts first, then
code.** The previous artefact is kept at `timetable.pre-u2b.parquet` as a
verified rollback target.

### Measured impact — the regression expectations

59 (train, origin, destination) rows in the corridor timetable, journey date
2026-12-20, deadline 18:00 IST:

| | rows |
| --- | --- |
| **unchanged, bit-identical** in slack, `p_miss` and verdict | **25** |
| **corrected** | **34** — 29 by exactly −24 h, 5 by exactly −48 h |
| of which the verdict changes | 20: fifteen "Don't take" → **Safe**, five → **Risky** |

Every corrected row is a train whose boarding stop is not its origin, and every
correction moves the arrival **earlier** — which is precisely what dropping a
spurious whole-day offset does. Asserted, not assumed:

- unaffected trains are bit-identical in slack, `p_miss` and verdict;
- **no train is removed** — 59 rows in, 59 out; the fix corrects rows rather
  than filtering the inconvenient ones away;
- every leg now has a plausible duration (**385–750 min**, against arrivals that
  were previously up to two days out);
- overnight journeys still land on the following day — **25 of 59** arrive after
  the boarding date, because they genuinely do;
- the vectorised rebasing equals the row-by-row `rebase_leg` on 40 rows, so the
  two surfaces cannot drift apart again.

### What was *not* touched

`tier1.py` and `tier2.py` are unmodified, asserted against `HEAD` by the U2
checkpoint. The engines are asked the same questions by the same code; only the
**arrival time a question is asked about** is corrected. No distribution, no
smoothing, no cutoff and no verdict threshold changed. The verdict movements
above are the engines answering a corrected question, not a changed engine.

### The freeze exception, recorded

The v2 contract remains frozen in **shape**: routes, field names,
`contract_version: "2.0"`, the NaN→null rule and the shared-context structure
are untouched, and `/search`, `/reassess`, `/replay` and `/health` all answer
200. The exception is to the *numeric* byte-identical assertion, for the 34 rows
above and only those. It is recorded here, measured in `data/u2b_impact.json`,
and bounded by the first expectation in the table — any other row changing is a
regression.

---

## 12. U3 result — the API surface, the frontend and the refresh (18 Dec 2026)

`scripts/32_checkpoint_U3.py`: **61 checks green, zero failures, 1 stated
limitation.** Regression suite green (`00`, `11`–`16`, plus `24` for the
frontend and `30` for U2). Local only, run with `GATETIME_OFFLINE=1`. **No AWS
modification of any kind.**

### The routes

Five new routes, mounted beside the frozen v2 ones in the same application.
They declare `contract_version: "3.0"`; `/search`, `/reassess`, `/replay` and
`/health` still declare `"2.0"` and are asserted byte-identical between warm
calls. The two envelopes share no shape, so a v2 client reading `"2.0"` can
never be handed a v3 body.

| route | feature | what it answers |
| --- | --- | --- |
| `GET /trains/{n}/performance?days=` | 1 | the last 1–7 journeys, decomposed stop by stop, with weather at each passage hour |
| `GET /recommend?from&to&date&deadline&last_mile_min&trips` | 2 + 4 | every eligible direct train, recent and historical evidence side by side |
| `GET /forecast?train&date` | 3 | the forecast along the route at expected passage times |
| `GET /stations?q&limit` | 5 | the nationwide station master |
| `GET /coverage` | — | what these routes can and cannot answer, stated rather than inferred |

Two more join them at U5 (§14), additive and still `"3.0"`:

| route | feature | what it answers |
| --- | --- | --- |
| `GET /feasibility?date&leg&buffer&journeys` | 6 | whether a 2–4 leg connecting journey would have completed on the last 4–5 comparable journeys |
| `GET /legs?from&to&date` | 6 | the candidate trains for one leg, so the leg builder can populate its selects |

The request path still makes **no outbound call**: asserted by running the
checkpoint with fetching refused and every route still answering 200, and by a
source check that the serving module contains no HTTP client call. The A3
property is intact and no new AWS resource type is needed.

Narrow loading, not whole-index loading: `recent.load_for_pair` and
`recent.load_for_train` push the predicate into the Parquet reader. A **true
cold start — interpreter import plus the first request — is 1.52 s**, of which
1.05 s is import; every warm route is **4–204 ms**.

### Trains with fewer than four completed trips — the settled rule

The brief asks for the four most recent *completed* trips. A service that runs
less often than about every 2.5 days cannot reach four in a 10-day window, and
a cancellation removes one. The rule, now shipped in every response as
`thin_record_policy`:

| completed trips in window | `data_status` | listed? | numbers shown? | recommendable? |
| --- | --- | --- | --- | --- |
| 4 (or `trips` requested) | `complete_recent_record` | yes | yes | yes |
| 3 | `partial_recent_record` | yes | yes | yes, and the count is in the reason |
| 1–2 | `thin_recent_record` | yes | yes, marked thin | **no** |
| 0 | `no_recent_record` | yes | none; "no completed trips" | **no** |

Three things this rule deliberately does **not** do: it never pads a short
record, never counts a missing trip as a failure, and never hides a train.
Every train stays in the list with its own counts, and only the *recommendation*
requires three completed trips. On the test pair that is 8 complete, 1 partial,
1 with no record. When nothing can be recommended, the reason now distinguishes
the two cases that read identically otherwise — every train performed badly, or
no train has enough record to judge — and names the trains in the second.

The window itself is reported per train (`window_days`, `window_note`), so the
limit is visible rather than inferred. Lengthening it is a one-line config
change with a linear cost in artefact size: 10 days is 17 MB.

### Weather stays contextual, now proved at the API boundary

The grid is mutated to 10 m visibility at every cell-hour and both new
responses are compared: the performance report is identical once weather fields
are stripped, and the recommendation is identical outright, because no weather
value reaches the recommender at all. The readings themselves demonstrably
change (160 m → 10 m), so the test is not vacuous.

Two fidelity corrections the checkpoint forced:

1. **A cell warning names every station in that cell.** A 0.5° cell is ~55 km
   across and a route's stops collapse into two or three of them. Attributing a
   cell's fog to one station would read as a station-level forecast the grid
   cannot support, so a warning carries `stations_in_cell` and is labelled
   `RMU-MB`.
2. **A warning is scoped to the hours the train is inside that cell.** Asked
   over the whole journey window, the adapter returned the worst hour anywhere
   on the route and attached it to every cell — "fog at Bareilly at 07:00" for
   a train that passed Bareilly at 01:42. Each cell is now asked only about its
   own passage hours, ±30 minutes.

### Coverage is nationwide

9,923 stations searchable, 1,226 without coordinates and reported as such. A
pair with no validated history at all (**HWH→NDLS, 5 trains**) returns full
recent evidence while every historical block declines with
`coverage: "outside_validated_history"` and `p_miss: null`. A performance report
works for a train the Tier 1 engine has never seen (13031). **Missing history
never blocks recent performance** — asserted, in both directions.

### The frontend

Three views in one page: the frozen **Deadline risk** view untouched (A5's
assertions still pass, 55 checks), plus **Recent performance** and **Train
report**. `web/v3.js` is the new client, loadable under node and tested there;
`web/views.js` renders and computes nothing.

- The recommendation card shows the two kinds of evidence in **two separate
  boxes**, never averaged. No field named score, combined, weighted or
  composite exists in the renderer — asserted on the source with comments
  stripped first, because an assertion a comment can fail is an assertion about
  prose.
- The station-wise progression graph is inline SVG. **A stop with no reported
  delay breaks the line** rather than being interpolated across — the same rule
  the API keeps when it refuses to claim the accumulation identity across a gap
  — and the station keeps its place on the axis marked `?`.
- `observed_success_rate` is printed as the string the API sent. The renderer
  contains no `parseFloat` or `parseInt`: a count stays a count.
- Every probability is formatted by one helper in `v3.js`, so the renderer
  holds no arithmetic on `p_miss` at all.
- `aws/amplify/app.json` declares the two new files. A5 caught their absence
  before any deployment could.

### Stated limitation

These are developer-machine seconds with a warm page cache. Lambda pulls the
artefacts from S3 into `/tmp` on a cold container, so **U4 must re-measure
there** rather than carry 1.52 s over.

---

## 13. The daily refresh — mechanism built, location still yours to choose

> **Correction, 19 Dec 2026.** The paragraph below called this mechanism
> "finished". It was not. The first time it was ever asked to actually fetch a
> day, it failed — and failed destructively. See
> §13.1, which replaces the claim. It is now fixed and verified.

`scripts/33_refresh_index.py` is the mechanism: it asks
upstream which collection days exist, downloads **only** the days it is missing,
prunes beyond the retention window, rebuilds the weather grid **only** when its
forecast no longer reaches 3 days forward, and verifies the result with 7
assertions before reporting success — leaving the previous artefacts in place if
verification fails. Run twice against an up-to-date index it fetches nothing
(measured: 0 fetched, 0 pruned, grid unchanged, 2.9 s).

Network per run: **one request per new collection day** (typically 1, ~1.5 MB),
plus **34 Open-Meteo requests** only on days the grid is rebuilt — 0.34% of
Open-Meteo's 10,000/day free tier. **Zero RailRadar quota.**

What remains is *where it runs*. Four options, and what each costs:

| | where | AWS cost | new AWS resource | drawback |
| --- | --- | --- | --- | --- |
| **A** | run it by hand, then upload artefacts | $0 | none | depends on somebody remembering |
| **B** | **GitHub Actions, scheduled** | $0 (free for public repos) | an OIDC role scoped to the one S3 prefix | the workflow needs an AWS role to assume |
| **C** | EventBridge Scheduler → a second, build-only Lambda | pennies | scheduler + function + egress | puts outbound fetching inside AWS, needs a much larger package, and `CLAUDE.md` forbids scheduled jobs the plan does not justify |
| **D** | Windows Task Scheduler on this machine | $0 | none | tied to one machine being awake |

**My recommendation is B**, with A as the fallback. It keeps the request path
network-free, adds no compute resource, costs nothing, leaves an auditable run
log, and the only AWS object it needs is a role that can write one S3 prefix —
derived from the live policy, per the standing rule. **C is the option I would
not take**: it moves fetching into the account for no benefit the other three
lack, and the guardrails were written against exactly that.

This is the decision to settle before U4, because U4's deploy order depends on
it — and on one hard constraint U2b created: **artefacts must be uploaded
before code**, since a `timetable.parquet` without `sched_departure` is refused
at cold start rather than served.

---

### 13.1 The refresh was broken, and the way it broke matters (19 Dec 2026)

Option **B** was approved. Before handing this script to a daily schedule, it
was run for real — and it had never actually fetched anything before, because
every previous run, U3.8 included, met an index that was already up to date.

On 19 Dec upstream had published `2026-12-18`, so for the first time there was
a day to fetch. The run reported `1 fetched · 1 pruned` and then **failed its
own verification**:

```
[FAIL] the window is the retention length — 9 days
[FAIL] the newest local day matches upstream — 2026-12-17
refresh FAILED — the previous artefacts are still in place
```

Three separate defects, in increasing order of seriousness.

**1. The fetch wrote nothing.** The loop called `recent.fetch_day(day)`.
That function downloads the file into the Hugging Face cache and **returns a
DataFrame**; writing it into `data/recent/` is `build_index`'s job
(`df.to_parquet(p, index=False)`). So the day was downloaded, counted, reported
as `fetched 2026-12-18` — and discarded.

**2. The prune ran anyway, before verification.** `2026-12-08` was deleted
whether or not the fetch had landed. Net effect of one run: **the index lost a
day while reporting that it had gained one.** On the daily schedule this script
was about to be given, the window would have drained from ten days to nothing
in ten runs, each run reporting a fetch.

**3. The failure message was false.** "the previous artefacts are still in
place" was printed by a run that had just deleted one of them. That is the
sentence that would have kept a shrinking index out of notice in a scheduled
job's log.

**Why no assertion caught it.** U3.8 exercised the script in `--dry-run`, and
its one substantive non-dry assertion was that there was nothing to fetch. The
only condition under which the defect fires is the condition that assertion
asserted never happens. This is the same shape of mistake as the two other
assertions corrected today (§15.1) — an assertion that described the data
instead of the behaviour — and here it concealed a real, destructive bug for a
day.

**The fix, in three parts.**

| part | change |
| --- | --- |
| write the day | the loop calls `recent.build_index(days=[day])`, the function that owns writing |
| prove it landed | `day_path(day).exists()` is asserted **before** the day is counted as fetched; a fetch that writes nothing can never again report a fetch |
| prune only after | pruning is skipped entirely if any fetch failed, so a failed run leaves a stale-but-complete window rather than a fresh-but-short one |

The failure message now reports the index's actual length instead of a claim
about it.

**Verified after the fix.**

```
locally: 9 collection days, 2026-12-09 to 2026-12-17
upstream: 68 days, newest 2026-12-18
to fetch: 1 (2026-12-18) · to prune: 0
[PASS] the window is the retention length — 10 days
[PASS] the window is contiguous — 2026-12-09 to 2026-12-18
[PASS] the newest local day matches upstream — 2026-12-18
[PASS] every expected column is present — 1,570,273 stop rows
[PASS] completed journeys are present and a minority is excluded
         — 75,286 completed of 81,590 runs
refresh OK   ·   1 fetched · 0 pruned · grid unchanged · 6.8 s
```

Run again immediately: `0 fetched · 0 pruned`, still OK — so it is idempotent
on a current index, which is what a daily schedule will meet on most days.

**A regression assertion that does not depend on the calendar.** U3 now checks
the *post-condition* of the last real refresh, read from
`data/refresh_log.json`: every day it claimed to have fetched is a file on
disk, and the window is contiguous and within retention. This needs no network,
fires on any day, and is red for exactly the defect above.

The index shrank to nine days for the duration of the broken run. No artefact
was lost: a copy of all eleven files was taken before the first apply, because
the prune is destructive, and the missing day was re-fetched from upstream in
any case. **Nothing in AWS was touched.**

---

## 14. U5 — multi-train journey feasibility (NEW, 19 Dec 2026)

A sixth feature, requested after U3 closed: **Check Feasibility** for a journey
made of up to four connecting train legs across up to three interchange
stations — `A → B → C → D → E`. The traveller picks a train per leg and a
required transfer buffer per interchange; RailDrishti reconstructs the last 4–5
*comparable whole journeys* and reports whether each connection, and the
journey as a whole, would actually have worked.

This is the first feature in the project whose unit of evidence is **a journey,
not a train**. Everything else here scores one train against one deadline. That
difference is where every design decision below comes from.

### 14.1 The data supports it — VERIFIED today

Probed against the live 10-day index (`data/recent/`, 2026-12-08 … 2026-12-17):

| claim | measurement |
| --- | --- |
| The interchange needs the incoming train's **actual arrival** and the outgoing train's **actual departure** at the same station | both columns are present per stop row; at CNB across 10 days, **84.6 %** of rows carry an actual arrival and **84.8 %** an actual departure |
| Enough comparable journeys exist | LKO→CNB has 53 trains / 214 runs; CNB→NDLS has 38 trains / 255 runs. Train 12419 has **10 consecutive completed** LKO→CNB runs, and 12561 **10 consecutive** CNB→NDLS runs |
| A real worked case exists for the demo | **LKO → CNB on 12419** (sched arr Kanpur 07:31) → **CNB → NDLS on 12561** (sched dep Kanpur 09:40), scheduled transfer **129 min**. Observed actual transfers over the 10 journeys in the index: 92, 160, 221, 97, 85, 148, 138, 158, 174, 246 min — median **153**, min **85**, max **246**. At a 120-minute required buffer that is **7 made, 3 missed** — a mixed result rather than a flattering one. (A first draft of this row named 14123 as the connecting train; 14123 leaves Kanpur at 09:50 but runs to Chitrakoot, not Delhi, so it is not a connection to NDLS at all. Corrected against the index before anything was built.) |
| The multi-day trap is real and present | 12561 is itself the trap: it departs Kanpur at 09:40 on dates whose `start_date` is **the day before**. Any alignment that keys on `start_date` pairs the wrong runs — so the worked case and the alignment test are the same case |

**Nothing new is fetched.** No new artefact, no new upstream source, no
RailRadar quota, no change to the build or refresh scripts. The feature is a
new reading of the index U1 already built.

### 14.2 The one rule that defines this feature

> **A journey is the unit. Connection rates are never multiplied.**

Your brief states this and it is the single easiest thing to get wrong, so it is
stated as a rule, implemented as a rule, and asserted as a rule.

Two connections that each succeed on 4 of 5 journeys do **not** give
`0.8 × 0.8 = 64 %`. If the two misses fall on different journeys the truth is
**3 of 5**; if they fall on the same journey it is **4 of 5**. Both are
consistent with the per-connection counts and the product is neither. The
overall figure is therefore counted by walking each reconstructed journey end
to end and asking whether *that journey* completed — never by combining rates,
and never by mixing a leg from one date with a leg from another.

### 14.3 Chronological alignment — PROPOSED, and the crux

A journey instance is anchored on the **first leg's departure from the
traveller's own boarding station**, which is the U2b anchor rule extended from
one leg to four. `start_date` is never the anchor: it is the date the train left
*its own* origin, and §11 records what keying on it already cost this project
once.

For a journey instance anchored on date `d`:

1. **Leg 1** is a completed run of train `T1` whose scheduled departure at `A`
   falls on `d`. The last `n` such runs, newest first, give the `n` instances.
2. **Leg `k+1`** is the run of train `T(k+1)` whose **scheduled departure at the
   interchange** equals the itinerary's own scheduled connection, placed on that
   instance's absolute timeline. It is selected on the *schedule*, because the
   question being asked is whether the traveller's chosen itinerary works — not
   whether some other train could have been caught instead.
3. The comparison is then between two **absolute timestamps**: the incoming
   run's `actual_arrival` at the interchange and the outgoing run's
   `actual_departure` at the same station. No clock-time arithmetic, no date
   arithmetic, and so overnight connections, day-spanning legs and trains whose
   `start_date` precedes the interchange by a day or two all fall out correctly
   rather than needing a special case.

A connection is **made** when
`actual_departure − actual_arrival ≥ required_buffer_min`. The buffer is the
traveller's own number and it is applied at exactly one place.

**Rejected:** selecting the outgoing run as "whichever train of `T(k+1)`
departed next after the incoming train arrived". It silently re-plans the
itinerary — on a bad day it would find the *following* day's service and call
the connection made.

### 14.4 Per-leg dates — PROPOSED

The brief asks for a travel date per leg. One date is accepted at the origin
and **every later leg's date is derived** from the itinerary's own scheduled
connections, then reported per leg as `leg_date` and `day_offset`. A per-leg
date may be supplied as an override; if it contradicts the derived date the
response is **422 naming the leg and both dates**.

Independent per-leg dates are refused rather than honoured because they let a
traveller describe an itinerary that cannot exist — boarding at `C` the day
before arriving there — and the engine would then answer a question about a
journey nobody can take.

### 14.5 What is reused, and what is new

Reuse is the point: this feature adds **one module and one route**.

| reused | how |
| --- | --- |
| `recent.load_for_pair` / `_read_filtered` | the predicate pushdown. A 4-leg request reads each collection file **once** with `train_number in [≤4]` **and** `station_code in [≤5]` pushed down together, rather than four pair loads |
| `recent.eligible_trains` | per-leg run discovery, unchanged in meaning |
| `recent.trips` | the **leak-free completion definition** — `status == "completed"` **and** a recorded arrival **and** before the knowledge boundary — applied at each interchange instead of at the final stop |
| `recent._final_stop` / `drop_duplicates(keep=…)` | the whole-row selection rule, so a station called at twice on one run contributes one row and not a column-wise blend. The NaN-skipping leak found twice in this project is not reintroduced |
| `schedule.rebase_leg` | placing the itinerary on the requested journey date, anchored on the boarding station |
| `reliability.recent_block` vocabulary | the four `data_status` values, the `excluded` buckets, `"k of n"` as a **string**, `recommendable`, `window_days` / `window_note` — the same words mean the same things on this route |
| `routewx.route_forecast` | called once per leg; warnings carry a leg label. Cell-scoping and `stations_in_cell` are already correct (§12) |
| `warnings.Warning` + `context.build_context` | the four claim kinds and the dedupe, verbatim |
| `perf.reports_for_train` | untouched. A leg's deep dive links to `/trains/{n}/performance` rather than re-deriving it |
| `wxgrid`, `stations`, `api.v3.state()`, `_station`, `_date`, `_envelope` | verbatim |
| `web/v3.js` url builders + `views.js` panel machinery | a fourth panel, same no-build frontend |

| new | size |
| --- | --- |
| `gatetime/connect.py` | the journey reconstruction and the connection statistics. The only new engine |
| `GET /feasibility` | one route in `api/v3.py` |
| `GET /legs` | candidate trains for one leg, so the UI can populate its selects. It is `recent.pair_timetable` + `schedule.rebase_frame` and nothing else |
| `web/` — a **Check feasibility** panel | leg builder, connection table, per-journey strip |

**Two small additive changes to existing code**, both outside the frozen set:

1. `recent.PAIR_COLUMNS` gains `origin_actual_departure` and
   `origin_departure_reported`. `eligible_trains` already carries the origin's
   *delay*; a connection needs the origin's **timestamp**. Three lines in the
   rename map, and the v2 routes do not read this frame.
2. `recent.load_for_trains_at(trains, codes)` — one narrow loader beside the two
   that exist, so a 4-leg request is one pass per file.

**Untouched:** Tier 1, Tier 2, all four v2 routes, `config.WAYPOINTS`, the build
scripts, the refresh script, every artefact.

### 14.6 The route

`GET /feasibility`, declaring `contract_version: "3.0"` — **additive**. It adds
a route to a version rather than opening a version: no existing client's
response changes a byte, the four v3 rules in §3.4 govern it unchanged, and the
v2 byte-identity assertions keep holding. A new version number would imply the
existing v3 responses had changed, and they have not.

```
GET /feasibility
  ?date=2026-12-20
  &leg=LKO-CNB-12419            (repeated, 2 to 4 times, FROM-TO-TRAIN)
  &leg=CNB-NDLS-12561
  &buffer=120                   (repeated, one per interchange)
  &journeys=5                   (4 or 5, default 5)
```

The `+`-encoding rule of A5/U3.4 applies to any timestamp parameter on this
route exactly as it does on the others, re-asserted against the new builder in
`web/v3.js`.

Response, with nothing merged that should not be:

```json
{ "contract_version": "3.0",
  "itinerary": {
    "stations": ["LKO", "CNB", "NDLS"],
    "journey_date": "2026-12-20",
    "legs": [{"seq": 1, "from": "LKO", "to": "CNB", "train_number": "12419",
              "leg_date": "2026-12-20", "day_offset": 0,
              "sched_departure": "...", "sched_arrival": "..."}],
    "interchanges": [{"at": "CNB", "station_name": "KANPUR CENTRAL",
                      "in_train": "12419", "out_train": "12561",
                      "scheduled_transfer_min": 129.0,
                      "required_buffer_min": 120.0}] },

  "connections": [
    { "at": "CNB", "scheduled_transfer_min": 129.0,
      "required_buffer_min": 120.0,
      "observed": { "journeys": 10, "made": 8, "missed": 2,
                    "insufficient": 0,
                    "min_transfer_min": 89.0, "max_transfer_min": 187.0,
                    "median_transfer_min": 144.5 },
      "observed_success_rate": "8 of 10",
      "data_status": "complete_recent_record",
      "transfers": [
        { "anchor_date": "2026-12-11",
          "in_actual_arrival": "2026-12-11T08:31:00+05:30",
          "out_actual_departure": "2026-12-11T10:00:00+05:30",
          "actual_transfer_min": 89.0, "made": false,
          "shortfall_min": 31.0,
          "reason": "the incoming train arrived 60 min late, leaving 89 min against a 120 min buffer" } ] } ],

  "riskiest_connection": { "at": "CNB", "why": "fewest made of the journeys reconstructed, and the smallest minimum observed transfer" },

  "journeys": [
    { "anchor_date": "2026-12-11", "outcome": "connection_missed",
      "first_failure_at": "CNB", "connections_made": 0,
      "connections_total": 1 } ],

  "overall": {
    "journeys_reconstructed": 10, "journeys_attempted": 10,
    "journeys_complete": 8,
    "overall_success_rate": "8 of 10",
    "basis": "counted over whole reconstructed journeys, in chronological alignment; never a product of per-connection rates",
    "data_status": "complete_recent_record",
    "verdict": "..." },

  "weather": { "legs": [{"seq": 1, "warnings": []}] },
  "warnings": [], "context": [], "thin_record_policy": { }
}
```

### 14.7 Acceptance criteria — `scripts/34_checkpoint_U5.py`

Each is an assertion, not a hope. The checkpoint runs locally with
`GATETIME_OFFLINE=1` and touches no AWS resource.

1. **The worked case in §14.1 reproduces exactly.** 12419 → 12561 at CNB over
   the 10-day index gives the ten actual transfers listed there, median 153,
   min 85, max 246, and **7 of 10** at a 120-minute buffer. Arithmetic
   reproduced from the raw timestamps in the assertion itself, not from the
   engine's own output.
2. **No multiplication.** A constructed three-leg case where each connection
   is made on 4 of 5 journeys but the two misses fall on *different* journeys:
   the response must say **3 of 5** overall. The product, 64 %, must appear
   nowhere, and a source check asserts the module contains no multiplication of
   two success rates.
3. **Chronological alignment is on absolute timestamps.** An itinerary whose
   outgoing leg has a `start_date` a day before its interchange departure
   (12561 at CNB) aligns to the correct run. A deliberately `start_date`-keyed
   alternative is computed in the test and shown to differ, so the assertion is
   not vacuous.
4. **Insufficient data is never a failure.** A journey with any leg absent,
   cancelled, diverted, partially cancelled or lacking a recorded time is
   `incomplete_record`: excluded from **both** the numerator and the
   denominator of `journeys_complete`, counted in its own bucket, and named in
   the response. A cancellation carries the reason `connecting train
   cancelled`; an absent record carries `no record`, and the two are never
   conflated.
5. **The buffer is the only lever.** Re-running the same itinerary at 60, 120
   and 180 minutes changes `made` / `missed` and the reasons, and changes
   **nothing else** — the observed transfer minutes are bit-identical across
   the three runs.
6. **A warning never changes a number.** The fog-mutation test of U2.4 / U3.5
   extended to this route: the grid is set to 10 m visibility at every
   cell-hour and every number in the response is bit-identical with only
   `weather` and `warnings` differing.
7. **"k of n" stays a count.** `observed_success_rate` and
   `overall_success_rate` are strings; no float anywhere mixes recent and
   historical evidence; the renderer contains no `parseFloat` / `parseInt`, as
   U3.7 already asserts for the other panels.
8. **Thin records.** Fewer than four reconstructable journeys is
   `thin_recent_record` or `no_recent_record`, shown with its counts, never
   padded, never hidden, and not feasibility-rated — the §12 rule, reused
   unchanged with "journeys" in place of "trips".
9. **Limits enforced.** 2–4 legs, 1–3 interchanges, buffers one per
   interchange; a mismatched count, a repeated station, a leg whose `to` is not
   the next leg's `from`, or a train that never ran that leg is **422 naming
   the leg**.
10. **The request path still opens no socket**, and the four v2 routes are
    still byte-identical.
11. **Cold-path timing** for a 4-leg, 5-journey request, reported in seconds.
    **If it exceeds 8 s the U4 deployment plan must carry the timeout change**,
    which is the same gate U2.8 set.
12. Full regression suite (`00`, `11`–`16`, `24`, `30`, `32`) green.

### 14.8 Stated limitations, before anything is built

- **The window is 10 collection days.** A journey whose legs are not all daily
  services cannot reach five comparable instances inside it. That is reported
  as `thin_recent_record` with the per-leg counts, not worked around. The
  honest fix is a longer window, which is `config.RECENT_DAYS` and ~1.7 MB per
  extra day.
- **~15 % of stop rows carry no actual time.** Every one of those is an
  `insufficient` journey, not a missed connection.
- **Diversions are a status, not a path.** The index says a run was diverted; it
  does not say where it went. A diverted leg is excluded with that reason and
  no claim is made about whether the interchange was served.
- **Weather is contextual here as everywhere.** Adverse forecasts along the
  whole journey are shown per leg. No connection outcome, transfer minute or
  feasibility count is derived from them.
- **This is historical reconstruction, not live prediction.** It answers "would
  this itinerary have worked on the last few comparable days", which is
  Tier 1's question shape, not Tier 2's.

### 14.9 Where U5 sits in the order — PROPOSED

**U5 before the U4 deployment, not after.** U5 is local, costs nothing, creates
no AWS resource and needs no approval; deploying twice would mean two
approvals, two IAM derivations and two sets of post-deploy measurements for the
same outcome. Running U5 first makes U4 one deployment of **seven** v3 routes
instead of five, and the only amendment the pre-deployment report needs is the
API Gateway route count — 7 routes rather than 5, still $0.00 to create, still
no new resource type.

Revised order: **U5 (local) → U4 (deploy, on approval)**. The U4 report's
§0 table and §3 route list are amended at that point and re-presented, since
`CLAUDE.md` requires the report to describe what is actually being deployed.

---

## 15. U5 result — connecting journeys, and an assertion about the calendar

`scripts/34_checkpoint_U5.py`: **57 checks green, zero failures, 3 stated
limitations.** Full regression suite green — `00`, `11`–`16`, `24` (frontend),
`30` (U2), `32` (U3). Local only, run with `GATETIME_OFFLINE=1`. **No AWS
modification of any kind, and no new artefact, upstream source or quota.**

### What shipped

| | |
| --- | --- |
| `gatetime/connect.py` | the only new engine: journey reconstruction, per-connection counts, whole-journey feasibility |
| `GET /feasibility` | 2–4 legs, 1–3 interchanges, a buffer per interchange, 1–10 journeys. `contract_version: "3.0"`, additive |
| `GET /legs` | the leg builder's lookup: `recent.pair_timetable` + `schedule.rebase_frame`, no scoring |
| `web/` — **Check feasibility** | a fourth panel: leg builder, per-connection table, per-journey strip, weather per leg. Still no build step, still five files, still no npm |
| `recent.PAIR_COLUMNS` + `load_for_trains_at` | the two additive changes §14.5 proposed, and the only existing code touched |

Everything else §14.5 listed as reused was reused as listed. Tier 1, Tier 2 and
all four v2 routes are untouched, and `/search` is asserted byte-identical
between warm calls with the new routes mounted beside it.

### The worked case, reproduced from raw timestamps

LKO → CNB on 12419, change at Kanpur, CNB → NDLS on 12561. The checkpoint
recomputes all ten transfers directly from the stop rows' own timestamps and
asserts the engine agrees, so the test does not grade the engine against
itself.

| | |
| --- | --- |
| Scheduled transfer | **129 min** |
| Observed, 10 journeys | 92, 160, 221, 97, 85, 148, 138, 158, 174, 246 min |
| min / median / max | **85 / 153 / 246** |
| At a 120-min buffer | **7 of 10 made** — and 7 of 10 whole journeys complete |
| At 60 / 180 min | 10 of 10 / 2 of 10, with the observed minutes **bit-identical** across all three |

12561's `start_date` is the day *before* it calls at Kanpur on every one of
those ten journeys, so the worked case and the alignment test are one case: an
alignment keyed on `start_date` pairs the wrong runs, and this one does not.

### The product rule, tested both ways

A constructed three-leg journey where each connection is made on **4 of 5**
journeys:

| where the two misses fall | per-connection | product would say | **RailDrishti says** |
| --- | --- | --- | --- |
| different journeys | 4 of 5 and 4 of 5 | 3.2 of 5 (64 %) | **3 of 5** |
| the same journey | 4 of 5 and 4 of 5 | 3.2 of 5 (64 %) | **4 of 5** |

The same per-connection counts, two different truths, and the product is
neither. The checkpoint also greps the engine's source for the multiplication
of any two rates and finds none.

### Three defects the assertions found

1. **A negative transfer was reported as a transfer time.** On 2026-12-17 the
   incoming train reached Delhi 318 minutes late and the connecting train had
   left 185 minutes earlier, so the engine reported `min_transfer_min: -185.0`
   among "minimum, maximum and median observed transfer times" and a reason
   reading "leaving -185 min against a 60 min buffer". The observation is real
   and correctly aligned, so it stays in the figures — dropping the worst day
   would flatter the median — but it now carries `departed_before_arrival`, a
   note explaining why a figure below zero appears, and its own sentence:
   *"the connecting train had already left 185 min earlier — there was no
   transfer to make."*
2. **A second CSS breakpoint written in pixels.** The new panel added
   `@media (max-width: 420px)`, which A5's "no fixed pixel width" check reads
   as a fixed element width — and which gave the page two different ideas of
   "narrow". Folded into the existing `30rem` breakpoint. The comment
   *explaining* the fix then failed the same check by quoting the pixel value,
   which is this project's own lesson about assertions a comment can fail,
   learned a third time.
3. **The checkpoint's own socket test measured the wrong thing.** Refusing
   `socket.socket` around a `TestClient` call fails on the test client's own
   transport, not on the route. Rewritten to go through `api.main.handler` with
   a synthetic HTTP-API event, which is A3's method; both new routes then
   answer 200 with the network removed and **zero** socket attempts.

### One correction to a closed checkpoint, which U5 did not cause

U3.8 asserted `"to fetch: 0"` — that the refresh, run against an up-to-date
index, downloads nothing. That was true on 18 Dec because the index was level
with upstream *that day*. It is an assertion about the calendar, not about the
mechanism: one new collection day published upstream (2026-12-18) turned it red
with nothing in the project having changed.

Corrected to assert what the refresh actually promises — that the number of
days it will fetch is the number of upstream days the index does not hold, and
never a day it already holds — which is true whatever day it runs on. The
mechanism itself was not touched and was never wrong.

U3's "all three views are reachable" also needed updating, and that one **was**
caused by U5: the page has four views now. Rewritten to assert that every tab
has a panel and every panel a tab, so a fifth view will not need it touched
again.

### Measured

| route | warm |
| --- | --- |
| `/feasibility`, 2 legs, 5 journeys | **0.87 s** |
| `/feasibility`, 4 legs, 5 journeys | **1.52 s** |
| `/legs` | **0.32 s** |

A four-leg request reads each collection file once with
`train_number in [≤4] AND station_code in [≤5]` pushed into the Parquet reader,
plus one per-train read per leg for the route's weather. Well inside the 15 s
function timeout, so **U4 still needs no timeout change** — but these are
developer-machine seconds and U4 must re-measure both routes on a cold
container, exactly as §12's limitation says.

### Stated limitations

The three from §14.8 that survive contact with the data, printed by the
checkpoint itself:

1. **The window is 10 collection days**, so a journey whose legs are not all
   daily services cannot reach five comparable instances. Reported per
   connection as a thin record with its own counts, never padded.
2. **A diversion is a status, not a path.** The index says a run was diverted,
   not where it went, so such a leg is excluded with that reason and no claim
   is made about whether it served the interchange.
3. **Developer-machine seconds**, as above.

### What U4 inherits

Two more API Gateway routes — **seven, not five**. Non-billable to create, no
new resource type, no new artefact to upload, deployment cost still **$0.00**.
`U4_PREDEPLOY.md` is amended at its §0 and §3 and re-presented for approval
before anything is deployed.

---

### 15.1 Three assertions that described the data instead of the behaviour

The refresh of 19 Dec added one collection day and dropped another. The engines
did not change, the arithmetic did not change, and three assertions went red
anyway. All three were pinned to a particular window rather than to a rule, and
all three are now written against the rule. Recorded together because the
pattern, not any one of them, is the lesson — and because in the first case the
pinning actively hid the destructive bug in §13.1.

| where | was | is |
| --- | --- | --- |
| **U3.8** refresh | `"to fetch: 0"` — asserted the index happened to be current, so the writing path was never exercised | the post-condition of the last real refresh: every day it reported as fetched is on disk, window contiguous and within retention |
| **U3.1** performance | `journeys[0]` — whichever run was newest, with that run's two numbers pinned | the reference run selected by its **date** (`2026-12-16`, still 210 / 21), plus the accumulation identity asserted on **every** journey |
| **U5.1** worked case | `85 / 153 / 246` and `7 of 10` — the figures of the 2026-12-08..17 window | the engine's own min/median/max and made-count compared against the **independently computed** list from raw stop rows, plus one journey (`2026-12-12`, 85 min, a miss) pinned by date |

In each case a genuine assertion was available and was not much harder to
write. The engine's summary statistics checked against arithmetic done
separately from the raw rows is a *stronger* test than three hardcoded numbers:
it fails if either side is wrong, on any window, instead of failing whenever
the window moves.

The numbers themselves, on the 2026-12-09..18 window, for the record:
`12419` → `12561` at Kanpur, scheduled transfer 129 min, observed
**min 85 / median 155.5 / max 246**, made on **8 of 10** journeys at a 120 min
buffer. The previous window's 7 of 10 was not wrong; it was a different ten
days.

---

## 16. U6 — the artefact manifest and the refresh lifecycle (19 Dec 2026)

U4 was stopped twice. §13.1 was the build side; this is the serving side, and
it is the repair for the two findings that a pre-flight simulation of the
Lambda's artefact directory turned up before anything was deployed.

### 16.1 What was actually wrong

**Finding A — five of the seven routes would have returned 500.**
`api/artefacts.py` declared a `SERVING` map of five keys, all v2. The U-series
artefacts were never added: `stations.parquet`, `weather_grid.parquet`, and the
ten dated files of `data/recent/`. `ensure_local` downloads only keys in that
map, so uploading 19 MB to S3 — the step §11 authorised — would not have made
them reachable. Simulated with exactly the declared set:

```
v2 /health 200 · v2 /search 200 · v2 /replay 200
v3 /coverage 500 · v3 /stations 500 · v3 /recommend 500
U5 /legs 500 · U5 /feasibility 500
```

all five raising `FileNotFoundError: stations.parquet is absent` — whose own
message reads *"the serving path never builds it"*. It expected delivery;
nothing delivered.

This was not an oversight against the plan. §2 of this document said artefacts
"are new `SERVING` entries", and that instruction is what produced the defect:
a flat key→filename map cannot express a prefix of ten dated files whose
membership changes at every prune.

**Finding B — a refresh could never reach a warm container.** Two independent
layers, both verified: `ensure_local` downloaded only what was *missing*, with
no ETag, version-id or mtime comparison anywhere in the serving path; and
`engine.load` cached parsed state and returned it unless forced. A warm
container served its cold-start artefacts until Lambda recycled it. Correct for
A2's static artefacts; invalidated the day a daily refresh existed.

### 16.2 The manifest

One JSON object in S3 names every artefact the serving path may read, with its
size and SHA-256, and carries a `version` derived from those hashes.

| property | why |
| --- | --- |
| **content-derived version** | two builds of identical bytes give the same version, so a rebuild that changed nothing invalidates neither a warm container nor a cache key |
| **every day named individually** | a pruned collection day changes the manifest; a prefix listing alone would not show it |
| **one poll, not one per file** | a freshness check is one ~4 KB GET, whatever the artefact count |
| **the archive stays out** | `corridor_stops.parquet` is the 7 MB history A1 deliberately kept off the request path, and U6.1 asserts it is absent |

Live: version `f8b8e083275e2843`, **17 artefacts, 20.8 MB**.

### 16.3 Stage, validate, activate

A refresh never touches the live directory until every check has passed.
Artefacts are downloaded into a staging directory — carrying over by hash
anything already held, so a one-day refresh moves one file and not nineteen
megabytes — validated there, and activated by a directory swap.

Six validation checks, each with the failure it exists for:

| check | the failure it catches |
| --- | --- |
| size and SHA-256 of every artefact | a truncated or short-read download |
| the manifest's version matches its contents | a hand-edited manifest, or one whose publisher hashed something else |
| the v2 five load, and the timetable carries `sched_departure` | the U2b column whose absence is refused at cold start |
| the recent index is contiguous and within retention | a gap, which is a wrong feasibility verdict rather than a crash |
| completed journeys present **and** a minority excluded | the leak-free filter broken in either direction |
| the station master covers the index | an unusable master |

**A failed refresh is a no-op.** Staging is discarded, the previous dataset
keeps serving, and the engines are never reloaded. Asserted, not assumed
(U6.7): against a bucket advertising a new version but serving a corrupt
artefact, the refresh is refused naming the file, the live version does not
move, all collection days survive byte-for-byte, no staging directory is left,
the engines are untouched, and all eleven routes still answer 200.

### 16.4 The five-minute check, and the flag that nearly made it all inert

`check_and_refresh` is TTL-gated: at most one manifest GET per container per
`GATETIME_VERSION_CHECK_SECONDS` (300). Measured: the first call in an interval
reads once, twenty-five further calls read nothing. At most **288 GETs per
container per day — 1.44%** of the 20,000-request S3 free tier.

The first cut of this module gated S3 on `GATETIME_OFFLINE`. The deployed
function **sets `GATETIME_OFFLINE=1`** (read from the live configuration), so
that cut would have skipped the manifest at cold start and never polled for a
version — **leaving both findings unfixed in production while every local test
passed**, because locally the flag means what it says. The flag means "fetch
nothing from *upstream*" — Hugging Face, RailRadar, Open-Meteo. S3 is not
upstream; it is where the function's own artefacts live. The gate is now about
S3 reachability alone, and U6.5 asserts against the live value that the offline
flag does not disable the check, and that a developer machine still reads no S3
of its own accord.

### 16.5 Version-aware cache keys

A refreshed dataset makes every cached *derived* value wrong, and no TTL
notices: a route context cached at 09:00 under yesterday's index is still
"fresh" at 09:04 under today's. The artefact version is therefore part of the
key, inserted after the kind so `kind_of` and the TTL table are unchanged:

```
gt:ctx:LKO-CNB:9  ->  gt:ctx:d<version>:LKO-CNB:9
```

**A saved journey is deliberately not versioned.** `KIND_TRIP` is the user's own
record, not a derived value, and versioning it would make a refresh look like
deletion — which this module already refuses to do with TTLs, for the same
reason. Asserted both ways in U6.9.

### 16.6 Measured

Developer machine; the cold "download" is a local filesystem copy, so the S3
leg is not in these figures.

| | |
| --- | --- |
| cold: hydrate + load + first request | **2.25 s** (17 GETs, 19.06 MB) |
| engine load alone | 0.089 s |
| warm, two legs | **0.62 s** median |
| warm, three legs / 10 journeys | **0.867 s** median, 1.09 s max |
| **peak resident memory** | **393.6 MB — 22.2%** of the function's 1769 MB |
| `/tmp` used | 19.1 MB of 512 MB |

The 15 s timeout still stands with a wide margin. The one figure still to be
taken in Lambda is the cold start itself: 17 sequential S3 GETs carry
per-request latency this measurement does not include.

### 16.7 One ordering constraint the automation must respect

**The manifest is uploaded last.** A manifest published before the objects it
names would describe artefacts that are not there yet. Validation degrades that
safely — the staged copy fails on an absent or mismatched artefact and the
previous dataset keeps serving — but a refresh that reliably fails is not a
refresh. This is the artefact-before-code rule one level down, and it belongs
in the workflow, not in anyone's memory.

### 16.8 Checkpoint

`scripts/35_checkpoint_U6.py`, ten pass tests, **59 checks green**. S3 is a
local stand-in that serves bytes from a directory and counts every GET, so the
real download, staging, validation and activation code runs unmodified. **No
AWS resource is read, created or modified by the checkpoint.**

Full suite green, A-series included — A1, A2 and A4 own the artefact layer and
the cache, and are the checkpoints most exposed to these changes.

---

## 17. U4 deployment, and the permission nothing was checking

U1–U6 are deployed and serving. `DEPLOYMENT.md` is the report; this section
records what the deployment taught, which is mostly about assertions.

### 17.1 The permission gap, and why the code was right

The first live call to `/feasibility` returned 500:

```
FileNotFoundError: /tmp/gatetime-data/stations.parquet is absent
```

`GateTimeLambdaExecutionRole` allowed `s3:GetObject` on `dist/*` and
`data/weather_hourly.parquet`. The manifest and every U-series artefact were
outside it. The artefact layer received `AccessDenied`, swallowed it as
designed — a freshness check that threw would turn an S3 blip into a 500 on a
request the local artefacts could have served — and the route then failed on a
file it was never permitted to download.

**The readiness report verified the wrong role.** §4 of `U4_PREDEPLOY.md`
checked the *deploy* policy statement by statement against every deployment
step and never checked the *execution* role against the new serving set. The
deployment was approved on a report that was thorough about one role and silent
about the other.

The repair is not the four resources; it is that `api/artefacts.py` now records
`GRANTED_READ`, and U6.8b asserts that every key the manifest generator can
emit is a key the function may read — including a collection day years ahead,
so future manifest versions are covered by construction. An artefact added to
the serving set without a grant now fails a checkpoint.

### 17.2 The cold start nobody had measured

A cold invocation billed **11 991 ms of a 15 000 ms timeout**: init 3 172 ms
plus 8 818 ms of request work, 17 artefacts fetched one after another. Three
seconds of headroom on a request path whose whole job is to answer before a
deadline.

Fetching through an 8-worker thread pool cut request work to 5 956 ms, a billed
cold invocation of 9 763 ms, and 5.2 s of headroom. No AWS change, no cost.

Peak memory is **1 041 MB** of 1 769 MB, and **1 181 MB** during a refresh,
when a container briefly holds the outgoing and incoming grid together. The
pre-deployment estimate was 394 MB, taken from a developer machine: wrong by
2.6×, and the kind of number that should never have been carried into a
readiness report without being labelled as an estimate.

### 17.3 A fifth assertion that described the machine

Running the suite in order after the refresh, U2.8 failed:

```
[FAIL] the whole-index load is NOT on the request path — 0.69 s against 1.1 s
```

U2 passed alone and failed after U1. The assertion was
`cold_rec < load_s / 2` — a ratio of two wall-clock timings. Run U1 first and
the whole-index load is already in the page cache, the ratio collapses, and a
correct request path reports a regression it does not have. Its own adjacent
note admitted the numbers were not transferable, and it asserted on them
anyway.

The property is structural and says the same thing on any machine: the request
path reads **3 757 rows of 1 570 273**, 0.24% of the index. That is now what is
asserted; the timings are printed for orientation and tested only against the
fixed 8 s bar, never against each other.

Five instances now, of the same defect: T1, both tiers' leak checks, U3, U5,
and this. The pattern is an assertion whose subject is the run rather than the
behaviour — prose, data, or the machine. The question that catches it is
whether the assertion would still mean the same thing on a different day, on a
different computer, with a different dataset.

### 17.4 The refresh was inert, and said it was finished

`.github/workflows/refresh.yml` referenced four files that did not exist, while
§13 called the refresh finished. A cron that fires a workflow nobody has
watched run is how that survives a month unnoticed. The three scripts are now
written (36, 37, 38 — 34 and 35 being the U5 and U6 checkpoints), the schedule
is **commented out** until a watched `workflow_dispatch` run succeeds, and
U6.8b asserts that every file the workflow runs exists and that the cron is
still disabled.

### 17.5 What the refresh demonstration actually showed

A real Open-Meteo re-pull changed the grid and the manifest version
`f8b8e083` → `352810ad`. One container:

- **09:24:28** cold, hydrated `f8b8e083`, 5 956 ms
- **09:25:21** warm, **7 ms** — inside the 300 s interval, no socket opened
- **09:30:02** warm, **3 549 ms**, no `Init Duration` — TTL expired, manifest
  re-read, changed grid fetched, revalidated, engines reloaded

The same container that had served the old version for six minutes switched
with no deployment. The first attempt at this proved nothing: the verifier
reported success in 4 s, which was a *cold* container hydrating from a bucket
that already held the new data. A cold container getting new data says nothing
about the refresh mechanism. Only the absence of `Init Duration` on the
09:30:02 line makes it a demonstration rather than a coincidence — which is why
`/coverage` reports `version` and `engine_version` separately, and why
`38_verify_refresh.py` requires both.
