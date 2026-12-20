# U4 post-deployment report — 19 Dec 2026

RailDrishti's nationwide upgrade (U1–U6), including the multi-train feasibility
check, is deployed and serving. The automated refresh mechanism is implemented
and was demonstrated reaching a warm Lambda container without a deployment.

**U4 is complete.** Three things are recorded as limitations rather than
resolved, each with the reason: §7.

---

## 1. What is live

API `https://kh1qigfraj.execute-api.ap-southeast-2.amazonaws.com`, region
`ap-southeast-2`. `ACCOUNT_ID` below stands for the AWS account
number; substitute your own when running any command from this file.

**All eleven endpoints answer 200**, measured after the refresh in §5:

| route | contract | time |
| --- | --- | --- |
| `GET /health` | 2.0 | 0.89 s |
| `GET /search` | 2.0 | 1.12 s |
| `GET /reassess` | 2.0 | 0.92 s |
| `GET /replay` | 2.0 | 0.87 s |
| `GET /coverage` | 3.0 | 0.89 s |
| `GET /recommend` | 3.0 | 1.68 s |
| `GET /trains/{train_number}/performance` | 3.0 | 1.62 s |
| `GET /forecast` | 3.0 | 1.35 s |
| `GET /stations` | 3.0 | 1.08 s |
| `GET /legs` | 3.0 | 1.31 s |
| `GET /feasibility` | 3.0 | 2.55 s |

The four v2 routes still declare contract **2.0** and are byte-identical to
their frozen envelopes (U6.10). The seven new routes declare **3.0**.
`/feasibility` was additionally exercised at three legs and ten journeys: 200,
3.36–3.53 s.

Serving **17 artefacts, 20.81 MB**, manifest version `352810adb0c4ab34`, over
a 10-day contiguous index (2026-12-09 to 2026-12-18), 1,570,273 stop rows,
75,286 completed journeys of 81,590 runs, 9,923 station codes.

## 2. Measured in Lambda, with the complete nationwide datasets

From the function's own `REPORT` lines, not from the client:

| | sequential downloads | **parallel (deployed)** |
| --- | --- | --- |
| Init duration | 3 172 ms | 3 807 ms |
| Request duration | 8 818 ms | **5 956 ms** |
| **Billed cold invocation** | **11 991 ms** | **9 763 ms** |
| Headroom against the 15 s timeout | 3.0 s | **5.2 s** |
| **Max memory used** | 1 022 MB | **1 041 MB** of 1 769 MB (59%) |
| warm `/feasibility`, 2 legs | 1 665–1 802 ms | 1 259–1 328 ms |
| warm `/feasibility`, 3 legs / 10 journeys | 2 241–2 370 ms | — |
| client-observed cold | 13.86 s | 11.61 s |

**Two corrections to the pre-deployment report.** It estimated peak memory at
394 MB from a developer machine; the deployed figure is **1 041 MB**, 2.6×
higher. And it did not measure a cold start at all, which is how a cold
invocation at 11.99 s of a 15 s timeout went unnoticed until it was live.

The cold start was reduced by fetching the 17 artefacts through an
8-worker thread pool instead of sequentially (`DOWNLOAD_WORKERS`,
`api/artefacts.py`). Request work fell 8 818 → 5 956 ms, a 32% reduction, for
no AWS change and no cost.

The refresh invocation in §5 peaked at **1 181 MB** — the highest figure
observed — because a refreshing container briefly holds the outgoing and
incoming grid at once. That is the number the memory headroom must be judged
against: 588 MB spare.

## 3. The permission change

`GateTimeLambdaExecutionRole` / `GateTimeLambdaArtefactRead` previously allowed
`s3:GetObject` on `dist/*` and `data/weather_hourly.parquet` only. Four
resources were added, read-only:

```
manifest.json
data/stations.parquet
data/weather_grid.parquet
data/recent/*
```

Derived from the live policy, not a repo copy. Eight assertions were checked
before applying — action still only `s3:GetObject`, effect still `Allow`,
nothing removed, exactly four added, no bucket-wide resource, no wildcard
beyond the dated index, the logs statement untouched, and still no write action
anywhere — then read back and confirmed. `GateTimeDeployPolicy` is **still v9**
and was not touched.

