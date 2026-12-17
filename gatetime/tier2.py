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
        df = df[df["target_delay_min"].notna()
                & df["cutoff_delay_min"].notna()].copy()

        # A run's remaining-delay outcome is only knowable once the train has
        # ACTUALLY ARRIVED. Filtering on start_date would admit journeys that
        # began before the boundary but finished after it -- an overnight train
        # leaving on 30 Nov and arriving 1 Dec was still in motion at the
        # cutoff, so its outcome did not exist yet.
        df["completed_at"] = (
            pd.to_datetime(df["sched_arrival"])
            + pd.to_timedelta(df["target_delay_min"], unit="m")
        )
        self.excluded_in_flight = 0
        if as_of is not None:
            boundary = pd.Timestamp(as_of)
            if boundary.tzinfo is None and df["completed_at"].dt.tz is not None:
                boundary = boundary.tz_localize(df["completed_at"].dt.tz)
            started_before = df["start_date"] < pd.Timestamp(as_of)
            finished_before = df["completed_at"] < boundary
            self.excluded_in_flight = int((started_before & ~finished_before).sum())
            df = df[finished_before]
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
# Verdict states
# --------------------------------------------------------------------------

# Three DISTINCT states. The earlier single "already_missed" conflated a
# historical limitation with a factual impossibility, which is not a claim the
# data can support: a train making up more time than ever recorded is unlikely,
# not impossible.
DEADLINE_MISSED = "DEADLINE_MISSED"          # the deadline has actually passed
EXTREMELY_UNLIKELY = "EXTREMELY_UNLIKELY"    # beyond observed recovery
AT_RISK = "AT_RISK"                          # achievable but uncertain


def reassess(est: RemainingEstimate, slack_min: float,
             now: pd.Timestamp | None = None,
             deadline: pd.Timestamp | None = None,
             arrived: bool = False,
             persistence_only: bool = False) -> dict:
    """Tier 2 deadline risk for one train, given what was observed at the cutoff.

    `slack_min` is the delay the trip can absorb (tier1.minutes_of_slack).
    `now` and `deadline` are needed to tell a *passed* deadline from an
    unlikely one; without them the function never claims DEADLINE_MISSED.
    """
    required_recovery = est.cutoff_delay - slack_min
    p = (0.95 if est.cutoff_delay > slack_min else 0.05) if persistence_only \
        else est.exceedance(slack_min)

    base = {
        "level": est.level, "n": est.n, "observation": est.observation,
        "required_recovery_min": round(max(required_recovery, 0.0), 1),
        "best_recovery_observed_min": round(est.best_recovery, 1),
        "predicted_final_median": round(est.final_quantile(0.5), 1),
        "predicted_final_low": round(est.final_quantile(0.1), 1),
        "predicted_final_high": round(est.final_quantile(0.9), 1),
    }

    # 1. The deadline has actually passed and the train is not there yet.
    #    This is the only state that is a matter of fact.
    if now is not None and deadline is not None and not arrived:
        if pd.Timestamp(now) >= pd.Timestamp(deadline):
            return {**base, "status": DEADLINE_MISSED, "p_miss": 1.0,
                    "message": "the deadline has passed and the train has not "
                               "arrived"}

    # 2. Still achievable, but it would need a recovery never recorded from
    #    here. High probability of missing -- NOT certainty.
    if required_recovery > 0 and required_recovery > est.best_recovery:
        return {**base, "status": EXTREMELY_UNLIKELY, "p_miss": round(p, 4),
                "message": (f"{est.cutoff_delay:.0f} min down with "
                            f"{slack_min:.0f} min of buffer: it would need to "
                            f"make up {required_recovery:.0f} min, more than "
                            f"the {est.best_recovery:.0f} min best ever "
                            f"recorded from here")}

    # 3. Achievable and uncertain.
    return {**base, "status": AT_RISK, "p_miss": round(p, 4)}


# ==========================================================================
# T2.3 — tier handover
# ==========================================================================

# An observation older than this is stale: the train has moved on and the
# reading no longer describes where it is.
MAX_OBSERVATION_AGE_MIN = 180

# Observation kinds that are sufficient on their own to move to Tier 2.
# Pre-departure is deliberately NOT here: before the train leaves there is no
# train-specific evidence, and weather or congestion must not move a number.
ELIGIBLE_FOR_TIER2 = {OBS_EN_ROUTE, OBS_ORIGIN_ARRIVAL, OBS_ORIGIN_DEPARTURE}

TIER1_BASIS = "historical"
TIER2_BASIS = "observation_conditioned"


