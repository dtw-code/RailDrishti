"""Load the Hugging Face rail history and reduce it to corridor runs.

Two things matter here:

1. Load from the repo's `main` branch, not the dataset viewer. The viewer shows
   a config named `2026-10-10_` which is a snapshot label, not the end of the
   data; the repo itself is updated daily.
2. Keep the two sources distinguishable via `source_config`. The Kaggle-derived
   config reconstructs actual times from delays, has null reporting flags and
   contains no cancellations. The daily files are the author's own collection.
   Concatenating them blindly invites a model that learns the seam.
"""

from __future__ import annotations

import pandas as pd

from . import config

KEEP = [
    "train_number",
    "train_name",
    "category",
    "start_date",
    "status",
    "seq",
    "station_code",
    "scheduled_arrival",
    "scheduled_departure",
    "actual_arrival",
    "actual_departure",
    "arrival_delay_min",
    "departure_delay_min",
    "run_quality",
]


def list_files() -> dict[str, list[str]]:
    """Enumerate the parquet files actually present, rather than guessing names."""
    from huggingface_hub import list_repo_files

    files = list_repo_files(config.HF_REPO, repo_type="dataset")
    parquet = [f for f in files if f.endswith(".parquet")]
    return {
        "daily": sorted(f for f in parquet if f.startswith(config.HF_DAILY_PREFIX)),
        "kaggle": sorted(f for f in parquet if f.startswith(config.HF_KAGGLE_CONFIG)),
    }


def stations_of_interest() -> list[str]:
    """Every station code any downstream step needs.

    The full dataset is ~28M stop rows across 434 files, which will not fit in
    memory. But we only ever touch ~16 codes: the origin and destination sets,
    plus the weather waypoints. Pushing that predicate into the Parquet read
    turns an impossible load into a cheap one.
    """
    return sorted(
        set(config.ORIGIN_STATIONS)
        | set(config.DEST_STATIONS)
        | set(config.WAYPOINTS)
    )


def _read(files: list[str], source: str, codes: list[str]) -> pd.DataFrame:
    from huggingface_hub import hf_hub_download

    flt = [("station_code", "in", codes)]
    frames = []
    for i, fn in enumerate(files, 1):
        local = hf_hub_download(config.HF_REPO, fn, repo_type="dataset")
        df = pd.read_parquet(local, filters=flt)
        df = df[[c for c in KEEP if c in df.columns]]
        if len(df):
            frames.append(df)
        if i % 50 == 0 or i == len(files):
            kept = sum(len(f) for f in frames)
            print(f"  {source}: {i}/{len(files)} files, {kept:,} rows kept")
    if not frames:
        return pd.DataFrame(columns=KEEP)
    out = pd.concat(frames, ignore_index=True)
    out["source_config"] = source
    return out


def load_stops(include_kaggle: bool = True, path=None) -> pd.DataFrame:
    """Stop records at the corridor's stations only, from both sources."""
    path = path or (config.DATA / "corridor_stops.parquet")
    if path.exists():
        return pd.read_parquet(path)

    codes = stations_of_interest()
    print(f"  filtering to {len(codes)} station codes: {', '.join(codes)}")
    files = list_files()
    parts = [_read(files["daily"], "daily", codes)]
    if include_kaggle:
        parts.append(_read(files["kaggle"], "kaggle", codes))
    stops = pd.concat(parts, ignore_index=True)
    stops["start_date"] = pd.to_datetime(stops["start_date"]).dt.date
    stops.to_parquet(path, index=False)
    return stops


def corridor_runs(stops: pd.DataFrame) -> pd.DataFrame:
    """Reduce stop records to one row per qualifying run.

    A run qualifies if it calls at an origin-area station and, later in the
    route, a destination-area station. The label is the arrival delay at that
    destination stop.
    """
    origin = stops[stops["station_code"].isin(config.ORIGIN_STATIONS)]
    dest = stops[stops["station_code"].isin(config.DEST_STATIONS)]

    key = ["train_number", "start_date"]
    o = origin.sort_values("seq").groupby(key, as_index=False).first()
    d = dest.sort_values("seq").groupby(key, as_index=False).first()

    runs = o.merge(d, on=key, suffixes=("_org", "_dst"))
    runs = runs[runs["seq_dst"] > runs["seq_org"]]

    runs = runs.rename(
        columns={
            "station_code_org": "origin_code",
            "station_code_dst": "dest_code",
            "arrival_delay_min_dst": "target_delay_min",
            "departure_delay_min_org": "origin_departure_delay",
            "scheduled_departure_org": "sched_departure",
            "scheduled_arrival_dst": "sched_arrival",
            "category_org": "category",
            "train_name_org": "train_name",
            "status_dst": "status",
            "source_config_org": "source_config",
            "run_quality_dst": "run_quality",
        }
    )

    cols = [
        "train_number", "train_name", "category", "start_date", "status",
        "origin_code", "dest_code", "sched_departure", "sched_arrival",
        "origin_departure_delay", "target_delay_min", "run_quality",
        "source_config", "seq_org", "seq_dst",
    ]
    runs = runs[[c for c in cols if c in runs.columns]]
    return runs.sort_values(["start_date", "train_number"]).reset_index(drop=True)


def clean(runs: pd.DataFrame) -> pd.DataFrame:
    """Drop rows that cannot be learned from. Deliberately conservative."""
    before = len(runs)
    out = runs[runs["target_delay_min"].notna()].copy()
    # Over 12 h is almost always a data artefact, matching the dataset author's
    # own filter on the Kaggle config.
    out = out[out["target_delay_min"].between(-30, 720)]
    print(f"  clean: kept {len(out)} of {before} runs")
    return out


def load_or_build(path=None, include_kaggle: bool = True) -> pd.DataFrame:
    path = path or (config.DATA / "corridor_runs.parquet")
    if path.exists():
        return pd.read_parquet(path)
    stops = load_stops(include_kaggle=include_kaggle)
    runs = clean(corridor_runs(stops))
    runs.to_parquet(path, index=False)
    return runs


def waypoint_times(stops: pd.DataFrame) -> pd.DataFrame:
    """When each run was scheduled through each weather waypoint.

    The dataset carries scheduled times per station, so there is no need to
    estimate pass times from distance — just read them off.
    """
    wp = stops[stops["station_code"].isin(config.WAYPOINTS)].copy()
    t = wp["scheduled_arrival"].fillna(wp["scheduled_departure"])
    wp["wp_time"] = pd.to_datetime(t)
    wp = wp.rename(columns={"station_code": "waypoint"})
    return wp[["train_number", "start_date", "waypoint", "wp_time"]].dropna(
        subset=["wp_time"]
    )
