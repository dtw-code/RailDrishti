"""Feature 6 — whether a multi-train connecting journey would actually work.

Up to four legs across up to three interchange stations, `A -> B -> C -> D -> E`.
The traveller picks a train per leg and a required transfer buffer per
interchange; this module reconstructs the last few COMPARABLE WHOLE JOURNEYS
and reports, per interchange and for the journey as a whole, whether they would
have held together.

**The unit of evidence is a journey, not a train.** Every other engine in this
project scores one train against one deadline. That single difference is where
all of the following comes from.

---

**Rule 1 — connection rates are never multiplied.**

Two connections that are each made on 4 of 5 journeys do not give 0.8 * 0.8 =
64%. If the two misses fall on different journeys the truth is 3 of 5; if they
fall on the same journey it is 4 of 5. Both are consistent with the
per-connection counts and the product is neither of them. So the overall figure
is counted by walking each reconstructed journey end to end and asking whether
THAT journey completed. There is no multiplication of two rates anywhere in
this file, and the U5 checkpoint greps for one.

**Rule 2 — chronological alignment, on absolute timestamps only.**

A journey instance is anchored on the first leg's scheduled departure from the
traveller's OWN boarding station — `gatetime.schedule`'s anchor rule extended
from one leg to four. `start_date` is never the anchor and never the join key:
it is the date a train left its own origin, which for a train boarded mid-route
differs by days. Train 12561 departs Kanpur at 09:40 on dates whose
`start_date` is the day before; any alignment keyed on `start_date` pairs the
wrong runs, and UPGRADE.md section 11 records what that defect already cost
this project once.

The outgoing run of each later leg is selected by its SCHEDULED DEPARTURE at
the interchange matching the itinerary's own scheduled connection, placed on
that instance's absolute timeline. Selecting instead "whichever run of that
train left next after the incoming train arrived" would silently re-plan the
itinerary — on a bad day it finds the FOLLOWING day's service and calls the
connection made.

Then the comparison itself is between two absolute timestamps: the incoming
run's `actual_arrival` at the interchange and the outgoing run's
`actual_departure` at the same station. No clock arithmetic and no date
arithmetic, so overnight connections, day-spanning legs and trains whose
`start_date` precedes the interchange fall out correctly instead of needing a
special case.

**Rule 3 — a gap in the record is not a missed connection.**

A cancelled, diverted or unreported leg makes a journey UNRECONSTRUCTABLE. Such
a journey is excluded from both the numerator and the denominator of the
overall count, reported in its own bucket with its own reason, and never scored
as a failure. Roughly 15% of stop rows carry no actual time; counting those as
misses would manufacture risk.

**Rule 4 — a warning never changes a number.**

Nothing here reads weather. Adverse forecasts along the journey are attached per
leg by the API layer from `routewx`, as context beside numbers computed without
them. CLAUDE.md's standing rule, asserted at the API boundary in U5.6.
"""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd

from . import config
from . import recent as recentmod
from .reliability import (STATUS_COMPLETE, STATUS_NONE, STATUS_PARTIAL,
                          STATUS_THIN)
from .schedule import rebase_leg

# The brief's own limits: up to three intermediate interchange stations, so up
# to four connecting legs.
MAX_LEGS = 4
MIN_LEGS = 2
MAX_INTERCHANGES = MAX_LEGS - 1

# How many comparable journeys to reconstruct. The brief asks for the last 4-5.
JOURNEYS_DEFAULT = 5
JOURNEYS_MAX = 10

# How far a run's scheduled departure at the interchange may sit from the
# itinerary's own scheduled connection and still be the same service. Timetables
# are revised between seasons and the index spans ten days, so this absorbs a
# minute or two of revision without ever reaching the next service — the
# closest competing departure in the measured data is tens of minutes away.
SCHEDULE_MATCH_TOLERANCE_MIN = 5

# A journey instance's outcome. Three states, never two: "did not complete" and
# "cannot be reconstructed" are different answers and the traveller needs to be
# able to tell them apart.
ALL_MADE = "all_connections_made"
MISSED = "connection_missed"
INCOMPLETE = "incomplete_record"

# Why a leg could not be used. Each is reported verbatim; none is a failure.
REASON_NO_RUN = "no_record"
REASON_CANCELLED = "cancelled"
REASON_DIVERTED = "diverted"
REASON_PART_CANCELLED = "partially_cancelled"
REASON_NO_TIME = "no_reported_time"


