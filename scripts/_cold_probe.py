"""Measure a true cold start: interpreter import, then the first request.

Run as its own process by scripts/32_checkpoint_U3.py. Taking this number
inside the checkpoint would flatter the deployment, because that process has
had pandas and pyarrow resident since its own import -- and in Lambda the
import is most of a cold start.
"""
import json
import time

T0 = time.perf_counter()
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["GATETIME_OFFLINE"] = "1"
os.environ.setdefault("GATETIME_LOAD", "precomputed")

from fastapi.testclient import TestClient            # noqa: E402

import api.main as apimain                           # noqa: E402

IMPORT_S = time.perf_counter() - T0
CLIENT = TestClient(apimain.app)
PARAMS = {"from": "LKO", "to": "NDLS", "date": "2026-12-19",
          "deadline": "2026-12-20T12:00:00+05:30"}

t = time.perf_counter()
r = CLIENT.get("/recommend", params=PARAMS)
FIRST_S = time.perf_counter() - t

t = time.perf_counter()
CLIENT.get("/recommend", params=PARAMS)
WARM_S = time.perf_counter() - t

print(json.dumps({"status": r.status_code,
                  "import_s": round(IMPORT_S, 2),
                  "first_request_s": round(FIRST_S, 2),
                  "warm_request_s": round(WARM_S, 3),
                  "total_s": round(IMPORT_S + FIRST_S, 2)}))
