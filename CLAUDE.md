# RailDrishti — project instructions

Train-delay risk assessment against a personal deadline, Lucknow → Delhi
corridor. See `PLAN.md` for the full plan, evidence and checkpoint history.

---

<!-- BEGIN RailDrishti financial and security restrictions -->

## Financial and security restrictions (binding, all sessions)

These were set by the project owner on 18 Dec 2026 and apply to every future
session. They are not defaults to be re-derived or relaxed.

### Spending

1. **Never claim a budget is a hard spending cap.** AWS Budgets are
   *monitoring and alerting*. Credits are applied to a bill **after** charges
   are incurred, cover only credit-eligible services, and expire. No budget
   prevents a charge by itself.
2. **Keep initial development and deployment under $10 of AWS credits.**
3. **Do not upgrade the AWS account** from Free Plan to Paid Plan under any
   circumstances, and do not take any action whose effect is an upgrade.
4. **Never use root credentials.** Never grant the coding agent unrestricted
   administrator permissions. Least privilege only.
5. **Derive every IAM change from the live policy**, never from a copy in
   this repository — the two have drifted before, and a retyped policy silently
   dropped permissions and denies. Assert the rebuilt document statement by
   statement before applying it, and keep the previous version as a verified
   rollback target.
6. **No $1 automatic deny-budget.** $1 is an early-warning alert threshold
   only — a deny action there would break a working demo.

### Never create

- NAT Gateways (~$32/month, not free-tier)
- EC2 instances
- RDS instances
- SNS **SMS** notifications (per-message cost, no free tier) — use **SES**
- Paid subscriptions or Marketplace products
- Scheduled jobs beyond those the plan justifies
- Demonstration or sample resources unrelated to RailDrishti, including anything
  the AWS Agent Toolkit setup documentation suggests building as a first test

### Always apply when creating resources

| resource | required limit |
| --- | --- |
| Lambda | reserved concurrency cap (do not leave unreserved) |
| API Gateway | throttling: burst and rate limits set explicitly |
| DynamoDB | on-demand with TTL enabled; or capped provisioned throughput |
| CloudWatch Logs | short retention (7 days), never "Never expire" |
| S3 | lifecycle policy; no public access |

### Regions

- **Application deployment region** and the **Agent Toolkit endpoint region**
  are different things and must not be conflated.
- The AWS Agent Toolkit control plane is **us-east-1 only**. That is the
  toolkit's own service, not where RailDrishti runs.
- RailDrishti's application region is recorded in `PLAN.md` §8. Do not change it
  without checking service availability in the target region first.

### Process

- **Ask for explicit approval before deploying application resources.** Setup,
  verification and guardrails do not need it; creating billable resources does.
- Before any deployment, produce the pre-deployment report: authentication
  status, account plan and remaining credits, active budgets, IAM permissions,
  proposed resources, estimated deployment and monthly cost, cost-overrun
  scenarios, and the cleanup procedure.
- Every resource created must be recorded with its teardown command, so
  cleanup never depends on memory.
- Prefer read-only AWS calls. Treat any write as requiring justification.

<!-- END RailDrishti financial and security restrictions -->

---

## Engineering conventions

- **Both prediction engines are frozen** as of checkpoint T2.4. Do not reopen
  model experimentation. LightGBM remains as ablation evidence only and does
  not serve predictions.
- **Do not expand the corridor geography** (`gatetime/config.py` waypoints)
  without being asked; it forces a weather re-pull.
- **Leak-free history is non-negotiable.** A historical record counts as known
  only once the journey has *actually completed* — never filter on start date.
  This defect was found twice, in both tiers.
- **A warning never changes a number.** Fog and congestion are contextual only;
  they earned no validated numerical adjustment at any horizon.
- Work in checkpoints. Each gets a script under `scripts/`, runs its own
  assertions, and is committed only when green.
- Run the full regression suite (`scripts/00`, `11`–`16`) before committing a
  change that touches `gatetime/` or `api/`.
- API contract is **v2** and frozen; `contract_version` ships in every
  response.
