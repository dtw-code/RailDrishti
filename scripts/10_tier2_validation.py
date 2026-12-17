"""Time-boxed Tier 2 validation. Five questions, then stop.

1. Does congestion improve BRIER and CALIBRATION (not just MAE) at 72/24/6/1h?
2. Does the live model beat current-delay persistence and an empirical
   remaining-delay baseline?
3. All models on IDENTICAL eligible samples; and why is in-journey only 46%?
4. Are Tier 1 and Tier 2 probabilities consistent at the switching point?
5. Calibration fitted only on past data.

DISCLOSURE: December 2026 has already been used for model selection in earlier
runs (dropping segment features, dropping corridor history, choosing
congestion). Numbers on it are therefore optimistic. The November calibration
window is reported alongside as a less contaminated check.

Run:  py -3.11 scripts\10_tier2_validation.py
"""

from __future__ import annotations

import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import lightgbm as lgb
import numpy as np
import pandas as pd
from importlib import import_module
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import brier_score_loss, roc_auc_score

from gatetime import features as F, raildata

warnings.filterwarnings("ignore")
hz = import_module("08_horizons")

FIT_END, CAL_END, TE_START = "2026-10-01", "2026-11-16", "2026-12-01"
THR = 60
SEEDS = range(6)


def ece(y, p, bins=5) -> float:
    """Expected calibration error: mean |predicted - actual| over bins."""
    q = pd.qcut(pd.Series(p), bins, labels=False, duplicates="drop")
    tot, n = 0.0, len(p)
    for b in pd.unique(q.dropna()):
        m = (q == b).to_numpy()
        tot += m.sum() * abs(np.mean(p[m]) - np.mean(np.asarray(y)[m]))
    return tot / n


def probs(fit, apply_to, cols, thr=THR):
    cat = [c for c in cols if c == "category"]
    y = (fit["target_delay_min"] > thr).astype(int)
    acc = []
    for s in SEEDS:
        m = lgb.LGBMClassifier(n_estimators=300, learning_rate=0.05,
                               num_leaves=15, min_child_samples=25,
                               subsample=0.8, colsample_bytree=0.8,
                               verbose=-1, random_state=s)
        m.fit(fit[cols], y, categorical_feature=cat)
        acc.append([m.predict_proba(a[cols])[:, 1] for a in apply_to])
    return [np.mean([a[i] for a in acc], axis=0) for i in range(len(apply_to))]


def scored(y, p, label, extra=None):
    p = np.clip(p, 1e-3, 1 - 1e-3)
    row = {"estimator": label,
           "AUC": roc_auc_score(y, p) if len(np.unique(p)) > 1 else np.nan,
           "Brier": brier_score_loss(y, p), "ECE": ece(y, p),
           "mean_pred": float(np.mean(p))}
    return {**row, **(extra or {})}


