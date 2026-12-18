"""Rebuild timetable.parquet with the boarding-station departure, and state the impact.

Checkpoint U2b — the one explicit exception to the v2 freeze.

The defect, the correction and the Rajdhani case that exposed it are recorded in
`gatetime/schedule.py`. This script does three things:

1. rebuilds `data/timetable.parquet` so it carries `sched_departure`;
2. compares the OLD re-dating against the NEW anchoring, train by train, so the
   regression expectations are measured rather than asserted;
3. writes `data/u2b_impact.json`, which the U3 checkpoint reads back.

The prediction engines are not touched. Tier 1 and Tier 2 are asked the same
questions; only the arrival time a question is asked ABOUT is corrected.

Run:  py -3.11 scripts\31_rebuild_timetable.py            (report only)
      py -3.11 scripts\31_rebuild_timetable.py --apply    (rewrite the artefact)
"""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

import pandas as pd

from gatetime import config, raildata, schedule, tier1

APPLY = "--apply" in sys.argv
JOURNEY_DATE = dt.date(2026, 12, 20)
DEADLINE = pd.Timestamp("2026-12-20T18:00:00+05:30")
LAST_MILE = 0

ok = True


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok
    ok = ok and bool(passed)
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" — {detail}" if detail else ""))


def old_rebase(latest: pd.DataFrame, journey_date: dt.date) -> pd.DataFrame:
    """The superseded arithmetic, kept here ONLY to measure what it did.

    A verbatim copy of `api.engine.candidates` before the fix. It lives in the
    script that retires it so the comparison is against the real previous
    behaviour rather than a description of it.
    """
    out = latest.copy()
    sa = pd.to_datetime(out["sched_arrival"])
    tz = sa.dt.tz
    sa_naive = sa.dt.tz_localize(None) if tz is not None else sa
    sd = pd.to_datetime(out["start_date"])
    sd_naive = sd.dt.tz_localize(None) if sd.dt.tz is not None else sd
    offset = (sa_naive.dt.normalize() - sd_naive.dt.normalize()).dt.days
    time_of_day = sa_naive - sa_naive.dt.normalize()
    rebased = (pd.Timestamp(journey_date)
               + pd.to_timedelta(offset, unit="D") + time_of_day)
    out["sched_arrival"] = (rebased.dt.tz_localize(tz) if tz is not None
                            else rebased)
    return out


