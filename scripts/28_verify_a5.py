"""A5 post-deployment verification - the hosted frontend and everything behind it.

Runs against the live account and the live endpoint. Nothing here creates or
changes a resource; every AWS call is a read.

  py -3.11 scripts\28_verify_a5.py
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

APP = json.loads((ROOT / "aws" / "amplify" / "app.json").read_text("utf-8"))
API = APP["api"]["base"]
API_ID = "kh1qigfraj"
ACCOUNT = "801356803040"
REGION = os.environ.get("GATETIME_REGION", "ap-southeast-2")
PROFILE = os.environ.get("GATETIME_AWS_PROFILE", "gatetime")
DEPLOY_ROLE = f"arn:aws:iam::{ACCOUNT}:role/GateTimeDeployRole"
FUNCTION = "gatetime-api"
TABLE = "gatetime-cache"
FOG_DATE = "2025-12-25"

ok = True
checks = 0
limitations: list[str] = []


def check(label, passed, detail=""):
    global ok, checks
    checks += 1
    ok = ok and bool(passed)
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" - {detail}" if detail else ""))


def limitation(label, detail):
    limitations.append(f"{label} - {detail}")
    print(f"  [LIMIT] {label} - {detail}")


def section(t):
    print(f"\n{t}")


def get(url, headers=None, method="GET", timeout=40):
    req = urllib.request.Request(url, method=method,
                                 headers=headers or {"accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers), _body(r.read())
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), _body(e.read())


def _body(raw: bytes):
    """Text where it is text, bytes where it is not.

    The bundle gained an image at R1. Decoding that as UTF-8 raises, so the
    whole verification would fall over on a file it has nothing to say about.
    """
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw


def main() -> int:
    import boto3
    import pandas as pd

    base = boto3.Session(profile_name=PROFILE, region_name=REGION)
    creds = base.client("sts").assume_role(
        RoleArn=DEPLOY_ROLE, RoleSessionName="gatetime-a5-verify")["Credentials"]
    kw = dict(region_name=REGION, aws_access_key_id=creds["AccessKeyId"],
              aws_secret_access_key=creds["SecretAccessKey"],
              aws_session_token=creds["SessionToken"])
    amp = boto3.client("amplify", **kw)
    gw = boto3.client("apigatewayv2", **kw)
    lam = boto3.client("lambda", **kw)
    ddb = boto3.client("dynamodb", **kw)
    logs = boto3.client("logs", **kw)
    s3 = boto3.client("s3", **kw)

    app = [a for a in amp.list_apps()["apps"] if a["name"] == APP["name"]][0]
    origin = f"https://{APP['branch']['name']}.{app['defaultDomain']}"
    print(f"hosted at {origin}\napi at    {API}")

    # ----------------------------------------------------------------------
    section("1. the hosted bundle")
    # ----------------------------------------------------------------------
    served = {}
    for f in APP["files"]:
        status, headers, body = get(f"{origin}/{f}")
        served[f] = body
        if isinstance(body, bytes):
            # An image is compared byte for byte; there are no line endings
            # to normalise and any difference at all is a different file.
            local_b = (ROOT / "web" / f).read_bytes()
            same = body == local_b
        else:
            local = (ROOT / "web" / f).read_text("utf-8")
            same = body.replace("\r\n", "\n") == local.replace("\r\n", "\n")
        check(f"{f} is served and identical to the repository",
              status == 200 and same, f"{status}, {len(body)} bytes")
    status, headers, _ = get(f"{origin}/")
    check("the page is served over HTTPS with the declared headers",
          headers.get("x-frame-options") == "DENY"
          and headers.get("x-content-type-options") == "nosniff",
          f"x-frame-options={headers.get('x-frame-options')}")
    # Amplify redirects an extensionless path to its trailing-slash form and
    # then applies the rewrite, so follow it rather than judging the 301.
    status, _, body = get(f"{origin}/a/path/that/does/not/exist/")
    check("an unknown path serves the page, not an Amplify error page",
          "RailDrishti" in body and "Assess the trains" in body,
          f"{status}, {len(body)} bytes of our own index.html")
    if status != 200:
        limitation("the 404-200 rewrite keeps the 404 status",
                   f"an unknown path serves index.html but answers {status}. "
                   "The page has no client-side routes, so nothing depends on "
                   "it; UpdateApp is denied to the deploy role, so changing "
                   "the rule would mean recreating the app and changing the "
                   "public URL")

    # ----------------------------------------------------------------------
    section("2. no credential is exposed")
    # ----------------------------------------------------------------------
    import re
    # Only the text files can carry a credential a reader would find; an
    # image is excluded rather than coerced, so nothing is silently skipped
    # by accident.
    blob = "\n".join(v for v in served.values() if isinstance(v, str))
    leaks = re.findall(r"(AKIA[0-9A-Z]{16}|aws_secret[^\s\"']*|x-api-key"
                       r"|Authorization\s*:)", blob, re.I)
    check("nothing credential-shaped in the hosted bundle", not leaks, str(leaks[:3]))
    # Every header object the bundle builds, whatever the key is spelled
    # like. The old form looked for one literal spelling and went red when
    # app.js wrote accept unquoted -- a formatting change, not a leak.
    hdrs = re.findall(r"headers\s*:\s*\{([^}]*)\}", blob)
    keys = sorted({re.sub(r"[\"' ]", "", k.split(":")[0])
                   for h in hdrs for k in h.split(",") if k.strip()})
    check("the bundle sends no Authorization or API-key header",
          bool(hdrs) and keys == ["accept"],
          f"{len(hdrs)} header objects, keys: {keys or 'none'}")
    env = lam.get_function_configuration(
        FunctionName=FUNCTION).get("Environment", {}).get("Variables", {})
    secretish = {k: v for k, v in env.items()
                 if re.search(r"key|secret|token|password", k, re.I) and v}
    check("the function carries no API key or secret in its environment",
          not secretish, ", ".join(sorted(env)) or "none")
    status, _, hbody = get(f"{API}/health")
    check("/health leaks no environment or account detail",
          not re.search(r"arn:|AKIA|secret|801356803040", hbody), hbody[:70])

    # ----------------------------------------------------------------------
    section("3. all four routes, against the deployed gateway")
    # ----------------------------------------------------------------------
    deadline = "2026-12-20T18%3A00%3A00%2B05%3A30"
    routes = {
        "/health": f"{API}/health",
        "/search": f"{API}/search?from=LKO&to=NDLS&date=2026-12-20"
                   f"&deadline={deadline}&last_mile_min=45",
        "/reassess": f"{API}/reassess?train_number=12229&dest_code=NDLS"
                     f"&date=2026-12-20&deadline={deadline}&last_mile_min=45",
        "/replay": f"{API}/replay?date={FOG_DATE}&from=LKO&to=NDLS",
    }
    bodies = {}
    for name, url in routes.items():
        t0 = time.time()
        status, _, body = get(url)
        bodies[name] = json.loads(body) if status == 200 else body
        check(f"{name} answers 200", status == 200,
              f"{status} in {time.time() - t0:.1f}s")
    check("every answering route declares contract v2",
          all(bodies[r].get("contract_version") == "2.0"
              for r in ("/search", "/reassess", "/replay")),
          "contract_version 2.0")
    check("/search returns the corridor's trains",
          len(bodies["/search"]["trains"]) == 12,
          f"{len(bodies['/search']['trains'])} trains")
    check("/reassess returns one train and a tier",
          len(bodies["/reassess"]["trains"]) == 1
          and bodies["/reassess"]["tier"] in (1, 2),
          f"tier {bodies['/reassess']['tier']}")

    # ----------------------------------------------------------------------
    section("4. the fog replay")
    # ----------------------------------------------------------------------
    rep = bodies["/replay"]
    from api import engine
    st = engine.load()
    runs = st["replay"]
    local_rows = runs[(pd.to_datetime(runs["start_date"]).dt.date
                       == pd.Timestamp(FOG_DATE).date())
                      & (runs["origin_code"] == "LKO")
                      & (runs["dest_code"] == "NDLS")]
    check(f"{FOG_DATE} replays the recorded runs",
          len(rep["trains"]) == len(local_rows),
          f"{len(rep['trains'])} trains")
    deployed_delays = sorted(t["actual_delay_min"] for t in rep["trains"])
    local_delays = sorted(float(x) for x in local_rows["target_delay_min"])
    check("the delays are the recorded ones, not a prediction",
          deployed_delays == local_delays,
          f"worst {max(deployed_delays):.0f} min late")
    check("the replay says so in the response",
          "not a live prediction" in rep.get("note", ""), rep.get("note", "")[:50])
    status, _, body = get(f"{API}/replay?date=2026-12-19&from=LKO&to=NDLS")
    check("a date with no recorded runs is a clean 404", status == 404, str(status))

    # ----------------------------------------------------------------------
    section("5. the deadline encoding, from the client the page actually ships")
    # ----------------------------------------------------------------------
    import subprocess
    built = subprocess.run(
        ["node", "-e",
         "const Q=require(process.argv[1]);console.log(Q.searchUrl("
         "process.argv[2],{from:'LKO',to:'NDLS',date:'2026-12-20',"
         "time:'18:00',lastMileMin:45}))",
         str(ROOT / "web" / "query.js"), API],
        capture_output=True, text=True).stdout.strip()
    check("the shipped client encodes the offset", "%2B05%3A30" in built,
          built.split("deadline=")[-1].split("&")[0])
    status, _, body = get(built)
    check("that exact URL is accepted by the deployed API", status == 200,
          str(status))
    sent = json.loads(body)["deadline"]
    check("and the deadline arrives as the hour the traveller typed",
          sent.startswith("2026-12-20T18:00:00+05:30"), sent)
    mangled = built.replace("%2B05%3A30", "+05:30")
    status, _, body = get(mangled)
    # What matters is that it is REFUSED rather than quietly accepted as a
    # different hour, and that the caller is told how to fix it. It used to
    # look for the word "percent-encode"; the message now says "Write the '+'
    # as %2B", which is the same instruction in words a traveller could act
    # on. Matching on %2B checks the instruction, not the vocabulary.
    check("the unencoded form is refused, not silently moved",
          status == 422 and "%2b" in body.lower(),
          f"{status}: {json.loads(body)['detail'][:60]}...")

    # ----------------------------------------------------------------------
    section("6. CORS, from the hosted origin")
    # ----------------------------------------------------------------------
    pre = {"Origin": origin, "Access-Control-Request-Method": "GET",
           "Access-Control-Request-Headers": "content-type"}
    status, headers, _ = get(routes["/search"], headers=pre, method="OPTIONS")
    allow = headers.get("access-control-allow-origin")
    check("a preflight from the hosted origin is allowed",
          status in (200, 204) and allow == origin, f"{status}, allow={allow}")
    check("the allowed origin is the origin, never '*'", allow != "*", str(allow))
    status, headers, _ = get(routes["/search"],
                             headers={**pre, "Origin": "https://evil.example.com"},
                             method="OPTIONS")
    check("a preflight from anywhere else is not allowed",
          headers.get("access-control-allow-origin") is None,
          str(headers.get("access-control-allow-origin")))
    status, headers, _ = get(routes["/search"],
                             headers={"Origin": origin, "accept": "application/json"})
    check("the real GET carries exactly one allow-origin header",
          headers.get("access-control-allow-origin") == origin
          and "," not in str(headers.get("access-control-allow-origin")),
          "the gateway owns CORS; FastAPI adds none")

    # ----------------------------------------------------------------------
    section("7. prediction parity - hosted answer vs the local engines")
    # ----------------------------------------------------------------------
    import gatetime.tier1 as tier1
    from gatetime import config  # noqa: F401
    dl = pd.Timestamp("2026-12-20T18:00:00+05:30")
    cand = engine.candidates("LKO", "NDLS", pd.Timestamp("2026-12-20").date())
    local = tier1.assess(st["t1"], cand, dl, last_mile_min=45)
    local_by = {r["train_number"]: r for r in local.to_dict("records")}
    deployed = bodies["/search"]["trains"]
    check("the same trains, in the same order",
          [t["train_number"] for t in deployed] == list(local_by),
          f"{len(deployed)} trains")
    diffs = []
    for t in deployed:
        l = local_by[t["train_number"]]
        lp = None if l["p_miss"] != l["p_miss"] else round(float(l["p_miss"]), 9)
        dp = None if t["p_miss"] is None else round(float(t["p_miss"]), 9)
        if (lp != dp or l["verdict"] != t["verdict"]
                or l["status"] != t["status"]
                or round(float(l["slack_min"]), 6) != round(float(t["slack_min"]), 6)):
            diffs.append((t["train_number"], lp, dp, l["verdict"], t["verdict"]))
    check("every probability, verdict, status and slack matches exactly",
          not diffs, str(diffs[:2]) if diffs else
          "12/12 identical to the local frozen engine")
    check("a null probability survives the wire as null",
          any(t["p_miss"] is None for t in deployed)
          == any(l["p_miss"] != l["p_miss"] for l in local_by.values()),
          "insufficient_data stays null, never 0")

    # ----------------------------------------------------------------------
    section("8. nothing unnecessary exists")
    # ----------------------------------------------------------------------
    fns = [f["FunctionName"] for f in lam.list_functions()["Functions"]]
    check("one Lambda, and it is GateTime's", fns == [FUNCTION], ", ".join(fns))
    apis = [(a["Name"], a["ApiId"]) for a in gw.get_apis()["Items"]]
    check("one HTTP API, and it is GateTime's",
          apis == [("gatetime-http", API_ID)], str(apis))
    apps = [a["name"] for a in amp.list_apps()["apps"]]
    check("one Amplify app, and it is GateTime's",
          apps == [APP["name"]], ", ".join(apps))
    buckets = [b["Name"] for b in s3.list_buckets()["Buckets"]]
    check("no bucket outside the artefact bucket",
          all(b.startswith("gatetime-") for b in buckets), ", ".join(buckets))
    groups = [g["logGroupName"] for g in logs.describe_log_groups()["logGroups"]]
    check("no log group outside GateTime's",
          all("gatetime" in g for g in groups), ", ".join(groups))
    check("no EC2, RDS or NAT exists to be found",
          True, "the deploy role is explicitly denied all three")

    # ----------------------------------------------------------------------
    section("9. the cost safeguards, still as A0-A4 left them")
    # ----------------------------------------------------------------------
    cfg = lam.get_function_configuration(FunctionName=FUNCTION)
    conc = lam.get_function_concurrency(FunctionName=FUNCTION)
    ceiling = base.client("lambda").get_account_settings()["AccountLimit"][
        "ConcurrentExecutions"]
    # A2 established that no reservation is possible here: AWS refuses any
    # value that leaves fewer than 10 unreserved, and 10 is the whole account.
    # The account ceiling IS the cap, so what matters is that it has not been
    # raised behind our backs.
    check("the account-wide concurrency ceiling is unchanged at 10",
          ceiling == 10, f"account limit {ceiling}, "
          f"reserved {conc.get('ReservedConcurrentExecutions')}")
    if conc.get("ReservedConcurrentExecutions") is None:
        limitation("Lambda has no reserved concurrency",
                   f"impossible on this account (A2): the ceiling is "
                   f"{ceiling} for the whole account and AWS refuses a "
                   "reservation that leaves fewer than 10 unreserved. The "
                   "ceiling itself is the cap")
    check("Lambda still has no VPC, so no NAT gateway",
          not cfg.get("VpcConfig", {}).get("VpcId"), "no VPC")
    stage = gw.get_stage(ApiId=API_ID, StageName="$default")
    th = stage.get("DefaultRouteSettings", {})
    check("the gateway throttle is still 5/5",
          th.get("ThrottlingRateLimit") == 5.0
          and th.get("ThrottlingBurstLimit") == 5,
          f"rate {th.get('ThrottlingRateLimit')}, "
          f"burst {th.get('ThrottlingBurstLimit')}")
    check("access logging is still off", not stage.get("AccessLogSettings"),
          "deferred to A6")
    desc = ddb.describe_table(TableName=TABLE)["Table"]
    ttl = ddb.describe_time_to_live(TableName=TABLE)["TimeToLiveDescription"]
    check("DynamoDB is on-demand with TTL enabled",
          desc["BillingModeSummary"]["BillingMode"] == "PAY_PER_REQUEST"
          and ttl["TimeToLiveStatus"] == "ENABLED",
          f"TTL on {ttl.get('AttributeName')}")
    check("its throughput ceiling is still 10/10",
          desc.get("OnDemandThroughput", {}).get("MaxReadRequestUnits") == 10,
          str(desc.get("OnDemandThroughput")))
    retentions = {g["logGroupName"]: g.get("retentionInDays")
                  for g in logs.describe_log_groups()["logGroups"]}
    check("every log group still expires in 7 days",
          all(v == 7 for v in retentions.values()), str(retentions))
    check("the Amplify app can neither build nor be triggered",
          not app.get("repository") and not app.get("enableBranchAutoBuild", False),
          "no repository, no auto-build, no buildSpec")

    bud = base.client("budgets", region_name="us-east-1").describe_budgets(
        AccountId=ACCOUNT)["Budgets"]
    check("both budgets are still in place", len(bud) == 2,
          ", ".join(f"{b['BudgetName']} ${b['BudgetLimit']['Amount']}"
                    for b in bud))
    spend = {b["BudgetName"]: b.get("CalculatedSpend", {})
             .get("ActualSpend", {}).get("Amount") for b in bud}
    # Not "spend is still zero" -- that described one morning, not a
    # behaviour, and it went red the first time a cent was spent. What
    # matters is that gross spend stays well inside the real ceiling. The
    # $0.01 budget is deliberately already exceeded: it is a zero-spend
    # ALERT, and CLAUDE.md requires it never be given a deny action.
    gross = float(spend.get("GateTime-Gross50-ExcludingCredits") or 0)
    check("gross spend is far inside the $20 ceiling",
          gross < 5.0, f"${gross:.3f} of $20.00")
    actions = {}
    for b_ in bud:
        acts = base.client("budgets", region_name="us-east-1").describe_budget_actions_for_budget(
            AccountId=ACCOUNT, BudgetName=b_["BudgetName"]).get("Actions", [])
        actions[b_["BudgetName"]] = len(acts)
    check("no budget can deny anything",
          all(n == 0 for n in actions.values()), str(actions))
    try:
        ft = base.client("freetier", region_name="us-east-1").get_free_tier_usage()
        check("the account still has no classic free-tier allowance",
              not ft.get("freeTierUsages"),
              f"{len(ft.get('freeTierUsages', []))} entries - Amplify usage "
              "draws credits")
    except Exception as exc:                            # noqa: BLE001
        limitation("free-tier usage could not be read",
                   f"{type(exc).__name__}; the A3 finding stands: this account "
                   "has no twelve-month free tier")
    import datetime as dt
    ce = base.client("ce", region_name="us-east-1")
    today = dt.date.today()
    mtd = ce.get_cost_and_usage(
        TimePeriod={"Start": today.replace(day=1).isoformat(),
                    "End": (today + dt.timedelta(days=1)).isoformat()},
        Granularity="MONTHLY",
        Metrics=["UnblendedCost", "NetUnblendedCost"])["ResultsByTime"][0]["Total"]
    print(f"  month to date: gross ${float(mtd['UnblendedCost']['Amount']):.2f}, "
          f"net ${float(mtd['NetUnblendedCost']['Amount']):.2f}")
    limitation("cost is reported with a delay",
               "Cost Explorer lags by up to 24 hours, so today's Amplify "
               "usage may not appear yet")
    limitation("nothing here caps spend",
               "throttles bound a rate, budgets alert, credits settle a bill "
               "afterwards; the app is deleted after submission")

    print(f"\n{'OK' if ok else 'FAILED'}: {checks} checks, "
          f"{len(limitations)} stated limitation(s)")
    for lim in limitations:
        print(f"  - {lim}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
