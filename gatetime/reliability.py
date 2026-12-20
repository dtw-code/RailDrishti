"""Feature 2 + feature 4 — recent observed reliability, beside historical risk.

Two kinds of evidence about the same train, kept apart on purpose:

**Recent** is an OBSERVATION over a handful of journeys. "3 of 4 trips met your
deadline" is a count, and it is reported as the string `"3 of 4"` precisely so
nobody reads four journeys as a 75% probability. It is available for any train
with recent records — nationwide.

**Historical** is the frozen Tier 1 engine: hundreds of runs, a smoothed
exceedance rate, validated on this corridor and nowhere else (PLAN.md 9c/9d).
It is offered only where that validation reaches, and its absence never
suppresses the recent block.

They are never blended. There is no composite score, no weighting, no tuned
index — the brief forbids an unvalidated weighted formula and the project's own
validation record is the reason why. Where the two disagree, both are shown and
the disagreement is named, because a train whose long record is good and whose
last four trips were bad is exactly the case a traveller needs to see.

The recommendation rule is deliberately dull and stated in the response:

    Among trains that met the deadline on at least `MIN_MET` of the trips
    considered, recommend the one with the largest median buffer. If none
    reaches that bar, recommend nothing and say so.

Nothing here reads weather. A fog warning is attached by the context layer and
cannot reach a number — CLAUDE.md's rule, asserted in the U2 checkpoint.
"""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd

from . import config
from . import recent as recentmod
from . import tier1
from .schedule import rebase_leg

# How many of the trips considered must have met the deadline before a train is
# recommendable. 3 of 4 with the default window. Not tuned: it is the "clear
# majority of a small sample" bar, chosen before looking at any outcome, and it
# is reported with every response so a reader can disagree with it.
MIN_MET = 3

# How a train with fewer than `n` completed trips in the window is handled.
# Settled at U3: a thin record is reported as thin and kept in the list, never
# padded, never scored as if the missing trips had been failures, and never
# hidden. Only the recommendation itself requires MIN_MET completed trips.
STATUS_COMPLETE = "complete_recent_record"
STATUS_PARTIAL = "partial_recent_record"
STATUS_THIN = "thin_recent_record"
STATUS_NONE = "no_recent_record"

TRIPS_DEFAULT = 4

# Another train due within this many minutes of the recommended one is shown
# as an alternative. A window about the traveller's arrival, not a margin in a
# score -- there is no score to take a margin of.
ALTERNATIVE_WINDOW_MIN = 30


def _median(values) -> float | None:
    vals = [v for v in values if v is not None and not pd.isna(v)]
    return None if not vals else round(float(np.median(vals)), 1)


# --------------------------------------------------------------------------
# recent — observed, counted, never modelled
# --------------------------------------------------------------------------

