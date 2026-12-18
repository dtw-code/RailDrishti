"""A5 IAM - replace amplify:* with a narrow, separately attached policy.

Derived from the LIVE policy document, never from the repository's copy: that
is the A4 lesson, now a standing rule in CLAUDE.md.

Two changes, in this order:
  1. a NEW managed policy, GateTimeAmplifyHostingPolicy, holding only the
     Amplify actions A5 performs, scoped to this account's Amplify ARNs and
     gated on a Project=GateTime tag, plus a Deny on Amplify's billable and
     sensitive surfaces;
  2. GateTimeDeployPolicy v9 = the live v8 with the `amplify:*` statement
     REMOVED and nothing else touched.

A second policy rather than one larger document because v8 is already 5,418 of
the 6,144 characters a managed policy may hold, and the narrow grant does not
fit in the 726 that are left. It also makes the rollback cleaner: detach the
new policy and set v8 as default, and the role is exactly as it was.

  py -3.11 scripts\26_iam_a5_policy.py            # show the plan, change nothing
  py -3.11 scripts\26_iam_a5_policy.py --apply
  py -3.11 scripts\26_iam_a5_policy.py --rollback
  py -3.11 scripts\26_iam_a5_policy.py --verify
"""

from __future__ import annotations

import json
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

ACCOUNT = "801356803040"
REGION = "ap-southeast-2"
PROFILE = "gatetime"
DEPLOY_POLICY = f"arn:aws:iam::{ACCOUNT}:policy/GateTimeDeployPolicy"
AMPLIFY_POLICY_NAME = "GateTimeAmplifyHostingPolicy"
AMPLIFY_POLICY = f"arn:aws:iam::{ACCOUNT}:policy/{AMPLIFY_POLICY_NAME}"
ROLE_NAME = "GateTimeDeployRole"
ROLE = f"arn:aws:iam::{ACCOUNT}:role/{ROLE_NAME}"
BACKUP = ROOT / "aws" / "iam" / "backup"
DECLARED = ROOT / "aws" / "iam" / "gatetime-amplify-policy.json"

# IAM wildcards are not path-aware: "apps/*" matches an app, its branches and
# its jobs alike, so one ARN covers all three resource types. The region is
# wildcarded because DenyOutsideSydney already pins it, and the characters are
# worth more here than the repetition.
APPS = f"arn:aws:amplify:*:{ACCOUNT}:apps/*"
TAGGED = {"StringEquals": {"aws:RequestTag/Project": "GateTime"}}
OWNED = {"StringEquals": {"aws:ResourceTag/Project": "GateTime"}}

AMPLIFY_DOC = {
    "Version": "2012-10-17",
    "Statement": [
        # CreateApp has no resource type at all in the service authorization
        # reference, so a request tag is the only lever the service offers.
        # CreateBranch and TagResource ride along under the same condition:
        # all three may only create something that carries Project=GateTime.
        {"Sid": "CreateOnlyTaggedGateTimeResources", "Effect": "Allow",
         "Action": ["amplify:CreateApp", "amplify:CreateBranch",
                    "amplify:TagResource"],
         "Resource": "*", "Condition": TAGGED},
        # ListApps likewise has no resource type: it authorizes against "*" or
        # not at all. It is a read, and it is how the deploy finds its own app.
        {"Sid": "ListAppsToFindOurOwn", "Effect": "Allow",
         "Action": ["amplify:ListApps"], "Resource": "*"},
        # Everything else is scoped to this account's Amplify apps AND to the
        # tag: the role cannot read, deploy to or delete an app it did not
        # make. A branch carries its own tags, not the app's, so the deploy
        # tags the branch at creation -- otherwise CreateDeployment on it
        # would be denied by this very condition.
        {"Sid": "ManageOnlyGateTimeTaggedApps", "Effect": "Allow",
         "Action": ["amplify:GetApp", "amplify:DeleteApp",
                    "amplify:GetBranch"],
         "Resource": APPS, "Condition": OWNED},
        # These four cannot carry the tag condition, and the reason is the
        # same each time: the service authorizes them against a SUB-COLLECTION
        # that holds no tags, not against the tagged app or branch. Jobs
        # support no condition keys at all; ListBranches authorizes against
        # .../branches/*; CreateDeployment and StartDeployment against
        # .../branches/main/deployments/*. Each was found from the live
        # AccessDenied message, which names the resource the service actually
        # evaluated -- the documentation table says "branches*". They stay
        # scoped by ARN to this account's Amplify apps, which is every lever
        # the service leaves.
        {"Sid": "DeployToAndReadOurApps", "Effect": "Allow",
         "Action": ["amplify:ListBranches", "amplify:GetJob",
                    "amplify:CreateDeployment", "amplify:StartDeployment"],
         "Resource": APPS},
        # Defence in depth. UpdateApp is the one call that could turn a static
        # site into a WEB_COMPUTE app; UpdateBranch could switch builds back
        # on; the rest are Amplify's billable or outward-facing surfaces.
        {"Sid": "DenyAmplifyBillableAndSensitiveFeatures", "Effect": "Deny",
         "Action": ["amplify:UpdateApp", "amplify:UpdateBranch",
                    "amplify:StartJob", "amplify:CreateBackendEnvironment",
                    "amplify:CreateDomainAssociation",
                    "amplify:UpdateDomainAssociation",
                    "amplify:CreateWebHook", "amplify:AssociateWebACL",
                    "amplify:GenerateAccessLogs"],
         "Resource": "*"},
    ],
}

