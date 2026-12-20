"""T2.4 — the contextual warning layer.

The hard rule, asserted in the checkpoint: **a warning never changes a
number.** Fog and congestion were evaluated at every horizon (PLAN.md 9d) and
earned no validated numerical adjustment, so they are context for the traveller
and nothing more. This module therefore has no access to a probability and
cannot return one.

Each warning declares what KIND of claim it is making, because these are very
different epistemic objects:

  FORECAST    — a weather model's prediction. Not an observation.
  HISTORICAL  — an association in our own data. Not a cause.
  OBSERVED    — a railway fact: a reported delay, cancellation or diversion.
  DATA_STATUS — a statement about our own coverage, not about the railway.

Confirmed cancellations are deliberately NOT folded into the delay probability:
a cancelled train is not a late train, and averaging the two would be wrong.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import pandas as pd

from . import config

IST = timezone(timedelta(hours=5, minutes=30))

# --- claim kinds -----------------------------------------------------------
FORECAST = "forecast"
HISTORICAL = "historical_association"
OBSERVED = "observed_disruption"
DATA_STATUS = "data_status"

# --- severity --------------------------------------------------------------
INFO = "info"
CAUTION = "caution"
SEVERE = "severe"
_SEVERITY_ORDER = {SEVERE: 0, CAUTION: 1, INFO: 2}

# How stale each source may be before we stop calling it current. Configurable,
# and surfaced to the caller rather than hidden.
DEFAULT_MAX_AGE_MIN: dict[str, int] = {
    FORECAST: 6 * 60,
    OBSERVED: 90,
    HISTORICAL: 365 * 24 * 60,   # effectively static
    DATA_STATUS: 24 * 60,
}

# Below this many corridor observations we say so, rather than implying calm.
MIN_CORRIDOR_OBS = 5


@dataclass
class Warning:
    """One passenger-facing warning. Carries its own provenance."""

    code: str
    kind: str                 # FORECAST | HISTORICAL | OBSERVED | DATA_STATUS
    severity: str             # INFO | CAUTION | SEVERE
    location: str             # station code, segment, or "route"
    source: str               # who said so
    observed_at: str | None   # ISO timestamp of the underlying datum
    message: str              # plain language, for a traveller
    detail: dict[str, Any] = field(default_factory=dict)
    stale: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


# ==========================================================================
# Source adapters. Each is cache-shaped: pure inputs -> warnings, with an
# explicit cache key, so A4 can put DynamoDB in front without touching logic.
# ==========================================================================

def cache_key(kind: str, *parts: Any) -> str:
    """Stable key for DynamoDB (checkpoint A4). No clock inside."""
    return ":".join(["gt", kind, *[str(p) for p in parts]])


# The column that names a place in an hourly weather frame. There is more than
# one spelling in this project and that is exactly how the defect below
# survived: `gatetime.weather` emits `waypoint`, the U1 national grid emits
# `cell`, and this module was written against `station`. One resolver, so the
# producers and this consumer can never silently disagree again.
STATION_COLUMNS = ("station", "waypoint", "station_code", "cell")


def _as_ist(times: pd.Series) -> pd.Series:
    """Put an hourly index on the same clock as a journey window.

    **The defect's second layer.** Once the column name was resolved, the
    comparison itself raised `TypeError`: `weather_hourly.parquet` stores
    tz-NAIVE timestamps while a journey window is tz-aware, and pandas refuses
    to compare the two. The adapter caught that exactly as it had caught the
    KeyError, so the symptom was unchanged and only the exception type in
    `detail` moved. Naive hours are IST by construction — every fetch asks
    Open-Meteo for `timezone=Asia/Kolkata`, and India has no DST — so localising
    is a statement of what the data already is, not a conversion.
    """
    if getattr(times.dt, "tz", None) is None:
        return times.dt.tz_localize(IST)
    return times.dt.tz_convert(IST)


def station_column(weather: pd.DataFrame) -> str:
    """Which column names the place, in whichever frame we were handed.

    **The defect this exists to close.** `fog_warnings` read
    `weather["station"]`; `weather_hourly.parquet` has `waypoint`. Every
    `/search` therefore raised `KeyError`, `build_context`'s adapter caught it,
    and the response carried `sources_failed: ["weather"]` and a generic
    `source_error` notice INSTEAD OF A FOG WARNING -- so the project's headline
    signal was never once shown to a user. It survived because the T2.4
    checkpoint hand-built a frame with a `station` column: the test and the
    artefact disagreed on the schema and nothing compared them. U2 asserts
    against the real artefact.
    """
    for name in STATION_COLUMNS:
        if name in weather.columns:
            return name
    raise KeyError(
        f"no station column in the weather frame; expected one of "
        f"{STATION_COLUMNS}, got {sorted(weather.columns)[:8]}")


def fog_warnings(weather: pd.DataFrame, waypoints: list[str],
                 window_start: pd.Timestamp, window_end: pd.Timestamp,
                 now: pd.Timestamp,
                 max_age_min: int | None = None) -> list[Warning]:
    """Forecast fog / low visibility, restricted to the route and journey time.

    `weather` is an hourly frame needing `time`, `visibility`, `weather_code`
    and a place column — see `station_column` for which names are accepted and
    for the defect that made this resolver necessary.
    """
    out: list[Warning] = []
    if weather is None or weather.empty:
        return out
    max_age = max_age_min or DEFAULT_MAX_AGE_MIN[FORECAST]

    col = station_column(weather)
    w = weather[weather[col].isin(waypoints)].copy()
    if col != "station":
        w = w.rename(columns={col: "station"})
    w["time"] = _as_ist(pd.to_datetime(w["time"]))
    # Requirement 4: only this route, only this journey's hours.
    w = w[(w["time"] >= window_start) & (w["time"] <= window_end)]
    if w.empty:
        return out

    for station, g in w.groupby("station"):
        vis = g["visibility"].min()
        if pd.isna(vis):
            continue
        worst = g.loc[g["visibility"].idxmin()]
        age = (now - pd.Timestamp(worst["time"])).total_seconds() / 60
        if vis < 200:
            sev, label = SEVERE, "dense fog"
        elif vis < 1000:
            sev, label = CAUTION, "fog"
        elif vis < 2000:
            sev, label = INFO, "mist"
        else:
            continue
        out.append(Warning(
            code="fog_forecast", kind=FORECAST, severity=sev,
            location=str(station), source="Open-Meteo forecast",
            observed_at=str(worst["time"]),
            stale=age > max_age,
            message=(f"{label.capitalize()} forecast near {station} around "
                     f"{pd.Timestamp(worst['time']).strftime('%H:%M')} "
                     f"(visibility about {int(vis)} m)."),
            detail={"visibility_m": int(vis), "variable": "visibility",
                    "cache_key": cache_key("fog", station,
                                           str(window_start)[:13])},
        ))
    return out


def fog_history_warning(dist, fog_expected: bool) -> list[Warning]:
    """The historical association, stated as an association and nothing more."""
    if not fog_expected:
        return []
    return [Warning(
        code="fog_history", kind=HISTORICAL, severity=INFO,
        location="Lucknow-Delhi corridor", source="RailDrishti historical analysis",
        observed_at=None,
        message=("On this corridor, trains departing on nights with visibility "
                 "below 200 m have historically arrived about 98 minutes later "
                 "than on clear nights. This is a pattern in past data, not a "
                 "prediction for your train."),
        detail={"median_gap_min": 98, "basis": "Dec-Feb, 118 foggy vs 716 clear",
                "affects_probability": False},
    )]


def corridor_warnings(board: pd.DataFrame | None, now: pd.Timestamp,
                      max_age_min: int | None = None) -> list[Warning]:
    """Recent corridor slowdowns, phrased as a correlate -- never a cause.

    Requirement 3: inferred congestion is NOT presented as a confirmed
    operational cause. We can see that other trains are late; we cannot see
    why, and we must not claim to.
    """
    out: list[Warning] = []
    max_age = max_age_min or DEFAULT_MAX_AGE_MIN[OBSERVED]

    # Requirement 6: no data is not the same as nothing wrong.
    if board is None or len(board) == 0:
        return [Warning(
            code="corridor_unknown", kind=DATA_STATUS, severity=INFO,
            location="route", source="RailDrishti",
            observed_at=now.isoformat(),
            message=("No recent corridor reports were available, so current "
                     "conditions along the route are unknown. This is not an "
                     "indication that the route is clear."),
            detail={"observations": 0},
        )]

    if len(board) < MIN_CORRIDOR_OBS:
        out.append(Warning(
            code="corridor_sparse", kind=DATA_STATUS, severity=INFO,
            location="route", source="RailDrishti",
            observed_at=now.isoformat(),
            message=(f"Only {len(board)} recent corridor reports were "
                     "available, too few to judge current conditions."),
            detail={"observations": int(len(board)),
                    "minimum": MIN_CORRIDOR_OBS},
        ))
        return out

    med = float(board["delay_min"].median())
    if med >= 30:
        sev = SEVERE if med >= 60 else CAUTION
        out.append(Warning(
            code="corridor_slow", kind=OBSERVED, severity=sev,
            location="route", source="RailRadar station boards",
            observed_at=now.isoformat(),
            message=(f"Other trains on this corridor are currently running "
                     f"about {med:.0f} minutes late on average "
                     f"({len(board)} trains). Something is slowing the route, "
                     f"though the cause is not reported."),
            detail={"median_delay_min": round(med, 1),
                    "trains_observed": int(len(board)),
                    "is_confirmed_cause": False,
                    "affects_probability": False,
                    "cache_key": cache_key("board", str(now)[:13])},
        ))
    return out


def disruption_warnings(cancellations: list[dict] | None,
                        diversions: list[dict] | None,
                        now: pd.Timestamp) -> list[Warning]:
    """Confirmed railway facts: cancellations and diversions."""
    out: list[Warning] = []
    for c in cancellations or []:
        out.append(Warning(
            code="cancelled", kind=OBSERVED, severity=SEVERE,
            location=str(c.get("location", "route")),
            source=str(c.get("source", "RailRadar")),
            observed_at=str(c.get("observed_at", now.isoformat())),
            message=(f"Train {c.get('train_number', '')} is reported cancelled"
                     + (f" ({c['note']})" if c.get("note") else "") + "."),
            detail={"train_number": c.get("train_number"),
                    "is_cancellation": True},
        ))
    for d in diversions or []:
        out.append(Warning(
            code="diverted", kind=OBSERVED, severity=CAUTION,
            location=str(d.get("location", "route")),
            source=str(d.get("source", "RailRadar")),
            observed_at=str(d.get("observed_at", now.isoformat())),
            message=(f"Train {d.get('train_number', '')} is reported diverted"
                     + (f" via {d['via']}" if d.get("via") else "")
                     + ". Timings may differ from the usual route."),
            detail={"train_number": d.get("train_number"),
                    "is_diversion": True},
        ))
    return out


def api_status_warnings(statuses: dict[str, dict]) -> list[Warning]:
    """Requirement 6 and 7: say when a source is down or rationed.

    `statuses` maps a source name to {"ok": bool, "reason": str,
    "quota_remaining": int|None, "checked_at": iso}.
    """
    out: list[Warning] = []
    for name, st in (statuses or {}).items():
        if not st.get("ok", True):
            out.append(Warning(
                code="source_unavailable", kind=DATA_STATUS, severity=CAUTION,
                location="route", source=name,
                observed_at=st.get("checked_at"),
                message=(f"{name} is currently unavailable"
                         + (f" ({st['reason']})" if st.get("reason") else "")
                         + ", so live conditions could not be checked. Your "
                           "risk estimate is based on historical records only."),
                detail={"available": False, "reason": st.get("reason")},
            ))
            continue
        rem = st.get("quota_remaining")
        if rem is not None and rem < config.RAILRADAR_MONTHLY_FLOOR:
            out.append(Warning(
                code="quota_low", kind=DATA_STATUS, severity=INFO,
                location="route", source=name,
                observed_at=st.get("checked_at"),
                message=("Live train tracking is being used sparingly to stay "
                         "within this month's data allowance."),
                detail={"quota_remaining": rem,
                        "floor": config.RAILRADAR_MONTHLY_FLOOR},
            ))
    return out


# ==========================================================================
# Assembly
# ==========================================================================

def build_context(
    *,
    now: pd.Timestamp,
    waypoints: list[str],
    window_start: pd.Timestamp,
    window_end: pd.Timestamp,
    weather: pd.DataFrame | None = None,
    board: pd.DataFrame | None = None,
    cancellations: list[dict] | None = None,
    diversions: list[dict] | None = None,
    api_statuses: dict[str, dict] | None = None,
    fog_expected: bool = False,
    dist: Any = None,
    max_age_overrides: dict[str, int] | None = None,
) -> dict:
    """Gather every warning that applies to THIS route and THIS journey window.

    Returns a context block only. It contains no probability, by construction:
    there is no code path here that can reach or alter one.

    Requirement 7: each adapter is isolated, so one failing source degrades the
    context rather than the prediction.
    """
    ages = {**DEFAULT_MAX_AGE_MIN, **(max_age_overrides or {})}
    warnings: list[Warning] = []
    failed: list[str] = []

    adapters: list[tuple[str, Callable[[], list[Warning]]]] = [
        ("weather", lambda: fog_warnings(weather, waypoints, window_start,
                                         window_end, now, ages[FORECAST])),
        ("fog_history", lambda: fog_history_warning(dist, fog_expected)),
        ("corridor", lambda: corridor_warnings(board, now, ages[OBSERVED])),
        ("disruptions", lambda: disruption_warnings(cancellations, diversions,
                                                    now)),
        ("api_status", lambda: api_status_warnings(api_statuses or {})),
    ]
    for name, fn in adapters:
        try:
            warnings.extend(fn())
        except Exception as exc:                     # noqa: BLE001
            # A broken source must never take the prediction down with it.
            failed.append(name)
            warnings.append(Warning(
                code="source_error", kind=DATA_STATUS, severity=INFO,
                location="route", source=name, observed_at=now.isoformat(),
                message=("Some route condition information could not be "
                         "loaded, so it is not shown."),
                detail={"adapter": name, "error": type(exc).__name__},
            ))

    warnings.sort(key=lambda w: (_SEVERITY_ORDER.get(w.severity, 9), w.code))

    cancelled = [w for w in warnings if w.detail.get("is_cancellation")]
    return {
        # Requirement 10: a cancellation is reported on its own terms, not
        # blended into a delay probability.
        "is_cancelled": bool(cancelled),
        "warnings": [w.to_dict() for w in warnings],
        "counts": {"severe": sum(w.severity == SEVERE for w in warnings),
                   "caution": sum(w.severity == CAUTION for w in warnings),
                   "info": sum(w.severity == INFO for w in warnings)},
        "sources_failed": failed,
        "generated_at": now.isoformat(),
        "freshness_policy_min": ages,
    }
