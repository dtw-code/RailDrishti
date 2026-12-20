# R2 — pre-deployment report

Prepared 19 Dec 2026. Every figure below was read live from the account
immediately before writing, not copied from the repository. Read-only calls
only; nothing was created, changed or deleted to produce this.

**Nothing has been deployed. This report asks for a decision.**

---

## 1. Authentication

| | |
| --- | --- |
| Account | `801356803040` ("New Project", ACTIVE, created 17 Dec 2026) |
| This session acts as | `arn:aws:sts::801356803040:assumed-role/AccountFullAccessRole/…` |
| The deploy will act as | `arn:aws:iam::801356803040:role/GateTimeDeployRole` |
| That role is assumable by | `AccountFullAccessRole` only, and nothing else |
| Last used | 18 Dec 2026, ap-southeast-2 |
| Max session | 3600 s |

No root credentials are involved. The deploy script assumes the scoped role
through the `gatetime` profile; it does not run with this session's identity.

## 2. Account plan and credits

| | |
| --- | --- |
| Plan | **FREE**, ACTIVE |
| Remaining credits | **USD 159.87** |
| Credits expire | 17 Jun 2027 |
| Month-to-date actual spend | **USD 0.111** (from Budgets) |

**One thing I cannot tell you.** There is no API for the *starting* credit
balance, so I cannot compute how much of the original grant has been used, and
therefore cannot confirm the project is still inside the "under $10 of
credits" rule. $159.87 remains; whether that is $40 spent or $0 spent depends
on a figure only the Billing console shows. Worth a look before approving —
and it is the one number in this report I am not able to verify for you.

Note the distinction the project insists on: credits are applied to a bill
*after* charges are incurred. They are not a spending cap, and neither is any
budget below.

## 3. Active budgets

| name | limit | actual | status |
| --- | --- | --- | --- |
| `GateTime-Gross50-ExcludingCredits` | $20.00 | $0.111 | HEALTHY |
| `GateTime-ZeroSpend-NetCharges` | $0.01 | $0.111 | HEALTHY |

Two observations, neither blocking:

- **The second budget is already over its limit** and still reports HEALTHY.
  That is correct behaviour and worth restating: a budget is an alerting
  threshold. It stops nothing. No deny action exists at $1 or anywhere else,
  by the project's own instruction.
- **`GateTime-Gross50-ExcludingCredits` does not exclude credits.** Its live
  `CostTypes` carry `IncludeCredit: true`, identical to the other budget —
  which is why both report the same $0.111. The name promises a gross figure
  the budget is not measuring, and its limit is $20 rather than the $50 the
  name implies. Nothing is at risk today, but the account currently has **no**
  gross-spend alarm, so the day credits run out there is no early warning
  distinct from the net one. Fixing it is a budget change, out of R2's scope;
  flagging it here so it is a decision rather than an oversight.

## 4. IAM — what the deploy role may do

Two managed policies, read live, no inline policies.

**`GateTimeAmplifyHostingPolicy` (v4)** — relevant statements:

- `CreateApp` / `CreateBranch` / `TagResource`, only when the request carries
  `Project=GateTime`
- `GetApp` / `GetBranch` / `DeleteApp`, only on `Project=GateTime` resources
- `ListBranches`, `GetJob`, **`CreateDeployment`, `StartDeployment`**
- **Explicit Deny** on `UpdateApp`, `UpdateBranch`, `StartJob`,
  `CreateBackendEnvironment`, `CreateDomainAssociation`, `CreateWebHook`,
  `AssociateWebACL`, `GenerateAccessLogs`

**`GateTimeDeployPolicy` (v9)** adds the Lambda/API-Gateway/DynamoDB/S3/logs
permissions used by earlier checkpoints, plus explicit denies on EC2, RDS,
SageMaker, EKS and the rest of the expensive estate, on SNS SMS and paid
messaging, on Marketplace and Support purchases, on account and billing
changes including `freetier:*Upgrade*`, on IAM privilege escalation, and on
any region but ap-southeast-2.

**No IAM change is required for R2.** The two permissions it needs,
`CreateDeployment` and `StartDeployment`, are already granted, and were
exercised successfully by the deployment at 09:46 UTC today.

**One consequence to be aware of:** `amplify:UpdateApp` is denied, so the
app's `customRules` and `customHeaders` are fixed at creation. If
`aws/amplify/app.json` ever changes those, the change is silently ignored on
the live app. R2 does not change them — only the `files` list changed, which
the deploy script reads directly.

## 5. What R2 actually does

**It creates no resources.** Both already exist:

