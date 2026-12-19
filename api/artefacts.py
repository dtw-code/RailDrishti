"""The artefact manifest, and how a Lambda gets and KEEPS hold of it.

Checkpoint A2 built this as a flat map of five S3 keys to five filenames, and
`UPGRADE.md` §2 said new artefacts would simply be "new `SERVING` entries".
Neither survived U1-U5, and checkpoint U6 is the repair:

1. **Finding A.** The U-series artefacts were never added. `SERVING` still
   declared the five v2 files, so `stations.parquet`, `weather_grid.parquet`
   and the ten-day `data/recent/` index were never downloaded and five of the
   seven routes raised `FileNotFoundError` in a Lambda. A flat key->filename
   map also cannot express a prefix of ten dated files, so this was never a
   matter of adding entries.

2. **Finding B.** `ensure_local` downloaded only what was MISSING, with no
   ETag, version or mtime comparison anywhere, and `engine.load` cached the
   parsed state. A warm container therefore served whatever it hydrated at
   cold start until Lambda recycled it -- so the daily refresh was invisible
   to production. Correct for A2's static artefacts; invalidated the moment a
   daily refresh existed.

The repair is a **manifest**. One JSON object in S3 names every artefact the
serving path may read, with its size and content hash, and carries a single
`version` derived from those hashes. The manifest is the only thing a warm
container polls, so a freshness check is ONE small S3 GET, not one per file.

Four rules this module is built on:

- **The manifest is the source of truth, not this file.** A new artefact is a
  new manifest entry written by the build, not a new constant here. `SPEC`
  below says what the build should collect; it is not what the serving path
  reads.
- **Validate before activating.** A refresh is downloaded into a staging
  directory and checked there. Artefacts become live only by an atomic
  directory swap after every check passes.
- **A failed refresh is a no-op, not a loss.** Staging is thrown away and the
  previous dataset keeps serving. This is the same rule the 19 Dec refresh
  defect taught in `scripts/33_refresh_index.py`, applied on the serving side.
- **Nothing here imports pandas or the engines**, so `/health` stays cheap.
  Validation needs pandas, so it is imported inside the validator.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path

BUCKET = os.environ.get("GATETIME_BUCKET", "gatetime-artefacts-801356803040")
REGION = os.environ.get("GATETIME_REGION", "ap-southeast-2")

MANIFEST_KEY = "manifest.json"
MANIFEST_NAME = "manifest.json"

# How often a warm container may ask S3 whether the version moved. One GET of a
# ~4 KB object per container per interval: at 5 minutes that is at most 288 GETs
# a day per container, against a 20,000-request free tier.
VERSION_CHECK_SECONDS = int(os.environ.get("GATETIME_VERSION_CHECK_SECONDS", "300"))

# Set to "0" to pin a container to the artefacts it started with.
VERSION_CHECK_ENABLED = os.environ.get("GATETIME_VERSION_CHECK", "1") != "0"

# --------------------------------------------------------------------------
# What the BUILD collects. Not what the serving path reads -- that is the
# manifest. Kept here so one place still answers "which files matter".
# --------------------------------------------------------------------------

# The five v2 artefacts (A2). Frozen set, frozen names.
SERVING_V2 = {
    "dist/distributions.parquet": "distributions.parquet",
    "dist/remaining_distributions.parquet": "remaining_distributions.parquet",
    "dist/timetable.parquet": "timetable.parquet",
    "dist/replay.parquet": "replay.parquet",
    # Fog and congestion context only -- it can never move a probability
    # (CLAUDE.md). It is here so the deployed function and the local run read
    # the SAME readings.
    "data/weather_hourly.parquet": "weather_hourly.parquet",
}

# Added at U6, and the reason Finding A existed. `stations` and the weather
# grid are single files; the recent index is a PREFIX whose membership changes
# every refresh, which is why it is collected by directory and not listed.
SERVING_U = {
    "data/stations.parquet": "stations.parquet",
    "data/weather_grid.parquet": "weather_grid.parquet",
}

# key prefix -> local subdirectory. Every *.parquet under the local directory
# is collected; the manifest then names each file explicitly.
SERVING_PREFIXES = {
    "data/recent/": "recent",
}

# Back-compat: A1/A2 checkpoints import SERVING and assert on the v2 five.
SERVING = SERVING_V2

# What the Lambda execution role is actually ALLOWED to read, as applied to
# `GateTimeLambdaArtefactRead` on 19 Dec 2026. This list is a record, not a
# grant -- IAM is the grant -- and it exists so U6 can assert that every key
# this module can PUT IN A MANIFEST is a key the function may GET.
#
# That assertion is the one that was missing. Finding A shipped because an
# artefact was added to the serving set and nothing checked the permission to
# read it; the deployment then failed in production with a FileNotFoundError
# whose real cause was AccessDenied. A future artefact must fail a checkpoint
# instead, which is what GRANTED_READ makes possible.
GRANTED_READ = [
    "dist/*",
    "data/weather_hourly.parquet",
    "manifest.json",
    "data/stations.parquet",
    "data/weather_grid.parquet",
    "data/recent/*",
]


def granted(key: str) -> bool:
    """Whether `key` is matched by one of the granted resource patterns.

    Only the trailing "*" of an S3 resource ARN is meaningful here, and it
    matches across "/" -- which is why `data/recent/*` covers every dated file
    a future manifest may name, however many there are.
    """
    for pattern in GRANTED_READ:
        if pattern.endswith("*"):
            if key.startswith(pattern[:-1]):
                return True
        elif key == pattern:
            return True
    return False


def ungranted(directory: Path | None = None) -> list[str]:
    """Manifest keys the function is not permitted to read. Must always be empty."""
    m = read_manifest(directory)
    keys = ([e["key"] for e in m["artefacts"]] if m
            else list(SERVING_V2) + list(SERVING_U))
    return [k for k in keys + [MANIFEST_KEY] if not granted(k)]


# Written by A1, kept in the bucket for reproducibility, never read to serve.
ARCHIVE_ONLY = ["data/corridor_stops.parquet"]

# The deployment package.
DEPLOY = ["deploy/gatetime-api.zip"]


def local_dir() -> Path:
    """Where artefacts live for this process."""
    from gatetime import config
    return config.DATA


# --------------------------------------------------------------------------
# Building the manifest
# --------------------------------------------------------------------------

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def collect(directory: Path | None = None) -> list[dict]:
    """Every artefact present locally that the serving path is allowed to read.

    Returns one entry per FILE, including each day of the recent index, so the
    manifest is explicit about membership rather than implying it from a
    prefix. A prefix that shrinks (a pruned collection day) is then visible as
    a changed manifest, which a prefix listing alone would not be.
    """
    d = directory or local_dir()
    out: list[dict] = []
    for key, name in {**SERVING_V2, **SERVING_U}.items():
        p = d / name
        if p.exists():
            out.append({"key": key, "local": name,
                        "bytes": p.stat().st_size, "sha256": _sha256(p)})
    for prefix, sub in SERVING_PREFIXES.items():
        for p in sorted((d / sub).glob("*.parquet")):
            out.append({"key": f"{prefix}{p.name}", "local": f"{sub}/{p.name}",
                        "bytes": p.stat().st_size, "sha256": _sha256(p)})
    return sorted(out, key=lambda e: e["key"])


def version_of(entries: list[dict]) -> str:
    """A version derived from CONTENT, not from a clock.

    Two builds of identical bytes produce the same version, so a rebuild that
    changed nothing does not invalidate a warm container's state or a cache
    key. Keys are included, so adding or pruning a day changes the version even
    if every surviving file is untouched.
    """
    h = hashlib.sha256()
    for e in entries:
        h.update(e["key"].encode())
        h.update(b"\0")
        h.update(e["sha256"].encode())
        h.update(b"\n")
    return h.hexdigest()[:16]


def build_manifest(directory: Path | None = None) -> dict:
    entries = collect(directory)
    return {
        "version": version_of(entries),
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "artefact_count": len(entries),
        "total_bytes": sum(e["bytes"] for e in entries),
        "artefacts": entries,
    }


def write_manifest(directory: Path | None = None, manifest: dict | None = None) -> Path:
    d = directory or local_dir()
    m = manifest or build_manifest(d)
    p = d / MANIFEST_NAME
    p.write_text(json.dumps(m, indent=2), encoding="utf-8")
    return p


def read_manifest(directory: Path | None = None) -> dict | None:
    d = directory or local_dir()
    p = d / MANIFEST_NAME
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:                                      # noqa: BLE001
        return None


def local_version(directory: Path | None = None) -> str | None:
    m = read_manifest(directory)
    return m.get("version") if m else None


# --------------------------------------------------------------------------
# What is missing locally
# --------------------------------------------------------------------------

def missing(directory: Path | None = None) -> list[str]:
    """Serving artefacts absent locally.

    Driven by the manifest when there is one -- so it covers the recent index
    and the U-series files -- and by the v2 five when there is not. The
    fallback matters: `engine.load` picks its load path on `missing()`, and
    before U6 that question was only ever asked about five files.
    """
    d = directory or local_dir()
    m = read_manifest(d)
    if m:
        return [e["key"] for e in m["artefacts"] if not (d / e["local"]).exists()]
    return [key for key, name in SERVING_V2.items() if not (d / name).exists()]


def serving_bytes(directory: Path | None = None) -> int:
    d = directory or local_dir()
    m = read_manifest(d)
    names = ([e["local"] for e in m["artefacts"]] if m
             else list(SERVING_V2.values()))
    return sum((d / n).stat().st_size for n in names if (d / n).exists())


# --------------------------------------------------------------------------
# S3
# --------------------------------------------------------------------------

def _s3():
    import boto3                      # provided by the Lambda runtime
    return boto3.client("s3", region_name=REGION)


def fetch_remote_manifest(client=None) -> dict | None:
    """The manifest in S3, or None if it cannot be read.

    Never raises. A freshness check that throws would turn a transient S3 blip
    into a 500 on a request that the artefacts already on disk could have
    answered perfectly well.
    """
    try:
        s3 = client or _s3()
        body = s3.get_object(Bucket=BUCKET, Key=MANIFEST_KEY)["Body"].read()
        return json.loads(body)
    except Exception:                                      # noqa: BLE001
        return None


# How many artefacts to fetch at once on a cold start.
#
# Measured, not guessed. Seventeen SEQUENTIAL GETs of 20.8 MB put the deployed
# cold invocation at 11.99 s of a 15 s timeout (init 3 172 ms + duration
# 8 818 ms, 19 Dec). Three seconds of headroom on a request path whose whole
# job is to answer before a deadline is not headroom; one slow S3 day and the
# cold start is a 502 instead of an answer.
#
# Downloads are I/O-bound, so threads are the right tool and the GIL is not in
# the way. Eight is chosen to stay well inside the function's own memory
# envelope: each worker holds one artefact in memory while writing it, and the
# largest is about 2 MB.
DOWNLOAD_WORKERS = int(os.environ.get("GATETIME_DOWNLOAD_WORKERS", "8"))


def _download(entries: list[dict], into: Path, client=None) -> list[dict]:
    s3 = client or _s3()

    def one(e: dict) -> dict:
        dest = into / e["local"]
        dest.parent.mkdir(parents=True, exist_ok=True)     # prefix-aware
        body = s3.get_object(Bucket=BUCKET, Key=e["key"])["Body"].read()
        dest.write_bytes(body)
        return {"key": e["key"], "bytes": len(body)}

    if len(entries) < 2 or DOWNLOAD_WORKERS < 2:
        return [one(e) for e in entries]

    # botocore clients are thread-safe for calls on an existing client; it is
    # client CREATION that is not. One client, many threads, is the supported
    # pattern.
    from concurrent.futures import ThreadPoolExecutor
    workers = min(DOWNLOAD_WORKERS, len(entries))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        got = list(pool.map(one, entries))
    # Returned in the order asked for, so a caller may still compare against
    # the manifest positionally.
    return got


def ensure_local(directory: Path | None = None, client=None) -> dict:
    """Make every serving artefact present locally, downloading only what is not.

    Cold start. Prefers the remote manifest, so a Lambda gets the U-series
    artefacts and every day of the recent index; falls back to the v2 five when
    there is no manifest, which keeps an A2-era bucket loadable.

    Idempotent, and a no-op in development where the files are already on disk
    -- which is why the local run and the deployed function execute the same
    code path.
    """
    d = directory or local_dir()
    remote = fetch_remote_manifest(client) if _s3_enabled(client) else None
    if remote is None:
        # No manifest: behave exactly as A2 did.
        gaps = [k for k, n in SERVING_V2.items() if not (d / n).exists()]
        report = {"dir": str(d), "downloaded": [], "manifest": None,
                  "already_present": [k for k in SERVING_V2 if k not in gaps],
                  "bucket": BUCKET}
        if not gaps:
            return report
        d.mkdir(parents=True, exist_ok=True)
        report["downloaded"] = _download(
            [{"key": k, "local": SERVING_V2[k]} for k in gaps], d, client)
        return report

    gaps = [e for e in remote["artefacts"] if not (d / e["local"]).exists()]
    report = {"dir": str(d), "downloaded": [], "bucket": BUCKET,
              "manifest": remote["version"],
              "already_present": [e["key"] for e in remote["artefacts"]
                                  if (d / e["local"]).exists()]}
    if gaps:
        d.mkdir(parents=True, exist_ok=True)
        report["downloaded"] = _download(gaps, d, client)
    # Record the version we now hold, so the next check has something to
    # compare against. Written last: a manifest on disk must never describe
    # artefacts that are not beside it.
    if not missing(d):
        write_manifest(d, remote)
    return report


def _s3_enabled(client=None) -> bool:
    """Whether this process may read the artefact bucket.

    NOT the offline flag. `GATETIME_OFFLINE` means "fetch nothing from
    UPSTREAM" -- Hugging Face, RailRadar, Open-Meteo -- and it is set to "1" in
    the deployed Lambda to guarantee the network-free request path. S3 is not
    upstream: it is where the Lambda's own artefacts live, and reading it is
    the entire deployment model.

    Conflating the two is a mistake this module made for exactly one evening,
    and U6.5 caught it. With the offline flag gating these calls, the deployed
    function would have skipped the manifest at cold start (Finding A, intact)
    and never polled for a new version (Finding B, intact) -- while every local
    test passed, because locally the flag means what it says. The gate is
    therefore about S3 reachability and nothing else.

      - an explicit client (a test's stand-in) is permission in itself;
      - `GATETIME_ARTEFACT_S3` forces it on or off;
      - otherwise S3 is read when running in Lambda, and not when running on a
        developer machine, where the artefacts are already on disk and no
        checkpoint should ever touch AWS.
    """
    if client is not None:
        return True
    explicit = os.environ.get("GATETIME_ARTEFACT_S3")
    if explicit is not None:
        return explicit == "1"
    return bool(os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))


# --------------------------------------------------------------------------
# Validation -- what must be true before a refreshed dataset may serve
# --------------------------------------------------------------------------

class ValidationError(RuntimeError):
    """A staged dataset that must not be activated."""


def validate(directory: Path, manifest: dict) -> list[str]:
    """Check a staged dataset. Returns the checks that passed; raises on any failure.

    Deliberately strict and deliberately cheap: hashes first, because a short
    read or a truncated object is the likeliest failure and costs nothing to
    catch, then structure, because a file can be intact and still useless.
    """
    import pandas as pd
    from gatetime import config, recent

    passed: list[str] = []

    # 1. Every artefact the manifest names is present, the right size, and the
    #    right bytes. A truncated download is the failure this is here for.
    for e in manifest["artefacts"]:
        p = directory / e["local"]
        if not p.exists():
            raise ValidationError(f"{e['key']} is absent from the staged set")
        if p.stat().st_size != e["bytes"]:
            raise ValidationError(
                f"{e['key']} is {p.stat().st_size} bytes, manifest says {e['bytes']}")
        if _sha256(p) != e["sha256"]:
            raise ValidationError(f"{e['key']} does not match its manifest hash")
    passed.append(f"all {len(manifest['artefacts'])} artefacts match the manifest")

    # 2. The version in the manifest is the version its own contents imply.
    #    Catches a manifest edited by hand or assembled by something that did
    #    not hash what it uploaded.
    recomputed = version_of(sorted(manifest["artefacts"], key=lambda x: x["key"]))
    if recomputed != manifest["version"]:
        raise ValidationError(
            f"manifest version {manifest['version']} does not match its "
            f"contents ({recomputed})")
    passed.append("the manifest version matches its contents")

    # 3. The v2 five must be loadable and must carry the columns the frozen
    #    engines require. `sched_departure` is the U2b column whose absence is
    #    refused at load rather than served.
    for key, name in SERVING_V2.items():
        p = directory / name
        if not p.exists():
            raise ValidationError(f"{name} is absent: the v2 engines cannot load")
        try:
            pd.read_parquet(p)
        except Exception as exc:                           # noqa: BLE001
            raise ValidationError(f"{name} is not readable: {exc}") from exc
    tt = pd.read_parquet(directory / "timetable.parquet")
    if "sched_departure" not in tt.columns:
        raise ValidationError(
            "timetable.parquet has no sched_departure (the U2b column); "
            "it would be refused at cold start")
    passed.append("the five v2 artefacts load and the timetable carries sched_departure")

    # 4. The recent index: contiguous, within retention, and carrying the
    #    columns the U-series engines read. A gap here is a silent wrong
    #    answer in a feasibility verdict, not a crash.
    days = recent.local_days(directory)
    if not days:
        raise ValidationError("the staged set has no recent collection days")
    if len(days) > config.RECENT_DAYS:
        raise ValidationError(
            f"{len(days)} collection days exceeds the {config.RECENT_DAYS}-day "
            f"retention window")
    gapped = [str(days[i]) for i in range(len(days) - 1)
              if (days[i + 1] - days[i]).days != 1]
    if gapped:
        raise ValidationError(f"the recent index is not contiguous after {gapped}")
    stops = recent.load_days(n_days=config.RECENT_DAYS, data_dir=directory)
    absent = [c for c in recent.COLUMNS if c not in stops.columns]
    if absent:
        raise ValidationError(f"the recent index is missing columns: {absent}")
    if stops.empty:
        raise ValidationError("the recent index is empty")
    passed.append(f"the recent index is {len(days)} contiguous days, "
                  f"{len(stops):,} stop rows, all columns present")

    # 5. Completed journeys must be present AND a minority excluded. All-or-
    #    nothing means the leak-free filter has broken, in one direction or the
    #    other, and every historical count downstream is wrong.
    trips = recent.trips(stops)
    completed = int(trips["completed"].sum())
    if not (0 < completed < len(trips)):
        raise ValidationError(
            f"{completed} completed of {len(trips)} runs: the completed filter "
            f"is all-or-nothing, so leak-free history cannot be trusted")
    passed.append(f"{completed:,} completed of {len(trips):,} runs")

    # 6. The station master must cover the index.
    from gatetime import stations
    master = stations.master(directory)
    if master.n <= 0 or master.n_unlocated >= master.n:
        raise ValidationError(
            f"the station master is unusable: {master.n} codes, "
            f"{master.n_unlocated} without coordinates")
    passed.append(f"the station master has {master.n:,} codes")

    return passed


# --------------------------------------------------------------------------
# The refresh: stage, validate, activate
# --------------------------------------------------------------------------

_last_check: float = 0.0
_last_seen_version: str | None = None


def staging_dir(directory: Path) -> Path:
    return directory.parent / f"{directory.name}.staging"


def refresh(directory: Path | None = None, client=None,
            remote: dict | None = None) -> dict:
    """Bring this process's artefacts up to the remote version. Never raises.

    Stage -> validate -> activate. Nothing touches the live directory until
    every check has passed, so a refresh that fails for any reason leaves the
    previous valid dataset exactly as it was and still serving.
    """
    d = directory or local_dir()
    out: dict = {"refreshed": False, "from": local_version(d), "to": None,
                 "reason": None, "checks": [], "downloaded": 0}
    remote = remote if remote is not None else fetch_remote_manifest(client)
    if remote is None:
        out["reason"] = "the remote manifest could not be read"
        return out
    out["to"] = remote.get("version")
    if out["to"] == out["from"]:
        out["reason"] = "already at the remote version"
        return out

    stage = staging_dir(d)
    try:
        if stage.exists():
            shutil.rmtree(stage)
        stage.mkdir(parents=True, exist_ok=True)
        # Copy what we already hold whose hash still matches, so a refresh of
        # one collection day moves one file, not nineteen megabytes.
        have = {e["sha256"]: e for e in (read_manifest(d) or {}).get("artefacts", [])}
        fetch = []
        for e in remote["artefacts"]:
            mine = have.get(e["sha256"])
            src = (d / mine["local"]) if mine else None
            if src is not None and src.exists() and _sha256(src) == e["sha256"]:
                dest = stage / e["local"]
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
            else:
                fetch.append(e)
        if fetch and _s3_enabled(client):
            _download(fetch, stage, client)
        out["downloaded"] = len(fetch)

        out["checks"] = validate(stage, remote)
        write_manifest(stage, remote)

        # Atomic-enough activation: the previous directory is moved aside and
        # only removed once the new one is in place, so an interrupted swap
        # leaves a recoverable state rather than no dataset at all.
        previous = d.parent / f"{d.name}.previous"
        if previous.exists():
            shutil.rmtree(previous)
        if d.exists():
            d.rename(previous)
        try:
            stage.rename(d)
        except Exception:
            previous.rename(d)                 # put it back, then report
            raise
        shutil.rmtree(previous, ignore_errors=True)
        out["refreshed"] = True
        out["reason"] = "validated and activated"
        return out
    except Exception as exc:                               # noqa: BLE001
        out["reason"] = f"{type(exc).__name__}: {exc}"
        shutil.rmtree(stage, ignore_errors=True)
        return out


def check_and_refresh(directory: Path | None = None, client=None,
                      interval: int | None = None, force: bool = False) -> dict:
    """TTL-gated freshness check. The only thing a warm container calls.

    One S3 GET of the manifest per container per interval, and nothing at all
    in between. Returns a small report; callers act on `refreshed`.
    """
    global _last_check, _last_seen_version
    every = VERSION_CHECK_SECONDS if interval is None else interval
    now = time.time()
    if not force:
        if not VERSION_CHECK_ENABLED or not _s3_enabled(client):
            return {"checked": False, "refreshed": False, "reason": "disabled"}
        if now - _last_check < every:
            return {"checked": False, "refreshed": False,
                    "reason": f"checked {int(now - _last_check)}s ago"}
    _last_check = now
    remote = fetch_remote_manifest(client)
    if remote is None:
        return {"checked": True, "refreshed": False,
                "reason": "the remote manifest could not be read"}
    _last_seen_version = remote.get("version")
    if _last_seen_version == local_version(directory):
        return {"checked": True, "refreshed": False, "version": _last_seen_version,
                "reason": "already at the remote version"}
    report = refresh(directory, client, remote=remote)
    report["checked"] = True
    return report


def reset_check_state() -> None:
    """Forget when the last check happened. For tests, not for the request path."""
    global _last_check, _last_seen_version
    _last_check = 0.0
    _last_seen_version = None
