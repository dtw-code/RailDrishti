"""Checkpoint C4 — the gate the whole project turns on.

Question: does low visibility along the route actually predict a worse arrival
delay at Delhi? If yes, the fog thesis stands and the model has something to
learn. If no, you pivot TONIGHT (see PLAN.md C4), not on Saturday.

Run:  py -3.11 scripts\03_fog_signal.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from gatetime import config, raildata, weather

PASS_GAP_MIN = 25      # <200m bucket must sit this far above the >5k bucket
PASS_MIN_RUNS = 100    # low-visibility buckets need this many runs each


def join_weather(runs: pd.DataFrame, wp_times: pd.DataFrame, wx: pd.DataFrame) -> pd.DataFrame:
    """Attach per-run fog aggregates by looking up each waypoint's pass hour."""
    wp = wp_times.copy()
    wp["hour_key"] = wp["wp_time"].dt.floor("h").dt.tz_localize(None)

    w = wx.copy()
    w["hour_key"] = pd.to_datetime(w["time"]).dt.tz_localize(None)

    j = wp.merge(w, on=["waypoint", "hour_key"], how="inner")
    if j.empty:
        raise SystemExit(
            "Weather/rail join produced no rows. Check that waypoint codes in "
            "config.WAYPOINTS match station_code values in the dataset."
        )

    approach = j[
        j["waypoint"].isin(config.DELHI_APPROACH)
        & j["hour"].between(*config.APPROACH_HOURS, inclusive="left")
    ]

    key = ["train_number", "start_date"]
    agg = j.groupby(key).agg(
        vis_min=("visibility", "min"),
        vis_mean=("visibility", "mean"),
        hours_vis_lt_1000=("vis_lt_1000", "sum"),
        hours_vis_lt_200=("vis_lt_200", "sum"),
        fog_code_hours=("fog_code", "sum"),
        dewpoint_spread_min=("dewpoint_spread", "min"),
        rh_max=("relative_humidity_2m", "max"),
        cloud_cover_low_mean=("cloud_cover_low", "mean"),
        precip_total=("precipitation", "sum"),
        wind_max=("wind_speed_10m", "max"),
        waypoints_matched=("waypoint", "nunique"),
    ).reset_index()

    if not approach.empty:
        ap = approach.groupby(key).agg(
            vis_min_delhi_approach=("visibility", "min")
        ).reset_index()
        agg = agg.merge(ap, on=key, how="left")

    return runs.merge(agg, on=key, how="inner")


def main() -> int:
    print("Loading rail history (first run downloads from Hugging Face)...")
    stops = raildata.load_stops()
    print(f"  {len(stops):,} stop records")

    runs = raildata.clean(raildata.corridor_runs(stops))
    print(f"  {len(runs):,} corridor runs")

    if len(runs) < 3000:
        print(
            f"\nGATE: only {len(runs)} runs. PLAN.md C2 says widen the corridor "
            "(add eastern approaches via Kanpur) before going further."
        )

    print("\nLoading weather...")
    wx = weather.load_or_fetch()
    vis_ok = wx["visibility"].notna().mean()
    print(f"  {len(wx):,} hourly rows, visibility non-null {vis_ok:.1%}")
    if vis_ok < 0.95:
        print("\nGATE FAILED (C3): visibility is mostly null. Wrong API host?")
        return 1

    print("\nJoining...")
    df = join_weather(runs, raildata.waypoint_times(stops), wx)
    print(f"  {len(df):,} runs with weather")

    # Night-running trains only: fog matters overnight, and mixing in daytime
    # runs dilutes the signal into nothing.
    dep_hour = pd.to_datetime(df["sched_departure"]).dt.hour
    night = df[(dep_hour >= 16) | (dep_hour <= 4)].copy()
    print(f"  {len(night):,} night-departing runs\n")

    night["vis_bucket"] = pd.cut(
        night["vis_min"], bins=config.VIS_BUCKETS, labels=config.VIS_LABELS,
        right=False,
    )

    table = night.groupby("vis_bucket", observed=True)["target_delay_min"].agg(
        runs="size",
        median="median",
        p90=lambda s: s.quantile(0.90),
        mean="mean",
    ).round(1)

    print("Arrival delay at destination, by lowest visibility along route")
    print("(night-departing trains only)\n")
    print(table.to_string())

    # --- the verdict -------------------------------------------------------
    try:
        low = table.loc["<200", "median"]
        high = table.loc[">5k", "median"]
        low_n = int(table.loc["<200", "runs"])
    except KeyError:
        print("\nINCONCLUSIVE: the extreme buckets are empty. Widen the date range.")
        return 2

    gap = low - high
    print(f"\n  <200m median:  {low:.1f} min  (n={low_n})")
    print(f"  >5km  median:  {high:.1f} min")
    print(f"  gap:           {gap:.1f} min")

    ok_gap = gap >= PASS_GAP_MIN
    ok_n = low_n >= PASS_MIN_RUNS
    if ok_gap and ok_n:
        print(
            f"\nC4 PASSED. Dense fog costs ~{gap:.0f} extra minutes on this "
            "corridor. The thesis holds — build the model on it."
        )
        return 0

    print("\nC4 DID NOT PASS.")
    if not ok_n:
        print(f"  Only {low_n} runs under 200 m (need {PASS_MIN_RUNS}). "
              "Widen the corridor or the date range first — this may be a "
              "sample-size problem, not a signal problem.")
    if not ok_gap:
        print(f"  Gap is {gap:.0f} min, below the {PASS_GAP_MIN} min bar. "
              "Take the PLAN.md C4 fallback: keep the product, drive the verdict "
              "from per-train history, and show fog as context rather than "
              "claiming it as a predictor.")
    return 3


if __name__ == "__main__":
    sys.exit(main())
