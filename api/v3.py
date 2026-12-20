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

from gatetime import (config, connect, perf, recent, reliability, routewx,
                      schedule, stations)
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
        raise HTTPException(
            422, f"The {field} station does not look like a station code. "
                 f"Use the short code, like HWH, or type the name.")
    if state()["stations"].name(c) is None:
        raise HTTPException(
            404, f"We do not know a station with the code {c}. Check the "
                 f"spelling, or try a nearby bigger station.")
    return c


def _date(value: str, field: str) -> dt.date:
    try:
        return pd.Timestamp(value).date()
    except Exception:                                   # noqa: BLE001
        raise HTTPException(
            422, f"We could not read the {field}. Use a date like "
                 f"2026-12-22.") from None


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
            "Every station we hold recent arrivals for can be searched and "
            "reported on. The chance of missing a deadline is only offered "
            "between stations where we have checked that it is accurate."),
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
        raise HTTPException(
            422, "That does not look like a train number. Use the number "
                 "printed on the ticket, like 12419.")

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
                f"A train that has made fewer than "
                f"{reliability.MIN_MET} trips we could check is still listed, "
                f"with its own counts, but is not recommended. A trip we "
                f"could not check is never counted against the train, and no "
                f"train is hidden."),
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
        raise HTTPException(
            422, "That does not look like a train number. Use the number "
                 "printed on the ticket, like 12419.")
    jd = _date(journey_date, "date")

    st = state()
    mine = recent.load_for_train(tn)
    if mine.empty:
        raise HTTPException(
            404, f"We have no recent trips for train {tn}, so we do not "
                 f"know the stations it calls at.")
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
# /legs -- candidate trains for one leg of a connecting journey
# --------------------------------------------------------------------------

@router.get("/legs")
def legs(origin: str = Query(..., alias="from"),
         dest: str = Query(..., alias="to"),
         journey_date: str = Query(..., alias="date")) -> dict:
    """Trains that have actually run this leg recently, so a leg builder can
    offer them.

    `recent.pair_timetable` + `schedule.rebase_frame` and nothing else: no
    scoring, no recommendation, no probability. It answers "which trains run
    this leg", which `/recommend` already answers as a side effect of scoring
    them — this route is that lookup without the cost of the scoring.
    """
    o = _station(origin, "from")
    d = _station(dest, "to")
    if o == d:
        raise HTTPException(422, "from and to are the same station")
    jd = _date(journey_date, "date")

    st = state()
    pair = recent.load_for_pair(o, d)
    table = recent.pair_timetable(pair, o, d)
    out = []
    if len(table):
        placed = schedule.rebase_frame(table, jd)
        runs = recent.eligible_trains(pair, o, d)
        completed = (runs[runs["status"].astype(str)
                          == recent.STATUS_COMPLETED]
                     .groupby("train_number").size().to_dict())
        for row in placed.itertuples():
            out.append({
                "train_number": str(row.train_number),
                "train_name": (None if pd.isna(row.train_name)
                               else str(row.train_name)),
                "category": (None if pd.isna(row.category)
                             else str(row.category)),
                "sched_departure": (None if pd.isna(row.sched_departure)
                                    else pd.Timestamp(row.sched_departure).isoformat()),
                "sched_arrival": (None if pd.isna(row.sched_arrival)
                                  else pd.Timestamp(row.sched_arrival).isoformat()),
                "duration_min": (
                    None if pd.isna(row.sched_departure) or pd.isna(row.sched_arrival)
                    else round((pd.Timestamp(row.sched_arrival)
                                - pd.Timestamp(row.sched_departure))
                               .total_seconds() / 60, 1)),
                "completed_runs_in_window": int(
                    completed.get(row.train_number, 0)),
                "anchor_note": row.rebase_note,
            })
        out.sort(key=lambda t: t["sched_departure"] or t["sched_arrival"] or "")

    return _envelope(
        **{"from": o, "from_name": st["stations"].name(o),
           "to": d, "to_name": st["stations"].name(d),
           "journey_date": str(jd), "trains": out, "trains_found": len(out)},
        basis_note=(
            "these are trains that actually called at both stations, in "
            "this order, on a day we have records for -- which is a stronger "
            "claim than reading a timetable. A service that did not run on "
            "any of those days will not appear."),
    )


# --------------------------------------------------------------------------
# /feasibility -- feature 6, connecting journeys
# --------------------------------------------------------------------------

