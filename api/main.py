"""RailDrishti HTTP surface -- API contract v2.

Local-first by design: the same ASGI app runs under `uvicorn api.main:app` and,
via Mangum, inside Lambda behind API Gateway (checkpoints A2/A3). There is no
AWS-specific code here; nothing in this file knows where it is running.

Both prediction engines are frozen. This layer validates input, calls them, and
assembles the v2 envelope. It never computes or adjusts a probability.
"""

from __future__ import annotations

import os
import re
from datetime import date, datetime
from typing import Any

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from gatetime import cachestore, config, context as ctxmod, tier1, tier2
from gatetime import warnings as W

from . import engine
from . import v3

app = FastAPI(title="RailDrishti", version=engine.CONTRACT_VERSION,
              description="Train delay risk against a personal deadline.")

# A3 needs this to be set at the API, not patched into the frontend.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o for o in os.environ.get(
        "GATETIME_ALLOWED_ORIGINS", "*").split(",") if o],
    allow_methods=["GET"],
    allow_headers=["*"],
)

# U6 Finding B. A warm container used to serve whatever it hydrated at cold
# start until Lambda recycled it, because nothing on the request path ever
# asked S3 whether the dataset had moved. This middleware is that question,
# and it is cheap by construction:
#
#   - it is TTL-gated inside `artefacts.check_and_refresh`, so at most one
#     small S3 GET per container per GATETIME_VERSION_CHECK_SECONDS (300);
#   - between checks it does nothing at all, not even a clock comparison the
#     route can feel;
#   - it never raises. A refresh that fails for any reason leaves the previous
#     validated dataset serving, which is the whole design.
#
# `/health` is excluded deliberately: contract v2 requires it to answer without
# loading the engines or touching the network, and a version check is network.
_NO_REFRESH_PATHS = {"/health", "/docs", "/openapi.json", "/redoc"}


@app.middleware("http")
async def _artefact_freshness(request, call_next):
    if (request.method == "GET"
            and request.url.path not in _NO_REFRESH_PATHS):
        try:
            engine.refresh_if_stale()
        except Exception:                                  # noqa: BLE001
            # Serving yesterday's validated data beats failing the request.
            pass
    return await call_next(request)


# One process-wide STORE, shared across warm invocations, plus a per-request
# view of it. A4 made both changes at once because they are the same change:
# the store is shared (that is the point of a warm container) while the
# counters are per request, so two identical requests to the same container now
# return identical envelopes. Before this, `hits` counted from container start
# and the byte-identical comparison had to exclude the cache block entirely.
# GATETIME_CACHE_TABLE picks DynamoDB; absent, this is in-process.
CACHE = cachestore.build()


# Contract v3 routes, mounted beside the frozen v2 ones. They declare their own
# contract_version in every response, so a v2 client reading "2.0" from
# /search is unaffected by their presence. See api/v3.py.
app.include_router(v3.router)


# --------------------------------------------------------------------------
# validation helpers
# --------------------------------------------------------------------------

# A "+" in a query string means SPACE, so an unencoded offset arrives mangled:
#   deadline=2026-12-20T09:00:00+05:30  ->  "2026-12-20T09:00:00 05:30"
# pandas parses that happily and silently returns 05:30, four and a half hours
# EARLIER than the deadline the traveller typed. Every probability downstream is
# then answering a question nobody asked. Found at A2 by building an API Gateway
# event by hand; the client must percent-encode (an A5 requirement), but a
# deadline that quietly moves is not something to leave to the client.
_MANGLED_OFFSET = re.compile(r"^\d{1,2}:\d{2}$")


def _looks_like_a_mangled_offset(value: str) -> bool:
    """True when the trailing token is an offset whose "+" became a space."""
    parts = value.strip().split()
    if len(parts) < 2 or not _MANGLED_OFFSET.match(parts[-1]):
        return False
    # "2026-12-20 09:00" is legitimate: a date, then a time. The giveaway is a
    # time ALREADY present before the trailing token.
    return any(":" in p for p in parts[:-1])


def _parse_dt(value: str, field: str) -> pd.Timestamp:
    if isinstance(value, str) and _looks_like_a_mangled_offset(value):
        raise HTTPException(
            422,
            f"The {field} ({value!r}) carries a '+' that was not encoded, "
            f"and in a web address a '+' means a space -- so this would "
            f"quietly become a different time. Write the '+' as %2B, or end "
            f"the time with 'Z'.")
    try:
        ts = pd.Timestamp(value)
    except (ValueError, TypeError):
        raise HTTPException(
            422, f"We could not read the {field} ({value!r}). Use something "
                 f"like 2026-12-22T08:30.")
    if ts.tzinfo is None:
        ts = ts.tz_localize(W.IST)
    return ts


def _parse_date(value: str, field: str) -> date:
    try:
        return pd.Timestamp(value).date()
    except (ValueError, TypeError):
        raise HTTPException(
            422, f"We could not read the {field} ({value!r}). Use a date like "
                 f"2026-12-22.")


