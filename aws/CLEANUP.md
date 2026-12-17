# GateTime teardown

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

Nothing from A2–A7 exists yet. The `amplify`, `apigatewayv2`, `lambda`,
`dynamodb` and `logs` lines above are written in advance and will no-op until
those checkpoints run.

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
| `GateTimeDeployPolicy` versions v2–v6 | global | `aws iam delete-policy-version --policy-arn arn:aws:iam::801356803040:policy/GateTimeDeployPolicy --version-id <v> --profile gatetime` (v1 was deleted to stay under the five-version limit; the default version cannot be deleted) |

**To stop the endpoint without deleting it**, see `aws/EMERGENCY.md`:

```powershell
py -3.11 scripts\a3_kill_endpoint.py
```

Deleting the API takes its routes, integration and stage with it. The function,
bucket and artefacts are untouched, so `scripts/21_deploy_a3.py` rebuilds it.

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
