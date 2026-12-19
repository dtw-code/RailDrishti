# U4 — pre-deployment report

**Prepared 18 December 2026. Nothing in AWS has been created or modified.**
Every figure below comes from a read-only call made today, or from a local
measurement, and each says which.

> **Amended 19 December 2026.** Checkpoint **U5** — multi-train journey
> feasibility, `UPGRADE.md` §14–§15 — is **green** (57 checks, full regression
> suite green, no AWS resource touched). It adds two routes, `/feasibility` and
> `/legs`, so this deployment now declares **7 API Gateway routes, not 5**.
>
> That route count is the only figure in this report that changes. API Gateway
> routes are non-billable to create, so the deployment cost stays **$0.00**;
> no new resource type appears; no new artefact needs uploading, because U5
> introduced none; and every other figure below — credits, budgets, IAM, the
> OIDC role, the cleanup procedure — is unaffected. U5's measured warm times
> (0.87 s for two legs, 1.52 s for four) are inside the function's 15 s
> timeout, so **the timeout question of `UPGRADE.md` §8 still resolves to "no
> change"** — subject to §8's cold-container re-measurement, which now covers
> seven routes.
>
> **Nothing in AWS has been created or modified, and nothing will be until you
> approve this amended report.**

---

## 0. What you are approving, in one page

| | |
| --- | --- |
| **New AWS resources** | 1 OIDC identity provider, 1 IAM role, 1 IAM policy, **7** API Gateway routes (5 from U3, 2 from U5) |
| **Modified AWS resources** | Lambda code + reserved concurrency, Amplify frontend deployment |
| **Unchanged** | the bucket's config, DynamoDB, budgets, the Lambda execution role, both prediction engines |
| **Deployment cost** | **$0.00** — every resource is non-billable to create |
| **Running cost** | **≈ $0.03/month**, dominated by S3 PUTs at half a cent |
| **GitHub Actions** | ≈ 150 of 2,000 free minutes a month (7.5%) |
| **Permanent AWS keys created** | **none** — OIDC temporary credentials only |

**Three findings from today's inventory that change the plan**, each explained
in full below:

1. **The HTTP API declares its routes explicitly** — it is not a proxy. The
   new routes are invisible until an API Gateway route exists for each one
   (seven, after U5). I had assumed a `$default`; it is not there.
2. **A warm Lambda container would never see a refresh.** `ensure_local()`
   downloads only files that are *missing* from `/tmp`, so a container warm
   since yesterday serves yesterday's artefacts indefinitely. Your requirement
   is explicit about this, and it needs a code change, not a config change.
3. **The cache key carries no artefact version**, so a refreshed weather
   artefact would be masked by cached context for up to an hour.

---

## 1. Authentication, account and guardrail status

Read today, read-only.

| | |
| --- | --- |
| Caller | `arn:aws:sts::801356803040:assumed-role/AccountFullAccessRole/…` |
| Account | **801356803040**, region **ap-southeast-2** |
| Root credentials used | **no** — and none exist in this session |
| IAM users in the account | **0** (so no long-lived access keys to leak) |
| Existing OIDC providers | **none** — the GitHub provider must be created |
| Organization SCP | present (`o-t89fqyinst`), and it does deny things — see §2.3 |

### Budgets, as they actually are

| budget | limit | actual spend |
| --- | --- | --- |
| `GateTime-ZeroSpend-NetCharges` | $0.01 | **$0.00** |
| `GateTime-Gross50-ExcludingCredits` | **$20.00** | **$0.00** |

**A correction to the record.** The second budget is *named* `Gross50` but its
live limit is **$20**, not $50. The name and the thing have drifted. I have not
changed it — budget modification is denied to the deploy role by design, and
this is yours to decide. Nothing in U4 approaches either figure.

**The standing rule, restated because it matters here:** a budget is monitoring
and alerting. Neither of these prevents a charge. The protection that actually
constrains U4 is the deny statements in the live IAM policies, which I read
today rather than trusting the copies in this repository.

### Credits

I could not read a credit balance: `freetier:GetFreeTierUsage` and the billing
console APIs are outside what this session's role may call, and the earlier
observation ($140 → $160) came from the console. **Treat the credit balance as
unverified in this report.** U4's running cost is ≈$0.03/month, so the balance
does not gate the decision, but I am not going to assert a number I did not
read.

---

## 2. IAM — what exists, what changes

### 2.1 The live policies, read today

`GateTimeDeployPolicy` is at **version v9** (5 versions retained; v4–v9),
`GateTimeAmplifyHostingPolicy` at **v4**. I read both default versions from
IAM, statement by statement, rather than from `aws/iam/*.json` in this
repository — the standing rule, because the two have drifted before.

