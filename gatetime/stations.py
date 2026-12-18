"""The station master — code, name and coordinates for the whole network.

Checkpoint U1. The frozen v2 routes validate against `config.ORIGIN_STATIONS`
and `config.DEST_STATIONS`; the new routes validate against this table instead,
which is what "remove the corridor restriction" actually means in code.

Two sources, in order:

1. `datameet/railways` — CC0, 8,990 features, one bulk download, no quota. It
   is ~2016 vintage and incomplete: measured against the station codes the rail
   data actually uses, it matches 88% of codes and 93% of stop rows, but only
   58% of trains have coordinates for EVERY stop. Ahmedabad is among the
   misses, so this is staleness rather than obscurity.
2. RailRadar `GET /v1/trains/{number}` — `route[]` carries
   `station {code, name, lat, lng}` for every stop, so ONE request fills a
   whole train's gaps. Metered (500/month), so it is a gap-filler invoked by
   the build script under an explicit cap, never a default and never from the
   request path.

`GET /v1/lookup/stations` is deliberately not used: it returns a flat
`{code: name}` dictionary with no coordinates at all.

Codes that remain without coordinates are kept in the table with null lat/lon
and `source = "unlocated"`. They are rendered as "no weather for this stop",
never dropped and never given a neighbour's weather.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from . import config
from .weather import FetchRefused, fetching_allowed

ARTEFACT = "stations.parquet"

COLUMNS = ["code", "name", "state", "zone", "lat", "lon", "source"]

SRC_DATAMEET = "datameet"
SRC_RAILRADAR = "railradar"
SRC_UNLOCATED = "unlocated"


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def fetch_datameet(url: str | None = None, timeout: int = 60) -> pd.DataFrame:
    """Download the CC0 station GeoJSON and flatten it.

    Refuses to reach the network wherever the serving path's policy refuses —
    the same `fetching_allowed()` gate the weather module uses, so there is one
    policy for "may this process make an outbound request", not two.
    """
    if not fetching_allowed():
        raise FetchRefused(
            "the station master is absent and outbound fetching is disabled "
            "here. Set GATETIME_ALLOW_FETCH=1 in a build script; the serving "
            "path must never reach the network.")
    import requests

    r = requests.get(url or config.DATAMEET_STATIONS, timeout=timeout)
    r.raise_for_status()
    return parse_datameet(r.json())


def parse_datameet(payload: dict) -> pd.DataFrame:
    """GeoJSON -> one row per station. Coordinates are [lon, lat] in the source."""
    rows = []
    for feat in payload.get("features", []):
        props = feat.get("properties") or {}
        code = (props.get("code") or "").strip().upper()
        if not code:
            continue
        geom = feat.get("geometry") or {}
        coords = geom.get("coordinates") if geom else None
        lon, lat = (coords[0], coords[1]) if coords else (None, None)
        rows.append({
            "code": code,
            "name": (props.get("name") or code).strip(),
            "state": props.get("state"),
            "zone": props.get("zone"),
            "lat": lat,
            "lon": lon,
            "source": SRC_DATAMEET if lat is not None else SRC_UNLOCATED,
        })
    df = pd.DataFrame(rows, columns=COLUMNS)
    # A duplicate code with coordinates beats one without.
    df["_rank"] = df["lat"].isna().astype(int)
    df = (df.sort_values(["code", "_rank"])
            .drop_duplicates("code", keep="first")
            .drop(columns="_rank"))
    return df.sort_values("code").reset_index(drop=True)


def add_observed_codes(master: pd.DataFrame,
                       codes: list[str] | set[str]) -> pd.DataFrame:
    """Admit every code the rail data uses, located or not.

    A station the trains actually call at must exist in the master even when no
    coordinate source knows it, or the API would reject a real station code as
    unknown. It is admitted as `unlocated`, which is a statement about our
    geography, not about the railway.
    """
    known = set(master["code"])
    extra = sorted({str(c).strip().upper() for c in codes} - known - {""})
    if not extra:
        return master
    add = pd.DataFrame([
        {"code": c, "name": c, "state": None, "zone": None,
         "lat": None, "lon": None, "source": SRC_UNLOCATED} for c in extra
    ], columns=COLUMNS)
    return (pd.concat([master, add], ignore_index=True)
            .sort_values("code").reset_index(drop=True))


def coverage(master: pd.DataFrame, stops: pd.DataFrame | None = None) -> dict:
    """What fraction of the network this table can actually place on a map.

    Reported, never asserted to a target: the honest number is the point.
    `stops` weights by how often a station is actually called at, and by whether
    a train's route is covered END TO END, which is the figure that decides
    whether a route-level weather match is complete or partial.
    """
    located = master[master["lat"].notna()]
    out = {
        "codes_total": int(len(master)),
        "codes_located": int(len(located)),
        "codes_located_pct": round(100 * len(located) / max(len(master), 1), 1),
    }
    if stops is None or stops.empty:
        return out
    have = set(located["code"])
    # Vectorised on purpose: a per-group lambda over a nationwide frame is
    # ~9,000 Python calls and turns a reported statistic into a minute of wall
    # clock. Membership once, then boolean aggregation.
    is_located = stops["station_code"].astype(str).str.upper().isin(have)
    out["stop_rows"] = int(len(stops))
    out["stop_rows_located_pct"] = round(100 * float(is_located.mean()), 1)
    per_train = is_located.groupby(stops["train_number"].astype(str)).all()
    out["trains_total"] = int(len(per_train))
    out["trains_fully_located_pct"] = round(100 * float(per_train.mean()), 1)
    return out


def build(stops: pd.DataFrame | None = None,
          payload: dict | None = None) -> pd.DataFrame:
    """The station master, from datameet plus every code the rail data uses."""
    master = parse_datameet(payload) if payload is not None else fetch_datameet()
    if stops is not None and not stops.empty:
        master = add_observed_codes(master, stops["station_code"].unique())
    return master


# --------------------------------------------------------------------------
# load / serve
# --------------------------------------------------------------------------

def path(directory: Path | None = None) -> Path:
    return (directory or config.DATA) / ARTEFACT


def load(directory: Path | None = None) -> pd.DataFrame:
    p = path(directory)
    if not p.exists():
        raise FileNotFoundError(
            f"{p} is absent. Build it with scripts/29_checkpoint_U1.py; the "
            f"serving path never builds it.")
    return pd.read_parquet(p)


class StationMaster:
    """Read-only lookup. No pandas work at request time (contract rule 2)."""

    def __init__(self, frame: pd.DataFrame):
        self.n = len(frame)
        self._name: dict[str, str] = {}
        self._coord: dict[str, tuple[float, float]] = {}
        self._rows: list[tuple[str, str]] = []
        for r in frame.itertuples():
            code = str(r.code)
            self._name[code] = str(r.name)
            self._rows.append((code, str(r.name)))
            lat, lon = r.lat, r.lon
            if lat is not None and lon is not None and pd.notna(lat) and pd.notna(lon):
                self._coord[code] = (float(lat), float(lon))

    @property
    def n_unlocated(self) -> int:
        """How many codes no source could place. Reported, not hidden."""
        return self.n - len(self._coord)

    def __contains__(self, code: str) -> bool:
        return str(code).strip().upper() in self._name

    def name(self, code: str) -> str | None:
        return self._name.get(str(code).strip().upper())

    def coord(self, code: str) -> tuple[float, float] | None:
        """(lat, lon), or None when no source knows where this station is."""
        return self._coord.get(str(code).strip().upper())

    def coords(self, codes) -> dict[str, tuple[float, float]]:
        out = {}
        for c in codes:
            hit = self.coord(c)
            if hit is not None:
                out[str(c).strip().upper()] = hit
        return out

    def unlocated(self, codes) -> list[str]:
        return sorted({str(c).strip().upper() for c in codes} - set(self._coord))

    def search(self, q: str, limit: int = 10) -> list[dict]:
        """Typeahead. Exact code first, then prefix, then substring."""
        q = (q or "").strip().upper()
        if not q:
            return []
        exact, prefix, substr = [], [], []
        for code, name in self._rows:
            upper_name = name.upper()
            if code == q:
                exact.append((code, name))
            elif code.startswith(q) or upper_name.startswith(q):
                prefix.append((code, name))
            elif q in upper_name:
                substr.append((code, name))
            if len(exact) + len(prefix) + len(substr) >= limit * 4:
                break
        hits = (exact + prefix + substr)[:limit]
        return [{"code": c, "name": n,
                 "located": c in self._coord} for c, n in hits]


def master(directory: Path | None = None) -> StationMaster:
    return StationMaster(load(directory))