class ItineraryError(ValueError):
    """An itinerary that cannot exist. Carries the leg it is about."""

    def __init__(self, message: str, leg: int | None = None):
        super().__init__(message)
        self.leg = leg


# --------------------------------------------------------------------------
# the itinerary itself
# --------------------------------------------------------------------------

def validate_legs(legs: list[dict]) -> list[dict]:
    """Refuse an itinerary that cannot exist, naming the leg.

    Checked before any data is read, because a contradictory itinerary produces
    a confidently wrong answer rather than an obviously wrong one.
    """
    if not MIN_LEGS <= len(legs) <= MAX_LEGS:
        raise ItineraryError(
            f"a connecting journey has {MIN_LEGS} to {MAX_LEGS} legs; "
            f"{len(legs)} were given")

    out = []
    for i, leg in enumerate(legs, start=1):
        frm = str(leg.get("from") or "").strip().upper()
        to = str(leg.get("to") or "").strip().upper()
        train = str(leg.get("train_number") or "").strip().upper()
        if not frm or not to or not train:
            raise ItineraryError(
                f"leg {i}: needs a from station, a to station and a train "
                f"number", leg=i)
        if frm == to:
            raise ItineraryError(
                f"leg {i}: {frm} is both its origin and its destination",
                leg=i)
        out.append({"seq": i, "from": frm, "to": to, "train_number": train})

    for i in range(1, len(out)):
        if out[i]["from"] != out[i - 1]["to"]:
            raise ItineraryError(
                f"leg {i + 1} starts at {out[i]['from']} but leg {i} ends at "
                f"{out[i - 1]['to']}; the legs do not join up", leg=i + 1)

    seen = [out[0]["from"]] + [leg["to"] for leg in out]
    if len(set(seen)) != len(seen):
        raise ItineraryError(
            f"the journey visits a station twice: {' -> '.join(seen)}")
    return out


def validate_buffers(buffers, n_legs: int) -> list[float]:
    """One required buffer per interchange, in minutes."""
    want = n_legs - 1
    vals = list(buffers or [])
    if len(vals) == 1 and want > 1:
        # One buffer for a journey with several interchanges is read as the
        # same requirement at each, which is what a traveller who typed one
        # number meant. Expanded explicitly so the response shows it per
        # interchange rather than implying a single global number.
        vals = vals * want
    if len(vals) != want:
        raise ItineraryError(
            f"{n_legs} legs have {want} interchange"
            f"{'s' if want != 1 else ''}, so {want} transfer buffer"
            f"{'s are' if want != 1 else ' is'} needed; {len(vals)} "
            f"{'were' if len(vals) != 1 else 'was'} given")
    out = []
    for i, v in enumerate(vals, start=1):
        try:
            m = float(v)
        except (TypeError, ValueError):
            raise ItineraryError(
                f"interchange {i}: {v!r} is not a number of minutes") from None
        if not 0 <= m <= 24 * 60:
            raise ItineraryError(
                f"interchange {i}: a transfer buffer of {m:g} minutes is "
                f"outside 0 to 1440")
        out.append(m)
    return out


def _tod(ts) -> pd.Timedelta | None:
    """Time of day as an offset from midnight, timezone kept."""
    if ts is None or pd.isna(ts):
        return None
    t = pd.Timestamp(ts)
    naive = t.tz_localize(None) if t.tz is not None else t
    return naive - naive.normalize()


def scheduled_transfer_min(arrival, departure) -> float | None:
    """The itinerary's own scheduled wait at an interchange, in minutes.

    Taken as the clock offset between the incoming train's scheduled arrival
    and the outgoing train's scheduled departure, wrapped into one day. The two
    scheduled patterns come from runs on different dates, so their absolute
    difference is meaningless; their times of day are the timetable.

    LIMITATION, stated rather than hidden: a scheduled wait of 24 hours or more
    is not representable this way and would be reported as its remainder. A
    traveller with a day to spend at an interchange has two journeys, not one
    connection, and the response says so in `scheduled_transfer_note`.
    """
    a, d = _tod(arrival), _tod(departure)
    if a is None or d is None:
        return None
    day = pd.Timedelta(days=1)
    return round(((d - a) % day).total_seconds() / 60, 1)


