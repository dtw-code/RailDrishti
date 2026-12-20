"""Corridor definition and constants for RailDrishti.

Demo corridor: Lucknow -> Delhi. Everything downstream reads from here, so
widening the corridor (see checkpoint C2 in PLAN.md) means editing this file
only.
"""

from __future__ import annotations

import datetime as _dt
import os as _os
from pathlib import Path

# --- paths -----------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
# GATETIME_DATA moves the artefact directory. A Lambda package is read-only, so
# there the artefacts are downloaded to /tmp and this points at them; locally
# it is unset and nothing changes.
DATA = Path(_os.environ.get("GATETIME_DATA") or (ROOT / "data"))
FIXTURES = ROOT / "fixtures"
MODELS = ROOT / "models"

for _d in (DATA, FIXTURES, MODELS):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except OSError:
        # Read-only filesystem: /var/task in Lambda. Nothing to create there --
        # whatever exists is baked into the package, and the writable paths are
        # under /tmp. Failing the import over this would take the whole
        # function down at cold start.
        pass

# --- corridor --------------------------------------------------------------

# Station codes that count as "Lucknow area" and "Delhi area". A run qualifies
# for the training set if it stops at >=1 code from each set, with the origin
# side earlier in the route (lower `seq`) than the destination side.
ORIGIN_STATIONS = {"LKO", "LJN", "AMV"}          # Charbagh, Lucknow Jn, Aishbagh
DEST_STATIONS = {"NDLS", "DLI", "NZM", "ANVT", "DEE"}  # New Delhi, Delhi Jn, Nizamuddin, Anand Vihar, Sarai Rohilla

# --- weather waypoints -----------------------------------------------------

# ~8 points spread along the Lucknow -> Delhi path. Coordinates are approximate
# station locations; checkpoint C1 replaces/verifies these from an authoritative
# source. Open-Meteo is fetched for exactly these points, in one request.
WAYPOINTS: dict[str, tuple[float, float]] = {
    "LKO": (26.8309, 80.9216),   # Lucknow Charbagh
    "UN": (26.5393, 80.4878),    # Unnao Jn
    "CNB": (26.4550, 80.3500),   # Kanpur Central
    "ETW": (26.7855, 79.0150),   # Etawah Jn
    "TDL": (27.2150, 78.2360),   # Tundla Jn
    "ALJN": (27.8974, 78.0880),  # Aligarh Jn
    "GZB": (28.6667, 77.4333),   # Ghaziabad Jn
    "NDLS": (28.6430, 77.2200),  # New Delhi
}

# The stretch where overnight fog decides a Delhi arrival.
DELHI_APPROACH = ["ETW", "TDL", "ALJN", "GZB", "NDLS"]
APPROACH_HOURS = (3, 8)  # local hours, inclusive-exclusive

# --- weather API -----------------------------------------------------------

# CRITICAL: `visibility` exists ONLY on the forecast / historical-forecast
# hosts. It is absent from archive-api (ERA5). See PLAN.md section 2.
OPEN_METEO_HISTORICAL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
OPEN_METEO_FORECAST = "https://api.open-meteo.com/v1/forecast"

HOURLY_VARS = [
    "visibility",
    "temperature_2m",
    "dew_point_2m",
    "relative_humidity_2m",
    "cloud_cover_low",
    "weather_code",
    "precipitation",
    "wind_speed_10m",
]

TIMEZONE = "Asia/Kolkata"

# Historical-forecast coverage starts ~2022; two winters is plenty.
WEATHER_START = _dt.date(2024, 11, 1)

# WMO codes meaning fog.
FOG_CODES = {45, 48}

# Visibility buckets for the C4 signal check, in metres.
VIS_BUCKETS = [0, 200, 500, 1000, 2000, 5000, 10_000_000]
VIS_LABELS = ["<200", "200-500", "500-1k", "1k-2k", "2k-5k", ">5k"]

# --- rail data -------------------------------------------------------------

HF_REPO = "pjay-in/indian-railways-delays"
HF_DAILY_PREFIX = "data/"                       # author's own NTES collection
HF_KAGGLE_CONFIG = "2025-02-08_2026-02-07/"     # converted, lower quality

# --- RailRadar -------------------------------------------------------------

RAILRADAR_BASE = "https://api.railradar.in/v1"
# Free tier: 500 requests/month, 30/minute. Refuse to spend below this floor so
# demo day always has budget left.
RAILRADAR_MONTHLY_FLOOR = 300

# --- model -----------------------------------------------------------------

QUANTILES = [0.1, 0.25, 0.5, 0.75, 0.9]

TRAIN_END = _dt.date(2026, 11, 15)
VALID_END = _dt.date(2026, 11, 30)
# Everything after VALID_END is the December test set.

MIN_RUNS_FOR_VERDICT = 10

# --- upgrade (U1): nationwide coverage -------------------------------------
#
# Everything below is ADDITIVE and serves the new routes only. The corridor
# constants above are untouched and still serve the frozen v2 routes
# (CLAUDE.md: do not expand the corridor geography).

# Station geography. datameet/railways is CC0 and the only properly-licensed
# bulk coordinate source found (PLAN.md 3). Note: the file is stations.json,
# NOT stations.geojson -- the latter 404s. Coordinates are [lon, lat].
DATAMEET_STATIONS = (
    "https://raw.githubusercontent.com/datameet/railways/master/stations.json"
)

# How many collection-days of rail history the recent-performance features hold.
# A daily train contributes one completed run per collection-day file, so four
# recent trips need four files; ten gives headroom for trains that do not run
# every day. Raising this raises the artefact size roughly linearly.
RECENT_DAYS = 10

# Feature 1's window, and the ceiling the API enforces on `days`.
PERF_DAYS_DEFAULT = 3
PERF_DAYS_MAX = 7

# Weather grid, in degrees. Snapping stations onto a grid is what makes one
# fetch serve every train on a corridor.
#
# 0.5 deg (~55 km) is the chosen default: 843 cells nationwide against 2,082 at
# 0.25 deg, so ~34 requests per build instead of ~84 and roughly a quarter of
# the artefact. Its LIMITATION is real and must be stated wherever the weather
# is shown: 55 km is coarser than the ~13-25 km global models Open-Meteo uses
# over India (ICON, GFS, IFS), so the grid discards detail the model had, and
# two stations up to ~75 km apart can share one reading. Fog is a local
# phenomenon — a river valley can sit under 100 m visibility while a cell's
# centre reads clear — so a cell reading is an indication for a stretch of
# route, never a measurement at a platform.
#
# Configurable on purpose: raising the resolution is a config change plus a
# rebuild, with no code change anywhere. 0.25 deg is the next step up and was
# measured at 2,082 cells / 84 requests / ~4x the rows.
WX_GRID_DEG = 0.5

# Open-Meteo accepts comma-separated coordinates. 25 per request is MEASURED to
# work (U1); the docs state no maximum, so this is a floor, not a limit.
WX_BATCH = 25

# One forecast-host request covers past and future, so features 1 and 3 share
# one artefact. 7 + 7 days keeps a single location inside the "2 weeks" the
# pricing FAQ uses as its call-counting boundary.
WX_PAST_DAYS = 7
WX_FORECAST_DAYS = 7

# Precipitation at or above this, in an hour, is worth a warning. A threshold
# for DISPLAY only: no precipitation figure has a validated effect on delay at
# any horizon, so this changes what a traveller is told and never what they are
# told the risk is.
HEAVY_RAIN_MM = 4.0
