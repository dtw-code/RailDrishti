"""Advance planning vs live prediction, evaluated separately and by horizon.

The earlier congestion result used a cutoff of scheduled departure -- a 0-hour
horizon. That is a LIVE result and says nothing about advance planning. This
script fixes that:

  1. congestion re-measured at 72h / 24h / 6h / 1h before departure, and
     in-journey, each as its own model
  2. corridor-wide historical reliability (many trains, lagged, seasonal) as a
     candidate ADVANCE feature, retained only if it earns held-out performance
  3. strictly separated ADVANCE and LIVE feature sets
  4. the advance PROBABILITY model against per-train and seasonal empirical
     delay distributions, which is the baseline that actually matters

Run:  py -3.11 scripts\08_horizons.py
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

from gatetime import features as F, raildata, weather

warnings.filterwarnings("ignore")
ab = import_module("05_ablation")

HORIZONS = ["72h", "24h", "6h", "1h", "0h"]
TR_END, TE_START = "2026-11-16", "2026-12-01"
SEEDS = range(6)
LATE = 60  # the deadline proxy, in minutes


def build():
    stops = raildata.load_stops()
    runs = raildata.clean(raildata.corridor_runs(stops))
    wx = weather.load_or_fetch()
    runs = ab.join_weather(runs, raildata.waypoint_times(stops), wx)

    board = F._corridor_board(stops)
    parts = [F.history_features(runs), F.season_features(runs)]

    # Congestion at each horizon, suffixed so they never mix.
    for h in HORIZONS:
        c = F.congestion_features(stops, runs, horizon=h, board=board)
        c = c.rename(columns={col: f"{col}_{h}" for col in c.columns
                              if col.startswith("cong_")})
        parts.append(c)

    parts.append(F.corridor_history_features(runs, horizon_days=3))
    parts.append(F.in_journey_features(stops, runs, at="CNB", board=board))

    df = F.assemble(runs, parts)
    F.assert_no_leakage(runs, df)
    df["start_date"] = pd.to_datetime(df["start_date"])
    return df


def cols_for(df, keys):
    g = ab.groups(df)
    base = sorted(set(g["history"]) | set(g["season"]))
    out = set(base)
    for k in keys:
        if k == "weather":
            out |= set(g["weather"])
        elif k == "corridor":
            out |= {c for c in df.columns if c.startswith("corr_")}
        elif k == "injourney":
            out |= {c for c in df.columns if c.startswith("live_")}
        elif k.startswith("cong@"):
            h = k.split("@")[1]
            out |= {c for c in df.columns if c.startswith("cong_")
                    and c.endswith(f"_{h}")}
    return sorted(out)


def mae_multiseed(tr, te, cols):
    cat = [c for c in cols if c == "category"]
    vals = []
    for s in SEEDS:
        m = lgb.LGBMRegressor(objective="l1", n_estimators=400,
                              learning_rate=0.05, num_leaves=15,
                              min_child_samples=25, subsample=0.8,
                              colsample_bytree=0.8, verbose=-1, random_state=s)
        m.fit(tr[cols], tr["target_delay_min"], categorical_feature=cat)
        vals.append(np.abs(m.predict(te[cols]) - te["target_delay_min"]).mean())
    return np.array(vals)


def prob_multiseed(tr, te, cols, thr=LATE):
    cat = [c for c in cols if c == "category"]
    y_tr = (tr["target_delay_min"] > thr).astype(int)
    ps = []
    for s in SEEDS:
        m = lgb.LGBMClassifier(n_estimators=300, learning_rate=0.05,
                               num_leaves=15, min_child_samples=25,
                               subsample=0.8, colsample_bytree=0.8,
                               verbose=-1, random_state=s)
        m.fit(tr[cols], y_tr, categorical_feature=cat)
        ps.append(m.predict_proba(te[cols])[:, 1])
    return np.mean(ps, axis=0)


def main() -> int:
    df = build()
    tr = df[df["start_date"] < TR_END]
    te = df[df["start_date"] >= TE_START].copy()
    print(f"\ntrain {len(tr):,}   test {len(te):,} (December 2026)")

    ref = mae_multiseed(tr, te, cols_for(df, []))
    print(f"\nADVANCE baseline (history + season only): MAE "
          f"{ref.mean():.2f} (sd {ref.std():.2f})")

    # ---------------------------------------------------------------- 1
    print("\n" + "=" * 78)
    print("1. CONGESTION BY PREDICTION HORIZON")
    print("   72h/24h = advance planning.  1h/0h = near-departure.  "
          "in-journey = live.")
    print("=" * 78)
    rows = []
    for h in HORIZONS:
        v = mae_multiseed(tr, te, cols_for(df, [f"cong@{h}"]))
        cover = df[f"cong_median_delay_{h}"].notna().mean()
        rows.append({
            "cutoff": f"{h} before departure", "MAE": v.mean(), "sd": v.std(),
            "delta": v.mean() - ref.mean(),
            "wins": f"{int((v < ref).sum())}/{len(SEEDS)}",
            "coverage": f"{cover:.0%}",
        })
    v = mae_multiseed(tr, te, cols_for(df, ["injourney"]))
    rows.append({"cutoff": "in-journey (at Kanpur)", "MAE": v.mean(),
                 "sd": v.std(), "delta": v.mean() - ref.mean(),
                 "wins": f"{int((v < ref).sum())}/{len(SEEDS)}",
                 "coverage": f"{df['live_delay_so_far'].notna().mean():.0%}"})
    print(pd.DataFrame(rows).to_string(index=False,
                                       float_format=lambda x: f"{x:.2f}"))

    # ---------------------------------------------------------------- 2
    print("\n" + "=" * 78)
    print("2. CORRIDOR-WIDE HISTORICAL RELIABILITY as an ADVANCE feature")
    print("=" * 78)
    v = mae_multiseed(tr, te, cols_for(df, ["corridor"]))
    print(f"  history+season            MAE {ref.mean():7.2f} (sd {ref.std():.2f})")
    print(f"  + corridor history        MAE {v.mean():7.2f} (sd {v.std():.2f})"
          f"   delta {v.mean()-ref.mean():+.2f}   "
          f"wins {int((v < ref).sum())}/{len(SEEDS)}")
    vw = mae_multiseed(tr, te, cols_for(df, ["corridor", "weather"]))
    print(f"  + corridor + weather      MAE {vw.mean():7.2f} (sd {vw.std():.2f})"
          f"   delta {vw.mean()-ref.mean():+.2f}   "
          f"wins {int((vw < ref).sum())}/{len(SEEDS)}")

    # ---------------------------------------------------------------- 3
    print("\n" + "=" * 78)
    print("3. THE TWO MODELS, KEPT SEPARATE")
    print("=" * 78)
    adv = cols_for(df, ["weather", "corridor", "cong@72h"])
    live = cols_for(df, ["weather", "corridor", "cong@0h", "injourney"])
    va, vl = mae_multiseed(tr, te, adv), mae_multiseed(tr, te, live)
    print(f"  ADVANCE (>=72h: history, season, weather, corridor history)")
    print(f"      {len(adv)} features   MAE {va.mean():7.2f} (sd {va.std():.2f})"
          f"   vs baseline {va.mean()-ref.mean():+.2f}")
    print(f"  LIVE (in-journey: + own delay so far, live congestion)")
    print(f"      {len(live)} features   MAE {vl.mean():7.2f} (sd {vl.std():.2f})"
          f"   vs baseline {vl.mean()-ref.mean():+.2f}")

    # ---------------------------------------------------------------- 4
    print("\n" + "=" * 78)
    print(f"4. ADVANCE PROBABILITY MODEL vs EMPIRICAL DISTRIBUTIONS")
    print(f"   target: P(arrives more than {LATE} min late)")
    print("=" * 78)
    y_te = (te["target_delay_min"] > LATE).astype(int)
    base_rate = (tr["target_delay_min"] > LATE).mean()
    print(f"  December actual rate {y_te.mean():.1%}   "
          f"(training rate {base_rate:.1%})")

    cands = {}
    # E1: this train's own empirical exceedance rate, from prior runs only.
    e1 = te["hist_ontime_share"]
    cands["E1 per-train empirical (1 - on-time share)"] = (1 - e1).fillna(base_rate)
    # E2: seasonal corridor empirical rate for this month and hour band.
    cands["E2 seasonal corridor empirical"] = te["corr_season_late_rate"].fillna(base_rate)
    # E3: blend of the two.
    cands["E3 blend of E1 and E2"] = (
        0.5 * (1 - e1).fillna(base_rate)
        + 0.5 * te["corr_season_late_rate"].fillna(base_rate)
    )
    cands["E0 constant base rate"] = pd.Series(base_rate, index=te.index)
    cands["M-advance (model, >=72h)"] = pd.Series(
        prob_multiseed(tr, te, adv), index=te.index)
    cands["M-live (model, in-journey)"] = pd.Series(
        prob_multiseed(tr, te, live), index=te.index)

    rows = []
    for name, p in cands.items():
        p = p.clip(0.001, 0.999)
        rows.append({
            "estimator": name,
            "AUC": (roc_auc_score(y_te, p) if p.nunique() > 1 else float("nan")),
            "Brier": brier_score_loss(y_te, p),
            "mean_pred": p.mean(),
        })
    r = pd.DataFrame(rows)
    print()
    print(r.to_string(index=False, float_format=lambda x: f"{x:.3f}"))

    print("\n  Calibration of the ADVANCE model:")
    im = import_module("07_risk_ranking")
    print(im.calibration_table(
        y_te, cands["M-advance (model, >=72h)"].clip(0.001, 0.999).to_numpy()
    ).to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
