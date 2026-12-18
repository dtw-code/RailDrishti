"""The national rail weather grid — U1.

Two problems this solves at once.

**Coverage.** The frozen corridor fetches eight named waypoints. A nationwide
feature cannot name its waypoints: a train's route is whatever the data says it
is, median 18 stops and up to 119.

**Cost.** Fetching per station would mean up to 8,600 locations. Snapping
stations onto a grid collapses that: MEASURED, the 8,697 located stations
occupy **843 cells at 0.5 deg** and 2,082 at 0.25 deg, and a typical run's 18
stops collapse to a median of 5 distinct 0.25-deg cells. At 0.5 deg and 25
coordinates per request, the whole Indian rail network costs ~34 requests
against a free allowance of 10,000/day.

The grid resolution is `config.WX_GRID_DEG` and its limitations are documented
there. The short version, which belongs in the UI and not only in this
docstring: at 0.5 deg a cell is ~55 km, coarser than the models behind it, so a
reading describes a stretch of route and never a platform.

One host does both jobs. `api.open-meteo.com/v1/forecast` with `past_days` and
`forecast_days` returns past and future hours in one response, so feature 1's
retrospective weather and feature 3's forecast come from the same artefact and
the same model family. `archive-api` is still never used: it has no
`visibility` at all (PLAN.md 2).

Nothing here is reachable from the request path. `fetch_grid` goes through
`weather.fetch_hourly`, whose `fetching_allowed()` gate refuses inside Lambda.
"""

from __future__ import annotations

import math
from pathlib import Path

import pandas as pd

from . import config, weather

ARTEFACT = "weather_grid.parquet"

# Stored raw. The fog flags are derived on read by `weather.add_fog_flags`,
# which keeps one definition of "dense fog" in the project and keeps seven
# boolean columns out of the artefact.
RAW_COLUMNS = ["cell", "lat", "lon", "time"] + config.HOURLY_VARS


# --------------------------------------------------------------------------
# snapping
# --------------------------------------------------------------------------

def cell_id(lat: float, lon: float, deg: float | None = None) -> str:
    """A stable name for the grid cell holding this point.

    The id carries the resolution, so artefacts built at different grids cannot
    be mistaken for one another: a 0.5-deg cell is `g050:26.5:80.5`.
    """
    deg = deg or config.WX_GRID_DEG
    clat, clon = snap(lat, lon, deg)
    return f"g{int(round(deg * 100)):03d}:{clat:g}:{clon:g}"


def snap(lat: float, lon: float, deg: float | None = None) -> tuple[float, float]:
    """The centre-of-grid coordinate a point is fetched at."""
    deg = deg or config.WX_GRID_DEG
    return (round(round(lat / deg) * deg, 4), round(round(lon / deg) * deg, 4))


def cells_for(coords: dict[str, tuple[float, float]],
              deg: float | None = None) -> dict[str, tuple[float, float]]:
    """Distinct cells covering a set of stations: cell id -> (lat, lon)."""
    out: dict[str, tuple[float, float]] = {}
    for lat, lon in coords.values():
        if lat is None or lon is None:
            continue
        out[cell_id(lat, lon, deg)] = snap(lat, lon, deg)
    return dict(sorted(out.items()))


def station_cells(coords: dict[str, tuple[float, float]],
                  deg: float | None = None) -> dict[str, str]:
    """station code -> cell id, for every station that has a coordinate."""
    return {code: cell_id(lat, lon, deg)
            for code, (lat, lon) in coords.items()
            if lat is not None and lon is not None}


def offset_km(lat: float, lon: float, deg: float | None = None) -> float:
    """How far a station sits from the point its weather was actually read at.

    Reported per stop so a reader can see the grid's coarseness rather than
    having to trust a docstring about it.
    """
    clat, clon = snap(lat, lon, deg)
    dlat = (clat - lat) * 110.574
    dlon = (clon - lon) * 111.320 * math.cos(math.radians(lat))
    return round(math.hypot(dlat, dlon), 1)


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def batches(cells: dict[str, tuple[float, float]],
            size: int | None = None) -> list[dict[str, tuple[float, float]]]:
    size = size or config.WX_BATCH
    items = list(cells.items())
    return [dict(items[i:i + size]) for i in range(0, len(items), size)]


def fetch_grid(cells: dict[str, tuple[float, float]],
               past_days: int | None = None,
               forecast_days: int | None = None,
               batch: int | None = None,
               on_batch=None) -> pd.DataFrame:
    """Fetch every cell, in batches of `config.WX_BATCH` comma-separated points.

    25 coordinates per request is measured to work; the docs state no maximum,
    so this stays a floor rather than being pushed. Raising it would reduce the
    request count and increase the blast radius of one failure.
    """
    past_days = config.WX_PAST_DAYS if past_days is None else past_days
    forecast_days = (config.WX_FORECAST_DAYS if forecast_days is None
                     else forecast_days)
    frames = []
    groups = batches(cells, batch)
    for i, group in enumerate(groups, 1):
        wx = weather.fetch_hourly(
            waypoints=group, historical=False,
            extra_params={"past_days": past_days,
                          "forecast_days": forecast_days},
        )
        wx = wx.rename(columns={"waypoint": "cell"})
        wx["lat"] = wx["cell"].map(lambda c: group[c][0])
        wx["lon"] = wx["cell"].map(lambda c: group[c][1])
        frames.append(wx[[c for c in RAW_COLUMNS if c in wx.columns]])
        if on_batch is not None:
            on_batch(i, len(groups), len(group), len(wx))
    if not frames:
        return pd.DataFrame(columns=RAW_COLUMNS)
    return pd.concat(frames, ignore_index=True)


