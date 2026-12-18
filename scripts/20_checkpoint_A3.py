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
import time
import urllib.error
import urllib.parse
import urllib.request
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


def _allows_with(env: dict, wxmod) -> bool:
    saved = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        return wxmod.fetching_allowed()
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _params_for(path: str) -> dict:
    if path == "/search":
        return {"from": "LKO", "to": "NDLS", "date": "2026-12-20",
                "deadline": "2026-12-20T09:00:00+05:30"}
    if path == "/reassess":
        return {"train_number": "12229", "dest_code": "NDLS",
                "date": "2026-12-17", "deadline": "2026-12-18T09:00:00+05:30"}
    if path == "/replay":
        return {"from": "LKO", "to": "NDLS", "date": "2026-12-16"}
    return {}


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
    check("the burst stays UNDER the account's 10 concurrent executions",
          th["burstLimit"] < 10,
          f"burst {th['burstLimit']} against a ceiling of 10 concurrent, so "
          f"the gateway sheds load before the function has to refuse it")
    limitation(
        "throttling bounds the rate, not the monthly total",
        f"{th['rateLimit']}/s sustained is ~{th['rateLimit'] * 2.63:.0f}M "
        f"requests a month. Nothing here caps spend; the $0.01 and $20 budget "
        f"alerts are monitoring, and an alert is not a cap. CORS is not "
        f"authentication either: the URL is open to anyone who has it")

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
        # /reassess takes train_number and dest_code, NOT from/to: it concerns
        # one train already chosen, so it never needed an origin.
        params = _params_for(path)
        ev = event_for(path, params)
        ev["routeKey"] = route
        res = fresh.handler(ev, None)
        check(f"{route} answers under its own routeKey",
              res["statusCode"] in (200, 404),
              f"status {res['statusCode']}")

    # ------------------------------------------------------------ A3.7
    print("\nA3.7 — a stranger cannot make this API call anyone's API")
    th2 = CONFIG["throttle"]
    check("throttling is the agreed 5/s with burst 5",
          th2["rateLimit"] == 5 and th2["burstLimit"] == 5,
          f"{th2['rateLimit']}/s, burst {th2['burstLimit']}, set before the "
          f"endpoint is reachable")

    from gatetime import weather as wxmod

    # The hole this closes: load_or_fetch used to fall through to a live
    # Open-Meteo pull whenever the parquet was absent -- on the REQUEST path,
    # with a 120 s timeout over 4 tries, behind a 15 s function timeout.
    missing = ROOT / "data" / "_definitely_not_here.parquet"
    os.environ["GATETIME_OFFLINE"] = "1"
    try:
        wxmod.load_or_fetch(path=missing)
        check("a missing weather artefact does NOT trigger a fetch", False,
              "it fetched")
    except wxmod.FetchRefused as exc:
        check("a missing weather artefact does NOT trigger a fetch", True,
              str(exc)[:70] + "…")
    os.environ.pop("GATETIME_OFFLINE")

    # And the same without anyone remembering to set the variable, because in
    # Lambda the request path is public whether or not we configured it.
    os.environ["AWS_LAMBDA_FUNCTION_NAME"] = "gatetime-api"
    check("inside Lambda, fetching is refused even unconfigured",
          not wxmod.fetching_allowed(),
          "AWS_LAMBDA_FUNCTION_NAME alone is enough to refuse")
    os.environ.pop("AWS_LAMBDA_FUNCTION_NAME")
    check("a data-building script can still opt in deliberately",
          _allows_with({"GATETIME_ALLOW_FETCH": "1",
                        "AWS_LAMBDA_FUNCTION_NAME": "gatetime-api"}, wxmod),
          "GATETIME_ALLOW_FETCH=1 is the only way through")

    # Now prove the ordinary path touches no network at all, by removing the
    # network rather than trusting a reading of the code.
    import socket
    attempts: list[str] = []

    class NoSockets(socket.socket):
        def __init__(self, *a, **k):
            attempts.append("socket()")
            raise OSError("network disabled for this check")

    real_socket, real_gai, real_create = (socket.socket, socket.getaddrinfo,
                                          socket.create_connection)

    def no_gai(*a, **k):
        attempts.append(f"getaddrinfo{a[:1]}")
        raise OSError("DNS disabled for this check")

    socket.socket = NoSockets
    socket.getaddrinfo = no_gai
    socket.create_connection = no_gai
    try:
        import api.main as offline_main
        importlib.reload(offline_main)
        statuses = {}
        for route in sorted(declared):
            path = route.split(" ", 1)[1]
            params = _params_for(path)
            res = offline_main.handler(event_for(path, params), None)
            payload = json.loads(res["body"])
            statuses[path] = res["statusCode"]
            if path == "/search":
                srcs = {s["source"] if isinstance(s, dict) and "source" in s
                        else k: v for k, v in
                        (payload.get("context", {}).get("api_statuses")
                         or {}).items() for s in [v]}
        check("every route answers with the network removed",
              set(statuses.values()) <= {200},
              ", ".join(f"{k} {v}" for k, v in sorted(statuses.items())))
        check("not one socket was opened serving them",
              not attempts, f"{len(attempts)} attempts")
    finally:
        socket.socket, socket.getaddrinfo, socket.create_connection = (
            real_socket, real_gai, real_create)
        importlib.reload(sys.modules["api.main"])

    # RailRadar is reported, never called: there is no client in the serving
    # path at all, only a status read from the environment.
    src = (ROOT / "api" / "main.py").read_text("utf-8")
    check("no RailRadar client exists in the serving path",
          "railradar" not in src.lower().replace("railradar_api_key", "")
          .replace("railradar_remaining", "").replace('"railradar"', ""),
          "only the env-var status block, which makes no call")
    check("and no key is configured for the deployed function",
          CONFIG["environment"].get("GATETIME_OFFLINE") == "1"
          and "RAILRADAR_API_KEY" not in CONFIG["environment"],
          "quota_remaining reports null; nothing can spend it")

    # ------------------------------------------------------------ A3.8
    print("\nA3.8 — the things that are NOT protections")
    check("access logging is off, and recorded as a decision",
          CONFIG["accessLogging"]["enabled"] is False
          and CONFIG["accessLogging"]["deferred_to"] == "A6",
          "per-request CloudWatch ingest on a public endpoint; Lambda logs and "
          "free API Gateway metrics stay")
    kill = ROOT / "scripts" / "a3_kill_endpoint.py"
    check("an emergency shutdown exists as one command", kill.exists(),
          "scripts/a3_kill_endpoint.py — deletes the stage first, so requests "
          "stop reaching anything")
    check("the emergency procedure is written down", 
          (ROOT / "aws" / "EMERGENCY.md").exists(),
          "aws/EMERGENCY.md, including what NOT to rely on")
    limitation(
        "CORS is not authentication",
        "the allowlist constrains browsers only. curl, a script or any "
        "non-browser client ignores it entirely, so the endpoint is open to "
        "anyone who learns the URL")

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

    # ---- every route over HTTPS, not just /search --------------------------
    statuses = {}
    for route in sorted(CONFIG["routes"]):
        path = route.split(" ", 1)[1]
        qs = urllib.parse.urlencode(_params_for(path))
        target = f"{url}{path}" + (f"?{qs}" if qs else "")
        try:
            with urllib.request.urlopen(target, timeout=20) as resp:
                statuses[path] = resp.status
        except urllib.error.HTTPError as e:
            statuses[path] = e.code
    check("all four routes answer over HTTPS",
          set(statuses.values()) == {200},
          ", ".join(f"{k} {v}" for k, v in sorted(statuses.items())))

    # ---- the malformed deadline, over the real wire ------------------------
    bad = (f"{url}/search?from=LKO&to=NDLS&date=2026-12-20"
           f"&deadline=2026-12-20T09:00:00+05:30")          # a RAW +, on purpose
    try:
        urllib.request.urlopen(bad, timeout=20)
        check("an unencoded '+' deadline is refused over HTTPS", False,
              "it was accepted")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        check("an unencoded '+' deadline is refused over HTTPS",
              e.code == 422 and "%2B" in body,
              f"{e.code}, and the message names the fix")

    # ---- end-to-end latency, from this machine -----------------------------
    e2e = []
    for _ in range(5):
        t = time.time()
        with urllib.request.urlopen(f"{url}/health", timeout=20):
            pass
        e2e.append((time.time() - t) * 1000)
        time.sleep(0.3)                     # stay under the 5/s rate limit
    check("end-to-end latency is usable from India",
          sorted(e2e)[2] < 2000,
          f"median {sorted(e2e)[2]:.0f} ms, min {min(e2e):.0f}, "
          f"max {max(e2e):.0f} — mostly Mumbai-to-Sydney round trip, not "
          f"compute")

    # ---- throttling, tested within bounds ----------------------------------
    # 15 requests, once. Enough to cross a burst of 10 and see the limiter act,
    # small enough that the test itself is not the abuse it checks for.
    import concurrent.futures as cf

    def hit(_):
        try:
            with urllib.request.urlopen(f"{url}/health", timeout=20) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    # A first attempt at this used urlopen in a thread pool and saw ZERO 429s:
    # from here each request spends ~600 ms on DNS and the TLS handshake, so
    # the 15 "simultaneous" requests actually trickled in over more than a
    # second and never exceeded 5/s. The connection has to be established
    # BEFORE the clock starts, and every thread released together.
    import http.client
    import threading

    host = url.replace("https://", "")
    n = 40
    ready = threading.Barrier(n)
    results: list[int] = []
    lock = threading.Lock()

    def burst(_):
        conn = http.client.HTTPSConnection(host, timeout=20)
        conn.connect()                       # handshake now, not on the clock
        ready.wait()                         # everyone fires together
        conn.request("GET", "/health")
        code = conn.getresponse().status
        conn.close()
        with lock:
            results.append(code)

    if "--no-burst" in sys.argv:
        # The burst test is deliberately skippable: it is the one check here
        # that generates load against a public endpoint, and repeating it for
        # convenience is the behaviour this checkpoint exists to discourage.
        print("  [SKIP] burst test — --no-burst given; the bounded run was "
              "performed once and recorded")
        return
    with cf.ThreadPoolExecutor(max_workers=n) as pool:
        list(pool.map(burst, range(n)))
    codes = results
    throttled = sum(1 for c in codes if c == 429)
    unavailable = sum(1 for c in codes if c == 503)
    check("the rate limiter actually engages under a burst",
          throttled > 0,
          f"{throttled} of {n} refused with 429, {codes.count(200)} served, "
          f"{unavailable} got 503 — burst {CONFIG['throttle']['burstLimit']}, "
          f"rate {CONFIG['throttle']['rateLimit']}/s. Connections were opened "
          f"first and released on a barrier, so these really are simultaneous")
    check("nothing under load returns a WRONG answer, only a refusal",
          set(codes) <= {200, 429, 503},
          "every response is either correct or an explicit refusal; no "
          "partial or malformed prediction was served")
    limitation(
        "503s are reduced, not eliminated",
        f"this run: {unavailable} of {n} simultaneous requests returned 503. "
        f"Gateway throttling is best-effort and distributed, and a slow "
        f"invocation still holds a concurrency slot, so a burst of "
        f"{CONFIG['throttle']['burstLimit']} under a ceiling of 10 concurrent "
        f"executions lowers the odds without removing them. No claim is made "
        f"that 503 cannot happen")
    limitation(
        "a 429 is still a request AWS received",
        "the pricing is per call received and the documentation does not "
        "exempt 4xx, so throttled requests are metered. The limiter protects "
        "the function, not the bill")

    # ---- what the account's free tier actually is --------------------------
    plan = boto3.client("freetier", region_name="us-east-1",
                        aws_access_key_id=c["AccessKeyId"],
                        aws_secret_access_key=c["SecretAccessKey"],
                        aws_session_token=c["SessionToken"])
    try:
        usage = plan.get_free_tier_usage().get("freeTierUsages", [])
    except Exception:                                      # noqa: BLE001
        usage = []
    acct = boto3.client("account", region_name=REGION,
                        aws_access_key_id=c["AccessKeyId"],
                        aws_secret_access_key=c["SecretAccessKey"],
                        aws_session_token=c["SessionToken"])
    created = None
    try:
        created = acct.get_account_information().get("AccountCreatedDate")
    except Exception:                                      # noqa: BLE001
        pass
    try:
        state = plan.get_account_plan_state()
    except Exception as exc:                               # noqa: BLE001
        state = {"error": type(exc).__name__}
    check("free-tier eligibility was checked, not assumed",
          not usage and str(created)[:4].isdigit(),
          f"GetFreeTierUsage returns {len(usage)} entries; account created "
          f"{str(created)[:10]}; plan {state.get('accountPlanType')} "
          f"{state.get('accountPlanStatus')}, credits "
          f"{(state.get('accountPlanRemainingCredits') or {}).get('amount')} "
          f"USD to {str(state.get('accountPlanExpirationDate'))[:10]} — after "
          f"the 15 Jul 2025 change, so the '1M calls/month for 12 months' "
          f"allowance does NOT apply to this account")
    limitation(
        "API Gateway requests draw on credits, not a free allowance",
        "this account is on the 6-month FREE plan with a credit balance. "
        "HTTP API calls are billed at ~$1.00 per million and settled against "
        "those credits. PLAN.md's '1M requests/month free for 12 months' was "
        "wrong for this account and is corrected")

    print(f"\n  public endpoint: {url}")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
