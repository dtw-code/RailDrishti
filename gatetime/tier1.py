"""Tier 1 — empirical advance planning (>=72 h before departure).

No model. Validation showed a per-train empirical exceedance rate beats a
trained classifier on Brier at every threshold (PLAN.md 9c), so this tier is
pure statistics over that train's own past runs at that destination.

Everything here is computed from runs strictly BEFORE the date being planned,
so it is honest about what was knowable.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date

import numpy as np
import pandas as pd

from . import config

# Quantiles kept for the displayed arrival range.
Q = [0.1, 0.25, 0.5, 0.75, 0.9]

# Below this many prior runs we refuse to give a number (T1.3).
MIN_RUNS = config.MIN_RUNS_FOR_VERDICT

# Laplace / Jeffreys smoothing for exceedance rates on small samples.
SMOOTH_A = 0.5
SMOOTH_B = 0.5


@dataclass
class Distribution:
    """A train's empirical arrival-delay distribution at one destination."""

    train_number: str
    train_name: str
    dest_code: str
    n_runs: int
    delays: np.ndarray = field(repr=False)
    quantiles: dict[float, float] = field(default_factory=dict)
    cancel_rate: float | None = None
    sufficient: bool = True

    @property
    def median(self) -> float | None:
        return self.quantiles.get(0.5)

    @property
    def p90(self) -> float | None:
        return self.quantiles.get(0.9)

    def exceedance(self, minutes: float) -> float:
        """Smoothed empirical P(arrival delay > `minutes`).

        Jeffreys smoothing keeps a train with 12 clean runs from claiming a 0%
        risk, which would be the single most misleading number this app could
        show a student.
        """
        if self.n_runs == 0:
            return float("nan")
            # caller must check `sufficient` first
        k = float((self.delays > minutes).sum())
        return (k + SMOOTH_A) / (self.n_runs + SMOOTH_A + SMOOTH_B)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("delays")
        d["median"] = self.median
        d["p90"] = self.p90
        return d


# --------------------------------------------------------------------------
# T1.1 — the distribution store
# --------------------------------------------------------------------------

class DistributionStore:
    """Per-(train, destination) empirical distributions, built once from history.

    `as_of` fixes the knowledge cutoff. A run counts as known only once it has
    ACTUALLY ARRIVED: filtering on start date would admit an overnight journey
    that departed before the boundary and was still running at it, whose
    outcome therefore did not exist yet. Same defect as the one T2.3 found in
    Tier 2; fixed here identically.
    """

    def __init__(self, runs: pd.DataFrame, as_of: date | None = None,
                 lookback_days: int | None = 540):
        df = runs.copy()
        df["start_date"] = pd.to_datetime(df["start_date"])
        df["completed_at"] = (
            pd.to_datetime(df["sched_arrival"])
            + pd.to_timedelta(df["target_delay_min"], unit="m")
        )
        self.excluded_in_flight = 0
        if as_of is not None:
            boundary = pd.Timestamp(as_of)
            cat = df["completed_at"]
            if boundary.tzinfo is None and cat.dt.tz is not None:
                boundary = boundary.tz_localize(cat.dt.tz)
            started_before = df["start_date"] < pd.Timestamp(as_of)
            # A run with no recorded arrival cannot be shown to have completed;
            # keep it only if it also started before the boundary, since its
            # delay is unknown and it contributes nothing to a distribution.
            finished_before = cat < boundary
            self.excluded_in_flight = int(
                (started_before & cat.notna() & ~finished_before).sum())
            df = df[finished_before | (started_before & cat.isna())]
        if lookback_days:
            cut = df["start_date"].max() - pd.Timedelta(days=lookback_days)
            df = df[df["start_date"] >= cut]
        self.as_of = as_of
        self._runs = df
        # Cancellations only exist in the daily-collection config (PLAN.md 1),
        # so a cancellation rate is only meaningful where that data reaches.
        self._cancel_src = df[df["source_config"] == "daily"]
        self._completed = df[df["target_delay_min"].notna()]

    def get(self, train_number: str, dest_code: str) -> Distribution:
        m = self._completed
        sel = m[(m["train_number"] == train_number)
                & (m["dest_code"] == dest_code)]
        delays = sel["target_delay_min"].to_numpy(dtype=float)
        n = len(delays)

        name = sel["train_name"].iloc[0] if n else train_number
        q = {k: float(np.quantile(delays, k)) for k in Q} if n else {}

        c = self._cancel_src
        csel = c[(c["train_number"] == train_number)
                 & (c["dest_code"] == dest_code)]
        cancel = (float((csel["status"] == "cancelled").mean())
                  if len(csel) >= 5 else None)

        return Distribution(
            train_number=train_number, train_name=str(name),
            dest_code=dest_code, n_runs=n, delays=delays, quantiles=q,
            cancel_rate=cancel, sufficient=n >= MIN_RUNS,
        )

    def available(self) -> pd.DataFrame:
        """Which (train, destination) pairs have enough history to score."""
        g = (self._completed.groupby(["train_number", "dest_code"])
             .agg(n_runs=("target_delay_min", "size"),
                  train_name=("train_name", "first"))
             .reset_index())
        g["sufficient"] = g["n_runs"] >= MIN_RUNS
        return g.sort_values("n_runs", ascending=False)