def recent_block(runs: pd.DataFrame, slack_min: float,
                 n: int = TRIPS_DEFAULT,
                 as_of: pd.Timestamp | None = None) -> dict:
    """One train's recent trips on this pair, against this deadline.

    `runs` is `recent.eligible_trains` filtered to one train: one row per run,
    carrying the arrival at the TRAVELLER's destination rather than the final
    stop's.
    """
    r = runs.sort_values("start_date", ascending=False)

    arrived = r["dest_actual_arrival"].notna() & r["dest_arrival_delay_min"].notna()
    status_ok = r["status"].astype(str) == recentmod.STATUS_COMPLETED
    before = pd.Series(True, index=r.index)
    if as_of is not None:
        cat = pd.to_datetime(r["dest_actual_arrival"])
        boundary = pd.Timestamp(as_of)
        if boundary.tzinfo is None and getattr(cat.dt, "tz", None) is not None:
            boundary = boundary.tz_localize(cat.dt.tz)
        before = cat < boundary
    usable = arrived & status_ok & before

    excluded = {k: 0 for k in ("cancelled", "partially_cancelled", "diverted",
                               "incomplete", "not_started", "no_record",
                               "in_flight")}
    for st, count in (r.loc[~usable, "status"].astype(str)
                      .value_counts().items()):
        if st == recentmod.STATUS_COMPLETED:
            continue
        excluded[str(st)] = excluded.get(str(st), 0) + int(count)
    excluded["no_record"] += int((status_ok & ~arrived).sum())
    excluded["in_flight"] += int((status_ok & arrived & ~before).sum())

    taken = r[usable].head(n)
    delays = [float(x) for x in taken["dest_arrival_delay_min"]]
    met = [d <= slack_min for d in delays]
    median = _median(delays)

    trips = [{"start_date": str(t.start_date),
              "delay_min": round(float(t.dest_arrival_delay_min), 1),
              "arrived_at": pd.Timestamp(t.dest_actual_arrival).isoformat(),
              "met": bool(float(t.dest_arrival_delay_min) <= slack_min),
              "outcome": recentmod.STATUS_COMPLETED}
             for t in taken.itertuples()]

    considered = len(taken)
    if considered == 0:
        status = STATUS_NONE
        why = ("no completed trip of this train is in the index window, so "
               "there is nothing recent to report")
    elif considered < MIN_MET:
        status = STATUS_THIN
        why = (f"only {considered} completed trip"
               f"{'s' if considered != 1 else ''} of this train are in the "
               f"window — too few to recommend on, so the counts below are "
               f"shown for information")
    elif considered < n:
        status = STATUS_PARTIAL
        why = None
    else:
        status = STATUS_COMPLETE
        why = None

    return {
        "data_status": status,
        # The gate is stated in the response, not left to the reader to infer
        # from a count. A train is recommendable only on at least MIN_MET
        # completed trips; everything else is still listed, with its own
        # numbers, in the search results.
        "recommendable": bool(considered >= MIN_MET),
        "data_note": why,
        "trips_considered": considered,
        "trips_requested": int(n),
        "met_deadline": int(sum(met)),
        # A STRING, by contract rule 2: four journeys are a count, not a
        # probability, and a float here would invite a reader to treat them as
        # one.
        "observed_success_rate": (f"{int(sum(met))} of {considered}"
                                  if considered else "no completed trips"),
        "median_delay_min": median,
        "worst_delay_min": (None if not delays else round(max(delays), 1)),
        "best_delay_min": (None if not delays else round(min(delays), 1)),
        "buffer_min": (None if median is None
                       else round(slack_min - median, 1)),
        "trips": trips,
        "excluded": {k: v for k, v in excluded.items()},
        "excluded_total": int(sum(excluded.values())),
        "runs_searched": int(len(r)),
        "basis": ("the most recent COMPLETED trips, not the last "
                  f"{n} calendar days"),
        "window_days": int(config.RECENT_DAYS),
        "window_note": (
            f"the index retains {config.RECENT_DAYS} collection days, so a "
            f"service running less often than about every "
            f"{config.RECENT_DAYS / TRIPS_DEFAULT:.1f} days cannot reach "
            f"{TRIPS_DEFAULT} completed trips in it"),
    }


# --------------------------------------------------------------------------
# historical — the frozen engine, inside its validated coverage only
# --------------------------------------------------------------------------

def historical_block(store, train_number: str, dest_code: str,
                     slack_min: float) -> dict:
    """Tier 1 as it stands. Not re-derived, not adjusted, not blended."""
    if store is None:
        return {"available": False, "n_runs": 0, "p_miss": None,
                "coverage": "no_historical_engine_loaded",
                "note": "the longer history is not available here"}
    dist = store.get(train_number, dest_code)
    risk = tier1.deadline_risk(dist, slack_min)
    verdict, reason = tier1.verdict(risk["p_miss"], dist, risk["status"])
    available = dist.n_runs > 0
    return {
        "available": bool(available),
        "engine": "tier1",
        "n_runs": int(dist.n_runs),
        "status": risk["status"],
        "p_miss": risk["p_miss"],
        "median_delay": dist.median,
        "p90_delay": dist.p90,
        "range_low": dist.quantiles.get(0.1),
        "range_high": dist.quantiles.get(0.9),
        "cancel_rate": dist.cancel_rate,
        "verdict": verdict,
        "reason": reason,
        "coverage": ("validated_corridor" if available
                     else "outside_validated_history"),
        "note": (None if available else
                 "this train and destination are outside the history the "
                 "Tier 1 engine was validated on, so no probability is "
                 "offered; the recent block above is unaffected"),
    }


