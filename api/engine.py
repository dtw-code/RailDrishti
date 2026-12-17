"""Engine loading, kept apart from the HTTP layer.

Both engines are FROZEN as of T2.4. This module only loads and serves them; it
contains no modelling decisions. The split exists so a Lambda cold start can
load artefacts without importing FastAPI, and so the API tests can assert that
responses reproduce engine output exactly.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from gatetime import config, raildata, tier1, tier2

DATA_DIR = Path(os.environ.get("GATETIME_DATA", "data"))
AS_OF = pd.Timestamp(os.environ.get("GATETIME_AS_OF", "2026-12-01"))
CONTRACT_VERSION = "2.0"

_state: dict[str, Any] = {}


def load(force: bool = False) -> dict:
    """Build both engines once. Idempotent; safe across Lambda invocations."""
    if _state and not force:
        return _state
    stops = raildata.load_stops()
    runs = raildata.clean(raildata.corridor_runs(stops))
    cuts = tier2.route_cutoffs(stops, runs)
    _state.update({
        "stops": stops,
        "runs": runs,
        "cuts": cuts,
        "t1": tier1.DistributionStore(runs, as_of=AS_OF.date()),
        "t2": tier2.RemainingStore(runs, cuts, as_of=AS_OF),
        "data_version": str(pd.to_datetime(runs["start_date"]).max().date()),
        "as_of": str(AS_OF.date()),
    })
    return _state


def ready() -> bool:
    return bool(_state)


def artefact_path() -> Path:
    return DATA_DIR / "remaining_distributions.parquet"


def candidates(origin: str, dest: str, journey_date: date) -> pd.DataFrame:
    """Trains that could serve this journey, from the timetable we hold.

    Uses the most recent scheduled pattern per train rather than a live query,
    so this stays a lookup -- no pandas modelling at request time (contract
    requirement 2).
    """
    st = load()
    runs = st["runs"]
    sel = runs[(runs["origin_code"] == origin) & (runs["dest_code"] == dest)]
    if sel.empty:
        return sel
    latest = (sel.sort_values("start_date")
                 .groupby("train_number", as_index=False).last())
    # Re-date the scheduled arrival onto the requested journey date.
    # start_date is tz-naive and sched_arrival is tz-aware, so the day offset
    # is computed on tz-naive values and the timezone is reapplied after.
    sa = pd.to_datetime(latest["sched_arrival"])
    tz = sa.dt.tz
    sa_naive = sa.dt.tz_localize(None) if tz is not None else sa
    sd = pd.to_datetime(latest["start_date"])
    sd_naive = sd.dt.tz_localize(None) if sd.dt.tz is not None else sd
    offset = (sa_naive.dt.normalize() - sd_naive.dt.normalize()).dt.days
    time_of_day = sa_naive - sa_naive.dt.normalize()
    rebased = (pd.Timestamp(journey_date)
               + pd.to_timedelta(offset, unit="D") + time_of_day)
    latest["sched_arrival"] = (rebased.dt.tz_localize(tz) if tz is not None
                               else rebased)
    return latest[["train_number", "dest_code", "origin_code",
                   "sched_arrival", "start_date"]]
