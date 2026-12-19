"""Recent completed journeys, nationwide — the U1 data foundation.

The whole upgrade rests on one measured fact: the Hugging Face daily files are
NATIONWIDE and STATION-LEVEL. One ~1.5 MB Parquet holds every reporting stop of
~7,900 trains with scheduled and actual arrival AND departure times, per-stop
delay minutes, reporting flags, and a status that separates `completed`,
`cancelled`, `partially_cancelled`, `diverted`, `incomplete` and `not_started`.

So features 1, 2 and 5 need no metered API at all. RailRadar's
`/v1/trains/{n}/live?date=` does not document an `actualArrival` or an arrival
delay per stop, and reaches back only 30 days; this reaches back further and
carries both. That is why it is the primary source and RailRadar is a
gap-filler.

**The file for date D holds the runs that FINISHED on D.** Measured: the
2026-12-17 file carries `start_date` 12-14 … 12-17, and train 12229 appears in
it exactly once with `start_date` 2026-12-16, because it leaves Lucknow at night
and reaches Delhi next morning. Four consecutive files gave four consecutive
runs, one each. So a run belongs to exactly one collection-day file, and "the
four most recent completed trips" of a daily train needs four files — not four
calendar days, and not one file.

The leak-free rule from CLAUDE.md is enforced here and asserted in the
checkpoint: a journey counts as known only once it has ACTUALLY COMPLETED —
`status == "completed"` AND a recorded arrival at its final stop AND that
arrival before the knowledge boundary. Never a filter on start date. That
defect has been found twice in this project, once in each tier.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import pandas as pd

from . import config
from .weather import FetchRefused, fetching_allowed

SUBDIR = "recent"

# Every column the new features use. `run_quality` is kept because it is the
# dataset author's own completeness measure, and completeness is something this
# upgrade reports rather than hides.
COLUMNS = [
    "train_number", "train_name", "category", "start_date", "status", "seq",
    "station_code", "scheduled_arrival", "scheduled_departure",
    "actual_arrival", "actual_departure", "arrival_reported",
    "departure_reported", "arrival_delay_min", "departure_delay_min",
    "run_quality",
]

KEY = ["train_number", "start_date"]

# What one run of an origin->destination pair looks like. The destination's own
# arrival is carried, not the final stop's.
PAIR_COLUMNS = KEY + [
    "train_name", "category", "status", "origin_code", "dest_code",
    "origin_seq", "dest_seq", "sched_departure", "sched_arrival",
    "origin_departure_delay", "dest_actual_arrival", "dest_arrival_delay_min",
    "dest_arrival_reported",
    # Added at U5 for connecting journeys. The recommender needs the origin's
    # DELAY; a connection needs the origin's TIMESTAMP -- the moment the
    # outgoing train actually left the interchange is one half of every
    # transfer comparison, and a delay in minutes cannot be compared against an
    # incoming arrival without reconstructing it. Additive: no v2 route reads
    # this frame, and `reliability.recent_block` ignores the new columns.
    "origin_actual_departure", "origin_sched_arrival",
    "origin_departure_reported",
]

STATUS_COMPLETED = "completed"
# Outcomes that are NOT a late train and must never be averaged with one.
STATUS_EXCLUDED = ("cancelled", "partially_cancelled", "diverted",
                   "incomplete", "not_started")

_DAY_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})\.parquet$")


# --------------------------------------------------------------------------
# the Hugging Face side — build only, never the request path
# --------------------------------------------------------------------------

def available_days() -> list[dt.date]:
    """Collection days present on the dataset's `main` branch, oldest first.

    Enumerated rather than guessed: the daily series has a real gap
    (2026-10-25 -> 2026-10-28) and guessing filenames would 404 across it.
    """
    if not fetching_allowed():
        raise FetchRefused(
            "listing the dataset needs the network, which is disabled here.")
    from huggingface_hub import list_repo_files

    days = []
    for f in list_repo_files(config.HF_REPO, repo_type="dataset"):
        if f.startswith(config.HF_DAILY_PREFIX) and f.endswith(".parquet"):
            m = _DAY_RE.search(f)
            if m:
                days.append(dt.date(*(int(g) for g in m.groups())))
    return sorted(days)


def _remote_name(day: dt.date) -> str:
    return f"{config.HF_DAILY_PREFIX}{day.year}/{day.month:02d}/{day.isoformat()}.parquet"


def fetch_day(day: dt.date) -> pd.DataFrame:
    """One collection day, narrowed to the columns the new features use."""
    if not fetching_allowed():
        raise FetchRefused(
            f"the {day} collection file is absent locally and fetching is "
            f"disabled here. Build the index with a build script.")
    from huggingface_hub import hf_hub_download

    local = hf_hub_download(config.HF_REPO, _remote_name(day),
                            repo_type="dataset")
    df = pd.read_parquet(local, columns=COLUMNS)
    df["start_date"] = pd.to_datetime(df["start_date"]).dt.date
    df["station_code"] = df["station_code"].astype(str).str.upper()
    df["train_number"] = df["train_number"].astype(str)
    return df


# --------------------------------------------------------------------------
# the artefact — one file per collection day
# --------------------------------------------------------------------------
#
# Partitioned by day on purpose. A three-day performance report then reads
# three files, not a ten-day blob, which is what keeps the Lambda's 15 s
# timeout reachable. It is also incrementally buildable: a later build adds
# tomorrow's file and deletes the oldest, instead of rewriting everything.

def directory(data_dir: Path | None = None) -> Path:
    return (data_dir or config.DATA) / SUBDIR


def day_path(day: dt.date, data_dir: Path | None = None) -> Path:
    return directory(data_dir) / f"{day.isoformat()}.parquet"


def local_days(data_dir: Path | None = None) -> list[dt.date]:
    d = directory(data_dir)
    if not d.exists():
        return []
    days = []
    for p in d.glob("*.parquet"):
        m = _DAY_RE.search(p.name)
        if m:
            days.append(dt.date(*(int(g) for g in m.groups())))
    return sorted(days)


def build_index(days: list[dt.date] | None = None,
                n_days: int | None = None,
                data_dir: Path | None = None,
                force: bool = False) -> dict:
    """Write one narrowed Parquet per collection day. Build-time only."""
    if days is None:
        found = available_days()
        days = found[-(n_days or config.RECENT_DAYS):]
    out = directory(data_dir)
    out.mkdir(parents=True, exist_ok=True)
    report = {"days": [], "skipped": [], "bytes": 0, "rows": 0}
    for day in days:
        p = day_path(day, data_dir)
        if p.exists() and not force:
            report["skipped"].append(day.isoformat())
        else:
            df = fetch_day(day)
            df.to_parquet(p, index=False)
            report["days"].append(day.isoformat())
        size = p.stat().st_size
        report["bytes"] += size
        report["rows"] += len(pd.read_parquet(p, columns=["seq"]))
    report["files"] = len(days)
    return report


def _days_to_read(days, n_days, data_dir):
    have = local_days(data_dir)
    if not have:
        raise FileNotFoundError(
            f"{directory(data_dir)} holds no collection files. Build the index "
            f"with scripts/29_checkpoint_U1.py.")
    return have[-(n_days or config.RECENT_DAYS):] if days is None else days


def _read_filtered(days, filters, data_dir) -> pd.DataFrame:
    """Read the index with the predicate pushed into the Parquet reader.

    **Why the request path never calls `load_days`.** Concatenating ten
    collection files is 1.56 million stop rows and MEASURED at 16.3 seconds on
    a developer machine -- past the Lambda function's whole 15 second timeout,
    to answer a question about one train or one pair of stations. Pushing the
    predicate down reads the same files and materialises only the rows that can
    possibly matter, which U2 measures at a fraction of a second.
    """
    frames = []
    for day in days:
        path = day_path(day, data_dir)
        if not path.exists():
            continue
        df = pd.read_parquet(path, filters=filters)
        if len(df):
            df["collection_day"] = day
            frames.append(df)
    if not frames:
        return pd.DataFrame(columns=COLUMNS + ["collection_day"])
    out = pd.concat(frames, ignore_index=True)
    out["start_date"] = pd.to_datetime(out["start_date"]).dt.date
    return out


def load_for_train(train_number: str, days: list[dt.date] | None = None,
                   n_days: int | None = None,
                   data_dir: Path | None = None) -> pd.DataFrame:
    """Every recent stop of ONE train. What the performance report reads."""
    return _read_filtered(_days_to_read(days, n_days, data_dir),
                          [("train_number", "==", str(train_number))],
                          data_dir)


def load_for_pair(origin: str, dest: str, days: list[dt.date] | None = None,
                  n_days: int | None = None,
                  data_dir: Path | None = None) -> pd.DataFrame:
    """Stops at two stations only. What the recommender reads.

    Enough for `eligible_trains`, which needs each run's row at the origin and
    its row at the destination and nothing in between.
    """
    codes = [str(origin).strip().upper(), str(dest).strip().upper()]
    return _read_filtered(_days_to_read(days, n_days, data_dir),
                          [("station_code", "in", codes)], data_dir)


def load_for_trains_at(train_numbers, codes, days: list[dt.date] | None = None,
                       n_days: int | None = None,
                       data_dir: Path | None = None) -> pd.DataFrame:
    """Named trains, at named stations only. What a connecting journey reads.

    A four-leg itinerary needs four trains at five stations. Four separate
    `load_for_pair` calls would read every collection file four times; both
    predicates pushed down together read each file ONCE and materialise at most
    a few hundred rows. pyarrow conjoins a list of filter tuples with AND, so
    `train_number in [<=4] AND station_code in [<=5]` is one predicate.

    Both lists are required and both are narrow. Passing an empty list would
    push down a predicate that matches nothing, which is a silent empty result
    rather than an error, so it is refused here instead.
    """
    trains = [str(t).strip().upper() for t in train_numbers if str(t).strip()]
    stns = [str(c).strip().upper() for c in codes if str(c).strip()]
    if not trains or not stns:
        raise ValueError(
            "load_for_trains_at needs at least one train and one station; an "
            "empty list pushes down a predicate that matches nothing.")
    return _read_filtered(_days_to_read(days, n_days, data_dir),
                          [("train_number", "in", sorted(set(trains))),
                           ("station_code", "in", sorted(set(stns)))],
                          data_dir)


def load_days(days: list[dt.date] | None = None,
              n_days: int | None = None,
              data_dir: Path | None = None) -> pd.DataFrame:
    """Read the index back. `n_days` takes the most recent collection days."""
    days = _days_to_read(days, n_days, data_dir)
    frames = []
    for day in days:
        p = day_path(day, data_dir)
        if p.exists():
            df = pd.read_parquet(p)
            df["collection_day"] = day
            frames.append(df)
    if not frames:
        raise FileNotFoundError(f"none of {days} is present in the index")
    out = pd.concat(frames, ignore_index=True)
    out["start_date"] = pd.to_datetime(out["start_date"]).dt.date
    return out


# --------------------------------------------------------------------------
# trips
# --------------------------------------------------------------------------

def _final_stop(stops: pd.DataFrame) -> pd.DataFrame:
    """The last stop of each run, by sequence — as a WHOLE ROW.

    Not `groupby().last()`. That takes the last NON-NULL value of each column
    independently, so a run whose final station never reported would be handed
    an earlier station's `actual_arrival` and that station's delay, and the
    journey would be scored as completed on evidence from the middle of the
    route. Found by U1.3's constructed case, which is exactly what it is for.
    `drop_duplicates(keep="last")` keeps the row, nulls included.
    """
    return (stops.sort_values(KEY + ["seq"])
                 .drop_duplicates(subset=KEY, keep="last")
                 .reset_index(drop=True))


def trips(stops: pd.DataFrame, as_of: pd.Timestamp | None = None) -> pd.DataFrame:
    """One row per run, with its outcome — completed or otherwise.

    `completed` is the leak-free definition, not the dataset's `status` alone:
    the status says what the railway called the run, and the recorded arrival
    says whether its outcome actually existed yet. Both are required, and the
    arrival must precede the knowledge boundary.
    """
    if stops.empty:
        return pd.DataFrame(columns=KEY + [
            "train_name", "category", "status", "dest_code", "n_stops",
            "final_delay_min", "completed_at", "completed", "outcome"])

    last = _final_stop(stops)
    g = stops.groupby(KEY, as_index=False).agg(
        n_stops=("seq", "size"),
        seq_min=("seq", "min"),
        seq_max=("seq", "max"),
        reported_arrivals=("actual_arrival", "count"),
    )
    out = last[KEY + ["train_name", "category", "status", "station_code",
                      "actual_arrival", "arrival_delay_min",
                      "scheduled_arrival", "run_quality"]].merge(g, on=KEY)
    out = out.rename(columns={"station_code": "dest_code",
                              "arrival_delay_min": "final_delay_min",
                              "actual_arrival": "completed_at",
                              "scheduled_arrival": "final_sched_arrival"})

    arrived = out["completed_at"].notna() & out["final_delay_min"].notna()
    status_ok = out["status"].astype(str) == STATUS_COMPLETED
    before_cutoff = pd.Series(True, index=out.index)
    if as_of is not None:
        cat = pd.to_datetime(out["completed_at"])
        boundary = pd.Timestamp(as_of)
        if boundary.tzinfo is None and getattr(cat.dt, "tz", None) is not None:
            boundary = boundary.tz_localize(cat.dt.tz)
        before_cutoff = cat < boundary
    out["completed"] = arrived & status_ok & before_cutoff

    out["outcome"] = out["status"].astype(str)
    out.loc[out["completed"], "outcome"] = STATUS_COMPLETED
    # A run the railway called completed but that has no recorded arrival is
    # not a completed trip we can measure — it is a missing record, and the
    # brief asks for those to be shown separately rather than silently dropped.
    out.loc[status_ok & ~arrived, "outcome"] = "no_record"
    out.loc[status_ok & arrived & ~before_cutoff, "outcome"] = "in_flight"
    return out.sort_values(["start_date", "train_number"]).reset_index(drop=True)


def recent_trips(stops: pd.DataFrame, train_number: str, n: int = 4,
                 dest_code: str | None = None,
                 as_of: pd.Timestamp | None = None,
                 trips_frame: pd.DataFrame | None = None) -> dict:
    """The `n` most recent COMPLETED trips of one train, plus what was excluded.

    Deliberately "most recent completed", not "the last n calendar days": a
    train that did not run, was cancelled or has no recorded arrival contributes
    an excluded row and the search continues further back. The excluded counts
    are returned, never folded into the n.

    The train is selected BEFORE outcomes are computed, so the cost is one
    train's runs and not the nation's. Scoring a dozen candidate trains in one
    request otherwise means a dozen nationwide group-bys, which is the
    difference between a fast endpoint and a 15-second timeout. Callers that
    already hold a `trips()` frame pass it as `trips_frame` and pay nothing
    twice.
    """
    if trips_frame is not None:
        t = trips_frame
    else:
        sel = stops[stops["train_number"].astype(str) == str(train_number)]
        t = trips(sel, as_of=as_of)
    t = t[t["train_number"].astype(str) == str(train_number)]
    if dest_code:
        t = t[t["dest_code"] == str(dest_code).strip().upper()]
    t = t.sort_values("start_date", ascending=False)

    done = t[t["completed"]].head(n)
    excluded = {k: 0 for k in ("cancelled", "partially_cancelled", "diverted",
                               "incomplete", "not_started", "no_record",
                               "in_flight")}
    for outcome, count in t[~t["completed"]]["outcome"].value_counts().items():
        excluded[str(outcome)] = int(count)
    return {
        "train_number": str(train_number),
        "trips": done.reset_index(drop=True),
        "trips_considered": int(len(done)),
        "trips_requested": int(n),
        "excluded": excluded,
        "days_searched": int(t["start_date"].nunique()),
    }


def stop_sequence(stops: pd.DataFrame, train_number: str,
                  start_date: dt.date) -> pd.DataFrame:
    """Every stop of one run, in order. The input to feature 1's report.

    `start_date` is compared as the `datetime.date` the loader already produced.
    Converting the whole column with `pd.to_datetime(...).dt.date` on every call
    costs a full pass over the nationwide frame — unnoticeable once and ruinous
    in a loop over a route's worth of runs.
    """
    want = pd.Timestamp(start_date).date()
    sel = stops[(stops["train_number"].astype(str) == str(train_number))
                & (stops["start_date"] == want)]
    return sel.sort_values("seq").reset_index(drop=True)


def by_train(stops: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Split the index once, by train, for callers that read many runs.

    One group-by beats N full scans. The API path uses this to assemble a
    report without touching the rest of the nation.
    """
    return {str(k): v.sort_values(["start_date", "seq"])
            for k, v in stops.groupby(stops["train_number"].astype(str))}


