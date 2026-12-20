# RailDrishti

**Will you reach the gate on time?**

A serverless risk engine for Indian Railways that works backwards from the
moment you *must* arrive — an exam gate, an interview, a flight — and tells you
which train will actually get you there, given that train's own record and the
conditions along its route.

| | |
| --- | --- |
| **Live app** | https://main.d2vbo4qpzl7vgt.amplifyapp.com |
| **Live API** | https://kh1qigfraj.execute-api.ap-southeast-2.amazonaws.com |
| **Health check** | [`/health`](https://kh1qigfraj.execute-api.ap-southeast-2.amazonaws.com/health) · [`/coverage`](https://kh1qigfraj.execute-api.ap-southeast-2.amazonaws.com/coverage) |
| **Built for** | AWS Winter Hacks, 17–20 Dec 2026 |
| **Stack** | Lambda · API Gateway HTTP API · S3 · DynamoDB · Amplify Hosting · GitHub OIDC |
| **Region** | `ap-southeast-2` (Sydney) |
| **Licence** | [MIT](LICENSE) |

> Every number in this README was measured by a script in this repository and is
> cited to the file that produced it. Nothing here is an estimate presented as a
> measurement, and where something is an estimate it says so.

---

## 1. The problem

Your entrance exam closes its gate at 8:30 in Delhi. You live in Lucknow. There
are twelve overnight trains, and every app on your phone tells you the same
useless thing: **the scheduled arrival time.**

Schedules are fiction in a North Indian winter. Measured on the Lucknow–Delhi
corridor from the rail history in this repository:

| | measured |
| --- | --- |
| Median arrival delay, Dec 2025 | **92 minutes** — the *middle*, not the worst case |
| Winter night-hours below 200 m visibility, New Delhi | 67 of 432 (**15.5%**) |
| Winter night-hours below 200 m visibility, Kanpur | 100 of 432 (**23.1%**) |
| Minimum visibility seen at Kanpur | **60 m** |

*(`scripts/01_check_fog_variable.py`, nights 03:00–08:00, 1 Dec 2025 – 10 Feb 2026.)*

Being wrong here does not cost an inconvenience. It costs the exam, the
interview, the flight. People cope by travelling a day early and sleeping on a
platform — that is the state of the art.

The real question is not *"when does this train arrive."* It is:

> **"Will I clear my gate, and if not, what do I take instead?"**

Nobody answers that one.

### Why live-tracking apps do not answer it

| | live-status apps | RailDrishti |
| --- | --- | --- |
| Question answered | where is this train *now* | will I clear my gate |
| When it helps | after departure | **at booking, ≥72 h out** — and after |
| Output | a minute count, one train | calibrated probability, whole corridor ranked |

The decision — *which train to book* — happens three days before departure, when
there is no live status to read, because the train has not run yet. Live status
answers a question you only get to ask once it is too late to act on it.

Stated plainly, because a reviewer will find it anyway: for *"where is my train
right now"*, those apps are better, and RailDrishti does not compete. It
**consumes** the same live signal.

---

## 2. The solution

You give RailDrishti a deadline, not a timetable query:

```
from   LKO  (Lucknow)        to   NDLS (New Delhi)
arrive by   2026-12-18 08:30
last mile   40 minutes
```

It ranks every eligible train on that leg by **one number: the probability you
miss your gate**, with the evidence attached.

> **Lucknow Mail — 18%.** It missed a 60-minute buffer on 12 of its last 40 runs.

Then it keeps watching. Once the train is moving it reassesses from where the
train actually is, and it **explains the change rather than replacing the
number**:

> **Was 18%, now 71%** — this train left Kanpur 80 minutes down.

### Four things that are ours and not the user's

1. **Deadline arithmetic.** Other tools publish an arrival time and leave you to
   subtract your last mile and guess the variance.
2. **Comparison, not lookup.** You check trains one at a time. We rank the whole
   leg by the single number that decides the booking.
3. **Advance-tier evidence.** At booking time there is no live delay to show. We
   serve that window from a leak-free per-train exceedance rate. Live apps have
   no memory of a train's record — they only know its present.
4. **Explained transitions.** A number that moves says why it moved.

### The product surface

| view | what it does | endpoints |
| --- | --- | --- |
| **Plan your arrival** | Rank direct trains on a leg against the deadline | `/recommend`, `/legs`, `/stations` |
| **Train report** | One train's recent journeys, decomposed stop by stop | `/trains/{n}/performance`, `/forecast` |
| **Check feasibility** | Would a 2–4 leg connecting journey have held together? | `/feasibility` |

---

## 3. The honest part — and the strongest part

We built the machine-learning model. Then we tested it properly, on a
time-based split, and **it lost at both tiers.**

**Advance tier** (fit < 1 Oct 2026 · calibrate Oct–Nov · test Dec 2026,
`scripts/09_advance_probability.py`), probability of arriving >60 min late:

| estimator | AUC | **Brier** |
| --- | --- | --- |
| E0 constant rate | — | 0.247 |
| **E1 per-train empirical** | 0.793 | **0.181** |
| E2 seasonal corridor | 0.599 | 0.251 |
| M-advance, raw LightGBM | 0.802 | 0.331 |
| M-advance, isotonic-calibrated | 0.799 | 0.187 |

The raw model is wildly over-confident — mean predicted risk 0.78 against an
actual 0.40 — because the fit period contains exactly one fog winter
(Dec 2025–Feb 2026, median 92 min) and the model imports *that* winter's
severity into a far milder one (Dec 2026, median 38 min). Calibration halves
Brier and is mandatory. Even calibrated, it reaches **parity, not superiority**,
with a one-line baseline.

**Live tier** (129 eligible December runs, `scripts/10_tier2_validation.py`):

| estimator | MAE (min) | AUC | Brier |
| --- | --- | --- | --- |
| persistence (delay stays as-is) | 18.44 | 0.875 | **0.044** |
| **empirical remaining delay, per-train** | **17.26** | 0.945 | 0.047 |
| LIVE ML model, calibrated | 33.31 | **0.953** | 0.058 |

The live model wins on *discrimination* and loses on *Brier and calibration* to
both simple baselines, at nearly twice persistence's point error. Once a train
is 80 minutes down at Kanpur the answer is close to deterministic, and
persistence captures that almost perfectly.

### So we shipped the baseline

**RailDrishti is a statistical engine, not an ML product.** LightGBM stays in the
repo as ablation evidence and **does not serve predictions**. Both engines are
frozen as of checkpoint T2.4.

Three consequences we hold to, enforced by checkpoint assertions rather than by
discipline:

- **A warning never changes a number.** Fog and congestion are shown as context
  only. Congestion improved Brier by 0.003–0.008 with non-monotone AUC across
  horizons — noise around a tiny effect — so it earned no numerical adjustment.
  `scripts/30_checkpoint_U2.py` asserts that no weather value can reach a
  probability.
- **Leak-free history is non-negotiable.** A historical record counts as known
  only once the journey has *actually completed* — never filtered on start date.
  This defect was found twice, in both tiers, and now fails a checkpoint.
- **Probabilities are only quoted where they calibrate.** At the 60-minute
  threshold, predicted 0.450 against an actual 0.411 (n=73). Below 30 minutes
  calibration is over-confident, so RailDrishti quotes 60-minute thresholds and
  above, and nothing else.

Honest limits we publish rather than hide — the API serves them at
[`/coverage`](https://kh1qigfraj.execute-api.ap-southeast-2.amazonaws.com/coverage)
so a client never has to infer them:

- The **historical probability engine is validated on the Lucknow–Delhi corridor
  and nowhere else.** Outside it, no probability is offered; the recent-record
  block still works nationwide.
- **Fog figures are model estimates, not measurements** (Open-Meteo visibility).
  The UI says so too.
- Recent evidence is reported as a **count** — `"3 of 4"` — precisely so nobody
  reads four journeys as a 75% probability. Recent and historical evidence are
  shown side by side and **never blended into a composite score**.
- Dec 2026 had ~90× less fog than Dec 2025 (5 low-visibility hours against 450),
  so the fog story is demonstrated by **replay of recorded December 2025 data**,
  stated as a replay, never as a simulation.

---

## 4. How it works

Three engines, each matched to a prediction horizon, with no model in any of
them.

```mermaid
flowchart LR
    U["Deadline<br/>from · to · arrive-by · last mile"] --> R{Horizon}
    R -->|"≥72 h<br/>advance"| T1["<b>Tier 1</b><br/>per-train empirical<br/>exceedance rate<br/><i>gatetime/tier1.py</i>"]
    R -->|"in-journey<br/>live"| T2["<b>Tier 2</b><br/>current delay +<br/>empirical remaining<br/><i>gatetime/tier2.py</i>"]
    R -->|"multi-leg"| CX["<b>Connect</b><br/>whole reconstructed<br/>journeys, counted<br/><i>gatetime/connect.py</i>"]
    T1 --> V["P(miss gate)<br/>+ reason string"]
    T2 --> V
    CX --> V
    CTX["Context layer<br/>fog · congestion<br/><i>gatetime/context.py</i>"] -.->|"display only —<br/>never a number"| V
```

| engine | horizon | method |
| --- | --- | --- |
| **Tier 1** | ≥72 h before departure | Smoothed per-train exceedance rate over that train's own prior completed runs to that destination. Jeffreys smoothing; refuses a verdict below `MIN_RUNS`. |
| **Tier 2** | in-journey | Current delay at the *last station that actually reported*, plus that train's empirical remaining-delay distribution. The cutoff is chosen per route, not hard-coded. |
| **Connect** | 2–4 legs | Walks each reconstructed journey end to end and asks whether *that journey* completed. **Connection rates are never multiplied** — 4-of-5 twice is not 64%; it is 3-of-5 or 4-of-5 and the product is neither. `scripts/34_checkpoint_U5.py` greps for a multiplication. |

Two rules that cost this project real debugging time and are now assertions:

- **Journeys are aligned on absolute timestamps, never on `start_date`.**
  `start_date` is the day a train left *its own* origin; for a train boarded
  mid-route that differs by days, and joining on it pairs the wrong runs.
- **The cutoff station is per route.** Hard-coding Kanpur reached only 47% of
  corridor runs — not a data-quality problem, just routing: only 53% of NDLS
  runs and 24% of DLI runs call there at all.

---

## 5. AWS architecture

The governing decision, from which everything else follows:

> **The public request path makes zero outbound calls.** Every upstream fetch —
> Hugging Face, Open-Meteo, RailRadar — happens in a build job that writes
> artefacts to S3. Lambda reads S3 and DynamoDB and nothing else.

Because the endpoint is public and unauthenticated, and CORS is not
authentication: a fetch on the request path means a stranger with `curl` can
spend the whole 500-request monthly RailRadar quota in under a minute. It is
also what makes local and deployed responses byte-identical — both read the same
frozen artefacts.

### 5.1 Request path

```mermaid
flowchart TB
    subgraph browser["Browser"]
        W["Static SPA<br/>8 files · 190 KB"]
    end

    subgraph aws["AWS · ap-southeast-2"]
        AMP["<b>Amplify Hosting</b><br/>gatetime-web · platform WEB<br/>manual deploy, no build step<br/>auto-build OFF"]
        GW["<b>API Gateway HTTP API</b><br/>kh1qigfraj · $default stage<br/>throttle 5 rps / burst 5<br/>CORS allow-list, never '*'<br/>access logs OFF"]
        L["<b>Lambda</b> gatetime-api<br/>python3.12 · 1769 MB · 15 s<br/>bounded by the account<br/>ceiling of 10<br/>FastAPI + Mangum"]
        S3["<b>S3</b> gatetime-artefacts-ACCOUNT_ID<br/>17 artefacts · 20.8 MB<br/>block public access ON<br/>lifecycle policy"]
        DDB["<b>DynamoDB</b> gatetime-cache<br/>on-demand, capped 10 R / 10 W<br/>TTL on <code>ttl</code>, epoch seconds"]
        CW["<b>CloudWatch Logs</b><br/>7-day retention"]
    end

    W -->|"GET /recommend ..."| GW
    GW --> L
    L -->|"read artefacts<br/>8-worker thread pool"| S3
    L -->|"point lookups<br/>no GSI"| DDB
    L --> CW
    AMP -.->|"serves the SPA"| W

    style AMP fill:#1a3d5c,color:#fff
    style GW fill:#1a3d5c,color:#fff
    style L fill:#5c3d1a,color:#fff
    style S3 fill:#2d5c1a,color:#fff
    style DDB fill:#2d5c1a,color:#fff
    style CW fill:#3d3d3d,color:#fff
```

### 5.2 Build and refresh path — no deployment, by design

A refresh that needed a deployment to take effect would not be a refresh. The
running Lambda notices new data on its own.

```mermaid
flowchart TB
    subgraph gh["GitHub Actions · .github/workflows/refresh.yml"]
        CR["Schedule: 19:30 UTC daily<br/>= 01:00 IST, 30 min after<br/>Hugging Face publishes day D"]
        J1["33_refresh_index.py<br/>fetch only missing days,<br/>prune past retention,<br/>rebuild weather grid only<br/>if forecast falls short"]
        J2["36_validate_artefacts.py --strict<br/><b>before anything is uploaded</b>"]
        J3["37_publish_artefacts.py<br/>changed objects first,<br/><b>manifest.json LAST</b>"]
        J4["38_verify_refresh.py<br/>proves the LIVE API picked it up"]
    end

    subgraph ext["Upstream — build side only"]
        HF["Hugging Face<br/>indian-railways-delays"]
        OM["Open-Meteo<br/>34 req / national grid"]
        DM["datameet/railways<br/>station coordinates"]
        RR["RailRadar<br/>optional, floored at 300 left"]
    end

    OIDC["<b>GitHub OIDC</b> → sts:AssumeRole<br/>GateTimeRefreshRole · 1 h token<br/><b>no access key anywhere</b><br/>pinned to repo + environment"]

    S3B["<b>S3</b> artefact prefixes<br/>+ manifest.json"]
    LAM["<b>Lambda</b> warm container<br/>freshness middleware:<br/>one small GET per container<br/>per 300 s, never raises"]

    CR --> J1
    HF --> J1
    OM --> J1
    DM --> J1
    RR -.->|optional| J1
    J1 --> J2 --> J3
    CR --> OIDC --> J3
    J3 --> S3B
    S3B -->|"version changed →<br/>stage, validate, swap"| LAM
    LAM --> J4

    style OIDC fill:#5c1a3d,color:#fff
    style S3B fill:#2d5c1a,color:#fff
    style LAM fill:#5c3d1a,color:#fff
    style J2 fill:#1a3d5c,color:#fff
```

Measured end to end, not assumed: run `50641961834` fetched collection day
2026-12-19, published version `fdd19d56fc6a9e7f`, and **the live API served it
10 seconds later with no deployment.** Run `50642475616` re-ran it and changed
nothing — 0 to upload, 17 unchanged — which is the idempotence a daily cron
depends on.

Ordering matters and is deliberate: validate *before* upload, so a bad set is
never published and the bucket keeps describing the last good one; upload
objects before the manifest, so no manifest ever names an object that is not
there; delete pruned days only *after* the new manifest is live, so no reader
sees a manifest whose objects are gone. The validator the workflow runs is the
**same** one the serving path runs before activating a staged download, so the
build side and the request side cannot disagree about what a valid dataset is.

### 5.3 What each service is for, and what was refused

| service | role | cost control applied |
| --- | --- | --- |
| **Lambda** `gatetime-api` | The whole API. One function, one log group. | 15 s timeout; 1769 MB. A reserved cap is attempted on every deploy and **refused**: AWS rejects any reservation leaving fewer than 10 unreserved, and this account's total is 10. The bound is that ceiling, and the deploy records the refusal rather than assuming it. |
| **API Gateway HTTP API** | Public edge. Cheaper and simpler than REST API. | Throttle **5 rps / burst 5**; access logging **off** (it bills per request on a public endpoint) |
| **S3** | Frozen artefacts + deployment zip. | Block public access **on**; lifecycle policy; 7-day abort of incomplete multipart |
| **DynamoDB** `gatetime-cache` | Response cache. One partition key, no GSI — every access pattern is a point lookup. | On-demand, **capped at 10 read / 10 write units**; TTL on `ttl` |
| **Amplify Hosting** | Static SPA, 8 files, 190 KB. | Platform `WEB` (never `WEB_COMPUTE`); auto-build **off**; no buildSpec, so **no build minutes can ever be billed** |
| **CloudWatch Logs** | The function's own logs. | **7-day** retention, never "never expire" |
| **GitHub OIDC** | Lets the refresh write artefacts with no stored credential. | 1-hour token, pinned to this repository and the `production` environment |

**Refused, deliberately:** SageMaker (training LightGBM takes minutes on a
laptop; an endpoint or notebook instance bills by the hour), any VPC for Lambda
(a VPC Lambda needing internet requires a **NAT Gateway at ~$32/month**), SNS
**SMS** (per-message, no free tier — SES if anything), EC2, RDS, Bedrock for the
explanation sentence (a template string is better and more auditable here), and
EventBridge Scheduler for the refresh (GitHub Actions already runs on a cron,
and a second function means a second IAM grant and a second log group for no
gain).

### 5.4 Least privilege

```mermaid
flowchart LR
    DEV["Developer session<br/>AccountFullAccessRole<br/><b>no access keys on disk</b>"]
    DR["<b>GateTimeDeployRole</b><br/>assumable by AccountFullAccessRole only"]
    RF["<b>GateTimeRefreshRole</b><br/>assumable by GitHub OIDC only"]
    EX["<b>GateTimeLambdaExecutionRole</b><br/>s3:GetObject on the serving set<br/>+ its own log group"]

    DEV -->|sts:AssumeRole| DR
    GHA["GitHub Actions job"] -->|"OIDC, 1 h"| RF
    DR -->|"deploy code & config"| RES["Lambda · API GW · DDB · S3 · Amplify"]
    RF -->|"PutObject,<br/>artefact prefixes only"| S3P["S3 artefact prefixes"]
    LAMB["Lambda at runtime"] --> EX

    style DR fill:#5c1a3d,color:#fff
    style RF fill:#5c1a3d,color:#fff
    style EX fill:#5c1a3d,color:#fff
```

**A note on the two names.** The product is **RailDrishti** everywhere it is
*seen* — the page, the API title, the docs, the responses. It is still
`GateTime` everywhere it is *matched*: the `Project=GateTime` tag that IAM gates
on, the `GateTimeDeployRole` / `GateTimeRefreshRole` /
`GateTimeLambdaExecutionRole` family, `gatetime-api`, `gatetime-cache`,
`gatetime-web`, `gatetime-artefacts-ACCOUNT_ID`, the `gatetime` CLI profile,
the `GATETIME_*` environment variables and the `gatetime/` Python package. That
split is deliberate: `amplify:UpdateApp` and `iam:CreateRole` are both denied to
the deploy role, so renaming the infrastructure means delete-and-recreate — a
new appId, and therefore a new public URL. The product name and the resource
names are different things, and only one of them is on screen.

`GateTimeDeployPolicy` carries **explicit denies** on EC2, RDS, SageMaker, EKS
and the rest of the expensive estate; on SNS SMS and paid messaging; on
Marketplace and Support purchases; on account and billing changes including
`freetier:*Upgrade*`; on IAM privilege escalation; and on **any region but
`ap-southeast-2`**. The Amplify policy additionally denies `UpdateApp`, which is
the one call that could switch the platform to `WEB_COMPUTE` after the fact.

**Every IAM change in this project is derived from the live policy, never from
the copy in this repository** — the two have drifted, and a retyped policy once
silently dropped permissions and denies (`aws/iam/README-DRIFT.md`). Rebuilt
documents are asserted statement by statement before being applied, and the
previous version is kept as a verified rollback target in `aws/iam/backup/`.

One gap worth naming, because it was real: the Lambda's read grant listed two S3
resources while the serving set had grown to seventeen. A missing artefact
surfaced as a `FileNotFoundError` whose actual cause was `AccessDenied`.
`api/artefacts.py` now records what is granted, and a checkpoint asserts that
every key in the live manifest is readable, that the whole key space the
generator can emit is covered (including a collection day in 2031, so future
manifests need no further grant), that an ungranted artefact is **not** silently
allowed, and that the 7 MB archive-only history stays off the serving grant.

### 5.5 Measured performance, in Lambda

From the function's own `REPORT` lines, not from a client:

| | sequential downloads | **parallel (deployed)** |
| --- | --- | --- |
| Init duration | 3 172 ms | 3 807 ms |
| Request duration | 8 818 ms | **5 956 ms** |
| **Billed cold invocation** | 11 991 ms | **9 763 ms** |
| Headroom against the 15 s timeout | 3.0 s | **5.2 s** |
| Peak memory | 1 022 MB | **1 041 MB** of 1 769 MB (59%) |
| Warm `/feasibility`, 2 legs | 1 665–1 802 ms | **1 259–1 328 ms** |

A cold invocation at 11.99 s of a 15 s timeout went unnoticed until it was live,
because the pre-deployment report estimated peak memory from a developer machine
at 394 MB — the deployed figure was 2.6× that — and did not measure a cold start
at all. The fix was fetching the 17 artefacts through an 8-worker thread pool
instead of sequentially: request work fell 32%, for **no AWS change and no
cost**. The highest memory figure observed is 1 181 MB, during a refresh, when a
container briefly holds the outgoing and incoming grid at once; that is the
figure the 588 MB of headroom must be judged against.

All eleven routes answer 200, in 0.87–2.55 s warm.

### 5.6 Cost to run

The architecture is chosen so that serving this costs cents a month at demo
traffic, and so that no single mistake can make it cost much more.

| component | what drives the bill | cost profile |
| --- | --- | --- |
| Lambda | invocations × GB-seconds | a few cents/month at demo traffic; capped by reserved concurrency |
| API Gateway (HTTP API) | requests | cents/month; burst and rate limits set explicitly |
| S3 | ~21 MB stored, GETs on cold start and on version checks | fractions of a cent/month |
| DynamoDB | on-demand, TTL on every item | effectively zero; the table never grows without bound |
| CloudWatch Logs | ingestion × retention | bounded by 7-day retention, never "never expire" |
| Amplify Hosting | build minutes + egress | **no build minutes at all** — the frontend is static files, deployed as-is |
| GitHub Actions | one ~3-minute job a day | inside the free allowance |

The nationwide upgrade — from one corridor to 9,923 stations — added **well
under a dollar** of marginal monthly cost, because it changed the size of an
artefact rather than the shape of the architecture.

**The expensive things were refused, not economised.** No NAT Gateway (~$32/mo
on its own), no EC2, no RDS, no SMS notifications, no Marketplace products. §5.3
lists what was declined and why.

Two properties worth stating plainly, because they are widely misunderstood and
getting them wrong is how a cloud bill runs away:

1. **A budget is not a spending cap.** AWS Budgets are monitoring and alerting;
   they stop nothing. A budget that is over its limit can still report healthy,
   because reporting is all it does. The guardrails that actually bound cost
   here are the reserved concurrency cap, the API Gateway throttles, the
   DynamoDB TTL and the log retention — each of which bounds a *rate* or a
   *size*, which is what a limit has to do to be one.
2. **Credits are not a free tier.** Credits are applied to a bill *after*
   charges are incurred, cover only credit-eligible services, and expire.

Teardown is never from memory: every resource is declared under `aws/` together
with the command that removes it.

---

## 6. Repository layout

```
gatetime/              the engine — pure functions, no AWS, no framework
  config.py              corridor definition, waypoints, constants
  tier1.py               advance empirical exceedance rate        [FROZEN]
  tier2.py               in-journey reassessment, per-route cutoff [FROZEN]
  connect.py             multi-leg journey feasibility
  reliability.py         recent vs historical evidence, never blended
  recent.py  schedule.py  stations.py  raildata.py
  weather.py  wxgrid.py  routewx.py    fog features (context only)
  context.py  warnings.py  features.py  cachestore.py  perf.py

api/                   the HTTP surface — same ASGI app locally and in Lambda
  main.py                contract v2, frozen: /health /search /reassess /replay
  v3.py                  contract v3: the nationwide routes
  engine.py              engine loading and contract version
  artefacts.py           S3 artefact lifecycle, freshness, read-grant assertions

web/                   static SPA, 8 files, 190 KB, no framework, no build
aws/                   every resource declared as JSON, with its teardown
  apigw/ dynamodb/ amplify/ iam/ budgets/
scripts/               checkpoints 00–39 — each runs its own assertions
.github/workflows/     refresh.yml — the daily artefact refresh
data/  models/  fixtures/   artefact cache (gitignored), ablation model, offline fixtures
```

The architectural decision behind this shape: **one Python package of pure
functions, wrapped in FastAPI.** The same process runs under `uvicorn` on a
laptop and under Lambda via Mangum, with zero code changes. There is no
AWS-specific code in `api/main.py`; nothing in it knows where it is running.
AWS is a deployment target you can prove on video, not a dependency the demo can
die on.

---

## 7. API

Base: `https://kh1qigfraj.execute-api.ap-southeast-2.amazonaws.com`.
`contract_version` ships in **every** response. Contract **v2 is frozen** — the
four v2 routes are byte-identical to their frozen envelopes; the seven
nationwide routes declare 3.0.

| route | contract | purpose |
| --- | --- | --- |
| `GET /health` | 2.0 | Answers without loading engines or touching the network |
| `GET /search` | 2.0 | Corridor search against a deadline |
| `GET /reassess` | 2.0 | Tier 2 in-journey reassessment |
| `GET /replay` | 2.0 | Recorded December 2025 fog night, as a replay |
| `GET /coverage` | 3.0 | **Stated limits**, so a client never has to infer them |
| `GET /recommend` | 3.0 | Eligible direct trains, recent and historical evidence side by side |
| `GET /trains/{train_number}/performance` | 3.0 | One train's recent journeys, stop by stop |
| `GET /forecast` | 3.0 | Conditions along a route at its expected passage times |
| `GET /stations` | 3.0 | Station search over 9,923 codes |
| `GET /legs` | 3.0 | Trains that have actually run this leg recently |
| `GET /feasibility` | 3.0 | Whether a 2–4 leg connecting journey would have held |

```powershell
curl.exe "https://kh1qigfraj.execute-api.ap-southeast-2.amazonaws.com/health"
```

```powershell
curl.exe "https://kh1qigfraj.execute-api.ap-southeast-2.amazonaws.com/recommend?from=LKO&to=NDLS&deadline=2026-12-22T08:30&last_mile_min=40"
```

Currently serving **17 artefacts, 20.81 MB** over a 10-day contiguous index:
1,570,273 stop rows, **75,286 completed journeys** of 81,590 runs (a run still in
progress is excluded, by the leak-free rule), 9,923 station codes.

---

## 8. Running it locally

```powershell
py -3.11 -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

```powershell
.\.venv\Scripts\python.exe scripts\00_setup_check.py
```

That last one verifies the toolchain and — importantly — that the Open-Meteo
host in use actually serves `visibility`. The ERA5 archive API does not, and
reaching for it would have silently removed the fog signal from the entire
project. It is a hard gate for that reason.

Then the API and the frontend:

```powershell
.\.venv\Scripts\python.exe -m uvicorn api.main:app --reload --port 8000
```

```powershell
.\.venv\Scripts\python.exe scripts\devserver.py
```

The page is served at `http://localhost:5173`; point it at the local API with
`?api=http://localhost:8000`. That override only works when the page is itself
served from a local address — a public page that will fetch any URL a link puts
in its query string is a nuisance nobody needs.

**No checkpoint on a developer machine ever touches AWS.** `GATETIME_ALLOW_FETCH`
gates every upstream fetch and `GATETIME_ARTEFACT_S3` gates every bucket read;
both default to off.

### Working on it

Work in checkpoints. Each gets a script under `scripts/`, runs its own
assertions, and is committed only when green. Run the full regression suite
before committing anything that touches `gatetime/` or `api/`:

```powershell
.\.venv\Scripts\python.exe scripts\00_setup_check.py; foreach ($n in 11..16) { Get-ChildItem scripts\${n}_*.py | ForEach-Object { .\.venv\Scripts\python.exe $_.FullName } }
```

Standing constraints, recorded in [CLAUDE.md](CLAUDE.md) and enforced by those
assertions: both prediction engines are frozen; the corridor geography is not
widened without being asked (it forces a weather re-pull); a warning never
changes a number; history is leak-free; and the v2 API contract does not move.

---

## 9. Documentation map

Written as the project went, not reconstructed afterwards. Each records what was
measured, what failed, and why a decision went the way it did.

| file | what it holds |
| --- | --- |
| [REDESIGN.md](REDESIGN.md) | The frontend redesign R1–R2 |
| [DEPLOYMENT.md](DEPLOYMENT.md) | Post-deployment report: what is live, measured in Lambda |
| [CLAUDE.md](CLAUDE.md) | Binding spending, security and engineering constraints for every session |
| [design/stitch/DESIGN.md](design/stitch/DESIGN.md) | The design system the frontend is built from |
| [aws/iam/README-DRIFT.md](aws/iam/README-DRIFT.md) | Why IAM changes are derived from the live policy, never from this repo |

Some working documents — the build plan, the nationwide-upgrade log, the
pre-deployment reports and the operational runbooks — are kept outside this
repository. Where the code cites one of them in a comment, the citation is a
historical marker for the decision, not a file you will find here.

---

## 10. Data and attribution

- **Rail history** — [pjay-in/indian-railways-delays](https://huggingface.co/datasets/pjay-in/indian-railways-delays),
  CC BY 4.0 (repo tag); the `2025-02-08_2026-02-07` config is derived from work
  by `rxydenxd` published under MIT.
- **Weather** — [Open-Meteo](https://open-meteo.com/), CC BY 4.0. Visibility and
  fog features come from the historical-forecast and forecast APIs.
  Free tier: 10,000 calls/day, 300,000/month; the national grid costs 34
  requests per build because coordinates can be comma-separated into one call.
- **Live rail** — [RailRadar API](https://railradar.in/docs), free tier,
  **500 requests/month** — the binding constraint on the whole design. The build
  script refuses to spend below a floor of 300 remaining and logs
  `X-RateLimit-Remaining-Month` on every call. The request path never calls it.
- **Station coordinates** — [datameet/railways](https://github.com/datameet/railways), CC0.

**Fog figures are Open-Meteo model estimates, not measurements.** The UI says so
too.

---

## 11. In one paragraph

Everyone else predicts the train. RailDrishti answers the passenger: it works
backwards from a deadline, ranks a whole leg by the probability you miss it,
explains every number from that train's own record, and tells you plainly where
it does not know. It runs serverless on AWS — Lambda behind a throttled HTTP
API, S3 artefacts, DynamoDB with TTL, Amplify for the frontend, GitHub OIDC for
a daily refresh that reaches a running container with no deployment — for under
a dollar, with a rate cap on every resource that accepts one and the
expensive half of AWS explicitly denied, because a demo that bankrupts you is not a demo. And when
the machine-learning model lost to a one-line baseline at both tiers, we shipped
the baseline and kept the model as the evidence.

---

## Licence

[MIT](LICENSE) © 2026 dtw-code
