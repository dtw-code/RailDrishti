"""A5 deployment - host web/ on Amplify and let that origin through CORS.

Reads aws/amplify/app.json, so the checkpoint and the deployment cannot
disagree. Idempotent: an existing app and branch are reused, and a redeploy
only uploads the files again.

Two resources change, both recorded with their teardown in app.json:
  1. an Amplify app + branch (manual deploy, no Git provider, no build)
  2. the HTTP API's CORS AllowOrigins, which gains exactly the Amplify origin

  py -3.11 scripts\25_deploy_a5.py [--dry-run] [--cors-only]
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

APP = json.loads((ROOT / "aws" / "amplify" / "app.json").read_text("utf-8"))
GATEWAY = json.loads((ROOT / "aws" / "apigw" / "http-api.json").read_text("utf-8"))
WEB = ROOT / "web"
NAME = APP["name"]
BRANCH = APP["branch"]["name"]
API_ID = "kh1qigfraj"
ACCOUNT = "801356803040"
REGION = os.environ.get("GATETIME_REGION", "ap-southeast-2")
PROFILE = os.environ.get("GATETIME_AWS_PROFILE", "gatetime")
DEPLOY_ROLE = f"arn:aws:iam::{ACCOUNT}:role/GateTimeDeployRole"
# The narrowed A5 policy gates every Amplify call on this tag.
TAGS = {"Project": "GateTime", "Checkpoint": "A5"}

HEADERS_YAML = "customHeaders:\n" + "".join(
    f"  - pattern: '{h['pattern']}'\n    headers:\n"
    + "".join(f"      - key: '{k['key']}'\n        value: '{k['value']}'\n"
              for k in h["headers"])
    for h in APP["customHeaders"])


def rules() -> list[dict]:
    return [{k: v for k, v in r.items() if not k.startswith("_")}
            for r in APP["customRules"]]


def main(argv: list[str]) -> int:
    import boto3

    dry = "--dry-run" in argv
    cors_only = "--cors-only" in argv

    files = {f: (WEB / f) for f in APP["files"]}
    missing = [f for f, p in files.items() if not p.exists()]
    if missing:
        print(f"refusing to deploy: missing {missing}")
        return 1

    base = boto3.Session(profile_name=PROFILE, region_name=REGION)
    creds = base.client("sts").assume_role(
        RoleArn=DEPLOY_ROLE, RoleSessionName="gatetime-a5-deploy")["Credentials"]
    kw = dict(region_name=REGION, aws_access_key_id=creds["AccessKeyId"],
              aws_secret_access_key=creds["SecretAccessKey"],
              aws_session_token=creds["SessionToken"])
    amp = boto3.client("amplify", **kw)
    gw = boto3.client("apigatewayv2", **kw)
    print(f"acting as {boto3.client('sts', **kw).get_caller_identity()['Arn']}")

    if dry:
        print(json.dumps({"app": NAME, "branch": BRANCH, "region": REGION,
                          "files": {f: p.stat().st_size
                                    for f, p in files.items()},
                          "customRules": rules(),
                          "customHeaders": HEADERS_YAML}, indent=2))
        print("dry run: nothing created")
        return 0

    # ---- 1. the app -------------------------------------------------------
    existing = [a for a in amp.list_apps()["apps"] if a["name"] == NAME]
    if existing:
        app = existing[0]
        print(f"reusing app {NAME} ({app['appId']})")
    else:
        app = amp.create_app(
            name=NAME, platform=APP["platform"],
            customRules=rules(), customHeaders=HEADERS_YAML,
            enableBranchAutoBuild=False, enableBranchAutoDeletion=False,
            tags=TAGS)["app"]
        print(f"created app {NAME} ({app['appId']})")
    app_id = app["appId"]

    # ---- 2. the branch ----------------------------------------------------
    # Existence is probed with ListBranches, not GetBranch: the narrowed
    # policy gates branch-level calls on the BRANCH's own Project tag, and a
    # branch that does not exist yet has no tags, so GetBranch would come back
    # AccessDenied rather than NotFound -- an error that hides the difference
    # between "not there yet" and "not allowed".
    names = [b["branchName"] for b in
             amp.list_branches(appId=app_id)["branches"]]
    if BRANCH in names:
        print(f"reusing branch {BRANCH}")
    else:
        # The branch is tagged for the same reason the app is: the narrowed
        # IAM policy allows CreateDeployment only on a Project=GateTime
        # resource, and a branch does not inherit its app's tags.
        amp.create_branch(appId=app_id, branchName=BRANCH,
                          stage=APP["branch"]["stage"],
                          enableAutoBuild=APP["branch"]["enableAutoBuild"],
                          tags=TAGS)
        print(f"created branch {BRANCH}")

    origin = f"https://{BRANCH}.{app['defaultDomain']}"

    # ---- 3. the files -----------------------------------------------------
    if not cors_only:
        file_map = {
            f: hashlib.md5(p.read_bytes()).hexdigest()  # noqa: S324
            for f, p in files.items()}
        dep = amp.create_deployment(appId=app_id, branchName=BRANCH,
                                    fileMap=file_map)
        for name, url in dep["fileUploadUrls"].items():
            body = files[name].read_bytes()
            req = urllib.request.Request(url, data=body, method="PUT")
            urllib.request.urlopen(req, timeout=60)
            print(f"uploaded {name} ({len(body)} bytes)")
        job = amp.start_deployment(appId=app_id, branchName=BRANCH,
                                   jobId=dep["jobId"])["jobSummary"]
        print(f"deployment {job['jobId']} started")
        for _ in range(60):
            status = amp.get_job(appId=app_id, branchName=BRANCH,
                                 jobId=job["jobId"])["job"]["summary"]["status"]
            if status in ("SUCCEED", "FAILED", "CANCELLED"):
                break
            time.sleep(5)
        print(f"deployment {status}")
        if status != "SUCCEED":
            return 1

    # ---- 4. CORS, derived from what is LIVE, not from the repository ------
    # The A4 lesson applied to the gateway: read the live configuration, add
    # one origin to it, and never retype the rest.
    live = gw.get_api(ApiId=API_ID).get("CorsConfiguration", {})
    allowed = list(live.get("AllowOrigins", []))
    declared = GATEWAY["cors"]["allowOrigins"]
    for want in declared:
        if want not in allowed:
            print(f"warning: live CORS is missing a declared origin: {want}")
    if origin in allowed:
        print(f"CORS already allows {origin}")
    else:
        cfg = {
            "AllowOrigins": allowed + [origin],
            "AllowMethods": live.get("AllowMethods", ["GET", "OPTIONS"]),
            "AllowHeaders": live.get("AllowHeaders", ["content-type"]),
            "AllowCredentials": live.get("AllowCredentials", False),
            "MaxAge": live.get("MaxAge", 300),
        }
        assert "*" not in cfg["AllowOrigins"], "refusing to widen CORS to '*'"
        gw.update_api(ApiId=API_ID, CorsConfiguration=cfg)
        print(f"CORS now allows {len(cfg['AllowOrigins'])} origins, "
              f"including {origin}")

    print("\nlive at " + origin)
    print(f"app id {app_id}")
    print("teardown: " + APP["teardown"]["script"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