NEEDED = {
    "amplify:CreateApp": None,
    "amplify:CreateBranch": None,
    "amplify:TagResource": None,
    "amplify:ListApps": None,
    "amplify:GetApp": f"arn:aws:amplify:{REGION}:{ACCOUNT}:apps/abc123",
    "amplify:DeleteApp": f"arn:aws:amplify:{REGION}:{ACCOUNT}:apps/abc123",
    "amplify:ListBranches": f"arn:aws:amplify:{REGION}:{ACCOUNT}:apps/abc123",
    "amplify:GetBranch": f"arn:aws:amplify:{REGION}:{ACCOUNT}:apps/abc123/branches/main",
    "amplify:CreateDeployment": f"arn:aws:amplify:{REGION}:{ACCOUNT}:apps/abc123/branches/main",
    "amplify:StartDeployment": f"arn:aws:amplify:{REGION}:{ACCOUNT}:apps/abc123/branches/main",
    "amplify:GetJob": f"arn:aws:amplify:{REGION}:{ACCOUNT}:apps/abc123/branches/main/jobs/1",
}
MUST_STAY_DENIED = ["amplify:UpdateApp", "amplify:StartJob",
                    "amplify:CreateDomainAssociation",
                    "amplify:CreateBackendEnvironment",
                    "ec2:RunInstances", "rds:CreateDBInstance",
                    "budgets:ModifyBudget", "account:CloseAccount",
                    "iam:PutRolePolicy"]
# logs:DeleteLogGroup is deliberately NOT in that list. It is allowed, and was
# allowed under v8 too, by LogsWithShortRetention -- teardown needs it. It was
# in an earlier draft of this check, which failed: the expectation was wrong,
# not the policy.


def live(iam, arn):
    version = iam.get_policy(PolicyArn=arn)["Policy"]["DefaultVersionId"]
    doc = iam.get_policy_version(
        PolicyArn=arn, VersionId=version)["PolicyVersion"]["Document"]
    if isinstance(doc, str):
        doc = json.loads(urllib.parse.unquote(doc))
    return version, doc


def compact(doc) -> str:
    return json.dumps(doc, separators=(",", ":"))


