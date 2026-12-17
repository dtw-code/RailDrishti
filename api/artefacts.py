"""The artefact manifest, and how a cold start gets hold of it (checkpoint A2).

One declaration of what lives in S3 and what the serving path is allowed to
read. A1 proved the engines reproduce from the compact artefacts; this module
is how they reach a Lambda, which has a read-only package and a writable
/tmp.

Nothing here imports pandas or the engines, so `/health` stays cheap.
"""

from __future__ import annotations

import os
from pathlib import Path

BUCKET = os.environ.get("GATETIME_BUCKET", "gatetime-artefacts-801356803040")
REGION = os.environ.get("GATETIME_REGION", "ap-southeast-2")

# Served at request time. Every one of these is small on purpose: the 7 MB
# corridor history is deliberately NOT here (A1), and adding it back would undo
# the cold start this checkpoint exists to make possible.
SERVING = {
    "dist/distributions.parquet": "distributions.parquet",
    "dist/remaining_distributions.parquet": "remaining_distributions.parquet",
    "dist/timetable.parquet": "timetable.parquet",
    "dist/replay.parquet": "replay.parquet",
    # Fog and congestion context only -- it can never move a probability
    # (CLAUDE.md). It is here so the deployed function and the local run read
    # the SAME readings; a Lambda that fetched Open-Meteo live would produce a
    # different context block and byte-identical comparison would be
    # impossible, quite apart from putting a 120 s timeout on the request path.
    "data/weather_hourly.parquet": "weather_hourly.parquet",
}

# Written by A1, kept in the bucket for reproducibility, never read to serve.
ARCHIVE_ONLY = ["data/corridor_stops.parquet"]

# The A2 deployment package. Declared here so the A1 checkpoint can tell a
# known object from a stray upload.
DEPLOY = ["deploy/gatetime-api.zip"]


def local_dir() -> Path:
    """Where artefacts live for this process."""
    from gatetime import config
    return config.DATA


def missing(directory: Path | None = None) -> list[str]:
    d = directory or local_dir()
    return [key for key, name in SERVING.items() if not (d / name).exists()]


def ensure_local(directory: Path | None = None) -> dict:
    """Make every serving artefact present locally, downloading only what is not.

    Returns what it did, so a cold start can log it. Idempotent, and a no-op in
    development where the files are already on disk -- which is why the local
    run and the deployed function execute the same code path.
    """
    d = directory or local_dir()
    gaps = missing(d)
    report = {"dir": str(d), "downloaded": [], "already_present":
              [k for k in SERVING if k not in gaps], "bucket": BUCKET}
    if not gaps:
        return report

    import boto3                      # provided by the Lambda runtime
    s3 = boto3.client("s3", region_name=REGION)
    d.mkdir(parents=True, exist_ok=True)
    for key in gaps:
        body = s3.get_object(Bucket=BUCKET, Key=key)["Body"].read()
        (d / SERVING[key]).write_bytes(body)
        report["downloaded"].append({"key": key, "bytes": len(body)})
    return report


def serving_bytes(directory: Path | None = None) -> int:
    d = directory or local_dir()
    return sum((d / name).stat().st_size
               for name in SERVING.values() if (d / name).exists())
