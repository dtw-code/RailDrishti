# D1 — pre-deployment report

Prepared 20 Dec 2026. Every figure below was read live from the account
immediately before writing, with read-only calls. Nothing was created, changed
or deleted to produce it.

**Nothing has been deployed. This report asks for a decision.**

What D1 would ship: the plain-language error messages and the removal of the
station dropdown, committed at `4519716`. Those changes are in **both** halves
of the system — the engines and API (`api/`, `gatetime/`) and the frontend
(`web/`) — so shipping them means two deployments, not one.

---

## 1. Authentication

| | |
| --- | --- |
| Account | `801356803040`, plan FREE, ACTIVE |
| This session acts as | `arn:aws:sts::801356803040:assumed-role/AccountFullAccessRole/…` |
| The deploy would act as | `arn:aws:iam::801356803040:role/GateTimeDeployRole` |
| Attached policies | `GateTimeDeployPolicy` (v9), `GateTimeAmplifyHostingPolicy` |

No root credentials are involved and no access key is on disk. The deploy
scripts assume the scoped role through the `gatetime` profile and refuse to run
as anything else — `19_deploy_a2.py` aborts if `GateTimeDeployRole` is not in
the caller ARN.

## 2. Account plan and credits

| | |
| --- | --- |
| Plan | **FREE**, ACTIVE — no upgrade, and none proposed |
| Remaining credits | **USD 159.868** |
| Credits expire | 17 Jun 2027 |
| Month-to-date actual spend | **USD 0.132** |

Spend has moved **$0.111 → $0.132** since the R2 report on 19 Dec: 2.1 cents
across a day that included a deployment and two refresh runs.

The limit I could not verify at R2 I still cannot: there is no API for the
*starting* credit balance, so I cannot tell you how much of the original grant
has been consumed, and therefore cannot confirm from here that the project is
inside CLAUDE.md's "under $10 of credits" rule. $159.868 remains. Only the
Billing console shows the other half of that sum.

## 3. Active budgets — one thing improved since R2

| name | limit | actual | includes credits | status |
| --- | --- | --- | --- | --- |
| `GateTime-Gross50-ExcludingCredits` | $20.00 | $0.132 | **false** | HEALTHY |
| `GateTime-ZeroSpend-NetCharges` | $0.01 | $0.132 | **false** | HEALTHY |

**R2's finding is fixed.** That report flagged that the budget named
"ExcludingCredits" carried `IncludeCredit: true` and so was not measuring what
its name promised. Read live today, **both** budgets now have
`IncludeCredit: false`. The account has a gross-spend alarm again.

Restating what has not changed, because it is the project's own rule: a budget
is an alerting threshold and stops nothing. `GateTime-ZeroSpend-NetCharges` is
at 13× its $0.01 limit and correctly still reports HEALTHY. There is no deny
action at $1 or anywhere else, by instruction.

## 4. IAM — what the deploy role may do

`GateTimeDeployPolicy` **v9**, read live. Seventeen statements:

**Allow** — `ServerlessCompute` (this is the one that carries
`lambda:UpdateFunctionCode`), `HttpApiCreateTaggedOnly`, `HttpApiRead`,
`HttpApiManageSubResources`, `DynamoOnDemandOnly`, `ArtefactStorage`,
`LogsWithShortRetention`, `PassRoleToLambdaOnly`, `ReadOnlyCostVisibility`.

**Deny** — `DenyApiGatewayEverythingButHttpApis`,
`DenyApiGatewayBillableAndSensitiveFeatures`, `DenyExpensiveInfrastructure`,
`DenySmsAndPaidMessaging`, `DenyMarketplaceAndSupportPurchases`,
`DenyAccountAndBillingChanges`, `DenyIamPrivilegeEscalation`,
`DenyOutsideSydney`.

**No IAM change is required for D1.** Both permissions it needs —
`lambda:UpdateFunctionCode` and Amplify's `CreateDeployment` /
`StartDeployment` — are already granted and were both exercised successfully on
19 Dec. Nothing in this deployment adds a resource type, so nothing needs a new
grant.

## 5. What is live right now

| resource | live state |
| --- | --- |
| Lambda `gatetime-api` | python3.12, 1769 MB, **15 s** timeout, 64,510,489 B zip, handler `api.main.handler`, Active / Successful, last modified **19 Dec 09:24 UTC** |
| Reserved concurrency | **none set** — see §6 |
| HTTP API `kh1qigfraj` | CORS allows the two Vite dev origins plus `https://main.d2vbo4qpzl7vgt.amplifyapp.com` |
| Amplify `gatetime-web` (`d2vbo4qpzl7vgt`) | platform `WEB`, auto-build **off** |
| DynamoDB `gatetime-cache` | ACTIVE, on-demand, **0 items, 0 bytes**, capped 10 read / 10 write |
| CloudWatch Logs | `/aws/lambda/gatetime-api`, **7-day** retention, 128 KB stored |

## 6. A correction to the README, found by reading the account

The README claimed the function runs with **reserved concurrency 5**. It does
not. `GetFunctionConcurrency` returns empty: the live function is
**unreserved**.

