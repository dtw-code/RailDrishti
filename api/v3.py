"""Contract v3 — the nationwide routes, added beside the frozen v2 ones.

**Versioning, as recorded in UPGRADE.md §8.** The v2 routes (`/search`,
`/reassess`, `/replay`, `/health`) keep `contract_version: "2.0"`: their shape
is frozen and a v2 client must not have to change. These routes declare
`"3.0"`. One deployment serves both, and a client reads the version from the
response it actually received rather than from the deployment.

**What this module does not do.** It makes no outbound request. Every artefact
is read from disk, exactly as the v2 path does, and the public request path
stays network-free — the property A3 was built around. All fetching lives in the
local build scripts.

**What a request loads.** Never the whole index. `recent.load_for_pair` and
`recent.load_for_train` push the predicate into the Parquet reader, because
concatenating the collection files is 7–16 s against a 15 s function timeout to
answer a question about one train. Measured at U2.
"""

from __future__ import annotations

import datetime as dt
import os
from typing import Any

import pandas as pd
from fastapi import APIRouter, HTTPException, Query

from gatetime import config, perf, recent, reliability, routewx, stations
from gatetime import warnings as W
from gatetime import wxgrid

CONTRACT_VERSION = "3.0"

router = APIRouter()

# One process-wide cache of the artefacts a warm container can reuse. The
# national ones are small and shared; the per-request frames are not cached,
# because they are different for every pair and train.
_STATE: dict[str, Any] = {}


def state() -> dict:
    """Load the national artefacts once per container."""
    if not _STATE:
        _STATE["stations"] = stations.master()
        _STATE["grid"] = wxgrid.grid()
        _STATE["loaded_at"] = pd.Timestamp.now(tz=W.IST).isoformat()
        _STATE["days"] = [str(d) for d in recent.local_days()]
    return _STATE


def tier1_store():
    """The frozen Tier 1 artefact, shared with the v2 engine, or None."""
    from . import engine
    try:
        return engine.load()["t1"]
    except Exception:                                   # noqa: BLE001
        # Historical coverage is optional for these routes by design: a missing
        # history artefact must not block a recent-performance report.
        return None


def _envelope(**extra) -> dict:
    st = state()
    return {"contract_version": CONTRACT_VERSION,
            "index_days": st["days"],
            "index_newest_day": st["days"][-1] if st["days"] else None,
            "generated_at": pd.Timestamp.now(tz=W.IST).isoformat(),
            **extra}


def _station(code: str, field: str) -> str:
    """Validate against the nationwide master, not the corridor list."""
    c = str(code or "").strip().upper()
    if not c or not c.isalnum() or len(c) > 8:
        raise HTTPException(422, f"{field}: not a station code")
    if state()["stations"].name(c) is None:
        raise HTTPException(
            404, f"{field}: station {c} is not in the station master")
    return c


def _date(value: str, field: str) -> dt.date:
    try:
        return pd.Timestamp(value).date()
    except Exception:                                   # noqa: BLE001
        raise HTTPException(422, f"{field}: not a date") from None


def _deadline(value: str) -> pd.Timestamp:
    # The same mangled-offset guard the v2 routes carry: an unencoded "+" in a
    # query string arrives as a space and pandas silently parses the remainder,
    # moving the deadline hours earlier. Reused rather than re-implemented.
    from .main import _parse_dt
    return _parse_dt(value, "deadline")


# --------------------------------------------------------------------------
# /stations -- coverage, and the frontend's lookup (feature 5)
# --------------------------------------------------------------------------

@router.get("/stations")
def station_search(q: str = Query("", min_length=0, max_length=40),
                   limit: int = Query(20, ge=1, le=100)) -> dict:
    """Search the station master by code or name."""
    master = state()["stations"]
    hits = master.search(q, limit=limit) if q else []
    return _envelope(
        query=q, matches=hits, match_count=len(hits),
        stations_total=master.n,
        coverage_note=(
            "Every station in the recent index can be searched and reported "
            "on. Historical risk is only offered inside the corridor the "
            "Tier 1 engine was validated on."),
        validated_origins=sorted(config.ORIGIN_STATIONS),
        validated_destinations=sorted(config.DEST_STATIONS),
    )


# --------------------------------------------------------------------------
# /trains/{n}/performance -- feature 1
# --------------------------------------------------------------------------

@router.get("/trains/{train_number}/performance")
def train_performance(
    train_number: str,
    days: int = Query(config.PERF_DAYS_DEFAULT, ge=1,
                      le=config.PERF_DAYS_MAX),
) -> dict:
    """This train's recent journeys, decomposed stop by stop."""
    tn = str(train_number).strip().upper()
    if not tn.isalnum() or len(tn) > 8:
        raise HTTPException(422, "train_number: not a train number")

    st = state()
    mine = recent.load_for_train(tn)
    report = perf.reports_for_train(mine, tn, days=days,
                                    master=st["stations"], grid=st["grid"])
    return _envelope(
        **{"days_requested": days, **report},
        weather_note=(
            "Weather is matched to the hour the train ACTUALLY passed each "
            "station where that is recorded, and to the scheduled hour "
            "otherwise; each stop says which. It is shown as context. No "
            "weather value is used to compute any number in this response, "
            "and none of it is evidence that weather caused a delay."),
    )