| resource | state | R2's effect |
| --- | --- | --- |
| Amplify app `gatetime-web` (`d2vbo4qpzl7vgt`) | exists, created 18 Dec | reused |
| Branch `main` (PRODUCTION, auto-build off) | exists, last deploy 19 Dec 09:46 UTC, SUCCEED | reused |
| HTTP API `kh1qigfraj` CORS allow-list | already contains `https://main.d2vbo4qpzl7vgt.amplifyapp.com` | unchanged |

So R2 is: upload eight files to an existing branch, start a deployment job,
wait for it to report SUCCEED. No build runs — the app is platform `WEB` with
`enableAutoBuild: false` and there is no buildSpec, so no build compute is
ever billed.

The eight files, as the manifest declares them:

```
index.html        30,062      app.js       24,756      v3.js        11,558
styles.css        56,743      query.js      3,591      views.js     32,251
hero-train.avif   30,440      config.js     1,041
TOTAL            190,442 B    (9,558 under the asserted 200,000 limit)
```

`hero-train.avif` is new at R1 and is the eighth file. That needed no
checkpoint change: A5 derives the bundle from this manifest rather than
hard-coding seven files.

## 6. Cost

| | |
| --- | --- |
| Deployment cost | **$0.00.** No build minutes: manual deploy, no build step. |
| Storage | 190 KB. Amplify's free allowance is 5 GB; this is 0.004% of it. |
| Data served | 190 KB per cold visit, less with caching. Free allowance 15 GB/month ≈ 78,000 full loads. |
| Requests | Hosting requests are not separately billed on this plan. |
| Estimated monthly cost at demo traffic | **$0.00**, inside the free allowance by three orders of magnitude. |
| Change from today | **None.** The app is already deployed and already serving; R2 replaces its files. |

The marginal cost of R2 over the current state is **zero**: the same app, the
same branch, 190 KB instead of 169 KB.

## 7. Cost-overrun scenarios

| scenario | plausible? | effect | guard |
| --- | --- | --- | --- |
| A deployment triggers a build | No | — | `enableAutoBuild: false`, no buildSpec, `StartJob` denied |
| Auto-build fires on a git push | No | — | no Git provider is connected to the app |
| A custom domain adds cost | No | — | `CreateDomainAssociation` denied |
| WAF attached to the app | No | — | `AssociateWebACL` denied |
| Access logs generated | No | — | `GenerateAccessLogs` denied |
| Traffic exceeds 15 GB/month | Would need ~78,000 full page loads | overage billed per GB | credits absorb it; the $0.01 budget alerts first |
| Someone scrapes the site in a loop | Possible | data-transfer overage | no rate limit on Amplify Hosting — **this is the only real exposure**, and it is bounded by $159.87 of credits and the budget alert |
| The API behind it is hammered | Possible | Lambda + gateway cost | API Gateway throttling and Lambda reserved concurrency are already set (A3/A4) |

The honest summary: the realistic worst case is a data-transfer overage from
abnormal traffic, with no hard stop in front of it. Nothing in R2 changes that
exposure, because the site is already public.

## 8. A defect found while preparing this

`scripts/28_verify_a5.py` decoded **every** bundle file as UTF-8 — both when
comparing the served file to the repository and when scanning for
credential-shaped strings. The AVIF would have raised `UnicodeDecodeError` and
taken the whole verification down on a file it has nothing to say about.

Fixed before this report was written: the fetch returns text where the body is
text and bytes where it is not, images are compared byte for byte, and the
credential scan reads only the text files. Verification is a guardrail, so
this needed no approval.

Had R2 run first, the deployment would have succeeded and the verification
would have crashed afterwards, which is the worse order to discover it in.

## 9. Still unverified until it is live

- **The AVIF's `Content-Type`.** Amplify infers it from the extension and
  should send `image/avif`. The verify script compares bytes, not headers, so
  it would not catch a wrong type. I will check it by hand after deploying.
- Everything else in §1–§7 of `REDESIGN.md` was checked locally; the hosted
  copy is what `28_verify_a5.py` exists to confirm.

## 10. Cleanup

Already recorded in `DEPLOYMENT.md` §9 and unchanged by R2:

```powershell
aws amplify delete-app --app-id d2vbo4qpzl7vgt --profile gatetime --region ap-southeast-2
```

That removes the app, its branch and every deployment. To reverse only the
CORS entry, remove `https://main.d2vbo4qpzl7vgt.amplifyapp.com` from the HTTP
API's `AllowOrigins` — but note the deploy script derives that list from what
is **live**, never from this repository.

R2 adds no resource, so it adds no teardown step.

## 11. Rollback

The previous bundle is `d7685b0` in git. Rolling back is a checkout of that
tree's `web/` and a re-run of the deploy script — the same path forward, run
backwards. There is no Amplify-side rollback on a manual-deploy app.

---

## What I am asking for

Approval to run, in order:

