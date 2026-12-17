"""Why do the two ablation windows disagree about weather?

Hypothesis: Window A trains on Feb-Nov 2025, and the fog rate Mar-Sep is 0%.
If the training set contains almost no fog, weather features cannot help -- the
model has never seen the regime it is being asked to handle, so those columns
are pure variance. That would make Window A structurally incapable of testing
the fog thesis, not evidence against it.

Also re-runs Window B over several seeds, because n=366 is small enough that a
single-seed result could be noise.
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

warnings.filterwarnings("ignore")
ab = import_module("05_ablation")


def fog_exposure(df, label, lo, hi):
    s = df[(df["start_date"] >= lo) & (df["start_date"] < hi)]
    if not len(s):
        return None
    return {
        "window": label, "runs": len(s),
        "pct_vis_lt_500": round(100 * (s["vis_min"] < 500).mean(), 1),
        "pct_vis_lt_1000": round(100 * (s["vis_min"] < 1000).mean(), 1),
        "foggy_runs": int((s["vis_min"] < 500).sum()),
        "median_delay": round(s["target_delay_min"].median(), 1),
    }


def multiseed(tr, te, cols, seeds=(0, 1, 2, 3, 4, 5, 6, 7)):
    out = []
    for s in seeds:
        m = lgb.LGBMRegressor(objective="l1", n_estimators=400,
                              learning_rate=0.05, num_leaves=15,
                              min_child_samples=25, subsample=0.8,
                              colsample_bytree=0.8, verbose=-1, random_state=s)
        m.fit(tr[cols], tr["target_delay_min"],
              categorical_feature=[c for c in cols if c == "category"])
        p = m.predict(te[cols])
        out.append(np.mean(np.abs(p - te["target_delay_min"])))
    return np.array(out)


def main() -> int:
    df = ab.build()
    df["start_date"] = pd.to_datetime(df["start_date"])
    g = ab.groups(df)

    print("\n" + "=" * 74)
    print("1. FOG EXPOSURE IN EACH TRAINING SET")
    print("=" * 74)
    rows = [r for r in [
        fog_exposure(df, "A train (Feb-Nov 2025)", "2025-02-01", "2025-12-01"),
        fog_exposure(df, "A test  (Dec25-Jan26)", "2025-12-01", "2026-02-01"),
        fog_exposure(df, "B train (Feb25-Nov26)", "2025-02-01", "2026-11-16"),
        fog_exposure(df, "B test  (Dec 2026)", "2026-12-01", "2027-01-01"),
    ] if r]
    print(pd.DataFrame(rows).to_string(index=False))

    print("\n" + "=" * 74)
    print("2. WINDOW B OVER 8 SEEDS - is the weather gain real or noise?")
    print("=" * 74)
    tr = df[df["start_date"] < "2026-11-16"]
    te = df[(df["start_date"] >= "2026-12-01")]
    base_cols = sorted(set(g["history"]) | set(g["season"]))
    res = {}
    for label, keys in [
        ("history+season", ["history", "season"]),
        ("+weather", ["history", "season", "weather"]),
        ("+congestion", ["history", "season", "congestion"]),
        ("+weather+congestion", ["history", "season", "weather", "congestion"]),
        ("+segment", ["history", "season", "segment"]),
    ]:
        cols = sorted({c for k in keys for c in g[k]})
        res[label] = multiseed(tr, te, cols)

    ref = res["history+season"]
    rows = []
    for k, v in res.items():
        rows.append({
            "model": k, "MAE_mean": v.mean(), "MAE_std": v.std(),
            "delta_vs_base": v.mean() - ref.mean(),
            "beats_base_in": f"{int((v < ref).sum())}/8 seeds",
        })
    print(pd.DataFrame(rows).to_string(index=False,
                                       float_format=lambda x: f"{x:.2f}"))

    print("\n" + "=" * 74)
    print("3. WINDOW B, FOGGY TEST NIGHTS ONLY")
    print("=" * 74)
    foggy = te[te["vis_min"] < 1000]
    print(f"  n = {len(foggy)} foggy runs in the December 2026 test set")
    if len(foggy) >= 20:
        for label, keys in [("history+season", ["history", "season"]),
                            ("+weather", ["history", "season", "weather"])]:
            cols = sorted({c for k in keys for c in g[k]})
            v = multiseed(tr, foggy, cols)
            print(f"  {label:16s} MAE {v.mean():7.2f}  (sd {v.std():.2f})")

    print("\n" + "=" * 74)
    print("4. DOES SEGMENT HISTORY ADD ANYTHING TO TOTAL HISTORY?")
    print("=" * 74)
    seg_cols = [c for c in df.columns if c.startswith("hist_seg_")]
    if seg_cols and "hist_median_expanding" in df:
        sub = df[seg_cols + ["hist_median_expanding"]].dropna()
        tot = sub[seg_cols].sum(axis=1)
        print(f"  correlation(sum of segment medians, total historical median) "
              f"= {np.corrcoef(tot, sub['hist_median_expanding'])[0,1]:.3f}")
        print("  (near 1.0 means the segment split is redundant for predicting "
              "the total)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