`GateTimeLambdaExecutionRole` carries two inline policies:

* `GateTimeLambdaArtefactRead` — `s3:GetObject` on
  `…/dist/*` **and** `…/data/weather_hourly.parquet`, plus its own log stream.
* `GateTimeLambdaCacheAccess` — `GetItem`/`PutItem` on `gatetime-cache` only.

**This role needs no change in U4.** The new artefacts go under `dist/`, and
`dist/*` already covers `dist/recent/2026-12-17.parquet`. Choosing that prefix
instead of a new top-level one is the whole reason no execution-role edit is
needed, and it is deliberate.

### 2.2 What the deploy role can and cannot do — simulated, with a correction

My first simulation reported `s3:PutObject` and `lambda:UpdateFunctionCode` as
**explicitDeny** for `GateTimeDeployRole`. That was wrong, and worth recording
because it would have been an alarming thing to put in front of you. The live
policy's last statement, `DenyOutsideSydney`, denies everything when
`aws:RequestedRegion` is not `ap-southeast-2` — and a simulation with no
context key supplied has no region, so the deny fires on every action.

Re-simulated with `aws:RequestedRegion = ap-southeast-2` and real resource
ARNs:

| action | `GateTimeDeployRole` | `AccountFullAccessRole` |
| --- | --- | --- |
| `lambda:UpdateFunctionCode` | allowed | allowed |
| `lambda:PutFunctionConcurrency` | allowed | allowed |
| `s3:PutObject` on `…/dist/*` | allowed | allowed |
| `s3:PutBucketVersioning` | **implicitDeny** | allowed |
| `iam:CreateRole` | **explicitDeny** | allowed |
| `iam:PutRolePolicy` | **explicitDeny** | allowed |
| `iam:CreateOpenIDConnectProvider` | implicitDeny | allowed |

The IAM denials on the deploy role are `DenyIamPrivilegeEscalation`, and they
are correct: a role that can deploy code must not be able to grant itself more.

**Consequence for the deployment sequence:** the OIDC provider and the refresh
role must be created by the account sign-in role, in a step of their own, and
*not* by the deploy role. Two principals, two steps, by design.

### 2.3 The organization SCP

The SCP explicitly denies at least `iam:ListAccountAliases` for this account.
It did **not** deny any action U4 needs in simulation. I cannot enumerate the
SCP (reading it requires the management account), so **the first IAM step of
U4 should be treated as the one that might fail**, and it is sequenced first
for exactly that reason — before anything else has changed.

### 2.4 The new role

`aws/iam/gatetime-refresh-trust.json` and `aws/iam/gatetime-refresh-policy.json`
are written and ready for your review. The shape of them:

**Trust.** Federated to `token.actions.githubusercontent.com`, action
`sts:AssumeRoleWithWebIdentity`, with `StringEquals` on both:

```
token.actions.githubusercontent.com:aud = sts.amazonaws.com
token.actions.githubusercontent.com:sub = repo:dtw-code/gatetime:ref:refs/heads/main
```

`StringEquals`, not `StringLike`. A `sub` of `repo:dtw-code/gatetime:*` would
accept a token minted by a workflow on *any* branch, including one a pull
request creates — which is how this pattern is usually got wrong. The `aud`
check is there so a token minted for a different audience is refused even when
its `sub` matches.

**Permissions.** `s3:PutObject`/`GetObject` on three prefixes of one bucket
(`staging/*`, `dist/*`, `previous/*`), `s3:DeleteObject` on `staging/*` and
`previous/*` **only** — the refresh role cannot delete anything the function
serves — `s3:ListBucket` scoped by prefix, and `sts:GetCallerIdentity`. Then
three deny statements: everything that is not those S3 actions, anything
outside that one bucket, and anything outside ap-southeast-2.

A compromised workflow with this role can write a bad artefact. It cannot
deploy code, change a policy, read the cache table, touch Amplify, or raise a
bill. Writing a bad artefact is the risk the validation step in §4 exists to
contain.

---

## 3. The refresh workflow

`.github/workflows/refresh.yml` is written and ready for review.

### 3.1 Schedule, from the measured publication time

I read the Hugging Face dataset's commit history rather than guessing. Twelve
consecutive daily commits:

```
2026-12-17T19:00:03Z   Add 2026-12-17
2026-12-16T19:00:04Z   Add 2026-12-16
2026-12-15T19:00:04Z   Add 2026-12-15
…  twelve of twelve within 12 seconds of 19:00:00 UTC
```

