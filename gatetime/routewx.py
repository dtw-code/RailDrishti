"""Forecast weather along a route, matched to expected station passage times.

Feature 3. The forecast hours come from the national grid artefact that U1
built; this module decides WHICH hour belongs to which station on the day the
traveller is actually travelling.

Two rules this module exists to keep:

**A warning never changes a number.** Nothing here returns a probability, a
delay estimate or an adjustment. It returns readings, and warnings about
readings, for display beside numbers computed without them.

**Passage times are derived, and say so.** A forecast is for a future journey,
so there is no actual passage time to match. Each stop's expected time is the
recorded scheduled offset from the boarding station's departure, added to that
departure on the requested date — the same anchoring the fix in
`gatetime.schedule` established, extended stop by stop, so an overnight or
multi-day route lands on the right hours rather than the right clock time on
the wrong day.
"""

from __future__ import annotations

import datetime as dt

import pandas as pd

from . import config
from . import warnings as W
from . import wxgrid
from .schedule import rebase_leg

# What the expected passage time was derived from, reported per stop.
FROM_DEPARTURE = "scheduled_departure_offset"
FROM_ARRIVAL = "scheduled_arrival_offset"
NO_SCHEDULE = "no_scheduled_time_recorded"


def expected_times(seq: pd.DataFrame, journey_date: dt.date) -> list[dict]:
    """Each stop's expected passage time on `journey_date`.

    `seq` is one recorded run of the train, in stop order, from the recent
    index. Its scheduled times carry the route's true shape — including the
    days it spans — and only the anchor moves.
    """
    if seq.empty:
        return []
    rows = seq.sort_values("seq")
    first = rows.iloc[0]

    anchor_src = first.get("scheduled_departure")
    if pd.isna(anchor_src):
        anchor_src = first.get("scheduled_arrival")
    if pd.isna(anchor_src):
        return [{"station_code": str(r.station_code), "seq": int(r.seq),
                 "expected_at": None, "basis": NO_SCHEDULE} for r in
                rows.itertuples()]

    anchor_src = pd.Timestamp(anchor_src)
    # Anchor the first stop onto the requested date; every other stop keeps its
    # own offset from that stop, so the route's days are preserved.
    anchor, _, _ = rebase_leg(anchor_src, anchor_src, journey_date)

    out = []
    for r in rows.itertuples():
        sched = getattr(r, "scheduled_departure", pd.NaT)
        basis = FROM_DEPARTURE
        if pd.isna(sched):
            sched = getattr(r, "scheduled_arrival", pd.NaT)
            basis = FROM_ARRIVAL
        if pd.isna(sched):
            out.append({"station_code": str(r.station_code), "seq": int(r.seq),
                        "expected_at": None, "basis": NO_SCHEDULE})
            continue
        offset = pd.Timestamp(sched) - anchor_src
        out.append({"station_code": str(r.station_code), "seq": int(r.seq),
                    "expected_at": (anchor + offset).isoformat(),
                    "basis": basis})
    return out


