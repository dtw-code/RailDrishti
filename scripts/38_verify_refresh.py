"""Verify the LIVE API picked the refresh up, without a deployment.

The third workflow step that never existed, and the one that makes the whole
mechanism falsifiable. Everything before it proves the bucket is right. This
proves the running function noticed.

What it does: reads the version the bucket advertises, then polls the live
`/coverage` route until the API reports the same version — or until the
deadline passes, at which point the refresh has NOT reached production and the
run must fail, loudly, rather than report success because the upload worked.

The wait has to allow for the version-check interval
(`GATETIME_VERSION_CHECK_SECONDS`, 300) plus the time one container takes to
download and validate a staged copy. A container only checks on a request, so
this script's own polling is what prompts the check.

  python scripts/38_verify_refresh.py [--timeout 600] [--api URL]

Exit 0 when the live API serves the published version. No AWS credentials are
needed: it reads the public manifest through the API's own responses and the
bucket's version through S3 if credentials happen to be present.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

API = os.environ.get(
    "GATETIME_API",
    "https://kh1qigfraj.execute-api.ap-southeast-2.amazonaws.com")
for i, a in enumerate(sys.argv):
    if a == "--api" and i + 1 < len(sys.argv):
        API = sys.argv[i + 1]

TIMEOUT = 600
for i, a in enumerate(sys.argv):
    if a == "--timeout" and i + 1 < len(sys.argv):
        TIMEOUT = int(sys.argv[i + 1])


def get(path: str, timeout: int = 30) -> tuple[int, dict | None]:
    try:
        with urllib.request.urlopen(API + path, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception:                                      # noqa: BLE001
        return 0, None


def main() -> int:
    from api import artefacts
    from gatetime import config

    want = artefacts.local_version(config.DATA)
    if want is None:
        print("  no local manifest to verify against")
        return 1
    print(f"Verify the live API serves version {want}")
    print(f"  api: {API}")
    print(f"  the version check runs at most every "
          f"{artefacts.VERSION_CHECK_SECONDS}s, so allow for that")

    started = time.time()
    attempt = 0
    seen = None
    while time.time() - started < TIMEOUT:
        attempt += 1
        code, body = get("/coverage")
        if code == 200 and body:
            art = body.get("artefacts") or {}
            seen = art.get("version")
            engine_v = art.get("engine_version")
            elapsed = int(time.time() - started)
            print(f"  [{elapsed:4d}s] attempt {attempt}: disk={seen} "
                  f"engine={engine_v}")
            if seen == want and engine_v == want:
                # The engines were rebuilt too, not just the files swapped.
                print(f"\nthe live API serves {want}, engines included, "
                      f"after {elapsed}s and no deployment")
                return 0
        else:
            print(f"  [{int(time.time() - started):4d}s] attempt {attempt}: "
                  f"/coverage returned {code}")
        time.sleep(20)

    print(f"\nFAILED — after {TIMEOUT}s the live API still reports {seen}, "
          f"not {want}. The upload succeeded and the refresh did NOT reach "
          f"production; do not report this run as a success.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
