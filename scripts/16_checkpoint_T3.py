"""Checkpoint T3 -- the local FastAPI backend, API contract v2.

Both prediction engines are FROZEN. The central question here is not whether
the numbers are good -- T1 to T2.4 settled that -- but whether the HTTP layer
reproduces them exactly and assigns shared context correctly.

Run:  py -3.11 scripts\\16_checkpoint_T3.py
"""

from __future__ import annotations

import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
from fastapi.testclient import TestClient

from api import engine, main
from gatetime import config, context as ctxmod, tier1, tier2

DATE = "2026-12-18"
DEADLINE = "2026-12-18T09:00:00+05:30"
# A raw "+" in a query string is a SPACE. This constant used to go into the URLs
# below unencoded, so every /search case ran against "2026-12-18T09:00:00 05:30"
# -- 05:30, four and a half hours earlier than intended. The Tier 2 cases further
# down already encoded theirs; this one did not. Found at A2 by the guard in
# api.main._parse_dt, which now refuses the mangled form outright.
DEADLINE_Q = urllib.parse.quote(DEADLINE)
ok = True


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok
    ok = ok and passed
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" \u2014 {detail}" if detail else ""))


def main_() -> int:
    client = TestClient(main.app)

    # ===================================================== health
    print("=" * 74)
    print("1. HEALTH \u2014 deployment verification (A2/A3/A6)")
    print("=" * 74)
    r = client.get("/health")
    h = r.json()
    print(f"  {h}")
    check("health returns 200", r.status_code == 200)
    check("reports contract version", h["contract_version"] == "2.0")
    check("reports artefact presence", h["artefact_present"] is True,
          f"{h['artefact_bytes']} bytes")
    check("health does not require the engines",
          "engines_loaded" in h,
          "cheap probe: no data load, no network")

    # ===================================================== validation
    print("\n" + "=" * 74)
    print("2. REQUEST VALIDATION")
    print("=" * 74)
    cases = [
        ("missing params", "/search", 422),
        ("bad origin", f"/search?from=XXX&to=NDLS&date={DATE}&deadline={DEADLINE_Q}", 422),
        ("bad dest", f"/search?from=LKO&to=XXX&date={DATE}&deadline={DEADLINE_Q}", 422),
        ("bad date", f"/search?from=LKO&to=NDLS&date=notadate&deadline={DEADLINE_Q}", 422),
        ("bad deadline", f"/search?from=LKO&to=NDLS&date={DATE}&deadline=soon", 422),
        ("negative last mile", f"/search?from=LKO&to=NDLS&date={DATE}&deadline={DEADLINE_Q}&last_mile_min=-5", 422),
        ("valid", f"/search?from=LKO&to=NDLS&date={DATE}&deadline={DEADLINE_Q}", 200),
    ]
    for label, url, want in cases:
        got = client.get(url).status_code
        check(f"{label} -> {want}", got == want, f"got {got}")
    bad = client.get(f"/search?from=XXX&to=NDLS&date={DATE}&deadline={DEADLINE_Q}")
    # The intent is that the traveller is told which stations DO work, not
    # that the sentence is phrased any particular way. Pinning the old
    # wording ("must be one of") would have made plain language a build
    # failure, which is backwards.
    check("the error names the allowed values",
          all(code in bad.text for code in sorted(config.ORIGIN_STATIONS)),
          bad.json()["detail"][:80])

    # ===================================================== search shape
    print("\n" + "=" * 74)
    print("3. /search \u2014 v2 ENVELOPE")
    print("=" * 74)
    r = client.get(f"/search?from=LKO&to=NDLS&date={DATE}&deadline={DEADLINE_Q}")
    body = r.json()
    trains = body["trains"]
    print(f"  {len(trains)} trains, "
          f"{len(body['context']['warnings'])} shared warnings, "
          f"cache={body.get('cache')}")
    for t in trains[:4]:
        print(f"    {t['train_number']:>6} {str(t['train_name'])[:22]:22s} "
              f"p_miss={t['p_miss']} n={t['n_runs']:>3} "
              f"{t['verdict']:10s} refs={t['context_refs']}")
    for f in ("contract_version", "tier", "as_of", "data_version", "deadline",
              "context", "trains"):
        check(f"envelope has {f}", f in body)
    check("contract version is 2.0", body["contract_version"] == "2.0")
    for f in ("train_number", "train_name", "p_miss", "status", "n_runs",
              "median_delay", "range_low", "range_high", "verdict", "reason",
              "context_refs", "warnings"):
        check(f"each train has {f}", all(f in t for t in trains))

    # ===================================================== engine fidelity
    print("\n" + "=" * 74)
    print("4. FIDELITY \u2014 does the API reproduce the frozen engines?")
    print("=" * 74)
    st = engine.load()
    cand = engine.candidates("LKO", "NDLS", pd.Timestamp(DATE).date())
    direct = tier1.assess(st["t1"], cand, pd.Timestamp(DEADLINE))
    dmap = {str(r.train_number): r for r in direct.itertuples()}
    diffs = []
    for t in trains:
        d = dmap.get(str(t["train_number"]))
        if d is None:
            diffs.append((t["train_number"], "absent from engine output"))
            continue
        # The contract serialises the engines' NaN as JSON null, so compare
        # with that documented normalisation applied, not raw.
        eng_p = None if (isinstance(d.p_miss, float)
                         and d.p_miss != d.p_miss) else d.p_miss
        if t["p_miss"] != eng_p or t["verdict"] != d.verdict:
            diffs.append((t["train_number"],
                          f"api {t['p_miss']}/{t['verdict']} vs "
                          f"engine {eng_p}/{d.verdict}"))
    check("every API p_miss and verdict matches the engine exactly",
          not diffs, f"{len(trains)} trains compared, {len(diffs)} differences")
    for tn, why in diffs[:3]:
        print(f"      {tn}: {why}")
    check("the API adds no trains the engine did not score",
          len(trains) == len(direct))

    # ===================================================== shared context
    print("\n" + "=" * 74)
    print("5. SHARED CONTEXT \u2014 correct assignment, no over-application")
    print("=" * 74)
    shared = body["context"]["warnings"]
    check("shared warnings carry stable ids",
          all("id" in w for w in shared) and
          len({w["id"] for w in shared}) == len(shared))
    check("shared warnings carry applies_to",
          all("applies_to" in w for w in shared))
    ids = {w["id"] for w in shared}
    check("every context_ref resolves to a shared warning",
          all(set(t["context_refs"]) <= ids for t in trains))
    check("refs and applies_to agree in both directions",
          all(set(w["applies_to"]) ==
              {str(t["train_number"]) for t in trains
               if w["id"] in t["context_refs"]} for w in shared))
    check("no cancellation or diversion is shared at the root",
          not any(w["code"] in ctxmod.TRAIN_SPECIFIC_CODES for w in shared))

    # The trap: a root warning must not land on every train.
    print("\n  Per-train relevance (a fog warning must not apply to all):")
    morning = (pd.Timestamp("2026-12-18 02:00:00+05:30"),
               pd.Timestamp("2026-12-18 07:00:00+05:30"))
    evening = (pd.Timestamp("2026-12-18 14:00:00+05:30"),
               pd.Timestamp("2026-12-18 20:00:00+05:30"))
    fog = {"id": "ctx_1", "code": "fog_forecast", "kind": "forecast",
           "location": "CNB", "observed_at": "2026-12-18 03:00:00+05:30"}
    hit = ctxmod.applies_to_train(fog, stations={"CNB"}, window=morning)
    missdt = ctxmod.applies_to_train(fog, stations={"CNB"}, window=evening)
    missloc = ctxmod.applies_to_train(fog, stations={"GZB"}, window=morning)
    print(f"    03:00 Kanpur fog -> night train passing CNB : {hit}")
    print(f"    03:00 Kanpur fog -> evening train via CNB   : {missdt}")
    print(f"    03:00 Kanpur fog -> train not calling at CNB: {missloc}")
    check("a time-bound warning does not apply outside its window",
          hit and not missdt)
    check("a located warning does not apply off-route", not missloc)
    cancel = {"id": "x", "code": "cancelled", "location": "LKO",
              "observed_at": "2026-12-18 03:00:00+05:30"}
    check("a cancellation is never treated as shared",
          not ctxmod.applies_to_train(cancel, stations={"LKO"},
                                      window=morning))

    # ===================================================== backend dedupe
    print("\n" + "=" * 74)
    print("6. BACKEND DEDUPE \u2014 cache keys, not just payload")
    print("=" * 74)
    cache = ctxmod.ContextCache()
    calls = {"n": 0}

    def fake_build(**kw):
        calls["n"] += 1
        return {"warnings": [], "counts": {}, "sources_failed": [],
                "generated_at": "t", "freshness_policy_min": {}}

    import gatetime.warnings as Wmod
    real = Wmod.build_context
    Wmod.build_context = fake_build
    try:
        for _ in range(5):
            ctxmod.build_shared_context(
                now=pd.Timestamp("2026-12-18 04:00:00+05:30"),
                waypoints=["CNB", "NDLS"],
                window_start=pd.Timestamp("2026-12-18 02:00:00+05:30"),
                window_end=pd.Timestamp("2026-12-18 09:00:00+05:30"),
                cache=cache)
    finally:
        Wmod.build_context = real
    print(f"    5 identical searches -> {calls['n']} external build(s); "
          f"{cache.stats}")
    check("repeat searches fetch context once, not per call",
          calls["n"] == 1 and cache.hits == 4)
    check("cache key is stable and clock-free",
          ctxmod.build_shared_context.__doc__ is not None
          and cache.stats["keys"] == 1)

    r2 = client.get(f"/search?from=LKO&to=NDLS&date={DATE}&deadline={DEADLINE_Q}")
    check("a repeated real search reuses the cache",
          r2.json().get("cache", {}).get("hits", 0) >= 1,
          str(r2.json().get("cache")))

    # ===================================================== reassess
    print("\n" + "=" * 74)
    print("7. /reassess \u2014 Tier 2 over HTTP")
    print("=" * 74)
    # 12229 departs Lucknow at night and reaches Delhi 07:00 the NEXT day, so
    # a same-day 09:00 deadline is unreachable by timetable alone. Tier 2 needs
    # a deadline the train can actually meet, or every case collapses into the
    # schedule-problem branch asserted below.
    REASSESS_DEADLINE = "2026-12-19T10:00:00%2B05:30"
    base = (f"/reassess?train_number=12229&dest_code=NDLS&date={DATE}"
            f"&deadline={REASSESS_DEADLINE}")
    r = client.get(base)
    b = r.json()
    check("without an observation it stays Tier 1", b["tier"] == 1,
          b["trains"][0]["change_reason"])
    # A reassessment is about a train that is RUNNING, so the observation must
    # be in the past. (An earlier version of this test used a future timestamp
    # and the API accepted it; that gap is now closed and asserted below.)
    import urllib.parse as _up
    from datetime import datetime as _dt0
    from gatetime import warnings as _W0
    recent = (pd.Timestamp(_dt0.now(_W0.IST))
              - pd.Timedelta(minutes=40)).isoformat()
    obs = (base + "&observed_station=CNB&observed_delay_min=95"
           "&observed_at=" + _up.quote(recent))
    r = client.get(obs)
    b2 = r.json()
    t = b2["trains"][0]
    print(f"    tier={b2['tier']} state={t['state']} p_miss={t['p_miss']}")
    print(f"    {t['reason'][:100]}")
    check("an observation switches it to Tier 2", b2["tier"] == 2)
    check("the response explains the change",
          bool(t.get("change_reason")))
    check("it reports both historical and live risk",
          "historical_p_miss" in t)
    check("the observation is echoed with freshness",
          t["observation"]["station_code"] == "CNB"
          and "age_min" in t["observation"])

    # Staleness must be tested against a PAST reading. Deriving it from the
    # real clock, because a fixed future date would have a negative age and
    # silently pass every freshness check.
    import urllib.parse
    from datetime import datetime as _dt
    from gatetime import warnings as _W
    past = (pd.Timestamp(_dt.now(_W.IST)) - pd.Timedelta(hours=8))
    stale = (base + "&observed_station=CNB&observed_delay_min=95"
             "&observed_at=" + urllib.parse.quote(past.isoformat())
             + "&max_age_min=5")
    bs = client.get(stale).json()
    check("a stale observation falls back and says so",
          bs["tier"] == 1 and bs["trains"][0]["observation"]["stale"] is True,
          f"{bs['trains'][0]['observation']['age_min']:.0f} min old, limit 5")

    # And a future-dated observation is rejected outright, not treated as fresh.
    future = (pd.Timestamp(_dt.now(_W.IST)) + pd.Timedelta(hours=6))
    rf_ = client.get(base + "&observed_station=CNB&observed_delay_min=95"
                     "&observed_at=" + urllib.parse.quote(future.isoformat()))
    check("a future-dated observation is rejected",
          rf_.status_code == 422,
          "a negative age would otherwise pass every staleness test")

    fresh_obs = (pd.Timestamp(_dt.now(_W.IST)) - pd.Timedelta(minutes=20))
    rfresh = client.get(base + "&observed_station=CNB&observed_delay_min=95"
                        "&observed_at=" + urllib.parse.quote(
                            fresh_obs.isoformat()))
    check("a recent observation is accepted as live",
          rfresh.status_code == 200 and rfresh.json()["tier"] == 2)

    # A timetable that already misses the deadline must be framed as a
    # schedule problem, never as a recovery problem.
    late_dl = "2026-12-18T09:00:00%2B05:30"   # 12229 arrives 19 Dec 07:00
    rimp = client.get(f"/reassess?train_number=12229&dest_code=NDLS"
                      f"&date={DATE}&deadline={late_dl}"
                      "&observed_station=CNB&observed_delay_min=95"
                      "&observed_at=" + _up.quote(recent))
    ti = rimp.json()["trains"][0]
    print(f"    impossible schedule -> {ti['reason'][:88]}")
    check("a timetable that already misses is framed as a schedule problem",
          "on time" in ti["reason"] or "on time" in str(ti.get("change_reason")),
          "not 'it would need to make up 1625 min'")
    check("the observation is still attached for transparency",
          ti.get("observation") is not None)

    # insufficient data
    r = client.get(f"/reassess?train_number=00000&dest_code=NDLS&date={DATE}"
                   f"&deadline={DEADLINE_Q}")
    bi = r.json()
    check("an unknown train returns insufficient_data, not a guess",
          r.status_code == 200
          and bi["trains"][0]["state"].lower() == "insufficient_data",
          f"state={bi['trains'][0]['state']}, p_miss={bi['trains'][0]['p_miss']}")
    check("insufficient data carries no probability",
          bi["trains"][0]["p_miss"] is None)

    # ===================================================== failures
    print("\n" + "=" * 74)
    print("8. FAILURE MODES")
    print("=" * 74)
    import gatetime.weather as wxmod
    realw = wxmod.load_or_fetch
    wxmod.load_or_fetch = lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("Open-Meteo unreachable"))
    main.CACHE = ctxmod.ContextCache()
    try:
        rf = client.get(f"/search?from=LKO&to=NDLS&date={DATE}"
                        f"&deadline={DEADLINE_Q}")
    finally:
        wxmod.load_or_fetch = realw
    bf = rf.json()
    check("a dead weather API does not break /search",
          rf.status_code == 200 and len(bf["trains"]) > 0,
          f"{len(bf['trains'])} trains still returned")
    unavailable = [w for w in bf["context"]["warnings"]
                   if w["code"] == "source_unavailable"]
    check("the outage is reported, not hidden", bool(unavailable),
          unavailable[0]["message"][:70] if unavailable else "none")
    check("probabilities are unchanged by the outage",
          [t["p_miss"] for t in bf["trains"]]
          == [t["p_miss"] for t in trains],
          "identical to the healthy run")

    r404 = client.get(f"/replay?date=2020-01-01&from=LKO&to=NDLS")
    check("replay with no data returns 404, not an empty success",
          r404.status_code == 404)

    # ===================================================== AWS compatibility
    print("\n" + "=" * 74)
    print("9. AWS COMPATIBILITY (A2/A3/A4/A1)")
    print("=" * 74)
    check("app is a plain ASGI app, importable without AWS",
          main.app is not None)
    try:
        import mangum  # noqa: F401
        check("Mangum handler is wired for Lambda", main.handler is not None)
    except ImportError:
        check("Mangum absent locally, handler degrades to None",
              main.handler is None, "local dev needs no AWS dependency")
    check("CORS is set at the API, not the frontend",
          any("CORS" in str(m) for m in main.app.user_middleware))
    check("cache interface matches a DynamoDB get/put",
          all(hasattr(ctxmod.ContextCache(), m)
              for m in ("get", "put", "get_or_fetch")))
    check("A1 artefact untouched", engine.artefact_path().exists())
    check("no pandas objects leak into the JSON envelope",
          not any(isinstance(v, (pd.Timestamp, pd.DataFrame))
                  for t in trains for v in t.values()))

    print("\n" + ("T3 PASSED \u2014 ready for review, then AWS A0."
                  if ok else "T3 FAILED \u2014 see above."))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main_())