def _check_station(code: str, allowed: set[str], field: str) -> str:
    code = (code or "").strip().upper()
    if code not in allowed:
        raise HTTPException(
            422,
            f"This page only covers these stations for the {field}: "
            f"{', '.join(sorted(allowed))}. You asked for {code!r}.")
    return code


def _jsonable(value: Any) -> Any:
    """Normalise engine output for JSON.

    The frozen engines use NaN for "no value" (pandas convention). JSON has no
    NaN, and a NaN probability is a trap besides: it compares false to
    everything, including itself, so it propagates silently. We convert it to
    an explicit null at the boundary rather than relying on the framework's
    implicit handling, which has varied between versions. The engines are NOT
    modified -- this is a serialisation rule, documented in the contract.
    """
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if value is pd.NaT:
        return None
    if isinstance(value, float) and value != value:      # NaN
        return None
    return value


def _envelope(tier: int, **extra) -> dict:
    st = engine.load()
    return {"contract_version": engine.CONTRACT_VERSION, "tier": tier,
            "as_of": st["as_of"], "data_version": st["data_version"], **extra}


def _journey_window(sched_arrival: pd.Timestamp,
                    hours_before: int = 10) -> tuple[pd.Timestamp, pd.Timestamp]:
    """The stretch of time a train is actually on the corridor."""
    return (sched_arrival - pd.Timedelta(hours=hours_before), sched_arrival)


# --------------------------------------------------------------------------
# /health -- A2/A3/A6 deployment verification
# --------------------------------------------------------------------------

@app.get("/health")
def health() -> dict:
    """Cheap liveness probe. Must not load the engines or touch the network."""
    art = engine.artefact_path()
    return {
        "status": "ok",
        "contract_version": engine.CONTRACT_VERSION,
        "engines_loaded": engine.ready(),
        "load_mode": engine.mode(),
        "artefact_present": art.exists(),
        "artefact_bytes": art.stat().st_size if art.exists() else None,
        "as_of": str(engine.AS_OF.date()),
        "checked_at": datetime.now(W.IST).isoformat(),
    }


# --------------------------------------------------------------------------
# /search -- Tier 1 advance assessment
# --------------------------------------------------------------------------

@app.get("/search")
def search(
    origin: str = Query(..., alias="from", description="Origin station code"),
    dest: str = Query(..., alias="to", description="Destination station code"),
    journey_date: str = Query(..., alias="date"),
    deadline: str = Query(...),
    last_mile_min: int = Query(0, ge=0, le=600),
    weather: bool = Query(True, description="Include forecast context"),
) -> dict:
    origin = _check_station(origin, config.ORIGIN_STATIONS, "from")
    dest = _check_station(dest, config.DEST_STATIONS, "to")
    jd = _parse_date(journey_date, "date")
    dl = _parse_dt(deadline, "deadline")

    st = engine.load()
    cand = engine.candidates(origin, dest, jd)
    if cand.empty:
        return _envelope(1, deadline=dl.isoformat(), trains=[],
                         context={"warnings": [], "counts": {},
                                  "sources_failed": [], "generated_at": None},
                         message=("We have no record of a train running "
                                  "between these two stations."))

    # --- frozen Tier 1 engine, called exactly as the checkpoint calls it ----
    scored = tier1.assess(st["t1"], cand, dl, last_mile_min=last_mile_min)
    trains = [{k: _jsonable(v) for k, v in rec.items()}
              for rec in scored.to_dict("records")]

    # --- shared context, fetched ONCE for the whole search ------------------
    windows = {str(r.train_number): _journey_window(pd.Timestamp(r.sched_arrival))
               for r in cand.itertuples()}
    span_start = min(w[0] for w in windows.values())
    span_end = max(w[1] for w in windows.values())
    now = datetime.now(W.IST)

    wx = None
    statuses: dict[str, dict] = {}
    if weather:
        try:
            from gatetime import weather as wxmod
            wx = wxmod.load_or_fetch()
            statuses["Open-Meteo"] = {"ok": True, "checked_at": now.isoformat()}
        except Exception as exc:                       # noqa: BLE001
            # Requirement 7: a dead source degrades context, not the prediction.
            statuses["Open-Meteo"] = {"ok": False, "reason": type(exc).__name__,
                                      "checked_at": now.isoformat()}

    rr_remaining = os.environ.get("RAILRADAR_REMAINING")
    statuses["RailRadar"] = {
        "ok": bool(os.environ.get("RAILRADAR_API_KEY")),
        "reason": None if os.environ.get("RAILRADAR_API_KEY") else "no API key",
        "quota_remaining": int(rr_remaining) if rr_remaining else None,
        "checked_at": now.isoformat(),
    }

    bundle = ctxmod.build_shared_context(
        now=pd.Timestamp(now),
        waypoints=list(config.WAYPOINTS),
        window_start=span_start, window_end=span_end,
        cache=CACHE.session(), weather=wx, board=None, api_statuses=statuses,
        fog_expected=bool(wx is not None),
    )

    stations = {tn: set(config.DELHI_APPROACH) | {origin}
                for tn in windows}
    trains = ctxmod.attach_refs(trains, bundle["context"]["warnings"],
                                windows, stations, bundle["train_specific"])

    return _envelope(1, deadline=dl.isoformat(), trains=trains,
                     context=bundle["context"], cache=bundle["cache_stats"])