def simulate(iam, label: str) -> int:
    ctx = [{"ContextKeyName": "aws:RequestedRegion",
            "ContextKeyValues": [REGION], "ContextKeyType": "string"},
           {"ContextKeyName": "aws:RequestTag/Project",
            "ContextKeyValues": ["GateTime"], "ContextKeyType": "string"},
           {"ContextKeyName": "aws:ResourceTag/Project",
            "ContextKeyValues": ["GateTime"], "ContextKeyType": "string"}]
    print(f"\n{label}")
    bad = 0
    for action, arn in NEEDED.items():
        kw = {"ResourceArns": [arn]} if arn else {}
        r = iam.simulate_principal_policy(
            PolicySourceArn=ROLE, ActionNames=[action],
            ContextEntries=ctx, **kw)["EvaluationResults"][0]
        bad += r["EvalDecision"] != "allowed"
        print(f"  [{'OK ' if r['EvalDecision'] == 'allowed' else 'BAD'}] "
              f"{action:28} {r['EvalDecision']}")
    for action in MUST_STAY_DENIED:
        r = iam.simulate_principal_policy(
            PolicySourceArn=ROLE, ActionNames=[action],
            ContextEntries=ctx)["EvaluationResults"][0]
        bad += r["EvalDecision"] == "allowed"
        print(f"  [{'OK ' if r['EvalDecision'] != 'allowed' else 'BAD'}] "
              f"{action:28} {r['EvalDecision']} (must not be allowed)")
    # the point of the narrowing: an Amplify app this project did not create
    r = iam.simulate_principal_policy(
        PolicySourceArn=ROLE, ActionNames=["amplify:DeleteApp"],
        ResourceArns=[f"arn:aws:amplify:{REGION}:{ACCOUNT}:apps/someoneelse"],
        ContextEntries=[ctx[0], {"ContextKeyName": "aws:ResourceTag/Project",
                                 "ContextKeyValues": ["Other"],
                                 "ContextKeyType": "string"}]
        )["EvaluationResults"][0]
    bad += r["EvalDecision"] == "allowed"
    print(f"  [{'OK ' if r['EvalDecision'] != 'allowed' else 'BAD'}] "
          f"{'DeleteApp on an untagged app':28} {r['EvalDecision']} "
          "(must not be allowed)")
    return bad


