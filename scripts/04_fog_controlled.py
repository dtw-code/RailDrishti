"""C4 follow-up: is the fog gap causal, or is it just "it is January"?

December and January are the fog season AND the peak-travel season AND the
months when Indian Railways imposes network-wide fog speed restrictions. So a
raw visibility-vs-delay gap partly measures seasonality.

This compares foggy against clear nights WITHIN the same winter months. If the
gap survives, fog is doing work of its own and the thesis is defensible under
questioning. If it collapses, the honest claim is "winter is bad", which is a
much weaker product.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from gatetime import config, raildata, weather

sys.path.insert(0, str(Path(__file__).resolve().parent))
from importlib import import_module

join_weather = import_module("03_fog_signal").join_weather


def band(df: pd.DataFrame, label: str) -> dict | None:
    """Median delay for foggy vs clear nights inside one slice."""
    foggy = df[df["vis_min"] < 500]["target_delay_min"]
    clear = df[df["vis_min"] > 5000]["target_delay_min"]
    if len(foggy) < 15 or len(clear) < 15:
        return None
    return {
        "slice": label,
        "foggy_n": len(foggy),
        "foggy_median": round(foggy.median(), 1),
        "clear_n": len(clear),
        "clear_median": round(clear.median(), 1),
        "gap": round(foggy.median() - clear.median(), 1),
    }


def main() -> int:
    stops = raildata.load_stops()
    runs = raildata.clean(raildata.corridor_runs(stops))
    wx = weather.load_or_fetch()
    df = join_weather(runs, raildata.waypoint_times(stops), wx)

    dep = pd.to_datetime(df["sched_departure"])
    df = df[(dep.dt.hour >= 16) | (dep.dt.hour <= 4)].copy()
    df["month"] = dep.dt.month
    df["ym"] = dep.dt.to_period("M").astype(str)

    print("=" * 62)
    print("A. Within-month control: foggy (<500 m) vs clear (>5 km) nights")
    print("=" * 62)
    rows = [r for m in sorted(df["month"].unique())
            if (r := band(df[df["month"] == m], f"month {m:02d}"))]
    if rows:
        print(pd.DataFrame(rows).to_string(index=False))
    else:
        print("  no month has enough of both to compare")

    print("\n" + "=" * 62)
    print("B. Winter months only (Dec/Jan/Feb)")
    print("=" * 62)
    winter = df[df["month"].isin([12, 1, 2])]
    r = band(winter, "Dec+Jan+Feb")
    print(pd.DataFrame([r]).to_string(index=False) if r else "  not enough data")

    print("\n" + "=" * 62)
    print("C. Seasonality alone: median delay by month, ignoring visibility")
    print("=" * 62)
    by_month = df.groupby("month")["target_delay_min"].agg(
        runs="size", median="median"
    ).round(1)
    print(by_month.to_string())

    print("\n" + "=" * 62)
    print("D. Is vis_min just a month proxy? Fog rate by month")
    print("=" * 62)
    fog_rate = df.groupby("month").apply(
        lambda g: pd.Series({
            "runs": len(g),
            "pct_foggy": round(100 * (g["vis_min"] < 500).mean(), 1),
        }), include_groups=False
    )
    print(fog_rate.to_string())

    print("\n--- verdict ---")
    if r and r["gap"] >= 25:
        print(f"Fog survives the seasonal control: +{r['gap']:.0f} min inside "
              "the winter months themselves. The claim is defensible.")
        return 0
    print("The gap mostly disappears once you hold the month fixed. Pitch this "
          "as a winter-reliability product, not a fog-causation one.")
    return 3


if __name__ == "__main__":
    sys.exit(main())