**Rollback:** restore `Resource` to the two-entry list in §9.

### 3.1 Why this will not recur

The gap was that nothing connected the serving set to the permission to read
it. `api/artefacts.py` now records `GRANTED_READ` with `granted()` and
`ungranted()`, and U6.8b asserts:

- every key in the live manifest is readable (17, none ungranted);
- the whole key space the generator can emit is covered — `SERVING_V2`,
  `SERVING_U`, every `SERVING_PREFIXES` date and the manifest itself;
- a collection day far in the future (`2031-01-01`) is already covered, so
  **future manifest versions need no further grant**;
- an artefact nobody granted is **not** silently allowed;
- the 7 MB archive-only history stays off the serving grant.

A new artefact added to the serving set now fails a checkpoint, instead of
reaching production and failing as a `FileNotFoundError` whose real cause is
`AccessDenied`. `scripts/36_validate_artefacts.py` runs the same check before
anything is published.

## 4. The refresh mechanism

Three scripts the workflow had referenced since 18 Dec and that did not exist,
now written. They were numbered 34–36 there; 34 and 35 are the U5 and U6
checkpoints, so the numbering moved rather than the checkpoints:

| script | what it does |
| --- | --- |
| `scripts/36_validate_artefacts.py` | Runs the **same validator the serving path uses**, so the build side and the request side cannot disagree about what a valid dataset is. Also checks permission coverage and the size budget. `--strict` additionally requires a full window and a newest day no more than two days old. |
| `scripts/37_publish_artefacts.py` | Uploads only objects whose content changed (SHA-256 against the ETag in the bucket), confirms **every** object the manifest names, then publishes `manifest.json` **last**, then prunes aged-out days. |
| `scripts/38_verify_refresh.py` | Polls the live `/coverage` until the API reports the published version **and** the same engine version, or fails. This is the step that makes the mechanism falsifiable. |

`requirements-refresh.txt` pins the six dependencies, at the versions the
refresh was actually run against, read from the environment rather than chosen.

**The schedule is disabled.** `.github/workflows/refresh.yml` now has
`workflow_dispatch` only, with the `cron` lines commented and the reason in the
file. It keeps OIDC and holds no access key. U6.8b asserts that every file the
workflow runs exists, that the cron is commented out, and that no access key
appears — so a workflow referencing a missing script cannot pass a checkpoint
again.

### 4.1 Publication ordering, proven

`37_publish_artefacts.py` was run against a fake S3 with a changed grid, an
aged-out day and a stale manifest. Recorded call order:

```
1. put    data/weather_grid.parquet
2. put    manifest.json
3. delete data/recent/2026-12-01.parquet
```

Asserted: only the changed object uploaded (1 of 17), `manifest.json` is the
last put, every delete happens after the manifest is live, the aged-out day was
pruned, no day the new manifest still names was deleted, and the published
manifest is the validated version.

Manifest-last matters because a manifest published before its objects names
artefacts that are not there yet. The serving path degrades that safely —
validation fails and the previous dataset keeps serving — but a refresh that
reliably fails is not a refresh.

## 5. A refresh reaching a warm container, demonstrated

Not simulated. A real refresh of real data: `scripts/33_refresh_index.py
--force-grid` re-pulled Open-Meteo for the corridor, rebuilding the weather
grid. All seven verification assertions passed; the manifest version changed
`f8b8e083275e2843` → `352810adb0c4ab34`.

Published at **09:29:49Z**: the grid first (ETag `9c16be06…` matching the local
MD5 byte for byte), all 17 objects confirmed, then `manifest.json` last.

From the function's own log, **one container**:

| time | request | cold? | duration | memory | |
| --- | --- | --- | --- | --- | --- |
| 09:24:28 | `1b89d8a3` | **yes** | 5 956 ms | 1 041 MB | hydrated `f8b8e083` |
| 09:25:21 | `8a81990e` | no | **7 ms** | 1 041 MB | inside the 300 s interval — no check, no S3 call |
| 09:30:02 | `13260341` | **no** | **3 549 ms** | **1 181 MB** | 334 s on: TTL expired, manifest re-read, changed grid downloaded, revalidated, engines reloaded |

