# U4 — consolidated deployment-readiness report

**Prepared 19 Dec 2026. Revised the same day after checkpoint U6.** Supersedes
the 18 Dec pre-deployment report and its U5 amendment banner. Covers U1–U6 in
one document, with every AWS figure re-read live today.

> **Revision note.** The first version of this report proposed a scope that
> **could not have produced a working deployment.** A pre-flight simulation of
> the Lambda's artefact directory found that five of the seven routes would
> have returned 500 (Finding A), and that a refresh could never have reached a
> warm container (Finding B). Both are now fixed, tested and documented
> (`UPGRADE.md` §16). §1.5 and §5 below are rewritten; §1.1–§1.4 stand as
> written.

**Nothing in AWS has been modified.** Every AWS call behind this report is a
read. No deployment step has been taken. This document exists to be approved or
rejected before any of it is.

---

## 0. Where this stands

| | |
| --- | --- |
| Checkpoints green | U1, U2, U2b, U3, U5, **U6** — and T1–T3, A1, A2, A4, A5 re-run today |
| Regression suite | **16 scripts, all green**: `00`, `11`–`16`, `17`, `18`, `22`, `24`, `29`, `30`, `32`, `34`, `35` |
| Data | refreshed today to **2026-12-09 … 2026-12-18**, 10 contiguous days, 1,570,273 stop rows |
| To create | **7 API Gateway routes** (5 from U3, 2 from U5), 1 OIDC provider, 1 refresh role |
| To update | Lambda code, **18 objects** in S3 (17 artefacts + the manifest), 1 Amplify deployment |
| New resource *types* | none |
| Deployment cost | **$0.00** |
| Monthly cost at demo scale | **$0.00**, inside free tier on every service |
| Lambda timeout | **no change needed** — 15 s stands |
| Peak memory measured | **393.6 MB of 1769 MB (22.2%)** |
| Blocking issues | none — the two that existed are fixed, §1.5 |
| Issues you should read before approving | **five**, §1 |

---

## 1. Five things to read before you approve

### 1.1 The refresh mechanism was broken, and GitHub Actions is what would have run it

This is the material finding of the last 24 hours. §13.1 of `UPGRADE.md` has
it in full; in short:

`scripts/33_refresh_index.py` — the script you approved GitHub Actions to run
on a schedule — **downloaded each missing day and threw it away**, because it
called `recent.fetch_day()` (which returns a frame) rather than the function
that writes. It then **pruned the oldest day regardless**, before verification,
and printed "the previous artefacts are still in place" while having just
deleted one. One run net-lost a day while reporting a fetch. Ten daily runs
would have emptied the index.

It had never been caught because it had never been exercised: every prior run,
U3.8's included, met an index that was already current, and U3.8's one
non-dry assertion was precisely that nothing needed fetching.

**Fixed and verified today**: the day is written through `build_index`, its
presence on disk is asserted before it counts as fetched, and pruning is
skipped entirely if any fetch failed. Re-run: 10 contiguous days to 2026-12-18,
all 7 verification assertions green, idempotent on a second run. A new U3
assertion checks the post-condition on any day, without network.

**Why it belongs in this report:** the thing deployed in U4 is partly this
script's output, and the automation you approved is this script on a timer. It
is right now, but it was wrong yesterday and said it was right.

### 1.2 The repository's copy of the deploy policy had drifted, and was more permissive than live

`CLAUDE.md` warns that these two have drifted before. They had again.
`aws/iam/gatetime-deploy-policy.json` carried an 18th statement that live
**v9** does not have:

```json
{ "Sid": "FrontendHosting", "Effect": "Allow",
  "Action": ["amplify:*"], "Resource": "*" }
```

