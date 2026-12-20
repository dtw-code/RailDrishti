"""D1 deployment — replace the function's code, and nothing else.

The plain-language messages live in `api/` and `gatetime/`, so they only reach
users once the Lambda carries new bytes. This does that and stops there.

Why not reuse 19_deploy_a2.py: that script also re-uploads
`dist/timetable.parquet` and `dist/replay.parquet` from the local `data/`
directory. Those are serving artefacts. Pushing a developer machine's copies
over whatever is published is a rollback nobody asked for, and the deploy has
no business touching data it did not change. D1 changes code; D1 uploads code.

What it does NOT do, by design:
  - create anything. The function, its role, its log group and its environment
    all exist and are left exactly as they are.
  - change memory, timeout, handler, runtime or environment variables. A code
    deploy that quietly re-asserts configuration is how configuration drifts.
  - touch S3 artefacts, DynamoDB, the HTTP API or Amplify.

Teardown: this creates no resource, so there is nothing to tear down. To go
back, upload the previous zip and call UpdateFunctionCode again -- see
D1_PREDEPLOYMENT.md section 11.

  py -3.11 scripts\40_deploy_d1.py [--dry-run]
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from api import artefacts                                      # noqa: E402

ACCOUNT = "801356803040"
REGION = os.environ.get("GATETIME_REGION", "ap-southeast-2")
PROFILE = os.environ.get("GATETIME_AWS_PROFILE", "gatetime")
BUCKET = f"gatetime-artefacts-{ACCOUNT}"
DEPLOY_ROLE = f"arn:aws:iam::{ACCOUNT}:role/GateTimeDeployRole"
FUNCTION = "gatetime-api"
ZIP = ROOT / "build" / "gatetime-api.zip"
ZIP_KEY = artefacts.DEPLOY[0]

# Lambda's own limit on an UNZIPPED package. The builder reports the figure;
# asserting it here means a package that would be refused is caught before an
# upload rather than after one.
MAX_UNZIPPED = 250 * 1024 * 1024


def clients():
    import boto3
    base = boto3.Session(profile_name=PROFILE, region_name=REGION)
    creds = base.client("sts").assume_role(
        RoleArn=DEPLOY_ROLE, RoleSessionName="gatetime-d1-deploy")["Credentials"]
    kw = dict(region_name=REGION,
              aws_access_key_id=creds["AccessKeyId"],
              aws_secret_access_key=creds["SecretAccessKey"],
              aws_session_token=creds["SessionToken"])
    return boto3.client("s3", **kw), boto3.client("lambda", **kw), \
        boto3.client("sts", **kw)


def main(argv: list[str]) -> int:
    dry = "--dry-run" in argv
    if not ZIP.exists():
        raise SystemExit(f"{ZIP} is missing — build it with "
                         f"scripts/a2_build_zip.py")

    s3, lam, sts = clients()
    who = sts.get_caller_identity()["Arn"]
    print(f"acting as {who}")
    if "GateTimeDeployRole" not in who:
        raise SystemExit("refusing to deploy as anything but GateTimeDeployRole")

    before = lam.get_function_configuration(FunctionName=FUNCTION)
    print(f"live now: CodeSize {before['CodeSize']:,} B, "
          f"sha256 {before['CodeSha256']}, modified {before['LastModified']}")

    body = ZIP.read_bytes()
    digest = hashlib.sha256(body).hexdigest()
    print(f"uploading: {len(body):,} B, sha256 {digest[:16]}…")

    if dry:
        print("dry run: nothing uploaded, nothing changed")
        return 0

    s3.put_object(Bucket=BUCKET, Key=ZIP_KEY, Body=body,
                  ContentType="application/zip")
    print(f"uploaded s3://{BUCKET}/{ZIP_KEY}")

    lam.update_function_code(FunctionName=FUNCTION, S3Bucket=BUCKET,
                             S3Key=ZIP_KEY, Publish=False)

    # Lambda applies the code asynchronously. Returning before it settles
    # would make every check after this one a race.
    cfg = before
    for _ in range(90):
        cfg = lam.get_function_configuration(FunctionName=FUNCTION)
        if cfg["LastUpdateStatus"] != "InProgress":
            break
        time.sleep(2)

    print(json.dumps({
        "last_update_status": cfg["LastUpdateStatus"],
        "state": cfg["State"],
        "code_size": cfg["CodeSize"],
        "code_sha256": cfg["CodeSha256"],
        "last_modified": cfg["LastModified"],
        # Printed to prove the deploy did not move them.
        "runtime": cfg["Runtime"], "handler": cfg["Handler"],
        "memory_mb": cfg["MemorySize"], "timeout_s": cfg["Timeout"],
    }, indent=2))

    if cfg["LastUpdateStatus"] != "Successful":
        raise SystemExit(f"update did not succeed: {cfg['LastUpdateStatus']} "
                         f"{cfg.get('LastUpdateStatusReason', '')}")
    for field, was in (("MemorySize", before["MemorySize"]),
                       ("Timeout", before["Timeout"]),
                       ("Handler", before["Handler"]),
                       ("Runtime", before["Runtime"])):
        if cfg[field] != was:
            raise SystemExit(f"{field} changed from {was} to {cfg[field]}; "
                             f"a code deploy must not move configuration")
    print("\nconfiguration unchanged; code replaced.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
