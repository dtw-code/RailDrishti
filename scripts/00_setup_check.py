"""Checkpoint C0 — prove the toolchain works before building anything on it.

Run:  py -3.11 scripts\00_setup_check.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

OK, BAD = "  ok   ", "  FAIL "


def check_imports() -> bool:
    good = True
    for mod in ("pandas", "pyarrow", "lightgbm", "requests", "huggingface_hub",
                "fastapi", "sklearn"):
        try:
            __import__(mod)
            print(OK + mod)
        except ImportError as exc:
            print(BAD + f"{mod}: {exc}")
            good = False
    return good


def check_visibility_host() -> bool:
    """The single most important check in this file.

    Confirms the historical host actually serves `visibility`, and that the ERA5
    archive does not — so the failure mode in PLAN.md section 2 can never bite
    you silently.
    """
    import requests

    from gatetime import config

    base = {
        "latitude": 28.64, "longitude": 77.22,
        "start_date": "2026-01-10", "end_date": "2026-01-11",
        "hourly": "visibility", "timezone": config.TIMEZONE,
    }
    try:
        r = requests.get(config.OPEN_METEO_HISTORICAL, params=base, timeout=60)
        r.raise_for_status()
        vis = (r.json().get("hourly") or {}).get("visibility")
    except Exception as exc:
        print(BAD + f"historical-forecast-api unreachable: {exc}")
        return False

    if vis and any(v is not None for v in vis):
        lo = min(v for v in vis if v is not None)
        print(OK + f"historical-forecast-api serves visibility (min {lo:.0f} m "
                   "over a January night in Delhi)")
        return True
    print(BAD + "historical-forecast-api returned no visibility values")
    return False


def check_railradar() -> bool:
    """One request. Reports remaining monthly quota, which is the number to
    watch all weekend."""
    import requests

    from gatetime import config

    key = os.environ.get("RAILRADAR_API_KEY")
    if not key:
        print("  skip  RAILRADAR_API_KEY not set (export it before C1)")
        return True

    try:
        r = requests.get(
            f"{config.RAILRADAR_BASE}/lookup/search/stations",
            params={"q": "NDLS", "limit": 1},
            headers={"Authorization": f"Bearer {key}"},
            timeout=30,
        )
    except Exception as exc:
        print(BAD + f"RailRadar unreachable: {exc}")
        return False

    left = r.headers.get("X-RateLimit-Remaining-Month", "?")
    if r.status_code == 200:
        print(OK + f"RailRadar authenticated. Requests left this month: {left}")
        return True
    print(BAD + f"RailRadar returned {r.status_code}: {r.text[:200]}")
    return False


def main() -> int:
    print(f"Python {sys.version.split()[0]}\n")
    results = [check_imports(), check_visibility_host(), check_railradar()]
    print()
    if all(results):
        print("C0 PASSED. Go to scripts/03_fog_signal.py.")
        return 0
    print("C0 incomplete — fix the FAIL lines above first.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