# --------------------------------------------------------------------------
# /reassess -- Tier 2 dynamic reassessment
# --------------------------------------------------------------------------

@app.get("/reassess")
def reassess(
    train_number: str = Query(...),
    dest_code: str = Query(...),
    journey_date: str = Query(..., alias="date"),
    deadline: str = Query(...),
    last_mile_min: int = Query(0, ge=0, le=600),
    observed_station: str | None = Query(None),
    observed_delay_min: float | None = Query(None, ge=-60, le=1440),
    observed_at: str | None = Query(None),
    max_age_min: int = Query(tier2.MAX_OBSERVATION_AGE_MIN, ge=5, le=1440),
) -> dict:
    dest_code = _check_station(dest_code, config.DEST_STATIONS, "dest_code")
    jd = _parse_date(journey_date, "date")
    dl = _parse_dt(deadline, "deadline")
    st = engine.load()

    dist = st["t1"].get(train_number, dest_code)

    cand = engine.candidates("LKO", dest_code, jd)
    row = cand[cand["train_number"] == train_number]
    if row.empty:
        sched = dl - pd.Timedelta(hours=1)
    else:
        sched = pd.Timestamp(row.iloc[0]["sched_arrival"])
    slack = tier1.minutes_of_slack(sched, dl, last_mile_min)

    now = pd.Timestamp(datetime.now(W.IST))

    obs = None
    if observed_station and observed_delay_min is not None:
        oat = (_parse_dt(observed_at, "observed_at") if observed_at
               else now)
        # An observation cannot come from the future. Without this check a
        # future-dated reading has a NEGATIVE age and therefore passes every
        # staleness test, which would let a bad client bypass freshness
        # entirely. Two minutes of tolerance for clock skew.
        if oat > now + pd.Timedelta(minutes=2):
            raise HTTPException(
                422,
                f"The time you reported the train at is in the future "
                f"({oat.isoformat()}, and it is now {now.isoformat()}). "
                f"Check the clock on the device that sent it.")
        obs = tier2.Observation(observed_station.strip().upper(), oat,
                                float(observed_delay_min),
                                tier2.OBS_EN_ROUTE)
    assessment = tier2.assess_journey(
        dist=dist, slack_min=slack, store=st["t2"], observation=obs,
        now=now, deadline=dl, train_number=train_number,
        dest_code=dest_code, max_age_min=max_age_min)

    return _envelope(assessment["tier"], deadline=dl.isoformat(),
                     slack_min=round(slack, 1),
                     sched_arrival=sched.isoformat(),
                     trains=[{"train_number": train_number,
                              "train_name": dist.train_name,
                              "dest_code": dest_code, **assessment,
                              "context_refs": []}],
                     context={"warnings": [], "counts": {},
                              "sources_failed": [],
                              "generated_at": now.isoformat()})


# --------------------------------------------------------------------------
# /replay -- T5 fog replay for the demo
# --------------------------------------------------------------------------

@app.get("/replay")
def replay(
    replay_date: str = Query(..., alias="date"),
    origin: str = Query("LKO", alias="from"),
    dest: str = Query("NDLS", alias="to"),
    deadline: str | None = Query(None),
) -> dict:
    """Re-run a historical date. December 2026 has almost no fog (5 night hours
    below 500 m, against 450 in December 2025), so the demo needs a real foggy
    date to be honest rather than a staged one.
    """
    jd = _parse_date(replay_date, "date")
    origin = _check_station(origin, config.ORIGIN_STATIONS, "from")
    dest = _check_station(dest, config.DEST_STATIONS, "to")
    st = engine.load()
    # Recorded outcomes only: the compact replay table, not the 350k-row
    # history, so this endpoint works on the precomputed path too (A2).
    runs = st["replay"]
    sel = runs[(pd.to_datetime(runs["start_date"]).dt.date == jd)
               & (runs["origin_code"] == origin)
               & (runs["dest_code"] == dest)]
    if sel.empty:
        raise HTTPException(
            404, f"We have no recorded arrivals from {origin} to {dest} on "
                 f"{jd}.")
    out = []
    for r in sel.itertuples():
        d = st["t1"].get(r.train_number, r.dest_code)
        out.append({"train_number": r.train_number,
                    "train_name": d.train_name,
                    "actual_delay_min": r.target_delay_min,
                    "historical_median": d.median,
                    "n_runs": d.n_runs})
    return _envelope(1, replay_date=str(jd), trains=out,
                     context={"warnings": [], "counts": {},
                              "sources_failed": [], "generated_at": None},
                     note="Replay of recorded outcomes, not a live prediction.")


# Lambda entry point (A2). Importing Mangum is optional so local dev needs no
# AWS dependency at all.
try:                                                    # pragma: no cover
    from mangum import Mangum
    handler = Mangum(app, lifespan="off")
except ImportError:                                     # pragma: no cover
    handler = None