Day *D*'s file is published at **19:00 UTC on day D**. The workflow runs at
**`30 19 * * *`** — 19:30 UTC, a thirty-minute margin, 01:00 IST. A tighter
schedule would race the publisher; a looser one delays the data for no gain.

`workflow_dispatch` is retained, with `dry_run` and `force_grid` inputs.

### 3.2 Overlap and retries

* `concurrency: {group: gatetime-refresh, cancel-in-progress: false}` — one
  refresh at a time. Two overlapping runs would both write `staging/` and could
  promote a half-built set. Not cancelling in progress is deliberate: a run
  already promoting should finish or fail cleanly, not be killed mid-copy.
* **No retry of any kind is configured**, and scheduled workflows do not retry
  themselves. A failed refresh leaves `dist/` untouched and waits for tomorrow,
  which is the correct behaviour for data that is a day old either way.
* `timeout-minutes: 20` bounds a hung run, so a stuck job cannot quietly
  consume the month's Actions minutes.
* `permissions: {contents: read, id-token: write}` — the job can mint an OIDC
  token and read its own code. Nothing else.

### 3.3 Validate before active, and keep the last good set

The sequence inside the job, and the reason for each step:

1. `scripts/33_refresh_index.py` — already written and green. Fetches only
   missing days, prunes beyond the window, rebuilds the grid only when its
   forecast runs short, and runs 7 assertions.
2. `scripts/34_validate_artefacts.py --strict` — **to be written.** Loads every
   candidate artefact and asserts shape, freshness, row counts and that the
   reference journey still reproduces. **Runs before anything reaches `dist/`.**
3. `scripts/35_publish_artefacts.py --stage` — uploads to `staging/<run-id>/`.
4. `scripts/35_publish_artefacts.py --promote` — copies the current `dist/` to
   `previous/`, then copies `staging/<run-id>/` to `dist/`, then writes
   `dist/manifest.json` **last**. The manifest is written last so a function
   that sees a new version is guaranteed the objects behind it already exist.
5. `scripts/36_verify_refresh.py` — **to be written.** Calls the live API and
   asserts it is serving the new version.

**Three scripts named in the workflow do not exist yet** (`34`, `35`, `36`),
along with `requirements-refresh.txt`. They are local code, not AWS resources,
and I have held them with the rest pending your approval of this shape. Say the
word and they are the first thing I write.

---

## 4. The two code changes U4 requires

Both are local, both are needed before deployment, and both come from your
requirement that warm environments pick up refreshed data without a code
deployment.

### 4.1 A warm container never sees a refresh — today

`api/artefacts.py:ensure_local()` downloads a key only when the local file is
**missing**:

```python
gaps = missing(d)          # files not present in /tmp
if not gaps:
    return report          # a warm container stops here, forever
```

A container warm since yesterday serves yesterday's artefacts until AWS
recycles it — which can be hours, and is not something to leave to chance.

**The change.** `dist/manifest.json` is a few hundred bytes carrying a
`data_version` and the key list. On each request, if the manifest has not been
checked in the last *N* seconds (default 300), re-read it; if its version
differs from the loaded one, re-download the changed keys and call
`engine.load(force=True)`. One small `GetObject` per container per five
minutes: at the measured traffic that is a handful of requests a day and
immeasurably cheap.

### 4.2 A cached context would mask the new weather

Cache keys are `gt:ctx:<waypoints>:<hour>` and `gt:fog:<station>:<hour>` — the
artefact version is **not** in the key, and the TTL is 3,600 s. So for up to an
hour after a refresh, a warm cache would hand back context computed from the
*previous* weather artefact, even once §4.1 reloaded it.

**The change.** Put the `data_version` in the key:
`gt:ctx:<version>:<waypoints>:<hour>`. A refresh then invalidates naturally,
old items expire by their existing TTL, and nothing has to be deleted. No
schema change, no extra DynamoDB cost, no new permission.

Both changes are testable locally and will be asserted in the U4 checkpoint
before deployment, not after.

---

## 5. Deployment sequence

**Artefacts before code** is not a preference here. `api/engine.py` refuses to
start if `timetable.parquet` lacks `sched_departure`:

```
RuntimeError: timetable.parquet predates the boarding-station anchor …
```

That refusal is deliberate — the alternative is a function that quietly serves
a wrong arrival for every mid-route train. It does mean that deploying code
before artefacts takes the API down until the artefacts land.

