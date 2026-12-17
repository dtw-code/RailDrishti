"""A2 helper — capture the v2 envelopes for a fixed set of queries.

Run in its own process per load path, because the engine state and the data
directory are resolved at import. The clock is frozen HERE, in the harness,
never in the application: with `now` fixed, two load paths must produce
byte-identical JSON with nothing normalised away, which is a far stronger claim
than comparing after blanking the timestamps.

  py -3.11 scripts/_a2_capture.py <out.json>
Environment: GATETIME_LOAD=history|precomputed, GATETIME_DATA=<dir>
"""

from __future__ import annotations

import datetime as _dt
import json
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

FROZEN = _dt.datetime(2026, 12, 18, 6, 30, 0,
                      tzinfo=_dt.timezone(_dt.timedelta(hours=5, minutes=30)))

# The queries. Deterministic given a frozen clock: no live source is consulted
# that is not already on disk, and no deadline straddles `now` by accident.
QUERIES = [
    ("health", "/health", {}),
    ("search", "/search", {
        "from": "LKO", "to": "NDLS", "date": "2026-12-20",
        "deadline": "2026-12-20T09:00:00+05:30", "last_mile_min": 45}),
    ("search_no_weather", "/search", {
        "from": "LKO", "to": "ANVT", "date": "2026-12-21",
        "deadline": "2026-12-21T11:30:00+05:30", "weather": "false"}),
    ("reassess_tier1", "/reassess", {
        "train_number": "12229", "dest_code": "NDLS", "date": "2026-12-20",
        "deadline": "2026-12-20T09:00:00+05:30"}),
    # 12229 is an OVERNIGHT run: a journey starting on the 17th arrives on the
    # 18th. A deadline on the departure date is already behind the scheduled
    # arrival, which Tier 1 correctly calls impossible and never reaches Tier 2.
    ("reassess_tier2", "/reassess", {
        "train_number": "12229", "dest_code": "NDLS", "date": "2026-12-17",
        "deadline": "2026-12-18T09:00:00+05:30", "last_mile_min": 30,
        "observed_station": "CNB", "observed_delay_min": 95,
        "observed_at": "2026-12-18T05:10:00+05:30"}),
    ("reassess_unknown", "/reassess", {
        "train_number": "99999", "dest_code": "NDLS", "date": "2026-12-20",
        "deadline": "2026-12-20T09:00:00+05:30"}),
    ("replay", "/replay", {"date": "2026-12-10", "from": "LKO", "to": "NDLS"}),
    ("replay_missing", "/replay", {"date": "2020-01-01"}),
    # A2.8 — a "+" that was never encoded arrives as a space. This must be a
    # 422, never a quietly different deadline.
    ("deadline_mangled_offset", "/search", {
        "from": "LKO", "to": "NDLS", "date": "2026-12-20",
        "deadline": "2026-12-20T09:00:00 05:30"}),
    ("observed_at_mangled_offset", "/reassess", {
        "train_number": "12229", "dest_code": "NDLS", "date": "2026-12-17",
        "deadline": "2026-12-18T09:00:00+05:30",
        "observed_station": "CNB", "observed_delay_min": 95,
        "observed_at": "2026-12-18T05:10:00 05:30"}),
    # The same deadline written three legitimate ways must agree.
    ("deadline_as_utc", "/search", {
        "from": "LKO", "to": "NDLS", "date": "2026-12-20",
        "deadline": "2026-12-20T03:30:00Z", "last_mile_min": 45}),
    ("invalid_station", "/search", {
        "from": "XXXX", "to": "NDLS", "date": "2026-12-20",
        "deadline": "2026-12-20T09:00:00+05:30"}),
]


class _FrozenDatetime(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return FROZEN.astimezone(tz) if tz else FROZEN.replace(tzinfo=None)


def main(out_path: str) -> int:
    from fastapi.testclient import TestClient

    from api import engine, main as api_main

    api_main.datetime = _FrozenDatetime          # harness only

    t0 = time.perf_counter()
    engine.load()
    load_ms = (time.perf_counter() - t0) * 1000

    client = TestClient(api_main.app)
    out = {"mode": engine.mode(), "load_ms": load_ms, "responses": {}}
    for name, path, params in QUERIES:
        r = client.get(path, params=params)
        out["responses"][name] = {"status": r.status_code, "json": r.json()}

    # The same /search again, straight through the real Lambda entry point, so
    # the handler is exercised rather than assumed. The repeat below it is
    # taken FIRST: the context cache is process-wide, so the second identical
    # search is a cache hit by design (A4 depends on that) and comparing a warm
    # handler call against a cold ASGI call would report a difference that is
    # the cache working correctly.
    if api_main.handler is not None:
        name, path, params = QUERIES[1]
        repeat = client.get(path, params=params)      # exactly one call
        out["responses"]["search_repeat"] = {
            "status": repeat.status_code, "json": repeat.json()}
        event = {
            "version": "2.0", "routeKey": f"GET {path}", "rawPath": path,
            # urlencode, not a naive join: a raw "+" in the deadline offset is
            # a SPACE in a query string, which silently shifts the deadline by
            # hours. See the A2 result in PLAN.md.
            "rawQueryString": urllib.parse.urlencode(
                {k: str(v) for k, v in params.items()}),
            "queryStringParameters": {k: str(v) for k, v in params.items()},
            "headers": {"host": "localhost", "accept": "application/json"},
            "requestContext": {
                "accountId": "801356803040", "apiId": "local",
                "domainName": "localhost", "http": {
                    "method": "GET", "path": path, "protocol": "HTTP/1.1",
                    "sourceIp": "127.0.0.1", "userAgent": "a2-checkpoint"},
                "requestId": "a2-local", "routeKey": f"GET {path}",
                "stage": "$default", "time": "18/Dec/2026:06:30:00 +0530",
                "timeEpoch": int(FROZEN.timestamp() * 1000)},
            "isBase64Encoded": False,
        }
        resp = api_main.handler(event, None)
        out["handler"] = {"statusCode": resp["statusCode"],
                          "json": json.loads(resp["body"])}

    Path(out_path).write_text(json.dumps(out, indent=2, sort_keys=True),
                              encoding="utf-8")
    print(f"{engine.mode()} -> {out_path} ({load_ms:.0f} ms to load)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
