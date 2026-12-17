"""A1.7 helper — a cold start with ONLY the two compact artefacts on disk.

Run by scripts/17_checkpoint_A1.py in a subprocess against a temp directory
that deliberately does not contain corridor_stops.parquet. If anything on the
inference path still reaches for the 350k-row history, this fails loudly here
rather than silently at a Lambda cold start.

Prints one line of JSON.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from gatetime import tier1, tier2

AS_OF = pd.Timestamp("2026-12-01")


def main(data_dir: str) -> int:
    d = Path(data_dir)
    for forbidden in ("corridor_stops.parquet", "weather_hourly.parquet"):
        if (d / forbidden).exists():
            raise SystemExit(f"{forbidden} present: this is not a cold start")

    t0 = time.perf_counter()
    t1 = tier1.from_precomputed(d / "distributions.parquet")
    t2 = tier2.from_precomputed(d / "remaining_distributions.parquet", as_of=AS_OF)
    load_ms = (time.perf_counter() - t0) * 1000

    # A real Tier 1 request.
    dist = t1.get("12229", "NDLS")
    t1_p_miss = tier1.deadline_risk(dist, 60)["p_miss"]

    # A real Tier 2 request, at the train-level back-off.
    station = next(st for (tn, dc, st) in t2._by_train
                   if tn == "12229" and dc == "NDLS")
    est = t2.estimate("12229", "NDLS", station, 95.0)
    t2_p_miss = tier2.reassess(est, 45.0)["p_miss"]

    # Nothing a request touches may be a DataFrame: the v2 contract requires
    # lookups, not pandas work, at request time.
    served = [t1._table, t2._by_train, t2._by_pooled, t2._global]
    pandas_used = any(isinstance(x, (pd.DataFrame, pd.Series)) for x in served) or \
        any(isinstance(v, (pd.DataFrame, pd.Series))
            for x in served[:3] for v in x.values())

    print(json.dumps({
        "t1_pairs": t1.n_pairs,
        "t2_levels": 3 if (t2._by_train and t2._by_pooled and t2._global) else 0,
        "load_ms": load_ms,
        "t1_p_miss": t1_p_miss,
        "t2_station": station,
        "t2_p_miss": t2_p_miss,
        "t2_level": est.level,
        "pandas_used_at_request_time": bool(pandas_used),
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
