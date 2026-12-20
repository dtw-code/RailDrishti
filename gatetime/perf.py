"""Feature 1 — the retrospective per-station performance report.

Where did a train's delay actually come from, and what was the weather when it
passed? This module answers the first half arithmetically and the second half
as *context only*.

**The decomposition.** A run's end-to-end delay is the sum of two kinds of
change, each between a pair of reported values:

    running change into stop i   = arrival_delay[i]   - departure_delay[i-1]
    halt change at stop i        = departure_delay[i] - arrival_delay[i]

Summing them from the origin's departure delay reproduces the destination's
arrival delay exactly, so "delay accumulated" and "time recovered" are the
positive and negative parts of one identity rather than two separate estimates:

    final_arrival_delay - origin_departure_delay = accumulated - recovered

`identity_holds` reports whether that held for a given run. It does NOT hold
when the chain is broken, and the chain breaks often: ~38% of stop rows carry no
actual time at all (U1). A broken link is reported as a gap and is counted in
neither sum. Bridging it would be inventing a number, and the sum would then
silently stop meaning anything.

**The weather is context and nothing else.** It is matched to the hour the train
ACTUALLY passed where that is recorded, and to the scheduled hour otherwise,
and every stop says which of the two it used. No weather value is read by any
arithmetic in this module — that is CLAUDE.md's rule, and the U2 checkpoint
proves it by refetching the whole report against a grid mutated to dense fog
everywhere and asserting every number is unchanged.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pandas as pd

from . import recent, wxgrid

# Reported-ness is per value, not per stop: a station can report an arrival and
# not a departure, and the terminus never has a departure at all.
BASIS_ACTUAL = "actual"
BASIS_SCHEDULED = "scheduled"
BASIS_NONE = "none"

SEG_RUNNING = "running"
SEG_HALT = "halt"

# A halt that cannot exist rather than one that was not reported.
STATUS_ORIGIN = "origin_has_no_arrival"
STATUS_TERMINUS = "terminus_has_no_departure"
STRUCTURAL = (STATUS_ORIGIN, STATUS_TERMINUS)


def _minutes(value) -> float | None:
    if value is None or pd.isna(value):
        return None
    return round(float(value), 1)


def _iso(value) -> str | None:
    if value is None or pd.isna(value):
        return None
    return pd.Timestamp(value).isoformat()


# --------------------------------------------------------------------------
# weather matching — context, never arithmetic
# --------------------------------------------------------------------------

def _weather_for(stop, coord, grid: "wxgrid.Grid | None") -> dict:
    """The reading for the hour this train passed this station, with its basis.

    Returns the basis even when there is no reading, so a caller can tell "we
    did not look" from "we looked and the grid does not reach".
    """
    out: dict[str, Any] = {"weather": None, "weather_basis": BASIS_NONE,
                           "weather_note": None}
    if coord is None:
        out["weather_note"] = "no coordinate known for this station"
        return out
    if grid is None:
        out["weather_note"] = "no weather information loaded here"
        return out

    actual = stop.actual_arrival if pd.notna(stop.actual_arrival) else (
        stop.actual_departure if pd.notna(stop.actual_departure) else None)
    sched = stop.scheduled_arrival if pd.notna(stop.scheduled_arrival) else (
        stop.scheduled_departure if pd.notna(stop.scheduled_departure) else None)
    when, basis = ((actual, BASIS_ACTUAL) if actual is not None
                   else (sched, BASIS_SCHEDULED))
    if when is None:
        out["weather_note"] = "no passage time recorded or scheduled"
        return out

    row = grid.at(coord[0], coord[1], when)
    out["weather_basis"] = basis
    out["weather_at"] = _iso(when)
    out["weather_cell"] = wxgrid.cell_id(coord[0], coord[1], grid.deg)
    out["weather_offset_km"] = wxgrid.offset_km(coord[0], coord[1], grid.deg)
    if row is None:
        out["weather_note"] = (
            "outside the weather artefact's hours"
            if not grid.covers(when) else "no reading for this cell-hour")
        return out
    out["weather"] = {
        "visibility_m": _minutes(row.get("visibility")),
        "temperature_c": _minutes(row.get("temperature_2m")),
        "dew_point_c": _minutes(row.get("dew_point_2m")),
        "relative_humidity_pct": _minutes(row.get("relative_humidity_2m")),
        "cloud_cover_low_pct": _minutes(row.get("cloud_cover_low")),
        "weather_code": (None if row.get("weather_code") is None
                         or pd.isna(row.get("weather_code"))
                         else int(row["weather_code"])),
        "precipitation_mm": _minutes(row.get("precipitation")),
        "wind_speed_kmh": _minutes(row.get("wind_speed_10m")),
        "dense_fog": bool(row.get("dense_fog")) if "dense_fog" in row else None,
        "moderate_fog": (bool(row.get("moderate_fog"))
                         if "moderate_fog" in row else None),
        "source": "Open-Meteo forecast model, not a measurement",
    }
    return out


# --------------------------------------------------------------------------
# the report
# --------------------------------------------------------------------------

def stop_rows(seq: pd.DataFrame, master=None,
              grid: "wxgrid.Grid | None" = None) -> list[dict]:
    """One record per stop, in sequence, with its own reporting state."""
    out = []
    for s in seq.itertuples():
        coord = master.coord(s.station_code) if master is not None else None
        rec = {
            "seq": int(s.seq),
            "station_code": str(s.station_code),
            "station_name": (master.name(s.station_code)
                             if master is not None else None),
            "scheduled_arrival": _iso(s.scheduled_arrival),
            "actual_arrival": _iso(s.actual_arrival),
            "arrival_delay_min": _minutes(s.arrival_delay_min),
            "arrival_reported": (None if s.arrival_reported is None
                                 else bool(s.arrival_reported)),
            "scheduled_departure": _iso(s.scheduled_departure),
            "actual_departure": _iso(s.actual_departure),
            "departure_delay_min": _minutes(s.departure_delay_min),
            "departure_reported": (None if s.departure_reported is None
                                   else bool(s.departure_reported)),
        }
        rec.update(_weather_for(s, coord, grid))
        out.append(rec)
    return out


def segments(stops: list[dict]) -> list[dict]:
    """The changes between consecutive reported values, gaps included.

    A segment whose two endpoints are not both reported is emitted with
    `status: "not_reported"` and `change_min: None`. It is never interpolated
    and never counted — the brief asks for missing records to be visible, and a
    bridged gap would quietly corrupt the accumulation total as well.
    """
    out: list[dict] = []
    for i, stop in enumerate(stops):
        prev = stops[i - 1] if i else None
        if prev is not None:
            a, b = prev["departure_delay_min"], stop["arrival_delay_min"]
            out.append({
                "kind": SEG_RUNNING,
                "from": prev["station_code"], "to": stop["station_code"],
                "label": f"{prev['station_code']}→{stop['station_code']}",
                "change_min": (None if a is None or b is None
                               else round(b - a, 1)),
                "status": ("reported" if a is not None and b is not None
                           else "not_reported"),
            })
        a, b = stop["arrival_delay_min"], stop["departure_delay_min"]
        # A journey's first stop has no arrival and its last has no departure.
        # Those are not missing records, they are the shape of a route, and
        # counting them as gaps would make the identity fail on every single
        # complete run -- which is exactly what it did before this distinction
        # existed.
        structural = (STATUS_ORIGIN if i == 0 else
                      STATUS_TERMINUS if i == len(stops) - 1 else None)
        if a is None and b is None and structural is None:
            status = "not_reported"
        elif a is not None and b is not None:
            status = "reported"
        elif structural is not None:
            status = structural
        else:
            status = "not_reported"
        out.append({
            "kind": SEG_HALT,
            "from": stop["station_code"], "to": stop["station_code"],
            "label": f"{stop['station_code']} halt",
            "change_min": (None if a is None or b is None
                           else round(b - a, 1)),
            "status": status,
        })
    return out


def totals(stops: list[dict], segs: list[dict]) -> dict:
    """Accumulated, recovered, and whether the identity actually closed."""
    changes = [s["change_min"] for s in segs if s["change_min"] is not None]
    accumulated = round(sum(c for c in changes if c > 0), 1)
    recovered = round(-sum(c for c in changes if c < 0), 1)
    gaps = [s["label"] for s in segs if s["status"] == "not_reported"]
    structural = [s["label"] for s in segs if s["status"] in STRUCTURAL]

    first_dep = next((s["departure_delay_min"] for s in stops
                      if s["departure_delay_min"] is not None), None)
    last_arr = next((s["arrival_delay_min"] for s in reversed(stops)
                     if s["arrival_delay_min"] is not None), None)
    net = (None if first_dep is None or last_arr is None
           else round(last_arr - first_dep, 1))
    closed = (net is not None and not gaps
              and abs((accumulated - recovered) - net) < 0.05)
    return {
        "delay_accumulated_min": accumulated,
        "time_recovered_min": recovered,
        "net_change_min": None if net is None else net,
        "origin_departure_delay_min": first_dep,
        "final_arrival_delay_min": last_arr,
        "identity_holds": bool(closed),
        "unreported_segments": gaps,
        "unreported_segment_count": len(gaps),
        "structural_segments": structural,
        "identity_note": (
            "accumulated - recovered reproduces the end-to-end change"
            if closed else
            "the reporting chain is broken, so the parts cannot be expected to "
            "sum to the whole; unreported segments are listed and excluded"),
    }


def progression(stops: list[dict]) -> list[dict]:
    """The station-wise delay series the frontend graphs.

    Emitted with explicit nulls rather than a compacted line, so the chart can
    draw a gap as a gap.
    """
    return [{"seq": s["seq"], "station_code": s["station_code"],
             "arrival_delay_min": s["arrival_delay_min"],
             "departure_delay_min": s["departure_delay_min"],
             "reported": s["arrival_delay_min"] is not None
             or s["departure_delay_min"] is not None}
            for s in stops]


def worst_stretches(segs: list[dict], n: int = 3) -> list[dict]:
    """Where the delay actually came from — the brief's main question."""
    reported = [s for s in segs if s["change_min"] is not None]
    gained = sorted((s for s in reported if s["change_min"] > 0),
                    key=lambda s: -s["change_min"])[:n]
    saved = sorted((s for s in reported if s["change_min"] < 0),
                   key=lambda s: s["change_min"])[:n]
    return {"accumulated": gained, "recovered": saved}