Live keeps Amplify permissions in a separate, far tighter
`GateTimeAmplifyHostingPolicy` v4 that is tag-scoped and **explicitly denies**
`amplify:UpdateApp` — the call `aws/amplify/app.json` names as the one that
could switch the app to `WEB_COMPUTE` and start billing SSR compute. So the
stale repo copy was a least-privilege regression in exactly the area the
guardrails cover. (The sibling policy's explicit Deny would still have won in
IAM evaluation, so the worst calls stayed blocked; `amplify:*` would have
restored lesser ones, such as `CreateApp` without the tag condition.)

**Corrected in the repository only.** The working copy is now a verbatim read
of live v9; the stale copy is kept as
`aws/iam/backup/GateTimeDeployPolicy-repo-pre-u4-drift.json`; the whole episode
is written up in `aws/iam/README-DRIFT.md`. **Nothing in AWS was changed.**

### 1.3 `GateTimeDeployPolicy` is at the IAM version cap

It holds five versions — v4, v5, v6, v8, v9 — and IAM permits five per managed
policy. **The next `CreatePolicyVersion` fails** until an old version is
deleted. U4 needs no new version (§4 shows every step is already permitted),
but a change forced mid-deployment would hit this. If you want headroom, delete
the oldest non-default version *before* starting, not during.

### 1.4 Spend is no longer $0.00 — it is $0.111, and it is the cost of asking

The 18 Dec report said both budgets read $0.00. Today both read **$0.111**,
which means the `GateTime-ZeroSpend-NetCharges` budget, limit $0.01, has
**tripped**. It is an alert, not a block — `CLAUDE.md` is explicit that no
budget prevents a charge — and it did its job.

What the charge is: Cost Explorer reports total December cost across all
services as **$0.0000009**, and the usage breakdown shows `USE1-APIRequest`
at **11 requests**. The Cost Explorer API costs **$0.01 per request**. Eleven
requests, eleven cents. **The spend is the cost of querying the cost**, not of
running RailDrishti. Producing this report added a few more; the next reading will
be around $0.15.

Nothing RailDrishti's deployed infrastructure does is costing anything:

| usage, 1–19 Dec, region `ap-southeast-2` | quantity | cost |
| --- | --- | --- |
| API Gateway HTTP requests | 296 | $0 |
| Lambda | 354.4 GB-seconds | $0 |
| DynamoDB | 36 read units, 22 write units | $0 |
| S3 storage | 0.0022 GB-month | $0.0000000001 |
| S3 requests | 104 tier-1, 288 tier-2 | $0 |
| Data transfer out | 0.067 GB | $0 |

**Practical consequence:** stop making routine Cost Explorer calls. Budgets,
`GetFreeTierUsage` and the console's billing pages are free; Cost Explorer's
API is not. I will not call it again without being asked.

**One figure I could not read:** the remaining credit balance. AWS exposes no
API for it — `GetFreeTierUsage` returns an empty list on this account. The
standing figure is the one you recorded: credits expiring **2027-06-17**, with
development held under $10. Confirm the balance in the console's Credits page
if you want it exact before approving.

### 1.5 The approved scope could not have worked, and now can

Two defects stopped the deployment a second time. Both were found by
simulating the Lambda's artefact directory locally rather than by deploying
and watching it fail. `UPGRADE.md` §16 has the full account.

**Finding A.** The serving path declared five v2 artefacts and none of the
U-series ones, so `stations.parquet`, `weather_grid.parquet` and the ten-day
recent index were never downloaded. Uploading them to S3 — step 3 of the
original scope — would not have made them reachable, because `ensure_local`
only fetches what the manifest names. Five of the seven routes raised
`FileNotFoundError` and returned 500.

**Finding B.** Nothing on the request path asked S3 whether the dataset had
moved, and the engines cached their parsed state. A warm container served its
cold-start artefacts until Lambda recycled it, so the daily refresh — the thing
GitHub Actions was approved to run — could never have reached production.

Both are fixed by a **manifest**: one JSON object in S3 naming every artefact
with its hash, carrying a content-derived version, polled at most once per
container per five minutes. A new version is staged, **validated by six checks**,
and only then activated by a directory swap; the engines reload only after a
successful activation, and cache keys carry the version so a refresh cannot
serve stale derived values.