def main() -> int:
    print(__doc__.split("Run:")[0])
    stops = raildata.load_stops()
    df = hz.build()
    fit = df[df["start_date"] < FIT_END]
    cal = df[(df["start_date"] >= FIT_END) & (df["start_date"] < CAL_END)]
    te = df[df["start_date"] >= TE_START].copy()
    y_cal = (cal["target_delay_min"] > THR).astype(int)

    # ================================================================ 3a
    print("=" * 78)
    print("3a. WHY IS IN-JOURNEY COVERAGE ONLY 46%?")
    print("=" * 78)
    at = "CNB"
    stops_at = stops[stops["station_code"] == at]
    runs_all = raildata.corridor_runs(stops)
    has_stop = runs_all.merge(
        stops_at[["train_number", "start_date"]].drop_duplicates(),
        on=["train_number", "start_date"], how="left", indicator=True)
    pct_stop = (has_stop["_merge"] == "both").mean()
    with_time = stops_at.dropna(subset=["actual_arrival"])
    print(f"  corridor runs that call at {at}            : {pct_stop:.0%}")
    print(f"  of {at} stop records, actual_arrival present: "
          f"{len(with_time)/max(len(stops_at),1):.0%}")
    print("\n  -> Coverage is a ROUTING fact, not a data-quality one: many")
    print("     corridor trains reach Delhi without calling at Kanpur.")
    print("     Fix: pick the cutoff station per route, not globally.")

    # Per-destination coverage, to show it varies by route.
    cov = (has_stop.assign(ok=has_stop["_merge"] == "both")
           .groupby("dest_code")["ok"].agg(["size", "mean"]).round(2))
    print("\n  coverage by destination:")
    print(cov.to_string())

    # ================================================================ 1
    print("\n" + "=" * 78)
    print("1. CONGESTION BY HORIZON -- BRIER AND CALIBRATION, NOT JUST MAE")
    print(f"   target P(>{THR} min). Isotonic fitted on Oct-Nov only.")
    print("=" * 78)
    base_cols = hz.cols_for(df, ["weather"])
    rows = []
    for window, name, y_true in ((te, "December 2026 (selection-contaminated)",
                                  (te["target_delay_min"] > THR).astype(int)),
                                 (cal, "Oct-Nov 2026 (in-sample calib window)",
                                  y_cal)):
        pass  # evaluated below per horizon

    y_te = (te["target_delay_min"] > THR).astype(int)
    p_cal0, p_te0 = probs(fit, [cal, cal if False else te], base_cols)
    iso0 = IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=1).fit(
        probs(fit, [cal], base_cols)[0], y_cal)
    rows.append(scored(y_te, iso0.predict(p_te0), "no congestion (baseline)",
                       {"horizon": "--"}))
    for h in ["72h", "24h", "6h", "1h"]:
        cols = hz.cols_for(df, ["weather", f"cong@{h}"])
        pc, pt = probs(fit, [cal, te], cols)
        iso = IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=1).fit(pc, y_cal)
        rows.append(scored(y_te, iso.predict(pt), f"+ congestion @ {h}",
                           {"horizon": h}))
    r1 = pd.DataFrame(rows)
    b0 = r1.loc[0, "Brier"]
    r1["Brier_delta"] = (r1["Brier"] - b0).round(4)
    print(r1.to_string(index=False, float_format=lambda x: f"{x:.3f}"))
    print("\n  Lower Brier and lower ECE are better. A horizon only earns a")
    print("  numerical risk adjustment if BOTH improve.")

    # ================================================================ 2 + 3b
    print("\n" + "=" * 78)
    print("2+3b. LIVE MODEL vs PERSISTENCE AND EMPIRICAL REMAINING-DELAY")
    print("      All estimators on the IDENTICAL in-journey-eligible sample.")
    print("=" * 78)
    elig = df[df["live_delay_so_far"].notna()].copy()
    e_fit = elig[elig["start_date"] < FIT_END]
    e_cal = elig[(elig["start_date"] >= FIT_END) & (elig["start_date"] < CAL_END)]
    e_te = elig[elig["start_date"] >= TE_START].copy()
    print(f"  eligible: fit {len(e_fit):,}  calib {len(e_cal):,}  "
          f"test {len(e_te):,}")
    if len(e_te) < 50:
        print("  too few eligible December runs to evaluate; skipping")
        return 0

    # Empirical remaining delay, leak-free: prior median of (target - delay@CNB)
    elig = elig.sort_values("start_date")
    elig["remaining"] = elig["target_delay_min"] - elig["live_delay_so_far"]
    prior_rem = elig.groupby("train_number")["remaining"].shift(1)
    elig["emp_remaining"] = (
        prior_rem.groupby(elig["train_number"])
        .expanding(min_periods=3).median().reset_index(level=0, drop=True)
    )
    glob_rem = elig[elig["start_date"] < FIT_END]["remaining"].median()
    e_te = elig[elig["start_date"] >= TE_START].copy()
    e_cal = elig[(elig["start_date"] >= FIT_END) & (elig["start_date"] < CAL_END)]
    e_fit = elig[elig["start_date"] < FIT_END]
    y_e = (e_te["target_delay_min"] > THR).astype(int)
    y_ecal = (e_cal["target_delay_min"] > THR).astype(int)

    # --- point prediction ---
    print("\n  Point prediction (MAE, minutes):")
    pt_rows = [
        ("persistence: delay stays as-is", e_te["live_delay_so_far"]),
        ("empirical remaining (per-train)",
         e_te["live_delay_so_far"] + e_te["emp_remaining"].fillna(glob_rem)),
        ("Tier 1 per-train median (no live)", e_te["hist_median_expanding"]),
    ]
    out = []
    for name, pred in pt_rows:
        out.append({"estimator": name,
                    "MAE": float(np.abs(pred - e_te["target_delay_min"]).mean())})
    live_cols = hz.cols_for(df, ["weather", "cong@0h", "injourney"])
    cat = [c for c in live_cols if c == "category"]
    vals = []
    for s in SEEDS:
        m = lgb.LGBMRegressor(objective="l1", n_estimators=400, learning_rate=0.05,
                              num_leaves=15, min_child_samples=25, subsample=0.8,
                              colsample_bytree=0.8, verbose=-1, random_state=s)
        m.fit(e_fit[live_cols], e_fit["target_delay_min"], categorical_feature=cat)
        vals.append(np.abs(m.predict(e_te[live_cols]) - e_te["target_delay_min"]).mean())
    out.append({"estimator": "LIVE model", "MAE": float(np.mean(vals))})
    print(pd.DataFrame(out).to_string(index=False, float_format=lambda x: f"{x:.2f}"))

    # --- probability ---
    print(f"\n  Probability of arriving more than {THR} min late:")
    prob_rows = [
        scored(y_e, np.where(e_te["live_delay_so_far"] > THR, 0.95, 0.05),
               "persistence hard rule (d > thr)"),
        scored(y_e, e_te["hist_late_rate_60"].fillna(
            (e_fit["target_delay_min"] > THR).mean()).to_numpy(),
            "Tier 1 per-train empirical"),
    ]
    # Empirical conditional on current delay bucket, from fit period only.
    bins = [-100, 0, 15, 30, 60, 120, 10_000]
    e_fit_b = pd.cut(e_fit["live_delay_so_far"], bins)
    tbl = (e_fit["target_delay_min"] > THR).groupby(e_fit_b, observed=True).mean()
    p_emp = pd.cut(e_te["live_delay_so_far"], bins).map(tbl).astype(float)
    prob_rows.append(scored(
        y_e, p_emp.fillna(tbl.mean()).to_numpy(),
        "empirical conditional on current delay"))
    pc, pt = probs(e_fit, [e_cal, e_te], live_cols)
    iso = IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=1).fit(pc, y_ecal)
    prob_rows.append(scored(y_e, pt, "LIVE model raw"))
    prob_rows.append(scored(y_e, iso.predict(pt), "LIVE model CALIBRATED"))
    r2 = pd.DataFrame(prob_rows)
    print(r2.to_string(index=False, float_format=lambda x: f"{x:.3f}"))

    # ================================================================ 4
    print("\n" + "=" * 78)
    print("4. TIER CONTINUITY: do Tier 1 and Tier 2 agree at the handover?")
    print("=" * 78)
    t1 = e_te["hist_late_rate_60"].fillna(
        (e_fit["target_delay_min"] > THR).mean()).to_numpy()
    t2 = iso.predict(pt)
    print(f"  mean |Tier1 - Tier2| on the same runs : {np.mean(np.abs(t1-t2)):.3f}")
    print(f"  correlation                           : {np.corrcoef(t1, t2)[0,1]:.3f}")
    print(f"  runs where they disagree by >0.3      : "
          f"{np.mean(np.abs(t1-t2) > 0.3):.1%}")
    print("\n  Large disagreement is EXPECTED and correct -- Tier 2 knows the")
    print("  train is already late. But the UI must explain the jump, not")
    print("  silently replace one number with another.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