def report(seq: pd.DataFrame, master=None,
           grid: "wxgrid.Grid | None" = None) -> dict:
    """The whole per-journey report for one run."""
    if seq.empty:
        return {"stops": [], "segments": [], "totals": {}, "progression": [],
                "worst": {"accumulated": [], "recovered": []}}
    rows = stop_rows(seq, master=master, grid=grid)
    segs = segments(rows)
    head = seq.iloc[0]
    located = sum(1 for r in rows if r["weather_basis"] != BASIS_NONE)
    matched = sum(1 for r in rows if r["weather"] is not None)
    return {
        "train_number": str(head["train_number"]),
        "train_name": str(head["train_name"]),
        "category": (None if pd.isna(head.get("category"))
                     else str(head["category"])),
        "start_date": str(head["start_date"]),
        "status": str(head["status"]),
        "origin_code": str(seq.iloc[0]["station_code"]),
        "dest_code": str(seq.iloc[-1]["station_code"]),
        "n_stops": int(len(seq)),
        "stops": rows,
        "segments": segs,
        "totals": totals(rows, segs),
        "progression": progression(rows),
        "worst": worst_stretches(segs),
        "weather_coverage": {
            "stops_with_coordinates": located,
            "stops_matched_to_an_hour": matched,
            "stops_total": len(rows),
            "basis": "actual passage time where reported, scheduled otherwise",
            "caveat": ("Weather is a model estimate for a grid cell, not a "
                       "measurement at the platform, and is shown alongside "
                       "the delays rather than as their cause."),
        },
    }