@dataclass
class Observation:
    """A train-specific reading that may justify leaving Tier 1."""

    station_code: str
    observed_at: pd.Timestamp
    delay_min: float
    kind: str

    def age_minutes(self, now: pd.Timestamp) -> float:
        return (pd.Timestamp(now)
                - pd.Timestamp(self.observed_at)).total_seconds() / 60

    def is_stale(self, now: pd.Timestamp,
                 max_age: int = MAX_OBSERVATION_AGE_MIN) -> bool:
        return self.age_minutes(now) > max_age

    def eligible(self) -> bool:
        return self.kind in ELIGIBLE_FOR_TIER2


def _explain(prev_p: float | None, new_p: float | None,
             obs: Observation, now: pd.Timestamp) -> str:
    """Say why the number moved. A silent change is never acceptable."""
    where = f"{obs.station_code}"
    when = pd.Timestamp(obs.observed_at).strftime("%H:%M")
    late = (f"{obs.delay_min:.0f} min late" if obs.delay_min > 0
            else f"{abs(obs.delay_min):.0f} min early" if obs.delay_min < 0
            else "on time")
    if prev_p is None or new_p is None:
        return f"now using a live reading: {late} at {where} ({when})"
    direction = "rose" if new_p > prev_p else "fell" if new_p < prev_p else "held"
    return (f"risk {direction} from {prev_p:.0%} to {new_p:.0%}: this train was "
            f"{late} at {where} at {when}, which its history alone could not "
            f"anticipate")


def assess_journey(
    *,
    dist: "object",                      # tier1.Distribution
    slack_min: float,
    store: RemainingStore | None = None,
    observation: Observation | None = None,
    now: pd.Timestamp | None = None,
    deadline: pd.Timestamp | None = None,
    train_number: str = "",
    dest_code: str = "",
    arrived: bool = False,
    warnings: list | None = None,
    previous: dict | None = None,
    max_age_min: int = MAX_OBSERVATION_AGE_MIN,
) -> dict:
    """One assessment for one train, choosing its tier from the INFORMATION.

    Tier 1 until a train-specific observation exists; Tier 2 once one does.
    The switch is driven by evidence, never by a clock or a horizon.

    `warnings` (fog, corridor congestion) are carried through untouched and
    never alter `p_miss` — they are context for the traveller, not validated
    numerical adjustments.
    """
    from . import tier1  # local import keeps the module import-cycle-free

    now = pd.Timestamp(now) if now is not None else None
    warnings = list(warnings or [])

    # ---- Tier 1: historical risk, always computed as the fallback floor ----
    t1 = tier1.deadline_risk(dist, slack_min)
    t1_verdict, t1_reason = tier1.verdict(t1["p_miss"], dist, t1["status"])
    result = {
        "tier": 1,
        "basis": TIER1_BASIS,
        "state": (AT_RISK if t1["status"] == "ok" else t1["status"].upper()),
        "p_miss": t1["p_miss"],
        "verdict": t1_verdict,
        "reason": t1_reason,
        "n_runs": dist.n_runs,
        "observation": None,
        "warnings": warnings,
        "change_reason": None,
    }

    # ---- decide whether an observation justifies Tier 2 -------------------
    if observation is None or store is None:
        result["change_reason"] = "no train-specific observation yet"
        return _guard_regression(result, previous)

    if not observation.eligible():
        result["change_reason"] = (
            f"observation kind {observation.kind!r} is not sufficient for a "
            "dynamic estimate; staying on historical risk")
        return _guard_regression(result, previous)

    obs_meta = {
        "station_code": observation.station_code,
        "observed_at": str(observation.observed_at),
        "delay_min": float(observation.delay_min),
        "kind": observation.kind,
        "age_min": (round(observation.age_minutes(now), 1)
                    if now is not None else None),
        "stale": (bool(observation.is_stale(now, max_age_min))
                  if now is not None else False),
        "max_age_min": max_age_min,
    }

    if now is not None and observation.is_stale(now, max_age_min):
        # Do NOT quietly fall back: say the reading went stale and keep the
        # historical floor, flagged.
        result["observation"] = obs_meta
        result["change_reason"] = (
            f"last reading from {observation.station_code} is "
            f"{obs_meta['age_min']:.0f} min old (limit "
            f"{max_age_min}); showing historical risk instead")
        result["warnings"] = warnings + ["live tracking is stale"]
        return _guard_regression(result, previous)

    # ---- the timetable itself already misses the deadline -----------------
    # No observation can rescue this, and a recovery-based message would be
    # actively misleading: the issue is the schedule, not the delay. Tier 1
    # already frames this correctly (the T1.4 fix), so defer to it and keep the
    # observation attached for transparency.
    if t1["status"] == "impossible":
        result["observation"] = obs_meta
        result["change_reason"] = (
            "this train is scheduled to arrive after your deadline even when "
            "it runs on time, so its current progress does not change the "
            "verdict")
        return _guard_regression(result, previous)

    # ---- Tier 2: observation-conditioned risk -----------------------------
    est = store.estimate(train_number, dest_code, observation.station_code,
                         float(observation.delay_min), observation.kind)
    r2 = reassess(est, slack_min, now=now, deadline=deadline, arrived=arrived)

    out = {
        "tier": 2,
        "basis": TIER2_BASIS,
        "state": r2["status"],
        "p_miss": r2["p_miss"],
        "verdict": _verdict_from_state(r2),
        "reason": r2.get("message") or _explain(t1["p_miss"], r2["p_miss"],
                                                observation, now or
                                                observation.observed_at),
        "n_runs": r2["n"],
        "support_level": r2["level"],
        "observation": obs_meta,
        "predicted_final_median": r2["predicted_final_median"],
        "predicted_final_low": r2["predicted_final_low"],
        "predicted_final_high": r2["predicted_final_high"],
        "historical_p_miss": t1["p_miss"],
        "warnings": warnings,
        "change_reason": _explain(t1["p_miss"], r2["p_miss"], observation,
                                  now or observation.observed_at),
    }
    return _guard_regression(out, previous)


