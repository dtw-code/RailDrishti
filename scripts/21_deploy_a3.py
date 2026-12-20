"""A3 deployment — the HTTP API in front of gatetime-api.

Reads aws/apigw/http-api.json so the checkpoint and the deployment cannot
disagree about routes, throttling or CORS. Idempotent.

  py -3.11 scripts\21_deploy_a3.py [--dry-run]
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CONFIG = json.loads((ROOT / "aws" / "apigw" / "http-api.json").read_text("utf-8"))
ACCOUNT = "801356803040"
REGION = os.environ.get("GATETIME_REGION", "ap-southeast-2")
PROFILE = os.environ.get("GATETIME_AWS_PROFILE", "gatetime")
DEPLOY_ROLE = f"arn:aws:iam::{ACCOUNT}:role/GateTimeDeployRole"
FUNCTION = CONFIG["target_function"]
FUNCTION_ARN = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{FUNCTION}"


def main(argv: list[str]) -> int:
    import boto3

    dry = "--dry-run" in argv
    base = boto3.Session(profile_name=PROFILE, region_name=REGION)
    creds = base.client("sts").assume_role(
        RoleArn=DEPLOY_ROLE, RoleSessionName="gatetime-a3-deploy")["Credentials"]
    kw = dict(region_name=REGION, aws_access_key_id=creds["AccessKeyId"],
              aws_secret_access_key=creds["SecretAccessKey"],
              aws_session_token=creds["SessionToken"])
    gw = boto3.client("apigatewayv2", **kw)
    lam = boto3.client("lambda", **kw)
    print(f"acting as {boto3.client('sts', **kw).get_caller_identity()['Arn']}")

    cors = {
        "AllowOrigins": CONFIG["cors"]["allowOrigins"],
        "AllowMethods": CONFIG["cors"]["allowMethods"],
        "AllowHeaders": CONFIG["cors"]["allowHeaders"],
        "AllowCredentials": CONFIG["cors"]["allowCredentials"],
        "MaxAge": CONFIG["cors"]["maxAge"],
    }
    if dry:
        print(json.dumps({"api": CONFIG["name"], "routes": CONFIG["routes"],
                          "cors": cors, "throttle": CONFIG["throttle"],
                          "target": FUNCTION_ARN}, indent=2))
        print("dry run: nothing created")
        return 0

    # ---- 1. the API --------------------------------------------------------
    existing = [a for a in gw.get_apis()["Items"] if a["Name"] == CONFIG["name"]]
    if existing:
        api = existing[0]
        gw.update_api(ApiId=api["ApiId"], CorsConfiguration=cors)
        print(f"reusing api {api['ApiId']}")
    else:
        api = gw.create_api(
            Name=CONFIG["name"], ProtocolType="HTTP",
            Description="RailDrishti API v2 — four GET routes, nothing else.",
            CorsConfiguration=cors,
            Tags={"Project": "GateTime", "Checkpoint": "A3"})
        print(f"created api {api['ApiId']}")
    api_id = api["ApiId"]

    # ---- 2. the integration ------------------------------------------------
    ints = gw.get_integrations(ApiId=api_id)["Items"]
    if ints:
        integration_id = ints[0]["IntegrationId"]
        print(f"reusing integration {integration_id}")
    else:
        integration_id = gw.create_integration(
            ApiId=api_id, IntegrationType="AWS_PROXY",
            IntegrationUri=FUNCTION_ARN,
            PayloadFormatVersion=CONFIG["payloadFormatVersion"],
            TimeoutInMillis=15000)["IntegrationId"]
        print(f"created integration {integration_id}")

    # ---- 3. exactly the declared routes, and no others ----------------------
    have = {r["RouteKey"]: r["RouteId"]
            for r in gw.get_routes(ApiId=api_id)["Items"]}
    for route in CONFIG["routes"]:
        if route in have:
            continue
        gw.create_route(ApiId=api_id, RouteKey=route,
                        Target=f"integrations/{integration_id}")
        print(f"route {route}")
    for stale, rid in have.items():
        if stale not in CONFIG["routes"]:
            gw.delete_route(ApiId=api_id, RouteId=rid)
            print(f"removed undeclared route {stale}")

    # ---- 4. the stage, with throttling set explicitly ----------------------
    settings = {"ThrottlingRateLimit": CONFIG["throttle"]["rateLimit"],
                "ThrottlingBurstLimit": CONFIG["throttle"]["burstLimit"]}
    stages = {s["StageName"] for s in gw.get_stages(ApiId=api_id)["Items"]}
    if CONFIG["stage"]["name"] in stages:
        gw.update_stage(ApiId=api_id, StageName=CONFIG["stage"]["name"],
                        AutoDeploy=True, DefaultRouteSettings=settings)
        print("updated stage")
    else:
        # No Tags here on purpose. Tagging a stage needs apigateway:TagResource,
        # a separate action from the HTTP verbs, and a stage tag is a
        # convenience rather than a necessity: the API itself carries
        # Project=GateTime, which is what cost allocation and discovery use.
        # Narrowing the role matters more than tagging a child resource.
        gw.create_stage(ApiId=api_id, StageName=CONFIG["stage"]["name"],
                        AutoDeploy=True, DefaultRouteSettings=settings)
        print(f"created stage {CONFIG['stage']['name']}")

    # ---- 5. let this API, and only this API, invoke the function -----------
    source = f"arn:aws:execute-api:{REGION}:{ACCOUNT}:{api_id}/*/*"
    try:
        lam.add_permission(
            FunctionName=FUNCTION, StatementId="gatetime-http-invoke",
            Action="lambda:InvokeFunction",
            Principal="apigateway.amazonaws.com", SourceArn=source)
        print("granted invoke to the API")
    except lam.exceptions.ResourceConflictException:
        print("invoke permission already granted")

    # ---- 6. hand CORS to the gateway, and only the gateway -----------------
    # Without this the app's default is '*', so BOTH layers would set
    # Access-Control-Allow-Origin and every browser would reject the pair.
    cfg = lam.get_function_configuration(FunctionName=FUNCTION)
    env = dict(cfg.get("Environment", {}).get("Variables", {}))
    wanted = {k: v for k, v in CONFIG["environment"].items()
              if not k.startswith("_")}
    if {k: env.get(k) for k in wanted} != wanted:
        env.update(wanted)
        lam.update_function_configuration(
            FunctionName=FUNCTION, Environment={"Variables": env})
        for k, v in wanted.items():
            print(f"set {k}={v!r}")
        # Wait: the stage must not go live against a function still settling.
        for _ in range(60):
            c2 = lam.get_function_configuration(FunctionName=FUNCTION)
            if c2["LastUpdateStatus"] == "Successful":
                break
            time.sleep(2)

    print(f"\nendpoint: {gw.get_api(ApiId=api_id)['ApiEndpoint']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