def build(coords: dict[str, tuple[float, float]], **kwargs) -> pd.DataFrame:
    """The grid for a set of stations — normally every located station."""
    return fetch_grid(cells_for(coords), **kwargs)


# --------------------------------------------------------------------------
# load / match
# --------------------------------------------------------------------------

def path(directory: Path | None = None) -> Path:
    return (directory or config.DATA) / ARTEFACT


def load(directory: Path | None = None, flags: bool = True) -> pd.DataFrame:
    p = path(directory)
    if not p.exists():
        raise FileNotFoundError(
            f"{p} is absent. Build it with scripts/29_checkpoint_U1.py; the "
            f"serving path never fetches weather.")
    wx = pd.read_parquet(p)
    wx["time"] = pd.to_datetime(wx["time"])
    return weather.add_fog_flags(wx) if flags else wx


class Grid:
    """Hour-resolution lookup by (cell, hour), materialised one cell at a time.

    **Why lazily.** The eager version built a dict of every (cell, hour) record
    at construction: MEASURED at **9.05 s for 278,544 rows**, which was most of
    a 12 s cold path on a function whose whole timeout is 15 s — to answer a
    question about a route that touches a median of 2 cells. The frame is kept
    as it is, grouped once into row ranges, and a cell's hours are turned into
    records only when something asks for that cell. A national artefact then
    costs a national artefact's memory and a route's worth of work.
    """

    def __init__(self, frame: pd.DataFrame, deg: float | None = None):
        self.deg = deg or config.WX_GRID_DEG
        self.n_rows = len(frame)
        if not self.n_rows:
            self.n_cells = 0
            self.first_hour = self.last_hour = None
            self._frame = frame
            self._ranges: dict[str, tuple[int, int]] = {}
            self._cells: dict[str, dict] = {}
            return

        t = pd.to_datetime(frame["time"])
        # Naive local hours: Open-Meteo is asked for Asia/Kolkata and India has
        # no DST, so the hour key is unambiguous. Comparing a tz-aware stop time
        # against a naive grid hour is the bug this normalisation prevents.
        hours = (t.dt.tz_localize(None) if getattr(t.dt, "tz", None)
                 is not None else t).dt.floor("h")
        f = frame.assign(_hour=hours.values).sort_values(["cell", "_hour"])
        f = f.reset_index(drop=True)
        self._frame = f
        self.first_hour = f["_hour"].min()
        self.last_hour = f["_hour"].max()

        # Contiguous row range per cell, from one sorted pass.
        codes = f["cell"].to_numpy()
        starts = {}
        prev, lo = None, 0
        for i, c in enumerate(codes):
            if c != prev:
                if prev is not None:
                    starts[prev] = (lo, i)
                prev, lo = c, i
        starts[prev] = (lo, len(codes))
        self._ranges = starts
        self.n_cells = len(starts)
        self._cells: dict[str, dict] = {}

    def _cell(self, cell: str) -> dict:
        """That cell's hours as records, built once and kept."""
        hit = self._cells.get(cell)
        if hit is not None:
            return hit
        span = self._ranges.get(cell)
        if span is None:
            self._cells[cell] = {}
            return self._cells[cell]
        lo, hi = span
        block = self._frame.iloc[lo:hi]
        cols = [c for c in block.columns if c not in ("cell", "time", "_hour")]
        built = dict(zip(block["_hour"], block[cols].to_dict("records")))
        self._cells[cell] = built
        return built

    def frame_for(self, cells: list[str]) -> pd.DataFrame:
        """The raw hourly rows for these cells, for the warning adapters.

        The adapters take a frame, not a record, because they aggregate over a
        window; this hands them one assembled from the same row ranges `at`
        uses, so a warning and a per-stop reading cannot disagree.
        """
        spans = [self._ranges[c] for c in cells if c in self._ranges]
        if not spans:
            return self._frame.iloc[0:0]
        return pd.concat([self._frame.iloc[lo:hi] for lo, hi in spans])

    def at(self, lat: float, lon: float, when) -> dict | None:
        """The reading for the hour a train passed a point, or None."""
        if lat is None or lon is None or when is None or pd.isna(when):
            return None
        ts = pd.Timestamp(when)
        if ts.tzinfo is not None:
            ts = ts.tz_localize(None)
        return self._cell(cell_id(lat, lon, self.deg)).get(ts.floor("h"))

    def covers(self, when) -> bool:
        if self.first_hour is None or when is None or pd.isna(when):
            return False
        ts = pd.Timestamp(when)
        if ts.tzinfo is not None:
            ts = ts.tz_localize(None)
        return self.first_hour <= ts.floor("h") <= self.last_hour


def grid(directory: Path | None = None) -> Grid:
    return Grid(load(directory))
