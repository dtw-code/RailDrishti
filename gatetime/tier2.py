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


# ==========================================================================
# T2.2 — empirical remaining-delay distributions
# ==========================================================================

# Fine CDF grid. Exceedance is read off by interpolating this, which keeps the
# artefact compact (it is what A1 exports to S3) and makes probabilities
# monotone by construction.
GRID = np.round(np.arange(0.01, 1.00, 0.02), 4)

# Back-off thresholds. Below these we move to a less specific level rather than
# quote a distribution built on a handful of runs.
MIN_N_TRAIN = 10     # (train, dest, cutoff station)
MIN_N_POOLED = 20    # (cutoff station, delay bucket)

DELAY_BUCKETS = [-np.inf, 0, 15, 30, 60, 120, np.inf]
BUCKET_LABELS = ["early", "0-15", "15-30", "30-60", "60-120", "120+"]

# Observation provenance. These are different grades of evidence and the UI
# must not present them as equivalent.
OBS_EN_ROUTE = "en_route_arrival"
OBS_ORIGIN_ARRIVAL = "origin_arrival"
OBS_ORIGIN_DEPARTURE = "origin_departure"
OBS_PRE_DEPARTURE = "pre_departure_estimate"


def _bucket(delay: float) -> str:
    return BUCKET_LABELS[
        int(np.digitize([delay], DELAY_BUCKETS[1:-1], right=False)[0])
    ]


@dataclass
class RemainingEstimate:
    """Predicted final arrival delay, given what was observed at the cutoff."""

    cutoff_delay: float
    level: str                 # which back-off level supplied the distribution
    n: int
    grid_values: np.ndarray    # remaining-delay quantiles on GRID
    observation: str

    def final_quantile(self, q: float) -> float:
        """Predicted FINAL arrival delay at probability `q`."""
        return float(self.cutoff_delay + np.interp(q, GRID, self.grid_values))

    def exceedance(self, minutes: float) -> float:
        """Smoothed P(final arrival delay > `minutes`). Monotone in `minutes`."""
        need = minutes - self.cutoff_delay          # remaining must exceed this
        # P(remaining <= need) read off the inverse CDF, then complemented.
        p_below = float(np.interp(need, self.grid_values, GRID,
                                  left=0.0, right=1.0))
        p = 1.0 - p_below
        # Never promise 0% or 100% off a finite sample.
        eps = 1.0 / (self.n + 2.0)
        return float(np.clip(p, eps, 1.0 - eps))

    @property
    def best_recovery(self) -> float:
        """Most time ever made up after this kind of observation, in minutes."""
        return float(-self.grid_values.min())