**One thing in that work is worth your attention.** The first cut gated S3
access on `GATETIME_OFFLINE`, which the deployed function sets to `1`. That
would have skipped the manifest at cold start and never polled for a version —
**leaving both findings unfixed in production while every local test passed.**
The flag means "fetch nothing from upstream"; S3 is not upstream. The gate is
now about S3 reachability alone, and U6.5 asserts it against the live value.

Verified, not asserted: all eleven routes answer 200 from a manifest-hydrated
directory; a warm container picks up a new version and reloads its engines; a
refresh serving a corrupt artefact is refused by name, the live version does
not move, every collection day survives byte-for-byte and all eleven routes
keep answering.

---

## 2. Authentication and account state — read live today

| | |
| --- | --- |
| Account | `801356803040` |
| Identity | `arn:aws:sts::801356803040:assumed-role/AccountFullAccessRole/...` |
| Credential type | assumed role, **not root** |
| Account plan | **Free Plan** — unchanged, no upgrade taken or proposed |
| Application region | `ap-southeast-2` (Sydney), unchanged |
| Budgets | 2, both active |

| budget | limit | actual | state |
| --- | --- | --- | --- |
| `GateTime-Gross50-ExcludingCredits` | $20.00 | $0.111 | within |
| `GateTime-ZeroSpend-NetCharges` | $0.01 | $0.111 | **tripped** — see §1.4 |

Neither budget has a deny action, per `CLAUDE.md`: $1 is an early-warning
threshold and a deny there would break a working demo.

---

## 3. Live inventory — what exists right now

| resource | state today | guardrail |
| --- | --- | --- |
| Lambda `gatetime-api` | python3.12, 1769 MB, **15 s**, 64.4 MB, modified 18 Dec 05:28 | **no reserved concurrency set** — §6 closes this |
| HTTP API `kh1qigfraj` | **4 routes only**: `GET /health /reassess /replay /search` | throttle burst 5, rate 5 |
| — CORS | Amplify origin + two localhost dev origins, `GET`/`OPTIONS`, `content-type` | credentials off |
| S3 `gatetime-artefacts-801356803040` | 7 objects, 73.4 MB | public access **fully blocked**, lifecycle: abort incomplete multipart at 7 days |
| DynamoDB `gatetime-cache` | 0 items, **PAY_PER_REQUEST** | on-demand as required |
| Amplify `gatetime-web` | platform **WEB**, `d2vbo4qpzl7vgt.amplifyapp.com` | static only; `UpdateApp` denied |
| IAM roles | `GateTimeDeployRole`, `GateTimeLambdaExecutionRole` | deploy role assumable only by the sign-in role |
| OIDC providers | **none** | the refresh automation needs one |

Two facts worth noting from this read:

- The API declares routes **explicitly**; there is no `$default` proxy. The
  three U3 routes and two U5 routes genuinely do not exist yet, so the frontend
  cannot work against production until step 7.
- `dist/timetable.parquet` in S3 is dated **17 Dec 20:39** — *before* U2b
  rebuilt it. The deployed copy therefore lacks `sched_departure`. This is
  exactly the hard constraint U2b recorded: **artefacts must be uploaded before
  code**, because a `timetable.parquet` without that column is refused at cold
  start rather than served. Confirmed live, not assumed.

---

## 4. IAM — derived from the live policy, statement by statement

Read from IAM today: `GateTimeDeployPolicy` **v9** (17 statements) and
`GateTimeAmplifyHostingPolicy` **v4** (5 statements). Not from the repository —
see §1.2 for why that matters.

**No change to either policy is needed.** Each deployment step checked against
the live document:

