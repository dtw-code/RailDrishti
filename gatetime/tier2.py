"""Tier 2 — dynamic reassessment.

T2.1 lives here: choosing the observation cutoff per route.

The earlier in-journey work hard-coded Kanpur and reached only 47% of runs.
That was never a data-quality problem — most corridor trains simply reach Delhi
without calling at Kanpur (PLAN.md 9d). The fix is to pick, for each run, the
LAST corridor station it actually reports from that still leaves useful lead
time before the destination.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import config
from .features import CORRIDOR_ORDER, KEY

# A cutoff is only useful if there is still journey left to predict.
DEFAULT_MIN_LEAD_MIN = 60


@dataclass
class Cutoff:
    """Where a running train was last observed, and how late it was there."""

    station_code: str
    delay_min: float
    observed_at: pd.Timestamp
    lead_min: float          # scheduled minutes from here to destination
    stations_remaining: int


def route_cutoffs(stops: pd.DataFrame, runs: pd.DataFrame,
                  min_lead_min: int = DEFAULT_MIN_LEAD_MIN,
                  require_reported: bool = False) -> pd.DataFrame:
    """Per-run observation cutoff: the last reporting station before arrival.

    Returns one row per run that has a usable cutoff, with the delay observed
    there and how much journey remains. Runs with no usable cutoff are simply
    absent — they fall back to Tier 1, which is the correct behaviour.
    """
    cand = stops[stops["station_code"].isin(CORRIDOR_ORDER)].copy()
    cand = cand.dropna(subset=["actual_arrival", "arrival_delay_min"])
    if require_reported and "arrival_reported" in cand.columns:
        cand = cand[cand["arrival_reported"].fillna(True)]

    # Attach each run's destination stop so we can measure lead time and
    # exclude the destination itself from being its own cutoff.
    dest = runs[KEY + ["dest_code", "origin_code", "sched_arrival", "seq_dst"]]
    j = cand.merge(dest, on=KEY, how="inner")

    j = j[j["seq"] < j["seq_dst"]]

    sched_here = pd.to_datetime(j["scheduled_arrival"].fillna(
        j["scheduled_departure"]))
    j["lead_min"] = (
        pd.to_datetime(j["sched_arrival"]) - sched_here
    ).dt.total_seconds() / 60
    j = j[j["lead_min"] >= min_lead_min]

    if j.empty:
        return pd.DataFrame(columns=KEY + [
            "cutoff_station", "cutoff_delay_min", "cutoff_observed_at",
            "cutoff_lead_min", "cutoff_stations_remaining"])

    # Last reporting station wins: the freshest observation available.
    j = j.sort_values(KEY + ["seq"])
    last = j.groupby(KEY, as_index=False).last()

    n_remaining = (
        j.groupby(KEY)["seq"].size().rename("cutoff_stations_remaining")
        .reset_index()
    )

    out = last.rename(columns={
        "station_code": "cutoff_station",
        "arrival_delay_min": "cutoff_delay_min",
        "actual_arrival": "cutoff_observed_at",
        "lead_min": "cutoff_lead_min",
    })[KEY + ["cutoff_station", "cutoff_delay_min", "cutoff_observed_at",
              "cutoff_lead_min", "origin_code"]]

    # A cutoff at the train's own origin is NOT in-journey progress -- it only
    # says whether it left late. That belongs to pre-departure reassessment,
    # and lumping the two together would overstate in-journey coverage.
    out["cutoff_kind"] = np.where(
        out["cutoff_station"] == out["origin_code"], "origin", "en_route")
    out = out.drop(columns="origin_code")
    return out.merge(n_remaining, on=KEY, how="left")


def coverage_report(stops: pd.DataFrame, runs: pd.DataFrame,
                    min_lead_min: int = DEFAULT_MIN_LEAD_MIN) -> dict:
    """How many runs get a usable cutoff, and where those cutoffs land."""
    cut = route_cutoffs(stops, runs, min_lead_min=min_lead_min)
    merged = runs.merge(cut, on=KEY, how="left")
    have = merged["cutoff_station"].notna()
    en_route = merged["cutoff_kind"].eq("en_route")
    return {
        "runs": len(runs),
        "with_cutoff": int(have.sum()),
        "coverage": float(have.mean()),
        "en_route": int(en_route.sum()),
        "coverage_en_route": float(en_route.mean()),
        "by_station": (merged.loc[have, "cutoff_station"]
                       .value_counts().to_dict()),
        "by_dest": (merged.assign(ok=have).groupby("dest_code")["ok"]
                    .agg(["size", "mean"]).round(3)),
        "median_lead_min": float(merged.loc[have, "cutoff_lead_min"].median()),
        "table": merged,
    }
