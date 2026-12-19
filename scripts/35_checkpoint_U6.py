"""Checkpoint U6 — the artefact manifest and the refresh lifecycle.

The repair for the two findings that stopped the U4 deployment on 19 Dec:

  Finding A  the serving path declared five v2 artefacts and none of the
             U-series ones, so five of the seven routes raised
             FileNotFoundError in a Lambda however much was uploaded to S3.
  Finding B  nothing on the request path ever asked S3 whether the dataset had
             moved, so a warm container served its cold-start artefacts until
             Lambda recycled it and the daily refresh never reached production.

Pass tests:
  U6.1   the manifest names every artefact the routes actually read
  U6.2   a cold start hydrates from the manifest, prefix included
  U6.3   every route answers from a manifest-hydrated directory  (Finding A)
  U6.4   a warm container picks up a refresh without redeployment  (Finding B)
  U6.5   the version check is TTL-gated, so it costs one GET per interval
  U6.6   a refreshed dataset is validated BEFORE it is activated
  U6.7   a failed refresh leaves the previous dataset serving
  U6.8   a dataset that fails validation is never published as a manifest
  U6.9   cache keys are version-aware, and a saved journey is not
  U6.10  the v2 contract is untouched, and /health still opens no socket

LOCAL ONLY. S3 is a local stand-in (`_FakeS3`) that serves bytes from a
directory and counts every GET, so the real download, staging, validation and
activation code runs unmodified. **No AWS resource is read, created or
modified by this checkpoint.**

Run:  .\\.venv\\Scripts\\python.exe scripts\\35_checkpoint_U6.py
"""

from __future__ import annotations

import io
import json
import os
import shutil
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

SCRATCH = Path(os.environ.get(
    "GATETIME_SCRATCH",
    r"C:\Users\KIIT\AppData\Local\Temp\claude\s\033430258798\scratchpad")) / "u6"

ok = True
notes: list[str] = []


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok
    ok = ok and bool(passed)
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" — {detail}" if detail else ""))


def note(text: str) -> None:
    notes.append(text)
    print(f"  [NOTE] {text}")


# --------------------------------------------------------------------------
# A local stand-in for S3. Only get_object is needed, because the serving path
# only ever reads -- which is itself worth asserting (U6.10).
# --------------------------------------------------------------------------

class _FakeS3:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.gets: list[str] = []

    def get_object(self, Bucket=None, Key=None):           # noqa: N803
        self.gets.append(Key)
        p = self.root / Key
        if not p.exists():
            raise FileNotFoundError(f"NoSuchKey: {Key}")
        return {"Body": io.BytesIO(p.read_bytes())}

    def reset(self) -> None:
        self.gets = []


def _event(path: str, query: str) -> dict:
    """An HTTP API v2 event carrying a RAW query string (U5's builder)."""
    pairs: dict[str, list[str]] = {}
    for part in query.split("&"):
        if not part:
            continue
        k, _, v = part.partition("=")
        pairs.setdefault(k, []).append(v)
    return {
        "version": "2.0", "routeKey": f"GET {path}", "rawPath": path,
        "rawQueryString": query,
        "queryStringParameters": {k: ",".join(v) for k, v in pairs.items()},
        "headers": {"host": "localhost", "accept": "application/json"},
        "requestContext": {
            "http": {"method": "GET", "path": path, "protocol": "HTTP/1.1",
                     "sourceIp": "127.0.0.1", "userAgent": "u6"},
            "requestId": "u6", "stage": "$default",
        },
        "isBase64Encoded": False,
    }


def lay_out_bucket(manifest: dict, source: Path, bucket: Path) -> None:
    """Put the bucket in the state a correct deployment would leave it in."""
    if bucket.exists():
        shutil.rmtree(bucket)
    for e in manifest["artefacts"]:
        dest = bucket / e["key"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / e["local"], dest)
    (bucket / "manifest.json").write_text(json.dumps(manifest, indent=2),
                                          encoding="utf-8")