The 09:30:02 invocation has **no `Init Duration`**, so it is the same warm
container that had been serving the previous version for six minutes. It
switched with **no deployment and no cold start**. `/coverage` then reported
`version` and `engine_version` both `352810adb0c4ab34` — the files were swapped
*and* the frozen engines were rebuilt from them, which is why both are
reported separately.

The 7 ms request at 09:25:21 is the TTL working: a warm container inside its
interval opens no socket at all.

## 6. A failed refresh preserves the previous dataset

Demonstrated by making the fetch land nothing while letting every other step
run for real (a `runpy` driver patching `recent.build_index` to a no-op):

```
[FAIL] every day reported as fetched is on disk — 2026-12-18.parquet is absent
0 fetched · 0 pruned · grid unchanged
refresh FAILED — the index holds 9 collection days and nothing was pruned
exit code: 1
build_index was called 1 time(s) -> the fetch path DID run
files lost: NONE     all surviving files byte-identical: True
```

The manifest is written **only** when verification passes, so a failed refresh
leaves the previous version published and every warm container serving it. On
the serving side the same holds: `api/artefacts.refresh()` stages, validates,
and only then activates, keeping `.previous` as a rollback.

## 7. Recorded limitations

### 7.1 Reserved concurrency cannot be set

`PutFunctionConcurrency` is refused:

> Specified ReservedConcurrentExecutions for function decreases account's
> UnreservedConcurrentExecution below its minimum value of [10].

The account's concurrent-executions quota is **10** (the usual default is
1 000). AWS reserves a floor of 10 unreserved, so **no reservation of any size
is possible**. `CLAUDE.md` requires a reserved cap; the letter of that rule
cannot be met without a quota increase, which was not approved. Its intent —
a bounded blast radius — is met by the account ceiling of 10 and by API Gateway
throttling at **5 req/s, burst 5**, both unchanged.

### 7.2 The 15 s timeout has 5.2 s of headroom, not more

A cold invocation bills 9.76 s of 15 s. That is comfortable, not generous, and
it is the figure to watch if the serving set grows. Raising the timeout would
cost nothing extra — Lambda bills actual duration — but it loosens a bound on
worst-case per-request billing, so it was **not** changed.

### 7.3 The publish script has not run against real S3

`37_publish_artefacts.py` is proven against a fake S3 (§4.1) and its effect was
reproduced by hand against the real bucket (§5), but the script itself has not
executed with credentials, because this machine has none. It will run for the
first time in GitHub Actions under `GateTimeRefreshRole`. **This is why the
schedule stays disabled**: the first run must be a watched `workflow_dispatch`.

## 8. Guardrails, confirmed unchanged

| | |
| --- | --- |
| Deploy policy | `GateTimeDeployPolicy` **v9**, untouched |
| Amplify policy | v4, untouched; still denies `amplify:UpdateApp` |
| API Gateway throttle | burst **5**, rate **5** |
| Service quotas | none requested, none raised |
| Budgets | both unchanged |
| Account plan | **Free Plan** |
| CloudWatch Logs retention | **7 days** |
| S3 public access | blocked; lifecycle in place |
| DynamoDB | on-demand, TTL enabled |
| Region | `ap-southeast-2` throughout |
| Cost Explorer calls | **none made** this session |
| Credentials | assumed role; root never used |

Regression suite: **598 passing assertions, 0 failing**, across all 17 scripts
run in order.

## 9. Resources, with teardown

### Created

| resource | identifier | teardown |
| --- | --- | --- |
| GitHub OIDC provider | `arn:aws:iam::ACCOUNT_ID:oidc-provider/token.actions.githubusercontent.com` | `aws iam delete-open-id-connect-provider --open-id-connect-provider-arn <arn>` |
| IAM role | `GateTimeRefreshRole` | `aws iam detach-role-policy --role-name GateTimeRefreshRole --policy-arn arn:aws:iam::ACCOUNT_ID:policy/GateTimeRefreshPolicy` then `aws iam delete-role --role-name GateTimeRefreshRole` |
| IAM policy | `arn:aws:iam::ACCOUNT_ID:policy/GateTimeRefreshPolicy` | `aws iam delete-policy --policy-arn <arn>` |
| API route `GET /coverage` | `ciyfzy1` | `aws apigatewayv2 delete-route --api-id kh1qigfraj --route-id ciyfzy1` |
| API route `GET /recommend` | `h6wy7wl` | `… --route-id h6wy7wl` |
| API route `GET /trains/{train_number}/performance` | `kvrrrsm` | `… --route-id kvrrrsm` |
| API route `GET /forecast` | `h7u6nyk` | `… --route-id h7u6nyk` |
| API route `GET /stations` | `ahjf5cq` | `… --route-id ahjf5cq` |
| API route `GET /feasibility` | `k3vkep8` | `… --route-id k3vkep8` |
| API route `GET /legs` | `8fenc88` | `… --route-id 8fenc88` |
| S3 objects | 17 artefacts + `manifest.json` | `aws s3 rm s3://gatetime-artefacts-ACCOUNT_ID/data/recent/ --recursive`; `aws s3 rm s3://gatetime-artefacts-ACCOUNT_ID/manifest.json` |

