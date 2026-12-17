"""A2 helper — run every query through the real Lambda handler and dump JSON.

Deliberately uses ONLY what the deployment package contains: the Mangum entry
point, no TestClient, no httpx. That is what lets the same script run on the
development machine and inside a Linux environment loading the built package,
so the comparison is of the thing being shipped rather than of a local stand-in.

The clock is frozen here, in the harness, never in the application.

  python3 scripts/_a2_handler_probe.py <out.json>
Environment: GATETIME_LOAD, GATETIME_DATA
"""

from __future__ import annotations

import datetime as _dt
import json
import platform
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _a2_capture import FROZEN, QUERIES, _FrozenDatetime   # one source of truth


def event_for(path: str, params: dict) -> dict:
    qs = urllib.parse.urlencode({k: str(v) for k, v in params.items()})
    return {
        "version": "2.0", "routeKey": f"GET {path}", "rawPath": path,
        "rawQueryString": qs,
        "queryStringParameters": {k: str(v) for k, v in params.items()},
        "headers": {"host": "localhost", "accept": "application/json"},
        "requestContext": {
            "accountId": "801356803040", "apiId": "local",
            "domainName": "localhost",
            "http": {"method": "GET", "path": path, "protocol": "HTTP/1.1",
                     "sourceIp": "127.0.0.1", "userAgent": "a2-probe"},
            "requestId": "a2-probe", "routeKey": f"GET {path}",
            "stage": "$default", "time": "18/Dec/2026:06:30:00 +0530",
            "timeEpoch": int(FROZEN.timestamp() * 1000)},
        "isBase64Encoded": False,
    }


def main(out_path: str) -> int:
    import numpy
    import pandas
    import pyarrow

    from api import engine, main as api_main

    api_main.datetime = _FrozenDatetime

    t0 = time.perf_counter()
    engine.load()
    load_ms = (time.perf_counter() - t0) * 1000

    if api_main.handler is None:
        raise SystemExit("mangum is not importable: no Lambda entry point")

    out = {
        "platform": {
            "python": platform.python_version(),
            "system": platform.system(),
            "machine": platform.machine(),
            "pandas": pandas.__version__,
            "numpy": numpy.__version__,
            "pyarrow": pyarrow.__version__,
        },
        # Where the compiled dependencies actually came from, so a run that
        # claims to be exercising the built package can be shown to be doing so
        # rather than quietly importing the development environment's copies.
        "loaded_from": {
            m.__name__: str(Path(m.__file__).resolve().parent)
            for m in (pandas, numpy, pyarrow)
        },
        "mode": engine.mode(),
        "load_ms": load_ms,
        "responses": {},
    }
    for name, path, params in QUERIES:
        resp = api_main.handler(event_for(path, params), None)
        out["responses"][name] = {
            "status": resp["statusCode"],
            "json": json.loads(resp["body"]),
        }

    # The actual bug, driven the actual way: a rawQueryString with an
    # unencoded "+", which is what a hand-written curl or an unencoded
    # frontend produces. Mangum hands the query string to Starlette, which
    # decodes "+" to a space, so this is the real path, not a simulation.
    raw_path, raw_params = "/search", {
        "from": "LKO", "to": "NDLS", "date": "2026-12-20",
        "deadline": "2026-12-20T09:00:00+05:30", "last_mile_min": "45"}
    ev_raw = event_for(raw_path, raw_params)
    ev_raw["rawQueryString"] = "&".join(f"{k}={v}" for k, v in raw_params.items())
    ev_raw["queryStringParameters"] = None
    resp = api_main.handler(ev_raw, None)
    out["unencoded_plus"] = {"status": resp["statusCode"],
                             "json": json.loads(resp["body"]),
                             "raw_query": ev_raw["rawQueryString"]}

    # Warm-call latency, measured on the endpoint that does the most work.
    _, path, params = QUERIES[1]
    ev = event_for(path, params)
    timings = []
    for _ in range(5):
        t = time.perf_counter()
        api_main.handler(ev, None)
        timings.append((time.perf_counter() - t) * 1000)
    out["warm_ms"] = {"min": min(timings), "median": sorted(timings)[2],
                      "max": max(timings)}

    Path(out_path).write_text(json.dumps(out, indent=2, sort_keys=True),
                              encoding="utf-8")
    print(f"{out['platform']['system']} py{out['platform']['python']} "
          f"{engine.mode()}: load {load_ms:.0f} ms, warm median "
          f"{out['warm_ms']['median']:.0f} ms -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