def _verdict_from_state(r2: dict) -> str:
    from .tier1 import AVOID, RISKY, SAFE
    if r2["status"] in (DEADLINE_MISSED, EXTREMELY_UNLIKELY):
        return AVOID
    p = r2["p_miss"]
    return SAFE if p <= 0.10 else RISKY if p <= 0.35 else AVOID


def _guard_regression(new: dict, previous: dict | None) -> dict:
    """Never let a less-informed estimate silently replace a better one.

    If we already had an observation-conditioned estimate from a NEWER reading,
    a historical fallback must not overwrite it without saying so.
    """
    if not previous:
        return new
    prev_basis = previous.get("basis")
    if prev_basis == TIER2_BASIS and new["basis"] == TIER1_BASIS:
        prev_obs = (previous.get("observation") or {}).get("observed_at")
        new_obs = (new.get("observation") or {}).get("observed_at")
        if prev_obs and (new_obs is None or str(new_obs) <= str(prev_obs)):
            kept = dict(previous)
            kept["warnings"] = list(previous.get("warnings", [])) + [
                "no newer reading; showing the last live assessment"]
            kept["change_reason"] = (
                "kept the previous live assessment: the only newer information "
                "available was historical, which would have been a regression")
            kept["superseded_by_fallback"] = False
            return kept
    return new


# --------------------------------------------------------------------------
# A1 — loading the compact artefact `to_frame` exports
# --------------------------------------------------------------------------
#
# `RemainingStore.__init__` merges 6,000 runs against the cutoff table and
# quantiles every group; `to_frame` has always written the result out. This is
# the other half: reading it back so a Lambda serves lookups only.
#
# It does NOT reimplement the back-off chain. The frame rebuilds the same three
# lookup structures and `estimate` -- the frozen method -- runs over them
# unchanged, so train -> station+bucket -> global behaves identically by
# construction rather than by a second implementation agreeing.

GRID_COLUMNS = [f"q{int(p * 100):02d}" for p in GRID]


def from_frame(source, as_of=None) -> "RemainingStore":
    """Rebuild a `RemainingStore` from `to_frame`'s output (checkpoint A1)."""
    frame = source if isinstance(source, pd.DataFrame) else pd.read_parquet(source)
    missing = [c for c in GRID_COLUMNS if c not in frame.columns]
    if missing:
        raise ValueError(f"artefact is missing {len(missing)} grid columns, "
                         f"first {missing[0]} — exported by a different GRID?")

    store = RemainingStore.__new__(RemainingStore)
    store.as_of = as_of
    store._by_train = {}
    store._by_pooled = {}
    store._global = None
    store._n_source = 0

    for r in frame.itertuples():
        grid = np.array([getattr(r, c) for c in GRID_COLUMNS], dtype=float)
        n = int(r.n)
        if r.level == "train":
            store._by_train[(str(r.k1), str(r.k2), str(r.k3))] = (grid, n)
        elif r.level == "station+bucket":
            store._by_pooled[(str(r.k1), str(r.k2))] = (grid, n)
        elif r.level == "global":
            store._global = (grid, n)
            store._n_source = n
        else:
            raise ValueError(f"unknown back-off level {r.level!r}")

    if store._global is None:
        # Without it there is no final fallback, and an unknown train would
        # raise instead of backing off -- the artefact is unusable.
        raise ValueError("artefact has no global row: the back-off chain "
                         "would have no floor")
    return store


RemainingStore.from_precomputed = staticmethod(from_frame)

# Same spelling as Tier 1, so a caller loading both reads the same way.
from_precomputed = from_frame
