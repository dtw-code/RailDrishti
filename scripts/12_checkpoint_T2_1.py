"""Checkpoint T2.1 — per-route cutoff station selection.

Pass: at least 80% of corridor runs get a usable observation cutoff, replacing
the 47% that hard-coding Kanpur achieved.

Also checks the cutoff is legitimate: strictly before the destination, with
real lead time left, and never the destination itself.

Run:  py -3.11 scripts\12_checkpoint_T2_1.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from gatetime import raildata, tier2

TARGET = 0.80
ok = True


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok
    ok = ok and passed
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" — {detail}" if detail else ""))


def main() -> int:
    stops = raildata.load_stops()
    runs = raildata.clean(raildata.corridor_runs(stops))
    print(f"\n{len(runs):,} corridor runs\n")

    print("Coverage by minimum lead time required before destination:")
    rows = []
    for lead in (0, 30, 60, 90, 120, 180):
        rep = tier2.coverage_report(stops, runs, min_lead_min=lead)
        rows.append({"min_lead_min": lead, "any_cutoff": rep["coverage"],
                     "en_route_only": rep["coverage_en_route"],
                     "median_lead": rep["median_lead_min"]})
    print(pd.DataFrame(rows).to_string(index=False,
                                       float_format=lambda x: f"{x:.3f}"))

    rep = tier2.coverage_report(stops, runs,
                               min_lead_min=tier2.DEFAULT_MIN_LEAD_MIN)
    print(f"\nAt the default {tier2.DEFAULT_MIN_LEAD_MIN} min lead:")
    print(f"  ANY observation    {rep['coverage']:.1%} "
          f"({rep['with_cutoff']:,} of {rep['runs']:,} runs)")
    print(f"  EN-ROUTE only      {rep['coverage_en_route']:.1%} "
          f"({rep['en_route']:,} runs)  <- true in-journey")
    print(f"  the difference is runs observed only at their ORIGIN: those")
    print(f"  support pre-departure reassessment, not in-journey prediction")
    print(f"  median lead time {rep['median_lead_min']:.0f} min")
    print("\n  cutoff station chosen:")
    for st, n in sorted(rep["by_station"].items(), key=lambda kv: -kv[1]):
        print(f"    {st:5s} {n:5d}  ({n/rep['with_cutoff']:.0%})")
    print("\n  coverage by destination:")
    print(rep["by_dest"].to_string())

    # ------------------------------------------------------------ checks
    print("\nChecks:")
    check(f"coverage >= {TARGET:.0%}", rep["coverage"] >= TARGET,
          f"{rep['coverage']:.1%} vs 47% when hard-coding Kanpur")

    t = rep["table"]
    have = t[t["cutoff_station"].notna()]
    check("cutoff is never the destination",
          not (have["cutoff_station"] == have["dest_code"]).any())
    check("every cutoff leaves real lead time",
          (have["cutoff_lead_min"] >= tier2.DEFAULT_MIN_LEAD_MIN).all(),
          f"min observed {have['cutoff_lead_min'].min():.0f} min")
    # A badly delayed train can pass its cutoff station AFTER it was due in
    # Delhi. That is legitimate, so the real invariant is against ACTUAL
    # arrival, not scheduled.
    actual_arrival = (pd.to_datetime(have["sched_arrival"])
                      + pd.to_timedelta(have["target_delay_min"], unit="m"))
    check("cutoff observation precedes ACTUAL arrival",
          (pd.to_datetime(have["cutoff_observed_at"]) < actual_arrival).all())
    past_due = (pd.to_datetime(have["cutoff_observed_at"])
                >= pd.to_datetime(have["sched_arrival"]))
    print(f"         (note: {past_due.sum():,} runs were still short of the "
          f"destination after their scheduled arrival time —")
    print(f"          a strong 'already doomed' signal for Tier 2 to surface)")
    check("more than one station is used",
          len(rep["by_station"]) > 1,
          f"{len(rep['by_station'])} distinct cutoff stations")
    check("delay at cutoff is populated",
          have["cutoff_delay_min"].notna().all())

    # Runs without a cutoff must fall back to Tier 1, not break.
    missing = t[t["cutoff_station"].isna()]
    check("runs without a cutoff are simply absent, not corrupted",
          missing["cutoff_delay_min"].isna().all(),
          f"{len(missing):,} runs fall back to Tier 1")

    print("\nSample of chosen cutoffs:")
    cols = ["train_number", "dest_code", "cutoff_station", "cutoff_delay_min",
            "cutoff_lead_min", "cutoff_stations_remaining", "target_delay_min"]
    print(have.sort_values("start_date").tail(8)[cols].to_string(index=False))

    print("\n" + ("T2.1 PASSED — cutoff selection is ready. Next: T2.2."
                  if ok else "T2.1 FAILED — fix the above before T2.2."))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