| U4 step | permitted by | statement |
| --- | --- | --- |
| Create 7 API Gateway routes | deploy v9 | `HttpApiManageSubResources` — `apigateway:POST` on `/apis/*` |
| Upload artefacts | deploy v9 | `ArtefactStorage` — `s3:PutObject` on `gatetime-*` |
| Update Lambda code | deploy v9 | `ServerlessCompute` — `lambda:UpdateFunctionCode` |
| Set reserved concurrency | deploy v9 | `ServerlessCompute` — `lambda:PutFunctionConcurrency` |
| Set log retention | deploy v9 | `LogsWithShortRetention` — `logs:PutRetentionPolicy` |
| Deploy the frontend | Amplify v4 | `CreateDeployment`, `StartDeployment` |

**The deploy role cannot change IAM, by design.**
`DenyIamPrivilegeEscalation` denies `CreateRole`, `AttachRolePolicy`,
`PutRolePolicy`, `CreatePolicyVersion`, `SetDefaultPolicyVersion` and
`UpdateAssumeRolePolicy`. The OIDC provider and the refresh role are therefore
created by the **account sign-in role**, never by the deploy role. Both are
*new* objects, not new versions, so §1.3's cap does not apply to them.

Guardrails confirmed present and intact in live v9: `DenyExpensiveInfrastructure`
(EC2, RDS, SageMaker, EKS, OpenSearch and 18 more), `DenySmsAndPaidMessaging`
(including `sns:Publish`), `DenyMarketplaceAndSupportPurchases`,
`DenyAccountAndBillingChanges` (including `freetier:*Upgrade*` and
`budgets:DeleteBudget`), `DenyApiGatewayEverythingButHttpApis`, and
`DenyOutsideSydney`.

---

## 5. What U4 would create and change

### 5.1 The seven routes

All on the existing HTTP API. Creating a route is **not billable** and creates
no resource type.

| # | route | contract | source |
| --- | --- | --- | --- |
| 1 | `GET /coverage` | 3.0 | U3 |
| 2 | `GET /recommend` | 3.0 | U3 |
| 3 | `GET /trains/{train}/performance` | 3.0 | U3 |
| 4 | `GET /forecast` | 3.0 | U3 |
| 5 | `GET /stations` | 3.0 | U3 |
| 6 | **`GET /feasibility`** | 3.0 | **U5** |
| 7 | **`GET /legs`** | 3.0 | **U5** |

The four v2 routes are untouched and stay byte-identical; U5 added routes
**additively** to 3.0, so no existing client's response changes.

### 5.2 Artefacts to upload — 20.8 MB in 18 objects

| object | size | note |
| --- | --- | --- |
| `data/recent/*.parquet` (10 days) | 17.00 MB | **new prefix**, 2026-12-09…18 |
| `data/weather_grid.parquet` | 1.77 MB | new |
| `data/stations.parquet` | 0.35 MB | new |
| `data/weather_hourly.parquet` | 1.54 MB | already present, named by the manifest |
| `dist/timetable.parquet` | 0.006 MB | **replaces the pre-U2b copy** — must land before code |
| `dist/remaining_distributions.parquet` | 0.06 MB | refresh |
| `dist/distributions.parquet` | 0.02 MB | refresh |
| `dist/replay.parquet` | 0.02 MB | refresh |
| **`manifest.json`** | ~4 KB | **uploaded LAST** — §5.5 |

Bucket goes from 73.4 MB to about 92 MB. S3 free tier is 5 GB.
Manifest version at the time of writing: `f8b8e083275e2843`.

### 5.5 The manifest is uploaded last, and this is not a preference

A manifest published before the objects it names describes artefacts that are
not there yet. Validation degrades that safely — the staged copy fails on an
absent artefact and the previous dataset keeps serving — but a refresh that
reliably fails is not a refresh. Manifest last, in the deploy and in the
GitHub Actions workflow both.

### 5.3 New IAM for the approved refresh automation

| object | created by | scope |
| --- | --- | --- |
| GitHub OIDC provider (`token.actions.githubusercontent.com`) | sign-in role | one provider |
| `GateTimeRefreshRole` | sign-in role | trust restricted to this repository and branch |
| `GateTimeRefreshPolicy` | sign-in role | `s3:PutObject` on **one prefix only**; no Lambda, no API Gateway, no IAM |

