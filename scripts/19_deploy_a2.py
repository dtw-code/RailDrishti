"""A2 deployment — upload the artefacts and the package, create the function.

Every call goes through GateTimeDeployRole, never the sign-in role, so a missing
permission fails here rather than halfway through. Idempotent: run it again and
it updates rather than duplicating.

What it does NOT do: create IAM roles. GateTimeDeployRole explicitly denies
iam:CreateRole, by design, so GateTimeLambdaExecutionRole is created once with
the account's sign-in role and this script only passes it.

  py -3.11 scripts\19_deploy_a2.py [--dry-run]
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api import artefacts

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("GATETIME_DATA", ROOT / "data"))
ZIP = ROOT / "build" / "gatetime-api.zip"

ACCOUNT = "801356803040"
REGION = "ap-southeast-2"
PROFILE = os.environ.get("GATETIME_AWS_PROFILE", "gatetime")
BUCKET = f"gatetime-artefacts-{ACCOUNT}"
DEPLOY_ROLE = f"arn:aws:iam::{ACCOUNT}:role/GateTimeDeployRole"
EXEC_ROLE = f"arn:aws:iam::{ACCOUNT}:role/GateTimeLambdaExecutionRole"

FUNCTION = "gatetime-api"
RUNTIME = "python3.12"
HANDLER = "api.main.handler"
MEMORY_MB = 1769   # same GB-s per request as 1024 but 1.7x the CPU
TIMEOUT_S = 15
LOG_GROUP = f"/aws/lambda/{FUNCTION}"
LOG_RETENTION_DAYS = 7
ZIP_KEY = artefacts.DEPLOY[0]

# A2 adds two lookup tables to the bucket A1 created.
NEW_ARTEFACTS = {
    "dist/timetable.parquet": DATA / "timetable.parquet",
    "dist/replay.parquet": DATA / "replay.parquet",
}

ENVIRONMENT = {
    # /var/task is read-only; /tmp is the only writable place in Lambda.
    "GATETIME_DATA": "/tmp/gatetime-data",
    "GATETIME_BUCKET": BUCKET,
    "GATETIME_REGION": REGION,
    "GATETIME_AS_OF": "2026-12-01",
}

TAGS = {"Project": "GateTime", "Checkpoint": "A2"}


def clients():
    import boto3
    base = boto3.Session(profile_name=PROFILE, region_name=REGION)
    creds = base.client("sts").assume_role(
        RoleArn=DEPLOY_ROLE, RoleSessionName="gatetime-a2-deploy")["Credentials"]
    kw = dict(region_name=REGION,
              aws_access_key_id=creds["AccessKeyId"],
              aws_secret_access_key=creds["SecretAccessKey"],
              aws_session_token=creds["SessionToken"])
    return (boto3.client("s3", **kw), boto3.client("lambda", **kw),
            boto3.client("logs", **kw), boto3.client("sts", **kw))


def main(argv: list[str]) -> int:
    dry = "--dry-run" in argv
    if not ZIP.exists():
        raise SystemExit(f"{ZIP} is missing — build it with "
                         f"scripts/a2_build_zip.py under Linux first")
    for p in NEW_ARTEFACTS.values():
        if not p.exists():
            raise SystemExit(f"{p} is missing — run scripts/18_checkpoint_A2.py")

    s3, lam, logs, sts = clients()
    who = sts.get_caller_identity()["Arn"]
    print(f"acting as {who}")
    if "GateTimeDeployRole" not in who:
        raise SystemExit("refusing to deploy as anything but GateTimeDeployRole")

    zip_bytes = ZIP.read_bytes()
    digest = hashlib.sha256(zip_bytes).hexdigest()
    print(f"package {len(zip_bytes):,} bytes, sha256 {digest[:16]}…")
    if dry:
        print("dry run: nothing uploaded, nothing created")
        return 0

    # ---- 1. the two new serving artefacts ---------------------------------
    for key, path in NEW_ARTEFACTS.items():
        s3.put_object(Bucket=BUCKET, Key=key, Body=path.read_bytes(),
                      ContentType="application/vnd.apache.parquet")
        print(f"uploaded {key} ({path.stat().st_size:,} B)")

    # ---- 2. the package ----------------------------------------------------
    s3.put_object(Bucket=BUCKET, Key=ZIP_KEY, Body=zip_bytes,
                  ContentType="application/zip")
    print(f"uploaded {ZIP_KEY} ({len(zip_bytes):,} B)")

    # ---- 3. the log group, with retention set BEFORE the first invocation ---
    # Lambda creates this group itself on first use, with "never expire".
    # Creating it first is the only way the very first logs land under a
    # 7-day policy rather than an unbounded one.
    try:
        logs.create_log_group(logGroupName=LOG_GROUP,
                              tags={"Project": "GateTime"})
        print(f"created log group {LOG_GROUP}")
    except logs.exceptions.ResourceAlreadyExistsException:
        print(f"log group {LOG_GROUP} already there")
    logs.put_retention_policy(logGroupName=LOG_GROUP,
                              retentionInDays=LOG_RETENTION_DAYS)
    print(f"retention {LOG_RETENTION_DAYS} days")

    # ---- 4. the function ---------------------------------------------------
    common = dict(
        FunctionName=FUNCTION, Runtime=RUNTIME, Role=EXEC_ROLE,
        Handler=HANDLER, Timeout=TIMEOUT_S, MemorySize=MEMORY_MB,
        Environment={"Variables": ENVIRONMENT},
    )
    try:
        lam.get_function(FunctionName=FUNCTION)
        exists = True
    except lam.exceptions.ResourceNotFoundException:
        exists = False

    if exists:
        lam.update_function_code(FunctionName=FUNCTION, S3Bucket=BUCKET,
                                 S3Key=ZIP_KEY, Publish=False)
        _wait(lam)
        lam.update_function_configuration(**common)
        print(f"updated {FUNCTION}")
    else:
        lam.create_function(
            **common,
            Code={"S3Bucket": BUCKET, "S3Key": ZIP_KEY},
            Architectures=["x86_64"],
            Publish=False,
            Description="RailDrishti API v2 — both frozen engines, served from "
                        "the compact artefacts in S3.",
            Tags=TAGS,
            # No VpcConfig. A VPC Lambda that needs the internet requires a
            # NAT Gateway at ~$32/month, which this project must never create.
        )
        print(f"created {FUNCTION}")
    _wait(lam)

    # ---- 5. concurrency ----------------------------------------------------
    # The guardrails ask for a reserved cap. This account's TOTAL concurrency is
    # 10 and AWS refuses any reservation that leaves fewer than 10 unreserved,
    # so the attempt is expected to fail. It is made anyway, and its outcome
    # recorded, rather than assumed: if it ever succeeds the cap should stand.
    try:
        lam.put_function_concurrency(FunctionName=FUNCTION,
                                     ReservedConcurrentExecutions=5)
        print("reserved concurrency: 5")
    except Exception as exc:                                   # noqa: BLE001
        print(f"reserved concurrency REFUSED: {type(exc).__name__}: "
              f"{str(exc).split(': ', 1)[-1][:160]}")
        print("  -> relying on the account ceiling of 10, which cannot be "
              "exceeded")

    cfg = lam.get_function_configuration(FunctionName=FUNCTION)
    print(json.dumps({
        "arn": cfg["FunctionArn"], "runtime": cfg["Runtime"],
        "handler": cfg["Handler"], "memory": cfg["MemorySize"],
        "timeout": cfg["Timeout"], "state": cfg.get("State"),
        "code_size": cfg["CodeSize"], "vpc": cfg.get("VpcConfig"),
        "arch": cfg.get("Architectures"),
    }, indent=2))
    return 0


def _wait(lam, tries: int = 60) -> None:
    for _ in range(tries):
        cfg = lam.get_function_configuration(FunctionName=FUNCTION)
        if cfg.get("State") == "Active" and \
                cfg.get("LastUpdateStatus") in (None, "Successful"):
            return
        if cfg.get("State") == "Failed":
            raise SystemExit(f"function failed: {cfg.get('StateReason')}")
        time.sleep(2)
    raise SystemExit("function did not become Active in time")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
