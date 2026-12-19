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

from gatetime import config, raildata, schedule, tier1, tier2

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

# `sched_departure` is the boarding station's own departure, and it is what a
# leg is anchored on. It was absent from the first artefact, which is why
# `candidates` fell back to a `start_date` day offset and mis-dated every train
# boarded mid-route (gatetime/schedule.py records the defect). An artefact
# without it is refused at load rather than served.
TIMETABLE_COLUMNS = ["train_number", "dest_code", "origin_code",
                     "sched_departure", "sched_arrival", "start_date"]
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
    # Fail at COLD START, not per request: an artefact predating the boarding
    # anchor would otherwise serve a wrong arrival for every mid-route train,
    # quietly. Deploy order therefore matters -- artefacts before code.
    if "sched_departure" not in timetable.columns:
        raise RuntimeError(
            "timetable.parquet predates the boarding-station anchor (it has no "
            "`sched_departure`). Rebuild and upload it before this code: "
            "py -3.11 scripts\\31_rebuild_timetable.py")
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
    # The artefact version this state was built from. U6 Finding B: without
    # this, a warm container could not tell that the dataset underneath it had
    # moved, and `_state` would serve a cold start's artefacts for the life of
    # the container.
    _state["artefact_version"] = artefacts.local_version(DATA_DIR)
    return _state


def artefact_version() -> str | None:
    """The artefact version the loaded engines were built from."""
    return _state.get("artefact_version")


def refresh_if_stale(force: bool = False) -> dict:
    """Poll for a new artefact version and REBUILD the engines if one activated.

    This is the whole of Finding B's fix on the serving side, and the ordering
    is the point: `check_and_refresh` validates a staged copy and swaps the
    directory, and only then is `_state` discarded. If the refresh fails, the
    previous artefacts are untouched and the engines are never reloaded, so a
    bad upstream day cannot take the API down -- it just leaves it serving
    yesterday.

    Returns the refresh report with `engines_reloaded` added.
    """
    report = artefacts.check_and_refresh(DATA_DIR, force=force)
    report["engines_reloaded"] = False
    if report.get("refreshed"):
        load(force=True)
        report["engines_reloaded"] = True
        report["artefact_version"] = artefact_version()
    return report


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
    # Anchored on the BOARDING station's scheduled departure, then plus the
    # leg's own duration. The previous version re-dated by the day offset
    # between `start_date` and the arrival, which is the train's own history and
    # not the passenger's journey: see gatetime/schedule.py for the defect and
    # the Rajdhani case that exposed it. Overnight and multi-day legs are
    # carried by the duration, so none of them is lost.
    latest = schedule.rebase_frame(latest, journey_date)
    return latest[TIMETABLE_COLUMNS].reset_index(drop=True)
