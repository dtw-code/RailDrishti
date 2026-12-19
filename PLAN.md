# RailDrishti — verified build plan

Researched 17 Dec 2026. Every factual claim below was checked against the live
docs; where I could not verify something I say so explicitly.

---

## 1. Your question first: is the Hugging Face dataset outdated?

**No. The premise is wrong, and it's worth understanding why, because the
misreading is baked into your draft plan.**

I read the repo tree directly. The latest commit on `main` is **"Add 2026-12-16",
pushed about 16 hours before I checked.** The dataset is updated *daily*. Here is
the actual layout:

| Part of repo | What it is | Coverage | Quality |
| --- | --- | --- | --- |
| `2025-02-08_2026-02-07/` | Converted from a Kaggle dump by `rxydenxd` | 8 Feb 2025 – 7 Feb 2026 | **Lower.** Reconstructed, see below |
| `data/2026/10/`, `11/`, `12/` | Author's own NTES collection, one Parquet per day | ~Oct 2026 – **yesterday** | **Higher.** Has reporting flags + cancellations |

Where your draft says *"plus daily files from October 2026"*, and where the
Hugging Face **viewer** shows a config called `2026-10-10_`, that is a *snapshot
label*, not the end of the data. The viewer is stale; the repo is not. If you
load via the viewer or the default config you will indeed get stale data — so
load the `data/2026/**` Parquet files from `main` directly.

### The real data risk is different, and you should worry about it instead

Staleness isn't your problem. These three things are:

1. **The two halves are not the same quality.** In the 2025–Feb-2026 config,
   `actual_arrival` is *reconstructed* as `scheduled + delay`, `arrival_reported`
   / `departure_reported` / `run_quality` are all **null**, and `status` is
   *always* `completed` — **cancelled and diverted runs are absent entirely.**
   The author says plainly they cannot vouch for it. The `data/2026/**` files are
   the author's own collection and do carry reporting flags and cancellations.
   Do not silently concatenate them and pretend they are one dataset. Add a
   `source_config` column and check your model isn't just learning the seam.

2. **Distribution shift by season, not by age.** A model trained mostly on
   Feb–Oct runs will systematically *under*-predict December delays, because the
   fog months are a different regime. This is the real accuracy threat, and it is
   exactly what the Dutch study you cited observed. The fix is not fresher data —
   it is *seasonally matched* data plus a time-based test split on December days.

3. **The good news that follows from the above:** you have **two winters**.
   Dec 2025 – Feb 2026 sits in the Kaggle config, and Dec 2026 is landing in the
   daily files *right now, during the fog season you are modelling*. That is a
   genuinely strong position, and it is the single best reason to use this
   dataset rather than something else.

**Verdict: keep the dataset, load it from `main` not the viewer, keep the two
configs distinguishable, and validate on held-out December days.**

Schema (confirmed): `train_number`, `train_name`, `category`, `start_date`,
`status`, `seq`, `station_code`, `scheduled_arrival`, `scheduled_departure`,
`actual_arrival`, `actual_departure` (all `timestamp[ms, tz=+05:30]`),
`arrival_reported`, `departure_reported` (bool), `arrival_delay_min`,
`departure_delay_min` (int32), `run_quality` (float32).

**No station names and no coordinates — only `station_code`.** You will need a
separate station geography source (section 5, C1).

**Licence conflict to be aware of:** the repo header tag says `cc-by-4.0`, but
the card text for the 2025 config says it is MIT (© rxydenxd). Credit both in
your README and you are fine either way.

---

## 2. The one thing that would have silently killed this project

This is the most important finding in the whole document.

**`visibility` does not exist in Open-Meteo's historical weather (ERA5) API.**

If you reach for the obvious-sounding "Historical Weather API" at
`archive-api.open-meteo.com/v1/archive` — which is what almost everyone does —
you get **no visibility variable at all**, and the entire fog thesis of your
project quietly collapses into "we used humidity".

Visibility is exposed **only** by:

- `https://historical-forecast-api.open-meteo.com/v1/forecast` — past *forecasts*, coverage from ~2022 → **use this for training**
- `https://api.open-meteo.com/v1/forecast` — live forecast → **use this at search time**

Confirmed definition: `visibility | Instant | meters | Viewing distance in
meters. Influenced by low clouds, humidity and aerosols.`

Two consequences:

- Your training weather and your serving weather come from **the same model
  family** (past forecasts vs forecasts). That is actually the *right* design —
  the Finnish study's result held because features were consistent — but it does
  mean your fog numbers are a model estimate, never a measurement. Say so in the
  UI. Your draft's "check against airport readings" instinct is correct; keep it
  as a one-off sanity check, not a pipeline.