# --------------------------------------------------------------------------
# T1.2 — deadline exceedance for an arbitrary user deadline
# --------------------------------------------------------------------------

def minutes_of_slack(scheduled_arrival: pd.Timestamp,
                     deadline: pd.Timestamp,
                     last_mile_min: int = 0) -> float:
    """How much delay the trip can absorb and still make the deadline.

    Negative slack means the train cannot make it even perfectly on time.
    """
    return (deadline - pd.Timestamp(scheduled_arrival)).total_seconds() / 60 \
        - last_mile_min


def deadline_risk(dist: Distribution, slack_min: float) -> dict:
    """P(missing the deadline), from the empirical CDF.

    Monotone by construction: tightening the deadline cannot lower the risk.
    """
    if not dist.sufficient:
        return {"status": "insufficient_data", "n_runs": dist.n_runs,
                "p_miss": None,
                "message": f"only {dist.n_runs} past runs at this station"}
    if slack_min < 0:
        return {"status": "impossible", "n_runs": dist.n_runs, "p_miss": 1.0,
                "message": "scheduled arrival is already after the deadline"}
    return {"status": "ok", "n_runs": dist.n_runs,
            "p_miss": round(dist.exceedance(slack_min), 4),
            "slack_min": round(slack_min, 1)}


# --------------------------------------------------------------------------
# T1.4 — verdict and comparison across the trains in one search
# --------------------------------------------------------------------------

SAFE, RISKY, AVOID = "Safe", "Risky", "Don't take"


def verdict(p_miss: float | None, dist: Distribution,
            status: str = "ok") -> tuple[str, str]:
    """Verdict plus the single reason that drove it."""
    if p_miss is None:
        return ("Not enough data",
                f"only {dist.n_runs} past runs at {dist.dest_code}")
    if status == "impossible":
        # Nothing to do with reliability: the timetable alone misses the
        # deadline, so quoting past performance here would be misleading.
        return (AVOID, "scheduled to arrive after your deadline even if on time")

    if p_miss <= 0.10:
        v = SAFE
    elif p_miss <= 0.35:
        v = RISKY
    else:
        v = AVOID

    med, p90 = dist.median, dist.p90
    if p_miss > 0.35 and p90 is not None and p90 > 180:
        why = f"on a bad night it has arrived over {int(p90)} min late"
    elif med is not None and med > 45:
        why = f"usually about {int(med)} min late"
    elif dist.cancel_rate and dist.cancel_rate > 0.05:
        why = f"cancelled on {dist.cancel_rate:.0%} of recent runs"
    elif p_miss <= 0.10 and med is not None:
        why = f"typically {int(med)} min late, well inside your buffer"
    else:
        why = f"missed this buffer on about {p_miss:.0%} of past runs"
    return v, why


def assess(store: DistributionStore, candidates: pd.DataFrame,
           deadline: pd.Timestamp, last_mile_min: int = 0) -> pd.DataFrame:
    """Score every candidate train for one search.

    `candidates` needs train_number, dest_code and sched_arrival.
    """
    out = []
    for row in candidates.itertuples():
        dist = store.get(row.train_number, row.dest_code)
        slack = minutes_of_slack(row.sched_arrival, deadline, last_mile_min)
        risk = deadline_risk(dist, slack)
        v, why = verdict(risk["p_miss"], dist, risk["status"])
        out.append({
            "train_number": row.train_number,
            "train_name": dist.train_name,
            "dest_code": row.dest_code,
            "sched_arrival": row.sched_arrival,
            "slack_min": round(slack, 1),
            "p_miss": risk["p_miss"],
            "status": risk["status"],
            "n_runs": dist.n_runs,
            "median_delay": dist.median,
            "p90_delay": dist.p90,
            "range_low": dist.quantiles.get(0.1),
            "range_high": dist.quantiles.get(0.9),
            "cancel_rate": dist.cancel_rate,
            "verdict": v,
            "reason": why,
        })
    df = pd.DataFrame(out)
    if df.empty:
        return df
    # Rank: scoreable trains by risk, then by how much buffer they leave.
    df["_sort"] = df["p_miss"].fillna(9.0)
    return (df.sort_values(["_sort", "slack_min"], ascending=[True, False])
            .drop(columns="_sort").reset_index(drop=True))