def reports_for_train(stops: pd.DataFrame, train_number: str,
                      days: int = 3, master=None,
                      grid: "wxgrid.Grid | None" = None,
                      as_of: pd.Timestamp | None = None) -> dict:
    """Feature 1 proper: this train's recent journeys, newest first.

    Every journey in the window is reported — including cancelled and diverted
    ones, which get an outcome and no decomposition, because there is no
    journey to decompose.
    """
    mine = stops[stops["train_number"].astype(str) == str(train_number)]
    if mine.empty:
        return {"train_number": str(train_number), "journeys": [],
                "found": False,
                "message": ("We have no recent trips for this train. It may "
                            "not have run lately, or its arrivals may not be "
                            "recorded.")}
    outcomes = recent.trips(mine, as_of=as_of)
    outcomes = outcomes.sort_values("start_date", ascending=False).head(days)

    journeys = []
    for t in outcomes.itertuples():
        seq = mine[mine["start_date"] == t.start_date].sort_values("seq")
        if t.completed:
            journeys.append({"outcome": "completed",
                             **report(seq, master=master, grid=grid)})
        else:
            # Not a late train, so not decomposed. The brief asks for these to
            # be shown separately rather than averaged into anything.
            journeys.append({
                "outcome": str(t.outcome),
                "train_number": str(t.train_number),
                "train_name": str(t.train_name),
                "start_date": str(t.start_date),
                "status": str(t.status),
                "n_stops": int(t.n_stops),
                "stops": [], "segments": [], "progression": [],
                "totals": {}, "worst": {"accumulated": [], "recovered": []},
                "message": ("this journey is recorded as "
                            f"{t.outcome} and carries no completed arrival to "
                            "decompose"),
            })
    return {
        "train_number": str(train_number),
        "train_name": str(outcomes.iloc[0]["train_name"]) if len(outcomes) else None,
        "found": True,
        "days_requested": int(days),
        "journeys": journeys,
        "journeys_returned": len(journeys),
    }
