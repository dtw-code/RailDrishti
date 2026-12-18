"""A4 deployment — create the cache table and point the function at it.

Reads aws/dynamodb/cache-table.json, so the checkpoint and the deployment
cannot disagree. Idempotent.

What it does NOT do: grant the function access. The execution role's inline
policy is changed with the account's sign-in role, because GateTimeDeployRole
explicitly denies iam:PutRolePolicy -- by design, so a deploy cannot widen its
own blast radius.

  py -3.11 scripts\23_deploy_a4.py [--dry-run]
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

CONFIG = json.loads(
    (ROOT / "aws" / "dynamodb" / "cache-table.json").read_text("utf-8"))
TABLE = CONFIG["TableName"]
ACCOUNT = "801356803040"
REGION = os.environ.get("GATETIME_REGION", "ap-southeast-2")
PROFILE = os.environ.get("GATETIME_AWS_PROFILE", "gatetime")
DEPLOY_ROLE = f"arn:aws:iam::{ACCOUNT}:role/GateTimeDeployRole"
FUNCTION = "gatetime-api"
BUCKET = f"gatetime-artefacts-{ACCOUNT}"
KEY = "deploy/gatetime-api.zip"


def main(argv: list[str]) -> int:
    import boto3

    dry = "--dry-run" in argv
    base = boto3.Session(profile_name=PROFILE, region_name=REGION)
    creds = base.client("sts").assume_role(
        RoleArn=DEPLOY_ROLE, RoleSessionName="gatetime-a4-deploy")["Credentials"]
    kw = dict(region_name=REGION, aws_access_key_id=creds["AccessKeyId"],
              aws_secret_access_key=creds["SecretAccessKey"],
              aws_session_token=creds["SessionToken"])
    ddb = boto3.client("dynamodb", **kw)
    lam = boto3.client("lambda", **kw)
    print(f"acting as {boto3.client('sts', **kw).get_caller_identity()['Arn']}")

    if dry:
        print(json.dumps({k: v for k, v in CONFIG.items()
                          if not k.startswith("_")}, indent=2))
        print("dry run: nothing created")
        return 0

    # ---- 1. the table ------------------------------------------------------
    try:
        desc = ddb.describe_table(TableName=TABLE)["Table"]
        print(f"reusing table {TABLE} ({desc['TableStatus']})")
    except ddb.exceptions.ResourceNotFoundException:
        ddb.create_table(
            TableName=TABLE,
            BillingMode=CONFIG["BillingMode"],
            KeySchema=CONFIG["KeySchema"],
            AttributeDefinitions=CONFIG["AttributeDefinitions"],
            DeletionProtectionEnabled=CONFIG["DeletionProtectionEnabled"],
            OnDemandThroughput=CONFIG["OnDemandThroughput"],
            Tags=CONFIG["Tags"])
        print(f"created table {TABLE}")
        for _ in range(60):
            if ddb.describe_table(TableName=TABLE)["Table"]["TableStatus"] \
                    == "ACTIVE":
                break
            time.sleep(2)

    # ---- 2. TTL, which is the whole point ----------------------------------
    ttl = ddb.describe_time_to_live(TableName=TABLE)["TimeToLiveDescription"]
    if ttl.get("TimeToLiveStatus") not in ("ENABLED", "ENABLING"):
        ddb.update_time_to_live(
            TableName=TABLE,
            TimeToLiveSpecification=CONFIG["TimeToLiveSpecification"])
        print("enabled TTL on 'ttl'")
    else:
        print(f"TTL already {ttl['TimeToLiveStatus']} on "
              f"{ttl.get('AttributeName')!r}")

    # ---- 3. the A4 application code ----------------------------------------
    # Over 50 MB, so it goes through S3; Lambda will not take a zip this size
    # on a direct upload.
    if "--skip-code" not in argv:
        s3 = boto3.client("s3", **kw)
        zip_path = ROOT / "deploy" / "gatetime-api.zip"
        digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
        print(f"uploading {zip_path.name} "
              f"({zip_path.stat().st_size:,} B, sha256 {digest[:16]}…)")
        s3.upload_file(str(zip_path), BUCKET, KEY)
        lam.update_function_code(FunctionName=FUNCTION, S3Bucket=BUCKET,
                                 S3Key=KEY, Publish=False)
        for _ in range(90):
            c = lam.get_function_configuration(FunctionName=FUNCTION)
            if c["LastUpdateStatus"] != "InProgress":
                break
            time.sleep(2)
        print(f"code updated: {c['LastUpdateStatus']}, "
              f"CodeSize {c['CodeSize']:,} B")

    # ---- 4. point the function at the table ---------------------------------
    cfg = lam.get_function_configuration(FunctionName=FUNCTION)
    env = dict(cfg.get("Environment", {}).get("Variables", {}))
    before = dict(env)
    if env.get("GATETIME_CACHE_TABLE") != TABLE:
        env["GATETIME_CACHE_TABLE"] = TABLE
        lam.update_function_configuration(
            FunctionName=FUNCTION, Environment={"Variables": env})
        print(f"set GATETIME_CACHE_TABLE={TABLE}")
        for _ in range(60):
            if lam.get_function_configuration(
                    FunctionName=FUNCTION)["LastUpdateStatus"] == "Successful":
                break
            time.sleep(2)
        after = lam.get_function_configuration(
            FunctionName=FUNCTION)["Environment"]["Variables"]
        lost = {k: v for k, v in before.items() if after.get(k) != v}
        assert not lost, f"environment overwritten, lost: {lost}"
        print(f"environment merged, {len(before)} existing variables intact: "
              f"{sorted(before)}")
    else:
        print("function already points at the table")

    desc = ddb.describe_table(TableName=TABLE)["Table"]
    ttl = ddb.describe_time_to_live(TableName=TABLE)["TimeToLiveDescription"]
    print(json.dumps({
        "table": desc["TableName"], "status": desc["TableStatus"],
        "billing": desc.get("BillingModeSummary", {}).get("BillingMode"),
        "keys": desc["KeySchema"], "items": desc["ItemCount"],
        "ttl": ttl, "indexes": len(desc.get("GlobalSecondaryIndexes") or []),
    }, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