def leg_patterns(stops: pd.DataFrame, legs: list[dict]) -> list[pd.DataFrame]:
    """Every recent run of each leg's chosen train on that leg's own pair.

    `recent.eligible_trains` unchanged: it already returns one row per run with
    the origin's and destination's own rows, which since U5 includes the
    origin's actual departure timestamp — the outgoing half of every transfer.
    """
    out = []
    for leg in legs:
        runs = recentmod.eligible_trains(stops, leg["from"], leg["to"])
        if len(runs):
            runs = runs[runs["train_number"].astype(str)
                        == str(leg["train_number"])]
        out.append(runs.reset_index(drop=True))
    return out


def itinerary(stops: pd.DataFrame, legs: list[dict], journey_date: dt.date,
              buffers: list[float], master=None) -> dict:
    """The itinerary as scheduled, placed on the requested journey date.

    Later legs' dates are DERIVED from the scheduled connections, never taken
    from the user: independent per-leg dates let a traveller describe boarding
    at C the day before arriving there, and the engine would then answer a
    question about a journey nobody can take.
    """
    runs = leg_patterns(stops, legs)
    for leg, r in zip(legs, runs):
        if r.empty:
            raise ItineraryError(
                f"On leg {leg['seq']}, we have no record of train "
                f"{leg['train_number']} running from {leg['from']} to "
                f"{leg['to']} recently, so we cannot check this leg.",
                leg=leg["seq"])

    latest = [r.sort_values("start_date").iloc[-1] for r in runs]

    # Leg 1 is anchored on the boarding station's own scheduled departure.
    dep, arr, note = rebase_leg(latest[0]["sched_departure"],
                                latest[0]["sched_arrival"], journey_date)
    placed = [{"departure": dep, "arrival": arr, "anchor_note": note}]
    transfers: list[float | None] = []

    for i in range(1, len(legs)):
        wait = scheduled_transfer_min(latest[i - 1]["sched_arrival"],
                                      latest[i]["sched_departure"])
        transfers.append(wait)
        prev_arr = placed[i - 1]["arrival"]
        if wait is None or prev_arr is None:
            placed.append({"departure": None, "arrival": None,
                           "anchor_note": "no scheduled time to anchor on"})
            continue
        this_dep = prev_arr + pd.Timedelta(minutes=wait)
        ride = (pd.Timestamp(latest[i]["sched_arrival"])
                - pd.Timestamp(latest[i]["sched_departure"]))
        placed.append({"departure": this_dep, "arrival": this_dep + ride,
                       "anchor_note": None})

    leg_rows = []
    origin_day = pd.Timestamp(journey_date).date()
    for leg, row, p in zip(legs, latest, placed):
        d = p["departure"] or p["arrival"]
        leg_date = None if d is None else pd.Timestamp(d).date()
        leg_rows.append({
            "seq": leg["seq"],
            "from": leg["from"],
            "from_name": master.name(leg["from"]) if master is not None else None,
            "to": leg["to"],
            "to_name": master.name(leg["to"]) if master is not None else None,
            "train_number": str(leg["train_number"]),
            "train_name": (None if pd.isna(row["train_name"])
                           else str(row["train_name"])),
            "category": (None if pd.isna(row["category"])
                         else str(row["category"])),
            "leg_date": None if leg_date is None else str(leg_date),
            "day_offset": (None if leg_date is None
                           else (leg_date - origin_day).days),
            "sched_departure": (None if p["departure"] is None
                                else pd.Timestamp(p["departure"]).isoformat()),
            "sched_arrival": (None if p["arrival"] is None
                              else pd.Timestamp(p["arrival"]).isoformat()),
            "duration_min": (None if p["departure"] is None or p["arrival"] is None
                             else round((pd.Timestamp(p["arrival"])
                                         - pd.Timestamp(p["departure"]))
                                        .total_seconds() / 60, 1)),
            "anchor_note": p["anchor_note"],
            "runs_in_index": int(len(runs[leg["seq"] - 1])),
        })

    ix = []
    for i, (wait, buf) in enumerate(zip(transfers, buffers)):
        at = legs[i]["to"]
        ix.append({
            "at": at,
            "station_name": master.name(at) if master is not None else None,
            "in_train": str(legs[i]["train_number"]),
            "out_train": str(legs[i + 1]["train_number"]),
            "scheduled_transfer_min": wait,
            "required_buffer_min": buf,
            "scheduled_margin_min": (None if wait is None
                                     else round(wait - buf, 1)),
            "scheduled_transfer_note": (
                None if wait is None else
                "the scheduled wait is the timetable's own clock offset at this "
                "station, wrapped into one day; a wait of 24 h or more is two "
                "journeys rather than one connection and is not represented"),
        })

    return {"legs": leg_rows, "interchanges": ix, "runs": runs,
            "patterns": latest, "scheduled_transfers": transfers}