def main(argv: list[str]) -> int:
    import boto3

    apply = "--apply" in argv
    rollback = "--rollback" in argv
    verify = "--verify" in argv
    iam = boto3.Session(profile_name=PROFILE, region_name=REGION).client("iam")

    attached = {p["PolicyName"]: p["PolicyArn"] for p in iam.list_attached_role_policies(
        RoleName=ROLE_NAME)["AttachedPolicies"]}
    print(f"attached to {ROLE_NAME}: {sorted(attached)}")

    if verify:
        return 1 if simulate(iam, "the role, as it stands:") else 0

    version, doc = live(iam, DEPLOY_POLICY)
    sids = [s.get("Sid") for s in doc["Statement"]]
    print(f"GateTimeDeployPolicy live default: {version}, "
          f"{len(sids)} statements, {len(compact(doc))} of 6144 characters")

    if rollback:
        if AMPLIFY_POLICY_NAME in attached:
            iam.detach_role_policy(RoleName=ROLE_NAME, PolicyArn=AMPLIFY_POLICY)
            print(f"detached {AMPLIFY_POLICY_NAME}")
        versions = [(v["VersionId"], v["IsDefaultVersion"])
                    for v in iam.list_policy_versions(
                        PolicyArn=DEPLOY_POLICY)["Versions"]]
        target = next((v for v, d in versions if not d), None)
        if target:
            iam.set_default_policy_version(PolicyArn=DEPLOY_POLICY,
                                           VersionId=target)
            print(f"GateTimeDeployPolicy default set back to {target}")
        return 0

    # ---- snapshot what is live, before anything changes -------------------
    BACKUP.mkdir(parents=True, exist_ok=True)
    snap = BACKUP / f"GateTimeDeployPolicy-{version}-live.json"
    snap.write_text(json.dumps(doc, indent=2), "utf-8")
    print(f"live document snapshotted to {snap.relative_to(ROOT)}")

    if "FrontendHosting" not in sids:
        print("FrontendHosting is already gone from the live document.")
        narrowed = doc["Statement"]
    else:
        at = sids.index("FrontendHosting")
        removed = doc["Statement"][at]
        narrowed = doc["Statement"][:at] + doc["Statement"][at + 1:]
        print(f"\nremoving Allow FrontendHosting {removed['Action']}")

    before = [compact(s) for s in doc["Statement"]
              if s.get("Sid") != "FrontendHosting"]
    assert before == [compact(s) for s in narrowed], \
        "a statement other than FrontendHosting would change"
    print(f"{len(before)} statements byte-identical to live {version}:")
    for s in narrowed:
        print(f"  kept   {s['Effect']:6} {s.get('Sid')}")

    denies_live = {s.get("Sid") for s in doc["Statement"] if s["Effect"] == "Deny"}
    denies_new = {s.get("Sid") for s in narrowed if s["Effect"] == "Deny"}
    assert denies_live == denies_new, "a Deny statement would be lost"
    print(f"all {len(denies_live)} Deny statements preserved")

    new_deploy_doc = {"Version": doc["Version"], "Statement": narrowed}
    print(f"\nGateTimeDeployPolicy would become "
          f"{len(compact(new_deploy_doc))} of 6144 characters")
    print(f"{AMPLIFY_POLICY_NAME} would be "
          f"{len(compact(AMPLIFY_DOC))} of 6144 characters")
    assert len(compact(AMPLIFY_DOC)) <= 6144
    DECLARED.write_text(json.dumps(AMPLIFY_DOC, indent=2), "utf-8")
    print(f"declared at {DECLARED.relative_to(ROOT)}")
    for s in AMPLIFY_DOC["Statement"]:
        res = s["Resource"]
        print(f"  {s['Effect']:6} {s['Sid']}: "
              f"{', '.join(a.split(':')[1] for a in s['Action'])}")
        print(f"         on {res}"
              + (f"  when {json.dumps(s['Condition'])}" if s.get("Condition")
                 else ""))

    if not apply:
        print("\nnot applied. Re-run with --apply.")
        return 0

    # ---- 1. the Amplify policy, attached first ---------------------------
    try:
        _, existing = live(iam, AMPLIFY_POLICY)
        if compact(existing) != compact(AMPLIFY_DOC):
            iam.create_policy_version(PolicyArn=AMPLIFY_POLICY,
                                      PolicyDocument=compact(AMPLIFY_DOC),
                                      SetAsDefault=True)
            print(f"updated {AMPLIFY_POLICY_NAME}")
        else:
            print(f"{AMPLIFY_POLICY_NAME} already matches")
    except iam.exceptions.NoSuchEntityException:
        iam.create_policy(PolicyName=AMPLIFY_POLICY_NAME,
                          PolicyDocument=compact(AMPLIFY_DOC),
                          Description="A5: Amplify Hosting, narrowed from "
                                      "amplify:* to the operations the deploy "
                                      "and its teardown actually perform.",
                          Tags=[{"Key": "Project", "Value": "GateTime"}])
        print(f"created {AMPLIFY_POLICY_NAME}")
    if AMPLIFY_POLICY_NAME not in attached:
        iam.attach_role_policy(RoleName=ROLE_NAME, PolicyArn=AMPLIFY_POLICY)
        print(f"attached {AMPLIFY_POLICY_NAME} to {ROLE_NAME}")

    # ---- 2. the deploy policy, with amplify:* taken out ------------------
    if "FrontendHosting" in sids:
        versions = iam.list_policy_versions(PolicyArn=DEPLOY_POLICY)["Versions"]
        if len(versions) >= 5:
            oldest = [v["VersionId"] for v in versions
                      if not v["IsDefaultVersion"]][-1]
            iam.delete_policy_version(PolicyArn=DEPLOY_POLICY, VersionId=oldest)
            print(f"deleted oldest non-default version {oldest} to make room")
        created = iam.create_policy_version(
            PolicyArn=DEPLOY_POLICY, PolicyDocument=compact(new_deploy_doc),
            SetAsDefault=True)["PolicyVersion"]["VersionId"]
        print(f"created {created} as default; {version} retained for rollback")

    # ---- 3. verify against what is live, not against intent --------------
    now_v, now_doc = live(iam, DEPLOY_POLICY)
    assert now_doc["Statement"] == narrowed, "live document is not what was sent"
    def actions_of(st):
        raw = st.get("Action", st.get("NotAction", []))
        return raw if isinstance(raw, list) else [raw]
    # Only Allow statements: DenyOutsideSydney legitimately names amplify:*
    # among the services it denies outside the region, and that must stay.
    assert not any(a.startswith("amplify") for st in now_doc["Statement"]
                   if st["Effect"] == "Allow"
                   for a in actions_of(st)), "an amplify grant remains"
    print(f"\nGateTimeDeployPolicy re-read at {now_v}: no amplify action remains")
    _, now_amp = live(iam, AMPLIFY_POLICY)
    assert compact(now_amp) == compact(AMPLIFY_DOC)
    print(f"{AMPLIFY_POLICY_NAME} re-read and matches what was sent")

    bad = simulate(iam, "the role, after the change:")
    print("\nOK" if not bad else f"\nFAILED: {bad} unexpected decision(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
