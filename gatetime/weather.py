"""Open-Meteo fetch and fog feature derivation.

The one thing to get right here is the HOST. `visibility` is served by the
forecast and historical-forecast APIs only; the ERA5 archive API does not have
it at all. Using archive-api would silently remove the entire fog signal from
this project. See PLAN.md section 2.
"""

from __future__ import annotations

import datetime as dt
import os as _os
import time

import pandas as pd
import requests

from . import config


def _request(url: str, params: dict, tries: int = 4) -> list[dict]:
    """GET Open-Meteo and always return a list of per-location payloads."""
    last = None
    for attempt in range(tries):
        try:
            r = requests.get(url, params=params, timeout=120)
            if r.status_code == 429:
                time.sleep(5 * (attempt + 1))
                continue
            r.raise_for_status()
            payload = r.json()
            # Multiple coordinates -> the response becomes a list.
            return payload if isinstance(payload, list) else [payload]
        except requests.RequestException as exc:  # pragma: no cover - network
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Open-Meteo request failed after {tries} tries: {last}")


def fetch_hourly(
    waypoints: dict[str, tuple[float, float]] | None = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    historical: bool = True,
    extra_params: dict | None = None,
) -> pd.DataFrame:
    """Fetch hourly weather for every waypoint in ONE request.

    Open-Meteo accepts comma-separated coordinates, so N waypoints cost roughly
    the same as one. Returns a long dataframe: one row per (waypoint, hour).

    `extra_params` is additive and exists for the U1 grid build, which asks the
    forecast host for `past_days` and `forecast_days` instead of an explicit
    window — one response then carries both the retrospective hours feature 1
    needs and the forecast hours feature 3 needs. When either of those is given,
    `start_date` / `end_date` are omitted: sending both forms makes Open-Meteo
    answer the explicit window and silently ignore the relative one, which would
    hand the caller a frame with no future hours in it at all.
    """
    waypoints = waypoints or config.WAYPOINTS
    extra_params = dict(extra_params or {})
    relative = {"past_days", "forecast_days"} & set(extra_params)

    codes = list(waypoints)
    params = {
        "latitude": ",".join(str(waypoints[c][0]) for c in codes),
        "longitude": ",".join(str(waypoints[c][1]) for c in codes),
        "hourly": ",".join(config.HOURLY_VARS),
        "timezone": config.TIMEZONE,
    }
    if not relative:
        params["start_date"] = (start or config.WEATHER_START).isoformat()
        params["end_date"] = (end or dt.date.today()).isoformat()
    params.update(extra_params)
    url = config.OPEN_METEO_HISTORICAL if historical else config.OPEN_METEO_FORECAST
    payloads = _request(url, params)

    if len(payloads) != len(codes):
        raise RuntimeError(
            f"Expected {len(codes)} locations back, got {len(payloads)}. "
            "Check the comma-separated coordinate lists line up."
        )

    frames = []
    for code, payload in zip(codes, payloads):
        hourly = payload.get("hourly") or {}
        if not hourly.get("time"):
            raise RuntimeError(f"No hourly block returned for {code}")
        df = pd.DataFrame(hourly)
        df["waypoint"] = code
        frames.append(df)

    out = pd.concat(frames, ignore_index=True)
    out["time"] = pd.to_datetime(out["time"])

    if "visibility" not in out.columns:
        raise RuntimeError(
            "No `visibility` column in the response. You are almost certainly "
            "hitting archive-api (ERA5), which does not serve visibility. Use "
            "historical-forecast-api. See PLAN.md section 2."
        )
    return out


def add_fog_flags(wx: pd.DataFrame) -> pd.DataFrame:
    """Turn raw readings into the categorical flags the research says work.

    The Finnish study got R^2 0.78 from flags like these and only ~0.70 from raw
    values, so this step is doing real work, not cosmetics.
    """
    wx = wx.copy()
    wx["dewpoint_spread"] = wx["temperature_2m"] - wx["dew_point_2m"]
    wx["vis_lt_200"] = wx["visibility"] < 200
    wx["vis_lt_1000"] = wx["visibility"] < 1000
    wx["dense_fog"] = wx["vis_lt_200"] | (wx["weather_code"] == 48)
    wx["moderate_fog"] = wx["vis_lt_1000"] & ~wx["vis_lt_200"]
    wx["fog_code"] = wx["weather_code"].isin(config.FOG_CODES)
    wx["hour"] = wx["time"].dt.hour
    return wx


class FetchRefused(RuntimeError):
    """Raised instead of reaching the network when fetching is not allowed."""


def fetching_allowed() -> bool:
    """Whether this process may make an outbound request for weather.

    A3 puts the API behind a public, unauthenticated URL, so the question stops
    being "is a fetch convenient" and becomes "can a stranger cause one". The
    answer has to be no by default anywhere that serves requests:

      * GATETIME_OFFLINE set   -> never fetch, wherever we are running.
      * running inside Lambda  -> never fetch, even if nobody set the variable,
                                  because the request path is public there.
      * GATETIME_ALLOW_FETCH   -> the deliberate opt-in the data-building
                                  scripts use, and nothing else.

    The old behaviour was worse than it looked: a missing parquet sent the
    REQUEST PATH into fetch_hourly, whose timeout is 120 s across 4 tries,
    behind a 15 s function timeout. Every request would have burned the full
    timeout and billed for it, and Open-Meteo would have seen the traffic.
    """
    if _os.environ.get("GATETIME_ALLOW_FETCH"):
        return True
    if _os.environ.get("GATETIME_OFFLINE"):
        return False
    return not _os.environ.get("AWS_LAMBDA_FUNCTION_NAME")


def load_or_fetch(path=None, **kwargs) -> pd.DataFrame:
    """Read the cached weather, fetching only where that is allowed.

    When a fetch is refused this raises, and `api.main` already treats a dead
    source as degraded context rather than a failed prediction (requirement 7):
    the warning block loses its fog entry and every probability is unchanged.
    """
    path = path or (config.DATA / "weather_hourly.parquet")
    if path.exists():
        return pd.read_parquet(path)
    if not fetching_allowed():
        raise FetchRefused(
            f"{path.name} is absent and outbound fetching is disabled here. "
            f"Set GATETIME_ALLOW_FETCH=1 in a data-building script if a real "
            f"pull is intended; the serving path must never reach the network."
        )
    wx = add_fog_flags(fetch_hourly(**kwargs))
    wx.to_parquet(path, index=False)
    return wx
