"""Take the public endpoint down now. See aws/EMERGENCY.md.

Deletes the $default stage first, which is the only step that stops requests
reaching anything: the URL then 404s from the gateway with no Lambda invoked
and nothing to bill beyond the received request. Then removes the gateway's
permission to invoke the function.

Both steps are reversible by re-running scripts/21_deploy_a3.py.

  py -3.11 scripts\a3_kill_endpoint.py [--delete-api]
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "aws" / "apigw" / "http-api.json").read_text("utf-8"))
REGION = os.environ.get("GATETIME_REGION", "ap-southeast-2")
PROFILE = os.environ.get("GATETIME_AWS_PROFILE", "gatetime")
DEPLOY_ROLE = "arn:aws:iam::801356803040:role/GateTimeDeployRole"


def main(argv: list[str]) -> int:
    import boto3

    base = boto3.Session(profile_name=PROFILE, region_name=REGION)
    c = base.client("sts").assume_role(
        RoleArn=DEPLOY_ROLE, RoleSessionName="gatetime-kill")["Credentials"]
    kw = dict(region_name=REGION, aws_access_key_id=c["AccessKeyId"],
              aws_secret_access_key=c["SecretAccessKey"],
              aws_session_token=c["SessionToken"])
    gw = boto3.client("apigatewayv2", **kw)
    lam = boto3.client("lambda", **kw)

    apis = [a for a in gw.get_apis()["Items"] if a["Name"] == CONFIG["name"]]
    if not apis:
        print(f"no API named {CONFIG['name']} — nothing is publicly reachable")
        return 0
    api = apis[0]
    print(f"api {api['ApiId']} — {api['ApiEndpoint']}")

    stage = CONFIG["stage"]["name"]
    try:
        gw.delete_stage(ApiId=api["ApiId"], StageName=stage)
        print(f"DELETED stage {stage} — the URL now 404s, no Lambda invoked")
    except gw.exceptions.NotFoundException:
        print(f"stage {stage} was already gone")

    try:
        lam.remove_permission(FunctionName=CONFIG["target_function"],
                              StatementId="gatetime-http-invoke")
        print("REMOVED the gateway's permission to invoke the function")
    except lam.exceptions.ResourceNotFoundException:
        print("the invoke permission was already gone")

    if "--delete-api" in argv:
        gw.delete_api(ApiId=api["ApiId"])
        print(f"DELETED api {api['ApiId']} entirely")

    print("\nThe function, bucket and artefacts are untouched. Re-run "
          "scripts/21_deploy_a3.py to bring the endpoint back.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