# --------------------------------------------------------------------------
# journey instances — the chronological alignment
# --------------------------------------------------------------------------

def _leg_usable(row) -> str | None:
    """Why this run cannot be used, or None if it can.

    The leak-free definition `recent.trips` keeps, applied at an interchange
    instead of at the final stop: the railway's `status` says what it called the
    run, and the recorded times say whether the outcome actually exists.
    """
    status = str(row["status"])
    if status != recentmod.STATUS_COMPLETED:
        return {"cancelled": REASON_CANCELLED,
                "partially_cancelled": REASON_PART_CANCELLED,
                "diverted": REASON_DIVERTED}.get(status, status)
    return None


def _anchor_runs(first_leg_runs: pd.DataFrame, n: int,
                 as_of: pd.Timestamp | None = None) -> pd.DataFrame:
    """The `n` most recent runs of leg 1, newest first, by ITS OWN departure.

    Ordered on the scheduled departure at the traveller's boarding station, not
    on `start_date`: for a train boarded mid-route those differ by days, and the
    order decides which journeys are "the last five".
    """
    r = first_leg_runs.copy()
    if r.empty:
        return r
    r["anchor_ts"] = pd.to_datetime(r["sched_departure"])
    missing = r["anchor_ts"].isna()
    if missing.any():
        r.loc[missing, "anchor_ts"] = pd.to_datetime(
            r.loc[missing, "origin_sched_arrival"])
    r = r[r["anchor_ts"].notna()]
    if as_of is not None:
        boundary = pd.Timestamp(as_of)
        tz = getattr(r["anchor_ts"].dt, "tz", None)
        if boundary.tzinfo is None and tz is not None:
            boundary = boundary.tz_localize(tz)
        r = r[r["anchor_ts"] < boundary]
    return r.sort_values("anchor_ts", ascending=False).head(n)


def _match_outgoing(runs: pd.DataFrame, expected_departure: pd.Timestamp):
    """The run whose SCHEDULED departure at the interchange is the itinerary's.

    Matched on the schedule, within a few minutes, because the question is
    whether the traveller's own chosen itinerary works. Matching on actuals, or
    taking the next departure after the incoming arrival, re-plans the journey
    and would report a connection made by a train the traveller never chose —
    sometimes the following day's.
    """
    if runs.empty or expected_departure is None:
        return None
    sched = pd.to_datetime(runs["sched_departure"])
    delta = (sched - pd.Timestamp(expected_departure)).abs()
    within = delta <= pd.Timedelta(minutes=SCHEDULE_MATCH_TOLERANCE_MIN)
    if not within.any():
        return None
    return runs.loc[delta[within].idxmin()]


def journeys(stops: pd.DataFrame, legs: list[dict], buffers: list[float],
             plan: dict, n: int = JOURNEYS_DEFAULT,
             as_of: pd.Timestamp | None = None) -> list[dict]:
    """The last `n` comparable whole journeys, each walked end to end."""
    runs = plan["runs"]
    transfers = plan["scheduled_transfers"]
    anchors = _anchor_runs(runs[0], n, as_of=as_of)

    out = []
    for anchor in anchors.itertuples():
        anchor_at = pd.Timestamp(anchor.anchor_ts)
        chain: list[dict] = []
        row = runs[0].loc[anchor.Index]
        chain.append({"seq": 1, "row": row, "unusable": _leg_usable(row)})

        # Walk forward. Each leg's outgoing run is found from the PREVIOUS
        # leg's own recorded scheduled arrival plus the itinerary's scheduled
        # wait — an absolute timestamp on this instance's timeline.
        for i in range(1, len(legs)):
            prev = chain[-1]["row"]
            wait = transfers[i - 1]
            expected = None
            if prev is not None and wait is not None:
                prev_sched_arr = prev["sched_arrival"]
                if not pd.isna(prev_sched_arr):
                    expected = (pd.Timestamp(prev_sched_arr)
                                + pd.Timedelta(minutes=wait))
            match = _match_outgoing(runs[i], expected)
            chain.append({
                "seq": i + 1,
                "row": match,
                "unusable": (REASON_NO_RUN if match is None
                             else _leg_usable(match)),
                "expected_departure": (None if expected is None
                                       else expected.isoformat()),
            })

        out.append(_evaluate(chain, legs, buffers, anchor_at))
    return out


