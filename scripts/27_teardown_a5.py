"""A5 teardown - delete the Amplify app and give the gateway its CORS back.

The CORS half SUBTRACTS. It reads the live configuration, removes exactly the
Amplify origin, and writes back everything else as it found it. A one-liner
that passes a whole --cors-configuration would silently overwrite AllowMethods,
AllowHeaders, MaxAge and any origin added since with values typed from this
repository -- which is the A4 lesson in a different place.

  py -3.11 scripts\27_teardown_a5.py             # show what would change
  py -3.11 scripts\27_teardown_a5.py --apply
  py -3.11 scripts\27_teardown_a5.py --apply --cors-only
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

APP = json.loads((ROOT / "aws" / "amplify" / "app.json").read_text("utf-8"))
NAME = APP["name"]
BRANCH = APP["branch"]["name"]
API_ID = "kh1qigfraj"
ACCOUNT = "801356803040"
REGION = os.environ.get("GATETIME_REGION", "ap-southeast-2")
PROFILE = os.environ.get("GATETIME_AWS_PROFILE", "gatetime")
DEPLOY_ROLE = f"arn:aws:iam::{ACCOUNT}:role/GateTimeDeployRole"


def main(argv: list[str]) -> int:
    import boto3

    apply = "--apply" in argv
    cors_only = "--cors-only" in argv

    base = boto3.Session(profile_name=PROFILE, region_name=REGION)
    creds = base.client("sts").assume_role(
        RoleArn=DEPLOY_ROLE, RoleSessionName="gatetime-a5-teardown")["Credentials"]
    kw = dict(region_name=REGION, aws_access_key_id=creds["AccessKeyId"],
              aws_secret_access_key=creds["SecretAccessKey"],
              aws_session_token=creds["SessionToken"])
    amp = boto3.client("amplify", **kw)
    gw = boto3.client("apigatewayv2", **kw)

    apps = [a for a in amp.list_apps()["apps"] if a["name"] == NAME]
    if not apps:
        print(f"no Amplify app named {NAME}; nothing to delete")
        origins_to_drop = []
    else:
        app = apps[0]
        origins_to_drop = [f"https://{BRANCH}.{app['defaultDomain']}"]
        print(f"app {NAME} ({app['appId']}), origin {origins_to_drop[0]}")

    # ---- CORS: subtract, never replace ------------------------------------
    live = gw.get_api(ApiId=API_ID).get("CorsConfiguration", {})
    allowed = list(live.get("AllowOrigins", []))
    print(f"live AllowOrigins: {allowed}")
    remaining = [o for o in allowed
                 if o not in origins_to_drop and ".amplifyapp.com" not in o]
    dropped = [o for o in allowed if o not in remaining]

    if not dropped:
        print("no Amplify origin in the live CORS list; leaving it untouched")
    elif not remaining:
        print("refusing: removing those origins would leave AllowOrigins empty")
        return 1
    else:
        print(f"would remove {dropped}, keeping {remaining}")
        print("every other CORS field is read from live and written back "
              "unchanged:")
        for k in ("AllowMethods", "AllowHeaders", "ExposeHeaders",
                  "AllowCredentials", "MaxAge"):
            if k in live:
                print(f"  {k}: {live[k]}")
        if apply:
            cfg = {k: v for k, v in live.items() if k != "AllowOrigins"}
            cfg["AllowOrigins"] = remaining
            gw.update_api(ApiId=API_ID, CorsConfiguration=cfg)
            back = gw.get_api(ApiId=API_ID)["CorsConfiguration"]
            assert back["AllowOrigins"] == remaining, "CORS did not take"
            for k, v in live.items():
                if k != "AllowOrigins":
                    assert back.get(k) == v, f"{k} changed during teardown"
            print(f"CORS updated; {len(remaining)} origins remain, "
                  "every other field unchanged")

    # ---- the app ----------------------------------------------------------
    if apps and not cors_only:
        if apply:
            amp.delete_app(appId=apps[0]["appId"])
            gone = [a for a in amp.list_apps()["apps"] if a["name"] == NAME]
            assert not gone, "the app is still listed after delete"
            print(f"deleted app {NAME}; its branch and deployments went with it")
        else:
            print(f"would delete app {NAME} ({apps[0]['appId']})")

    if not apply:
        print("\nnothing changed. Re-run with --apply.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
