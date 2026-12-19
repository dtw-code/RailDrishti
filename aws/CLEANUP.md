# RailDrishti teardown

Account `801356803040`, region `ap-southeast-2`, profile `gatetime`.

Run in this order; later steps depend on earlier ones being gone.

```powershell
aws amplify delete-app --app-id <APP_ID> --region ap-southeast-2 --profile gatetime
aws apigatewayv2 delete-api --api-id <API_ID> --region ap-southeast-2 --profile gatetime
aws lambda delete-function --function-name gatetime-api --region ap-southeast-2 --profile gatetime
aws dynamodb delete-table --table-name gatetime-cache --region ap-southeast-2 --profile gatetime
aws s3 rm s3://gatetime-artefacts-801356803040 --recursive --profile gatetime
aws s3api delete-bucket --bucket gatetime-artefacts-801356803040 --region ap-southeast-2 --profile gatetime
aws logs delete-log-group --log-group-name /aws/lambda/gatetime-api --region ap-southeast-2 --profile gatetime
```

Then confirm nothing is left:

```powershell
aws resourcegroupstaggingapi get-resources --tag-filters Key=Project,Value=GateTime --region ap-southeast-2 --profile gatetime
```

**Every resource must carry `Project=GateTime`** so the tag query above is a
reliable completeness check. A resource created without that tag will not show
up and will be missed.

---

## What exists right now

| resource | created | teardown |
| --- | --- | --- |
| S3 bucket `gatetime-artefacts-801356803040` (4 objects, 8.5 MB) | A1, 18 Dec 2026 | the two `s3` lines above |
| IAM role `GateTimeDeployRole` | A1, 18 Dec 2026 | see *Identity* below |
| IAM policy `GateTimeDeployPolicy` | A1, 18 Dec 2026 | see *Identity* below |
| Budget `GateTime-ZeroSpend-NetCharges` ($0.01) | A0 | deliberately kept |
| Budget `GateTime-Gross50-ExcludingCredits` ($20 — the name is stale) | A0, reduced at A1 | deliberately kept |
| Account-level S3 Block Public Access | A1, 18 Dec 2026 | deliberately kept |

A2, A3 and A4 are deployed; their resources are listed in the sections below.
Nothing from A5–A7 exists. The `amplify` lines above are written in advance and
will no-op until those checkpoints run.

**The S3 teardown has been tested.** At A1 the two `s3` lines were run against a
disposable `gatetime-artefacts-801356803040-teardown-probe` bucket holding two
objects: objects removed, bucket removed, absent from `list-buckets`
afterwards. The order matters — `delete-bucket` fails on a bucket that still
holds objects.

### Added at A2 (18 Dec 2026)

| resource | region | teardown |
| --- | --- | --- |
| Lambda function `gatetime-api` | ap-southeast-2 | `aws lambda delete-function --function-name gatetime-api --region ap-southeast-2 --profile gatetime` |
| Log group `/aws/lambda/gatetime-api` (7-day retention) | ap-southeast-2 | `aws logs delete-log-group --log-group-name /aws/lambda/gatetime-api --region ap-southeast-2 --profile gatetime` |
| `deploy/gatetime-api.zip` (61.5 MB) | ap-southeast-2 | `aws s3 rm s3://gatetime-artefacts-801356803040/deploy/gatetime-api.zip --profile gatetime` |
| `dist/timetable.parquet`, `dist/replay.parquet` | ap-southeast-2 | `aws s3 rm s3://gatetime-artefacts-801356803040/dist/timetable.parquet --profile gatetime` and the same for `replay.parquet` |
| Role `GateTimeLambdaExecutionRole` + inline `GateTimeLambdaArtefactRead` | global | `aws iam delete-role-policy --role-name GateTimeLambdaExecutionRole --policy-name GateTimeLambdaArtefactRead --profile gatetime` then `aws iam delete-role --role-name GateTimeLambdaExecutionRole --profile gatetime` |
| `GateTimeDeployPolicy` versions v2, v3 | global | `aws iam delete-policy-version --policy-arn arn:aws:iam::801356803040:policy/GateTimeDeployPolicy --version-id v3 --profile gatetime` (a default version cannot be deleted; set another default first) |

Delete the function **before** the execution role: a role still attached to a
live function is deletable, which leaves the function unable to start and no
clear error saying why.

Nothing here is torn down automatically. Month-to-date cost at the time of
writing: **$0.00**, gross and net, with 1 function and 73.4 MB in the bucket.

### Added at A3 (18 Dec 2026) — PUBLIC

| resource | region | teardown |
| --- | --- | --- |
| HTTP API `gatetime-http` (`kh1qigfraj`) — **public, unauthenticated** | ap-southeast-2 | `aws apigatewayv2 delete-api --api-id kh1qigfraj --region ap-southeast-2 --profile gatetime` |
| Lambda resource policy `gatetime-http-invoke` | ap-southeast-2 | `aws lambda remove-permission --function-name gatetime-api --statement-id gatetime-http-invoke --region ap-southeast-2 --profile gatetime` |
| `GateTimeDeployPolicy` non-default versions (v4, v5, v6) | global | `aws iam delete-policy-version --policy-arn arn:aws:iam::801356803040:policy/GateTimeDeployPolicy --version-id <v> --profile gatetime` (v1, v2, v3 and the withdrawn v7 were deleted to stay under the five-version limit; the default version cannot be deleted. **v6 is the rollback target and should be kept** — see A4 below) |