@router.get("/feasibility")
def feasibility(
    journey_date: str = Query(..., alias="date"),
    leg: list[str] = Query(..., alias="leg"),
    buffer_min: list[int] = Query(..., alias="buffer"),
    journeys: int = Query(connect.JOURNEYS_DEFAULT, ge=1,
                          le=connect.JOURNEYS_MAX),
) -> dict:
    """Whether a 2-4 leg connecting journey would have held together.

    `leg` is repeated, `FROM-TO-TRAIN`; `buffer` is repeated, one per
    interchange (or one for all of them). Only the FIRST leg takes a date —
    every later leg's date is derived from the itinerary's own scheduled
    connections, because independent per-leg dates let a traveller describe a
    journey that cannot exist.
    """
    jd = _date(journey_date, "date")
    parsed = []
    for i, spec in enumerate(leg, start=1):
        parts = [p for p in str(spec).strip().upper().split("-") if p]
        if len(parts) != 3:
            raise HTTPException(
                422, f"Each leg should read from-to-train, for example "
                     f"LKO-CNB-12419. We could not read leg {i} ({spec!r}).")
        frm, to, train = parts
        if not train.isalnum() or len(train) > 8:
            raise HTTPException(
                422, f"On leg {i}, {train!r} does not look like a train "
                     f"number.")
        parsed.append({"from": _station(frm, f"leg {i} from"),
                       "to": _station(to, f"leg {i} to"),
                       "train_number": train})

    try:
        validated = connect.validate_legs(parsed)
        buffers = connect.validate_buffers(buffer_min, len(validated))
    except connect.ItineraryError as e:
        raise HTTPException(422, str(e)) from None

    st = state()
    codes = [validated[0]["from"]] + [leg_["to"] for leg_ in validated]
    # One read per collection file with BOTH predicates pushed down, rather
    # than one pair load per leg. Measured at U5.11.
    stops = recent.load_for_trains_at(
        [leg_["train_number"] for leg_ in validated], codes)

    try:
        out = connect.feasibility(stops, validated, jd, buffers,
                                  n=journeys, master=st["stations"])
    except connect.ItineraryError as e:
        raise HTTPException(422, str(e)) from None

    # Weather along the WHOLE journey, per leg, as context. Attached here and
    # not inside the engine, so that no number in `out` can have seen it --
    # CLAUDE.md's rule, and asserted at this boundary in U5.6.
    wx_legs = []
    for leg_row in out["itinerary"]["legs"]:
        # The train's WHOLE route, not just the itinerary's own stations. The
        # frame above is narrowed to the interchange codes, which is right for
        # the connection arithmetic and wrong for "adverse weather along the
        # entire journey": a 27-stop leg would otherwise be checked at two
        # points. One narrow per-train read per leg, measured at U5.11.
        mine = recent.load_for_train(leg_row["train_number"])
        entry = {"seq": leg_row["seq"], "train_number": leg_row["train_number"],
                 "from": leg_row["from"], "to": leg_row["to"],
                 "warnings": [], "stops_with_forecast": 0, "stops_total": 0}
        if not mine.empty and leg_row["leg_date"]:
            newest = max(mine["start_date"])
            seq = mine[mine["start_date"] == newest].sort_values("seq")
            fc = routewx.route_forecast(
                seq, pd.Timestamp(leg_row["leg_date"]).date(),
                master=st["stations"], grid=st["grid"])
            entry["warnings"] = fc["warnings"]
            entry["stops_with_forecast"] = fc["stops_with_forecast"]
            entry["stops_total"] = fc["stops_total"]
            entry["leg_date"] = leg_row["leg_date"]
        else:
            entry["note"] = ("we have no recent run of this leg, so there "
                             "is no route to match the forecast to")
        wx_legs.append(entry)

    return _envelope(
        **out,
        weather={
            "legs": wx_legs,
            "warning_count": sum(len(l["warnings"]) for l in wx_legs),
            "effect_note": (
                "Adverse weather along the journey is shown as context for "
                "every leg. No connection outcome, transfer minute or "
                "feasibility count in this response is derived from it, and "
                "none of it is evidence that weather caused a delay."),
        },
    )


# --------------------------------------------------------------------------
# /coverage -- what these routes can and cannot answer
# --------------------------------------------------------------------------

@router.get("/coverage")
def coverage() -> dict:
    """Stated limits, so a client never has to infer them."""
    # Imported here, not at module scope, for the same reason `tier1_store`
    # does it: these routes must not make /health pay for the engine layer.
    from . import artefacts, engine
    st = state()
    grid = st["grid"]
    return _envelope(
        # U6: the artefact version this container is serving. Additive to
        # contract 3.0. It is here because a refresh that reaches a warm
        # container has to be OBSERVABLE from outside to be verifiable --
        # otherwise "the refresh is live" is a claim and not a measurement.
        artefacts={
            # What this container HOLDS on disk.
            "version": artefacts.local_version(),
            # What the frozen v2 engines were BUILT FROM. Reported separately
            # because the two can legitimately differ for one request: the
            # directory is swapped first and the engines reload after. A
            # lasting difference would mean a refresh activated and the reload
            # did not, which is worth being able to see from outside.
            "engine_version": engine.artefact_version(),
            "manifest_count": (lambda m: m["artefact_count"] if m else None)(
                artefacts.read_manifest()),
            "version_check_seconds": artefacts.VERSION_CHECK_SECONDS,
            "note": ("the version is derived from artefact content, so an "
                     "unchanged rebuild does not change it"),
        },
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
