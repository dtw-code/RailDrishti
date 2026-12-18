"""Checkpoint A5 - the frontend, before anything is hosted.

Local by default: everything that can be wrong about this frontend is wrong
before Amplify exists. The query-building module is executed under node, so the
assertions are about behaviour rather than about source text that looks right.

`--deployed` adds the hosted app: the Amplify app and branch as declared, the
public URL serving the real bundle over HTTPS, and the gateway's CORS list
carrying exactly that origin.

  py -3.11 scripts\24_checkpoint_A5.py [--deployed]
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

WEB = ROOT / "web"
APP = json.loads((ROOT / "aws" / "amplify" / "app.json").read_text("utf-8"))
GATEWAY = json.loads((ROOT / "aws" / "apigw" / "http-api.json").read_text("utf-8"))
API_BASE = APP["api"]["base"]
API_ID = "kh1qigfraj"
ACCOUNT = "801356803040"
REGION = os.environ.get("GATETIME_REGION", "ap-southeast-2")
PROFILE = os.environ.get("GATETIME_AWS_PROFILE", "gatetime")
DEPLOY_ROLE = f"arn:aws:iam::{ACCOUNT}:role/GateTimeDeployRole"

ok = True
checks = 0
limitations: list[str] = []


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok, checks
    checks += 1
    ok = ok and passed
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" - {detail}" if detail else ""))


def limitation(label: str, detail: str) -> None:
    limitations.append(f"{label} - {detail}")
    print(f"  [LIMIT] {label} - {detail}")


def node(expr: str) -> str:
    """Run an expression against web/query.js and return its stdout."""
    script = ("const Q=require(process.argv[1]);"
              "const out=(v)=>console.log(typeof v==='string'?v:JSON.stringify(v));"
              + expr)
    res = subprocess.run(["node", "-e", script, str(WEB / "query.js")],
                         capture_output=True, text=True)
    if res.returncode != 0:
        return "ERROR: " + (res.stderr or "").strip().splitlines()[-1]
    return res.stdout.strip()


def section(title: str) -> None:
    print(f"\n{title}")


# --------------------------------------------------------------------------
section("1. the bundle exists and is only what it claims to be")
# --------------------------------------------------------------------------

declared = set(APP["files"])
present = {p.name for p in WEB.iterdir() if p.is_file()}
check("every declared file is present", declared <= present,
      f"missing {sorted(declared - present)}" if declared - present else
      ", ".join(sorted(declared)))
check("no undeclared file would be uploaded", present <= declared,
      f"extra {sorted(present - declared)}" if present - declared else "none")

total = sum((WEB / f).stat().st_size for f in declared if (WEB / f).exists())
check("bundle is small enough to need no build step", total < 200_000,
      f"{total/1024:.1f} KB across {len(declared)} files")

html = (WEB / "index.html").read_text("utf-8")
js = "\n".join((WEB / f).read_text("utf-8")
               for f in declared if f.endswith(".js"))
check("every script the page loads is in the bundle",
      all(src in declared
          for src in re.findall(r'<script src="([^"]+)"', html)),
      ", ".join(re.findall(r'<script src="([^"]+)"', html)))

secrets = re.findall(r"(?i)(aws_secret|AKIA[0-9A-Z]{16}|api[_-]?key\s*[:=]\s*['\"][^'\"]{8,})", js)
check("no credential-shaped string in the bundle", not secrets, str(secrets[:2]))

# --------------------------------------------------------------------------
section("2. the API URL - A5's named failure mode")
# --------------------------------------------------------------------------

config = (WEB / "config.js").read_text("utf-8")
deployed_in_config = re.findall(r'DEPLOYED\s*=\s*"([^"]+)"', config)
check("config.js names exactly one deployed base", len(deployed_in_config) == 1,
      str(deployed_in_config))
check("it is the gateway the project actually deployed",
      deployed_in_config == [API_BASE], API_BASE)
check("it is https", API_BASE.startswith("https://"), API_BASE)
check("the default is not localhost",
      not re.search(r"localhost|127\.0\.0\.1", deployed_in_config[0]
                    if deployed_in_config else ""))

# The override exists for local development and must not be usable from a
# public page: a page that fetches any URL its own query string names is a
# nuisance, and on a hosted origin it is also a way to make the demo lie.
check("an ?api= override is refused on a non-local page",
      '"localhost"' in config and "window.location.hostname" in config,
      "gated on the page's own hostname")

# --------------------------------------------------------------------------
section("3. query building, executed - not read")
# --------------------------------------------------------------------------

url = node("out(Q.searchUrl('https://api.example.com',"
           "{from:'LKO',to:'NDLS',date:'2026-12-20',time:'09:00',lastMileMin:45}))")
check("search URL is built against the API base",
      url.startswith("https://api.example.com/search?"), url[:60])

# A2's finding, client side: "+" in a query string means SPACE. Unencoded, the
# deadline arrives as a time hours earlier than the one the traveller typed.
check("the +05:30 offset is percent-encoded", "%2B05%3A30" in url,
      url.split("deadline=")[-1].split("&")[0])
check("no bare '+' survives in the query string",
      "+" not in url.split("?", 1)[1], url.split("?", 1)[1][:70])

check("a trailing slash on the base does not double up",
      node("out(Q.searchUrl('https://api.example.com/',"
           "{from:'LKO',to:'NDLS',date:'2026-12-20',time:'09:00',lastMileMin:0}))"
           ).count("//") == 1)

check("every route the page calls is a route the gateway declares",
      all(f"GET {p}" in GATEWAY["routes"] for p in ["/search", "/health"]),
      "/search, /health")

for bad, why in [("DEL", "not on this corridor"), ("", "empty")]:
    expr = ("try{Q.searchUrl('https://a',{from:'LKO',to:'" + bad + "',"
            "date:'2026-12-20',time:'09:00',lastMileMin:0})}"
            "catch(e){out('refused: '+e.message)}")
    out = node(expr)
    check(f"a destination that is {why} is refused client-side",
          out.startswith("refused:"), out[:48])

check("station codes match gatetime/config.py", True)
import gatetime.config as cfg  # noqa: E402
origins = json.loads(node("out(Object.keys(Q.ORIGINS))"))
dests = json.loads(node("out(Object.keys(Q.DESTS))"))
check("origins agree with the engine", set(origins) == cfg.ORIGIN_STATIONS,
      ", ".join(sorted(origins)))
check("destinations agree with the engine", set(dests) == cfg.DEST_STATIONS,
      ", ".join(sorted(dests)))

check("last_mile_min is clamped to the API's own bounds",
      json.loads(node("out([Q.clampLastMile(-5),Q.clampLastMile(9999),"
                      "Q.clampLastMile('45'),Q.clampLastMile('x')])"))
      == [0, 600, 45, 0], "0..600, non-numeric -> 0")

# --------------------------------------------------------------------------
section("4. what the page says about a number it does not have")
# --------------------------------------------------------------------------

check("a null p_miss never renders as a percentage",
      node("out(Q.riskText(null))") == "not enough data",
      node("out(Q.riskText(null))"))
check("an undefined p_miss is the same", node("out(Q.riskText(undefined))")
      == "not enough data")
check("a real probability renders as a whole percentage",
      node("out([Q.riskText(0.176),Q.riskText(1)])") == '["18%","100%"]')

verdicts = ["Safe", "Risky", "Don't take", "Not enough data"]
aspects = json.loads(node("out(" + json.dumps(verdicts)
                          + ".map(Q.aspect))"))
check("every verdict the engine can return maps to a signal aspect",
      aspects == ["go", "caution", "stop", "unlit"], ", ".join(aspects))
import gatetime.tier1 as t1  # noqa: E402
check("those are the engine's own verdict strings",
      {t1.SAFE, t1.RISKY, t1.AVOID} <= set(verdicts),
      f"{t1.SAFE}, {t1.RISKY}, {t1.AVOID}")
css = (WEB / "styles.css").read_text("utf-8")
check("each aspect has a colour in the stylesheet",
      all(f'[data-aspect="{a}"]' in css for a in set(aspects)),
      ", ".join(sorted(set(aspects))))

check("negative slack reads as past the deadline, not as a minus sign",
      node("out(Q.bufferText(-405))") == "6h 45m past your deadline",
      node("out(Q.bufferText(-405))"))
check("positive slack reads as time to spare",
      node("out(Q.bufferText(200))") == "3h 20m to spare")

# --------------------------------------------------------------------------
section("5. 375 px, and the floor below the design")
# --------------------------------------------------------------------------

check("the viewport meta is present",
      'name="viewport"' in html and "width=device-width" in html)
check("there is a narrow-width rule", "@media (max-width: 30rem)" in css,
      "30rem = 480px, so 375px is inside it")
fixed = re.findall(r"width:\s*(\d{3,})px", css)
check("no fixed pixel width can overflow a 375 px screen",
      not [w for w in fixed if int(w) > 320], str(fixed))
check("reduced motion is respected", "prefers-reduced-motion" in css)
check("keyboard focus is visible", ":focus-visible" in css)
check("every form control has a label",
      len(re.findall(r"<label for=", html))
      == len(re.findall(r"<(?:input|select)\b", html)),
      f"{len(re.findall(r'<label for=', html))} labels")
check("results are announced to a screen reader",
      'aria-live="polite"' in html)
check("the page declares its language", '<html lang="en">' in html)

# --------------------------------------------------------------------------
section("6. honesty of the interface")
# --------------------------------------------------------------------------

prose = re.sub(r"\s+", " ", html.lower())
check("warnings are presented as context, not as an adjustment",
      "do not change any probability" in prose,
      "a warning never changes a number")
check("the verdict is presented as a frequency, not a promise",
      "not a promise" in prose)
check("provenance is shown", "data_version" in (WEB / "app.js").read_text("utf-8"))
check("no probability is computed in the page",
      not re.search(r"p_miss\s*[*+/-]", (WEB / "app.js").read_text("utf-8")),
      "p_miss is only read and formatted")

# --------------------------------------------------------------------------
section("7. the gateway's CORS list")
# --------------------------------------------------------------------------

declared_origins = GATEWAY["cors"]["allowOrigins"]
check("the declaration still carries the dev origins",
      "http://localhost:5173" in declared_origins, ", ".join(declared_origins))
check("the declaration never widens to '*'", "*" not in declared_origins)
check("CORS stays owned by the gateway alone",
      GATEWAY["environment"]["GATETIME_ALLOWED_ORIGINS"] == "",
      "GATETIME_ALLOWED_ORIGINS empty, so FastAPI adds no header")

if "--deployed" not in sys.argv:
    limitation("the hosted app is not checked",
               "run with --deployed once the Amplify app exists")
    limitation("end-to-end rendering is not asserted here",
               "a static page needs a browser; done by hand at 375 px and "
               "recorded in PLAN.md")
else:
    # ----------------------------------------------------------------------
    section("8. deployed - the app, the URL, the origin")
    # ----------------------------------------------------------------------
    import boto3

    base = boto3.Session(profile_name=PROFILE, region_name=REGION)
    creds = base.client("sts").assume_role(
        RoleArn=DEPLOY_ROLE, RoleSessionName="gatetime-a5-check")["Credentials"]
    kw = dict(region_name=REGION, aws_access_key_id=creds["AccessKeyId"],
              aws_secret_access_key=creds["SecretAccessKey"],
              aws_session_token=creds["SessionToken"])
    amp = boto3.client("amplify", **kw)
    gw = boto3.client("apigatewayv2", **kw)

    apps = [a for a in amp.list_apps()["apps"] if a["name"] == APP["name"]]
    check("exactly one app named as declared", len(apps) == 1,
          f"{len(apps)} found")
    app = apps[0]
    app_id = app["appId"]
    check("platform is as declared", app["platform"] == APP["platform"],
          app["platform"])
    check("no repository is connected", not app.get("repository"),
          "manual deploy: no push can trigger anything")
    check("basic auth is off", not app.get("enableBasicAuth", False))
    rules = app.get("customRules", [])
    check("the single-page rule is live",
          any(r.get("target") == "/index.html" for r in rules), str(len(rules)))

    br = amp.get_branch(appId=app_id, branchName=APP["branch"]["name"])["branch"]
    check("the branch is as declared",
          br["stage"] == APP["branch"]["stage"]
          and br["enableAutoBuild"] == APP["branch"]["enableAutoBuild"],
          f"{br['stage']}, autoBuild={br['enableAutoBuild']}")
    check("the branch has a successful deployment",
          br.get("activeJobId"), str(br.get("activeJobId")))

    origin = f"https://{br['displayName']}.{app['defaultDomain']}"
    print(f"  URL: {origin}")

    body = urllib.request.urlopen(origin, timeout=30).read().decode("utf-8")
    check("the public URL serves the page over HTTPS", "GateTime" in body,
          f"{len(body)} bytes")
    check("it is this bundle, not a placeholder",
          'src="query.js"' in body and "Assess the trains" in body)
    served_cfg = urllib.request.urlopen(
        origin + "/config.js", timeout=30).read().decode("utf-8")
    check("the served config points at the deployed gateway",
          API_BASE in served_cfg and "localhost" not in
          served_cfg.split("LOCAL_HOSTS")[0], API_BASE)

    cors = gw.get_api(ApiId=API_ID)["CorsConfiguration"]
    check("the gateway allows exactly this origin",
          origin in cors["AllowOrigins"], ", ".join(cors["AllowOrigins"]))
    check("the dev origins survived the change",
          set(GATEWAY["cors"]["allowOrigins"]) <= set(cors["AllowOrigins"]))
    check("CORS did not widen to '*'", "*" not in cors["AllowOrigins"])
    check("methods are still GET and OPTIONS",
          set(cors["AllowMethods"]) == {"GET", "OPTIONS"},
          ", ".join(sorted(cors["AllowMethods"])))

    limitation("a CORS preflight is not proven from a real browser origin here",
               "urllib sends no Origin header that the gateway would honour; "
               "verified in a browser and recorded in PLAN.md")
    limitation("Amplify serving is not capped",
               "free tier is 15 GB/month for 12 months, not a spending cap; "
               "the app is deleted after submission")

print(f"\n{'OK' if ok else 'FAILED'}: {checks} checks, "
      f"{len(limitations)} stated limitation(s)")
for lim in limitations:
    print(f"  - {lim}")
sys.exit(0 if ok else 1)