# --------------------------------------------------------------------------
# A1 — compact export, and the precomputed loading path AWS forces
# --------------------------------------------------------------------------
#
# `DistributionStore` builds from a 350k-row stops frame. That is fine on a
# laptop and far too slow and too large for a Lambda cold start, so A1 exports
# a compact artefact and A2 loads it instead (PLAN.md, A1 dependency 1).
#
# The export carries the per-run arrival delays themselves, not a quantile
# grid. That is deliberate: `Distribution.exceedance` counts runs above an
# ARBITRARY user deadline, so a grid would force interpolation and the
# reproduced p_miss would differ from the engine's. 59 (train, destination)
# pairs hold 4,244 delays between them -- about 60 KB -- so keeping them whole
# costs nothing and makes the reproduction exact rather than approximate.
#
# No scoring code is duplicated here: the precomputed store hands back the same
# `Distribution` objects, so exceedance, quantiles and smoothing are the frozen
# originals.

PRECOMPUTED_SCHEMA = 1


def to_precomputed(store: "DistributionStore") -> pd.DataFrame:
    """One row per (train, destination), with its delays and derived fields."""
    rows = []
    for pair in store.available().itertuples():
        d = store.get(pair.train_number, pair.dest_code)
        rows.append({
            "schema": PRECOMPUTED_SCHEMA,
            "train_number": d.train_number,
            "train_name": d.train_name,
            "dest_code": d.dest_code,
            "n_runs": d.n_runs,
            "delays": np.asarray(d.delays, dtype=float),
            "cancel_rate": d.cancel_rate,
            "sufficient": d.sufficient,
            **{f"q{int(k * 100):02d}": d.quantiles.get(k) for k in Q},
            "as_of": str(store.as_of) if store.as_of is not None else None,
        })
    return pd.DataFrame(rows)


class PrecomputedDistributionStore:
    """`DistributionStore`'s read-only twin, served from the A1 artefact.

    Same `get` / `available` surface, same `Distribution` objects, no history
    frame and no pandas work beyond a dict lookup at request time.
    """

    def __init__(self, frame: pd.DataFrame):
        if "schema" in frame.columns and len(frame):
            found = int(frame["schema"].iloc[0])
            if found != PRECOMPUTED_SCHEMA:
                raise ValueError(
                    f"artefact schema {found}, this code reads "
                    f"{PRECOMPUTED_SCHEMA}")
        self.as_of = (frame["as_of"].iloc[0]
                      if "as_of" in frame.columns and len(frame) else None)
        self.n_pairs = len(frame)
        self._table: dict[tuple[str, str], Distribution] = {}
        for r in frame.itertuples():
            delays = np.asarray(r.delays, dtype=float)
            cancel = getattr(r, "cancel_rate", None)
            self._table[(str(r.train_number), str(r.dest_code))] = Distribution(
                train_number=str(r.train_number),
                train_name=str(r.train_name),
                dest_code=str(r.dest_code),
                n_runs=int(r.n_runs),
                delays=delays,
                quantiles={k: float(getattr(r, f"q{int(k * 100):02d}"))
                           for k in Q},
                cancel_rate=None if cancel is None or pd.isna(cancel)
                else float(cancel),
                sufficient=bool(r.sufficient),
            )

    def get(self, train_number: str, dest_code: str) -> Distribution:
        hit = self._table.get((str(train_number), str(dest_code)))
        if hit is not None:
            return hit
        # Unknown pair: the live store returns an empty distribution rather
        # than raising, and `deadline_risk` turns that into insufficient_data.
        return Distribution(
            train_number=str(train_number), train_name=str(train_number),
            dest_code=str(dest_code), n_runs=0, delays=np.empty(0),
            quantiles={}, cancel_rate=None, sufficient=False,
        )

    def available(self) -> pd.DataFrame:
        g = pd.DataFrame([
            {"train_number": d.train_number, "dest_code": d.dest_code,
             "n_runs": d.n_runs, "train_name": d.train_name,
             "sufficient": d.sufficient}
            for d in self._table.values()
        ])
        if g.empty:
            return g
        return g.sort_values("n_runs", ascending=False).reset_index(drop=True)


def from_precomputed(source) -> PrecomputedDistributionStore:
    """Load the A1 artefact: a path, a file-like object, or a frame."""
    frame = source if isinstance(source, pd.DataFrame) else pd.read_parquet(source)
    return PrecomputedDistributionStore(frame)


# The plan names this as a method on the store; keep both spellings so callers
# can say either, and neither duplicates the other.
DistributionStore.from_precomputed = staticmethod(from_precomputed)
DistributionStore.to_precomputed = to_precomputed