def _evaluate(chain: list[dict], legs: list[dict], buffers: list[float],
              anchor_at: pd.Timestamp) -> dict:
    """One journey instance: its legs, its connections and its outcome."""
    leg_out = []
    for link in chain:
        row = link["row"]
        leg = legs[link["seq"] - 1]
        if row is None:
            leg_out.append({
                "seq": link["seq"], "train_number": str(leg["train_number"]),
                "from": leg["from"], "to": leg["to"],
                "usable": False, "reason": REASON_NO_RUN,
                "note": ("no run of this train matches the itinerary's "
                         "scheduled connection on this journey"),
                "expected_departure": link.get("expected_departure"),
            })
            continue
        dep = row["origin_actual_departure"]
        arr = row["dest_actual_arrival"]
        reason = link["unusable"]
        if reason is None and (pd.isna(dep) or pd.isna(arr)):
            reason = REASON_NO_TIME
        leg_out.append({
            "seq": link["seq"], "train_number": str(leg["train_number"]),
            "from": leg["from"], "to": leg["to"],
            "start_date": str(row["start_date"]),
            "sched_departure": _iso(row["sched_departure"]),
            "sched_arrival": _iso(row["sched_arrival"]),
            "actual_departure": _iso(dep),
            "actual_arrival": _iso(arr),
            "arrival_delay_min": _num(row["dest_arrival_delay_min"]),
            "departure_delay_min": _num(row["origin_departure_delay"]),
            "status": str(row["status"]),
            "usable": reason is None,
            "reason": reason,
            "expected_departure": link.get("expected_departure"),
        })

    conns = []
    for i, buf in enumerate(buffers):
        incoming, outgoing = leg_out[i], leg_out[i + 1]
        at = legs[i]["to"]
        if not incoming["usable"] or not outgoing["usable"]:
            blocked = incoming if not incoming["usable"] else outgoing
            which = "incoming" if blocked is incoming else "connecting"
            conns.append({
                "at": at, "required_buffer_min": buf,
                "evaluable": False, "made": None,
                "actual_transfer_min": None,
                "reason": blocked["reason"],
                "note": _blocked_note(which, blocked),
            })
            continue
        in_at = pd.Timestamp(incoming["actual_arrival"])
        out_at = pd.Timestamp(outgoing["actual_departure"])
        # Absolute timestamps, subtracted. This is the whole comparison, and it
        # is why overnight and day-spanning connections need no special case.
        actual = round((out_at - in_at).total_seconds() / 60, 1)
        made = bool(actual >= buf)
        conns.append({
            "at": at, "required_buffer_min": buf,
            "evaluable": True, "made": made,
            # A NEGATIVE transfer is a real, correctly aligned observation: the
            # connecting train left before the incoming one arrived, so there
            # was no transfer to attempt. It is kept in the statistics, because
            # dropping the worst day would flatter the median, and it is
            # flagged so a reader is never shown "minimum observed transfer:
            # -185 minutes" without being told what that means.
            "departed_before_arrival": bool(actual < 0),
            "in_actual_arrival": incoming["actual_arrival"],
            "out_actual_departure": outgoing["actual_departure"],
            "actual_transfer_min": actual,
            "shortfall_min": None if made else round(buf - actual, 1),
            "reason": None if made else _miss_reason(incoming, outgoing,
                                                     actual, buf),
        })

    unusable = [leg for leg in leg_out if not leg["usable"]]
    evaluable = [c for c in conns if c["evaluable"]]
    if unusable or len(evaluable) != len(buffers):
        outcome = INCOMPLETE
        first_failure = None
    elif all(c["made"] for c in conns):
        outcome = ALL_MADE
        first_failure = None
    else:
        outcome = MISSED
        first_failure = next(c["at"] for c in conns if not c["made"])

    return {
        "anchor_date": str(pd.Timestamp(anchor_at).date()),
        "anchor_departure": pd.Timestamp(anchor_at).isoformat(),
        "outcome": outcome,
        "first_failure_at": first_failure,
        "connections_made": int(sum(1 for c in conns if c["made"])),
        "connections_evaluable": len(evaluable),
        "connections_total": len(buffers),
        "legs": leg_out,
        "connections": conns,
        "unusable_legs": [{"seq": leg["seq"], "train_number": leg["train_number"],
                           "reason": leg["reason"]} for leg in unusable],
    }