### 5.4 Deploy order — the constraint is real

| step | action | why here |
| --- | --- | --- |
| 1 | delete oldest non-default policy version *(optional, §1.3)* | headroom |
| 2 | create OIDC provider + refresh role | sign-in role; no dependency |
| 3 | **upload the 17 artefacts, then `manifest.json` last** | **before code** — §3, §5.5 |
| 4 | set CloudWatch log retention to 7 days | before invocations accumulate |
| 5 | update Lambda code | reads the artefacts from step 3 |
| 6 | **set reserved concurrency** | closes the gap in §3 |
| 7 | create the 7 routes | API becomes usable |
| 8 | deploy the frontend | needs the routes |
| 9 | end-to-end verification | §8 |

---

## 6. Reserved concurrency — the one standing-rule gap

`CLAUDE.md` requires a reserved concurrency cap on every Lambda and says not to
leave it unreserved. `GetFunctionConcurrency` returns empty today: **it is
unreserved.** Proposed: **5**, set at step 6.

At 1769 MB, 5 concurrent executions is 8.8 GB of memory, and the free tier is
400,000 GB-seconds a month. Current usage is 354 GB-seconds — under 0.1%. A cap
of 5 is ample for a demo and bounds the worst case absolutely.

---

## 7. Cost

### 7.1 Deployment: $0.00

Route creation, artefact upload (19.2 MB into a 5 GB tier), code update,
concurrency and retention settings, OIDC provider and role creation, and one
Amplify static deployment are all free or inside free tier.

### 7.2 Monthly at demo scale: $0.00

| service | expected | free tier | headroom |
| --- | --- | --- | --- |
| Lambda | a few thousand GB-s | 400,000 GB-s | >100× |
| API Gateway | low thousands of requests | 1,000,000 | >100× |
| DynamoDB | tens of units | 25 GB + 25 RCU/WCU | large |
| S3 | ~92 MB, few thousand requests | 5 GB, 20k GET / 2k PUT | large |
| CloudWatch Logs | small, 7-day retention | 5 GB ingest | large |
| Amplify | one static app | 15 GB served, 1000 build-min | large |
| GitHub Actions refresh | 1 HF request/day, ~1.5 MB | free for public repos | n/a |

### 7.3 Overrun scenarios, honestly

| scenario | effect | what bounds it |
| --- | --- | --- |
| Traffic spike / scraping | Lambda + API Gateway invocations | throttle **5 burst / 5 rate**, reserved concurrency **5**. A sustained 5 rps for a month is ~13M requests — this would leave free tier. The throttle is the real control. |
| Runaway log growth | CloudWatch ingest | 7-day retention at step 4 |
| Refresh loop writing many days | S3 PUT + storage | retention prunes to 10 days; the §1.1 fix means a failed fetch no longer churns |
| Amplify switched to `WEB_COMPUTE` | SSR compute billed | `UpdateApp` **denied** in Amplify v4 — the deny §1.2 nearly lost |
| Credits expire 2027-06-17 | charges become real | outside this deployment's horizon; tear down when done |
| **Cost Explorer queries** | **$0.01 each** | **the only thing currently spending money** — §1.4 |

No budget stops any of these. They are bounded by throttles, concurrency caps,
retention and explicit denies — not by alerting.

---

## 8. Verification after deploying