No EC2, RDS, NAT Gateway, SNS SMS, subscription or Marketplace product was
created. No new billable resource beyond the S3 objects above, which sit inside
the free tier.

### Changed, with rollback

| resource | rollback |
| --- | --- |
| Lambda code → sha256 `UofN7D2e1t3K8O8WdiGMUuoIXr8Mg9BNla8RMn+JAOY=` | re-upload the previous zip and `aws lambda update-function-code` |
| `GateTimeLambdaArtefactRead` resources | restore `Resource` to `["arn:aws:s3:::gatetime-artefacts-ACCOUNT_ID/dist/*", "arn:aws:s3:::gatetime-artefacts-ACCOUNT_ID/data/weather_hourly.parquet"]` |
| CloudWatch log retention → 7 days | `aws logs put-retention-policy --log-group-name /aws/lambda/gatetime-api --retention-in-days <n>` |
| `dist/timetable.parquet` → U2b rebuild with `sched_departure` | re-upload the previous object |
| `data/weather_grid.parquet` → fresh Open-Meteo pull | re-upload the previous object, then republish the manifest |

## 10. The frontend

Deployed to Amplify `gatetime-web` / `d2vbo4qpzl7vgt`, job **2**, manual
deploy, DEPLOY and VERIFY both SUCCEED in 13 s.

**https://main.d2vbo4qpzl7vgt.amplifyapp.com**

What was live before was the A5-era single-view app: no tabs, and `v3.js` and
`views.js` returning 404. All seven files now serve at byte sizes matching the
local build, the four tabs render, and the five scripts load.

| file | bytes |
| --- | --- |
| `index.html` | 7 301 |
| `styles.css` | 17 310 |
| `app.js` | 8 560 |
| `query.js` | 3 591 |
| `config.js` | 1 041 |
| `v3.js` | 11 158 |
| `views.js` | 31 831 |

Verified in a browser against the live API, from the deployed origin:

- the header reads **9,923 stations searchable · recent index 10 days to
  2026-12-18**, so `/coverage` answers from the Amplify origin;
- **Check feasibility** returned **5 of 5** journeys reconstructed end to end
  in 2.4 s, with the per-journey table, the riskiest connection (CNB, shortest
  observed 138 min against a 120 min buffer) and the statement that weather is
  context only;
- **Deadline risk** returned 12 trains ranked;
- no console errors.

All four tabs were additionally exercised against a local API before
deployment, which is the only way to test them end to end locally: CORS allows
exactly `https://main.d2vbo4qpzl7vgt.amplifyapp.com` and nothing else, so a
page served from localhost is refused **by design**. `config.js` reaches a
local API only through `?api=`, and only when the page itself is local.

**No AWS configuration was changed to deploy the frontend.** The Amplify
policy already allowed `CreateDeployment` and `StartDeployment`; CORS already
allowed the branch origin; `amplify:UpdateApp` remains denied, the platform is
still `WEB` with no build step, and auto-build is still off.

**Teardown:** `aws amplify delete-app --app-id d2vbo4qpzl7vgt`. A deployment
job cannot be deleted individually; redeploy to supersede it.

## 11. Not done

Nothing outstanding in U4. Two items remain recorded rather than resolved
(§7.1 reserved concurrency, §7.3 the publish script's first real run), and
`scripts/38_verify_refresh.py` has not yet been exercised from inside GitHub
Actions, which is the watched `workflow_dispatch` run that must precede
re-enabling the cron.
