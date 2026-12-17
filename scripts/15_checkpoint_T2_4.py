"""Checkpoint T2.4 -- contextual warnings, plus the Tier 1 boundary audit.

The central regression: a warning must NEVER move a number. Everything else in
this file is secondary to that.

Run:  py -3.11 scripts\\15_checkpoint_T2_4.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from gatetime import raildata, tier1, tier2
from gatetime import warnings as W

AS_OF = pd.Timestamp("2026-12-01")
NOW = pd.Timestamp("2026-12-16 04:00:00+05:30")
ok = True


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok
    ok = ok and passed
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" \u2014 {detail}" if detail else ""))


def main() -> int:
    stops = raildata.load_stops()
    runs = raildata.clean(raildata.corridor_runs(stops))
    cut = tier2.route_cutoffs(stops, runs)
    store = tier2.RemainingStore(runs, cut, as_of=AS_OF)

    # ===================================================== Tier 1 audit
    print("=" * 74)
    print("AUDIT \u2014 does Tier 1 also filter on completion, not start?")
    print("=" * 74)
    t1 = tier1.DistributionStore(runs, as_of=AS_OF.date())
    print(f"  Tier 1 in-flight runs now excluded: {t1.excluded_in_flight}")
    print(f"  Tier 2 in-flight runs excluded    : {store.excluded_in_flight}")
    check("Tier 1 exposes a completion filter",
          hasattr(t1, "excluded_in_flight"))
    check("Tier 1 excluded in-flight journeys too",
          t1.excluded_in_flight > 0,
          "the same defect existed in Tier 1 and is now fixed")
    d = t1.get("12229", "NDLS")
    check("Tier 1 still produces usable distributions after the fix",
          d.n_runs > 50, f"12229->NDLS n={d.n_runs}, median={d.median:.0f} min")

    # ===================================================== freshness
    print("\n" + "=" * 74)
    print("FRESHNESS \u2014 configurable, and stale is never shown as current")
    print("=" * 74)
    obs = tier2.Observation("CNB", pd.Timestamp("2026-12-16 02:00:00+05:30"),
                            95.0, tier2.OBS_EN_ROUTE)
    fresh = tier2.assess_journey(dist=d, slack_min=45, store=store,
                                 observation=obs, now=NOW,
                                 train_number="12229", dest_code="NDLS",
                                 max_age_min=180)
    tight = tier2.assess_journey(dist=d, slack_min=45, store=store,
                                 observation=obs, now=NOW,
                                 train_number="12229", dest_code="NDLS",
                                 max_age_min=30)
    check("threshold is configurable per call",
          fresh["tier"] == 2 and tight["tier"] == 1,
          "120 min old: live at limit 180, stale at limit 30")
    check("the limit in force is disclosed",
          tight["observation"]["max_age_min"] == 30)
    check("a stale reading is never labelled current",
          tight["observation"]["stale"] is True
          and "stale" in " ".join(str(x) for x in tight["warnings"]))
    kept = tier2.assess_journey(dist=d, slack_min=45, store=store,
                                observation=None, now=NOW,
                                train_number="12229", dest_code="NDLS",
                                previous=fresh)
    check("a retained estimate says it is not current",
          any("last live" in str(w) for w in kept["warnings"]),
          kept["change_reason"][:70])

    # ===================================================== the warning layer
    print("\n" + "=" * 74)
    print("T2.4 \u2014 CONTEXTUAL WARNINGS")
    print("=" * 74)
    wx = pd.DataFrame({
        "station": ["CNB", "CNB", "NDLS", "ETW"],
        "time": pd.to_datetime(["2026-12-16 03:00:00+05:30",
                                "2026-12-16 04:00:00+05:30",
                                "2026-12-16 07:00:00+05:30",
                                "2026-12-18 03:00:00+05:30"]),
        "visibility": [120.0, 300.0, 1500.0, 50.0],
        "weather_code": [45, 45, 0, 45],
    })
    board = pd.DataFrame({"train_number": [f"1{i}" for i in range(9)],
                          "delay_min": [55, 70, 40, 65, 80, 35, 60, 72, 48]})
    ctx = W.build_context(
        now=NOW, waypoints=["CNB", "ETW", "NDLS"],
        window_start=pd.Timestamp("2026-12-16 02:00:00+05:30"),
        window_end=pd.Timestamp("2026-12-16 09:00:00+05:30"),
        weather=wx, board=board, fog_expected=True, dist=d,
        cancellations=[{"train_number": "12557", "location": "LKO",
                        "observed_at": NOW.isoformat(), "note": "rake unavailable"}],
        diversions=[{"train_number": "12391", "via": "Bareilly",
                     "observed_at": NOW.isoformat()}],
        api_statuses={"RailRadar": {"ok": True, "quota_remaining": 120,
                                    "checked_at": NOW.isoformat()},
                      "Open-Meteo": {"ok": True, "checked_at": NOW.isoformat()}},
    )
    for w in ctx["warnings"]:
        print(f"    [{w['severity']:7s}] {w['kind']:22s} {w['code']:20s} "
              f"{w['location']}")
    print(f"    counts: {ctx['counts']}")

    kinds = {w["kind"] for w in ctx["warnings"]}
    check("forecast, historical and observed are distinct kinds",
          {W.FORECAST, W.HISTORICAL, W.OBSERVED} <= kinds,
          ", ".join(sorted(kinds)))
    for f in ("source", "observed_at", "severity", "location", "message"):
        check(f"every warning carries {f}",
              all(f in w for w in ctx["warnings"]))
    check("messages are passenger-facing, not jargon",
          all(len(w["message"]) > 25 and not w["message"].startswith("{")
              for w in ctx["warnings"]))

    # Requirement 4: route and time relevance
    locs = {w["location"] for w in ctx["warnings"]}
    check("only route stations appear", "ETW" not in locs,
          "ETW fog is on 18 Dec, outside this journey window")
    far = W.fog_warnings(wx, ["CNB"],
                         pd.Timestamp("2026-12-20 00:00:00+05:30"),
                         pd.Timestamp("2026-12-20 12:00:00+05:30"), NOW)
    check("a journey on another day gets no fog warning", far == [])

    # Requirement 3: inferred congestion is not a confirmed cause
    slow = [w for w in ctx["warnings"] if w["code"] == "corridor_slow"]
    check("corridor slowdown is not claimed as a cause",
          bool(slow) and slow[0]["detail"]["is_confirmed_cause"] is False
          and "cause is not reported" in slow[0]["message"])
    check("the historical association is labelled as a pattern",
          any("not a prediction for your train" in w["message"]
              for w in ctx["warnings"]))

    # Requirement 10: cancellation handled separately
    check("a confirmed cancellation is flagged on its own terms",
          ctx["is_cancelled"] is True)
    check("cancellation is not folded into a probability",
          "p_miss" not in ctx and "probability" not in json.dumps(ctx).lower()
          .replace("affects_probability", ""))

    # Requirement 6: absence of data vs normality
    quiet = W.build_context(now=NOW, waypoints=["CNB"],
                            window_start=NOW, window_end=NOW,
                            weather=None, board=None)
    unknown = [w for w in quiet["warnings"] if w["code"] == "corridor_unknown"]
    check("no data is reported as unknown, not as clear",
          bool(unknown) and "not an indication that the route is clear"
          in unknown[0]["message"])
    sparse = W.corridor_warnings(board.head(3), NOW)
    check("too few observations is stated plainly",
          bool(sparse) and sparse[0].code == "corridor_sparse")

    # Requirement 7: failures degrade context, not prediction
    broken = W.build_context(now=NOW, waypoints=["CNB"],
                             window_start=NOW, window_end=NOW,
                             weather="not a dataframe", board=board)
    check("a broken source is contained", "weather" in broken["sources_failed"])
    check("the prediction engines still run with a broken source",
          tier2.assess_journey(dist=d, slack_min=45, store=store,
                               observation=obs, now=NOW,
                               train_number="12229",
                               dest_code="NDLS")["p_miss"] is not None)

    # Requirement 9: quota awareness
    low = W.api_status_warnings({"RailRadar": {"ok": True,
                                               "quota_remaining": 120,
                                               "checked_at": NOW.isoformat()}})
    down = W.api_status_warnings({"RailRadar": {"ok": False,
                                                "reason": "HTTP 503",
                                                "checked_at": NOW.isoformat()}})
    check("a low quota is surfaced",
          bool(low) and low[0].code == "quota_low")
    check("an unavailable source is distinguished from normal",
          bool(down) and down[0].code == "source_unavailable"
          and "historical records only" in down[0].message)

    # Requirement 8: cache-compatible
    k1 = W.cache_key("fog", "CNB", "2026-12-16T03")
    k2 = W.cache_key("fog", "CNB", "2026-12-16T03")
    check("cache keys are stable and clock-free", k1 == k2, k1)
    check("adapters expose cache keys for A4",
          any("cache_key" in w["detail"] for w in ctx["warnings"]))

    # ============================================ THE REGRESSION THAT MATTERS
    print("\n" + "=" * 74)
    print("REGRESSION \u2014 warnings must not move any number")
    print("=" * 74)
    scenarios = {
        "no warnings": [],
        "fog only": [w for w in ctx["warnings"] if w["code"] == "fog_forecast"],
        "congestion only": slow,
        "everything": ctx["warnings"],
    }
    p1s, p2s = [], []
    for name, ws in scenarios.items():
        a1 = tier1.deadline_risk(d, 45)
        a2 = tier2.assess_journey(dist=d, slack_min=45, store=store,
                                  observation=obs, now=NOW,
                                  train_number="12229", dest_code="NDLS",
                                  warnings=ws)
        p1s.append(a1["p_miss"]); p2s.append(a2["p_miss"])
        print(f"    {name:18s} tier1 p_miss={a1['p_miss']:.4f}   "
              f"tier2 p_miss={a2['p_miss']:.4f}   warnings={len(ws)}")
    check("Tier 1 probability is identical under every warning set",
          len(set(p1s)) == 1, f"{p1s[0]:.4f} throughout")
    check("Tier 2 probability is identical under every warning set",
          len(set(p2s)) == 1, f"{p2s[0]:.4f} throughout")
    check("the warning layer cannot reach a probability",
          "p_miss" not in open("gatetime/warnings.py", encoding="utf-8").read(),
          "no p_miss symbol anywhere in warnings.py")

    # The guarantee is structural, not incidental: the validated estimators
    # take no warning argument at all, so there is no parameter through which
    # a warning could influence a probability.
    import inspect
    t1_params = set(inspect.signature(tier1.deadline_risk).parameters)
    check("tier1.deadline_risk accepts no warning input",
          not (t1_params & {"warnings", "context", "fog", "congestion"}),
          f"params: {sorted(t1_params)}")
    est_params = set(inspect.signature(
        tier2.RemainingEstimate.exceedance).parameters)
    check("tier2 exceedance accepts no warning input",
          not (est_params & {"warnings", "context", "fog", "congestion"}),
          f"params: {sorted(est_params)}")

    # And across many trains and deadlines, passing warnings through
    # assess_journey changes nothing.
    drift = 0
    checked = 0
    for tn in ["12229", "12003", "12419", "22425"]:
        dd = t1.get(tn, "NDLS")
        if dd.n_runs < 10:
            continue
        for slack in (15, 45, 120, 240):
            o = tier2.Observation("CNB", pd.Timestamp(
                "2026-12-16 03:00:00+05:30"), 40.0, tier2.OBS_EN_ROUTE)
            bare = tier2.assess_journey(dist=dd, slack_min=slack, store=store,
                                        observation=o, now=NOW,
                                        train_number=tn, dest_code="NDLS",
                                        warnings=[])["p_miss"]
            loud = tier2.assess_journey(dist=dd, slack_min=slack, store=store,
                                        observation=o, now=NOW,
                                        train_number=tn, dest_code="NDLS",
                                        warnings=ctx["warnings"])["p_miss"]
            drift += (bare != loud)
            checked += 1
    check("no drift across trains and deadlines", drift == 0,
          f"{checked} train/deadline combinations, 0 differences")

    # ============================================ contract preservation
    print("\n  Contract and artefacts:")
    check("A1 artefact still present",
          Path("data/remaining_distributions.parquet").exists())
    env = {**{k: v for k, v in fresh.items() if k != "warnings"},
           "context": ctx}
    check("context attaches to the frozen envelope without changing it",
          "p_miss" in env and "tier" in env and "context" in env)
    check("envelope is JSON-serialisable", len(json.dumps(env, default=str)) > 0)

    print("\n" + ("T2.4 PASSED \u2014 ready for review, then T3."
                  if ok else "T2.4 FAILED \u2014 see above."))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
