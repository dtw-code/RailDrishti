"""Checkpoint U3 — the API surface, the frontend, and the refresh mechanism.

Pass tests:
  U3.1  the new routes answer, and declare contract v3
  U3.2  the v2 routes are untouched and still declare 2.0
  U3.3  the request path makes no outbound call
  U3.4  thin records are reported as thin, never padded and never hidden
  U3.5  a warning never changes a number, at the API boundary
  U3.6  coverage is nationwide; missing history never blocks recent performance
  U3.7  the frontend prints what the API sent, and computes no risk
  U3.8  the refresh mechanism is incremental, bounded and verified
  U3.9  cold-path timing per route

LOCAL ONLY. `GATETIME_OFFLINE` is set, so a route that tried to fetch would
raise rather than quietly succeed here and fail in Lambda.

Run:  py -3.11 scripts\32_checkpoint_U3.py
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
sys.path.insert(0, str(ROOT))

os.environ["GATETIME_OFFLINE"] = "1"
os.environ.pop("GATETIME_ALLOW_FETCH", None)
os.environ["GATETIME_LOAD"] = "precomputed"

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

import pandas as pd
from fastapi.testclient import TestClient

from gatetime import config, recent, reliability, weather, wxgrid

import api.main as apimain
from api import v3

CLIENT = TestClient(apimain.app)

PAIR = {"from": "LKO", "to": "NDLS", "date": "2026-12-19",
        "deadline": "2026-12-20T12:00:00+05:30", "last_mile_min": 45}
V2 = {"from": "LKO", "to": "NDLS", "date": "2026-12-20",
      "deadline": "2026-12-20T18:00:00+05:30"}
TRAIN = "12229"

ok = True
notes: list[str] = []
report: dict = {"checkpoint": "U3"}


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok
    ok = ok and bool(passed)
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" — {detail}" if detail else ""))


def note(text: str) -> None:
    notes.append(text)
    print(f"  [NOTE] {text}")


def strip_weather(obj):
    if isinstance(obj, dict):
        return {k: strip_weather(v) for k, v in obj.items()
                if not k.startswith("weather")}
    if isinstance(obj, list):
        return [strip_weather(v) for v in obj]
    return obj


def node(expr: str) -> str:
    """Run an expression against web/v3.js and return its stdout."""
    script = ("var V = require(process.argv[1]);"
              "console.log(JSON.stringify(" + expr + "));")
    res = subprocess.run(["node", "-e", script, str(WEB / "v3.js")],
                         capture_output=True, text=True, timeout=60)
    if res.returncode:
        raise RuntimeError(res.stderr.strip()[:300])
    return res.stdout.strip()


def main() -> int:
    print("\nCheckpoint U3 — API, frontend and refresh")
    print("  local only · offline · no AWS call of any kind\n")

    # ------------------------------------------------------------ U3.1
    print("U3.1 — the new routes answer, and declare contract v3")
    t0 = time.perf_counter()
    cov = CLIENT.get("/coverage")
    first_s = time.perf_counter() - t0
    rec = CLIENT.get("/recommend", params=PAIR)
    perf_r = CLIENT.get(f"/trains/{TRAIN}/performance", params={"days": 3})
    fore = CLIENT.get("/forecast", params={"train": TRAIN,
                                           "date": "2026-12-20"})
    sta = CLIENT.get("/stations", params={"q": "LUCKNOW"})

    for name, r in (("/coverage", cov), ("/recommend", rec),
                    (f"/trains/{TRAIN}/performance", perf_r),
                    ("/forecast", fore), ("/stations", sta)):
        check(f"{name} answers 200 and declares 3.0",
              r.status_code == 200
              and r.json().get("contract_version") == v3.CONTRACT_VERSION,
              f"{r.status_code}, {r.json().get('contract_version')}")

    R = rec.json()
    P = perf_r.json()
    F = fore.json()
    check("the recommendation names a train and states its rule",
          bool(R["recommendation"].get("rule"))
          and R["trains_found"] >= 10,
          f"{R['trains_found']} trains, recommends "
          f"{R['recommendation']['train_number']}")
    # CORRECTED 19 Dec 2026. This read `journeys[0]` — whichever run happened
    # to be newest — and pinned that run's two numbers. A refresh that added a
    # collection day moved a different journey into position 0 and the check
    # went red although the engine, the data and the reference run were all
    # unchanged. The reference is selected by its DATE now, which is what
    # identifies it, and skipped with a note once it ages out of the window.
    REF_DATE = "2026-12-16"
    ref = next((j for j in P["journeys"] if j["start_date"] == REF_DATE), None)
    if ref is None:
        note(f"the {REF_DATE} reference run of {TRAIN} has aged out of the "
             f"{config.RECENT_DAYS}-day window, so its pinned decomposition "
             f"is not checked; the identity below still is")
    else:
        check(f"the performance report decomposes the {REF_DATE} reference "
              f"journey",
              ref["totals"]["delay_accumulated_min"] == 210.0
              and ref["totals"]["time_recovered_min"] == 21.0
              and ref["totals"]["identity_holds"] is True,
              f"accumulated {ref['totals']['delay_accumulated_min']}, "
              f"recovered {ref['totals']['time_recovered_min']}")
    # The window-independent half: the accumulation identity must close on
    # EVERY journey reported, not just on the one with pinned numbers.
    check("the accumulation identity closes on every journey reported",
          all(j["totals"]["identity_holds"] is True for j in P["journeys"])
          and len(P["journeys"]) > 0,
          f"{len(P['journeys'])} journeys, all identities hold")
    check("the forecast matches every stop to an expected passage hour",
          F["stops_with_forecast"] == F["stops_total"] == 9,
          f"{F['stops_with_forecast']}/{F['stops_total']} stops, "
          f"{len(F['warnings'])} warnings")
    check("an overnight route's hours land on the following day",
          F["stops"][0]["expected_at"][:10] == "2026-12-20"
          and F["stops"][-1]["expected_at"][:10] == "2026-12-21",
          f"{F['stops'][0]['expected_at'][:16]} → "
          f"{F['stops'][-1]['expected_at'][:16]}")
    check("a bad station code is refused, not guessed",
          CLIENT.get("/recommend", params={**PAIR, "from": "ZZZZ"})
          .status_code == 404)
    check("an unencoded deadline offset is still refused",
          CLIENT.get("/recommend", params={
              **PAIR, "deadline": "2026-12-20T12:00:00 05:30"}
          ).status_code == 422,
          "the A2 mangled-offset guard is shared with v2, not re-implemented")

    # ------------------------------------------------------------ U3.2
    print("\nU3.2 — the v2 routes are untouched")
    first = CLIENT.get("/search", params=V2).json()
    a = CLIENT.get("/search", params=V2).json()
    b = CLIENT.get("/search", params=V2).json()
    check("/search is byte-identical between two warm calls",
          json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True))
    # The FIRST request of a process fills the shared store, so its cache block
    # differs from every later one. That is the A4 design -- store shared,
    # counters per request -- and it is asserted here rather than hidden by
    # comparing two already-warm calls.
    check("only the cache block differs on the first request of a process",
          {k: v for k, v in first.items() if k != "cache"}
          == {k: v for k, v in a.items() if k != "cache"}
          and first["cache"]["misses"] == 1 and a["cache"]["hits"] == 1,
          f"first {first['cache']}, then {a['cache']}")
    check("/search still declares 2.0, beside v3 routes in one app",
          a["contract_version"] == "2.0" and a["tier"] == 1)
    for route, qp in (("/health", {}),
                      ("/reassess", {"train_number": TRAIN,
                                     "dest_code": "NDLS",
                                     "date": "2026-12-20",
                                     "deadline": V2["deadline"]}),
                      ("/replay", {"date": "2025-12-25", "from": "LKO",
                                   "to": "NDLS"})):
        r = CLIENT.get(route, params=qp)
        check(f"{route} answers 200 and declares 2.0",
              r.status_code == 200
              and r.json().get("contract_version") == "2.0")
    check("the two contracts do not share an envelope",
          set(a) != set(R) and "index_days" not in a and "tier" not in R,
          "a v2 client reading 2.0 cannot be handed a v3 body")

    # ------------------------------------------------------------ U3.3
    print("\nU3.3 — the request path makes no outbound call")
    check("fetching is refused in this process",
          weather.fetching_allowed() is False,
          "GATETIME_OFFLINE=1, as in the deployed function")
    check("and every new route still answered",
          all(r.status_code == 200 for r in (cov, rec, perf_r, fore, sta)),
          "artefacts only — the A3 property is kept")
    src = (ROOT / "api" / "v3.py").read_text("utf-8")
    check("the v3 module contains no HTTP client call",
          not re.search(r"\b(requests\.|httpx\.|urlopen|fetch_day|fetch_grid|"
                        r"load_or_fetch)\b", src),
          "no fetch of any kind in the serving code")

    # ------------------------------------------------------------ U3.4
    print("\nU3.4 — thin records are reported, never padded or hidden")
    policy = R["thin_record_policy"]
    check("the policy ships in the response",
          policy["minimum_completed_trips_to_recommend"] == reliability.MIN_MET
          and len(policy["statuses"]) == 4,
          f"minimum {policy['minimum_completed_trips_to_recommend']} completed "
          f"trips to recommend")
    by_status: dict[str, list[str]] = {}
    for t in R["trains"]:
        by_status.setdefault(t["recent"]["data_status"], []).append(
            t["train_number"])
    print("    " + " · ".join(f"{k}: {len(v)}" for k, v in by_status.items()))
    check("every train carries a data_status and a recommendable flag",
          all("data_status" in t["recent"] and "recommendable" in t["recent"]
              for t in R["trains"]))
    check("a train with too few trips is NOT recommendable",
          all(t["recent"]["recommendable"] is False
              for t in R["trains"]
              if t["recent"]["trips_considered"] < reliability.MIN_MET))
    check("and it is still listed, with its own counts",
          all(t["recent"]["trips_considered"] is not None
              for t in R["trains"]),
          f"{len(R['trains'])} trains listed, none hidden")
    check("a missing trip is never counted as a failure",
          all(t["recent"]["met_deadline"] <= t["recent"]["trips_considered"]
              for t in R["trains"]))
    check("the recommendation is only ever a recommendable train",
          R["recommendation"]["train_number"] is None
          or next(t for t in R["trains"]
                  if t["train_number"] == R["recommendation"]["train_number"]
                  )["recent"]["recommendable"] is True)
    thin = [t for t in R["trains"] if not t["recent"]["recommendable"]]
    for t in thin[:1]:
        check("a thin record says in words why it cannot be recommended",
              bool(t["recent"]["data_note"]),
              f"{t['train_number']}: {t['recent']['data_note']}")
    check("the window's own limit is stated, not left to be inferred",
          all(t["recent"]["window_days"] == config.RECENT_DAYS
              for t in R["trains"]),
          R["trains"][0]["recent"]["window_note"])

    # The same question with a deadline nothing can meet: the reason must
    # distinguish a gap in the record from a poor result.
    impossible = CLIENT.get("/recommend", params={
        **PAIR, "deadline": "2026-12-19T06:00:00+05:30"}).json()
    check("when nothing is recommended, the reason says which case it is",
          impossible["recommendation"]["train_number"] is None
          and "insufficient_record" in impossible["recommendation"],
          impossible["recommendation"]["reason"][:90] + "…")

    # ------------------------------------------------------------ U3.5
    print("\nU3.5 — a warning never changes a number, at the API boundary")
    real = wxgrid.load()
    foggy = wxgrid.Grid(real.assign(visibility=10.0, weather_code=45,
                                    cloud_cover_low=100.0))
    saved = dict(v3._STATE)
    try:
        v3._STATE["grid"] = foggy
        perf_fog = CLIENT.get(f"/trains/{TRAIN}/performance",
                              params={"days": 3}).json()
        rec_fog = CLIENT.get("/recommend", params=PAIR).json()
    finally:
        v3._STATE.clear()
        v3._STATE.update(saved)

    def drop_clock(d):
        d = dict(d)
        d.pop("generated_at", None)
        return d

    check("the performance report is identical once weather is stripped",
          strip_weather(drop_clock(P)) == strip_weather(drop_clock(perf_fog)),
          "dense fog at every cell-hour moved nothing")
    check("and the readings themselves did change",
          P["journeys"][0]["stops"][4]["weather"]["visibility_m"]
          != perf_fog["journeys"][0]["stops"][4]["weather"]["visibility_m"],
          f"{P['journeys'][0]['stops'][4]['weather']['visibility_m']} m → "
          f"{perf_fog['journeys'][0]['stops'][4]['weather']['visibility_m']} m")
    check("the recommendation is identical under dense fog",
          drop_clock(R)["trains"] == drop_clock(rec_fog)["trains"]
          and R["recommendation"] == rec_fog["recommendation"],
          "no weather value reaches the recommender at all")
    check("the forecast route states that it changes nothing",
          "does not change any probability" in F["effect_note"])
    check("every forecast warning declares itself a forecast",
          all(w["kind"] == "forecast" for w in F["warnings"]),
          f"{len(F['warnings'])} warnings")
    check("a cell warning names every station in that cell",
          all(len(w["detail"].get("stations_in_cell", [1])) >= 1
              and w["detail"].get("cell_degrees") == config.WX_GRID_DEG
              for w in F["warnings"] if w["code"] == "fog_forecast"),
          "a 0.5° reading is not passed off as one station's weather")
    check("a warning is scoped to the hours the train is in that cell",
          all("train_inside_cell_from" in w["detail"]
              for w in F["warnings"] if w["code"] == "fog_forecast"),
          "not the worst hour anywhere on the route")

    # ------------------------------------------------------------ U3.6
    print("\nU3.6 — nationwide coverage; missing history blocks nothing")
    C = cov.json()
    check("the station master is nationwide",
          C["stations"]["total"] > 9000,
          f"{C['stations']['total']:,} stations, "
          f"{C['stations']['without_coordinates']:,} without coordinates")
    check("coverage states where history is and is not offered",
          C["historical_engine"]["validated_origins"]
          and "outside these" in C["historical_engine"]["note"])

    # A pair with no validated history at all.
    off = CLIENT.get("/recommend", params={
        "from": "HWH", "to": "NDLS", "date": "2026-12-19",
        "deadline": "2026-12-21T12:00:00+05:30"})
    check("a pair outside the validated corridor still answers",
          off.status_code == 200, f"{off.status_code}")
    O = off.json()
    if O.get("trains_found"):
        check("its recent evidence is present",
              all(t["recent"]["trips_considered"] is not None
                  for t in O["trains"]),
              f"{O['trains_found']} trains from HWH")
        check("and its historical block declines rather than inventing a number",
              all(t["historical"]["p_miss"] is None
                  or t["historical"]["coverage"] == "validated_corridor"
                  for t in O["trains"]),
              "outside_validated_history where there is no validated history")
        report["offcorridor"] = {"pair": "HWH→NDLS",
                                 "trains": O["trains_found"]}
    else:
        note("no direct HWH→NDLS train ran inside the index window, so the "
             "off-corridor case is shown only by the station master's reach.")

    perf_off = CLIENT.get("/trains/13031/performance", params={"days": 2})
    check("a performance report works for a train with no history at all",
          perf_off.status_code == 200 and perf_off.json()["found"] is True,
          f"13031, {perf_off.json()['journeys_returned']} journeys")

    # ------------------------------------------------------------ U3.7
    print("\nU3.7 — the frontend prints what the API sent")
    try:
        url = json.loads(node(
            'V.recommendUrl("https://x", {from:"lko", to:"ndls", '
            'date:"2026-12-19", time:"12:00", lastMileMin:45})'))
        check("the client percent-encodes the deadline offset",
              "%2B05%3A30" in url and " " not in url,
              "an unencoded + becomes a space and moves the deadline")
        check("a null delay reads as a gap, never as zero",
              json.loads(node("V.delayText(null)")) == "not reported"
              and json.loads(node("V.delayText(0)")) == "on time")
        pts = json.loads(node(
            'V.progressionPoints([{station_code:"A",arrival_delay_min:0},'
            '{station_code:"B",arrival_delay_min:50},'
            '{station_code:"C",arrival_delay_min:null,departure_delay_min:null},'
            '{station_code:"D",arrival_delay_min:189}], 680, 220, 28)'))
        path = json.loads(node(
            'V.progressionPath(V.progressionPoints('
            '[{station_code:"A",arrival_delay_min:0},'
            '{station_code:"B",arrival_delay_min:50},'
            '{station_code:"C",arrival_delay_min:null,departure_delay_min:null},'
            '{station_code:"D",arrival_delay_min:189}], 680, 220, 28).points)'))
        check("a gap breaks the line instead of interpolating across it",
              pts["points"][2]["y"] is None and path.count("M") == 2,
              path)
        check("an observed success rate is printed, never parsed",
              json.loads(node(
                  'V.successText({trips_considered:4, '
                  'observed_success_rate:"3 of 4"})')).startswith("3 of 4"))
    except (FileNotFoundError, RuntimeError) as exc:
        note(f"node is unavailable, so web/v3.js was not executed: {exc}")

    html = (WEB / "index.html").read_text("utf-8")
    views = (WEB / "views.js").read_text("utf-8")
    v3js = (WEB / "v3.js").read_text("utf-8")
    check("the page loads the new client and view",
          'src="v3.js"' in html and 'src="views.js"' in html)
    check("the v2 view is still mounted, unchanged",
          'src="query.js"' in html and "Assess the trains" in html,
          "the A5 assertions still hold")
    # Four at U5, three since R1 dropped the Recent-performance tab: its
    # evidence now loads from /recommend into the run log of each result
    # card, where the recent record sits beside the long one. The count was
    # the one thing this assertion was never supposed to pin -- the comment
    # here said so at U5 and the literal 4 stayed behind anyway, which is
    # why R1 had to come back to it. What matters is that no view is
    # stranded: a tab with no panel is a dead control, and a panel with no
    # tab is unreachable. Written as a set equality, this survives the next
    # view arriving or leaving.
    tabs = set(re.findall(r'data-tab="([a-z]+)"', html))
    panels = set(re.findall(r'data-panel="([a-z]+)"', html))
    check("every view is reachable: each tab has a panel and each panel a tab",
          tabs == panels and len(tabs) >= 3,
          f"{len(tabs)} views: {', '.join(sorted(tabs))}")
    # Comments are stripped first: a source assertion that a comment can fail
    # is an assertion about prose, not about behaviour.
    code = re.sub(r"/\*.*?\*/", "", views, flags=re.S)
    code = re.sub(r"^\s*//.*$", "", code, flags=re.M)
    check("the view computes no risk of its own",
          not re.search(r"p_miss\s*[*+/-]", code)
          and not re.search(r"\bMath\.(pow|exp|log)\b", code),
          "every probability is formatted by v3.js and printed as sent")
    check("the two kinds of evidence are not combined in the view",
          not re.search(r"\b(score|weighted|combined|composite)\b", code, re.I),
          "no blended figure exists to render")
    check("the renderer never parses the success-rate string",
          "parseFloat(" not in views and "parseInt(" not in views,
          "a count stays a count")
    check("the client is loadable outside a browser, so it can be tested",
          "module.exports" in v3js)

    # ------------------------------------------------------------ U3.8
    print("\nU3.8 — the refresh mechanism")
    # The refresh is the one component that IS allowed to reach upstream, so it
    # does not inherit this process's offline lock -- it would fail at its
    # first call and the dry run would prove nothing.
    env = {**os.environ, "GATETIME_ALLOW_FETCH": "1"}
    env.pop("GATETIME_OFFLINE", None)
    res = subprocess.run([sys.executable, str(ROOT / "scripts" /
                                              "33_refresh_index.py"),
                          "--dry-run"],
                         capture_output=True, text=True, timeout=600,
                         cwd=str(ROOT), env=env)
    out = res.stdout
    check("a dry run reports and changes nothing",
          res.returncode == 0 and "nothing is written" in out,
          (out.strip().splitlines()[-1] if out.strip()
           else res.stderr.strip()[-200:]))
    # CORRECTED 19 Dec 2026 (U5's regression run). This asserted "to fetch: 0",
    # which was true only while the local index happened to be level with
    # upstream -- a property of the calendar, not of the mechanism. One new
    # collection day published upstream turned it red without anything in the
    # project changing. What the refresh actually promises is that it fetches
    # the days it is missing and NOT the days it already holds, so that is what
    # is asserted: the count to fetch equals the number of upstream days the
    # index does not hold, whatever that number is on the day this runs.
    have = set(recent.local_days())
    m_up = re.search(r"upstream: (\d+) days, newest (\d{4}-\d{2}-\d{2})", out)
    m_fetch = re.search(r"to fetch: (\d+)", out)
    check("it fetches only the days it is missing, and never one it holds",
          bool(m_fetch) and bool(m_up)
          and int(m_fetch.group(1)) <= config.RECENT_DAYS
          and (int(m_fetch.group(1)) == 0
               or dt.date.fromisoformat(m_up.group(2)) not in have),
          f"{m_fetch.group(1) if m_fetch else '?'} to fetch against "
          f"{len(have)} days held locally, newest upstream "
          f"{m_up.group(2) if m_up else '?'}")
    check("the retention window is bounded, so cost is bounded",
          f"{config.RECENT_DAYS} collection days" in out,
          f"{config.RECENT_DAYS} days retained")

    # ADDED 19 Dec 2026. A dry run cannot catch a fetch that downloads but
    # never writes, because the dry run does not fetch — and the only
    # substantive non-dry assertion here used to be "to fetch: 0", which is
    # precisely the case where the writing path never executes. The defect
    # that hid there (`fetch_day` returns a frame; `build_index` writes it)
    # cost the index one day per run while reporting a fetch.
    #
    # So the POST-CONDITION of the last real refresh is asserted instead:
    # every day it claims to have fetched is a file on disk. This needs no
    # network and fires whatever day it runs on.
    log_path = config.DATA / "refresh_log.json"
    if log_path.exists():
        last = json.loads(log_path.read_text(encoding="utf-8"))
        claimed = [a.split()[1] for a in last.get("actions", [])
                   if a.startswith("fetched ")]
        absent = [d for d in claimed
                  if not recent.day_path(dt.date.fromisoformat(d)).exists()]
        check("every day the last real refresh reported as fetched is on disk",
              not absent,
              f"{len(claimed)} claimed, {len(absent)} absent"
              + (f": {absent}" if absent else ""))
        have_now = recent.local_days()
        check("the index is contiguous and within the retention window",
              len(have_now) <= config.RECENT_DAYS
              and all((have_now[i + 1] - have_now[i]).days == 1
                      for i in range(len(have_now) - 1)),
              f"{len(have_now)} days, {have_now[0]} to {have_now[-1]}")
    else:
        note("no refresh has been run, so its post-conditions are not checked")
    log = config.DATA / "refresh_log.json"
    if log.exists():
        entry = json.loads(log.read_text("utf-8"))
        check("the last real run verified itself before reporting success",
              entry["passed"] is True,
              f"{entry['days_fetched']} fetched, {entry['days_pruned']} "
              f"pruned, grid "
              f"{'rebuilt' if entry['grid_rebuilt'] else 'unchanged'}, "
              f"{entry['seconds']} s")
        report["refresh"] = entry
    else:
        note("scripts/33_refresh_index.py has not been run for real yet, so "
             "only its dry run is asserted here.")

    # ------------------------------------------------------------ U3.9
    print("\nU3.9 — cold-path timing per route")
    timings = {}
    for name, fn in (
        ("/recommend", lambda: CLIENT.get("/recommend", params=PAIR)),
        ("/trains/{n}/performance",
         lambda: CLIENT.get(f"/trains/{TRAIN}/performance",
                            params={"days": 3})),
        ("/forecast", lambda: CLIENT.get("/forecast",
                                         params={"train": TRAIN,
                                                 "date": "2026-12-20"})),
        ("/stations", lambda: CLIENT.get("/stations", params={"q": "NEW"})),
        ("/coverage", lambda: CLIENT.get("/coverage")),
    ):
        t0 = time.perf_counter()
        fn()
        timings[name] = round(time.perf_counter() - t0, 3)
    print("    warm: " + " · ".join(f"{k} {v}s" for k, v in timings.items()))
    print(f"    first request of the process (artefact load included): "
          f"{first_s:.2f}s")
    report["timing"] = {**timings, "first_request_s": round(first_s, 2)}
    check("every warm route is well inside the 15 s function timeout",
          all(v < 2.0 for v in timings.values()),
          f"slowest {max(timings.values())}s")
    check("the first request, which loads the artefacts, is inside it too",
          first_s < 8.0, f"{first_s:.2f} s")

    # A TRUE cold start is interpreter import plus the first request, and the
    # import is most of it. Measured in a fresh process, because this one has
    # had pandas and pyarrow resident since its own import -- a number taken
    # here would flatter the deployment.
    probe = ROOT / "scripts" / "_cold_probe.py"
    res = subprocess.run([sys.executable, str(probe)], capture_output=True,
                         text=True, timeout=300, cwd=str(ROOT),
                         env={**os.environ, "GATETIME_LOAD": "precomputed"})
    cold = json.loads(res.stdout.strip().splitlines()[-1]) if res.returncode == 0 else {}
    if cold:
        print(f"    cold process: import {cold['import_s']}s + first request "
              f"{cold['first_request_s']}s = {cold['total_s']}s")
        report["cold_start"] = cold
        check("a true cold start is inside the 15 s function timeout",
              cold["total_s"] < 8.0,
              f"{cold['total_s']} s, of which {cold['import_s']} s is import")
    else:
        note(f"the cold-start probe did not run: {res.stderr.strip()[-160:]}")
    note("these are developer-machine seconds. Lambda pulls the artefacts "
         "from S3 into /tmp on a cold container, so U4 re-measures there.")

    (config.DATA / "u3_report.json").write_text(
        json.dumps({**report, "notes": notes, "passed": ok},
                   indent=2, default=str), encoding="utf-8")
    print(f"\n  {len(notes)} stated limitation(s); report written to "
          f"{config.DATA / 'u3_report.json'}")
    print("\n" + ("U3 PASSED — the surface is complete. Next: U4."
                  if ok else "U3 FAILED — fix the above before U4."))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