- There is **no standalone fog variable.** Build fog from:
  `visibility`, `dew_point_2m` + `temperature_2m` (the spread is the key signal),
  `relative_humidity_2m`, `cloud_cover_low` ("low level clouds and fog up to
  2–3 km"), and `weather_code` (**45 = Fog, 48 = Depositing rime fog**).

### I verified the fog variable actually works — it does

A first probe looked alarming: a January night in Delhi returned a minimum
visibility of 7,680 m, i.e. no fog at all. So I pulled the full winter and
checked the distribution. Result (`scripts/01_check_fog_variable.py`, nights
03:00–08:00, 1 Dec 2025 – 10 Feb 2026, 432 night-hours each):

| | New Delhi | Kanpur |
| --- | --- | --- |
| Minimum visibility | **80 m** | **60 m** |
| 5th percentile | 111 m | 80 m |
| Median | 11,270 m | 7,590 m |
| Hours below 200 m | **67 (15.5%)** | **100 (23.1%)** |
| Hours below 1,000 m | 92 (21.3%) | 119 (27.5%) |
| Hours with `weather_code` 45/48 | 91 | 119 |
| Hours with dewpoint spread < 1 °C | 170 | 214 |

This is a good result and it de-risks the project considerably:

- Open-Meteo's visibility **does** collapse to 60–100 m on North Indian winter
  nights, so the variable has real dynamic range, not a flat model smoothing.
- Kanpur is foggier than Delhi on every measure — which is exactly the physical
  story your draft tells about the Kanpur–Delhi stretch, arrived at
  independently from the data.
- There are **~100 low-visibility night-hours per waypoint per winter**. Across
  8 waypoints and two winters that is plenty of exposure for C4's sample-size
  bar.
- The single clear night I first sampled was just a clear night. **Never judge
  this variable from one date** — that is how you'd wrongly abandon the thesis.

What this does *not* prove is that fog predicts *delay* — only that the input
has signal to offer. C4 still decides that.

### Weather quota is a non-issue — this surprised me

Free tier is **10,000 calls/day, 5,000/hour, 600/min, 300,000/month**, and
**multiple coordinates can be comma-separated in one request**
(`&latitude=26.85,26.45,27.15&longitude=80.95,80.33,78.01`). Counting rule:
">10 variables or >2 weeks for a single location" counts as fractional multiple
calls (4 weeks = 3.0 calls).

So pulling ~8 waypoints × ~2 years × 9 variables is on the order of **tens of
call-units, not thousands.** Fetch the whole weather history once, cache it to
Parquet, and never think about it again. Attribution (CC BY 4.0) is required —
one line in the footer and README.

---

## 3. Reusing existing projects: the honest answer

You asked me to reuse validated components rather than write from scratch. I
investigated nine projects in depth, including licences, commit history and file
trees. **The blunt finding: there is no validated component to reuse in this
space.** Reusing their code would cost you time and credibility, not save it.

| Project | Licence | Reality | Verdict |
| --- | --- | --- | --- |
| `R-Gaurav/train-delay-estimation` | **GPL-3.0** (real) | Last commit Oct 2018; 11 stars. Data gated behind a request form and removed from the repo | Reference only — and GPL would infect your code |
| `Kapoor9/Kalyon` | **None** | Best file tree of the lot, but **data is explicitly synthetic** ("calibrated synthetic data"). Its own README says the numbers are "not a measure of real-world accuracy". Every commit authored by an account named `claude` | Reference only. Discount all metrics |
| `Pranav3536/RailSense` | **Claimed MIT, no LICENSE file** | One squashed commit, Nov 2026, 0 stars. Real metrics (PR-AUC 0.848) but the headline "+72% lift" is against a majority-class baseline; honest lift over its own rolling baseline is **+4.95%** | Reference only, and not legally reusable as-is |
| `Mandeep2807/RailPulse-AI` | **None** | 3 commits. Real RSTGCN data. MAE 9.49 vs persistence 9.60 — **a 1.1% improvement**, which its README admits | **Steal the evaluation design, not the code** |
| `ritika913/IndianRailways-DelayPrediction` | **None** | 4 commits, one week old, no results, no data description | Ignore |
| `shraddhavayachal/irctc-train-delay-prediction` | **None** | 1 commit. **Dataset is generated by `generate_dataset.py`** — R²=0.90 measures fit to its own generator | Ignore |
| `CODERGURU26/...-Delay-Intelligence-System` | **None** | Descriptive analytics, not a predictor. Decent ingestion pattern | Reference only |

**"No licence stated" means not legally reusable.** Five of seven are in that
state. One is GPL-3.0 copyleft. One claims MIT but has no LICENSE file.

There's also a hackathon-rules reason: Winter Hacks requires that work *start
when the hackathon opens* and says a project begun earlier doesn't qualify "even
if it's rewritten". Lifting a large chunk of someone's repo is the wrong shape of
risk. Writing fresh from today, on public data and public libraries, is clean.

### What you actually reuse

Reuse **data, libraries and method** — all three are genuinely validated:

- **Data:** `pjay-in/indian-railways-delays` (rail history), Open-Meteo
  (weather), `datameet/railways` (station coordinates, **CC0** — the only
  properly-licensed coordinate source I found; GeoJSON, note coordinates are
  `[lon, lat]`, and it's ~2016 vintage so verify a few).
- **Libraries:** LightGBM, pandas/pyarrow, `huggingface_hub`, FastAPI, Mangum,
  AWS SAM, AWS Lambda Powertools. These are the real "validated components".
- **Method, from the papers you already found:**
  - Fog as **categorical flags**, not raw readings — the Finnish study got
    R² 0.78 with flags and only ~0.70 with raw values.
  - **Time-based test split**, never random — the Dutch study watched accuracy
    fall from 0.723 to ~0.59 on later months.
  - **Always report against a persistence / rolling-history baseline.** The two
    most honest repos beat their baselines by 1% and 5%. Anyone claiming 94%
    "accuracy" (the Christ University study in your draft) is reporting an
    undefined metric.

**A caveat on my own research:** my subagent read READMEs, file trees and commit
histories, not the source files themselves. The licence and synthetic-data
findings are solid — those are stated on the pages. The "no reusable module"
judgement is inference from structure.

---

## 4. RailRadar: the quota is the binding constraint on your whole design

Confirmed from the docs: base `https://api.railradar.in`, every path prefixed
`/v1`, responses wrapped `{"success": true, "data": {...}, "meta": {...}}`.

**Auth:** `Authorization: Bearer rg_YOUR_API_KEY` (also accepts `X-Api-Key`).
Your draft's uncertainty here is resolved — both work, use Bearer.

**Free tier: 500 requests/month, 30/minute.** All endpoints are available on
free — nothing is paywalled. There is **no credits table**; every call is one
request. Crucially: **failed auth (401/403) does NOT count**, but every other
status code does, including 429 and 500.

**Use the response headers.** Every response from a valid key carries
`X-RateLimit-Remaining-Month` and `X-RateLimit-Remaining-Min`. Log them on every
call and refuse to proceed below a floor. This is your early-warning system.

### The endpoints that matter, and how to spend 500 requests

| Endpoint | What you get | Calls to spend |
| --- | --- | --- |
| `GET /v1/lookup/stations` | Station master list. `search/stations` returns `code, name, city, popularity, isActive, lat, lng, haltCount` — so this very likely solves **station geography in one call** | **1** (verify first) |
| `GET /v1/trains/{number}/delay` | **Per-station historical averages**: `summary{averageArrivalDelayMinutes, punctualityPercentage, maxDelayStation}` plus `route[]` with `arrivalDelayMinutes` per stop. **Server-caches 12 h.** No date window parameter | ~40, cache forever |
| `GET /v1/trains/between/{from}/{to}` | Timetable search. `date`, `byCity`, `live`, `type`, `category`, `lang`. Default (`live=false`) is a static lookup, "<5ms" | ~10 |
| `GET /v1/trains/{number}/live` | Live running. `date` works **up to 30 days back** — beyond that, `403 HISTORICAL_NOT_INCLUDED`. `authoritative=true` bypasses cache (use sparingly) | ~20 |
| `GET /v1/trains/exceptions` | All cancellations/diversions **network-wide in one call**, with `summary{}` counts. Best value per request in the whole API | ~10 |
| `POST /v1/journeys/plan` | Already returns `reliability`, `overallRisk`, `connectionProbability`, `expectedDelayMinutes` | 0 — see below |

**Subtotal ≈ 80 requests. Keep 300+ in reserve for demo day.**

Three hard rules that follow:

1. **Never call RailRadar in a loop or from a request handler without a cache
   check.** One bad `for` loop over 40 trains × a retry = your month is gone.
2. **Cache to DynamoDB *and* commit JSON fixtures to the repo.** Your demo must
   run with the network unplugged. This is not paranoia — it is the difference
   between a working demo and a dead one at 10am Sunday.
3. **No batch endpoint exists.** Nothing accepts multiple trains per call. Plan
   around it.

### A design note on `/v1/journeys/plan`

RailRadar already ships `reliability`, `risk` and `connectionProbability`. Don't
compete with it and don't wrap it — **that would make your project a thin API
client, which is exactly what judges mark down.** Your differentiator is the one
thing they do not have: **fog-conditioned, forward-looking delay distributions
tied to a user's hard deadline.** Build on `trains/between` + `trains/{n}/delay`
and own the prediction yourself.

---

## 5. Architecture: build local-first, deploy AWS as a thin layer

**The most important engineering decision in this plan**, given you have ~3.5
days and have never used AWS.

Winter Hacks rules say **local builds are eligible and judged by the same
criteria** — but the demo video **must show AWS in use** (naming it in the
writeup doesn't count). So:

> Write one Python package of pure functions. Wrap it in FastAPI. The same
> process runs under `uvicorn` on your laptop and under Lambda via Mangum, with
> zero code changes. AWS becomes a deployment target you can prove on video, not
> a dependency your demo can die on.

```
gatetime/
  config.py          constants, corridor definition, waypoints
  stations.py        station_code -> lat/lon
  raildata.py        load HF parquet -> runs dataframe
  weather.py         Open-Meteo fetch + fog feature derivation
  features.py        leak-free feature assembly
  model.py           train / load / predict quantiles
  score.py           reliability score + verdict + reason
  railradar.py       API client: cache-first, quota-aware
  cache.py           DynamoDB in cloud, SQLite/JSON locally
api/
  main.py            FastAPI app
  lambda_handler.py  Mangum(app)
web/                 static frontend
data/                parquet cache (gitignored)
fixtures/            committed JSON for offline demo
notebooks/           01_fog_signal.ipynb  <- the Day 0 gate
template.yaml        AWS SAM
```

### Services: what to use and what to refuse

| Use | Why |
| --- | --- |
| **Lambda** (container image, Python 3.11) | LightGBM + numpy + scipy is awkward in a zip; a container image is simpler. 1M free requests/month |
| **API Gateway HTTP API** | Cheaper and simpler than REST API |
| **S3** | `model.txt`, feature Parquet, station table |
| **DynamoDB on-demand** + TTL | Response cache. Partition key `pk`, TTL attribute `ttl` |
| **Amplify Hosting** | Static frontend. Drag-and-drop deploy works, no Git needed |
| **EventBridge Scheduler** | Nightly refresh — *stretch* |
| **Amazon Location Service** | Last mile — *stretch, see risk register* |
| **AWS Budgets** | Set this up **first** |

**Refuse these:**

- **SageMaker — drop it entirely.** Training LightGBM on a few million rows takes
  **minutes on your laptop**. A training job means a new container, IAM role, S3
  path convention and estimator API — hours of first-time AWS surface area for
  **zero demo value**. Train locally, upload `model.txt` to S3. An accidental
  SageMaker *endpoint* or *notebook instance* bills **by the hour** and is the
  single most common way hackathon entrants burn real money.
- **Any VPC configuration for Lambda.** If a wizard offers it, say no. A VPC
  Lambda that needs internet requires a **NAT Gateway at ~$32/month** — the
  other classic free-tier killer.
- **SNS SMS.** Email only, if you do alerts at all.
- **Bedrock** for the explanation sentence. A template string is better here, and
  model availability in `ap-south-1` is something you'd have to verify.

**Region: pick it once and never switch** — resources are regional, and a
resource created in the wrong region is invisible from the right one. This
confuses nearly every first-timer. The plan said `ap-south-1` (Mumbai); the
account cannot use it. **The application region is `ap-southeast-2` (Sydney)**
— see the A0 result below for why, and do not change it without re-checking
service availability.

---

## 6. The model

**Target:** arrival delay in minutes at the user's destination station, for a
whole run. One training row = one `(train_number, start_date)` pair; the label is
`arrival_delay_min` at the destination `station_code`.

**Train two models, not one** — this matters and your draft conflates them:

- `model_plan` — **no live features.** Used when the trip is tomorrow or later.
  This is the headline product.
- `model_live` — **includes delay at stations already passed.** Used on travel
  day. The research is unanimous that this is the strongest signal, and it is
  also the easiest win, so don't lose it by having one model that can't use it.

**Quantiles, not a point estimate.** Train LightGBM with
`objective="quantile"` at `alpha ∈ {0.1, 0.25, 0.5, 0.75, 0.9}` — five small
models, one loop. Then:

- Display range = q10 … q90, headline = q50.
- `P_late` = interpolate the inverse CDF at the user's required delay budget.
  This is the neat part: a varying per-user deadline falls straight out of the
  quantile set, no separate classifier needed.

**Features**, in expected order of value:

*Fog / weather along route (the project's thesis)*
- `vis_min` — lowest visibility at any waypoint during the run
- `hours_vis_lt_1000`, `hours_vis_lt_200`
- `vis_min_delhi_approach_0300_0800` — **the sharpest feature on this corridor.**
  An overnight Lucknow→Delhi arrival is decided by fog in the Kanpur–Delhi
  stretch between 03:00 and 08:00
- `dewpoint_spread_min` (`temperature_2m - dew_point_2m`; a small spread means
  fog is likely), `rh_max`, `cloud_cover_low_mean`
- `fog_code_hours` — count of hours with `weather_code` in {45, 48}
- `precip_total`, `wind_max`

*This train's own history at this station* — **all strictly leak-free**
- `median_delay_30d`, `median_delay_90d`, `p90_delay_90d`, `ontime_share_90d`,
  `median_delay_last7runs`, `cancel_rate_90d`

*Train and route*
- `category` (RAJ/SHT/VNDB/SUF/MEX/PAS — present in the dataset),
  `distance_km`, `n_halts`, `departure_hour`, `night_hours_in_run`

*Calendar*
- `month`, `day_of_week`

*Live only (`model_live`)*
- `delay_at_last_reported_station`, `stations_passed`, `origin_departure_delay`

### The leakage trap — read this twice

`median_delay_90d` **must** be computed from runs with `start_date` *strictly
earlier* than the run being scored. The natural pandas `groupby().median()`
includes the row itself and every future row, which will hand you a
beautiful, completely fraudulent MAE. Use a date-ordered expanding or rolling
computation, and **write an assertion that fails the build** if any feature's
source window reaches `>= start_date`. This is the number one way hackathon
models cheat without their authors noticing.

### Baselines you must beat and report

1. Predict 0.
2. **Per-train median delay at that station** (your draft's baseline).
3. Per-train median + month adjustment.

### Metrics to report

MAE, share within 15 min, pinball loss, and **q10–q90 interval coverage (should
land 75–85%)**. Then the one that actually matters for the pitch:
**the same metrics restricted to low-visibility nights.** If fog features help
anywhere, they help there, and that slice is your demo.

**Split:** train ≤ 15 Nov 2026 · validate 16–30 Nov 2026 · **test December 2026**.

---

## 7. Day-by-day with checkpoints

Hackathon runs **17–20 Dec 2026** and today is the 17th, so you have roughly
3.5 days. Every checkpoint has a pass test and a fallback. **If a checkpoint
fails, take the fallback and move on — do not debug past the time box.**

### Day 0 — Thursday 17 Dec (today): data and the one question that matters

**C0 · Tooling (30 min).**
Python 3.11 venv (`py -3.11`), deps installed, git repo, RailRadar key, AWS
account with a **budget alarm set before anything else**.
*Pass:* `import lightgbm, pandas, pyarrow` works; one RailRadar call returns 200
and you have logged `X-RateLimit-Remaining-Month`.

**C1 · Station geography (20 min).**
*Pass:* a CSV mapping ≥10 corridor station codes to lat/lon. Spot-check
LKO ≈ 26.83 N, 80.92 E and NDLS ≈ 28.64 N, 77.22 E.
*Primary:* one call to `/v1/lookup/stations`. *Fallback:* `datameet/railways`
`stations.json` (CC0) — remember `[lon, lat]` ordering.

**C2 · Rail history (45 min).**
Download HF Parquet for the corridor. Use `huggingface_hub.list_repo_files` to
enumerate `data/2026/**` rather than guessing filenames, and pull the
`2025-02-08_2026-02-07` config too.
*Pass:* ≥8,000 runs touching both a Lucknow-area and a Delhi-area station,
spanning both winters, with a `source_config` column.
*Gate:* under 3,000 runs → widen the corridor to all eastern approaches to Delhi
via Kanpur. Do not proceed on a thin dataset.

**C3 · Weather history (30 min). — already verified working, see §2**
`historical-forecast-api.open-meteo.com/v1/forecast`, all waypoints
comma-separated in one request, 1 Nov 2024 → today, hourly: `visibility`,
`temperature_2m`, `dew_point_2m`, `relative_humidity_2m`, `cloud_cover_low`,
`weather_code`, `precipitation`, `wind_speed_10m`.
*Pass:* `visibility` is **non-null for >95% of rows**, and December/January
contain hours below 1000 m. I confirmed both for Delhi and Kanpur — expect
~15–23% of winter night-hours below 200 m.
*Hard gate:* visibility all null means you used `archive-api`. Fix the host.

**C4 · ★ THE FOG SIGNAL CHECK (45 min) — the gate the project turns on ★**
Median and p90 arrival delay at destination, bucketed by `vis_min` along route
(<200 / 200–500 / 500–1k / 1k–2k / 2k–5k / >5k m), night-running trains only.
*Pass:* roughly monotone increase, the `<200 m` bucket sits **≥25–30 min above**
the `>5000 m` bucket, and low-visibility buckets hold ≥100 runs.
*If it fails:* **pivot tonight, not Saturday.** The product still stands on
per-train history alone (HF history + RailRadar delay report); demote fog to a
*displayed context signal* — "dense fog likely near Kanpur" shown next to a
history-driven verdict. The UI barely changes. The claim does.

> This checkpoint is why the whole of Day 0 is data. Everything after it assumes
> an answer. Finding out on Saturday that the relationship isn't there is the
> one failure mode that cannot be recovered inside this hackathon.

#### C4 RESULT — passed, 17 Dec 2026

6,037 corridor runs (Feb 2025 – Dec 2026), 100% matched to weather, 4,620
night-departing. Arrival delay at destination by lowest visibility along route:

| vis_min | runs | median | p90 | mean |
| --- | --- | --- | --- | --- |
| <200 m | 112 | **142.0** | 359.8 | 174.5 |
| 200–500 | 27 | 90.0 | 420.4 | 156.3 |
| 500–1k | 12 | 173.5 | 337.4 | 192.2 |
| 1k–2k | 42 | 57.0 | 296.6 | 105.4 |
| 2k–5k | 523 | 55.0 | 246.8 | 96.9 |
| >5k | 3904 | **23.0** | 228.0 | 75.8 |

**Gap: 119 minutes.** The middle buckets are non-monotone, but they hold 12–42
runs each — that is noise, not structure. The three well-populated buckets
(112 / 523 / 3904) are cleanly ordered.

**The seasonality control (`scripts/04_fog_controlled.py`) — run this before you
make the claim in public.** December–January is the fog season *and* peak travel
*and* when Indian Railways imposes network-wide fog speed restrictions, so a raw
gap partly measures "it is January". Holding the month fixed:

| slice | foggy (<500 m) | clear (>5 km) | gap |
| --- | --- | --- | --- |
| December only | 200.0 min (n=52) | 52.0 min (n=323) | **+148.0** |
| January only | 127.5 min (n=52) | 54.0 min (n=181) | **+73.5** |
| **Dec+Jan+Feb** | 148.5 min (n=118) | 50.5 min (n=716) | **+98.0** |
| **October (control)** | 20.5 min (n=16) | 24.0 min (n=518) | **−3.5** |

**Fog survives the control at +98 minutes.** And October is a clean
falsification test: fog there does *nothing* (−3.5 min), which is exactly what
you expect if the mechanism is genuine winter radiation fog rather than a
calendar artefact. A signal that appears only where the physics exists is far
more convincing than a big raw number.

This decomposes into a pitch you can defend line by line:

- Clear non-winter night → **~24 min** late (the corridor's baseline)
- Clear *winter* night → **~50 min** (+26: speed restrictions, crowding)
- **Foggy winter night → ~148 min** (+98 more: this is the fog cost)

**Modelling implications — these change what you build:**

- Fog rate by month is **0.0% from March to September**, 9.9% in December,
  20.4% in January. The fog features are *inert for seven months of the year*,
  and the training set is dominated by those months. `month` must be in the
  feature set so the model can learn when fog features apply at all. Consider
  also training/reporting on a winter-only subset.
- **Only 118 foggy winter runs.** That is the honest limit on this claim — enough
  to establish the effect, not enough to be precise about its size. Say "about
  an hour and a half" and show the sample size; do not quote 98.0.
- Clear-night p90 is already 228 min, so the *tail* is heavy even in good
  weather. Your "1 night in 10" framing matters as much as the median.

### Day 1 — Friday 18 Dec: the model

**C5 · Leak-free feature table (morning).**
*Pass:* assertion passes that every history feature's source window ends strictly
before `start_date`; no NaN in required columns; a test that perturbing a run's
date changes its features.

**C6 · Baselines (30 min).** *Pass:* all three scored on the test window, MAE and
%-within-15 printed to console.

**C7 · Model beats baseline.**
*Pass:* q50 beats the per-train-median baseline on test MAE by a margin you
write down, **and** q10–q90 coverage is 75–85%.
*Fallback:* **ship the baseline.** A clearly-presented honest baseline with good
fog context beats a broken model, and the judging criterion is literally
"working beats polished".

**C8 · Scoring and verdict (afternoon).**
Your draft's score formula is a reasonable starting point. Keep the
"not enough data" rule — fewer than ~10 past runs at that station gets no
verdict. That honesty is a differentiator, not a weakness.
*Pass:* `score_train()` returns `{p50, p90, p_late, score, verdict, reason}` and
a unit test pins the output for a fixed input.

**Friday night:** data and model are **frozen**. No model work after this point.

### Day 2 — Saturday 19 Dec: product and AWS

**C9 · API runs locally (morning).**
*Pass:* `uvicorn api.main:app` up; `GET /search?...` returns ranked trains in
under 2 s **from cache only, network unplugged**.

**C10 · Live on AWS (afternoon) — the judging-critical checkpoint.**
*Pass:* a public API Gateway URL returns the same JSON as local; CloudWatch shows
the invocation; **you have taken the screenshots for the video.**
*Fallback:* if the container build fights you, see the CloudShell path in §8.

**C11 · Frontend (evening).**
*Pass:* Amplify URL loads, search works end to end, verdict cards render,
usable at phone width.

**Saturday 23:00 — code freeze.** Sunday is not a coding day.

### Day 3 — Sunday 20 Dec: the demo

**C12 · Submission ready.**
*Pass:* ≤3-min video that **shows AWS in use** (console, architecture, a real
request hitting the deployed URL) — the rules are explicit that naming AWS in
the writeup is not enough. README with architecture diagram and data
attributions. Budget still under $1.

Stretch items — **fog replay** first, it's the strongest demo beat you have
("here is a real foggy night last winter; here is what RailDrishti would have told
you") — then recheck/alerts, then last mile. Attempt none of them before C12.

---

## 8. AWS, step by step

Your machine right now: Python 3.11 and 3.13 via `py`, Node 22, Git, **Docker
installed but the daemon is not running**, **AWS CLI not installed**.

### A. Guardrails — do this first, before creating anything

1. Sign in. **Enable MFA on the root user, then stop using root.**
2. **Set the region to Asia Pacific (Sydney) `ap-southeast-2`** in the
   console's top-right region picker. Keep it there all weekend. (This step
   originally said Mumbai; see the A0 result.)
3. **Billing and Cost Management → Budgets → Create budget.** Choose the
   zero-spend template, or a $5 cost budget, and put your email on it.
   *Do this before step 4.* It is the only thing standing between you and a
   surprise bill.
4. **Identity.** This step originally said to create an IAM user
   `gatetime-dev` with `AdministratorAccess` and a long-lived access key. That
   is not what was done and not what should be done: sign-in is through the
   account's managed role with no access keys on disk, and deployment goes
   through the scoped `GateTimeDeployRole` created at A1. **A hackathon is not
   a reason for an admin access key.**

### B. Local AWS tooling

```powershell
winget install -e --id Amazon.AWSCLI
```

```powershell
winget install -e --id Amazon.SAM-CLI
```

Then configure and verify (new terminal so PATH refreshes):

```powershell
aws configure
```

```powershell
aws sts get-caller-identity
```

That last command must print your account id. If it doesn't, nothing else will
work — fix it before continuing.

### C. Storage

5. **S3 → Create bucket.** Name it globally-uniquely, e.g.
   `gatetime-<yourname>-apsouth1`. Leave **Block all public access ON**. Your
   Lambda reads it with an IAM role, not public access.
6. **DynamoDB → Create table.** Name `gatetime-cache`, partition key `pk`
   (String), capacity **On-demand**. After it's created, open the table →
   *Additional settings* → **Time to Live** → enable on attribute `ttl`. The TTL
   step is easy to miss and is what keeps the table free.

Upload the trained model:

```powershell
aws s3 cp .\models\model.txt s3://gatetime-<yourname>-apsouth1/models/model.txt
```

### D. The API

**Start Docker Desktop and wait for it to report running** — `sam build` needs
the daemon, and this is the step most likely to stall you.

```powershell
sam build
```

```powershell
sam deploy --guided
```

Answer the prompts: stack name `gatetime`, region `ap-south-1`, allow SAM to
create IAM roles **yes**, "Function may not have authorization defined" **yes**
(it's a public read-only search API), save config **yes**. Copy the `ApiUrl`
output.

**Fallback if Docker won't cooperate — the CloudShell trick.** Open **AWS
CloudShell** from the console toolbar. It is a free Linux shell in your browser
with Python and pip, so you can build a Linux-compatible zip without Docker on
Windows: `pip install -t package -r requirements.txt`, zip it with your source,
`aws s3 cp` it to your bucket, then create the Lambda from S3 in the console.
Slower, but it has no Windows dependency and no Docker dependency.

### E. Frontend

7. **Amplify → Create new app → Deploy without Git provider.** Drag the `web/`
   folder in. You get an `https://...amplifyapp.com` URL in about a minute. Put
   the API Gateway URL in the frontend config and redeploy. (Connecting GitHub
   instead gives you auto-deploy on push, if you'd rather.)

### F. Stretch only, if C12 is already green

8. **EventBridge Scheduler → Create schedule**, cron for ~02:00 IST, target your
   refresh Lambda.
9. **Amazon Location Service** → create a place index and a route calculator for
   the last mile.

### G. After submission

Delete the Amplify app, the Location resources and the CloudFormation stack
(`sam delete`). S3 and DynamoDB at this scale cost pennies, but the habit is
worth having, and the budget alarm stays as your backstop.

### The four ways first-timers lose money here

1. A **SageMaker endpoint or notebook instance** left running — bills hourly.
2. A **NAT Gateway** created by accepting a VPC wizard's defaults — ~$32/month.
3. **Resources in the wrong region**, forgotten because the console hides them.
4. **SNS SMS** messages.

Your stack touches none of these as long as you keep Lambda out of a VPC and
leave SageMaker alone.

---

## 9. Risk register

| Risk | Reality | Mitigation |
| --- | --- | --- |
| ~~No fog↔delay signal~~ | **RESOLVED 17 Dec. C4 passed: +119 min raw, +98 min after controlling for month, −3.5 min in October as a control.** See §7 | Thesis confirmed. Remaining risk is sample size: 118 foggy winter runs |
| **Fog features inert most of the year** | Confirmed: 0% fog rate Mar–Sep, 20.4% in January | Include `month`; report a winter-only slice alongside the full test set |
| **Leakage inflates results** | The most likely silent failure | Build-failing assertion in C5; always report baselines |
| **RailRadar quota exhausted** | 500/month is genuinely tight | Cache-first client, committed offline fixtures, monitor `X-RateLimit-Remaining-Month` |
| **Wrong Open-Meteo host** | Would gut the project | C3 hard gate on null visibility |
| **Transit routing in Delhi** | **Unverified.** Your draft's "launched June 2026, covers Delhi Metro" came from an earlier chat and I could not confirm it | Keep last mile as a *stretch*. Use `Car` mode, which definitely exists. Never block the demo on it |
| **Fog forecast ≠ real fog** | Open-Meteo visibility is a model estimate, not a measurement | Say so in the UI. One-off Iowa Mesonet spot-check, not a pipeline |
| **AWS eats Saturday** | Likely, for a first-timer | Local-first architecture means AWS is a deploy target, not a blocker. CloudShell fallback ready |
| **Scope** | Your draft has 6 must-haves and 7 stretch goals in 3.5 days | Stretch goals start only after C12 is green |

### Two corrections to your draft's source table

- The **Christ University** entry reports "LSTM 94.02% accuracy" on an undefined
  metric. Don't cite it as support — a judge who asks "94% of what?" has a point,
  and you'd have no answer.
- The two GitHub projects your earlier chat found
  (`yashdiwakar422/train-delay-predictor`, `nikhilg-droid/IRCTC`) remain
  unverified. **Drop them from the deck** rather than cite them unchecked.

---

## 9b. Feature validation results (17 Dec 2026)

Ablation on 6,037 runs, leak-free features, time-based splits, 8 random seeds.
Scripts `05_ablation.py`, `06_diagnose.py`, `07_risk_ranking.py`.

### Verdict per proposed feature

| Proposed feature | Verdict | Evidence |
| --- | --- | --- |
| **Historical segment delay** | **REJECT** | +0.56 MAE, beats baseline in **2/8 seeds**. Exactly 0.00 effect in the other window. Summed segment medians correlate r=0.74 with total historical median — the split is largely redundant for predicting a *total* |
| **Corridor congestion** (nearby train delays) | **ACCEPT — best addition found** | **−10.60 MAE, 8/8 seeds.** −8.14 in the other window. Only group that helped in *both*. Combined with weather: −12.27 and the lowest variance of any model (sd 0.55) |
| **Scheduled traffic density** | **WEAK — deprioritise** | +1.13 one window, −2.36 the other. Inconsistent and small |
| **Fog / weather forecast** | **UNPROVEN — the review is right** | See below. Neither test window can answer the question |
| **Reposition as risk assessment** | **STRONGLY VALIDATED** | Point prediction gains 0.4 min. Risk ranking gets AUC 0.82–0.84 with usable calibration |

### Why the fog question is still open

The two windows disagreed about weather, and the reason is structural:

| window | runs | % foggy (<500 m) | median delay |
| --- | --- | --- | --- |
| A train (Feb–Nov 2025) | 3,571 | **0.3%** | 14 min |
| A test (Dec 25 – Jan 26) | 658 | **19.9%** | 92 min |
| B train (Feb 25 – Nov 26) | 5,285 | 3.3% | 20 min |
| B test (**Dec 2026**) | 366 | **0.0%** | 38 min |

- **Window A** has a fog-rich test but a fog-free *training* set — the model has
  never seen the regime, so weather columns are pure variance (+4.0 MAE).
- **Window B** has fog in training but **zero foggy runs in the test set**. So
  its −9.4 MAE weather gain **cannot be fog**. Weather is acting as a
  winter-severity / regime signal (cold, humid, low cloud → slower railway),
  which is genuinely useful but is *not* evidence for the fog thesis.

**Neither window tests whether a fog forecast improves prediction.** The dataset
starts Feb 2025, so the only foggy test period has no foggy history before it.

What C4 *did* establish stands: fog is strongly **associated** with delay
(+98 min within winter months, −3.5 min in the October control). What is not
established is that a model can **exploit** a fog forecast to predict better
than history and season alone.

**Engineering consequence:** do not ask the model to learn fog from 173 examples.
Apply the C4-measured relationship as an explicit, transparent adjustment on top
of the model — which is also what the Finnish study's "use flags" advice implies.

### ⚠ This winter is not foggy — demo consequence

Night hours below 500 m visibility, all 8 waypoints pooled:

| month | hours <500 m | % below 1 km |
| --- | --- | --- |
| Dec 2025 | **450** | 32.0% |
| Jan 2026 | **345** | 25.1% |
| Nov 2026 | 1 | 0.1% |
| **Dec 2026 (to the 16th)** | **5** | **1.0%** |

Last December had **90× more fog** than this one. Two hard consequences:

1. **A live demo this weekend will show no fog at all.** The headline feature
   has nothing to act on.
2. **Fog replay is now mandatory, not a stretch goal.** Replaying a real
   December 2025 night is the *only* way to show the mechanism working.

### Point prediction is a dead end — use risk instead

Same split, December 2026 test:

| | MAE |
| --- | --- |
| Baseline: this train's historical median | 58.7 min |
| Full model (history+season+weather+congestion) | **58.3 min** |

**0.4 minutes.** A well-built baseline is essentially unbeatable on point
accuracy here, exactly as the 1–5% gains in the literature predicted.

But deadline risk works:

| threshold | baseline AUC | model AUC | Brier (model vs base rate) |
| --- | --- | --- | --- |
| >30 min late | **0.833** | 0.824 | 0.183 vs 0.249 |
| >60 min late | 0.798 | **0.816** | 0.174 vs 0.241 |
| >120 min late | 0.805 | **0.836** | 0.138 vs 0.188 |

Calibration at the 60-minute threshold:

| predicted risk | actual rate | n |
| --- | --- | --- |
| 0.058 | 0.068 | 74 |
| 0.223 | 0.192 | 73 |
| 0.450 | 0.411 | 73 |
| 0.658 | 0.575 | 73 |
| 0.860 | 0.781 | 73 |

Note the honest nuance: **the baseline ranks almost as well as the model**
(+0.02 to +0.03 AUC, and it *wins* at the 30-minute threshold). The model's real
contribution is not ranking — it is **calibrated probability**. "A 19% chance of
missing your 8:30 gate" cannot be derived from a median, and that number is what
the product is actually for. Calibration at 30 min is poor (over-confident);
use 60 min and above.

---

## 9c. Advance planning vs live prediction (17 Dec 2026)

**Correction to §9b.** The congestion result there used a cutoff of *scheduled
departure* — a 0-hour horizon. That is a LIVE result and must not be read as an
advance-planning gain. Re-measured properly below.
Scripts `08_horizons.py`, `09_advance_probability.py`.

### Congestion by prediction horizon

MAE on December 2026, against a history+season baseline of 70.31 min, 6 seeds:

| cutoff | MAE | Δ | wins | coverage |
| --- | --- | --- | --- | --- |
| 72 h before departure | 62.59 | **−7.72** | 6/6 | 99% |
| 24 h before | 61.70 | −8.61 | 6/6 | 100% |
| 6 h before | **59.00** | **−11.31** | 6/6 | 100% |
| 1 h before | 59.75 | −10.56 | 6/6 | 100% |
| 0 h (at departure) | 60.38 | −9.92 | 6/6 | 100% |
| **in-journey (at Kanpur)** | **50.15** | **−20.16** | 6/6 | 46% |

Congestion **does survive to 72 h**, which surprised me. But note the gradient
is shallow — only 3.6 min between 72 h and 6 h. If this were event-level
disruption you would expect steep decay. The shallow slope says the signal is
mostly **slow-moving corridor regime level**, not fast-moving incidents. That is
legitimate for advance planning, but describe it as "the corridor has been
running badly this fortnight", never as "there is a disruption right now".

In-journey is the clear winner (−20 min) and covers only 46% of runs, because
it needs the train to have reached Kanpur.

### Corridor-wide historical reliability — REJECT

| | MAE | Δ | wins |
| --- | --- | --- | --- |
| history + season | 70.31 | — | — |
| **+ corridor history** | **108.88** | **+38.57** | **0/6** |
| + corridor history + weather | 67.63 | −2.67 | 5/6 |

Catastrophic on its own. Trees cannot extrapolate: December 2026's lagged
corridor median sits outside the training range, so every run lands in a leaf
learned from December 2025 (median delay 92 min) and the model over-predicts
massively. **Does not earn held-out performance. Dropped**, per the instruction
to retain only if it improves.

### The two models, kept separate

| model | features | MAE | vs baseline |
| --- | --- | --- | --- |
| **ADVANCE** (≥72 h) | 29 | 63.86 | −6.45 |
| **LIVE** (in-journey) | 34 | **52.32** | −17.99 |

### ⚠ The advance probability model does NOT beat the empirical baseline

Fit < 1 Oct 2026 · calibrate Oct–Nov · test December 2026. E1 is a true
leak-free per-train exceedance rate (§9b's earlier E1 was mis-specified — it
used the on-time share, i.e. P(>15 min), as a stand-in for P(>60 min)).

| estimator | >30 min | | >60 min | | >120 min | |
| --- | --- | --- | --- | --- | --- | --- |
| | AUC | Brier | AUC | Brier | AUC | Brier |
| E0 constant rate | — | 0.260 | — | 0.247 | — | 0.189 |
| **E1 per-train empirical** | **0.830** | **0.168** | 0.793 | **0.181** | **0.816** | **0.144** |
| E2 seasonal corridor | 0.607 | 0.238 | 0.599 | 0.251 | 0.586 | 0.273 |
| E3 blend E1+E2 | 0.817 | 0.188 | 0.785 | 0.196 | 0.801 | 0.176 |
| M-advance **raw** | 0.822 | 0.320 | 0.802 | 0.331 | 0.811 | 0.193 |
| M-advance **calibrated** | 0.816 | 0.187 | **0.799** | 0.187 | 0.802 | 0.150 |

**E1 wins on Brier at all three thresholds, and on AUC at two of three.** The
calibrated model reaches parity, not superiority.

Two further findings:

- **The raw model is wildly over-confident** — mean predicted risk 0.78 against
  an actual 0.40. Isotonic calibration roughly halves Brier (0.331 → 0.187) and
  is **mandatory**, not optional. Calibration before vs after, at the 60-min
  threshold: the top bucket went from predicting 0.972 against an actual 0.808,
  to 0.886 against 0.838.
- **Why it over-predicts:** the fit period contains exactly one fog winter
  (Dec 2025 – Feb 2026, median delay 92 min). Any model that keys on "it is
  December" imports *that* winter's severity. December 2026 is far milder
  (median 38 min), so the model transfers a severity that isn't there. The
  per-train empirical rate is anchored to the train's own long-run behaviour and
  does not make this mistake.

**Caveat in the model's favour:** it surrendered ~1,000 training runs to the
calibration window, while E1 legitimately uses all prior history. The honest
verdict is parity, not defeat — but parity with a one-line baseline is not a
reason to ship a model.

### What this means for the build

| horizon | use | why |
| --- | --- | --- |
| **≥72 h (advance)** | **Per-train empirical exceedance rate**, shown as "missed a 60-min buffer on 12 of its last 40 runs" | Better Brier, better calibrated, far more robust, and directly explainable |
| **≤6 h (near-departure)** | Add corridor congestion | −11 min MAE, 6/6 seeds |
| **In-journey (live)** | **The model earns its place**: MAE 52.3 vs 70.3, AUC 0.855, Brier 0.151 | Own delay so far is the strongest signal, as the literature says |

This is a better product story than "we built a model", and it is honest: the
advance tier is empirical and transparent, the live tier is learned. Do not
quote §9b's −10.6 MAE as an advance-planning result.

---

## 9d. Tier 2 validation — the ML model loses here too (17 Dec 2026)

`scripts/10_tier2_validation.py`. **Disclosure: December 2026 has already been
used for model selection** (dropping segment features, dropping corridor
history, choosing congestion), so every December number below is optimistic.
No untouched holdout remains in this dataset.

### 1. Congestion on Brier and calibration, not just MAE

Target P(>60 min), isotonic fitted on Oct–Nov only:

| horizon | AUC | Brier | ECE | ΔBrier |
| --- | --- | --- | --- | --- |
| no congestion | 0.790 | 0.193 | 0.087 | — |
| + 72 h | **0.799** | 0.187 | 0.073 | −0.006 |
| + 24 h | 0.783 | 0.190 | **0.058** | −0.003 |
| + 6 h | 0.788 | **0.185** | 0.066 | −0.008 |
| + 1 h | 0.788 | 0.189 | 0.079 | −0.004 |

Brier and ECE improve at every horizon — but by **0.003–0.008**, and **AUC is
non-monotone** (72 h best, 24 h worst). That is noise around a tiny effect, not
a horizon-ordered signal.

**Decision: congestion does NOT earn a numerical risk adjustment at any
horizon.** It stays a displayed context signal, like fog. Revisit when a second
winter of daily-collection data exists. This is the conservative reading of
"only activate where probability improvements are validated".

### 2. The live model loses to persistence — decisively

129 eligible December runs, identical sample for every estimator.

**Point prediction (MAE, minutes):**

| estimator | MAE |
| --- | --- |
| persistence (delay stays as-is) | 18.44 |
| **empirical remaining delay (per-train)** | **17.26** |
| Tier 1 per-train median (no live) | 41.22 |
| LIVE ML model | 33.31 |

**The LIVE model is nearly twice as bad as doing nothing.** This also corrects
§9c: that section's "LIVE MAE 52.3 vs 70.3" was measured against a
*history+season model*, not against persistence. Against the right baseline the
model loses badly.

**Probability of arriving >60 min late:**

| estimator | AUC | Brier | ECE |
| --- | --- | --- | --- |
| persistence hard rule | 0.875 | **0.044** | **0.010** |
| **empirical conditional on current delay** | 0.945 | 0.047 | 0.066 |
| Tier 1 per-train empirical | 0.766 | 0.137 | 0.063 |
| LIVE model raw | **0.963** | 0.079 | 0.117 |
| LIVE model calibrated | 0.953 | 0.058 | 0.044 |

The model wins on **discrimination** (AUC 0.95–0.96) but loses on **Brier and
calibration** to both simple baselines. Once a train is 80 minutes down at
Kanpur, the answer is close to deterministic, and persistence captures that
almost perfectly.

**Decision: Tier 2 in-journey is empirical too** — current delay plus a
per-train empirical remaining-delay distribution. No ML model.
Caveat: n=129. Small.

### 3. The 46% in-journey coverage is routing, not data quality

47% of corridor runs call at Kanpur at all; of those stop records, 86% carry an
actual arrival time. Coverage by destination:

| destination | runs | calls at CNB |
| --- | --- | --- |
| NDLS | 2,417 | 53% |
| ANVT | 2,895 | 48% |
| DLI | 808 | 24% |
| NZM | 10 | 0% |

**Fix: choose the cutoff station per route** — the last station with a reported
time before the destination — rather than hard-coding Kanpur.

### 4. Tier continuity

Mean |Tier 1 − Tier 2| = 0.219, correlation 0.412, and **22.5% of runs disagree
by more than 0.3**. That is correct behaviour — Tier 2 knows the train is
already late — but the UI must *explain* the change ("was 18%, now 71%: this
train left Kanpur 80 minutes down"), never silently swap one number for another.

### Consequence: RailDrishti is a statistical engine, not an ML product

At **both** tiers the empirical baseline beat the trained model. That is the
honest finding, it is consistent, and it makes the build dramatically smaller.
LightGBM stays in the repo for the ablation evidence — which is itself a strong
judging story — but **does not serve predictions**.

---

## 11. Phased build plan

Each phase ends at a checkpoint with a pass test. **Do not start a phase before
the previous checkpoint is green.** Phases T1 and T2 replace the model work in
§7's C5–C8, which the validation above retired.

> **The nationwide upgrade (U1–U5) lives in `UPGRADE.md`, not here.** T1–T5 and
> A1–A5 below are closed and describe the corridor product. `UPGRADE.md` §6
> carries the upgrade phases, §9–§12 their results, §13 the refresh decision,
> §14 the multi-train journey feasibility feature added 19 Dec 2026, and
> `U4_PREDEPLOY.md` the deployment awaiting approval. Both prediction engines
> are frozen at T2.4 and nothing in U1–U5 touches them.

### Phase T1 — Tier 1 empirical advance engine

| | |
| --- | --- |
| **T1.1** | Per-train delay distribution store: for a (train, destination), the empirical quantiles and exceedance rates from prior runs. *Pass:* returns a distribution for 20503/NDLS; a unit test pins the values |
| **T1.2** | Deadline exceedance for an arbitrary user deadline, by interpolating the empirical CDF. *Pass:* P is monotone as the deadline tightens; P=0 at +∞, P→1 at −∞ |
| **T1.3** | Sample-size policy: Laplace smoothing, and "not enough data" below 10 prior runs. *Pass:* a train with 3 runs returns `insufficient_data`, never a number |
| **T1.4** | Reliability comparison + verdict across trains for one search. *Pass:* ranks 4 demo trains, each with a reason string |

### Phase T2 — Tier 2 dynamic reassessment

| | |
| --- | --- |
| **T2.1 ✅** | Per-route cutoff station selection. **Done: 88.4% get an observation, up from 47%.** But see the split below — only **52.5%** are true en-route |
| **T2.2** | Empirical remaining-delay distribution given current delay. *Pass:* see the revised criteria below — **deadline risk accuracy is primary, MAE is secondary** |
| **T2.3 ✅** | Tier handover: information-driven, explained, stale-safe. **Done, 24/24** — also corrected the impossibility claim and a 21-run completion-boundary leak |
| **T2.4 ✅** | Fog and congestion as context only. **Done, 33/33** — also fixed the same completion-boundary leak in **Tier 1** |

#### T2.1 result — and the distinction it forced (17 Dec 2026)

Choosing the last reporting corridor station per run, with ≥60 min lead:

| | coverage |
| --- | --- |
| any observation | **88.4%** (5,334 runs) |
| **true en-route** | **52.5%** (3,169 runs) |
| no usable cutoff → falls back to Tier 1 | 11.6% (703 runs) |

The gap is real and I nearly reported 88.4% without it. **41% of cutoffs land on
Lucknow itself** — the train's own origin. Those runs report from no other
corridor waypoint, because they reach Delhi via the northern route
(Sitapur–Bareilly–Moradabad), which none of §`config.WAYPOINTS` covers.

An origin observation says only "it left late". That is **pre-departure
reassessment**, not in-journey prediction, so the two must be reported
separately — which maps cleanly onto the brief's own tier split:

| cutoff kind | share | serves |
| --- | --- | --- |
| `origin` | 41% of cutoffs | pre-departure reassessment |
| `en_route` | 59% of cutoffs | in-journey prediction |

Cutoff stations chosen: LKO 41%, ALJN 25%, CNB 19%, GZB 9%, TDL 7%.
Coverage by destination: DLI 99.7%, ANVT 92.8%, NDLS 79.3%.

Two further notes:

- **243 runs were still short of Delhi after their scheduled arrival time.**
  That is a strong "already doomed" signal Tier 2 should surface explicitly.
- A badly delayed train legitimately passes its cutoff station *after* it was
  due at the destination, so the invariant to assert is against **actual**
  arrival, not scheduled. My first version asserted the wrong one and failed.
- **Known limitation:** the northern route is invisible to the waypoint set. If
  en-route coverage needs to rise, add Bareilly/Moradabad waypoints — but that
  also means re-pulling weather. Not worth it before T3.

#### T2.2 — revised passing criteria

The earlier persistence figure of **18.44 min MAE is void**: it was measured on
the Kanpur-only sample. T2.1 changed both the eligible set and the cutoffs, so
persistence must be recomputed on the new sample before any comparison.

T2.2 passes only if all of the following hold:

1. **Identical samples.** Persistence and empirical remaining-delay are scored
   on exactly the same runs at exactly the same cutoffs. Any run either
   estimator cannot score is excluded from both.
2. **Probability first.** Brier score, calibration (ECE) and arrival-interval
   coverage are the deciding metrics; MAE is reported but does not decide.
   Interval coverage of q10–q90 should land **75–85%**.
3. **Reported separately** for `origin` and `en_route` observations — they are
   different products (pre-departure reassessment vs in-journey).
4. **Observation kinds distinguished:** an actual arrival at a station, an
   actual departure from the origin, and a pre-departure estimate are not the
   same evidence and must be labelled.
5. **Arbitrary deadlines, monotone probabilities.** Tightening a deadline can
   never lower the risk.
6. **Smoothing and fallbacks.** Minimum sample sizes, no probability of exactly
   0 or 1, and a declared back-off chain when history is thin.
7. **Strict cutoffs.** Every historical input predates the prediction cutoff.
8. **Already missed ≠ running late.** A train that cannot reach the deadline
   even with its best-ever recovery is reported as *already missed*, not as a
   high probability.
9. **Exportable.** The distributions must serialise to a compact artefact for
   A1/A2 (S3 + Lambda), not require the raw history at request time.

**If empirical remaining-delay cannot beat persistence on the probability
metrics, persistence is retained** and the empirical path becomes the fallback.
Whichever is better supported wins; there is no preference for the more
complex one.

#### T2.2 result — empirical wins, 9/9 (17 Dec 2026)

`scripts/13_checkpoint_T2_2.py`. Store built from **4,987** pre-December runs;
evaluated on **326 December runs** with a cutoff (131 en-route, 195 origin).
Back-off levels used: train 309, station+bucket 16, global 1.
(Figures below are post-correction — see T2.3.)

**Persistence recomputed — the old 18.44 min was out by 3×:**

| sample | n | persistence MAE | empirical MAE | Δ |
| --- | --- | --- | --- | --- |
| ALL | 326 | **54.47** | **36.82** | −17.65 |
| en_route | 131 | 22.41 | 14.56 | −7.86 |
| origin | 195 | 76.01 | 51.77 | −24.24 |

The old figure came from the Kanpur-only sample, where every cutoff sat late in
the journey with little time left to go wrong. The T2.1 sample is 60% origin
observations, ~500 scheduled minutes from arrival, where delay moves a great
deal. **Recomputing was essential; assuming comparability would have set the
bar three times too low.**

**Deadline risk — the deciding metric:**

| thr | sample | Brier pers | Brier emp | ECE pers | ECE emp | winner |
| --- | --- | --- | --- | --- | --- | --- |
| 30 | ALL | 0.273 | **0.109** | 0.166 | **0.046** | empirical |
| 30 | en_route | 0.161 | **0.072** | **0.126** | 0.116 | empirical |
| 30 | origin | 0.349 | **0.133** | 0.362 | **0.040** | empirical |
| 60 | ALL | 0.176 | **0.117** | 0.134 | **0.074** | empirical |
| 60 | en_route | 0.051 | **0.044** | **0.038** | 0.055 | empirical (thin) |
| 60 | origin | 0.261 | **0.166** | 0.249 | **0.090** | empirical |
| 120 | ALL | 0.135 | **0.089** | 0.088 | **0.043** | empirical |
| 120 | en_route | 0.009 | 0.009 | **0.040** | 0.046 | tie |
| 120 | origin | 0.219 | **0.142** | 0.178 | **0.060** | empirical |

**Empirical beats persistence on Brier at 3/3 thresholds and in 9/9 cells.**
Arrival interval coverage **77.3%** — inside the 75–85% target (en_route 76.3%,
origin 77.9%).

**The honest nuance:** the advantage is concentrated in **origin (long-lead)
observations**. On true en-route observations the margins are thin — Brier
−0.006 at 60 min, exactly 0.009 vs 0.009 at 120 min — and **persistence is
slightly better calibrated there** (ECE 0.038 vs 0.055 at 60 min). That is what
you would expect: once a train is an hour from Delhi there is little journey
left for a distribution to improve on "it stays as late as it is".

So: **empirical is adopted everywhere**, but the real value is in reassessing
early, which is also where the product needs it.

**State classification:** ~~already missed~~ **corrected in T2.3** — see
below. The original single state wrongly presented a historical limitation as
factual impossibility.

**Smoothing and fallbacks:** probabilities are clipped to ±1/(n+2), so never 0
or 1; monotone in the deadline by construction (read off an interpolated
inverse CDF); unknown train or station backs off train → station+bucket →
global, and the global level still yields a usable probability.

**Export (checkpoint A1):** `data/remaining_distributions.parquet`, 99 rows,
**60 KB** — trivially Lambda-sized, round-trips cleanly, and needs no raw
history at request time. Regenerated by the T2.2 script; `data/` is gitignored,
so treat it as a build artefact.

#### T2.3 result — handover, plus two corrections (17 Dec 2026)

`scripts/14_checkpoint_T2_3.py`, 24/24 checks. Two corrections to T2.2 land
here first, because both were defects rather than refinements.

**Correction 1 — a historical limit is not an impossibility.** The single
`already_missed` state fired whenever required recovery exceeded the best ever
recorded, and reported `p_miss = 1.0` with the wording *"it has never made up
149 min from here"*. That presented a limit of the record as a fact about the
world. A train making up more time than ever recorded is unlikely, not
impossible, and 4,987 runs cannot license certainty. Replaced by three states:

| state | meaning | p_miss |
| --- | --- | --- |
| `DEADLINE_MISSED` | the deadline has **actually passed** and the train has not arrived | 1.0 — the only state that is a matter of fact |
| `EXTREMELY_UNLIKELY` | required recovery exceeds anything observed | high but **< 1** (e.g. 0.9906) |
| `AT_RISK` | achievable, uncertain | the estimate |

`DEADLINE_MISSED` needs a clock, so it cannot be inferred from history alone —
the checkpoint asserts that it never fires without `now` and `deadline`. The
wording now cites the record as a record:

> 194 min down with 45 min of buffer: it would need to make up 149 min, more
> than the 31 min best ever recorded from here

**Correction 2 — a real leak, found by the completion-boundary check.** The
store filtered on `start_date < as_of`, which admitted **21 overnight journeys
that departed before the boundary but arrived after it**. Their outcome did not
exist at the prediction cutoff, so they were future information. The filter is
now on actual completion (`sched_arrival + target_delay_min`), and the store
drops from 5,008 to **4,987** runs.

T2.2's conclusion survives the fix: empirical still beats persistence on Brier
at **3/3 thresholds and 9/9 cells**, MAE 36.82 vs 54.47, coverage 77.3%. The
corrected numbers are in the table above.

**The handover itself** is *information-driven, never time-driven*:

| situation | tier | why |
| --- | --- | --- |
| no observation | 1 | nothing train-specific exists yet |
| `pre_departure_estimate` | 1 | not evidence about *this* run; weather and congestion must not move a number |
| `origin_departure` / `origin_arrival` / `en_route_arrival` | 2 | a real reading exists |
| reading older than 180 min | 1, **flagged stale** | the train has moved on |

Every assessment carries the station, timestamp, age in minutes, current delay,
a `stale` flag, and **both** risks side by side — `historical_p_miss` next to
the observation-conditioned `p_miss` — plus a plain-language `change_reason`:

> risk rose from 18% to 99%: this train was 95 min late at CNB at 03:10, which
> its history alone could not anticipate

**Regression guard:** `_guard_regression()` refuses to let a historical
fallback silently overwrite a newer observation-conditioned estimate; it keeps
the live one and discloses that it did. Verified.

**Asserted in the checkpoint:** contextual warnings never alter `p_miss`
(identical with and without fog warnings); probabilities are monotone across
arbitrary deadlines (480→0 min of slack gives 0.007→0.993); identical inputs
repeat exactly; the envelope is JSON-serialisable for Lambda; the 60 KB A1
artefact is intact.

**Persistence is now internal only** — a diagnostic baseline and fallback,
never a second number shown to a passenger.

#### T2.4 result — the warning layer (17 Dec 2026)

`gatetime/warnings.py`, `scripts/15_checkpoint_T2_4.py`, 33/33 checks.

**The Tier 1 audit found the same defect.** Tier 1's `DistributionStore`
filtered on `start_date` exactly as Tier 2 had, admitting **23 overnight
journeys** still in motion at the boundary. Fixed identically; Tier 1 now
exposes `excluded_in_flight` too. Train 12229→NDLS goes from n=297 to n=296
and the median is unchanged at 5 min, so no conclusion moves — but the leak was
real in both engines, and finding it in one should have prompted checking the
other at the time.

T1, T2.2 and T2.3 were all re-run after the change and remain green.

**Freshness is now configurable** per call (`max_age_min`), not a buried
constant; the limit in force is reported in the response, and a retained
estimate is never presented as current — the same 120-minute-old reading is
live at a 180-minute limit and stale at a 30-minute one.

**The warning layer carries four kinds of claim**, because they are different
epistemic objects and conflating them would mislead:

| kind | what it asserts | example |
| --- | --- | --- |
| `forecast` | a weather model's prediction | dense fog near Kanpur, visibility ~120 m |
| `historical_association` | a pattern in our data — **not a cause** | "about 98 minutes later on foggy nights … not a prediction for your train" |
| `observed_disruption` | a reported railway fact | cancellation, diversion, corridor running ~58 min late |
| `data_status` | a statement about **our own coverage** | source down, quota low, too few observations |

Each warning carries code, kind, severity, location, source, timestamp, a
stale flag and a passenger-facing message.

**The guarantee that matters — a warning never moves a number.** Verified
three ways:

| warning set | Tier 1 p_miss | Tier 2 p_miss |
| --- | --- | --- |
| none | 0.1768 | 0.9926 |
| fog only | 0.1768 | 0.9926 |
| congestion only | 0.1768 | 0.9926 |
| everything (7 warnings) | 0.1768 | 0.9926 |

Plus 12 train/deadline combinations with zero differences, and a **structural**
check: `tier1.deadline_risk` takes only `(dist, slack_min)` and
`exceedance` only `(minutes)`, so there is no parameter through which a warning
could reach a probability, and `warnings.py` contains no `p_miss` symbol at all.
(An earlier version of this test compared a call with itself and proved
nothing; it was replaced.)

**Specific behaviours asserted:**

- Inferred congestion is **not** claimed as an operational cause —
  `is_confirmed_cause: false`, and the message says "the cause is not reported".
- **Absence of data is not normality:** no corridor reports yields *"this is not
  an indication that the route is clear"*, and fewer than 5 observations says so.
- **Route and time relevance:** fog at Etawah on 18 Dec does not appear on a
  16 Dec journey; a 20 Dec journey gets no warning from 16 Dec weather.
- **Cancellations are separate** — `is_cancelled` is its own field, never
  blended into a delay probability, because a cancelled train is not a late one.
- **Failures are contained:** each adapter is wrapped, so a broken source lands
  in `sources_failed` and degrades the context while both engines keep running.
- **Quota awareness:** below `RAILRADAR_MONTHLY_FLOOR` the response says live
  tracking is being rationed; an unavailable source says the estimate is
  historical only.
- **Cache-ready for A4:** `cache_key()` is clock-free and stable, and adapters
  publish keys (`gt:fog:CNB:2026-12-16T03`).

The context block attaches alongside the frozen envelope without altering it.

#### T3 result — the local API (17 Dec 2026)

`api/main.py`, `api/engine.py`, `gatetime/context.py`,
`scripts/16_checkpoint_T3.py`. **64/64 checks; the full suite C0→T3 is green.**

Both engines are frozen. The HTTP layer validates input, calls them and
assembles the v2 envelope; it computes no probability.

**Fidelity** — all 12 trains in a `/search` match `tier1.assess()` exactly on
`p_miss` and `verdict`, with no train added or dropped.

**Shared context v2 works as specified.** A search over 12 trains now carries
4 shared warnings at the root instead of repeating them per train, and
relevance is recomputed per train rather than inherited:

| 03:00 Kanpur fog applied to | result |
| --- | --- |
| night train passing Kanpur | **applies** |
| evening train on the same corridor | **does not apply** |
| train not calling at Kanpur | **does not apply** |

Cancellations and diversions never reach the root. `context_refs` and
`applies_to` agree in both directions.

**Backend dedupe, not just payload dedupe:** five identical searches cause
**one** external context build (4 cache hits). The cache exposes
`get` / `put` / `get_or_fetch`, which is the shape A4 needs for DynamoDB.

**Three defects this phase found and fixed:**

1. **A future-dated observation was accepted as fresh.** A reading timestamped
   ahead of now has a *negative* age, so it passed every staleness test — a
   client could have bypassed freshness entirely. Now rejected with 422. I
   found this because my own first version of the staleness test used a future
   timestamp and still passed, which is exactly the kind of green that hides a
   bug.
2. **The Tier 2 handover overrode the "impossible schedule" verdict.** When a
   train is timetabled to arrive after the deadline even when punctual, Tier 1
   says *"scheduled to arrive after your deadline even if on time"* — but the
   handover replaced that with *"it would need to make up 1625 min"*, framing a
   schedule problem as a recovery problem. This is the T1.4 defect reintroduced
   on the Tier 2 path. **This change is in `tier2.assess_journey`, i.e. inside
   the frozen region** — it alters no probability, only which explanation is
   shown, but it is a deviation from the freeze and is flagged for review.
3. **Implicit NaN handling.** Now an explicit documented rule (above).

**Endpoints:** `/health` (cheap, loads nothing, reports artefact bytes),
`/search`, `/reassess`, `/replay`. Validation returns 422 naming the allowed
values; an unknown train returns `INSUFFICIENT_DATA` with `p_miss: null`
rather than a guess; `/replay` on a date with no data returns 404 rather than
an empty success.

**Failure behaviour:** with Open-Meteo throwing, `/search` still returns all 12
trains with **identical probabilities**, and the outage appears as a
`source_unavailable` warning rather than being hidden.

**AWS-ready:** plain ASGI app importable without boto3; Mangum handler wired
but optional; CORS set at the API; no pandas objects in the envelope; the 60 KB
A1 artefact untouched.

### Phase T3 — API · Phase T4 — Frontend · Phase T5 — Fog replay and demo

As §7's C9–C12, with fog replay promoted to **mandatory** (§9b: this December
has 5 fog-hours against last December's 450, so a live demo shows no fog).

**Priority order, per the brief:** advance planning first, then pre-departure
reassessment, then in-journey. Continuous live tracking is explicitly last and
may be cut.

---

## 12. AWS checkpoints

AWS integration is a **core hackathon requirement**; AI/ML is not. Dropping
LightGBM from production (§9d) therefore costs nothing against the judging
criteria — and §5's architecture is unchanged by it, because SageMaker was
already excluded. The serverless shape stays exactly as planned; only the thing
inside the Lambda got simpler and faster.

**Local-first is preserved.** Every engine stays a pure Python function,
testable with no AWS account. AWS is a deployment target, never a dependency of
the demo.

### API contract v2 — frozen

**Version history**

| version | change | why |
| --- | --- | --- |
| v1 | original envelope, warnings inline per train | first freeze, before T3 |
| **v2** | shared route-level context hoisted to the response root with ids; per-train `context_refs`; train-specific warnings stay inline | a search over 12 trains repeated the same fog and corridor warnings 12 times, inflating the payload and the DynamoDB read count |

`contract_version` is returned in every response so a client can tell which it
is talking to.

| route | method | purpose |
| --- | --- | --- |
| `/search` | GET | Tier 1 advance assessment. `from`, `to`, `date`, `deadline`, `last_mile_min` |
| `/reassess` | GET | Tier 2. `train_number`, `dest_code`, `date`, `deadline` |
| `/replay` | GET | Fog replay for the demo. `date`, `from`, `to` |
| `/health` | GET | Liveness, data version, artefact presence |

**v2 envelope:**

```json
{ "contract_version": "2.0", "tier": 1,
  "as_of": "2026-12-01", "deadline": "2026-12-18T09:00:00+05:30",
  "data_version": "2026-12-16",
  "context": {
    "warnings": [
      { "id": "ctx_1", "code": "fog_forecast", "kind": "forecast",
        "severity": "severe", "location": "CNB",
        "source": "Open-Meteo forecast", "observed_at": "...",
        "message": "Dense fog forecast near Kanpur ...",
        "applies_to": ["12229", "12003"] } ],
    "counts": { "severe": 1, "caution": 0, "info": 2 },
    "sources_failed": [], "generated_at": "..." },
  "trains": [
    { "train_number": "12229", "train_name": "LUCKNOW MAIL",
      "p_miss": 0.176, "status": "ok", "n_runs": 297,
      "median_delay": 5.0, "range_low": -1.0, "range_high": 78.6,
      "verdict": "Risky", "reason": "...",
      "context_refs": ["ctx_1"],
      "warnings": [
        { "code": "cancelled", "kind": "observed_disruption", ... } ] } ] }
```

**The `cache` block, and what `keys` means.** Every response carries
`cache: {hits, misses, fetches, keys}` as diagnostics. `hits`, `misses` and
`fetches` are **per request** — a session counter over a shared store — so two
warm repeats return byte-identical envelopes. `keys` is the only field whose
*meaning* depends on the backing store, and the name is frozen under v2:

| store | `keys` means |
| --- | --- |
| in-memory (local, single process) | entries the store currently holds — a true total |
| DynamoDB (deployed) | entries **this container has written** — so a pure hit reports `0`, and a cold container starts again at `0` |

Reading a true total from DynamoDB needs a `Scan` on every request, which costs
more than the cache saves; the permission is deliberately not granted. `keys` is
therefore a lower bound on deployed cache occupancy and must never be read as
cache size, nor compared across containers.

**Serialisation rule.** The frozen engines use pandas' NaN for "no value".
JSON has no NaN, and a NaN probability compares false to everything including
itself, so it propagates silently. The API converts it to an explicit `null` at
the boundary; `insufficient_data` therefore carries `"p_miss": null`. The
engines are not modified.

**The five rules v2 adds, each asserted in the T3 checkpoint:**

1. **Shared context is deduplicated at the root**, with stable `id`s.
2. **Train-specific warnings stay in the train's own `warnings`.**
   Cancellations and diversions are always train-specific — never shared.
3. **`context_refs` associates shared warnings with the trains they apply to**,
   and `applies_to` carries the reverse mapping for convenience.
4. **A shared warning does NOT automatically apply to every train.** Relevance
   is recomputed per train from its own route and journey window. A fog warning
   at Kanpur at 03:00 applies to a train passing Kanpur near 03:00, not to an
   afternoon train on the same corridor.
5. **Deduplication happens at the backend, not just in the payload.** Context
   is fetched once per `cache_key`, so N trains sharing a cache key cause one
   retrieval — which is what actually saves RailRadar quota and DynamoDB reads.

Two compatibility requirements follow, both recorded as dependencies:

1. **`DistributionStore` needs a `from_precomputed()` path.** It currently
   builds from a 350k-row stops frame — fine locally, far too slow and too
   large for a Lambda cold start. A1 exports compact precomputed distributions;
   the loader reads those. *This is the one code change AWS forces.*
2. **No pandas work at request time.** Precompute in the nightly job, serve
   lookups only.

### Checkpoints

Each is independently testable. **A0 gates everything.**

#### A0 ✅ Account guardrails
- **Depends on:** nothing. Do this first.
- **Deliverable:** budget alarm, non-root IAM user, region pinned `ap-south-1`.
- **Pass:** `aws sts get-caller-identity` prints the account id; a budget exists
  with your email on it.
- **Fail:** any resource created before the budget exists. Stop and set it.
- **Cost:** free.

#### A1 ✅ S3 — datasets and precomputed distributions
- **Depends on:** A0; Phase T1 complete.
- **Deliverable:** bucket holding `data/corridor_stops.parquet`,
  `data/weather_hourly.parquet`, and `dist/distributions.parquet` — the
  precomputed per-(train, destination) quantiles and exceedance rates.
- **Pass:** `aws s3 ls` shows all three; a local script loads
  `distributions.parquet` and reproduces a known `p_miss` from checkpoint T1 to
  within 0.001.
- **Fail:** distributions file larger than ~5 MB (then aggregate harder), or
  reproduced `p_miss` disagrees — meaning the export lost information.
- **Cost:** pennies. 5 GB free for 12 months. Keep Block Public Access **on**.

#### A2 · Lambda — serving both engines
- **Depends on:** A1.
- **Deliverable:** one Python 3.11 function, FastAPI + Mangum, loading
  `distributions.parquet` from S3 once per container.
- **Pass:** `sam local invoke` returns a valid `/search` envelope; deployed
  function returns **byte-identical JSON** to the local `uvicorn` run for the
  same query; cold start under 3 s, warm under 400 ms.
- **Fail:** needing a VPC (it must not), or a package over 250 MB unzipped —
  dropping LightGBM from production makes both far easier, which is a real
  benefit of §9d.
- **Cost:** 1M requests/month always free. **Never attach a VPC** — a NAT
  Gateway is ~$32/month.

#### A3 ✅ · API Gateway — the public endpoint
- **Depends on:** A2.
- **Deliverable:** HTTP API (not REST — cheaper, simpler) with the four routes,
  CORS allowing the Amplify origin.
- **Pass:** `curl` against the public URL returns the same JSON as `sam local`;
  a browser fetch from the Amplify origin succeeds without a CORS error.
- **Fail:** CORS blocked (the most common first-timer wall — fix at the API, not
  in the frontend), or routes returning 403 from a missing stage.
- **Cost:** ~~1M requests/month free for 12 months~~ — **wrong for this
  account**, corrected at deployment. See the A3 result.

#### A3 result — the endpoint is public (18 Dec 2026)

`scripts/20_checkpoint_A3.py --deployed`: **43 checks, all passing, with four
stated limitations.** The endpoint is

    https://kh1qigfraj.execute-api.ap-southeast-2.amazonaws.com

| deployed | |
| --- | --- |
| API | `gatetime-http`, id `kh1qigfraj`, protocol **HTTP** |
| routes | exactly four explicit `GET` routes; an undeclared path 404s at the gateway with **no Lambda invoked** |
| integration | `AWS_PROXY`, payload 2.0, 15 s, one integration shared by all four |
| stage | `$default`, auto-deploy |
| throttle | **5 req/s, burst 5** (burst reduced from 10 after the 503 finding), live on the stage |
| CORS | `http://localhost:5173`, `http://127.0.0.1:5173`; `GET, OPTIONS`; no credentials |
| invoke | `apigateway.amazonaws.com`, `ArnLike` `…:kh1qigfraj/*/*` — this API alone |
| access logging | **off, deferred to A6** |
| cost | **$0.00** month to date; credits **$140.00** untouched |

**All four routes answer over HTTPS** and `/search` returns the same `trains`
array as the local handler, with the same contract version, cutoff and data
version. End-to-end latency from India is **615 ms median** — almost all of it
Mumbai-to-Sydney round trip, against the function's own 45 ms.

##### The free tier this project assumed does not exist here

This mattered enough to check rather than repeat. **The account was created on
2026-12-17**, after the 15 July 2025 change, so it is on the **six-month FREE
plan with a credit balance**, not the old twelve-month free tier.
`GetFreeTierUsage` returns **zero entries**: there is no classic free-tier
allowance being tracked at all. API Gateway requests are billed at roughly
**$1.00 per million** and settled against the **$140.00** of remaining credits,
which expire **2027-06-17**. Every "1M requests/month free for 12 months" line
in this plan, including the one in A3's own definition and the reasoning in the
A2 report, was wrong for this account.

**Rejected requests are not free either.** AWS meters calls *received*, and the
pricing documentation does not exempt 4xx. A throttled 429 is a request the
gateway received. The limiter protects the function; it does not protect the
bill.

##### What a stranger can and cannot cause

The endpoint is public and unauthenticated. **CORS is not authentication** — it
is a browser rule, and `curl` or any script ignores it entirely. Verified in a
real browser rather than by reading headers: from the allowlisted origin the
fetch returned **200 with 12 trains**; from `http://127.0.0.1:5174`, one port
away, Chrome refused it with *"No 'Access-Control-Allow-Origin' header is
present on the requested resource"*. Exactly one layer sets that header.

**No public request can reach anyone else's API.** `load_or_fetch` used to fall
through to a live Open-Meteo pull whenever `weather_hourly.parquet` was absent
— on the request path, with a 120 s timeout over four tries, behind a 15 s
function timeout. Every such request would have burned the full timeout, billed
for it, and sent traffic to Open-Meteo. `gatetime.weather.fetching_allowed()`
now refuses when `GATETIME_OFFLINE` is set **or** when
`AWS_LAMBDA_FUNCTION_NAME` is present, so a fetch is refused in Lambda even if
nobody configured it; `GATETIME_ALLOW_FETCH=1` is the only way through, and only
the data-building scripts set it. Proved by removing the network — every route
answers 200 with `socket.socket` raising, and **not one socket is opened**.
RailRadar has no client in the serving path at all, only a status block read
from the environment, and the deployed function has no key, so `quota_remaining`
reports null and nothing can spend it.

##### A burst past ten becomes 503, not 429

Forty genuinely simultaneous requests (connections opened first, all threads
released on a barrier) returned **13 × 429, 15 × 200, 12 × 503**. The 503s are
the finding: the gateway admitted those requests and **Lambda** refused them,
because this account's ceiling is **10 concurrent executions** and a burst of 10
is exactly that ceiling. Setting the burst to 5 would turn those 503s into clean
429s shed at the gateway. The burst of 10 is the owner's decision, so it stands
and is recorded. Nothing under load returned a wrong answer — every response was
either correct or an explicit refusal.

An earlier run of this same test reported **zero** 429s and looked like a
working limiter doing nothing. It was the test: from here each request spends
~600 ms on DNS and TLS, so fifteen "simultaneous" requests trickled in over more
than a second and never exceeded 5/s.

**Burst reduced to 5, verified once (18 Dec 2026).** The same bounded test, 40
simultaneous requests: **17 × 429, 13 × 200, 10 × 503**, against 13/15/12 at a
burst of 10. Fewer 503s, and they are **not eliminated** — gateway throttling is
best-effort and distributed, and a slow invocation still holds one of the ten
concurrency slots. No claim is made that 503 cannot happen. Ordinary paced
requests are unaffected: all four routes answered 200 before the burst, and
`/health` and a full 12-train `/search` both answered 200 immediately after it.

One thing the pacing exposed: `/search` costs **~1.8 s end to end** against
`/health`'s ~0.67 s. `/health` deliberately does not load the engines, so with
traffic this sparse most `/search` calls land on a fresh container and pay the
artefact load. The function's own warm duration is still 45 ms.

##### The deploy role, narrowed rather than merely verified

`apigateway:*` on `*` is gone. In its place: `apigateway:POST` on `/apis`
**conditioned on `aws:RequestTag/Project = RailDrishti`**, `GET` on `/apis` and
`/apis/*`, `POST`/`PATCH`/`DELETE` on `/apis/*` only, and a deny on every
apigateway action outside that allowlist. Verified by simulation: creating an
API **untagged or wrongly tagged is denied**, and `/domainnames`, `/vpclinks`,
`/apikeys`, `/usageplans`, `/restapis` and `/clientcertificates` are all
**explicitDeny**. `apigateway:Request/ApiName` would have been the tighter
control but AWS defines it for `CreateRestApi` only, not for HTTP APIs.

Three mistakes along the way, all caught before they mattered:

1. The first deny used `NotAction` with `NotResource`, which denies *every other
   service on every other resource* — it would have revoked Lambda and S3 from
   the role. Caught by reading the rendered document before applying it.
2. The first allow let `POST` on both `/apis` and `/apis/*`, so the tag
   condition was decorative: an untagged API could still be created.
3. `SimulatePrincipalPolicy` said creation was allowed; the real `CreateApi`
   failed. **Tagging at creation authorises against a separate resource**,
   `/tags/<url-encoded API ARN>`, which the simulator never surfaces. Now
   allowed, scoped to API ARNs only and still under the tag condition.

Creating the stage then needed `apigateway:TagResource`, a distinct action from
the HTTP verbs. Rather than widen the role for a convenience, the stage is
created **untagged** — the API itself carries `Project=GateTime`, which is what
cost allocation and discovery use.

**Emergency shutdown:** `aws/EMERGENCY.md` and `scripts/a3_kill_endpoint.py`.
It deletes the `$default` stage first, because that is the only step that stops
requests reaching anything: the URL then 404s at the gateway with no Lambda
invoked. Removing the invoke permission alone would leave every request
answered **500** — unreachable function, still a received, billable request.

**Deferred:** access logging to A6 (per-request CloudWatch ingest on a public
endpoint), the cache counter to A4, frontend percent-encoding to A5. The browser
check incidentally settles A5's mechanics: `URLSearchParams` encodes `+` as
`%2B` correctly, and the deployed API echoed `2026-12-20T09:00:00+05:30` back
unchanged.

#### A4 · DynamoDB — cache and monitored journeys ✅
- **Depends on:** A0.
- **Deliverable:** `gatetime-cache`, partition key `pk`, on-demand, **TTL
  enabled on `ttl`**. Two item kinds: `rr#<endpoint>#<args>` for RailRadar
  responses, `trip#<id>` for saved journeys.
- **Pass:** a repeated `/search` makes **zero** new RailRadar calls, proven by
  an unchanged `X-RateLimit-Remaining-Month`; a written item disappears after
  its TTL.
- **Fail:** TTL not enabled (storage grows forever), or cache misses on repeat —
  which would burn the 500-request monthly quota.
- **Cost:** 25 GB free. Enabling TTL is what keeps it there.

#### A4 result — the cache is live (18 Dec 2026)

`gatetime-cache`, ap-southeast-2: on-demand, one partition key `pk`, no
secondary index, **TTL enabled on `ttl`**, deletion protection off, and a
**maximum on-demand throughput of 10 read / 10 write units** — double what the
gateway's 5 requests/second can admit, and a ceiling on anything else. A rate
ceiling, not a spending cap.

`scripts/22_checkpoint_A4.py --deployed`: **49 checks, green, three stated
limitations.** Full suite green: `00`, `11`–`16`, `17 --s3`, `18 --deployed`,
`20 --deployed`.

**Two item kinds, two lifetimes, one table.** The plan named `rr#` and `trip#`
keys, but the application has emitted `gt:<kind>:<parts>` since before A4 —
`warnings.cache_key`, written with the comment that A4 could put DynamoDB in
front "without touching logic". The store was built against the invented `#`
form and was corrected to read the real one. The defect mattered: `kind_of`
returned the context kind for every key, so a `gt:trip:` saved journey would
have been given the one-hour cache TTL and deleted. A trip is now written with
**no `ttl` attribute at all**, so DynamoDB's sweeper never touches it, while
`ctx`, `fog`, `board` and `rr` keep the hour. Keys in the checkpoint are built
by the application's own function, so the two cannot drift apart again.

**TTL is never trusted for correctness.** DynamoDB deletes on its own schedule,
typically within 48 hours, and returns expired items until it does, so every
read checks `ttl` itself. Verified against the real table: an item still
physically present reads as absent. Expiry is in **epoch seconds**;
milliseconds would place it ~50,000 years out, which DynamoDB accepts and never
acts on, and storage would grow forever.

**The A2 counter defect is closed.** Counters are per request while the store
stays shared, so two warm repeats return identical envelopes. `scripts/18` now
compares the whole envelope with **nothing excluded**.

**Cross-container hits proven, not assumed.** After a forced cold start — every
container discarded by a configuration change — the next request reported
`hits 1, fetches 0`, and the item was read straight out of DynamoDB under the
key the response itself reports.

**A cache outage costs speed, never an answer.** Pointed at a table that does
not exist, the endpoint returned 200 with the same 12 trains in 5.8 s, and the
envelope said plainly that nothing was cached. Four simultaneous first requests
all answered identically, each counting only its own lookup.

**A guardrail regression I caused, and rolled back.** The narrowed policy was
typed from the repository's copy of the document, which had drifted from what
was live. Applied as v7, it silently dropped `logs:PutLogEvents` and the denies
on `budgets:ModifyBudget`, `budgets:DeleteBudget` and `account:CloseAccount`.
Found because `18 --deployed` failed on `logs:DescribeLogGroups`. v7 was
withdrawn, and **v8 was rebuilt from the live v6 document** with exactly one
change — the DynamoDB resource scoped to `table/gatetime-*` — asserted
statement by statement before it was applied. v6 is kept as the rollback
target. The lesson is narrow: never type a policy from a copy; derive it from
the live document.

Scoping has one consequence worth recording: `dynamodb:ListTables` authorizes
against `table/*`, so a role scoped to `table/gatetime-*` cannot call it. The
teardown verification uses `describe-table` instead, where
`ResourceNotFoundException` is the success case.

**Not met, stated rather than reclassified:**
- The pass criterion asks for an unchanged `X-RateLimit-Remaining-Month`. There
  is no RailRadar client in the serving path and no key in the deployed
  function, so no such header exists to read. Proved instead: a repeat performs
  zero retrievals, and A3 showed the request path opens no socket at all.
- TTL *deletion* is not watched. Nothing that finishes in a minute can observe
  a sweep that takes up to 48 hours.
- `keys` means something different behind DynamoDB — entries this container
  wrote, so a hit reports 0. Counting the true total needs a `Scan` on every
  request, which costs more than the cache saves and is deliberately not
  granted. Contract v2 is frozen, so the field keeps its name.

**Cost: $0.00** gross and net, month to date. Credits read **$160.00** against
$140.00 at A3 — the balance went up, not down. Nothing here caps spend: the
table is on-demand and scales with whatever the public endpoint receives.

#### A4 closed — what is recorded at closure (18 Dec 2026)

A4 is approved and closed. The successful full regression run stands; the
earlier attempts that failed on local DNS resolution are not evidence of
anything about the deployed stack and are not to be rerun on that account.

Four statements carry forward, each a limit on what the A4 evidence supports:

1. **Concurrent response correctness is verified; single-flight retrieval
   deduplication is not.** Four simultaneous first requests returned identical
   answers, each counting only its own lookup. That proves the cache cannot
   corrupt a concurrent answer. It does not prove that N concurrent misses
   collapse into one retrieval — there is no lock, no in-flight registry and no
   conditional write, so N concurrent misses may each fetch. With no RailRadar
   client in the serving path this costs duplicate work, not quota; it would
   matter the moment a metered upstream is added.
2. **TTL deletion timing is best-effort.** DynamoDB sweeps on its own schedule,
   typically within 48 hours, and serves expired items until it does. Every read
   therefore checks `ttl` itself. Deletion is a storage-reclamation mechanism,
   never a correctness mechanism, and nothing in this project waits on it.
3. **The changed `cache.keys` semantics are documented**, in the contract
   section above and at `CacheStore.size()`. The field name is frozen under v2;
   its meaning behind DynamoDB is not the same as its meaning in memory.
4. **IAM changes are always derived from the live policy, with a verified
   rollback version retained.** v7 was typed from the repository's drifted copy
   and silently dropped `logs:PutLogEvents` and three denies; v8 was rebuilt
   from the live v6 document with exactly one intended change, asserted
   statement by statement before it was applied, and v6 is kept as the rollback
   target. This is now a standing rule in `CLAUDE.md`, not a lesson from one
   incident.

#### A5 · Amplify — frontend hosting
- **Depends on:** A3.
- **Deliverable:** static frontend deployed, pointing at the API Gateway URL.
- **Pass:** public HTTPS URL loads, a search completes end to end, usable at
  375 px width.
- **Fail:** API URL hard-coded to localhost in the built bundle.
- **Cost:** ~~free tier covers demo traffic~~ — **wrong for this account**, the
  same legacy assumption A3 corrected. Amplify serving draws credits. **Delete
  the app after submission.**

#### A5 (part 1) — the frontend, built and checked before anything is hosted
(18 Dec 2026)

`web/` is five files and 21.5 KB: `index.html`, `styles.css`, `app.js`,
`query.js`, `config.js`. **There is no build step and no npm dependency**, so
nothing can be bundled wrong, no build minutes can be billed, and the folder
that is checked is byte-for-byte the folder that is uploaded.

`scripts/24_checkpoint_A5.py`: **44 checks green, two stated limitations**,
with the full local suite (`00`, `11`–`16`) green alongside it.

**The query builder is executed, not read.** `web/query.js` holds everything
that is not DOM work, and the checkpoint runs it under node. That is what makes
the A2 finding testable from the client side: a deadline offset whose `+` is
not percent-encoded becomes a *space* in a query string, so
`2026-12-20T09:00:00+05:30` would arrive as 05:30 — a deadline four and a half
hours earlier than the one the traveller typed, with every probability below it
answering a question nobody asked. The URL is built with `URLSearchParams`, and
the checkpoint asserts `%2B05%3A30` is present and that no bare `+` survives in
the query string.

**A5's named failure mode, closed at both ends.** `config.js` ships the
deployed gateway URL; localhost is not the default and not a fallback. The
`?api=` development override is refused unless the page is *itself* served from
a local address, so the hosted page cannot be pointed at an arbitrary URL by a
link. The checkpoint asserts the URL in `config.js` equals the one in
`aws/amplify/app.json`, which is the gateway A3 actually deployed.

**Risk is shown as a railway signal aspect**, which is the corridor's own
vocabulary: green, amber, red, and an unlit lamp for *Not enough data*. The
checkpoint takes the verdict strings from `gatetime/tier1.py` and asserts every
one of them maps to an aspect that has a colour in the stylesheet — so a new
verdict cannot render as a blank.

**A null probability never becomes a number.** `insufficient_data` carries
`p_miss: null` by the contract's serialisation rule; the page renders "not
enough data" and the run count, never `0%` and never `NaN%`.

**The ruler measures slack, not clock time.** The first version drew a shared
time axis, which looked right until the real data arrived: scheduled arrivals
on this corridor span **two days** — Gomti at 15:00 the same afternoon, the
Rajdhanis at 13:38 two days later — so every train collapsed into a thumbnail
at one end. It now measures each train's slack against the deadline, one scale
for all trains so they stay comparable, capped at 12 hours with a notched end
beyond it. The red line is the deadline less the station-to-door minutes, which
is also what makes that input visible.

**Verified end to end against the deployed API before hosting exists.** Served
at `127.0.0.1:5173` — already in the gateway's CORS list — the page returned 12
trains with no CORS error, no console error, mixed verdicts at an 18:00
deadline (*Safe* at 7%, *Don't take* at 100%, one *Not enough data* on two past
runs), the four route-level warnings rendered as context, and the provenance
line reading contract v2.0, history to 2026-12-16. Checked at 375 px: the form
falls to two columns, the verdict stacks under the train name, and nothing
overflows.

**Not met, stated rather than reclassified:**
- The hosted app is not checked until `--deployed` can run.
- A CORS preflight from the Amplify origin cannot be proven before that origin
  exists. The dev-origin preflight is real evidence that the gateway owns CORS
  and that the single-header rule holds; it is not evidence about the hosted
  origin.

#### A5 result — the frontend is public (18 Dec 2026)

    https://main.d2vbo4qpzl7vgt.amplifyapp.com

`gatetime-web`, app id `d2vbo4qpzl7vgt`, ap-southeast-2: platform **WEB**,
**no Git provider**, auto-build off, no basic auth, branch `main` (PRODUCTION),
five files and 21.5 KB uploaded as deployment `0000000001`. There is no build,
so no build minutes exist to bill.

`scripts/24_checkpoint_A5.py --deployed`: **77 checks green, two stated
limitations.** `scripts/28_verify_a5.py`: **50 checks green, four stated
limitations.** Local suite `00`, `11`–`16` green.

| deployed | |
| --- | --- |
| app | `gatetime-web` / `d2vbo4qpzl7vgt`, platform WEB, tagged `Project=GateTime` |
| branch | `main`, PRODUCTION, auto-build **off**, tagged separately |
| bundle | 5 files, served byte-identical to the repository, `X-Frame-Options: DENY`, `nosniff`, `no-referrer` |
| CORS | gateway `AllowOrigins` now 3: the two dev origins **plus** `https://main.d2vbo4qpzl7vgt.amplifyapp.com` |
| cost | **$0.00** month to date, gross and net |

##### Five corrections demanded before deployment, and what each cost

**1. `amplify:*` is gone.** `GateTimeAmplifyHostingPolicy` grants **eleven
named actions** and denies nine. It was derived from the live v8 document, and
`GateTimeDeployPolicy` **v9** is that document with the `FrontendHosting`
statement removed and **every other statement byte-identical** — asserted
statement by statement before it was sent, and re-read from IAM afterwards.
**v8 is retained**, so the rollback is `--rollback`: detach the new policy, set
v8 default.

A second policy rather than one larger document because **v8 was already 5,418
of the 6,144 characters a managed policy may hold** and the narrow grant does
not fit in the 726 that remain. The assertion that caught this was my own size
check, before anything was applied.

**The documentation's resource table is not what the service enforces.** Three
calls were denied in turn, and each AccessDenied message named a resource the
table does not mention:

| call | documented | what the service actually evaluated |
| --- | --- | --- |
| `GetBranch` | `branches*` | the branch — but on a branch that does not exist yet there are no tags, so a `ResourceTag` condition can never hold. Existence is now probed with `ListBranches` |
| `ListBranches` | `apps*` | `apps/<id>/branches/*`, a collection with no tags |
| `CreateDeployment` | `branches*` | `apps/<id>/branches/main/deployments/*`, likewise |

So the tag gate sits where tags exist — `GetApp`, `DeleteApp`, `GetBranch` —
and the sub-collection calls are scoped by ARN alone. **A branch does not
inherit its app's tags**, so the deploy tags the branch too; without that,
`CreateDeployment` is denied by the project's own condition. `DeleteApp`
against an untagged app simulates as denied, which is the point of the whole
exercise.

**2. The twelve-month free tier does not exist here either.** A3 established
it for API Gateway; `GetFreeTierUsage` still returns **zero entries**. Amplify
Hosting is therefore **consumption against the credit balance** — roughly
$0.15/GB served, $0.023/GB-month stored — not an allowance. `app.json` records
`expected_monthly_usd: null` and `assume_credits_are_consumed: true`, and the
checkpoint fails if that wording returns to "free".

**3. Nothing subscribes or upgrades.** Platform is **WEB**, never
`WEB_COMPUTE`, and the deploy role is now explicitly denied `amplify:UpdateApp`
— the one call that could convert a static site into an SSR compute app after
the fact — along with `UpdateBranch`, `StartJob` and `CreateBackendEnvironment`.

**4. Teardown subtracts; it does not overwrite.** The one-line
`aws apigatewayv2 update-api --cors-configuration ...` this plan used to carry
would have replaced `AllowMethods`, `AllowHeaders`, `MaxAge` and any origin
added since with values typed from this repository — the A4 mistake in a
different place. `scripts/27_teardown_a5.py` reads the live configuration,
removes **exactly** the Amplify origin, writes every other field back as it
found it, asserts afterwards that none of them moved, and refuses to leave
`AllowOrigins` empty.

##### What the hosted site does, proven rather than assumed

- **All four routes answer from the deployed gateway**: `/health`, `/search`
  (12 trains, 1.8 s), `/reassess`, `/replay` — each declaring contract v2.0.
- **Prediction parity is exact.** The hosted answer was compared with the local
  frozen Tier 1 engine for the same query: **12/12 trains identical** in
  `p_miss`, `verdict`, `status` and `slack_min`, in the same order, with a null
  probability still null on the wire.
- **The deadline survives the trip.** The browser's own request, read back from
  the hosted page's performance entries, carries
  `deadline=2026-12-20T09%3A00%3A00%2B05%3A30` cross-origin in 864 ms. The
  unencoded form is refused with 422 rather than silently answering a question
  about a different hour.
- **CORS is the gateway's, and it is narrow.** A preflight from the Amplify
  origin returns **204 with that exact origin**; one from
  `https://evil.example.com` returns **no allow-origin header at all**; the
  real GET carries exactly one. A 422 body is readable cross-origin too, which
  is what lets the page show the API's own words.
- **Fog replay**: 2025-12-25 returns the three recorded runs, worst **547
  minutes late**, with the response saying plainly that it is a replay of
  recorded outcomes and not a prediction. A date with no runs is a clean 404.
- **Loading and error states**: the button disables and the page says
  "Checking recorded arrivals for 2026-12-20…"; submitting without a date
  shows "Pick a date and the time you need to be there." and makes no request.
- **375 px**: `document.documentElement.scrollWidth === 375`, no horizontal
  overflow, 12 trains rendered, verdict stacked under the train name.
- **No credential anywhere**: nothing credential-shaped in the hosted bundle,
  the only header sent is `accept`, the function's environment holds no key,
  and `/health` names no ARN or account id.
- **Nothing unnecessary exists**: one Lambda, one HTTP API, one Amplify app,
  one bucket, one log group — all RailDrishti's.
- **The guardrails are as A0–A4 left them**: throttle 5/5, access logging off,
  DynamoDB on-demand with TTL and a 10/10 ceiling, logs at 7-day retention, no
  VPC, both budgets in place at $0.00 spend.

**Not met, stated rather than reclassified:**
- **The `404-200` rewrite keeps the 404.** An unknown path serves RailDrishti's
  own `index.html`, but with status 404. The page has no client-side routes, so
  nothing depends on it, and `UpdateApp` is denied by design — changing the
  rule would mean recreating the app and changing the public URL.
- **Lambda still has no reserved concurrency.** Impossible on this account, as
  A2 found: the ceiling is 10 for the whole account and AWS refuses any
  reservation leaving fewer than 10 unreserved. The account ceiling is the cap,
  and the check now asserts it has not been raised.
- **Cost Explorer lags up to 24 hours**, so today's Amplify usage may not
  appear in the $0.00 yet.
- **Nothing here caps spend.** A throttle bounds a rate, a budget alerts,
  credits settle a bill afterwards. **Delete the app after submission:**
  `py -3.11 scripts\27_teardown_a5.py --apply`.

#### A6 · CloudWatch — monitoring and logging
- **Depends on:** A2.
- **Deliverable:** structured JSON logs per request (route, latency, cache
  hit/miss, RailRadar quota remaining, data version); one metric filter and
  alarm on error rate.
- **Pass:** a log group shows a real invocation with the quota figure in it;
  a deliberately bad request raises the alarm. **Screenshot this for the video.**
- **Fail:** `print()`-only logs with no structure, or no retention set — logs
  are the cheapest evidence of "Built on AWS" and a judge will look.
- **Cost:** 5 GB ingest free. **Set retention to 7 days**; the default is
  "never expire".

#### A7 · EventBridge + SES — proactive reassessment *(conditional)*
- **Depends on:** A4, A6, and **Phase T2 complete**.
- **Deliverable:** a schedule firing a reassessment Lambda that re-scores saved
  trips and emails when a verdict changes.
- **Pass:** a seeded trip whose verdict changes produces exactly one email;
  an unchanged verdict produces none.
- **Fail:** fan-out that could exceed the RailRadar quota — **cap re-checks at
  20 trips per run and refuse below 300 remaining requests**.
- **Cost:** EventBridge effectively free. **Use SES (email), not SNS SMS** —
  SMS costs real money per message.
- **Cut this first** if time is short. It is explicitly subject to time and
  quota constraints.

### Ordering and the Saturday risk

A0 → A1 → A2 → A3 → A5 are the critical path; A4 and A6 can run in parallel
with A2/A3; A7 is optional. **Target A0–A3 before Saturday lunch**, since A2 is
the step most likely to stall (Docker, IAM, packaging). The CloudShell fallback
in §8D stays the escape hatch.

**Teardown after submission:** `py -3.11 scripts\27_teardown_a5.py --apply`
(deletes the Amplify app and subtracts its origin from the gateway's live CORS
list), then `sam delete`. The budget alarm stays as the backstop, and it
alerts rather than prevents.

#### A0 result — the region was decided by the account, not by preference (18 Dec 2026)

`ap-south-1` is blocked by an explicit deny in an organization service control
policy, so Mumbai is **not available on this account**. All eight services the
plan needs were verified reachable in **`ap-southeast-2` (Sydney)** by
read-only call, and that is now the application region. The Agent Toolkit
control plane is `us-east-1` and the SCP exempts it; that is the toolkit's own
service, not where RailDrishti runs. Every region reference above has been
corrected.

Two budgets were created, both excluding credits, both reading $0.00:
`GateTime-ZeroSpend-NetCharges` ($0.01) and the gross budget (then $50).
Thresholds are `ABSOLUTE_VALUE` dollars, not percentages of the limit — a
percentage threshold would read as 2% rather than $1 and is easy to
misconfigure. **Neither budget caps anything.** Budgets alert; they do not
prevent a charge. There is deliberately no $1 deny action, which would break a
working demo.

**No IAM user exists.** Sign-in is the account's managed
`AccountFullAccessRole` with no access keys on disk, which satisfies "never use
root" without a long-lived admin key. Note the role path is `/managed/`, so its
ARN is `…:role/managed/AccountFullAccessRole` — a trust policy naming it
without the path is rejected as a malformed principal.

#### A1 result — the artefacts are in S3, and the reproduction is exact (18 Dec 2026)

`scripts/17_checkpoint_A1.py`, **49/49 checks** (45 without the teardown probe).
Run it with `--s3 --teardown-probe`; it is idempotent.

**The export carries the delays themselves, not a quantile grid.** That is the
one decision in this checkpoint that mattered.
`Distribution.exceedance` counts past runs above an **arbitrary** user
deadline, so a 5- or 50-point grid would force interpolation and the
reproduced `p_miss` would land *near* the engine's rather than on it. The 59
(train, destination) pairs hold 4,244 delays between them — **17.7 KB** — so
keeping them whole costs nothing. Over 750 (pair, deadline) combinations the
maximum difference is **0, not 0.001**: A1's tolerance is never spent.

| artefact | rows | bytes | contents |
| --- | --- | --- | --- |
| `dist/distributions.parquet` | 59 | 18,131 | Tier 1: per-pair delays, quantiles, cancel rate |
| `dist/remaining_distributions.parquet` | 98 | 61,495 | Tier 2: all three back-off levels |

Both are far under the 5 MB ceiling, so the "aggregate harder" fail condition
never came up.

**Neither loader reimplements a frozen engine.** Tier 1's precomputed store
hands back the same `Distribution` objects, so exceedance, quantiles and
Jeffreys smoothing are the originals. Tier 2's `from_precomputed` rebuilds the
three lookup structures and lets the frozen `estimate` run over them, so the
train → station+bucket → global chain behaves identically **by construction**
rather than by a second implementation happening to agree. Verified anyway: all
three levels exercised, identical levels, `n`, exceedances and full `reassess`
verdicts, max difference 0.

**A cold start needs only the two compact artefacts.** Proved in a subprocess
against a directory that deliberately does not contain
`corridor_stops.parquet`: both engines load in **73 ms**, serve the same Tier 1
`p_miss` (0.1296 for 12229→NDLS at 60 min of slack) and the same Tier 2
reassessment, and nothing on the request path is a DataFrame. A Lambda reads
**77.8 KB** of the 8.5 MB in the bucket; the two dataset files are archived for
reproducibility, not read at request time.

**The bucket.** `gatetime-artefacts-801356803040`, `ap-southeast-2`: Block
Public Access on all four settings, **no bucket policy at all**, AES256 default
encryption with bucket keys, a lifecycle rule aborting incomplete multipart
uploads after 7 days, tagged `Project=GateTime` and `Checkpoint=A1`. All four
objects download **byte-identical to disk** by SHA-256, and the copy fetched
from S3 — not the local one — reproduces `p_miss` exactly.

**Teardown was tested, not assumed.** The documented cleanup sequence was run
against a disposable `…-teardown-probe` bucket: objects deleted, then bucket
deleted, then confirmed absent from `list_buckets`. The real bucket was left
alone, because A2 needs it. This is the only way to know the commands in
`aws/CLEANUP.md` work without destroying the deployment to find out.

**Guardrails tightened at the same time, on the owner's instruction:**

| | before | after |
| --- | --- | --- |
| gross budget | $50, alerts 1/5/10/25/50 | **$20**, alerts **1/5/10/15/20** actual, 10/20 forecast |
| net-charge budget | $0.01 | unchanged |
| account-level S3 public access | not configured | **blocked, all four settings** |
| deployment identity | sign-in role (broad) | **`GateTimeDeployRole`**, scoped |

`GateTimeDeployRole` is assumable only by the account's managed sign-in role and
carries `GateTimeDeployPolicy` (`aws/iam/gatetime-deploy-policy.json`, 4,036
bytes of the 6,144 limit). Its effective permissions were checked by
`iam:SimulatePrincipalPolicy`, not by hoping: every S3 action A1 and its
teardown need is `allowed` on `gatetime-*`; the same actions are
`explicitDeny` outside `ap-southeast-2` and `implicitDeny` on any other
bucket; `ec2:RunInstances`, `rds:CreateDBInstance`, `sns:Publish`,
`budgets:ModifyBudget`, `iam:CreateUser` and `aws-marketplace:Subscribe` are
all `explicitDeny`. **Every AWS call in A1 was made through this role**, so a
missing permission failed at A1 rather than mid-way through A2.

**Cost.** $0.00. Four PUTs against a 2,000-PUT monthly allowance, 8.5 MB
against 5 GB free for 12 months; at full on-demand Standard rates the storage
would be about $0.0002/month. Month-to-date spend is still $0.00 and
`freetier:GetFreeTierUsage` reports no metered usage.

**Limitations carried into A2, none of them blocking:**

1. **`api/engine.py` still builds both engines from the 350k-row history.** The
   loaders exist and are proven; wiring them in is A2's first task.
2. **`engine.candidates()` still needs the runs frame** for the timetable. That
   is a *lookup table*, not a distribution, and A1 did not export one — A2 must
   either export a compact timetable or keep reading it from S3 at cold start.
3. **The gross budget is still named `GateTime-Gross50-ExcludingCredits`.** Its
   limit is $20. Budgets cannot be renamed in place, and deleting a live cost
   guardrail to fix a name is a worse trade than a stale name.
4. **`GateTimeDeployPolicy` grants `apigateway:*` and `amplify:*`.** Broad for a
   least-privilege policy; narrow them at A3 and A5 when the concrete actions
   are known.
5. **`botocore[crt]` is now required locally** to resolve the `aws login`
   session; without it boto3 raises `MissingDependencyException`.

#### A2 ✅ result — the package builds, and the stack is identical on Linux (18 Dec 2026)

`scripts/18_checkpoint_A2.py`, **33/33 checks**, plus the whole regression suite
re-run under **Python 3.12 on Linux** (`scripts/a2_linux_suite.sh`): `00`,
`11`–`18`, all green. **The function is NOT deployed** — this is the package and
the parity evidence, awaiting approval.

**Two load paths, one set of answers.** `api/engine.py` serves either from the
five compact artefacts (what Lambda uses) or by rebuilding from
`corridor_stops.parquet` (what builds them). All twelve handler responses are
**byte-identical across the two paths with nothing normalised away** — the clock
is frozen in the capture harness rather than in the application, so the
comparison includes every timestamp. Engine load drops from 510 ms to 130 ms.

**A1 exported the distributions but not the timetable**, so `candidates()` still
needed the 350k-row history and the cold start it bought was theoretical.
`dist/timetable.parquet` (4 KB) and `dist/replay.parquet` (20 KB) close that;
they are lookup tables, not distributions, built by the same
`sort_values().groupby().last()` the request path used before they existed.

**Why pip claimed `pydantic-core` had only version 0.0.1.** Not an index
problem, and not a missing wheel: `pip --platform` is an **exact allowlist, not
a minimum**. Passing only `manylinux_2_28_x86_64` filtered out every real wheel
and left the universal `pydantic_core-0.0.1-py3-none-any.whl` as the sole
candidate, so *every* pin reported "from versions: 0.0.1". The official
`pydantic_core-2.50.5-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl`
was there the whole time; downloaded and verified, SHA-256
`470bbc24…51bdb6d`, matching the index. **pandas 3.1.2 publishes
`manylinux_2_28` only and pydantic-core publishes `manylinux_2_17`, so the build
needs BOTH tags passed together.** That one mistaken conclusion cost a
checkpoint; the lesson is that `--platform` never implies compatibility with an
older tag.

**Runtime: `python3.12`, x86_64.** Not the `python3.11` this plan originally
named. 3.11's Lambda runtime is Amazon Linux 2 at glibc 2.26, which cannot load
`manylinux_2_28` wheels; 3.12 is Amazon Linux 2023 at glibc 2.34, which loads
both tags. The alternative — the managed AWS SDK for pandas layer — would pin
production to pandas 2.x while every validated number in T1–T3 came from pandas
3.1.2, and running production on a different major of the library the engines
were validated against is the worse trade.

| package | |
| --- | --- |
| unzipped | **197.2 MB** (ceiling 250 MB) |
| zipped | **61.5 MB** — over the 50 MB direct-upload limit, so it deploys **from S3** |
| files | 2,266; 89 Linux `.so`, zero Windows `.pyd` |
| trimmed | `__pycache__`, `pandas/tests`, `pyarrow/tests`, `pyarrow/include`, Cython sources, `libarrow_flight` (30 MB), `libarrow_s3` (16 MB) — 345 MB down to 197 MB |
| restored | `libarrow_substrait` (6 MB): `pyarrow.lib` links it, so removing it broke the import. Found by importing in Linux, not by reading documentation |

**Prediction parity is exact across platforms.** The same handler probe, run on
Windows/py3.11.9 and on Linux/py3.12.3 **loading the built package**, returns
**all twelve responses byte-identical**. Stronger still: every one of the six
artefacts rebuilt from scratch under Linux/py3.12 is **byte-identical by SHA-256**
to the Windows/py3.11 build, the two A1 artefacts whose bytes are already
verified against S3 included. Warm latency on Linux: **64 ms median, 69 ms max**
against a 400 ms budget; engine load 497 ms against a 3 s cold-start budget.

**`sam local invoke` was not run.** SAM CLI is not installed and the Docker
daemon is stopped. The real Mangum handler was invoked in-process on an API
Gateway **HTTP API v2** event instead, in both environments. That exercises the
same entry point; it is not a container run and is not claimed to be.

##### The deadline that moved itself

A **"+" in a query string is a space**, so an unencoded offset arrives mangled:
`deadline=2026-12-20T09:00:00+05:30` becomes `"2026-12-20T09:00:00 05:30"`,
which pandas parses happily as **05:30** — four and a half hours earlier than
the traveller typed, with every probability downstream answering a question
nobody asked. Found by building the gateway event by hand.

`api.main._parse_dt` now refuses the mangled form with a 422 naming the fix,
for `deadline` and `observed_at` alike. The guard is narrow: `"2026-12-20
09:00"` is still legitimate, because the giveaway is a time *already present*
before the trailing `HH:MM` token. Asserted on both load paths, in both
environments, and driven through the real unencoded-`+` gateway path rather
than simulated.

**The guard immediately found that the T3 checkpoint had the bug.** Its
module-level `DEADLINE` went into the `/search` URLs with a raw `+` — the Tier 2
cases further down already encoded theirs — so **every `/search` case in T3 ran
against 05:30, not 09:00**. T3's conclusions do not move: on that date and
corridor every candidate train misses a 09:00 deadline too (11 impossible, 1
insufficient under both), which is precisely why the wrong value went unnoticed.
The script now reports **67 passing checks** against the 64 recorded at T3; the
three-check difference was not traced, and no T3 figure changed.

**A5 requirement, recorded here so it is not rediscovered in a browser:** the
frontend MUST percent-encode datetime query parameters (`%2B`, not `+`), or send
them as `Z`. The API now rejects the mangled form instead of silently answering
a different question, so the failure is visible — but it is still a failure.

**Deferred deliberately:** `cache.hits` is a cumulative process counter, so two
identical requests to the same warm container do not return identical envelopes.
Contract v2 is frozen; the checkpoint excludes the cache block and asserts that
`fetches`, `keys` and `misses` agree. **Fix it at A4**, where the cache becomes
DynamoDB.

#### A2 deployed (18 Dec 2026)

`scripts/19_deploy_a2.py`, then `scripts/18_checkpoint_A2.py --deployed`:
**45 checks, all passing, with one stated limitation.** The whole Windows suite
(`00`, `11`–`17 --s3`, `18 --deployed`) is green; the Linux suite is green under
python3.12.

| deployed | |
| --- | --- |
| function | `gatetime-api`, `python3.12`, x86_64, handler `api.main.handler` |
| arn | `arn:aws:lambda:ap-southeast-2:801356803040:function:gatetime-api` |
| memory | **1769 MB** |
| timeout | 15 s |
| VPC | **none** |
| log retention | **7 days**, set on a log group created *before* the first invocation |
| code | 64,443,288 B from `s3://gatetime-artefacts-801356803040/deploy/gatetime-api.zip` |
| execution role | `GateTimeLambdaExecutionRole` — `s3:GetObject` on `dist/*` and `data/weather_hourly.parquet`, and its own log stream. Nothing else: no `ListBucket`, no write anywhere |
| cost | **$0.00** month to date, gross and net |

**1769 MB, not the 1024 MB first proposed.** Lambda scales CPU with memory, and
at 1769 MB a warm request takes 45 ms against 80 ms at 1024 MB — so the GB-s
per request, which is what is actually billed, comes out the same while the
latency falls by 1.7×. Peak usage is 339 MB, so the headroom is real rather
than nominal.

**Warm latency is 45 ms median (34 min, 71 max)**, measured from Lambda's own
`REPORT` line. An earlier run of this check timed the round trip from this
machine instead and reported 911 ms — that was ~900 ms of network between India
and Sydney, against a budget that was always about the function's own work. The
measurement was wrong, not the function.

**`/replay` comes back byte-identical to the local run with nothing normalised**
— that envelope contains no clock at all, so nothing had to be excluded. For
`/search` the `trains` array — the prediction itself — is byte-identical, along
with the contract version, cutoff date and data version; the remaining
differences are confined to the declared `CLOCK_DERIVED` list, because the
deployed function runs at a real `now` and the local capture at a frozen one.
`/health` reports `load_mode: precomputed`, so the deployed function is
demonstrably serving from the compact artefacts: **77.8 KB read out of the
70.0 MB in the bucket**. The unencoded-`+` deadline is refused in production
too, with a 422.

##### Two guardrails that could not be applied as written

**Reserved concurrency is impossible on this account.** `GetAccountSettings`
reports `ConcurrentExecutions: 10` — the whole account, not the usual 1000 —
and AWS refuses any reservation that would leave fewer than 10 unreserved, so
every value fails. The attempt is made by the deploy script anyway and its
refusal recorded, rather than assumed:
`InvalidParameterValueException: Specified ReservedConcurrentExecutions for
function decreases account's UnreservedConcurrentExecution below its minimum
value of [10]`. **The account-wide ceiling of 10 is itself the hard cap the
guardrail exists to provide**, and nothing can exceed it. Revisit if the
account's concurrency limit is ever raised.

**The 3 s cold-start budget is NOT met: 4.4 s, of which 3.0 s is runtime init.**
Measured across 1024 / 1769 / 2560 MB the init was 3067 / 3665 / 3546 ms, so CPU
is not the constraint — importing pandas and pyarrow out of a 197 MB package is.
**pandas 3.x requires pyarrow**, so the package cannot be slimmed below it, and
the engines were validated on pandas 3.1.2. SnapStart would fix this and is a
billable cache, so it stays the owner's decision. The checkpoint prints this as
a `[LIMIT]` line rather than a `[FAIL]`: the suite's green has to keep meaning
"every assertion held", and a target we have decided to accept is not a broken
assertion. It is not rounded up to a pass anywhere.

##### Two permission gaps, found before deploying rather than during

`iam:SimulatePrincipalPolicy` against `GateTimeDeployRole` caught
`lambda:GetFunctionConfiguration`, `lambda:GetFunctionConcurrency` and
`lambda:GetPolicy` as missing — exactly the calls that verify no VPC is
attached and no resource policy was added. Policy **v2** added them. The
deployment itself then found one the simulator could not: tagging a log group
at creation needs `logs:TagResource` in its own right, which no amount of
`CreateLogGroup` permission implies. Policy **v3** added that and
`logs:ListTagsForResource`.

Earlier `implicitDeny` results for `lambda:ListFunctions` and
`logs:DescribeLogGroups` were artefacts of pinning a resource ARN to an action
that takes none; both are allowed. `iam:PassRole` is allowed for
`GateTimeLambdaExecutionRole` with `iam:PassedToService=lambda.amazonaws.com`
and denied for every other role, including the account's own sign-in role.

**Still open, carried to A3:** no HTTP endpoint exists yet, so the function is
reachable only through `lambda:Invoke`. The cache counter stays deferred to A4,
and frontend percent-encoding to A5.

---

## 10. What makes this win, in one paragraph

Judging is Idea & impact · Built on AWS · Design & usability · Execution ·
Demo video, with "working beats polished" stated outright. Your edge is not the
model — a LightGBM on this data will beat persistence by a few percent, as
everyone's does. Your edge is the **question nobody else asks**: not "how late
will this train be" but **"will I make my 8:30 gate, and what should I do if the
answer is no."** The arrive-by framing, the honest "not enough data" verdict, the
range instead of a number, and a fog-replay of a real December night are what a
judge remembers. Build those four things properly and leave everything else on
the stretch list.

---

## Sources

Rail data: [pjay-in/indian-railways-delays](https://huggingface.co/datasets/pjay-in/indian-railways-delays) ·
[datameet/railways](https://github.com/datameet/railways) (CC0)

RailRadar: [docs index](https://railradar.in/docs) ·
[trains between stations](https://railradar.in/docs/trains-between-stations) ·
[live status](https://railradar.in/docs/live-train-status) ·
[delay report](https://railradar.in/docs/train-delay-report) ·
[exceptions](https://railradar.in/docs/train-exceptions) ·
[station live board](https://railradar.in/docs/station-live-board) ·
[journey plan](https://railradar.in/docs/journey-plan) ·
[station search](https://railradar.in/docs/search-stations) ·
[rate limits](https://railradar.in/docs/rate-limits) ·
[authentication](https://railradar.in/docs/authentication) ·
[pricing](https://railradar.in/pricing)

Weather: [historical forecast API](https://open-meteo.com/en/docs/historical-forecast-api) ·
[historical weather API](https://open-meteo.com/en/docs/historical-weather-api) ·
[forecast API](https://open-meteo.com/en/docs) ·
[pricing](https://open-meteo.com/en/pricing)

Hackathon: [Winter Hacks](https://www.wemakedevs.org/aws/winter) ·
[rules](https://www.wemakedevs.org/aws/winter/rules) ·
[announcement](https://www.wemakedevs.org/blogs/announcing-winter-hacks)

Projects reviewed: [R-Gaurav/train-delay-estimation](https://github.com/R-Gaurav/train-delay-estimation) ·
[Kapoor9/Kalyon](https://github.com/Kapoor9/Kalyon) ·
[Pranav3536/RailSense](https://github.com/Pranav3536/RailSense) ·
[Mandeep2807/RailPulse-AI](https://github.com/Mandeep2807/RailPulse-AI) ·
[ritika913/IndianRailways-DelayPrediction](https://github.com/ritika913/IndianRailways-DelayPrediction) ·
[shraddhavayachal/irctc-train-delay-prediction](https://github.com/shraddhavayachal/irctc-train-delay-prediction) ·
[CODERGURU26/Indian-Railways-Delay-Intelligence-System](https://github.com/CODERGURU26/Indian-Railways-Delay-Intelligence-System) ·
[vstflugel/indian-railway-dataset](https://github.com/vstflugel/indian-railway-dataset)