| # | step | principal | billable | reversible by |
| --- | --- | --- | --- | --- |
| 1 | Create the GitHub OIDC provider | sign-in role | no | delete provider |
| 2 | Create `GateTimeRefreshRole` + policy | sign-in role | no | delete role |
| 3 | Add the repository variable for the role ARN | GitHub | no | delete variable |
| 4 | **Upload the new artefact set to `dist/`** (incl. the rebuilt `timetable.parquet`) | deploy role | ~$0.0002 | restore from `previous/` |
| 5 | Deploy the Lambda code (v3 routes + §4 changes) | deploy role | no | re-upload previous zip |
| 6 | **Set reserved concurrency on the Lambda** | deploy role | no | remove the reservation |
| 7 | Create the seven API Gateway routes | deploy role | no | delete the routes |
| 8 | Deploy the frontend (2 new files) | deploy role | no | redeploy previous bundle |
| 9 | Run the first refresh by `workflow_dispatch`, dry run first | GitHub | no | — |
| 10 | Enable the schedule | GitHub | no | disable the workflow |

Step 1 is first because it is the step the organization SCP might refuse
(§2.3), and failing there costs nothing and changes nothing.

**Step 6 closes a standing-rule gap that exists today.** The live function has
`ReservedConcurrentExecutions: null` — no reservation — against a CLAUDE.md
rule that says Lambda always gets one. The account ceiling is 10 concurrent
executions and all 10 are unreserved, so today a runaway caller could consume
the whole account's concurrency. I propose **reserved concurrency = 5**: it
caps this function's blast radius and still exceeds the API Gateway throttle
(5 rate / 5 burst), so it cannot itself become the bottleneck.

### 5.1 The seven routes to create

| route key | feature | from |
| --- | --- | --- |
| `GET /recommend` | recent-performance recommendations | U3 |
| `GET /trains/{train_number}/performance` | the retrospective report | U3 |
| `GET /forecast` | route forecast at expected passage times | U3 |
| `GET /stations` | nationwide station search | U3 |
| `GET /coverage` | stated limits | U3 |
| `GET /feasibility` | connecting-journey feasibility | **U5** |
| `GET /legs` | candidate trains for one leg | **U5** |

All seven target the existing `AWS_PROXY` integration (15,000 ms, payload 2.0).
No new integration, no new stage, no change to CORS — which lives on the API
(`AllowOrigins`: the Amplify origin plus two localhost ports), not in the
application. That last point matters: the Lambda's own
`GATETIME_ALLOWED_ORIGINS` is empty and CORS still works, because API Gateway
answers it. Redeploying the function cannot break CORS.

---

## 6. Rollback

Every step above has a named inverse. The coordinated procedure, in the order
you would actually want it:

| failure | action | time |
| --- | --- | --- |
| A refresh promotes a bad artefact set | `35_publish_artefacts.py --rollback` — copies `previous/` back over `dist/` and writes the previous manifest. Warm containers pick it up within the manifest check interval (≤5 min) with no deployment. | < 1 min |
| New code is broken | re-upload the previous `deploy/gatetime-api.zip` (kept in the bucket) and `lambda:UpdateFunctionCode` | < 2 min |
| A new route misbehaves | delete that one API Gateway route; the other four and all of v2 are unaffected | < 1 min |
| Artefacts are wrong *and* code is new | roll back **code first**, then artefacts — the old code reads the old artefacts, and the new `timetable.parquet` is backward-compatible with it (it only gains a column) | < 3 min |
| The frontend is broken | redeploy the previous Amplify bundle | < 3 min |
| Everything | `aws/CLEANUP.md` and `aws/EMERGENCY.md`, already written and kept current | — |

`timetable.pre-u2b.parquet` is retained locally as the verified pre-correction
artefact, and I will upload it to `previous/` as part of step 4 so a rollback
does not depend on a developer machine.

**Why not S3 versioning.** It would be the obvious answer, and I am not
proposing it: `s3:PutBucketVersioning` is not in the deploy role's live policy
(implicitDeny), so it would need an IAM policy change on top of a bucket
config change, and then a lifecycle rule to expire noncurrent versions or
storage grows without bound. The `previous/` prefix gives the same one-command
rollback with no new permission and no new bucket configuration. If you would
rather have versioning, say so and I will add it as its own step.

---

## 7. Costs and quotas

### 7.1 AWS, monthly

Measured artefact sizes, local, today:

| set | size |
| --- | --- |
| `dist/` as served today | 1.65 MB |
| new in U4 (`stations`, `weather_grid`) | 2.12 MB |
| `dist/recent/` (10 days) | 16.97 MB |
| **one published set** | **20.74 MB** |
| with `previous/` retained | 41.49 MB |
| plus the deployment zip (64.4 MB) | **105.9 MB in the bucket** |