def _blocked_note(which: str, leg: dict) -> str:
    reason = leg["reason"]
    train = leg["train_number"]
    if reason == REASON_CANCELLED:
        return f"the {which} train {train} was cancelled on this journey"
    if reason == REASON_DIVERTED:
        return (f"the {which} train {train} was diverted on this journey; the "
                f"index records the diversion but not the path it took, so no "
                f"claim is made about whether it served this station")
    if reason == REASON_PART_CANCELLED:
        return (f"the {which} train {train} was partially cancelled on this "
                f"journey")
    if reason == REASON_NO_RUN:
        return (f"no run of the {which} train {train} matches this journey's "
                f"scheduled connection, so the record is absent rather than bad")
    if reason == REASON_NO_TIME:
        return (f"the {which} train {train} ran, but its time at this station "
                f"was not reported, so the transfer cannot be measured")
    return f"the {which} train {train} is recorded as {reason}"


def _miss_reason(incoming: dict, outgoing: dict, actual: float,
                 buf: float) -> str:
    """Why this connection was missed, in the traveller's terms."""
    late_in = incoming.get("arrival_delay_min") or 0.0
    late_out = outgoing.get("departure_delay_min") or 0.0
    if actual < 0:
        # Not a tight transfer: there was none. "leaving -185 min against a 60
        # min buffer" is arithmetic nobody can act on, so this case gets its
        # own sentence.
        gone = abs(actual)
        why = (f"the incoming train arrived {late_in:.0f} min late"
               if late_in > 0 else "the incoming train ran close to time, but")
        return (f"{why}, and the connecting train had already left "
                f"{gone:.0f} min earlier — there was no transfer to make")
    parts = []
    if late_in > 0:
        parts.append(f"the incoming train arrived {late_in:.0f} min late")
    if late_out > 0:
        parts.append(f"the connecting train left {late_out:.0f} min late")
    elif late_out < 0:
        parts.append(f"the connecting train left {abs(late_out):.0f} min early")
    if not parts:
        parts.append("both trains ran close to time, so the scheduled wait "
                     "itself was shorter than the buffer")
    return (f"{'; '.join(parts)}, leaving {actual:.0f} min against a "
            f"{buf:.0f} min buffer")


def _iso(value):
    return None if value is None or pd.isna(value) else pd.Timestamp(value).isoformat()


def _num(value):
    if value is None or pd.isna(value):
        return None
    return round(float(value), 1)


# --------------------------------------------------------------------------
# the statistics — counted, never modelled
# --------------------------------------------------------------------------

def _data_status(n: int, requested: int) -> str:
    """The U3 thin-record rule, with journeys in place of trips."""
    if n == 0:
        return STATUS_NONE
    if n < 3:
        return STATUS_THIN
    if n < requested:
        return STATUS_PARTIAL
    return STATUS_COMPLETE


