"""Leak-free feature assembly (checkpoint C5).

Every feature here must be computable from information that existed BEFORE the
run being scored departed. The history and segment features use only strictly
earlier runs; the congestion features use only trains that had already arrived
somewhere by the cutoff moment.

Each builder returns a frame keyed on (train_number, start_date) so they can be
merged independently and ablated one group at a time.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import config

KEY = ["train_number", "start_date"]

# Corridor in travel order. Segments are consecutive pairs.
CORRIDOR_ORDER = ["LKO", "UN", "CNB", "ETW", "TDL", "ALJN", "GZB", "NDLS"]
SEGMENTS = list(zip(CORRIDOR_ORDER, CORRIDOR_ORDER[1:]))


# --------------------------------------------------------------------------
# A. This train's own history, from strictly earlier runs only
# --------------------------------------------------------------------------

def history_features(runs: pd.DataFrame) -> pd.DataFrame:
    """Prior-run statistics per (train, destination).

    `shift(1)` before every window is what makes this leak-free: the current
    run never contributes to its own feature.
    """
    df = runs.sort_values("start_date").copy()
    g = df.groupby(["train_number", "dest_code"])["target_delay_min"]

    prior = g.shift(1)
    df["hist_median_last7"] = (
        prior.groupby([df["train_number"], df["dest_code"]])
        .rolling(7, min_periods=3).median().reset_index(level=[0, 1], drop=True)
    )
    df["hist_median_expanding"] = (
        prior.groupby([df["train_number"], df["dest_code"]])
        .expanding(min_periods=3).median().reset_index(level=[0, 1], drop=True)
    )
    df["hist_p90_expanding"] = (
        prior.groupby([df["train_number"], df["dest_code"]])
        .expanding(min_periods=5).quantile(0.9).reset_index(level=[0, 1], drop=True)
    )
    df["hist_ontime_share"] = (
        (prior <= 15).groupby([df["train_number"], df["dest_code"]])
        .expanding(min_periods=3).mean().reset_index(level=[0, 1], drop=True)
    )
    df["hist_runs_seen"] = (
        prior.groupby([df["train_number"], df["dest_code"]])
        .expanding(min_periods=1).count().reset_index(level=[0, 1], drop=True)
    )
    cols = [c for c in df.columns if c.startswith("hist_")]
    return df[KEY + cols]


# --------------------------------------------------------------------------
# B. Season and schedule — free, always available
# --------------------------------------------------------------------------

def season_features(runs: pd.DataFrame) -> pd.DataFrame:
    df = runs[KEY].copy()
    dep = pd.to_datetime(runs["sched_departure"])
    arr = pd.to_datetime(runs["sched_arrival"])
    df["month"] = dep.dt.month
    df["day_of_week"] = dep.dt.dayofweek
    df["departure_hour"] = dep.dt.hour
    df["sched_duration_min"] = (arr - dep).dt.total_seconds() / 60
    df["category"] = runs["category"].astype("category")
    return df


# --------------------------------------------------------------------------
# C. Historical segment behaviour — the "Historical Segment Delay" proposal
# --------------------------------------------------------------------------

def segment_extra_delay(stops: pd.DataFrame) -> pd.DataFrame:
    """Delay ACCUMULATED on each corridor segment, per run.

    extra = arrival_delay at B - departure_delay at A. Negative means the train
    made up time on that stretch.
    """
    s = stops[stops["station_code"].isin(CORRIDOR_ORDER)].copy()
    arr = s.pivot_table(index=KEY, columns="station_code",
                        values="arrival_delay_min", aggfunc="first")
    dep = s.pivot_table(index=KEY, columns="station_code",
                        values="departure_delay_min", aggfunc="first")

    out = pd.DataFrame(index=arr.index)
    for a, b in SEGMENTS:
        if a in dep.columns and b in arr.columns:
            out[f"seg_{a}_{b}"] = arr[b] - dep[a]
    return out.reset_index()


def segment_history_features(seg: pd.DataFrame, runs: pd.DataFrame) -> pd.DataFrame:
    """Per-train prior medians of each segment's extra delay.

    Available at planning time because it is pure history. Leak-free by the same
    shift(1) trick.
    """
    seg_cols = [c for c in seg.columns if c.startswith("seg_")]
    df = runs[KEY].merge(seg, on=KEY, how="left").sort_values("start_date")

    out = df[KEY].copy()
    for c in seg_cols:
        prior = df.groupby("train_number")[c].shift(1)
        out[f"hist_{c}"] = (
            prior.groupby(df["train_number"])
            .expanding(min_periods=3).median().reset_index(level=0, drop=True)
        )
    # How much of this train's total loss happens on the fog-prone approach.
    approach = [f"hist_seg_{a}_{b}" for a, b in SEGMENTS
                if a in config.DELHI_APPROACH or b in config.DELHI_APPROACH]
    have = [c for c in approach if c in out.columns]
    if have:
        out["hist_approach_extra"] = out[have].sum(axis=1, min_count=1)
    allseg = [c for c in out.columns if c.startswith("hist_seg_")]
    if allseg:
        out["hist_worst_segment"] = out[allseg].max(axis=1)
    return out


# --------------------------------------------------------------------------
# D. Corridor congestion — the "nearby train delays" proposal
# --------------------------------------------------------------------------

def congestion_features(stops: pd.DataFrame, runs: pd.DataFrame,
                        lookback: str = "6h") -> pd.DataFrame:
    """How badly OTHER trains were running on this corridor, as of departure.

    Reconstructed from history exactly as a live station board would report it:
    only trains that had already ARRIVED somewhere by the cutoff count. This is
    a travel-day (live) feature — days ahead, you cannot know it.
    """
    s = stops[stops["station_code"].isin(config.DELHI_APPROACH)].copy()
    s = s.dropna(subset=["actual_arrival", "arrival_delay_min"])
    s = s.sort_values("actual_arrival")
    s = s.set_index(pd.DatetimeIndex(s["actual_arrival"]))

    roll = s["arrival_delay_min"].rolling(lookback)
    board = pd.DataFrame({
        "cong_median_delay": roll.median(),
        "cong_p90_delay": roll.quantile(0.9),
        "cong_pct_over_30": s["arrival_delay_min"].gt(30).rolling(lookback).mean(),
        "cong_trains_seen": roll.count(),
    })
    board = board[~board.index.duplicated(keep="last")].sort_index().reset_index(
        names="board_time"
    )

    left = runs[KEY].copy()
    left["cutoff"] = pd.to_datetime(runs["sched_departure"])
    left = left.dropna(subset=["cutoff"]).sort_values("cutoff")

    merged = pd.merge_asof(
        left, board, left_on="cutoff", right_on="board_time",
        direction="backward", tolerance=pd.Timedelta("6h"),
    )
    cols = [c for c in merged.columns if c.startswith("cong_")]
    return merged[KEY + cols]


# --------------------------------------------------------------------------
# E. Scheduled traffic density — the "how busy is the timetable" proposal
# --------------------------------------------------------------------------

def density_features(stops: pd.DataFrame, runs: pd.DataFrame) -> pd.DataFrame:
    """Scheduled trains per hour at the busiest corridor station on the way.

    Pure timetable, so available arbitrarily far ahead.
    """
    s = stops[stops["station_code"].isin(config.DELHI_APPROACH)].copy()
    t = pd.to_datetime(s["scheduled_arrival"].fillna(s["scheduled_departure"]))
    s = s.assign(hour=t.dt.hour, dow=t.dt.dayofweek).dropna(subset=["hour"])

    dens = (
        s.groupby(["station_code", "hour"]).size()
        / s["start_date"].nunique()
    ).rename("trains_per_hour").reset_index()

    dep = pd.to_datetime(runs["sched_departure"])
    out = runs[KEY].copy()
    # Density at the hour this run is scheduled through the approach, averaged.
    lookup = dens.groupby("hour")["trains_per_hour"].mean()
    out["sched_density_dep_hour"] = dep.dt.hour.map(lookup).values
    arr_hour = pd.to_datetime(runs["sched_arrival"]).dt.hour
    out["sched_density_arr_hour"] = arr_hour.map(lookup).values
    out["sched_density_max"] = out[
        ["sched_density_dep_hour", "sched_density_arr_hour"]
    ].max(axis=1)
    return out


# --------------------------------------------------------------------------

def assemble(runs: pd.DataFrame, parts: list[pd.DataFrame]) -> pd.DataFrame:
    out = runs.copy()
    for p in parts:
        out = out.merge(p, on=KEY, how="left")
    return out


def assert_no_leakage(runs: pd.DataFrame, feats: pd.DataFrame) -> None:
    """Cheap structural check: a train's first-ever run cannot have history."""
    first = runs.sort_values("start_date").groupby("train_number").head(1)[KEY]
    merged = first.merge(feats, on=KEY, how="left")
    hist = [c for c in merged.columns
            if c.startswith("hist_") and c != "hist_runs_seen"]
    bad = merged[hist].notna().any(axis=1).sum() if hist else 0
    if bad:
        raise AssertionError(
            f"LEAKAGE: {bad} first-ever runs carry history features. "
            "A run must never see itself or any later run."
        )
    print(f"  leakage check passed ({len(first)} first-runs have no history)")