class RemainingStore:
    """Empirical distributions of remaining delay, with a declared back-off.

    `as_of` is the knowledge cutoff: only runs that started strictly before it
    contribute, so a December prediction never sees December outcomes.
    """

    def __init__(self, runs: pd.DataFrame, cutoffs: pd.DataFrame,
                 as_of=None):
        df = runs.merge(cutoffs, on=KEY, how="inner")
        df["start_date"] = pd.to_datetime(df["start_date"])
        if as_of is not None:
            df = df[df["start_date"] < pd.Timestamp(as_of)]
        df = df[df["target_delay_min"].notna()
                & df["cutoff_delay_min"].notna()].copy()
        df["remaining"] = df["target_delay_min"] - df["cutoff_delay_min"]
        df["delay_bucket"] = [_bucket(d) for d in df["cutoff_delay_min"]]

        self.as_of = as_of
        self._n_source = len(df)
        self._by_train = self._grids(
            df, ["train_number", "dest_code", "cutoff_station"])
        self._by_pooled = self._grids(df, ["cutoff_station", "delay_bucket"])
        self._global = (np.quantile(df["remaining"], GRID), len(df))

    @staticmethod
    def _grids(df: pd.DataFrame, keys: list[str]) -> dict:
        out = {}
        for k, g in df.groupby(keys, observed=True):
            vals = g["remaining"].to_numpy(dtype=float)
            out[k if isinstance(k, tuple) else (k,)] = (
                np.quantile(vals, GRID), len(vals))
        return out

    def estimate(self, train_number: str, dest_code: str, cutoff_station: str,
                 cutoff_delay: float,
                 observation: str = OBS_EN_ROUTE) -> RemainingEstimate:
        """Most specific distribution with enough support; else back off."""
        k0 = (train_number, dest_code, cutoff_station)
        hit = self._by_train.get(k0)
        if hit and hit[1] >= MIN_N_TRAIN:
            return RemainingEstimate(cutoff_delay, "train", hit[1], hit[0],
                                     observation)

        k1 = (cutoff_station, _bucket(cutoff_delay))
        hit = self._by_pooled.get(k1)
        if hit and hit[1] >= MIN_N_POOLED:
            return RemainingEstimate(cutoff_delay, "station+bucket", hit[1],
                                     hit[0], observation)

        g, n = self._global
        return RemainingEstimate(cutoff_delay, "global", n, g, observation)

    # ---------------------------------------------------------------- export
    def to_frame(self) -> pd.DataFrame:
        """Compact artefact for S3/Lambda (checkpoint A1).

        One row per key; the CDF grid becomes columns. No raw history needed at
        request time.
        """
        rows = []
        for (tn, dc, st), (g, n) in self._by_train.items():
            rows.append({"level": "train", "k1": tn, "k2": dc, "k3": st,
                         "n": n, **{f"q{int(p*100):02d}": v
                                    for p, v in zip(GRID, g)}})
        for (st, b), (g, n) in self._by_pooled.items():
            rows.append({"level": "station+bucket", "k1": st, "k2": b,
                         "k3": None, "n": n,
                         **{f"q{int(p*100):02d}": v for p, v in zip(GRID, g)}})
        g, n = self._global
        rows.append({"level": "global", "k1": None, "k2": None, "k3": None,
                     "n": n, **{f"q{int(p*100):02d}": v
                                for p, v in zip(GRID, g)}})
        return pd.DataFrame(rows)


# --------------------------------------------------------------------------
# Verdict: already missed vs merely running late
# --------------------------------------------------------------------------

ALREADY_MISSED = "already_missed"
AT_RISK = "at_risk"


def reassess(est: RemainingEstimate, slack_min: float,
             persistence_only: bool = False) -> dict:
    """Tier 2 deadline risk for one running train.

    `slack_min` is minutes of delay the trip can absorb (tier1.minutes_of_slack).
    """
    required_recovery = est.cutoff_delay - slack_min

    # "Already missed" is a factual claim, not a high probability: the train
    # would have to make up more time than has EVER been made up from here.
    if required_recovery > 0 and required_recovery > est.best_recovery:
        return {
            "status": ALREADY_MISSED, "p_miss": 1.0,
            "level": est.level, "n": est.n, "observation": est.observation,
            "required_recovery_min": round(required_recovery, 1),
            "best_recovery_min": round(est.best_recovery, 1),
            "message": (f"already {est.cutoff_delay:.0f} min down with "
                        f"{slack_min:.0f} min of buffer; it has never made up "
                        f"{required_recovery:.0f} min from here"),
        }

    if persistence_only:
        p = 0.95 if est.cutoff_delay > slack_min else 0.05
    else:
        p = est.exceedance(slack_min)

    return {
        "status": AT_RISK, "p_miss": round(p, 4),
        "level": est.level, "n": est.n, "observation": est.observation,
        "required_recovery_min": round(max(required_recovery, 0.0), 1),
        "predicted_final_median": round(est.final_quantile(0.5), 1),
        "predicted_final_low": round(est.final_quantile(0.1), 1),
        "predicted_final_high": round(est.final_quantile(0.9), 1),
    }