| check | expectation |
| --- | --- |
| All seven routes end to end | 200, `contract_version` `3.0` on the five U3 and two U5 routes |
| The four v2 routes | byte-identical to today, `contract_version` `2.0` |
| `/feasibility` cold | within 15 s. Local: cold 2.25 s end to end, warm 0.62 s (2 legs) / 0.87 s (3 legs, 10 journeys). **The S3 leg is not in those figures — 17 sequential GETs carry per-request latency, so the cold start must still be measured in Lambda** |
| `/feasibility` memory | peak 393.6 MB of 1769 MB locally; confirm from the Lambda's own `Max Memory Used` report line |
| A refresh reaches a warm container | change the manifest, wait one interval, confirm the response reflects the new version **with no redeployment** |
| A failed refresh | publish a manifest naming a corrupt artefact; confirm the API keeps serving the previous dataset and the version does not move |
| `/legs` | 200, lists candidate trains per leg |
| Request path | no outbound socket from the Lambda — asserted locally in U5.10, to be re-confirmed from logs |
| Frontend | all four views, including a connecting journey **with a missed transfer in its record** |
| Reserved concurrency | reads back as 5 |
| Log retention | reads back as 7 days |
| Refresh workflow | one scheduled run observed writing one day and leaving the window at 10 |

---

## 9. Teardown — every resource with its command

Recorded so cleanup never depends on memory. Region `ap-southeast-2` unless
stated.

| resource | teardown |
| --- | --- |
| 7 API routes | `apigatewayv2 delete-route --api-id kh1qigfraj --route-id <id>` |
| HTTP API | `apigatewayv2 delete-api --api-id kh1qigfraj` |
| Lambda | `lambda delete-function --function-name gatetime-api` |
| Reserved concurrency only | `lambda delete-function-concurrency --function-name gatetime-api` |
| Log group | `logs delete-log-group --log-group-name /aws/lambda/gatetime-api` |
| S3 objects | `s3 rm s3://gatetime-artefacts-801356803040 --recursive` |
| S3 bucket | `s3api delete-bucket --bucket gatetime-artefacts-801356803040` |
| DynamoDB | `dynamodb delete-table --table-name gatetime-cache` |
| Amplify app | `amplify delete-app --app-id d2vbo4qpzl7vgt` |
| Refresh role | `iam delete-role-policy` then `iam delete-role --role-name GateTimeRefreshRole` |
| OIDC provider | `iam delete-open-id-connect-provider --open-id-connect-provider-arn <arn>` |
| Lambda exec role | `iam delete-role --role-name GateTimeLambdaExecutionRole` |
| Deploy role | detach both policies, then `iam delete-role --role-name GateTimeDeployRole` |
| Budgets | leave in place — they cost nothing and `budgets:DeleteBudget` is denied |

---

## 10. What is still unverified

Stated plainly rather than implied:

1. **Cold-start timing in Lambda has still not been measured.** The local cold
   path is 2.25 s and peak memory 393.6 MB, but the 17 S3 GETs are a local file
   copy in that measurement. Step 9 measures it for real; if a cold
   `/feasibility` exceeds the timeout, the fix is a timeout increase, which is
   free, not a redesign.
2. **The remaining credit balance** — no API exposes it (§1.4).
3. **The refresh workflow has never run in GitHub Actions**, only locally. The
   script is now correct locally and idempotent; the OIDC path is untested
   because the provider does not exist yet.
4. **The 2026-12-18 collection day was fetched once**, after the fix. Upstream
   revisions to already-fetched days are not detected — the index is keyed on
   date, not content. (The *manifest* is keyed on content, so a day that is
   re-fetched and differs does produce a new version; what is not detected is
   the need to re-fetch it.)
5. **The manifest refresh has never run against real S3.** Every test uses a
   local stand-in that serves bytes and counts GETs. The code path is identical,
   but IAM, network and S3 consistency are not exercised until step 9.

---

## 11. The decision

Approving this authorises, and nothing beyond it: creating **7 API Gateway
routes** on the existing API, uploading **20.8 MB** of artefacts as **18
objects with `manifest.json` last**, updating the **Lambda code**, setting
**reserved concurrency to 5** and **log retention to 7 days**, creating **one
OIDC provider** and **one tightly-scoped refresh role**, and **one Amplify
static deployment**.

No new resource type. No EC2, RDS, NAT Gateway, SNS SMS, Marketplace product
or scheduled job inside AWS. No account upgrade. No root credentials. No IAM
policy version. Deployment cost $0.00; monthly cost at demo scale $0.00.
