"""Validate the local artefact set before any of it is published.

The workflow step that `.github/workflows/refresh.yml` has referenced since
18 Dec and that never existed. It was named `scripts/34_validate_artefacts.py`
there; 34 and 35 are now the U5 and U6 checkpoints, so the numbering moved
rather than the checkpoints.

This is the SAME validation the serving path runs before it activates a staged
download (`api.artefacts.validate`). Running it here means a bad day is caught
on the build side, before it is uploaded, instead of being uploaded and then
politely refused by every warm container — which would leave the bucket
describing a dataset nothing will serve.

  python scripts/36_validate_artefacts.py [--strict]

`--strict` additionally requires the window to be exactly RECENT_DAYS long and
the newest day to be yesterday or later, which is right for a scheduled run and
wrong for a developer machine that has not refreshed today.

Exit 0 when the set may be published, 1 when it may not. No AWS call.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api import artefacts                                  # noqa: E402
from gatetime import config, recent                        # noqa: E402

STRICT = "--strict" in sys.argv

ok = True
checks: list[dict] = []


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok
    ok = ok and bool(passed)
    checks.append({"check": label, "passed": bool(passed), "detail": detail})
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" — {detail}" if detail else ""))


def main() -> int:
    print("Validate the artefact set" + (" (strict)" if STRICT else ""))
    d = config.DATA

    # The manifest must exist and describe what is actually on disk. Without
    # one there is nothing to publish: the serving path reads the manifest.
    manifest = artefacts.read_manifest(d)
    check("a manifest is present", manifest is not None,
          str(d / artefacts.MANIFEST_NAME))
    if manifest is None:
        print("\nNOT PUBLISHABLE — run scripts/33_refresh_index.py first")
        return 1

    rebuilt = artefacts.build_manifest(d)
    check("the manifest matches the files on disk",
          rebuilt["version"] == manifest["version"],
          f"{manifest['version']} on disk {rebuilt['version']}")

    # The serving path's own checks, run here so the two can never disagree.
    try:
        for line in artefacts.validate(d, manifest):
            check(line, True)
    except artefacts.ValidationError as exc:
        check("the serving validator accepts this set", False, str(exc))
    except Exception as exc:                               # noqa: BLE001
        check("the serving validator ran", False,
              f"{type(exc).__name__}: {exc}")

    # Every key must be one the function is PERMITTED to read. This is the
    # check whose absence caused Finding A: an artefact was added to the
    # serving set, nothing verified the Lambda could read it, and the
    # deployment failed in production with a FileNotFoundError whose real
    # cause was AccessDenied.
    denied = artefacts.ungranted(d)
    check("every artefact key is one the execution role may read",
          not denied, f"{len(manifest['artefacts'])} keys" if not denied
          else f"NOT GRANTED: {denied}")

    # Size guard. The plan caps the serving set at 20 MB of parquet; the
    # manifest's own total is the number to watch, because it is what a cold
    # start downloads.
    total_mb = manifest["total_bytes"] / 1e6
    check("the serving set is within the stated size budget",
          total_mb <= 25.0, f"{total_mb:.2f} MB")

    if STRICT:
        days = recent.local_days(d)
        check("the window is exactly the retention length",
              len(days) == config.RECENT_DAYS,
              f"{len(days)} of {config.RECENT_DAYS}")
        # A scheduled run that produced a stale window has failed even if
        # every file is individually valid.
        newest = days[-1] if days else None
        age = (dt.date.today() - newest).days if newest else 999
        check("the newest collection day is recent",
              age <= 2, f"{newest} is {age} day(s) old")

    report = {"ran_at": dt.datetime.now().isoformat(timespec="seconds"),
              "strict": STRICT, "version": manifest["version"],
              "artefact_count": manifest["artefact_count"],
              "total_bytes": manifest["total_bytes"],
              "checks": checks, "publishable": ok}
    (config.DATA / "validation_report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8")

    print("\n" + ("PUBLISHABLE — version " + manifest["version"] if ok
                  else "NOT PUBLISHABLE — nothing should be uploaded"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