def connection_stats(instances: list[dict], plan: dict,
                     requested: int) -> list[dict]:
    """Per-interchange counts, over the journeys where it could be measured."""
    out = []
    for i, ix in enumerate(plan["interchanges"]):
        seen = [inst["connections"][i] for inst in instances]
        evaluated = [c for c in seen if c["evaluable"]]
        values = [c["actual_transfer_min"] for c in evaluated]
        made = [c for c in evaluated if c["made"]]
        missed = [c for c in evaluated if not c["made"]]

        transfers = []
        for inst, c in zip(instances, seen):
            transfers.append({
                "anchor_date": inst["anchor_date"],
                "in_actual_arrival": c.get("in_actual_arrival"),
                "out_actual_departure": c.get("out_actual_departure"),
                "actual_transfer_min": c.get("actual_transfer_min"),
                "made": c["made"],
                "departed_before_arrival": c.get("departed_before_arrival"),
                "shortfall_min": c.get("shortfall_min"),
                "reason": c.get("reason"),
                "note": c.get("note"),
            })

        gone = [c for c in evaluated if c.get("departed_before_arrival")]
        status = _data_status(len(evaluated), requested)
        out.append({
            **{k: v for k, v in ix.items()},
            "observed": {
                "journeys_measured": len(evaluated),
                "made": len(made),
                "missed": len(missed),
                "insufficient": len(seen) - len(evaluated),
                "min_transfer_min": (None if not values else round(min(values), 1)),
                "max_transfer_min": (None if not values else round(max(values), 1)),
                "median_transfer_min": (None if not values else
                                        round(float(np.median(values)), 1)),
                "departed_before_arrival": len(gone),
            },
            "transfer_stats_note": (
                None if not gone else
                f"on {len(gone)} of these journeys the connecting train had "
                f"already left before the incoming train arrived, which is why "
                f"an observed transfer time below zero appears. Those journeys "
                f"are kept in the figures above, because leaving out the worst "
                f"days would make the median look better than the record is."),
            # A STRING, by v3 contract rule 2: a handful of journeys is a count,
            # and a float here would invite a reader to treat five of them as a
            # probability.
            "observed_success_rate": (f"{len(made)} of {len(evaluated)}"
                                      if evaluated else "no measurable journeys"),
            "data_status": status,
            "data_note": _status_note(status, len(evaluated), requested),
            "transfers": transfers,
        })
    return out


def _status_note(status: str, n: int, requested: int) -> str | None:
    if status == STATUS_NONE:
        return ("None of the recent journeys we looked at could be followed "
                "through this change, so we have nothing to report here yet")
    if status == STATUS_THIN:
        return (f"we could only follow {n} journey{'s' if n != 1 else ''} "
                f"through this change — too few to judge it on, so the counts "
                f"below are for information only")
    if status == STATUS_PARTIAL:
        return (f"we could follow {n} of the {requested} journeys you asked "
                f"about through this change; for the rest the records are "
                f"incomplete, which is not the same as a missed connection")
    return None


def riskiest(conns: list[dict]) -> dict | None:
    """The connection most likely to break the journey.

    Ranked on what was observed, in a stated order, with no weighting: most
    misses first, then the smallest minimum observed transfer, then the
    smallest median. A connection nobody could measure is not called the
    riskiest — an absent record is not evidence of risk.
    """
    measurable = [c for c in conns if c["observed"]["journeys_measured"]]
    if not measurable:
        return None

    def key(c):
        o = c["observed"]
        return (-o["missed"],
                o["min_transfer_min"] if o["min_transfer_min"] is not None else 1e9,
                o["median_transfer_min"] if o["median_transfer_min"] is not None else 1e9)

    worst = sorted(measurable, key=key)[0]
    o = worst["observed"]
    if o["missed"]:
        why = (f"missed on {o['missed']} of the {o['journeys_measured']} "
               f"journeys measured here, the most of any interchange on this "
               f"journey")
    else:
        why = (f"made on all {o['journeys_measured']} journeys measured, but "
               f"with the smallest margin: as little as "
               f"{o['min_transfer_min']:.0f} min against a "
               f"{worst['required_buffer_min']:.0f} min buffer")
    return {"at": worst["at"], "station_name": worst.get("station_name"),
            "in_train": worst["in_train"], "out_train": worst["out_train"],
            "observed_success_rate": worst["observed_success_rate"],
            "min_transfer_min": o["min_transfer_min"],
            "why": why,
            "rule": ("ranked by misses, then by the smallest observed transfer, "
                     "then by the median. No weighting and no composite score.")}


