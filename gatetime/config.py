"""Corridor definition and constants for GateTime.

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