def disagreement(recent_b: dict, hist_b: dict) -> dict | None:
    """Name it when the two kinds of evidence point different ways.

    Not a score and not a tie-break: a sentence, so a reader can see that a
    train with a good long record has had a bad fortnight, or the reverse.
    """
    if not hist_b.get("available") or hist_b.get("p_miss") is None:
        return None
    n = recent_b["trips_considered"]
    if not n:
        return None
    missed = n - recent_b["met_deadline"]
    recent_bad = missed > n / 2
    hist_bad = hist_b["p_miss"] > 0.35
    if recent_bad == hist_bad:
        return None
    return {
        "kind": "recent_worse_than_history" if recent_bad
        else "recent_better_than_history",
        "message": (
            f"Recently it missed this deadline on {missed} of {n} trips, while "
            f"its longer record misses it about {hist_b['p_miss']:.0%} of the "
            f"time."
            if recent_bad else
            f"Recently it met this deadline on {recent_b['met_deadline']} of "
            f"{n} trips, while its longer record misses it about "
            f"{hist_b['p_miss']:.0%} of the time."),
        "note": ("Few recent trips and many historical ones are not the same "
                 "kind of evidence; neither overrides the other here."),
    }


# --------------------------------------------------------------------------
# the search
# --------------------------------------------------------------------------

