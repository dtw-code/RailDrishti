"""The decisive question: can RailDrishti rank trains by deadline risk?

Point prediction looks hopeless (MAE ~60 min). But the review argues the product
only needs reliable RISK estimates, not accurate arrival times. That is a
different and much weaker claim, and it is testable:

  - discrimination: does the model separate "will miss the deadline" from
    "will make it" better than the historical baseline? (ROC-AUC)
  - calibration: among journeys given a 20% risk, do ~20% actually miss?
    (reliability table + Brier score)

If discrimination and calibration are good while MAE is bad, the review is
right and the product should be pitched as risk assessment.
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
from sklearn.metrics import brier_score_loss, roc_auc_score

warnings.filterwarnings("ignore")
ab = import_module("05_ablation")

THRESHOLDS = [30, 60, 120]


def calibration_table(y, p, bins=5) -> pd.DataFrame:
    q = pd.qcut(p, bins, labels=False, duplicates="drop")
    rows = []
    for b in sorted(pd.unique(q[~pd.isna(q)])):
        m = q == b
        rows.append({
            "bucket": int(b) + 1, "n": int(m.sum()),
            "mean_predicted": round(float(p[m].mean()), 3),
            "actual_rate": round(float(np.asarray(y)[m].mean()), 3),
        })
    return pd.DataFrame(rows)


def main() -> int:
    df = ab.build()
    df["start_date"] = pd.to_datetime(df["start_date"])
    g = ab.groups(df)

    tr = df[df["start_date"] < "2026-11-16"]
    te = df[df["start_date"] >= "2026-12-01"].copy()
    print(f"\ntrain {len(tr):,}   test {len(te):,} (December 2026)")

    cols = sorted(set(g["history"]) | set(g["season"]) | set(g["weather"])
                  | set(g["congestion"]))
    cat = [c for c in cols if c == "category"]

    for thr in THRESHOLDS:
        y_tr = (tr["target_delay_min"] > thr).astype(int)
        y_te = (te["target_delay_min"] > thr).astype(int)
        rate = y_te.mean()
        print("\n" + "=" * 70)
        print(f"DEADLINE PROXY: arrives more than {thr} min late "
              f"({rate:.1%} of December runs)")
        print("=" * 70)
        if y_tr.nunique() < 2 or y_te.nunique() < 2 or y_te.sum() < 15:
            print("  too few positives to evaluate")
            continue

        # Baseline: rank by this train's own historical median delay.
        base_score = te["hist_median_expanding"].fillna(
            tr["target_delay_min"].median()).to_numpy()
        auc_base = roc_auc_score(y_te, base_score)

        probs = []
        for seed in range(5):
            m = lgb.LGBMClassifier(
                n_estimators=300, learning_rate=0.05, num_leaves=15,
                min_child_samples=25, subsample=0.8, colsample_bytree=0.8,
                verbose=-1, random_state=seed)
            m.fit(tr[cols], y_tr, categorical_feature=cat)
            probs.append(m.predict_proba(te[cols])[:, 1])
        p = np.mean(probs, axis=0)

        auc_m = roc_auc_score(y_te, p)
        print(f"  ROC-AUC  baseline (train's median) : {auc_base:.3f}")
        print(f"  ROC-AUC  model                     : {auc_m:.3f}")
        print(f"  Brier    model                     : "
              f"{brier_score_loss(y_te, p):.4f}")
        print(f"  Brier    always predict base rate  : "
              f"{brier_score_loss(y_te, np.full(len(y_te), rate)):.4f}")
        print("\n  Calibration (is a 20% risk really 20%?):")
        print(calibration_table(y_te, p).to_string(index=False))

    print("\n" + "=" * 70)
    print("POINT PREDICTION, same split, for contrast")
    print("=" * 70)
    med = tr["target_delay_min"].median()
    hm = te["hist_median_expanding"].fillna(med)
    print(f"  baseline (train's median) MAE : "
          f"{np.mean(np.abs(hm - te['target_delay_min'])):.1f} min")
    reg = []
    for seed in range(5):
        m = lgb.LGBMRegressor(objective="l1", n_estimators=400,
                              learning_rate=0.05, num_leaves=15,
                              min_child_samples=25, subsample=0.8,
                              colsample_bytree=0.8, verbose=-1,
                              random_state=seed)
        m.fit(tr[cols], tr["target_delay_min"], categorical_feature=cat)
        reg.append(np.abs(m.predict(te[cols]) - te["target_delay_min"]).mean())
    print(f"  full model                MAE : {np.mean(reg):.1f} min "
          f"(sd {np.std(reg):.1f})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