# --------------------------------------------------------------------------
# discovery — eligible direct trains between an arbitrary station pair
# --------------------------------------------------------------------------
#
# Derived from the index, so it costs no quota. It answers "which trains have
# actually run this pair recently", which is a stronger claim than a timetable
# lookup. Its blind spot is a service that did not run inside the window at all
# -- that is what RailRadar's /trains/between is held in reserve for.

def eligible_trains(stops: pd.DataFrame, origin: str, dest: str) -> pd.DataFrame:
    """Trains whose recent runs call at `origin` and later at `dest`."""
    origin = str(origin).strip().upper()
    dest = str(dest).strip().upper()
    sel = stops[stops["station_code"].isin([origin, dest])]
    if sel.empty:
        return pd.DataFrame(columns=PAIR_COLUMNS)

    # keep="first" on whole rows, not groupby().first(): the same NaN-skipping
    # trap _final_stop documents. A station called at twice on one run must
    # contribute one row, not a column-wise blend of two.
    o = (sel[sel["station_code"] == origin].sort_values(KEY + ["seq"])
         .drop_duplicates(subset=KEY, keep="first"))
    d = (sel[sel["station_code"] == dest].sort_values(KEY + ["seq"])
         .drop_duplicates(subset=KEY, keep="first"))
    j = o.merge(d, on=KEY, suffixes=("_org", "_dst"))
    j = j[j["seq_dst"] > j["seq_org"]]
    if j.empty:
        return pd.DataFrame(columns=PAIR_COLUMNS)

    out = j.rename(columns={
        "train_name_org": "train_name", "category_org": "category",
        "status_org": "status",
        "station_code_org": "origin_code", "station_code_dst": "dest_code",
        "seq_org": "origin_seq", "seq_dst": "dest_seq",
        "scheduled_departure_org": "sched_departure",
        "scheduled_arrival_dst": "sched_arrival",
        "departure_delay_min_org": "origin_departure_delay",
        # U5: the outgoing side of a transfer.
        "actual_departure_org": "origin_actual_departure",
        "scheduled_arrival_org": "origin_sched_arrival",
        "departure_reported_org": "origin_departure_reported",
        # The delay that decides a deadline is the one at the TRAVELLER's
        # destination, which is often mid-route. Carrying the final stop's
        # delay instead would answer a question about a city they are not
        # getting off in.
        "actual_arrival_dst": "dest_actual_arrival",
        "arrival_delay_min_dst": "dest_arrival_delay_min",
        "arrival_reported_dst": "dest_arrival_reported",
    })
    return (out[PAIR_COLUMNS]
            .sort_values(["train_number", "start_date"])
            .reset_index(drop=True))


def pair_timetable(stops: pd.DataFrame, origin: str, dest: str) -> pd.DataFrame:
    """One row per train for a pair: its most recent scheduled pattern.

    The same `sort_values().groupby().last()` shape `api.engine.build_timetable`
    uses for the corridor, so the two tables mean the same thing.
    """
    runs = eligible_trains(stops, origin, dest)
    if runs.empty:
        return runs
    latest = (runs.sort_values(["train_number", "start_date"])
                  .drop_duplicates(subset="train_number", keep="last"))
    return latest.reset_index(drop=True)
