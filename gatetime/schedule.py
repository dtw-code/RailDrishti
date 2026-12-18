"""Putting a recorded schedule onto the date a traveller asked to travel.

One definition, used by both the frozen v2 `/search` and the new `/recommend`,
because the defect below came from having the arithmetic in one place and the
assumption in another.

**The defect, recorded (18 Dec 2026, checkpoint U2).** Both surfaces re-dated a
recorded run by the day offset between its `start_date` and its scheduled
arrival. `start_date` is the date the train left *its own* origin, which is not
the date the passenger boards. For a train boarded mid-route the two differ by
days: 20503 and 20505, the Dibrugarh–New Delhi Rajdhanis, call at Lucknow at
stops 23 and 25 — **two days after their own start date** — while the
Lucknow→Delhi leg is 7 h 43 m. Re-dating by that offset put their arrival two
days after the requested journey date, produced a slack of about **−26 hours**,
and returned a confident "Don't take" for a train that does the leg before
lunch. The A5 report saw the symptom — "the Rajdhanis at 13:38 two days later" —
and read it as a charting problem.

**The correction.** The offset is not used at all. The leg is anchored on the
scheduled departure from the passenger's OWN boarding station, moved to the
requested journey date, and the arrival is that plus the leg's own duration.
The duration is invariant, so a genuinely overnight leg still lands on the next
day and a genuinely two-day leg still lands two days out — the difference is
that those days now come from the journey rather than from where the train
happened to start.
"""

from __future__ import annotations

import datetime as dt

import pandas as pd

# Returned instead of a departure anchor when a boarding stop records none.
ARRIVAL_ANCHORED = "arrival_anchored_no_scheduled_departure"


def rebase_leg(sched_departure, sched_arrival, journey_date: dt.date):
    """(departure, arrival, note) for this leg on `journey_date`.

    `journey_date` is the date the passenger boards at their origin station.
    The note is None in the normal case and names the fallback otherwise.
    """
    sa = pd.Timestamp(sched_arrival)
    tz = sa.tz
    sa_naive = sa.tz_localize(None) if tz is not None else sa

    if sched_departure is None or pd.isna(sched_departure):
        # Nothing better to anchor on: a stop that records only an arrival.
        # The caller is told, because the result is weaker than the normal one.
        rebased_arr = pd.Timestamp(journey_date) + (sa_naive - sa_naive.normalize())
        return (None,
                rebased_arr.tz_localize(tz) if tz is not None else rebased_arr,
                ARRIVAL_ANCHORED)

    sd = pd.Timestamp(sched_departure)
    sd_naive = sd.tz_localize(None) if sd.tz is not None else sd
    duration = sa_naive - sd_naive
    rebased_dep = pd.Timestamp(journey_date) + (sd_naive - sd_naive.normalize())
    rebased_arr = rebased_dep + duration
    if tz is not None:
        rebased_dep = rebased_dep.tz_localize(tz)
        rebased_arr = rebased_arr.tz_localize(tz)
    return rebased_dep, rebased_arr, None


def rebase_frame(frame: pd.DataFrame, journey_date: dt.date,
                 departure_col: str = "sched_departure",
                 arrival_col: str = "sched_arrival") -> pd.DataFrame:
    """`rebase_leg` across a timetable frame, vectorised.

    Same result as calling `rebase_leg` row by row — U-checkpoint asserts that
    — but without a Python call per candidate.
    """
    out = frame.copy()
    if out.empty:
        out["rebase_note"] = []
        return out

    sa = pd.to_datetime(out[arrival_col])
    tz = sa.dt.tz
    sa_naive = sa.dt.tz_localize(None) if tz is not None else sa

    if departure_col not in out.columns:
        raise KeyError(
            f"{departure_col!r} is absent, so a leg cannot be anchored on the "
            f"boarding station's departure. Rebuild the timetable artefact "
            f"(scripts/31_rebuild_timetable.py); re-dating by start_date is "
            f"the defect this column exists to fix.")

    sd = pd.to_datetime(out[departure_col])
    sd_naive = sd.dt.tz_localize(None) if getattr(sd.dt, "tz", None) is not None else sd

    duration = sa_naive - sd_naive
    day = pd.Timestamp(journey_date)
    dep = day + (sd_naive - sd_naive.dt.normalize())
    arr = dep + duration

    # A boarding stop with no scheduled departure falls back to the arrival.
    missing = sd_naive.isna()
    if missing.any():
        fallback = day + (sa_naive - sa_naive.dt.normalize())
        arr = arr.where(~missing, fallback)
        dep = dep.where(~missing, pd.NaT)

    out[departure_col] = (dep.dt.tz_localize(tz) if tz is not None else dep)
    out[arrival_col] = (arr.dt.tz_localize(tz) if tz is not None else arr)
    out["rebase_note"] = missing.map(lambda m: ARRIVAL_ANCHORED if m else None)
    return out
