"""The advance-planning probability model, done properly.

Fixes two problems found in 08:

  * the per-train empirical baseline was mis-specified -- it used the on-time
    share (P of more than 15 min) to stand in for P(more than 60 min). Now it
    uses a true leak-free per-train exceedance rate at each threshold.
  * the raw advance model is badly over-confident (predicted 0.43 -> actual
    0.16). Probabilities are now calibrated with isotonic regression fitted on
    a held-out window that the model never trained on.

Split: fit < 2026-10-01 | calibrate 2026-10-01..2026-11-15 | test December 2026.

Run:  py -3.11 scripts\09_advance_probability.py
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

warnings.filterwarnings("ignore")
hz = import_module("08_horizons")
rr = import_module("07_risk_ranking")

FIT_END, CAL_END, TE_START = "2026-10-01", "2026-11-16", "2026-12-01"
SEEDS = range(6)


def fit_probs(fit, apply_to, cols, thr, seeds=SEEDS):
    cat = [c for c in cols if c == "category"]
    y = (fit["target_delay_min"] > thr).astype(int)
    ps = []
    for s in seeds:
        m = lgb.LGBMClassifier(n_estimators=300, learning_rate=0.05,
                               num_leaves=15, min_child_samples=25,
                               subsample=0.8, colsample_bytree=0.8,
                               verbose=-1, random_state=s)
        m.fit(fit[cols], y, categorical_feature=cat)
        ps.append([m.predict_proba(a[cols])[:, 1] for a in apply_to])
    return [np.mean([p[i] for p in ps], axis=0) for i in range(len(apply_to))]


def report(y, p, label):
    p = np.clip(p, 1e-3, 1 - 1e-3)
    return {
        "estimator": label,
        "AUC": roc_auc_score(y, p) if len(np.unique(p)) > 1 else float("nan"),
        "Brier": brier_score_loss(y, p),
        "mean_pred": float(np.mean(p)),
        "actual": float(np.mean(y)),
    }


def main() -> int:
    df = hz.build()
    fit = df[df["start_date"] < FIT_END]
    cal = df[(df["start_date"] >= FIT_END) & (df["start_date"] < CAL_END)]
    te = df[df["start_date"] >= TE_START].copy()
    print(f"\nfit {len(fit):,}   calibrate {len(cal):,}   test {len(te):,}")

    # ADVANCE feature set only: nothing inside 72h of departure.
    adv = hz.cols_for(df, ["weather", "cong@72h"])
    print(f"ADVANCE feature set: {len(adv)} features, cutoff >= 72h before departure")

    for thr in (30, 60, 120):
        y_cal = (cal["target_delay_min"] > thr).astype(int)
        y_te = (te["target_delay_min"] > thr).astype(int)
        base = (fit["target_delay_min"] > thr).mean()
        print("\n" + "=" * 78)
        print(f"P(more than {thr} min late)   December actual {y_te.mean():.1%}"
              f"   fit-period rate {base:.1%}")
        print("=" * 78)

        p_cal, p_te = fit_probs(fit, [cal, te], adv, thr)

        # Isotonic calibration, fitted only on the calibration window.
        iso = IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=1)
        iso.fit(p_cal, y_cal)
        p_te_cal = iso.predict(p_te)

        rows = [
            report(y_te, np.full(len(y_te), base), "E0 constant fit-period rate"),
            report(y_te, te[f"hist_late_rate_{thr}"].fillna(base).to_numpy(),
                   f"E1 per-train empirical P(>{thr})"),
            report(y_te, te["corr_season_late_rate"].fillna(base).to_numpy(),
                   "E2 seasonal corridor empirical"),
            report(y_te, (0.5 * te[f"hist_late_rate_{thr}"].fillna(base)
                          + 0.5 * te["corr_season_late_rate"].fillna(base)
                          ).to_numpy(), "E3 blend E1+E2"),
            report(y_te, p_te, "M-advance raw"),
            report(y_te, p_te_cal, "M-advance ISOTONIC-CALIBRATED"),
        ]
        out = pd.DataFrame(rows)
        best_e = out.loc[out["estimator"].str.startswith("E"), "Brier"].min()
        out["vs_best_empirical"] = (out["Brier"] - best_e).round(4)
        print(out.to_string(index=False, float_format=lambda x: f"{x:.3f}"))

        if thr == 60:
            print("\n  Calibration BEFORE isotonic:")
            print(rr.calibration_table(y_te, np.clip(p_te, 1e-3, 1 - 1e-3))
                  .to_string(index=False))
            print("\n  Calibration AFTER isotonic:")
            print(rr.calibration_table(y_te, np.clip(p_te_cal, 1e-3, 1 - 1e-3))
                  .to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