def routes_for(client):
    """The eleven routes a deployment has to answer, with valid parameters."""
    return [
        ("v2 /health", "/health", {}),
        ("v2 /search", "/search",
         {"from": "LKO", "to": "NDLS", "date": "2026-12-22",
          "deadline": "2026-12-22T22:00:00"}),
        ("v2 /reassess", "/reassess",
         {"train_number": "12419", "dest_code": "NDLS", "date": "2026-12-22",
          "deadline": "2026-12-22T22:00:00", "observed_station": "CNB",
          "observed_delay_min": "30"}),
        ("v2 /replay", "/replay",
         {"from": "LKO", "to": "NDLS", "date": "2026-12-16",
          "deadline": "2026-12-16T22:00:00"}),
        ("v3 /coverage", "/coverage", {}),
        ("v3 /recommend", "/recommend",
         {"from": "LKO", "to": "NDLS", "date": "2026-12-22",
          "deadline": "2026-12-22T22:00:00"}),
        ("v3 /performance", "/trains/12229/performance", {}),
        ("v3 /forecast", "/forecast",
         {"train": "12419", "date": "2026-12-22"}),
        ("v3 /stations", "/stations", {"q": "LUCKNOW"}),
        ("U5 /legs", "/legs",
         {"from": "LKO", "to": "CNB", "date": "2026-12-22"}),
    ]


def feasibility(client):
    return client.get(
        "/feasibility?date=2026-12-22&leg=LKO-CNB-12419&leg=CNB-NDLS-12561"
        "&buffer=120&journeys=5")