**To stop the endpoint without deleting it**, see `aws/EMERGENCY.md`:

```powershell
py -3.11 scripts\a3_kill_endpoint.py
```

Deleting the API takes its routes, integration and stage with it. The function,
bucket and artefacts are untouched, so `scripts/21_deploy_a3.py` rebuilds it.

### Added at A4 (18 Dec 2026)

| resource | region | teardown |
| --- | --- | --- |
| DynamoDB table `gatetime-cache` (on-demand, TTL on `ttl`, max 10 read / 10 write units) | ap-southeast-2 | `aws dynamodb delete-table --table-name gatetime-cache --region ap-southeast-2 --profile gatetime` |
| Lambda env var `GATETIME_CACHE_TABLE` | ap-southeast-2 | detach it first — see the ordered sequence below |
| Inline policy `GateTimeLambdaCacheAccess` on `GateTimeLambdaExecutionRole` (GetItem, PutItem on the one table) | global | `aws iam delete-role-policy --role-name GateTimeLambdaExecutionRole --policy-name GateTimeLambdaCacheAccess --profile gatetime` |
| `GateTimeDeployPolicy` v8 (default) — v6 kept as the rollback target | global | roll back with `aws iam set-default-policy-version --policy-arn arn:aws:iam::801356803040:policy/GateTimeDeployPolicy --version-id v6 --profile gatetime` |

**Order matters.** Detach the cache from the application *before* removing its
permissions or the table, so no request is ever pointed at a table it may not
read. The application tolerates a missing cache — A4.12 proves a request still
answers in full when the table is gone — but an orderly teardown should never
rely on the fallback.

**1. Detach the cache from the running function.** This rewrites the whole
environment, so every other variable is repeated here on purpose; omitting one
would silently drop a safeguard (`GATETIME_OFFLINE=1` is what keeps external
fetching disabled).

```powershell
aws lambda update-function-configuration --function-name gatetime-api --environment "Variables={GATETIME_DATA=/tmp/gatetime-data,GATETIME_BUCKET=gatetime-artefacts-801356803040,GATETIME_REGION=ap-southeast-2,GATETIME_AS_OF=2026-12-01,GATETIME_OFFLINE=1,GATETIME_ALLOWED_ORIGINS=}" --region ap-southeast-2 --profile gatetime
```

**2. Confirm the function is answering without it** before going further. The
`cache` block should report `fetches` 1 on a repeat, meaning nothing is cached:

```powershell
curl.exe -s "https://kh1qigfraj.execute-api.ap-southeast-2.amazonaws.com/health"
```

**3. Remove the runtime permission.** Only after the function no longer points
at the table:

```powershell
aws iam delete-role-policy --role-name GateTimeLambdaExecutionRole --policy-name GateTimeLambdaCacheAccess --profile gatetime
```

**4. Delete the table.** Deletion protection is off, so this needs no second
step. Every item goes with it; the table holds only cached retrievals and, once
saved journeys exist, those too — check before deleting if trips are live.

```powershell
aws dynamodb delete-table --table-name gatetime-cache --region ap-southeast-2 --profile gatetime
```

**5. Verify nothing is left.** Not `list-tables`: the deploy role is scoped to
`table/gatetime-*`, while `ListTables` authorizes against `table/*`, so it is
denied by design. `describe-table` answers the real question, and
`ResourceNotFoundException` is the success case here.

```powershell
aws dynamodb describe-table --table-name gatetime-cache --region ap-southeast-2 --profile gatetime
```

To rebuild the whole of A4 afterwards: `py -3.11 scripts\23_deploy_a4.py`,
then grant the execution role GetItem and PutItem again — the deploy role
cannot do that step, because it is denied `iam:PutRolePolicy` by design.

## Identity

Deployment and teardown run through `GateTimeDeployRole`, not the sign-in role.
Remove it only when you are finished with the account, and in this order:

```powershell
aws iam detach-role-policy --role-name GateTimeDeployRole --policy-arn arn:aws:iam::801356803040:policy/GateTimeDeployPolicy --profile gatetime
```

```powershell
aws iam delete-role --role-name GateTimeDeployRole --profile gatetime
```

```powershell
aws iam delete-policy --policy-arn arn:aws:iam::801356803040:policy/GateTimeDeployPolicy --profile gatetime
```

## What is deliberately NOT torn down

Budgets are free and are the backstop; account-level S3 Block Public Access is
free and only ever tightens. Remove the budgets only when you are finished with
the account:

```powershell
aws budgets delete-budget --account-id 801356803040 --budget-name GateTime-ZeroSpend-NetCharges --profile gatetime
```

```powershell
aws budgets delete-budget --account-id 801356803040 --budget-name GateTime-Gross50-ExcludingCredits --profile gatetime
```
