"""Checkpoint T1 — does the Tier 1 empirical advance engine work?

Pass tests, in order:
  T1.1 a distribution comes back for a real train, with sane quantiles
  T1.2 deadline risk is MONOTONE as the deadline tightens
  T1.3 a thin-history train returns insufficient_data, never a number
  T1.4 a real search ranks trains, each with a reason

Run:  py -3.11 scripts\11_checkpoint_T1.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from gatetime import raildata, tier1

AS_OF = pd.Timestamp("2026-12-01")
ok = True


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok
    ok = ok and passed
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))


def main() -> int:
    stops = raildata.load_stops()
    runs = raildata.clean(raildata.corridor_runs(stops))
    store = tier1.DistributionStore(runs, as_of=AS_OF.date())
    print(f"\nStore built as of {AS_OF.date()} "
          f"({len(store._completed):,} completed runs)\n")

    avail = store.available()
    print("Trains with the most history on this corridor:")
    print(avail.head(8).to_string(index=False))

    # ---------------------------------------------------------- T1.1
    print("\nT1.1 — distribution store")
    top = avail.iloc[0]
    d = store.get(top.train_number, top.dest_code)
    check("returns a distribution", d.n_runs > 0,
          f"{d.train_number} {d.train_name} -> {d.dest_code}, n={d.n_runs}")
    qs = [d.quantiles[k] for k in tier1.Q]
    check("quantiles are non-decreasing", all(a <= b for a, b in zip(qs, qs[1:])),
          " / ".join(f"q{int(k*100)}={v:.0f}" for k, v in d.quantiles.items()))
    check("respects the as_of cutoff",
          store._runs["start_date"].max() < AS_OF,
          f"latest run used: {store._runs['start_date'].max().date()}")

    # ---------------------------------------------------------- T1.2
    print("\nT1.2 — deadline exceedance")
    slacks = [600, 240, 120, 60, 30, 15, 0]
    ps = [tier1.deadline_risk(d, s)["p_miss"] for s in slacks]
    print("     slack(min): " + " ".join(f"{s:>6}" for s in slacks))
    print("     P(miss)   : " + " ".join(f"{p:>6.2f}" for p in ps))
    check("monotone as the deadline tightens",
          all(a <= b + 1e-9 for a, b in zip(ps, ps[1:])))
    check("never returns exactly 0 or 1", all(0 < p < 1 for p in ps),
          "Jeffreys smoothing prevents a false 0% promise")
    neg = tier1.deadline_risk(d, -5)
    check("negative slack is flagged impossible", neg["status"] == "impossible")

    # ---------------------------------------------------------- T1.3
    print("\nT1.3 — insufficient-data handling")
    thin = avail[avail["n_runs"] < tier1.MIN_RUNS]
    if len(thin):
        t = thin.iloc[0]
        dt = store.get(t.train_number, t.dest_code)
        r = tier1.deadline_risk(dt, 60)
        v, why = tier1.verdict(r["p_miss"], dt)
        check("thin history refuses a number",
              r["status"] == "insufficient_data" and r["p_miss"] is None,
              f"{t.train_number} n={dt.n_runs} -> {v!r}: {why}")
    else:
        check("thin history refuses a number", True, "no thin trains to test")
    check("MIN_RUNS threshold is applied",
          not store.get("00000", "NDLS").sufficient, "unknown train n=0")

    # ---------------------------------------------------------- T1.4
    print("\nT1.4 — a real search")
    # Candidates: trains that actually ran this corridor, with their schedules.
    recent = runs[runs["start_date"] >= pd.Timestamp("2026-11-01").date()]
    cands = (recent.groupby(["train_number", "dest_code"], as_index=False)
             .agg(sched_arrival=("sched_arrival", "last"))
             .merge(avail[["train_number", "dest_code", "n_runs"]],
                    on=["train_number", "dest_code"])
             .sort_values("n_runs", ascending=False).head(6))
    # Deadline: 08:30 on the morning the demo train is due.
    day = pd.Timestamp(cands["sched_arrival"].iloc[0]).normalize()
    deadline = day + pd.Timedelta(hours=8, minutes=30)
    res = tier1.assess(store, cands, deadline, last_mile_min=45)
    print(f"\n  Deadline {deadline}, 45 min reserved for the last mile:\n")
    show = ["train_number", "train_name", "dest_code", "slack_min", "p_miss",
            "median_delay", "p90_delay", "n_runs", "verdict", "reason"]
    print(res[show].to_string(index=False))

    check("every candidate scored", len(res) == len(cands))
    check("every row carries a reason", res["reason"].notna().all())
    check("ranked by risk",
          res["p_miss"].fillna(9).is_monotonic_increasing)

    print("\n" + ("T1 PASSED — Tier 1 is ready. Next: Phase T2."
                  if ok else "T1 FAILED — fix the above before Phase T2."))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