| line | basis | monthly |
| --- | --- | --- |
| S3 storage | 0.106 GB × $0.025 | **$0.0026** |
| S3 PUT | ~34/day × 30 = 1,020 × $0.005/1,000 | **$0.0051** |
| S3 GET | cold starts + manifest checks, < 20,000 | **< $0.008** |
| Lambda | 1,769 MB, sub-second, demo traffic | **< $0.01** |
| DynamoDB | on-demand, TTL on, cache is currently empty | **< $0.01** |
| API Gateway | throttled 5/5, demo traffic | **< $0.01** |
| CloudWatch Logs | 7-day retention, 30 KB stored today | **< $0.01** |
| **Total** | | **≈ $0.03/month** |

**Deployment itself costs $0.00** — no resource in §5 is billable to create.

**Cost-overrun scenarios, honestly.** The three ways this could cost more than
pennies: a refresh loop that uploads repeatedly (bounded by `concurrency`, the
20-minute timeout, and no retries); a traffic flood (bounded by the 5/5 API
Gateway throttle and, after step 6, reserved concurrency 5); and log volume
(bounded by 7-day retention). None of these is prevented by a budget — they are
prevented by the limits named, which is the distinction that matters.

### 7.2 GitHub Actions

**The repository is private** — confirmed today, `dtw-code/gatetime`,
visibility `PRIVATE`, default branch `main`. This corrects what I wrote in
UPGRADE.md §13, where I described Actions as "free for public repos". For a
private repository on the Free plan, minutes are metered: **2,000 minutes a
month**.

| | |
| --- | --- |
| Estimated run time | 3–5 min (checkout, pip install, 1 file ≈1.5 MB, validate, upload 20 MB) |
| Daily | ~5 min |
| Monthly | **≈ 150 min, 7.5% of 2,000** |
| Storage for run logs | 14-day retention, a few KB |

Two things to know about scheduled workflows on a private repository: they are
**disabled automatically after 60 days without repository activity**, and
scheduled runs can be delayed at peak times — neither matters for data that is
a day old, but the 60-day rule is worth a note in the runbook.

### 7.3 External APIs

| | per refresh | monthly | limit |
| --- | --- | --- | --- |
| Hugging Face | 1 request (~1.5 MB) | ~30 | none published |
| Open-Meteo | 34, **only on grid-rebuild days** | ~1,020 worst case | 10,000/day, 300,000/month |
| **RailRadar** | **0** | **0** | 500/month, untouched |

Open-Meteo's worst case — rebuilding the grid every single day — is **0.34% of
one day's free allowance**. RailRadar remains entirely unused; there is still
no API key anywhere in the project.

---

## 8. What U4 will measure after deployment

Your list, each with the method I will use. Nothing here is assumed.

| requirement | how it is measured |
| --- | --- |
| Deployed **cold start** | force a new container (update an env var), then one timed `/recommend`; read `Init Duration` from the CloudWatch REPORT line, not a stopwatch |
| **Warm latency** | 20 sequential calls per route, median and max, from the REPORT lines |
| **Memory** | `Max Memory Used` from the same REPORT lines against the 1,769 MB configured — this decides whether memory should come *down* |
| **Prediction parity** | the same `/search` query local and deployed, compared field by field; v2 numbers must match the local run exactly, and the 34 corrected rows must match U2b's recorded table |
| **Warm pickup of a refresh** | publish a new artefact set, then poll the *same warm container* (identified by its log stream) until `data_version` changes, with **no deployment** in between |
| **Cache correctness** | assert a cache key contains the new `data_version` after a refresh, and that the pre-refresh key is not reused |
| **All seven routes end to end** | through the API Gateway URL, not the test client |
| **Frontend end to end** | the deployed Amplify URL in a browser: all three new views, the progression chart, a thin-record train, a forecast, and one connecting journey with a missed transfer in its record |
| **Artefact-before-code ordering** | verified by doing it in that order and checking `/health` between steps |

The local baselines these will be compared against: true cold start **1.52 s**
(1.05 s import + 0.47 s first request), warm routes **4–204 ms**, `/search`
live today **1.80 s** warm.

---

## 9. What I recommend you decide

1. **Approve the shape above**, and I write scripts 34/35/36, the two code
   changes in §4, and the U4 checkpoint — all local, all tested — then come
   back for deployment approval.
2. **Reserved concurrency 5** on the Lambda (§5, step 6). It closes a standing
   -rule gap that exists in the deployed function today.
3. **`previous/` prefix rather than S3 versioning** for rollback (§6) — unless
   you would rather pay the extra IAM and bucket change for versioning.
4. **The `Gross50` budget is actually $20** (§1). Rename it, raise it, or leave
   it — but the name should stop saying something the budget does not.

Nothing in AWS changes until you say so.
