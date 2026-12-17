"""Checkpoints C6+C7 — does each proposed feature group actually earn its place?

Runs the ablation the review asked for: history -> +season -> +weather ->
+segment -> +congestion -> +density, on a time-based split, against a naive
baseline. Every group is added cumulatively AND tested in isolation, because a
group that helps on its own may add nothing once another group is present.

Run:  py -3.11 scripts\05_ablation.py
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

from gatetime import config, features as F, raildata, weather

warnings.filterwarnings("ignore")
join_weather = import_module("03_fog_signal").join_weather

WEATHER_COLS = [
    "vis_min", "vis_mean", "hours_vis_lt_1000", "hours_vis_lt_200",
    "fog_code_hours", "dewpoint_spread_min", "rh_max",
    "cloud_cover_low_mean", "precip_total", "wind_max",
    "vis_min_delhi_approach",
]


def build() -> pd.DataFrame:
    stops = raildata.load_stops()
    runs = raildata.clean(raildata.corridor_runs(stops))

    wx = weather.load_or_fetch()
    runs = join_weather(runs, raildata.waypoint_times(stops), wx)
    print(f"  {len(runs):,} runs with weather")

    seg = F.segment_extra_delay(stops)
    parts = [
        F.history_features(runs),
        F.season_features(runs),
        F.segment_history_features(seg, runs),
        F.congestion_features(stops, runs),
        F.density_features(stops, runs),
    ]
    df = F.assemble(runs, parts)
    F.assert_no_leakage(runs, df)
    df["start_date"] = pd.to_datetime(df["start_date"])
    return df


def groups(df: pd.DataFrame) -> dict[str, list[str]]:
    def have(cols):
        return [c for c in cols if c in df.columns]
    return {
        "history": have(["hist_median_last7", "hist_median_expanding",
                         "hist_p90_expanding", "hist_ontime_share",
                         "hist_runs_seen"]),
        "season": have(["month", "day_of_week", "departure_hour",
                        "sched_duration_min", "category"]),
        "weather": have(WEATHER_COLS),
        "segment": have([c for c in df.columns
                         if c.startswith("hist_seg_")]
                        + ["hist_approach_extra", "hist_worst_segment"]),
        "congestion": have([c for c in df.columns if c.startswith("cong_")]),
        "density": have([c for c in df.columns if c.startswith("sched_density")]),
    }


def fit_eval(tr, te, cols) -> dict:
    X_tr, y_tr = tr[cols], tr["target_delay_min"]
    X_te, y_te = te[cols], te["target_delay_min"]
    m = lgb.LGBMRegressor(
        objective="l1", n_estimators=400, learning_rate=0.05,
        num_leaves=15, min_child_samples=25, subsample=0.8,
        colsample_bytree=0.8, verbose=-1, random_state=0,
    )
    m.fit(X_tr, y_tr, categorical_feature=[c for c in cols if c == "category"])
    p = m.predict(X_te)
    return {
        "MAE": float(np.mean(np.abs(p - y_te))),
        "within15": float(np.mean(np.abs(p - y_te) <= 15)),
        "n_feat": len(cols),
    }


def run_window(df: pd.DataFrame, name: str, tr_end: str, te_start: str,
               te_end: str) -> pd.DataFrame:
    tr = df[df["start_date"] < tr_end]
    te = df[(df["start_date"] >= te_start) & (df["start_date"] <= te_end)]
    print(f"\n{'='*74}\n{name}: train {len(tr):,} runs (< {tr_end})  "
          f"test {len(te):,} runs ({te_start} .. {te_end})\n{'='*74}")
    if len(te) < 100 or len(tr) < 500:
        print("  too few runs, skipping")
        return pd.DataFrame()

    g = groups(df)
    y = te["target_delay_min"]

    rows = []
    # Naive baselines, no model at all.
    rows.append({"model": "B0 predict 0", **{
        "MAE": float(np.mean(np.abs(y))),
        "within15": float(np.mean(np.abs(y) <= 15)), "n_feat": 0}})
    med = tr["target_delay_min"].median()
    rows.append({"model": "B1 global median", **{
        "MAE": float(np.mean(np.abs(med - y))),
        "within15": float(np.mean(np.abs(med - y) <= 15)), "n_feat": 0}})
    hm = te["hist_median_expanding"].fillna(med)
    rows.append({"model": "B2 this train's median", **{
        "MAE": float(np.mean(np.abs(hm - y))),
        "within15": float(np.mean(np.abs(hm - y) <= 15)), "n_feat": 1}})

    # Cumulative ladder.
    ladder, cols = [
        ("M1 history", ["history"]),
        ("M2 +season", ["history", "season"]),
        ("M3 +weather", ["history", "season", "weather"]),
        ("M4 +segment", ["history", "season", "weather", "segment"]),
        ("M5 +congestion", ["history", "season", "weather", "segment", "congestion"]),
        ("M6 +density", ["history", "season", "weather", "segment", "congestion", "density"]),
    ], None
    for label, keys in ladder:
        cols = sorted({c for k in keys for c in g[k]})
        rows.append({"model": label, **fit_eval(tr, te, cols)})

    out = pd.DataFrame(rows)
    base = out.loc[out["model"] == "M2 +season", "MAE"].iloc[0]
    out["vs_M2"] = (out["MAE"] - base).round(2)
    print(out.to_string(index=False, float_format=lambda v: f"{v:.3f}"))

    # Isolation test: each group ON TOP OF history+season only.
    print("\n  Marginal value of each group, added to history+season alone:")
    iso = []
    for k in ("weather", "segment", "congestion", "density"):
        if not g[k]:
            continue
        cols = sorted(set(g["history"]) | set(g["season"]) | set(g[k]))
        r = fit_eval(tr, te, cols)
        iso.append({"added": k, "MAE": r["MAE"], "delta": round(r["MAE"] - base, 2),
                    "n_feat": r["n_feat"]})
    if iso:
        print(pd.DataFrame(iso).to_string(index=False,
                                          float_format=lambda v: f"{v:.3f}"))

    # Where weather should help most, if the thesis is right.
    foggy = te[te["vis_min"] < 500]
    if len(foggy) >= 30:
        print(f"\n  Foggy-night subset only (n={len(foggy)}):")
        sub = []
        for label, keys in [("history+season", ["history", "season"]),
                            ("+weather", ["history", "season", "weather"])]:
            cols = sorted({c for k in keys for c in g[k]})
            X = tr[cols]
            m = lgb.LGBMRegressor(objective="l1", n_estimators=400,
                                  learning_rate=0.05, num_leaves=15,
                                  min_child_samples=25, verbose=-1,
                                  random_state=0)
            m.fit(X, tr["target_delay_min"],
                  categorical_feature=[c for c in cols if c == "category"])
            p = m.predict(foggy[cols])
            sub.append({"model": label,
                        "MAE": float(np.mean(np.abs(p - foggy["target_delay_min"])))})
        s = pd.DataFrame(sub)
        s["delta"] = (s["MAE"] - s["MAE"].iloc[0]).round(2)
        print(s.to_string(index=False, float_format=lambda v: f"{v:.3f}"))

    return out


def main() -> int:
    print("Building features...")
    df = build()
    print(f"\n  {len(df):,} runs x {df.shape[1]} columns")
    g = groups(df)
    for k, v in g.items():
        print(f"    {k:11s} {len(v):2d} features")

    run_window(df, "WINDOW A - winter 2025/26 (fog-rich, large)",
               "2025-12-01", "2025-12-01", "2026-01-31")
    run_window(df, "WINDOW B - December 2026 (recent)",
               "2026-11-16", "2026-12-01", "2026-12-31")
    return 0


if __name__ == "__main__":
    sys.exit(main())