# --------------------------------------------------------------------------
# /recommend -- features 2 and 4, reported independently
# --------------------------------------------------------------------------

@router.get("/recommend")
def recommend(
    origin: str = Query(..., alias="from"),
    dest: str = Query(..., alias="to"),
    journey_date: str = Query(..., alias="date"),
    deadline: str = Query(...),
    last_mile_min: int = Query(0, ge=0, le=600),
    trips: int = Query(reliability.TRIPS_DEFAULT, ge=1, le=10),
) -> dict:
    """Eligible direct trains, with recent and historical evidence side by side."""
    o = _station(origin, "from")
    d = _station(dest, "to")
    if o == d:
        raise HTTPException(422, "from and to are the same station")
    jd = _date(journey_date, "date")
    dl = _deadline(deadline)

    st = state()
    pair = recent.load_for_pair(o, d)
    out = reliability.assess(pair, o, d, jd, dl,
                             last_mile_min=last_mile_min, n=trips,
                             t1_store=tier1_store(), master=st["stations"])
    return _envelope(
        **{"deadline": dl.isoformat(), "journey_date": str(jd),
           "last_mile_min": last_mile_min, **out},
        thin_record_policy={
            "minimum_completed_trips_to_recommend": reliability.MIN_MET,
            "statuses": [reliability.STATUS_COMPLETE, reliability.STATUS_PARTIAL,
                         reliability.STATUS_THIN, reliability.STATUS_NONE],
            "note": (
                f"A train with fewer than {reliability.MIN_MET} completed "
                f"trips in the window is listed with its own counts and "
                f"marked not recommendable. Missing trips are never counted "
                f"as failures and the train is never hidden."),
        },
    )


# --------------------------------------------------------------------------
# /forecast -- feature 3, contextual only
# --------------------------------------------------------------------------

@router.get("/forecast")
def forecast(
    train_number: str = Query(..., alias="train"),
    journey_date: str = Query(..., alias="date"),
) -> dict:
    """Forecast along this train's route, at its expected passage times."""
    tn = str(train_number).strip().upper()
    if not tn.isalnum() or len(tn) > 8:
        raise HTTPException(422, "train: not a train number")
    jd = _date(journey_date, "date")

    st = state()
    mine = recent.load_for_train(tn)
    if mine.empty:
        raise HTTPException(
            404, f"train {tn} has no run in the recent index, so its route is "
                 f"not known here")
    newest = max(mine["start_date"])
    seq = mine[mine["start_date"] == newest].sort_values("seq")

    out = routewx.route_forecast(seq, jd, master=st["stations"],
                                 grid=st["grid"])
    grid = st["grid"]
    return _envelope(
        **{"train_number": tn,
           "train_name": str(seq.iloc[0]["train_name"]),
           "route_from_run": str(newest), **out},
        grid={"degrees": grid.deg, "cells": grid.n_cells,
              "covers_from": str(grid.first_hour),
              "covers_to": str(grid.last_hour),
              "note": (f"a {grid.deg}° cell is about "
                       f"{int(grid.deg * 111)} km across, so a reading is the "
                       f"cell's weather and not the platform's")},
    )


# --------------------------------------------------------------------------
# /coverage -- what these routes can and cannot answer
# --------------------------------------------------------------------------

@router.get("/coverage")
def coverage() -> dict:
    """Stated limits, so a client never has to infer them."""
    st = state()
    grid = st["grid"]
    return _envelope(
        recent_index={
            "days_retained": config.RECENT_DAYS,
            "days_present": st["days"],
            "source": "Hugging Face pjay-in/indian-railways-delays",
            "note": ("a journey counts as completed only once it has actually "
                     "arrived; a run still in progress is excluded"),
        },
        stations={"total": st["stations"].n,
                  "without_coordinates": st["stations"].n_unlocated,
                  "source": "datameet/railways, plus every code the rail data "
                            "uses"},
        weather_grid={"degrees": grid.deg, "cells": grid.n_cells,
                      "covers_from": str(grid.first_hour),
                      "covers_to": str(grid.last_hour)},
        historical_engine={
            "available": tier1_store() is not None,
            "validated_origins": sorted(config.ORIGIN_STATIONS),
            "validated_destinations": sorted(config.DEST_STATIONS),
            "note": ("outside these, no probability is offered and the recent "
                     "block is unaffected"),
        },
        live_running={
            "available": bool(os.environ.get("RAILRADAR_API_KEY")),
            "note": ("genuine live reassessment is a separate integration "
                     "requirement and is not served by these routes"),
        },
    )