This is not drift — it is working as designed and was recorded in
`UPGRADE.md` §4.1, but the README restated it wrongly. `19_deploy_a2.py`
attempts `ReservedConcurrentExecutions=5` on every deploy and **expects to be
refused**, because AWS rejects any reservation that would leave fewer than 10
unreserved and this account's total concurrency is 10. The script makes the
attempt anyway and records the outcome rather than assuming it, so that the cap
stands the day the ceiling is raised.

The real bound is therefore the **account ceiling of 10**, which cannot be
exceeded, plus the gateway's 5 rps / burst 5. The README is corrected in this
change.

## 7. What D1 would actually do

### 7a. Lambda — the API and engine changes

1. Sync the changed `api/` and `gatetime/` sources into `build/pkg/` (the
   vendored dependency tree already on disk; both `api/main.py` and
   `gatetime/reliability.py` currently differ from it).
2. Rebuild `build/gatetime-api.zip` with `scripts/a2_build_zip.py`, which
   writes every entry's POSIX mode explicitly (0644, or 0755 for shared
   objects) rather than relying on the host filesystem.
3. `s3:PutObject` the zip, then `lambda:UpdateFunctionCode` from S3.

**Creates nothing.** Same function, same memory, same timeout, same role, same
log group. Only the code bytes change.

### 7b. Amplify — the frontend changes

Upload `web/` to the existing app and branch and start a deployment. **Creates
nothing**: the app, the branch and the CORS entry all already exist. No build
runs — platform `WEB`, auto-build off, no buildSpec — so no build compute is
billed.

The bundle is 9 files now, not 8: `web/styles.css` gained the station-hint and
stepper rules, and the file list in `aws/amplify/app.json` is what A5 reads, so
it stays authoritative.

## 8. Cost

| | |
| --- | --- |
| Lambda deployment | **$0.00.** `UpdateFunctionCode` is not billed. |
| S3 | one 64 MB object replaced in place; **< $0.01/month** at $0.023/GB-month |
| Amplify deployment | **$0.00.** No build minutes, because there is no build. |
| Amplify storage / transfer | 190 KB stored, 190 KB per cold visit, at ~$0.15/GB served |
| DynamoDB | unchanged, 0 items |
| **Estimated monthly cost at demo traffic** | **under $0.01**, settled against the $159.87 credit balance |
| **Marginal cost over the current state** | **effectively zero** — the same resources, different bytes |

## 9. Cost-overrun scenarios

| scenario | what bounds it |
| --- | --- |
| Someone scripts the public endpoint | Gateway throttle 5 rps / burst 5; account concurrency ceiling 10; DynamoDB capped at 10 read / 10 write units. A throttle bounds a **rate**, not a total — sustained traffic still draws credit. |
| A cold start loops or hangs | 15 s timeout, hard. Worst case is 15 s × 10 concurrent. |
| Log volume explodes | 7-day retention; API Gateway access logging is off, so logging does not scale with request count. |
| The new zip is bigger | It is not: same dependency tree, a few hundred bytes of changed source. Unzipped limit is 250 MB; the package is 64 MB. |
| The refresh writes more | Unchanged by D1. Retention prunes; the workflow validates before uploading. |
| Credits run out | Both budgets now exclude credits, so the gross alarm works again. Neither stops a charge. |

## 10. The real risk here is not money — it is the cold start

U4 measured a cold billed invocation at **9 763 ms against a 15 s timeout**,
after the 8-worker parallel artefact download brought it down from 11 991 ms.
Headroom is **5.2 s**, and peak memory was **1 041 MB** of 1 769 MB, rising to
**1 181 MB** during a refresh.

D1 changes no artefact, no download path and no data volume — only message
strings and frontend files — so none of those figures should move. That is a
prediction, and §12 is how it gets checked rather than assumed. It is the same
assumption that went wrong before: the U4 pre-deployment report estimated peak
memory from a developer machine at 394 MB and the deployed figure was 2.6× that,
because nobody measured a cold start until it was live.

## 11. Rollback

| | |
| --- | --- |
| Lambda | The previous zip is `deploy/gatetime-api.zip` (18 Dec, 64,448,816 B) and the current one is `build/gatetime-api.zip` (19 Dec, 64,510,489 B, byte-identical to what is live). Re-upload and `UpdateFunctionCode` to return. |
| Amplify | Re-deploy the previous `web/` from git (`git checkout 0bf9f8b -- web/`), same script. |
| Code | Both changes are one commit, `4519716`. `git revert` undoes them together. |

## 12. How it gets verified, after

1. `scripts/28_verify_a5.py` — the served page is the one that was uploaded.
2. All eleven routes answer 200, with their response times.
3. `/coverage` reports the artefact version, confirming the function still
   hydrates after the code change.
4. The cold start and peak memory read from the function's own `REPORT` line,
   not from a client — the figure §10 says should not move.
5. The actual user-visible outcome: `HWH → BBHL` on the live site returns the
   new sentence and not "recent index".

## 13. Teardown

Unchanged by D1, and already recorded: `aws/CLEANUP.md` for the ordered
procedure, `aws/EMERGENCY.md` for taking the public endpoint down. No resource
is created here, so the teardown list does not grow.

---

## The decision

D1 creates no AWS resource, needs no IAM change, adds no resource type, and
costs effectively nothing. It replaces the code bytes in one Lambda and the
files on one Amplify branch.

**Approval is requested for both halves — 7a and 7b.**