def route_forecast(seq: pd.DataFrame, journey_date: dt.date, master=None,
                   grid=None, now: pd.Timestamp | None = None) -> dict:
    """Expected passage times, the forecast at each, and route warnings."""
    stops = expected_times(seq, journey_date)
    now = pd.Timestamp(now or pd.Timestamp.now(tz=W.IST))

    covered = 0
    cells: list[str] = []
    for s in stops:
        coord = master.coord(s["station_code"]) if master is not None else None
        if coord is None:
            s["weather"] = None
            s["weather_note"] = "no coordinate for this station"
            continue
        s["lat"], s["lon"] = coord
        s["station_name"] = (master.name(s["station_code"])
                             if master is not None else None)
        if grid is None or s["expected_at"] is None:
            s["weather"] = None
            s["weather_note"] = ("no forecast grid loaded" if grid is None
                                 else "no expected passage time to match")
            continue
        when = pd.Timestamp(s["expected_at"])
        reading = grid.at(coord[0], coord[1], when)
        if reading is None:
            s["weather"] = None
            s["weather_note"] = (
                "the forecast window does not reach this hour "
                f"(grid covers {grid.first_hour} to {grid.last_hour})")
            continue
        covered += 1
        cell = wxgrid.cell_id(coord[0], coord[1], grid.deg)
        cells.append(cell)
        s["weather_cell"] = cell
        s["weather"] = {
            "visibility_m": _num(reading.get("visibility")),
            "precipitation_mm": _num(reading.get("precipitation")),
            "temperature_c": _num(reading.get("temperature_2m")),
            "wind_kph": _num(reading.get("wind_speed_10m")),
            "weather_code": _num(reading.get("weather_code")),
            "cloud_cover_low_pct": _num(reading.get("cloud_cover_low")),
            "source": "Open-Meteo forecast",
            "resolution_note": (
                f"read from a {grid.deg}° grid cell, up to about "
                f"{int(grid.deg * 111 / 2)} km from the station"),
        }

    # A 0.5 degree cell is about 55 km across and a route's stops collapse into
    # very few of them, so a cell-level warning belongs to EVERY stop in that
    # cell. Naming one of them would read as a station-level forecast the grid
    # cannot support.
    by_cell: dict[str, list[dict]] = {}
    for s in stops:
        if s.get("weather_cell") and s.get("expected_at"):
            by_cell.setdefault(s["weather_cell"], []).append(s)

    warnings: list[dict] = []
    if grid is not None and by_cell:
        for cell, here in by_cell.items():
            # Each cell is asked about the hours THIS TRAIN is inside it, not
            # about the whole journey. Asked over the journey, the adapter
            # returns the worst hour anywhere on the route and attributes it to
            # every cell -- which reads as "fog at Bareilly at 07:00" for a
            # train that passed Bareilly at 01:42. The half-hour margin covers
            # a stop sitting near the boundary of its hour.
            passes = [pd.Timestamp(s["expected_at"]) for s in here]
            lo = min(passes) - pd.Timedelta(minutes=30)
            hi = max(passes) + pd.Timedelta(minutes=30)
            codes = [s["station_code"] for s in here]
            label = codes[0] if len(codes) == 1 else f"{codes[0]}-{codes[-1]}"
            for warning in W.fog_warnings(grid.frame_for([cell]), [cell],
                                          lo, hi, now, max_age_min=10 ** 7):
                d = warning.to_dict()
                d["location"] = label
                d["message"] = d["message"].replace(warning.location, label)
                d["detail"] = {**d.get("detail", {}),
                               "stations_in_cell": codes,
                               "cell": cell, "cell_degrees": grid.deg,
                               "train_inside_cell_from": min(passes).isoformat(),
                               "train_inside_cell_to": max(passes).isoformat()}
                warnings.append(d)
        warnings.extend(_precip_warnings(stops, now))
    warnings.sort(key=lambda w: (W._SEVERITY_ORDER.get(w["severity"], 9),
                                 w["observed_at"] or ""))

    return {
        "journey_date": str(journey_date),
        "stops": stops,
        "stops_with_forecast": covered,
        "stops_total": len(stops),
        "warnings": warnings,
        "generated_at": now.isoformat(),
        "basis_note": (
            "Expected passage times are the recorded scheduled offsets from "
            "the boarding station's departure, placed on the requested date. "
            "They are a schedule, not a prediction of where the train will be."),
        "effect_note": (
            "Weather here is context. It does not change any probability, "
            "delay estimate or recommendation on this route."),
    }


def _precip_warnings(stops: list[dict], now: pd.Timestamp) -> list[dict]:
    """Heavy precipitation, as a warning and nothing more."""
    out = []
    for s in stops:
        wx = s.get("weather")
        if not wx or wx.get("precipitation_mm") is None:
            continue
        mm = float(wx["precipitation_mm"])
        if mm < config.HEAVY_RAIN_MM:
            continue
        out.append({
            "code": "precipitation_forecast", "kind": W.FORECAST,
            "severity": W.CAUTION if mm < config.HEAVY_RAIN_MM * 2 else W.SEVERE,
            "location": s["station_code"], "source": "Open-Meteo forecast",
            "observed_at": s["expected_at"], "stale": False,
            "message": (f"About {mm:.1f} mm of precipitation forecast near "
                        f"{s['station_code']} around "
                        f"{pd.Timestamp(s['expected_at']).strftime('%H:%M')}."),
            "detail": {"precipitation_mm": mm, "variable": "precipitation"},
        })
    return out


def _num(value):
    if value is None or (isinstance(value, float) and value != value):
        return None
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return None
