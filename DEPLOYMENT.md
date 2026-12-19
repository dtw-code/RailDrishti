# U4 deployment record — 19 Dec 2026

Every resource created or changed, with its teardown command, so cleanup never
depends on memory (`CLAUDE.md`). Region `ap-southeast-2` unless stated.

**Status: PAUSED mid-deployment**, at an unexpected permission requirement.
See §3. The four v2 routes are serving normally; the seven new routes return
500. Nothing has regressed — §4.

---

## 1. Created

| # | resource | identifier | teardown |
| --- | --- | --- | --- |
| 1 | GitHub OIDC provider | `arn:aws:iam::801356803040:oidc-provider/token.actions.githubusercontent.com` | `aws iam delete-open-id-connect-provider --open-id-connect-provider-arn <arn>` |
| 2 | IAM role | `GateTimeRefreshRole` | `aws iam detach-role-policy --role-name GateTimeRefreshRole --policy-arn <policy>` then `aws iam delete-role --role-name GateTimeRefreshRole` |
| 3 | IAM policy | `arn:aws:iam::801356803040:policy/GateTimeRefreshPolicy` | `aws iam delete-policy --policy-arn <arn>` |
| 4 | API route | `GET /coverage` (`ciyfzy1`) | `aws apigatewayv2 delete-route --api-id kh1qigfraj --route-id ciyfzy1` |
| 5 | API route | `GET /recommend` (`h6wy7wl`) | `aws apigatewayv2 delete-route --api-id kh1qigfraj --route-id h6wy7wl` |
| 6 | API route | `GET /trains/{train_number}/performance` (`kvrrrsm`) | `aws apigatewayv2 delete-route --api-id kh1qigfraj --route-id kvrrrsm` |
| 7 | API route | `GET /forecast` (`h7u6nyk`) | `aws apigatewayv2 delete-route --api-id kh1qigfraj --route-id h7u6nyk` |
| 8 | API route | `GET /stations` (`ahjf5cq`) | `aws apigatewayv2 delete-route --api-id kh1qigfraj --route-id ahjf5cq` |
| 9 | API route | `GET /feasibility` (`k3vkep8`) | `aws apigatewayv2 delete-route --api-id kh1qigfraj --route-id k3vkep8` |
| 10 | API route | `GET /legs` (`8fenc88`) | `aws apigatewayv2 delete-route --api-id kh1qigfraj --route-id 8fenc88` |
| 11 | S3 objects | 17 artefacts + `manifest.json` | `aws s3 rm s3://gatetime-artefacts-801356803040/data/recent/ --recursive` and the individual keys |

## 2. Changed

| resource | from | to | rollback |
| --- | --- | --- | --- |
| Lambda code | sha256 `…` of 18 Dec, 64 449 KB | sha256 `M/69qTqjh3MXSJRYs/vFYgb7l3o7z94XH1caTgSlcbI=`, 64 508 824 B | re-upload the previous zip and `aws lambda update-function-code` |
| CloudWatch log retention | never expire | **7 days** | `aws logs put-retention-policy --log-group-name /aws/lambda/gatetime-api --retention-in-days <n>` |
| `dist/timetable.parquet` | 17 Dec copy, 4 KB, **no `sched_departure`** | U2b rebuild, 5 557 B | re-upload the previous object |

**Not changed, deliberately:** the deploy policy (`GateTimeDeployPolicy` v9),
the Amplify policy, API Gateway throttling (burst 5, rate 5), CORS, the
DynamoDB table, the bucket's public-access block and lifecycle rule, both
budgets, and the account plan.

## 3. Why this is paused

### 3.1 The Lambda execution role cannot read the new artefacts

`GateTimeLambdaExecutionRole`'s inline `GateTimeLambdaArtefactRead` grants
`s3:GetObject` on exactly two things:

```
arn:aws:s3:::gatetime-artefacts-801356803040/dist/*
arn:aws:s3:::gatetime-artefacts-801356803040/data/weather_hourly.parquet
```

The manifest and every U-series artefact are outside it. In production:

```
FileNotFoundError: /tmp/gatetime-data/stations.parquet is absent.
```

— Finding A's exact error, from an AccessDenied the artefact layer correctly
swallows (a freshness check that threw would turn an S3 blip into a 500 on a
request the local artefacts could have served).

**This is a gap in the readiness report, not in the code.** §4 of
`U4_PREDEPLOY.md` verified the *deploy* role statement by statement against
every deployment step, and never checked the *execution* role against the new
artefact set. The code is correct; it is not permitted to read what it needs.

### 3.2 The change required

Read-only, four resources, no wildcard beyond the dated index:

```
arn:aws:s3:::gatetime-artefacts-801356803040/manifest.json
arn:aws:s3:::gatetime-artefacts-801356803040/data/stations.parquet
arn:aws:s3:::gatetime-artefacts-801356803040/data/weather_grid.parquet
arn:aws:s3:::gatetime-artefacts-801356803040/data/recent/*
```

That is the complete set the manifest names; nothing else is added, and no
write permission of any kind. It touches the **execution** role, not the
deploy policy.

### 3.3 Reserved concurrency cannot be set at all

`PutFunctionConcurrency` with 5 is refused:

> Specified ReservedConcurrentExecutions for function decreases account's
> UnreservedConcurrentExecution below its minimum value of [10].

The account's **Concurrent executions quota is 10** (the usual default is
1 000; this account is capped). AWS reserves a floor of 10 unreserved, so **no
reserved concurrency is possible** at this quota.

`CLAUDE.md` requires a reserved cap and says not to leave a function
unreserved. That rule's *intent* — a bounded blast radius — is met by two other
limits already in force: the account's own ceiling of **10 concurrent
executions**, and API Gateway throttling at **5 req/s, burst 5**. The letter of
the rule cannot be met without raising the quota, which was not approved and
which the deployment brief asked not to do unnecessarily.

### 3.4 The refresh automation cannot run

`.github/workflows/refresh.yml` (18 Dec) references four files that **do not
exist**: `scripts/34_validate_artefacts.py`, `scripts/35_publish_artefacts.py`,
`scripts/36_verify_refresh.py` and `requirements-refresh.txt`. Numbers 34 and
35 are now the U5 and U6 checkpoints, so those paths cannot be filled by
renaming. The workflow also describes a `staging/ → dist/` promotion scheme in
S3 that the U6 manifest design replaces.

The OIDC provider and refresh role are in place and correctly scoped, so the
*credential* path is ready. The workflow itself is **inert**: a scheduled run
would fail at a missing file, before any AWS call, and cost nothing. Writing
those scripts is beyond the approved scope.

## 4. Nothing has regressed

Measured live after the code update:

| route | contract | result |
| --- | --- | --- |
| `GET /health` | 2.0 | **200** |
| `GET /search` | 2.0 | **200** |
| `GET /reassess` | 2.0 | **200** |
| `GET /replay` | 2.0 | **200** |
| the seven new routes | — | 500, §3.1 |

The v2 surface reads `dist/*`, which the execution role has always been allowed
to read, so it is unaffected. **No rollback is required**, and rolling back
would remove working v2 improvements (the U2b timetable) for no benefit.

## 5. Measured in Lambda

From the cold invocation's own `REPORT` line:

| | |
| --- | --- |
| Init duration | **3 971 ms** |
| Billed duration | 4 451 ms |
| **Max memory used** | **249 MB** of 1 769 MB (14%) |
| warm v2 `/search` | 1.56 s first, ~0.86 s after |

249 MB against the local estimate of 394 MB — the deployed function uses *less*,
because it had not yet loaded the U-series artefacts when it failed. This
figure must be re-taken once §3.2 is resolved and `/feasibility` actually runs.