def overall(instances: list[dict], requested: int, n_interchanges: int) -> dict:
    """Whole-journey feasibility — counted over journeys, never multiplied."""
    complete = [i for i in instances if i["outcome"] != INCOMPLETE]
    succeeded = [i for i in complete if i["outcome"] == ALL_MADE]
    failed = [i for i in complete if i["outcome"] == MISSED]
    unreconstructable = [i for i in instances if i["outcome"] == INCOMPLETE]

    status = _data_status(len(complete), requested)
    rate = (f"{len(succeeded)} of {len(complete)}" if complete
            else "no journey we could follow the whole way")

    if not complete:
        verdict = ("We could not follow a single recent journey the whole "
                   "way through, so how well this plan holds together is "
                   "unknown. That is missing information, not a bad result.")
    elif len(succeeded) == len(complete):
        verdict = (f"Every one of the {len(complete)} journeys reconstructed "
                   f"would have completed all {n_interchanges} transfer"
                   f"{'s' if n_interchanges != 1 else ''} with the buffers "
                   f"you asked for.")
    elif not succeeded:
        verdict = (f"None of the {len(complete)} journeys reconstructed would "
                   f"have completed. This itinerary did not hold together on "
                   f"any comparable day.")
    else:
        verdict = (f"{len(succeeded)} of the {len(complete)} journeys "
                   f"reconstructed would have completed; "
                   f"{len(failed)} would have broken at an interchange. A "
                   f"connection that usually works is not the same as a "
                   f"journey that usually works.")

    return {
        "journeys_attempted": len(instances),
        "journeys_reconstructed": len(complete),
        "journeys_complete": len(succeeded),
        "journeys_broken": len(failed),
        "journeys_unreconstructable": len(unreconstructable),
        "overall_success_rate": rate,
        "data_status": status,
        "data_note": _status_note(status, len(complete), requested),
        "feasible": (None if not complete else len(succeeded) == len(complete)),
        "verdict": verdict,
        "basis": ("counted over whole journeys in chronological alignment: a "
                  "journey counts as complete only if every one of its own "
                  "legs ran and every one of its own transfers held. This is "
                  "never a product of the per-connection rates — two "
                  "connections each made on 4 of 5 journeys give 3 of 5 "
                  "overall when the misses fall on different journeys, and 4 "
                  "of 5 when they fall on the same one."),
        "unreconstructable_note": (
            None if not unreconstructable else
            f"{len(unreconstructable)} journey"
            f"{'s' if len(unreconstructable) != 1 else ''} could not be "
            f"reconstructed because a leg was cancelled, diverted or "
            f"unreported. They are excluded from both sides of the count "
            f"above and are not counted as failures."),
    }


# --------------------------------------------------------------------------
# the whole assessment
# --------------------------------------------------------------------------

def feasibility(stops: pd.DataFrame, legs: list[dict], journey_date: dt.date,
                buffers: list[float], n: int = JOURNEYS_DEFAULT,
                as_of: pd.Timestamp | None = None, master=None) -> dict:
    """Feature 6, end to end. Reads no weather and returns no probability."""
    legs = validate_legs(legs)
    buffers = validate_buffers(buffers, len(legs))

    plan = itinerary(stops, legs, journey_date, buffers, master=master)
    instances = journeys(stops, legs, buffers, plan, n=n, as_of=as_of)
    conns = connection_stats(instances, plan, requested=n)

    return {
        "itinerary": {
            "stations": [legs[0]["from"]] + [leg["to"] for leg in legs],
            "journey_date": str(journey_date),
            "legs": plan["legs"],
            "interchanges": plan["interchanges"],
            "derived_dates_note": (
                "only the first leg's date is yours. Every later leg's date is "
                "derived from this itinerary's own scheduled connections and "
                "reported per leg, so a journey that cannot exist is refused "
                "rather than answered."),
        },
        "connections": conns,
        "riskiest_connection": riskiest(conns),
        "journeys": instances,
        "journeys_requested": int(n),
        "overall": overall(instances, requested=n,
                           n_interchanges=len(buffers)),
        "thin_record_policy": {
            "minimum_journeys_to_judge": 3,
            "statuses": [STATUS_COMPLETE, STATUS_PARTIAL, STATUS_THIN,
                         STATUS_NONE],
            "window_days": int(config.RECENT_DAYS),
            "note": (
                f"the index retains {config.RECENT_DAYS} collection days. A "
                f"journey whose legs are not all daily services cannot reach "
                f"{JOURNEYS_DEFAULT} comparable instances inside it; that is "
                f"reported as a thin record with its own counts, never padded "
                f"and never hidden."),
        },
        "evidence_note": (
            "This is historical reconstruction, not live prediction. It "
            "answers whether this itinerary would have worked on the last few "
            "comparable journeys — and nothing here is derived from weather."),
    }