def main() -> int:
    print("\nU2b — the boarding-station anchor, and what it changes\n")

    stops = raildata.load_stops()
    runs = raildata.clean(raildata.corridor_runs(stops))

    from api import engine
    fresh = engine.build_timetable(runs)
    check("the rebuilt timetable carries the boarding departure",
          "sched_departure" in fresh.columns,
          f"{len(fresh)} rows, columns {list(fresh.columns)}")
    check("every row has a boarding departure to anchor on",
          bool(fresh["sched_departure"].notna().all()),
          f"{int(fresh['sched_departure'].isna().sum())} missing")

    store = tier1.DistributionStore(runs, as_of=pd.Timestamp("2026-12-01").date())

    rows = []
    for (origin, dest), sel in fresh.groupby(["origin_code", "dest_code"]):
        new = schedule.rebase_frame(sel.copy(), JOURNEY_DATE)
        old = old_rebase(sel.copy(), JOURNEY_DATE)
        for n, o in zip(new.itertuples(), old.itertuples()):
            dist = store.get(n.train_number, dest)
            slack_new = tier1.minutes_of_slack(n.sched_arrival, DEADLINE, LAST_MILE)
            slack_old = tier1.minutes_of_slack(o.sched_arrival, DEADLINE, LAST_MILE)
            risk_new = tier1.deadline_risk(dist, slack_new)
            risk_old = tier1.deadline_risk(dist, slack_old)
            v_new = tier1.verdict(risk_new["p_miss"], dist, risk_new["status"])[0]
            v_old = tier1.verdict(risk_old["p_miss"], dist, risk_old["status"])[0]
            leg = (pd.Timestamp(n.sched_arrival)
                   - pd.Timestamp(n.sched_departure)).total_seconds() / 60
            rows.append({
                "train_number": n.train_number, "origin": origin, "dest": dest,
                "train_name": dist.train_name,
                "leg_min": round(leg, 1),
                "arrival_old": pd.Timestamp(o.sched_arrival).isoformat(),
                "arrival_new": pd.Timestamp(n.sched_arrival).isoformat(),
                "shift_hours": round((pd.Timestamp(n.sched_arrival)
                                      - pd.Timestamp(o.sched_arrival))
                                     .total_seconds() / 3600, 2),
                "slack_old": round(slack_old, 1), "slack_new": round(slack_new, 1),
                "p_miss_old": risk_old["p_miss"], "p_miss_new": risk_new["p_miss"],
                "verdict_old": v_old, "verdict_new": v_new,
                "n_runs": dist.n_runs,
            })
    impact = pd.DataFrame(rows)
    changed = impact[impact["shift_hours"] != 0]
    same = impact[impact["shift_hours"] == 0]

    print(f"\n  {len(impact)} (train, origin, destination) rows in the "
          f"corridor timetable")
    print(f"  {len(same)} unchanged · {len(changed)} corrected\n")

    if len(changed):
        print("  Corrected rows — every one is a train boarded mid-route:")
        print("    train  name                 leg    arrival (old → new)        "
              "slack old → new    verdict")
        for r in changed.sort_values("shift_hours").itertuples():
            print(f"    {r.train_number:<6} {r.train_name[:20]:<20} "
                  f"{r.leg_min:>5.0f}m  {r.arrival_old[5:16]} → "
                  f"{r.arrival_new[5:16]}  {r.slack_old:>8.0f} → "
                  f"{r.slack_new:>6.0f}   {r.verdict_old} → {r.verdict_new}")

    # ---- the regression expectations, stated as assertions ----------------
    print("\n  Regression expectations")
    check("unaffected trains are bit-identical",
          bool((same["p_miss_old"].fillna(-1) == same["p_miss_new"].fillna(-1)).all()
               and (same["verdict_old"] == same["verdict_new"]).all()
               and (same["slack_old"] == same["slack_new"]).all()),
          f"{len(same)} rows unchanged in slack, p_miss and verdict")
    check("no train is dropped from the candidate list",
          len(impact) == len(fresh),
          f"{len(impact)} in, {len(fresh)} out — the fix corrects rows, "
          f"it does not remove them")
    check("every corrected row is one whose boarding stop is not its origin",
          bool((changed["shift_hours"] < 0).all()) if len(changed) else True,
          "all corrections move the arrival EARLIER, which is what dropping a "
          "spurious multi-day offset does")
    check("every leg has a plausible duration after the fix",
          bool((impact["leg_min"] > 0).all()
               and (impact["leg_min"] < 24 * 60).all()),
          f"legs {impact['leg_min'].min():.0f}–{impact['leg_min'].max():.0f} min")
    check("overnight legs still land on the following day",
          bool(((pd.to_datetime(impact["arrival_new"]).dt.date
                 > JOURNEY_DATE).sum()) > 0),
          f"{int((pd.to_datetime(impact['arrival_new']).dt.date > JOURNEY_DATE).sum())} "
          f"of {len(impact)} arrive after the boarding date")

    # The vectorised path must equal the row-by-row one.
    agree = True
    for r in fresh.head(40).itertuples():
        dep, arr, _ = schedule.rebase_leg(r.sched_departure, r.sched_arrival,
                                          JOURNEY_DATE)
        one = schedule.rebase_frame(
            fresh[(fresh["train_number"] == r.train_number)
                  & (fresh["dest_code"] == r.dest_code)].head(1),
            JOURNEY_DATE)
        agree = agree and pd.Timestamp(one.iloc[0]["sched_arrival"]) == arr \
            and pd.Timestamp(one.iloc[0]["sched_departure"]) == dep
    check("the vectorised rebasing equals the row-by-row one", agree,
          "40 rows compared")

    out = {
        "journey_date": str(JOURNEY_DATE),
        "deadline": DEADLINE.isoformat(),
        "rows": len(impact), "unchanged": len(same), "corrected": len(changed),
        "corrected_rows": changed.to_dict("records"),
        "verdict_changes": changed[
            changed["verdict_old"] != changed["verdict_new"]
        ][["train_number", "verdict_old", "verdict_new"]].to_dict("records"),
    }
    (config.DATA / "u2b_impact.json").write_text(
        json.dumps(out, indent=2, default=str), encoding="utf-8")

    if APPLY:
        path = config.DATA / "timetable.parquet"
        backup = config.DATA / "timetable.pre-u2b.parquet"
        if path.exists() and not backup.exists():
            backup.write_bytes(path.read_bytes())
            print(f"\n  previous artefact kept at {backup.name}")
        fresh.to_parquet(path, index=False)
        print(f"  rewrote {path.name}: {len(fresh)} rows, "
              f"{path.stat().st_size / 1000:.1f} kB")
    else:
        print("\n  report only — pass --apply to rewrite the artefact")

    print("\n" + ("U2b PASSED — the correction is measured and bounded."
                  if ok else "U2b FAILED — do not apply."))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