def main() -> int:                                         # noqa: C901
    print("Checkpoint U6 — the artefact manifest and the refresh lifecycle")
    SCRATCH.mkdir(parents=True, exist_ok=True)

    from api import artefacts
    from gatetime import config, recent

    source = config.DATA
    live_manifest = artefacts.read_manifest(source)
    if live_manifest is None:
        print("  no manifest in data/ — run scripts/33_refresh_index.py first")
        return 1

    bucket = SCRATCH / "bucket"
    lay_out_bucket(live_manifest, source, bucket)

    # ---------------------------------------------------------------- U6.1
    print("\nU6.1  the manifest names every artefact the routes actually read")
    keys = {e["key"] for e in live_manifest["artefacts"]}
    locals_ = {e["local"] for e in live_manifest["artefacts"]}

    # The five v2 artefacts, which A2 declared and which must not be lost.
    check("the five v2 artefacts are in the manifest",
          set(artefacts.SERVING_V2) <= keys,
          f"{len(artefacts.SERVING_V2)} of {len(keys)} entries")
    # The three that Finding A was about.
    check("stations.parquet is in the manifest",
          "data/stations.parquet" in keys)
    check("weather_grid.parquet is in the manifest",
          "data/weather_grid.parquet" in keys)
    day_entries = [k for k in keys if k.startswith("data/recent/")]
    check("every collection day is named individually, not as a prefix",
          len(day_entries) == len(recent.local_days(source))
          and len(day_entries) == config.RECENT_DAYS,
          f"{len(day_entries)} days")
    # The archive must NOT be served: it is the 7 MB history A1 deliberately
    # kept off the request path.
    check("the archive-only history is not in the serving manifest",
          not any("corridor_stops" in k for k in keys),
          "corridor_stops.parquet stays archive-only")
    check("the version is derived from content, not from a clock",
          artefacts.version_of(live_manifest["artefacts"]) == live_manifest["version"],
          live_manifest["version"])

    # ---------------------------------------------------------------- U6.2
    print("\nU6.2  a cold start hydrates from the manifest, prefix included")
    cold = SCRATCH / "cold"
    if cold.exists():
        shutil.rmtree(cold)
    cold.mkdir(parents=True)
    s3 = _FakeS3(bucket)
    report = artefacts.ensure_local(cold, client=s3)
    check("an empty directory downloads every manifest artefact",
          len(report["downloaded"]) == len(live_manifest["artefacts"]),
          f"{len(report['downloaded'])} objects, "
          f"{live_manifest['total_bytes'] / 1e6:.1f} MB")
    check("the recent/ prefix lands as a directory of dated files",
          len(list((cold / "recent").glob("*.parquet"))) == config.RECENT_DAYS,
          f"{len(list((cold / 'recent').glob('*.parquet')))} files in recent/")
    check("nothing is reported missing afterwards",
          artefacts.missing(cold) == [], "missing() is empty")
    check("the hydrated directory records the version it holds",
          artefacts.local_version(cold) == live_manifest["version"],
          str(artefacts.local_version(cold)))
    s3.reset()
    again = artefacts.ensure_local(cold, client=s3)
    check("a second cold start downloads nothing but the manifest",
          again["downloaded"] == [] and len(s3.gets) == 1,
          f"{len(s3.gets)} GET(s): {s3.gets}")

    # ---------------------------------------------------------------- U6.3
    print("\nU6.3  every route answers from a manifest-hydrated directory")
    print("      (this is Finding A: five of these returned 500 before U6)")
    os.environ["GATETIME_DATA"] = str(cold)
    os.environ["GATETIME_OFFLINE"] = "1"
    for mod in [m for m in list(sys.modules)
                if m.startswith(("api", "gatetime"))]:
        del sys.modules[mod]
    from fastapi.testclient import TestClient
    import api.main as apimain
    client = TestClient(apimain.app, raise_server_exceptions=False)

    answered = []
    for name, path, params in routes_for(client):
        r = client.get(path, params=params)
        answered.append((name, r.status_code))
    r = feasibility(client)
    answered.append(("U5 /feasibility", r.status_code))
    bad = [f"{n} -> {c}" for n, c in answered if c != 200]
    check("all eleven routes answer 200",
          not bad, bad if bad else f"{len(answered)}/{len(answered)}")
    previously_broken = ["v3 /coverage", "v3 /recommend", "v3 /stations",
                         "U5 /legs", "U5 /feasibility"]
    fixed = [n for n, c in answered if n in previously_broken and c == 200]
    check("the five routes Finding A broke now answer",
          len(fixed) == len(previously_broken), ", ".join(fixed))

    # ---------------------------------------------------------------- U6.4
    print("\nU6.4  a warm container picks up a refresh without redeployment")
    print("      (this is Finding B)")
    import api.artefacts as art
    import api.engine as eng

    before_version = eng.artefact_version() or art.local_version(cold)
    # Make the bucket hold a genuinely different dataset: drop the oldest
    # collection day, exactly as a real refresh does after a prune.
    import copy
    newer = copy.deepcopy(live_manifest)
    dropped = sorted((e for e in newer["artefacts"]
                      if e["key"].startswith("data/recent/")),
                     key=lambda e: e["key"])[0]
    newer["artefacts"] = [e for e in newer["artefacts"] if e != dropped]
    newer["artefacts"].sort(key=lambda e: e["key"])
    newer["version"] = art.version_of(newer["artefacts"])
    newer["artefact_count"] = len(newer["artefacts"])
    newer["total_bytes"] = sum(e["bytes"] for e in newer["artefacts"])
    lay_out_bucket(newer, source, bucket)
    check("the bucket now advertises a different version",
          newer["version"] != before_version,
          f"{before_version} -> {newer['version']}")

    s3 = _FakeS3(bucket)
    art.reset_check_state()
    rep = art.check_and_refresh(cold, client=s3, interval=0, force=True)
    check("the warm container refreshed to the new version",
          rep.get("refreshed") is True and rep.get("to") == newer["version"],
          f"{rep.get('reason')}")
    check("the activated directory holds the new dataset",
          art.local_version(cold) == newer["version"]
          and len(list((cold / "recent").glob("*.parquet")))
          == config.RECENT_DAYS - 1,
          f"version {art.local_version(cold)}, "
          f"{len(list((cold / 'recent').glob('*.parquet')))} days")
    check("only the changed artefacts were downloaded, not all of them",
          rep.get("downloaded", 99) == 0,
          f"{rep.get('downloaded')} downloaded, the rest carried over by hash")
    # And the engines must be rebuilt, not just the files replaced.
    reloaded = eng.refresh_if_stale(force=True)
    eng.load(force=True)
    check("the engines reload onto the new artefact version",
          eng.artefact_version() == newer["version"],
          f"engine now at {eng.artefact_version()}")
    check("every route still answers after the refresh",
          all(client.get(p, params=q).status_code == 200
              for _, p, q in routes_for(client))
          and feasibility(client).status_code == 200,
          "eleven routes, post-refresh")

    # ---------------------------------------------------------------- U6.5
    print("\nU6.5  the version check is TTL-gated")
    # The deployed Lambda runs with GATETIME_OFFLINE=1 (read from the live
    # function configuration on 19 Dec). That flag must NOT disable the
    # artefact layer: it means "fetch nothing from upstream", and S3 is where
    # the function's own artefacts live. An earlier cut of this module gated
    # S3 on it, which would have left BOTH findings unfixed in production
    # while every local test passed. Asserted here, against the live value.
    check("the live Lambda's offline flag does not disable the version check",
          os.environ.get("GATETIME_OFFLINE") == "1"
          and art._s3_enabled(client=_FakeS3(bucket)) is True,
          "offline=1 and S3 still reachable")
    check("a developer machine still reads no S3 of its own accord",
          art._s3_enabled() is False,
          "no AWS_LAMBDA_FUNCTION_NAME, no GATETIME_ARTEFACT_S3")
    art.reset_check_state()
    s3.reset()
    first = art.check_and_refresh(cold, client=s3, interval=300)
    gets_after_first = len(s3.gets)
    suppressed = [art.check_and_refresh(cold, client=s3, interval=300)
                  for _ in range(25)]
    check("the first call inside the interval reads the manifest once",
          gets_after_first == 1, f"{gets_after_first} GET")
    check("25 further calls in the same interval read nothing",
          len(s3.gets) == gets_after_first,
          f"{len(s3.gets)} GET(s) in total")
    check("the suppressed calls say why, and claim no refresh",
          all(c["checked"] is False and c["refreshed"] is False
              for c in suppressed),
          suppressed[0]["reason"])
    check("the interval is five minutes by default",
          art.VERSION_CHECK_SECONDS == 300,
          f"{art.VERSION_CHECK_SECONDS}s")
    per_day = 86400 / art.VERSION_CHECK_SECONDS
    note(f"at most {per_day:.0f} manifest GETs per container per day "
         f"({per_day / 20000:.2%} of the 20,000-request S3 free tier)")

    # ---------------------------------------------------------------- U6.6
    print("\nU6.6  a refreshed dataset is validated BEFORE it is activated")
    passed = art.validate(cold, art.read_manifest(cold))
    check("the live dataset passes every validation check",
          len(passed) >= 6, f"{len(passed)} checks")
    for line in passed:
        print(f"         · {line}")

    # Each failure mode, induced one at a time in a throwaway copy.
    def staged_copy() -> Path:
        d = SCRATCH / "probe"
        if d.exists():
            shutil.rmtree(d)
        shutil.copytree(cold, d)
        return d

    def rejects(label: str, mutate) -> None:
        d = staged_copy()
        m = art.read_manifest(d)
        mutate(d, m)
        try:
            art.validate(d, m)
            check(label, False, "validation accepted it")
        except art.ValidationError as exc:
            check(label, True, str(exc)[:88])
        except Exception as exc:                           # noqa: BLE001
            check(label, False, f"wrong exception: {type(exc).__name__}: {exc}")

    rejects("a truncated artefact is rejected",
            lambda d, m: (d / m["artefacts"][0]["local"]).write_bytes(b"xx"))
    rejects("an artefact with the wrong bytes is rejected",
            lambda d, m: (d / m["artefacts"][0]["local"]).write_bytes(
                b"\0" * m["artefacts"][0]["bytes"]))
    rejects("a missing artefact is rejected",
            lambda d, m: (d / m["artefacts"][-1]["local"]).unlink())
    rejects("a manifest whose version contradicts its contents is rejected",
            lambda d, m: m.update({"version": "deadbeefdeadbeef"}))

    def break_contiguity(d, m):
        days = sorted((d / "recent").glob("*.parquet"))
        victim = days[len(days) // 2]
        victim.unlink()
        m["artefacts"] = [e for e in m["artefacts"]
                          if not e["local"].endswith(victim.name)]
        m["version"] = art.version_of(sorted(m["artefacts"],
                                             key=lambda e: e["key"]))
    rejects("a gap in the collection window is rejected", break_contiguity)

    def strip_sched_departure(d, m):
        import pandas as pd
        p = d / "timetable.parquet"
        df = pd.read_parquet(p).drop(columns=["sched_departure"])
        df.to_parquet(p, index=False)
        for e in m["artefacts"]:
            if e["local"] == "timetable.parquet":
                e["bytes"] = p.stat().st_size
                e["sha256"] = art._sha256(p)
        m["version"] = art.version_of(sorted(m["artefacts"],
                                             key=lambda e: e["key"]))
    rejects("a timetable without sched_departure is rejected (the U2b column)",
            strip_sched_departure)

    # ---------------------------------------------------------------- U6.7
    print("\nU6.7  a failed refresh leaves the previous dataset serving")
    good_version = art.local_version(cold)
    good_days = sorted(p.name for p in (cold / "recent").glob("*.parquet"))
    good_bytes = {p.name: p.stat().st_size
                  for p in cold.rglob("*.parquet")}

    # A bucket that advertises a new version but serves a corrupt artefact:
    # the exact shape of a bad upstream day reaching production.
    bad_bucket = SCRATCH / "bad-bucket"
    broken = copy.deepcopy(newer)
    broken["artefacts"] = [dict(e) for e in broken["artefacts"]]
    target = next(e for e in broken["artefacts"]
                  if e["local"] == "stations.parquet")
    target["sha256"] = "0" * 64                 # will never match the bytes
    broken["version"] = art.version_of(sorted(broken["artefacts"],
                                              key=lambda e: e["key"]))
    lay_out_bucket(broken, source, bad_bucket)
    bad_s3 = _FakeS3(bad_bucket)
    art.reset_check_state()
    fail = art.check_and_refresh(cold, client=bad_s3, interval=0, force=True)

    check("the refresh is refused",
          fail.get("refreshed") is False, str(fail.get("reason"))[:88])
    check("it says WHY, naming the artefact",
          "stations.parquet" in str(fail.get("reason")),
          str(fail.get("reason"))[:88])
    check("the live version did not move",
          art.local_version(cold) == good_version, str(good_version))
    check("every collection day survived",
          sorted(p.name for p in (cold / "recent").glob("*.parquet"))
          == good_days, f"{len(good_days)} days intact")
    check("every surviving file is byte-for-byte unchanged",
          {p.name: p.stat().st_size for p in cold.rglob("*.parquet")}
          == good_bytes, f"{len(good_bytes)} files")
    check("no staging directory is left behind",
          not art.staging_dir(cold).exists(),
          "staging cleaned up")
    check("the engines were NOT reloaded onto the bad dataset",
          fail.get("engines_reloaded", False) is False,
          "engines untouched")
    check("and the API still answers on the previous dataset",
          all(client.get(p, params=q).status_code == 200
              for _, p, q in routes_for(client))
          and feasibility(client).status_code == 200,
          "eleven routes, after a failed refresh")

    # ---------------------------------------------------------------- U6.8
    print("\nU6.8  a dataset that fails validation is never published")
    src = (ROOT / "scripts" / "33_refresh_index.py").read_text(encoding="utf-8")
    check("the refresh writes a manifest only when verification passed",
          "if ok:" in src and "manifest NOT written" in src,
          "guarded by the run's own ok flag")
    check("a failed run says the previous version stays published",
          "stays published" in src)
    check("the fetch still proves each day landed before counting it",
          "every day reported as fetched is on disk" in src,
          "the 19 Dec guard is still in place")
    check("and pruning still only happens after the fetches landed",
          "prune skipped" in src)

    # --------------------------------------------------------------- U6.8b
    print("\nU6.8b the permissions cover what the manifest can name, and the "
          "workflow\n      references only files that exist")
    # Finding A in one assertion. An artefact added to the serving set without
    # a matching read permission must fail HERE, not in production with a
    # FileNotFoundError whose real cause is AccessDenied.
    check("every key in the live manifest is readable by the execution role",
          art.ungranted(source) == [],
          f"{len(live_manifest['artefacts'])} keys, none ungranted")
    # And for FUTURE manifests: the generator's whole key space, not just
    # today's instance. A new dated day is covered by the prefix; a new
    # artefact of a new NAME is not, and must be caught.
    future_keys = (list(art.SERVING_V2) + list(art.SERVING_U)
                   + [f"{pfx}2027-07-04.parquet" for pfx in art.SERVING_PREFIXES]
                   + [art.MANIFEST_KEY])
    uncovered = [k for k in future_keys if not art.granted(k)]
    check("the whole key space the manifest generator can emit is covered",
          not uncovered, f"{len(future_keys)} patterns" if not uncovered
          else f"NOT GRANTED: {uncovered}")
    check("a collection day far in the future is already covered",
          art.granted("data/recent/2031-01-01.parquet"))
    check("an artefact nobody granted is NOT silently allowed",
          not art.granted("data/something_new.parquet"))
    check("the archive-only history stays off the serving grant",
          not art.granted("data/corridor_stops.parquet"),
          "the 7 MB history A1 kept off the request path")

    # The workflow referenced four files that did not exist for a month.
    wf = ROOT / ".github" / "workflows" / "refresh.yml"
    wf_src = wf.read_text(encoding="utf-8")
    import re as _re
    refs = sorted(set(_re.findall(
        r"(?:scripts/[\w.]+\.py|requirements-[\w.]+\.txt)", wf_src)))
    # Only the lines that actually RUN something count; the header names the
    # old paths on purpose, as the record of what was wrong.
    run_refs = sorted({r for line in wf_src.splitlines()
                       if line.strip().startswith(("run:", "python "))
                       or "python scripts/" in line
                       for r in _re.findall(
                           r"(?:scripts/[\w.]+\.py|requirements-[\w.]+\.txt)", line)})
    absent = [r for r in run_refs if not (ROOT / r).exists()]
    check("every file the workflow RUNS exists",
          not absent, f"{len(run_refs)} referenced" if not absent
          else f"ABSENT: {absent}")
    check("the schedule is disabled until it has been validated end to end",
          _re.search(r"^\s*#\s*-\s*cron:", wf_src, _re.M) is not None
          and _re.search(r"^\s+- cron:", wf_src, _re.M) is None,
          "cron commented out, workflow_dispatch only")
    check("the workflow still assumes a role and holds no access key",
          "role-to-assume" in wf_src
          and "AWS_SECRET_ACCESS_KEY" not in wf_src
          and "aws_access_key" not in wf_src.lower(),
          "OIDC only")
    note(f"the workflow's header names the four paths that were missing "
         f"({len(refs) - len(run_refs)} of them) as the record of the defect")

    # ---------------------------------------------------------------- U6.9
    print("\nU6.9  cache keys are version-aware, and a saved journey is not")
    from gatetime import cachestore
    ctx_a = cachestore.scoped("gt:ctx:LKO-CNB:9", version="aaaaaaaaaaaaaaaa")
    ctx_b = cachestore.scoped("gt:ctx:LKO-CNB:9", version="bbbbbbbbbbbbbbbb")
    check("a derived value's key changes with the artefact version",
          ctx_a != ctx_b, f"{ctx_a}  vs  {ctx_b}")
    check("the kind is still readable at position 1, so TTLs still apply",
          cachestore.kind_of(ctx_a) == cachestore.KIND_CONTEXT
          and cachestore.MemoryStore().ttl_for(ctx_a)
          == cachestore.TTL_BY_KIND[cachestore.KIND_CONTEXT],
          f"kind={cachestore.kind_of(ctx_a)}")
    trip_a = cachestore.scoped("gt:trip:abc123", version="aaaaaaaaaaaaaaaa")
    trip_b = cachestore.scoped("gt:trip:abc123", version="bbbbbbbbbbbbbbbb")
    check("a SAVED JOURNEY is not versioned, so a refresh never orphans it",
          trip_a == trip_b == "gt:trip:abc123", trip_a)
    check("a saved journey still has no TTL at all",
          cachestore.MemoryStore().ttl_for(trip_a) is None,
          "no ttl attribute is written")
    # And the scoping must actually separate values in a live store.
    store = cachestore.MemoryStore()
    store.write(cachestore.scoped("gt:ctx:X:1", version="1111111111111111"), {"v": 1})
    check("a value cached under one version is invisible under the next",
          store.read(cachestore.scoped("gt:ctx:X:1",
                                       version="2222222222222222")) is None,
          "the stale entry is orphaned, not served")

    # ---------------------------------------------------------------- U6.10
    print("\nU6.10 the v2 contract is untouched, and /health opens no socket")
    warm = client.get("/search", params={
        "from": "LKO", "to": "NDLS", "date": "2026-12-22",
        "deadline": "2026-12-22T22:00:00"})
    warm2 = client.get("/search", params={
        "from": "LKO", "to": "NDLS", "date": "2026-12-22",
        "deadline": "2026-12-22T22:00:00"})
    check("two warm /search calls are byte-identical",
          warm.content == warm2.content, f"{len(warm.content)} bytes")
    check("/search still declares contract 2.0",
          warm.json()["contract_version"] == "2.0")
    h = client.get("/health")
    check("/health still declares 2.0 and its fields are unchanged",
          h.json()["contract_version"] == "2.0"
          and set(h.json()) == {"status", "contract_version", "engines_loaded",
                                "load_mode", "artefact_present",
                                "artefact_bytes", "as_of", "checked_at"},
          f"{len(h.json())} fields, none added")

    # /health must not be on the freshness path at all.
    check("/health is excluded from the freshness middleware",
          "/health" in apimain._NO_REFRESH_PATHS,
          "excluded by path")

    # Through the Lambda handler, not the test client. U5.10 settled this:
    # the test client's own transport opens sockets, so refusing them around a
    # TestClient call measures httpx and asyncio's self-pipe, not the route.
    attempts: list[str] = []

    class NoSockets(socket.socket):
        def __init__(self, *a, **k):
            attempts.append("socket()")
            raise OSError("network removed for this check")

    def no_gai(*a, **k):
        attempts.append("getaddrinfo()")
        raise OSError("DNS removed for this check")

    cases = [
        ("/health", ""),
        ("/search", "from=LKO&to=NDLS&date=2026-12-22"
                    "&deadline=2026-12-22T22%3A00%3A00"),
        ("/feasibility", "date=2026-12-22&leg=LKO-CNB-12419"
                         "&leg=CNB-NDLS-12561&buffer=120&journeys=5"),
    ]
    # Warm first: a cold container's S3 download is a deployment concern, and
    # this assertion is about the SERVING path.
    for path, query in cases:
        apimain.handler(_event(path, query), None)

    real = (socket.socket, socket.getaddrinfo, socket.create_connection)
    socket.socket, socket.getaddrinfo, socket.create_connection = (
        NoSockets, no_gai, no_gai)
    try:
        codes = {path: apimain.handler(_event(path, query), None)["statusCode"]
                 for path, query in cases}
    finally:
        (socket.socket, socket.getaddrinfo, socket.create_connection) = real
    check("every route answers 200 with the network removed",
          set(codes.values()) == {200},
          ", ".join(f"{k} {v}" for k, v in codes.items()))
    check("not one socket was opened serving them",
          not attempts, f"{len(attempts)} attempt(s)")
    note("the freshness check is TTL-gated, so a warm container inside its "
         "interval opens no socket at all; the check itself is the one GET "
         "per interval measured in U6.5")

    # The serving path must only ever READ from S3.
    src_art = (ROOT / "api" / "artefacts.py").read_text(encoding="utf-8")
    writes = [w for w in ("put_object", "delete_object", "upload_file",
                          "create_bucket", "put_bucket") if w in src_art]
    check("the serving path never writes to S3",
          not writes, "only get_object is used" if not writes else str(writes))

    # ------------------------------------------------------------------
    print()
    for n in notes:
        print(f"  {len(notes)} stated limitation(s)" if False else "", end="")
    report = {
        "manifest_version": live_manifest["version"],
        "artefact_count": live_manifest["artefact_count"],
        "total_bytes": live_manifest["total_bytes"],
        "version_check_seconds": art.VERSION_CHECK_SECONDS,
        "notes": notes,
    }
    (config.DATA / "u6_report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8")
    print(f"  {len(notes)} note(s); report written to "
          f"{config.DATA / 'u6_report.json'}")
    print("\n" + ("U6 PASSED — the artefact layer is manifest-driven and a "
                  "refresh reaches warm containers."
                  if ok else "U6 FAILED — fix the above before U4."))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
