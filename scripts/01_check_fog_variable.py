import sys; sys.path.insert(0, ".")
import pandas as pd, requests
from gatetime import config

r = requests.get(config.OPEN_METEO_HISTORICAL, params={
    "latitude": "28.643,26.455", "longitude": "77.220,80.350",
    "start_date": "2025-12-01", "end_date": "2026-02-10",
    "hourly": "visibility,weather_code,relative_humidity_2m,temperature_2m,dew_point_2m",
    "timezone": config.TIMEZONE}, timeout=180)
r.raise_for_status()
for name, p in zip(["New Delhi", "Kanpur"], r.json()):
    h = pd.DataFrame(p["hourly"]); h["time"] = pd.to_datetime(h["time"])
    h["hr"] = h["time"].dt.hour
    n = h[h["hr"].between(3, 8)]
    v = n["visibility"]
    print(f"\n=== {name} === winter 2025-26, nights 03-08h, {len(n)} hours")
    print("  min / p01 / p05 / p25 / median (m): "
          f"{v.min():.0f} / {v.quantile(.01):.0f} / {v.quantile(.05):.0f} / "
          f"{v.quantile(.25):.0f} / {v.median():.0f}")
    for t in (200, 500, 1000, 2000, 5000):
        print(f"  hours below {t:>5} m: {int((v < t).sum()):>4}  ({(v<t).mean():5.1%})")
    print(f"  hours with weather_code 45/48 (fog): {int(n['weather_code'].isin([45,48]).sum())}")
    print(f"  hours with dewpoint spread < 1.0 C: {int(((n['temperature_2m']-n['dew_point_2m'])<1.0).sum())}")
