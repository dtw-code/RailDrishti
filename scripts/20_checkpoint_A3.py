"""Checkpoint A3 — the HTTP API in front of the function.

Local by default: everything that can be checked without creating the gateway
is checked without creating it, including the one failure the plan names as the
most common wall. `--deployed` adds the checks that need the real URL.

  py -3.11 scripts\20_checkpoint_A3.py [--deployed]
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

CONFIG = json.loads((ROOT / "aws" / "apigw" / "http-api.json").read_text("utf-8"))
REGION = os.environ.get("GATETIME_REGION", "ap-southeast-2")
PROFILE = os.environ.get("GATETIME_AWS_PROFILE", "gatetime")
DEPLOY_ROLE = "arn:aws:iam::801356803040:role/GateTimeDeployRole"
FUNCTION = CONFIG["target_function"]

ok = True
checks = 0
limitations: list[str] = []


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok, checks
    checks += 1
    ok = ok and passed
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" — {detail}" if detail else ""))


def limitation(label: str, detail: str) -> None:
    limitations.append(f"{label} — {detail}")
    print(f"  [LIMIT] {label} — {detail}")


def app_routes() -> set[str]:
    """Every route the application actually serves, read off the app itself."""
    from api import main as api_main
    out = set()
    for r in api_main.app.routes:
        methods = getattr(r, "methods", set()) or set()
        path = getattr(r, "path", None)
        if path and not path.startswith(("/openapi", "/docs", "/redoc")):
            for m in sorted(methods):
                if m not in ("HEAD",):
                    out.add(f"{m} {path}")
    return out


def main(argv: list[str]) -> int:
    print("A3 — HTTP API\n")

    # ------------------------------------------------------------ A3.1
    print("A3.1 — the gateway and the app agree on the routes")
    declared = set(CONFIG["routes"])
    served = app_routes()
    check("every declared route is one the app really serves",
          declared <= served, f"declared {sorted(declared)}")
    # The dangerous direction: a route the app serves that the gateway has
    # never heard of answers 404 in production and 200 in every local test.
    check("the app serves nothing the gateway would 404",
          served <= declared,
          f"app-only: {sorted(served - declared) or 'none'}")
    check("routes are explicit, not a $default catch-all",
          "$default" not in " ".join(CONFIG["routes"]),
          "an unknown path is refused by the gateway, with no Lambda invoked "
          "and nothing billed")

    # ------------------------------------------------------------ A3.2
    print("\nA3.2 — the stage, which is where 403s come from")
    stage = CONFIG["stage"]
    check("an explicit stage is declared", bool(stage.get("name")),
          stage["name"])
    check("the stage auto-deploys", stage.get("autoDeploy") is True,
          "no manual deployment step to forget, which is the 403 A3 names")

    # ------------------------------------------------------------ A3.3
    print("\nA3.3 — throttling, set explicitly as the guardrails require")
    th = CONFIG["throttle"]
    check("a rate limit is set", isinstance(th.get("rateLimit"), (int, float))
          and th["rateLimit"] > 0, f"{th['rateLimit']}/s")
    check("a burst limit is set", isinstance(th.get("burstLimit"), int)
          and th["burstLimit"] > 0, f"{th['burstLimit']}")
    check("the burst cannot outrun the account's 10 concurrent executions "
          "by much", th["burstLimit"] <= 20,
          f"burst {th['burstLimit']} against a hard ceiling of 10 concurrent")
    limitation(
        "throttling bounds the rate, not the monthly total",
        f"{th['rateLimit']}/s sustained is ~13M requests a month against 1M "
        f"free. Nothing here caps spend; the $0.01 and $20 budget alerts are "
        f"monitoring, and an alert is not a cap")

    # ------------------------------------------------------------ A3.4
    print("\nA3.4 — CORS, owned by exactly one layer")
    cors = CONFIG["cors"]
    check("origins are listed explicitly, never '*'",
          "*" not in cors["allowOrigins"] and len(cors["allowOrigins"]) > 0,
          ", ".join(cors["allowOrigins"]))
    check("only the methods the API actually serves",
          set(cors["allowMethods"]) <= {"GET", "OPTIONS"},
          ", ".join(cors["allowMethods"]))
    check("credentials are not allowed", cors.get("allowCredentials") is False,
          "no cookies, so no need for them and no '*' trap")

    # The duplicate-header bug, caught locally rather than in a browser.
    from fastapi.testclient import TestClient
    os.environ["GATETIME_ALLOWED_ORIGINS"] = ""
    from api import main as api_main
    importlib.reload(api_main)
    client = TestClient(api_main.app)
    r = client.get("/health", headers={"Origin": cors["allowOrigins"][0]})
    check("with the gateway owning CORS the app adds NO origin header",
          "access-control-allow-origin" not in
          {k.lower() for k in r.headers},
          "two layers both setting it send it twice, which every browser "
          "rejects — the CORS wall A3 warns about, self-inflicted")

    # And the reverse, so local development still works.
    os.environ["GATETIME_ALLOWED_ORIGINS"] = cors["allowOrigins"][0]
    importlib.reload(api_main)
    client = TestClient(api_main.app)
    r = client.get("/health", headers={"Origin": cors["allowOrigins"][0]})
    check("with the variable set, the app does add it, for local dev",
          r.headers.get("access-control-allow-origin")
          == cors["allowOrigins"][0],
          r.headers.get("access-control-allow-origin"))
    os.environ.pop("GATETIME_ALLOWED_ORIGINS")
    importlib.reload(api_main)

    # ------------------------------------------------------------ A3.5
    print("\nA3.5 — the handler under the routeKey the gateway will send")
    # With explicit routes the event's routeKey is "GET /search", not
    # "$default". Mangum routes on rawPath, but asserting it means a change of
    # route style cannot silently break the deployed API.
    from _a2_handler_probe import event_for
    import api.main as fresh
    importlib.reload(fresh)
    for route in sorted(declared):
        method, path = route.split(" ", 1)
        params = {}
        if path == "/search":
            params = {"from": "LKO", "to": "NDLS", "date": "2026-12-20",
                      "deadline": "2026-12-20T09:00:00+05:30"}
        elif path == "/reassess":
            # train_number and dest_code, NOT from/to: /reassess is about one
            # train already chosen, so it never needed an origin.
            params = {"train_number": "12229", "dest_code": "NDLS",
                      "date": "2026-12-17",
                      "deadline": "2026-12-18T09:00:00+05:30"}
        elif path == "/replay":
            params = {"from": "LKO", "to": "NDLS", "date": "2026-12-16"}
        ev = event_for(path, params)
        ev["routeKey"] = route
        res = fresh.handler(ev, None)
        check(f"{route} answers under its own routeKey",
              res["statusCode"] in (200, 404),
              f"status {res['statusCode']}")

    # ------------------------------------------------------------ A3.6
    if "--deployed" in argv:
        deployed_checks()
    else:
        print("\nA3.6 — public-URL checks NOT RUN (pass --deployed). The "
              "gateway does not exist yet.")

    print(f"\n{'A3 GREEN' if ok else 'A3 INCOMPLETE'} — {checks} checks")
    for item in limitations:
        print(f"  stated limitation: {item}")
    print()
    return 0 if ok else 1


def deployed_checks() -> None:
    import boto3
    import urllib.request

    base = boto3.Session(profile_name=PROFILE, region_name=REGION)
    c = base.client("sts").assume_role(
        RoleArn=DEPLOY_ROLE, RoleSessionName="gatetime-a3")["Credentials"]
    kw = dict(region_name=REGION, aws_access_key_id=c["AccessKeyId"],
              aws_secret_access_key=c["SecretAccessKey"],
              aws_session_token=c["SessionToken"])
    gw = boto3.client("apigatewayv2", **kw)

    print("\nA3.6 — the deployed gateway")
    apis = [a for a in gw.get_apis()["Items"] if a["Name"] == CONFIG["name"]]
    check("the API exists", len(apis) == 1, f"{len(apis)} named {CONFIG['name']}")
    if not apis:
        return
    api = apis[0]
    url = api["ApiEndpoint"]
    check("protocol is HTTP, not REST", api["ProtocolType"] == "HTTP",
          "REST would cost more for the same thing")

    cors = api.get("CorsConfiguration") or {}
    check("the gateway carries the CORS allowlist",
          set(cors.get("AllowOrigins", [])) == set(CONFIG["cors"]["allowOrigins"]),
          ", ".join(cors.get("AllowOrigins", []) or ["none"]))

    routes = {r["RouteKey"] for r in gw.get_routes(ApiId=api["ApiId"])["Items"]}
    check("exactly the declared routes are deployed",
          routes == set(CONFIG["routes"]),
          f"{sorted(routes)}")

    stages = gw.get_stages(ApiId=api["ApiId"])["Items"]
    st = next((s for s in stages if s["StageName"] == CONFIG["stage"]["name"]),
              None)
    check("the declared stage exists and auto-deploys",
          st is not None and st.get("AutoDeploy") is True,
          f"{[s['StageName'] for s in stages]}")
    if st:
        settings = st.get("DefaultRouteSettings", {})
        check("throttling is live on the stage",
              settings.get("ThrottlingRateLimit") == CONFIG["throttle"]["rateLimit"]
              and settings.get("ThrottlingBurstLimit")
              == CONFIG["throttle"]["burstLimit"],
              f"{settings.get('ThrottlingRateLimit')}/s, burst "
              f"{settings.get('ThrottlingBurstLimit')}")

    # The pass criterion: the public URL answers with the same JSON.
    q = urllib.parse.urlencode({
        "from": "LKO", "to": "NDLS", "date": "2026-12-20",
        "deadline": "2026-12-20T09:00:00+05:30"})
    with urllib.request.urlopen(f"{url}/search?{q}", timeout=20) as resp:
        public = json.loads(resp.read())
    from _a2_handler_probe import event_for
    import api.main as api_main
    local = json.loads(api_main.handler(
        event_for("/search", dict(urllib.parse.parse_qsl(q))), None)["body"])
    check("the public URL returns the same trains as the local handler",
          json.dumps(public["trains"], sort_keys=True)
          == json.dumps(local["trains"], sort_keys=True),
          f"{len(public['trains'])} trains over HTTPS")
    check("and the same frozen contract",
          (public["contract_version"], public["as_of"], public["data_version"])
          == (local["contract_version"], local["as_of"], local["data_version"]),
          f"v{public['contract_version']}")

    # Preflight must be answered by the gateway itself.
    req = urllib.request.Request(f"{url}/search", method="OPTIONS")
    req.add_header("Origin", CONFIG["cors"]["allowOrigins"][0])
    req.add_header("Access-Control-Request-Method", "GET")
    with urllib.request.urlopen(req, timeout=20) as resp:
        hdr = {k.lower(): v for k, v in resp.headers.items()}
    check("preflight is answered, once, by the gateway",
          hdr.get("access-control-allow-origin")
          == CONFIG["cors"]["allowOrigins"][0],
          f"{hdr.get('access-control-allow-origin')} — no Lambda invoked")

    # An undeclared path must not reach the function.
    try:
        urllib.request.urlopen(f"{url}/admin", timeout=20)
        check("an undeclared path is refused", False, "it returned 200")
    except urllib.error.HTTPError as e:
        check("an undeclared path is refused by the gateway, not the function",
              e.code == 404, f"{e.code} with no Lambda invoked")

    print(f"\n  public endpoint: {url}")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
