"""Checkpoint T2.3 — tier handover, plus two corrections to T2.2.

Corrections verified here:
  A. DEADLINE_MISSED / EXTREMELY_UNLIKELY / AT_RISK are distinct, and a
     historical limitation is never reported as impossibility.
  B. The remaining-delay store excludes journeys that STARTED before the
     evaluation boundary but COMPLETED after it -- their outcome did not exist
     at the prediction cutoff.

T2.3 requirements:
  1. explains why the probability changed
  2. carries station, timestamp, freshness and current delay
  3. distinguishes historical from observation-conditioned risk
  4. handles missing and stale observations safely
  5. a fallback never silently replaces a newer valid estimate
  6. arbitrary deadlines, consistent probabilities
  7. API contract stays AWS-compatible

Run:  py -3.11 scripts\14_checkpoint_T2_3.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from gatetime import raildata, tier1, tier2

AS_OF = pd.Timestamp("2026-12-01")
ok = True


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok
    ok = ok and passed
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" — {detail}" if detail else ""))


def main() -> int:
    stops = raildata.load_stops()
    runs = raildata.clean(raildata.corridor_runs(stops))
    cut = tier2.route_cutoffs(stops, runs)
    store = tier2.RemainingStore(runs, cut, as_of=AS_OF)
    t1store = tier1.DistributionStore(runs, as_of=AS_OF.date())

    # ============================================= B. completion boundary
    print("=" * 74)
    print("B. COMPLETION BOUNDARY — were outcomes actually known at the cutoff?")
    print("=" * 74)
    print(f"  runs excluded because they were still IN FLIGHT at {AS_OF.date()}: "
          f"{store.excluded_in_flight}")
    loose = tier2.RemainingStore(runs, cut, as_of=None)
    print(f"  store size with completion filter : {store._n_source:,}")
    print(f"  store size with no filter at all  : {loose._n_source:,}")
    check("in-flight journeys are excluded", store.excluded_in_flight > 0,
          f"{store.excluded_in_flight} overnight runs started before the "
          "boundary but arrived after it")

    # Every contributing run must have completed before the boundary.
    df = runs.merge(cut, on=["train_number", "start_date"], how="inner")
    df = df[df["target_delay_min"].notna() & df["cutoff_delay_min"].notna()]
    completed = (pd.to_datetime(df["sched_arrival"])
                 + pd.to_timedelta(df["target_delay_min"], unit="m"))
    boundary = AS_OF.tz_localize(completed.dt.tz) if completed.dt.tz else AS_OF
    n_used = int((completed < boundary).sum())
    check("store size equals the count of genuinely completed runs",
          store._n_source == n_used, f"{store._n_source:,} == {n_used:,}")

    # ============================================= A. the three states
    print("\n" + "=" * 74)
    print("A. STATE CLASSIFICATION — no false impossibility claims")
    print("=" * 74)
    est = store.estimate("12229", "NDLS", "CNB", 200.0)
    deadline = pd.Timestamp("2026-12-16 08:30:00+05:30")

    passed_dl = tier2.reassess(est, slack_min=45,
                               now=pd.Timestamp("2026-12-16 09:00:00+05:30"),
                               deadline=deadline, arrived=False)
    check("passed deadline -> DEADLINE_MISSED",
          passed_dl["status"] == tier2.DEADLINE_MISSED, passed_dl["message"])

    unlikely = tier2.reassess(est, slack_min=45,
                              now=pd.Timestamp("2026-12-16 06:00:00+05:30"),
                              deadline=deadline, arrived=False)
    check("beyond observed recovery -> EXTREMELY_UNLIKELY",
          unlikely["status"] == tier2.EXTREMELY_UNLIKELY)
    check("EXTREMELY_UNLIKELY is NOT certainty", unlikely["p_miss"] < 1.0,
          f"p_miss={unlikely['p_miss']}")
    check("its message states a record, not an impossibility",
          "best ever recorded" in unlikely["message"],
          unlikely["message"][:95])

    easy = tier2.reassess(store.estimate("12229", "NDLS", "CNB", 5.0),
                          slack_min=120,
                          now=pd.Timestamp("2026-12-16 06:00:00+05:30"),
                          deadline=deadline)
    check("achievable -> AT_RISK", easy["status"] == tier2.AT_RISK,
          f"p_miss={easy['p_miss']}")
    check("no state claims impossibility without the deadline passing",
          all(r["p_miss"] < 1.0 or r["status"] == tier2.DEADLINE_MISSED
              for r in (passed_dl, unlikely, easy)))

    # ============================================= T2.3 handover
    print("\n" + "=" * 74)
    print("T2.3. HANDOVER")
    print("=" * 74)
    dist = t1store.get("12229", "NDLS")
    now = pd.Timestamp("2026-12-16 04:00:00+05:30")
    warn = ["dense fog likely near Kanpur"]

    # --- 1. no observation -> stays Tier 1 (pre-departure)
    a = tier2.assess_journey(dist=dist, slack_min=45, store=store,
                             observation=None, now=now, deadline=deadline,
                             train_number="12229", dest_code="NDLS",
                             warnings=warn)
    check("no observation stays on Tier 1", a["tier"] == 1
          and a["basis"] == tier2.TIER1_BASIS, a["change_reason"])

    # --- 2. pre-departure estimate is NOT eligible
    pre = tier2.Observation("LKO", now, 0.0, tier2.OBS_PRE_DEPARTURE)
    b = tier2.assess_journey(dist=dist, slack_min=45, store=store,
                             observation=pre, now=now, deadline=deadline,
                             train_number="12229", dest_code="NDLS")
    check("pre-departure estimate does not trigger Tier 2", b["tier"] == 1,
          b["change_reason"])

    # --- 3. a real en-route reading -> Tier 2, information-driven
    obs = tier2.Observation("CNB", pd.Timestamp("2026-12-16 03:10:00+05:30"),
                            95.0, tier2.OBS_EN_ROUTE)
    c = tier2.assess_journey(dist=dist, slack_min=45, store=store,
                             observation=obs, now=now, deadline=deadline,
                             train_number="12229", dest_code="NDLS",
                             warnings=warn, previous=a)
    check("eligible observation switches to Tier 2", c["tier"] == 2
          and c["basis"] == tier2.TIER2_BASIS)
    check("explains why the probability changed",
          c["change_reason"] and "risk" in c["change_reason"],
          c["change_reason"])
    for f in ("station_code", "observed_at", "age_min", "delay_min", "stale"):
        check(f"observation carries {f}", f in (c["observation"] or {}))
    check("historical risk reported alongside observation-conditioned",
          c["historical_p_miss"] is not None
          and c["p_miss"] != c["historical_p_miss"],
          f"historical {c['historical_p_miss']:.0%} -> live {c['p_miss']:.0%}")

    # --- 4. warnings must not move the number
    c_nowarn = tier2.assess_journey(dist=dist, slack_min=45, store=store,
                                    observation=obs, now=now,
                                    deadline=deadline, train_number="12229",
                                    dest_code="NDLS", warnings=[], previous=a)
    check("contextual warnings never alter p_miss",
          c["p_miss"] == c_nowarn["p_miss"],
          f"{c['p_miss']} with warnings, {c_nowarn['p_miss']} without")

    # --- 5. stale observation handled safely, and not silently
    stale_obs = tier2.Observation("CNB",
                                  pd.Timestamp("2026-12-15 20:00:00+05:30"),
                                  95.0, tier2.OBS_EN_ROUTE)
    d = tier2.assess_journey(dist=dist, slack_min=45, store=store,
                             observation=stale_obs, now=now,
                             deadline=deadline, train_number="12229",
                             dest_code="NDLS")
    check("stale reading falls back to historical, flagged",
          d["tier"] == 1 and d["observation"]["stale"] is True
          and "stale" in " ".join(d["warnings"]), d["change_reason"])

    # --- 6. a fallback must not silently replace a newer live estimate
    e = tier2.assess_journey(dist=dist, slack_min=45, store=store,
                             observation=None, now=now, deadline=deadline,
                             train_number="12229", dest_code="NDLS",
                             previous=c)
    check("fallback does not overwrite a newer live estimate",
          e["tier"] == 2 and e["p_miss"] == c["p_miss"],
          e["change_reason"])
    check("the retention is disclosed to the user",
          any("last live" in w for w in e["warnings"]))

    # --- 7. arbitrary deadlines, consistent and monotone
    print("\n  Arbitrary deadlines on one Tier 2 assessment:")
    slacks = [480, 240, 150, 95, 60, 30, 0]
    ps = []
    for s in slacks:
        r = tier2.assess_journey(dist=dist, slack_min=s, store=store,
                                 observation=obs, now=now, deadline=deadline,
                                 train_number="12229", dest_code="NDLS")
        ps.append(r["p_miss"])
    print("    slack: " + " ".join(f"{s:>6}" for s in slacks))
    print("    P    : " + " ".join(f"{p:>6.3f}" for p in ps))
    check("monotone across arbitrary deadlines",
          all(a <= b + 1e-9 for a, b in zip(ps, ps[1:])))
    rep = [tier2.assess_journey(dist=dist, slack_min=95, store=store,
                                observation=obs, now=now, deadline=deadline,
                                train_number="12229",
                                dest_code="NDLS")["p_miss"] for _ in range(3)]
    check("repeatable for identical inputs", len(set(rep)) == 1)

    # --- 8. API contract shape
    print("\n  API envelope (checkpoint A2/A3 compatibility):")
    envelope = {"tier": c["tier"], "basis": c["basis"], "state": c["state"],
                "p_miss": c["p_miss"], "verdict": c["verdict"],
                "reason": c["reason"], "observation": c["observation"],
                "historical_p_miss": c["historical_p_miss"],
                "warnings": c["warnings"], "change_reason": c["change_reason"],
                "data_version": str(AS_OF.date())}
    s = json.dumps(envelope, default=str)
    print("    " + s[:300] + ("..." if len(s) > 300 else ""))
    check("envelope is JSON-serialisable for Lambda", len(s) > 0)
    check("artefact still present for A1",
          Path("data/remaining_distributions.parquet").exists())

    print("\n" + ("T2.3 PASSED — ready for review, then T2.4."
                  if ok else "T2.3 FAILED — see above."))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