def assess(stops: pd.DataFrame, origin: str, dest: str,
           journey_date: dt.date, deadline: pd.Timestamp,
           last_mile_min: int = 0, n: int = TRIPS_DEFAULT,
           as_of: pd.Timestamp | None = None,
           t1_store=None, master=None) -> dict:
    """Every eligible direct train for this pair, scored both ways."""
    runs = recentmod.eligible_trains(stops, origin, dest)
    origin = str(origin).strip().upper()
    dest = str(dest).strip().upper()
    if runs.empty:
        return {
            "from": origin, "to": dest, "trains": [],
            "recommendation": {"train_number": None,
                               "reason": "no direct trains found"},
            "message": (f"We have no record of a train running from {origin} "
                        f"to {dest} on any of the last "
                        f"{config.RECENT_DAYS} days. A service that runs only "
                        "once or twice a week may simply not have run in that "
                        "time. Try a nearby bigger station, or check whether "
                        "the journey needs a change of train."),
        }

    latest = (runs.sort_values(["train_number", "start_date"])
                  .drop_duplicates(subset="train_number", keep="last"))

    out = []
    for row in latest.itertuples():
        mine = runs[runs["train_number"] == row.train_number]
        dep, sched, anchor_note = rebase_leg(row.sched_departure,
                                             row.sched_arrival, journey_date)
        slack = tier1.minutes_of_slack(sched, deadline, last_mile_min)
        leg_min = (None if dep is None
                   else round((sched - dep).total_seconds() / 60, 1))
        train_warnings = []
        if anchor_note:
            train_warnings.append({
                "code": "schedule_anchor", "kind": "data_status",
                "severity": "info", "location": origin,
                "source": "RailDrishti recent index", "observed_at": None,
                "message": ("This stop records no scheduled departure, so the "
                            "timing is anchored on the arrival instead."),
                "detail": {"anchor": anchor_note}})
        rec = recent_block(mine, slack, n=n, as_of=as_of)
        hist = historical_block(t1_store, str(row.train_number), dest, slack)
        out.append({
            "train_number": str(row.train_number),
            "train_name": str(row.train_name),
            "category": (None if pd.isna(row.category) else str(row.category)),
            "origin_code": origin,
            "dest_code": dest,
            "dest_name": master.name(dest) if master is not None else None,
            "sched_arrival": sched.isoformat(),
            "sched_departure": None if dep is None else dep.isoformat(),
            "leg_duration_min": leg_min,
            "slack_min": round(slack, 1),
            "recent": rec,
            "historical": hist,
            "disagreement": disagreement(rec, hist),
            "warnings": train_warnings,
            "context_refs": [],
        })

    # Rank by the recent evidence, which is the feature's own subject: most
    # deadlines met, then the largest median buffer. Trains with no completed
    # trip sort last rather than being hidden.
    def sort_key(t):
        r = t["recent"]
        return (-(r["met_deadline"]),
                -(r["buffer_min"] if r["buffer_min"] is not None else -1e9))
    out.sort(key=sort_key)

    eligible = [t for t in out
                if t["recent"]["met_deadline"] >= min(MIN_MET,
                                                      t["recent"]["trips_considered"])
                and t["recent"]["trips_considered"] >= MIN_MET
                and t["recent"]["buffer_min"] is not None]
    pick = max(eligible, key=lambda t: t["recent"]["buffer_min"], default=None)

    rule = (f"Among trains that met the deadline on at least {MIN_MET} of the "
            f"trips considered, recommend the one with the largest median "
            f"buffer. No weighting and no composite score.")
    if pick is None:
        thin = [t["train_number"] for t in out
                if not t["recent"]["recommendable"]]
        recommendation = {
            "train_number": None,
            "rule": rule,
            # Two very different situations read the same in a bare "none
            # recommended": every train performed badly, or no train has
            # enough record to judge. The traveller needs to know which.
            "reason": (
                f"No train kept this deadline on at least {MIN_MET} of the "
                f"recent trips we could check, so we are not recommending "
                f"one. "
                + (f"{len(thin)} of the {len(out)} trains below have made "
                   f"fewer than {MIN_MET} trips we could check. That is a gap "
                   f"in what we know, not a bad result. "
                   if thin else "")
                + "The list below is ordered by recent performance."),
            "insufficient_record": thin,
        }
    else:
        # Alternatives are judged by ARRIVAL TIME, not by a margin in the
        # score. Two trains due at the same minute are alternatives to each
        # other whatever their buffers differ by, and a reader comparing "3 of
        # 3" against "4 of 4" on the same arrival should be shown both rather
        # than having one picked for them by an 11-minute difference.
        pick_arr = pd.Timestamp(pick["sched_arrival"])
        tied = [t["train_number"] for t in eligible
                if t is not pick
                and abs((pd.Timestamp(t["sched_arrival"]) - pick_arr)
                        .total_seconds()) <= ALTERNATIVE_WINDOW_MIN * 60]
        recommendation = {
            "train_number": pick["train_number"],
            "train_name": pick["train_name"],
            "rule": rule,
            # The arrival time is part of the reason, not a detail: the rule
            # maximises buffer, so it will happily prefer a train that gets in
            # the previous afternoon. That is a real answer to "which is
            # safest", and the traveller has to be able to see the cost of it.
            "sched_arrival": pick["sched_arrival"],
            "reason": (f"{pick['recent']['observed_success_rate']} recent "
                       f"trips met your deadline, with a median buffer of "
                       f"{pick['recent']['buffer_min']:.0f} minutes. "
                       f"It is due at {pick['sched_arrival'][11:16]} on "
                       f"{pick['sched_arrival'][:10]}."),
            "close_alternatives": tied,
            "alternatives_note": (f"other recommendable trains due within "
                                  f"{ALTERNATIVE_WINDOW_MIN} minutes"),
        }

    return {
        "from": origin, "to": dest,
        "trains": out,
        "trains_found": len(out),
        "recommendation": recommendation,
        "evidence_note": ("Recent reliability is an observed count over a few "
                          "journeys. Historical risk is a validated rate over "
                          "many. They are reported separately and never "
                          "combined."),
    }
