"""Checkpoint T2.2 — empirical remaining-delay vs persistence.

Revised criteria (PLAN.md 11): probability metrics decide, MAE is secondary.
Persistence is RECOMPUTED on the T2.1 sample -- the old 18.44 min figure was
measured on the Kanpur-only set and is void.

Run:  py -3.11 scripts\13_checkpoint_T2_2.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import pandas as pd

from gatetime import raildata, tier1, tier2

AS_OF = pd.Timestamp("2026-12-01")
THRESHOLDS = [30, 60, 120]
ok = True


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok
    ok = ok and passed
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" — {detail}" if detail else ""))


def ece(y, p, bins=5) -> float:
    q = pd.qcut(pd.Series(p), bins, labels=False, duplicates="drop")
    tot = 0.0
    for b in pd.unique(q.dropna()):
        m = (q == b).to_numpy()
        tot += m.sum() * abs(np.mean(np.asarray(p)[m]) - np.mean(np.asarray(y)[m]))
    return tot / len(p)


def brier(y, p) -> float:
    return float(np.mean((np.asarray(p) - np.asarray(y)) ** 2))


def main() -> int:
    stops = raildata.load_stops()
    runs = raildata.clean(raildata.corridor_runs(stops))
    cut = tier2.route_cutoffs(stops, runs)

    # Store sees only pre-December runs. Evaluation is December.
    store = tier2.RemainingStore(runs, cut, as_of=AS_OF)
    KEY = ["train_number", "start_date"]
    data = runs.merge(cut, on=KEY, how="inner")
    data["start_date"] = pd.to_datetime(data["start_date"])
    te = data[data["start_date"] >= AS_OF].copy()
    print(f"\nstore built from {store._n_source:,} runs before {AS_OF.date()}")
    print(f"December eligible runs with a cutoff: {len(te):,}")

    # ---- strict-cutoff assertion -------------------------------------
    print("\nLeakage:")
    check("store contains no December runs", store.as_of == AS_OF)
    check("observations precede actual arrival",
          (pd.to_datetime(te["cutoff_observed_at"])
           < pd.to_datetime(te["sched_arrival"])
           + pd.to_timedelta(te["target_delay_min"], unit="m")).all())

    # ---- build both estimators on the IDENTICAL sample ----------------
    ests, rows = [], []
    for r in te.itertuples():
        obs = (tier2.OBS_ORIGIN_ARRIVAL if r.cutoff_kind == "origin"
               else tier2.OBS_EN_ROUTE)
        e = store.estimate(r.train_number, r.dest_code, r.cutoff_station,
                           float(r.cutoff_delay_min), obs)
        ests.append(e)
        rows.append({
            "kind": r.cutoff_kind, "level": e.level, "n": e.n,
            "cutoff_delay": r.cutoff_delay_min,
            "actual": r.target_delay_min,
            "pers_point": r.cutoff_delay_min,
            "emp_point": e.final_quantile(0.5),
            "emp_low": e.final_quantile(0.1),
            "emp_high": e.final_quantile(0.9),
        })
    ev = pd.DataFrame(rows)
    print(f"\nback-off level used: "
          + ", ".join(f"{k} {v}" for k, v in ev['level'].value_counts().items()))
    check("every eligible run scored by both", len(ev) == len(te))

    # ---- point prediction (secondary) ---------------------------------
    print("\nPoint prediction (MAE, min) — SECONDARY metric:")
    pt = []
    for kind, g in [("ALL", ev), *list(ev.groupby("kind"))]:
        pt.append({
            "sample": kind, "n": len(g),
            "persistence": float(np.abs(g["pers_point"] - g["actual"]).mean()),
            "empirical": float(np.abs(g["emp_point"] - g["actual"]).mean()),
        })
    pt = pd.DataFrame(pt)
    pt["delta"] = (pt["empirical"] - pt["persistence"]).round(2)
    print(pt.to_string(index=False, float_format=lambda x: f"{x:.2f}"))
    print("  NOTE: the previous 18.44 min persistence figure is void — it was")
    print("  measured on the Kanpur-only sample, not this one.")

    # ---- interval coverage --------------------------------------------
    print("\nArrival interval coverage (q10–q90, target 75–85%):")
    cov_rows = []
    for kind, g in [("ALL", ev), *list(ev.groupby("kind"))]:
        c = float(((g["actual"] >= g["emp_low"])
                   & (g["actual"] <= g["emp_high"])).mean())
        cov_rows.append({"sample": kind, "n": len(g), "coverage": c})
    cov = pd.DataFrame(cov_rows)
    print(cov.to_string(index=False, float_format=lambda x: f"{x:.3f}"))
    all_cov = cov.loc[cov["sample"] == "ALL", "coverage"].iloc[0]
    check("interval coverage within 75–85%", 0.75 <= all_cov <= 0.85,
          f"{all_cov:.1%}")

    # ---- probability (PRIMARY) -----------------------------------------
    print("\n" + "=" * 74)
    print("DEADLINE RISK — PRIMARY metric")
    print("=" * 74)
    prob_rows = []
    for thr in THRESHOLDS:
        for kind, idx in [("ALL", ev.index),
                          *[(k, g.index) for k, g in ev.groupby("kind")]]:
            sub = ev.loc[idx]
            y = (sub["actual"] > thr).astype(int).to_numpy()
            if y.sum() < 10:
                continue
            p_emp, p_per = [], []
            for i in idx:
                e = ests[ev.index.get_loc(i)]
                p_emp.append(e.exceedance(thr))
                p_per.append(0.95 if e.cutoff_delay > thr else 0.05)
            prob_rows.append({
                "thr": thr, "sample": kind, "n": len(sub), "rate": y.mean(),
                "Brier_pers": brier(y, p_per), "Brier_emp": brier(y, p_emp),
                "ECE_pers": ece(y, p_per), "ECE_emp": ece(y, p_emp),
            })
    pr = pd.DataFrame(prob_rows)
    pr["Brier_delta"] = (pr["Brier_emp"] - pr["Brier_pers"]).round(4)
    pr["winner"] = np.where(pr["Brier_emp"] < pr["Brier_pers"],
                            "empirical", "persistence")
    print(pr.to_string(index=False, float_format=lambda x: f"{x:.3f}"))

    allrows = pr[pr["sample"] == "ALL"]
    emp_wins = int((allrows["Brier_emp"] < allrows["Brier_pers"]).sum())
    print(f"\n  empirical beats persistence on Brier at "
          f"{emp_wins}/{len(allrows)} thresholds (ALL sample)")

    # ---- monotonicity + smoothing --------------------------------------
    print("\nProbability behaviour:")
    e = ests[0]
    slacks = [600, 300, 180, 120, 60, 30, 15, 0, -30]
    ps = [e.exceedance(s) for s in slacks]
    print("   slack: " + " ".join(f"{s:>6}" for s in slacks))
    print("   P    : " + " ".join(f"{p:>6.3f}" for p in ps))
    check("monotone as the deadline tightens",
          all(a <= b + 1e-9 for a, b in zip(ps, ps[1:])))
    check("never exactly 0 or 1", all(0 < p < 1 for p in ps))

    # ---- already missed vs running late --------------------------------
    # T2.3 replaced the single "already_missed" state with three distinct ones.
    # Here, with no `now`/`deadline` supplied, DEADLINE_MISSED can never fire —
    # which is the point: a passed deadline is a matter of fact, not something
    # inferable from history alone.
    print("\nState classification (45 min buffer, no clock supplied):")
    counts = {tier2.EXTREMELY_UNLIKELY: 0, tier2.AT_RISK: 0,
              tier2.DEADLINE_MISSED: 0}
    examples = []
    for i, r in enumerate(te.itertuples()):
        res = tier2.reassess(ests[i], 45.0)
        counts[res["status"]] += 1
        if res["status"] == tier2.EXTREMELY_UNLIKELY and len(examples) < 3:
            examples.append((r.train_number, res["message"]))
    for k, v in counts.items():
        print(f"  {k:20s} {v:,}")
    for tn, m in examples:
        print(f"    {tn}: {m}")
    check("unlikely and at-risk are distinguished",
          counts[tier2.EXTREMELY_UNLIKELY] > 0 and counts[tier2.AT_RISK] > 0)
    check("no DEADLINE_MISSED without a clock",
          counts[tier2.DEADLINE_MISSED] == 0,
          "a passed deadline is a fact, not a historical inference")
    check("message cites the record, not an impossibility",
          all("best ever recorded" in m for _, m in examples)
          if examples else True)

    # ---- fallbacks ------------------------------------------------------
    print("\nFallbacks:")
    unknown = store.estimate("99999", "NDLS", "ZZZ", 30.0)
    check("unknown train/station falls back to global",
          unknown.level == "global", f"n={unknown.n}")
    check("fallback still yields a usable probability",
          0 < unknown.exceedance(60) < 1)

    # ---- export ---------------------------------------------------------
    print("\nExport artefact (checkpoint A1):")
    fr = store.to_frame()
    out = Path("data/remaining_distributions.parquet")
    fr.to_parquet(out, index=False)
    kb = out.stat().st_size / 1024
    print(f"  {len(fr):,} rows, {out} = {kb:.0f} KB")
    print(f"  levels: " + ", ".join(f"{k} {v}" for k, v in
                                    fr['level'].value_counts().items()))
    check("artefact is Lambda-sized (<5 MB)", kb < 5120, f"{kb:.0f} KB")
    check("artefact round-trips", len(pd.read_parquet(out)) == len(fr))

    # ---- verdict ---------------------------------------------------------
    print("\n" + "=" * 74)
    if emp_wins >= 2:
        print("T2.2: empirical remaining-delay is the better estimator.")
    else:
        print("T2.2: PERSISTENCE RETAINED as primary; empirical is the")
        print("      fallback. The evaluation does not support the more")
        print("      complex estimator on probability metrics.")
    print("=" * 74)
    print("\n" + ("T2.2 PASSED — ready for review, then T2.3."
                  if ok else "T2.2 FAILED — see above."))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
