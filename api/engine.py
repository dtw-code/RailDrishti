"""Engine loading, kept apart from the HTTP layer.

Both engines are FROZEN as of T2.4. This module only loads and serves them; it
contains no modelling decisions. The split exists so a Lambda cold start can
load artefacts without importing FastAPI, and so the API tests can assert that
responses reproduce engine output exactly.

Two load paths, one set of answers (checkpoint A2):

  precomputed  the five compact artefacts in `api.artefacts.SERVING`. What
               Lambda uses. No 350k-row history, no quantiling at cold start.
  history      rebuild everything from `corridor_stops.parquet`. What the
               checkpoints use, and the only way to BUILD the artefacts.

The precomputed path is not a second implementation of anything: it hands the
frozen stores their own exported state back. A2 asserts the two paths return
identical envelopes, and A1 asserted the stores themselves agree exactly.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from gatetime import config, raildata, tier1, tier2

from . import artefacts

DATA_DIR = Path(os.environ.get("GATETIME_DATA", config.DATA))
AS_OF = pd.Timestamp(os.environ.get("GATETIME_AS_OF", "2026-12-01"))
CONTRACT_VERSION = "2.0"

# Set GATETIME_LOAD=history to force the rebuild path even when artefacts exist.
FORCED_MODE = os.environ.get("GATETIME_LOAD", "").strip().lower() or None

_state: dict[str, Any] = {}


# --------------------------------------------------------------------------
# The two lookup tables the artefacts had to add
# --------------------------------------------------------------------------
#
# A1 exported the distributions. It did not export the TIMETABLE, and without
# one `candidates()` still needed the full history -- which would have undone
# the cold start. Neither of these is a distribution: they are lookup tables,
# and they are built here, once, by the same code in both load paths.

TIMETABLE_COLUMNS = ["train_number", "dest_code", "origin_code",
                     "sched_arrival", "start_date"]
REPLAY_COLUMNS = ["start_date", "origin_code", "dest_code", "train_number",
                  "target_delay_min"]


def build_timetable(runs: pd.DataFrame) -> pd.DataFrame:
    """The most recent scheduled pattern per (train, origin, destination).

    Deliberately the same `sort_values().groupby().last()` the request path used
    before the artefact existed, so the exported table is what that expression
    produced rather than something merely similar.
    """
    out = []
    for (origin, dest), sel in runs.groupby(["origin_code", "dest_code"],
                                            observed=True):
        latest = (sel.sort_values("start_date")
                     .groupby("train_number", as_index=False).last())
        latest["origin_code"] = origin
        latest["dest_code"] = dest
        out.append(latest[TIMETABLE_COLUMNS])
    if not out:
        return pd.DataFrame(columns=TIMETABLE_COLUMNS)
    return pd.concat(out, ignore_index=True)


def build_replay(runs: pd.DataFrame) -> pd.DataFrame:
    """Recorded outcomes per run — what `/replay` reads back."""
    return runs[REPLAY_COLUMNS].copy()


# --------------------------------------------------------------------------
# loading
# --------------------------------------------------------------------------

def _load_precomputed() -> dict:
    d = DATA_DIR
    t1 = tier1.from_precomputed(d / "distributions.parquet")
    t2 = tier2.from_precomputed(d / "remaining_distributions.parquet",
                                as_of=AS_OF)
    timetable = pd.read_parquet(d / "timetable.parquet")
    replay = pd.read_parquet(d / "replay.parquet")
    return {
        "mode": "precomputed",
        "t1": t1, "t2": t2,
        "timetable": timetable,
        "replay": replay,
        "data_version": str(pd.to_datetime(replay["start_date"]).max().date()),
        "as_of": str(AS_OF.date()),
    }


def _load_history() -> dict:
    stops = raildata.load_stops()
    runs = raildata.clean(raildata.corridor_runs(stops))
    cuts = tier2.route_cutoffs(stops, runs)
    return {
        "mode": "history",
        "stops": stops,
        "runs": runs,
        "cuts": cuts,
        "t1": tier1.DistributionStore(runs, as_of=AS_OF.date()),
        "t2": tier2.RemainingStore(runs, cuts, as_of=AS_OF),
        "timetable": build_timetable(runs),
        "replay": build_replay(runs),
        "data_version": str(pd.to_datetime(runs["start_date"]).max().date()),
        "as_of": str(AS_OF.date()),
    }


def load(force: bool = False) -> dict:
    """Build both engines once. Idempotent; safe across Lambda invocations."""
    if _state and not force:
        return _state
    mode = FORCED_MODE
    if mode is None:
        artefacts.ensure_local(DATA_DIR)
        mode = "history" if artefacts.missing(DATA_DIR) else "precomputed"
    _state.clear()
    _state.update(_load_precomputed() if mode == "precomputed"
                  else _load_history())
    return _state


def ready() -> bool:
    return bool(_state)


def mode() -> str | None:
    return _state.get("mode")


def artefact_path() -> Path:
    return DATA_DIR / "remaining_distributions.parquet"


def candidates(origin: str, dest: str, journey_date: date) -> pd.DataFrame:
    """Trains that could serve this journey, from the timetable we hold.

    A lookup against the precomputed timetable -- no modelling at request time
    (contract requirement 2).
    """
    st = load()
    tt = st["timetable"]
    latest = tt[(tt["origin_code"] == origin)
                & (tt["dest_code"] == dest)].copy()
    if latest.empty:
        return latest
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
    return latest[TIMETABLE_COLUMNS].reset_index(drop=True)