```powershell
.\.venv\Scripts\python.exe scripts\25_deploy_a5.py --dry-run
```

```powershell
.\.venv\Scripts\python.exe scripts\25_deploy_a5.py
```

```powershell
.\.venv\Scripts\python.exe scripts\28_verify_a5.py
```

Expected outcome: eight files uploaded, one deployment job reporting SUCCEED,
no resource created, no IAM change, no cost. Then the hosted site stops being
the old four-tab page and becomes the redesign.

---

# R2 amended — 20 Dec 2026

Supersedes the figures above, which predated seven commits. Approval to
deploy the frontend was given by the owner on 20 Dec.

## 1. Authentication

`arn:aws:sts::801356803040:assumed-role/AccountFullAccessRole/...` for the
read-only checks; the deploy itself assumes
`arn:aws:sts::801356803040:assumed-role/GateTimeDeployRole/gatetime-a5-deploy`,
confirmed in the dry run. No root credentials. No long-lived keys.

## 2. Account and credits

Account `801356803040`, Free Plan. Credits stood at **USD 159.87**, expiring
2027-06-17, when last read on 19 Dec. No AWS API exposes the credit balance,
so that figure cannot be re-confirmed from the CLI today — it is carried
forward, not re-measured, and this deployment cannot move it much (see §6).

## 3. Budgets

| budget | limit | actual | credits counted |
| --- | --- | --- | --- |
| `GateTime-Gross50-ExcludingCredits` | $20.00 | $0.132 | excluded |
| `GateTime-ZeroSpend-NetCharges` | $0.01 | $0.132 | excluded |

Month-to-date unblended spend is **USD -0.0000000053**, i.e. zero to rounding.
Both budgets now report `IncludeCredit: false`; the earlier report recorded the
gross budget as `true`, so that duplication no longer stands. Neither budget
prevents a charge — they alert.

## 4. IAM

`GateTimeDeployPolicy` governs the deploy role: every region but
ap-southeast-2 denied, EC2/RDS/SageMaker denied, SNS SMS denied, Marketplace
denied, `iam:CreateRole` denied. `GateTimeAmplifyHostingPolicy` allows
`CreateDeployment` and `StartDeployment` and **denies `amplify:UpdateApp`** —
so this deployment cannot alter the app's settings, only publish files.

## 5. What R2 does

One action: upload eight files to the existing Amplify app
`d2vbo4qpzl7vgt` / `gatetime-web`, branch `main` (manual deploy, platform WEB,
`enableBranchAutoBuild: false`). **No resource is created.** The branch was
last deployed 2026-12-19T09:46:27Z; CORS already allows the origin, so
`--cors-only` work is not needed.

Dry run, 20 Dec:

| file | bytes |
| --- | --- |
| index.html | 31,118 |
| styles.css | 37,234 |
| app.js | 40,412 |
| query.js | 4,844 |
| config.js | 1,041 |
| v3.js | 12,137 |
| views.js | 26,395 |
| hero-train.avif | 30,440 |
| **total** | **183,621** (16,379 under the 200,000 limit) |

What ships that is not live today: the RailDrishti rename, station fields open
to all 9,923 stations, off-corridor routing to `/recommend`, the recent record
on the cards, plain-language copy, colour, the deadline-date model with the
boarding day derived from `/legs`, and ordering by strength of evidence.

## 6. Cost

Amplify hosting: storage and transfer on ~184 KB. At Amplify's $0.023/GB
stored and $0.15/GB served, a thousand page views is about **$0.03**.
Expected monthly cost: **under $0.10**. The deploy itself is free.

## 7. Overrun scenarios

| scenario | effect | bound |
| --- | --- | --- |
| traffic spike | transfer cost rises linearly | 1 GB served ≈ $0.15; 10,000 views ≈ 1.8 GB |
| a loop re-requesting the API | Lambda + gateway cost, not Amplify | gateway throttling is set; Lambda has reserved concurrency |
| repeated redeploys | each stores a new version | versions are small; no lifecycle issue at this size |

Nothing here can create a NAT gateway, an EC2 instance or an RDS instance:
the deploy policy denies them outright.

## 8. Cleanup

    aws amplify delete-app --app-id d2vbo4qpzl7vgt \
      --region ap-southeast-2 --profile gatetime

Rollback without deleting: redeploy the previous commit's `web/` with
`scripts/25_deploy_a5.py`. The prior version stays reachable in git at
`48de309`.

## 9. Not verified until live

- the AVIF's `Content-Type` — `28_verify_a5.py` compares bytes, not headers;
- real-device rendering beyond the 375 px and desktop widths checked locally.

## 10. Known and NOT addressed by this deployment

**The backend dataset is frozen at 2026-12-18.** Deploying the frontend does
not change that. See the refresh plan reported alongside this deployment.
