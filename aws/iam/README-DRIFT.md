# IAM policy copies in this repository — read this before changing any of them

`CLAUDE.md`: *"Derive every IAM change from the live policy, never from a copy
in this repository — the two have drifted before, and a retyped policy
silently dropped permissions and denies."*

They had drifted again, and it was found on 19 Dec 2026 while preparing the
consolidated U4 report.

## What the drift was

`gatetime-deploy-policy.json` carried an 18th statement that the live
`GateTimeDeployPolicy` **v9** does not have:

```json
{ "Sid": "FrontendHosting", "Effect": "Allow",
  "Action": ["amplify:*"], "Resource": "*" }
```

Live, Amplify permissions live in a **separate, far tighter** policy,
`GateTimeAmplifyHostingPolicy` v4, which

- allows `CreateApp` / `CreateBranch` / `TagResource` only under
  `aws:RequestTag/Project = GateTime`;
- allows management only on resources tagged `Project = GateTime`;
- and explicitly **denies** `amplify:UpdateApp`, `UpdateBranch`, `StartJob`,
  `CreateBackendEnvironment`, `CreateDomainAssociation`,
  `UpdateDomainAssociation`, `CreateWebHook`, `AssociateWebACL` and
  `GenerateAccessLogs`.

That deny is load-bearing. `aws/amplify/app.json` relies on it by name:
`UpdateApp` is the call that could switch the app's platform from `WEB` to
`WEB_COMPUTE` after the fact and start billing SSR compute.

So the stale working copy was **more permissive than live**, in exactly the
area the guardrails were written to cover. Rebuilding the live policy from it
would have been a least-privilege regression. (An explicit Deny in a sibling
policy still wins in IAM evaluation, so the most dangerous calls would have
stayed blocked — but `amplify:*` on `*` would have restored, among others,
`CreateApp` without the tag condition and `DeleteApp` on untagged apps.)

## What was done

- `gatetime-deploy-policy.json` is now a verbatim copy of live **v9**
  (17 statements), read from IAM on 19 Dec 2026.
- The stale copy is kept as
  `backup/GateTimeDeployPolicy-repo-pre-u4-drift.json`, so the drift itself
  stays auditable.
- **Nothing in AWS was changed.** This was a repository correction only.

## Two standing facts about these policies

1. **`GateTimeDeployPolicy` is at the IAM version cap.** It holds five
   versions — v4, v5, v6, v8, v9 — and IAM allows a maximum of five per
   managed policy. The next `CreatePolicyVersion` **fails** until an old
   version is deleted. Nothing in U4 needs a new version (see below), but a
   change forced mid-deployment would hit this, so delete the oldest
   non-default version *before* starting, not during.
2. **The deploy role cannot change IAM, by design.** `DenyIamPrivilegeEscalation`
   denies `CreateRole`, `AttachRolePolicy`, `PutRolePolicy`,
   `CreatePolicyVersion`, `SetDefaultPolicyVersion` and
   `UpdateAssumeRolePolicy`. The OIDC provider and the refresh role are
   therefore created by the account sign-in role, never by the deploy role.

## U4 needs no change to either policy

Verified statement by statement against live v9 and Amplify v4:

| U4 step | permitted by |
| --- | --- |
| Create 7 API Gateway routes | `HttpApiManageSubResources` (`apigateway:POST` on `/apis/*`) |
| Upload artefacts to `s3://gatetime-*` | `ArtefactStorage` |
| Update the Lambda's code | `ServerlessCompute` (`lambda:UpdateFunctionCode`) |
| Set reserved concurrency | `ServerlessCompute` (`lambda:PutFunctionConcurrency`) |
| Deploy the frontend | Amplify v4 (`CreateDeployment`, `StartDeployment`) |

The only genuinely new IAM in U4 — the GitHub OIDC provider and
`GateTimeRefreshRole` — is created by the sign-in role and is a *new* policy,
not a new version of an existing one, so the version cap does not apply to it.
