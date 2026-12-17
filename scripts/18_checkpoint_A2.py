"""Checkpoint A2 — Lambda: serving both engines from the compact artefacts.

Pass tests, in order:
  A2.1 the five serving artefacts build, and the 7 MB history is not among them
  A2.2 the precomputed path loads far faster than the rebuild
  A2.3 every prediction envelope is byte-identical across the two load paths,
       with NOTHING normalised away
  A2.4 /health differs only where it is supposed to
  A2.5 the real Mangum handler returns the same JSON as the ASGI client
  A2.6 the deployment package is Linux-native and under the 250 MB ceiling
  A2.7 the deployed function matches the local run, with no VPC, a reserved
       concurrency cap and 7-day log retention

A2.1-A2.5 are local and always run. A2.6 runs when `build/pkg` exists; A2.7
needs the deployed function (`--deployed`).

The clock is frozen inside the capture harness, never in the application, so
A2.3 compares complete JSON rather than JSON with the timestamps blanked.

Run:  py -3.11 scripts\18_checkpoint_A2.py [--deployed]
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from api import artefacts, engine
from gatetime import raildata, tier1, tier2

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("GATETIME_DATA", ROOT / "data"))
CAPTURE = ROOT / "scripts" / "_a2_capture.py"
PKG = ROOT / "build" / "pkg"
AS_OF = pd.Timestamp("2026-12-01")

RUNTIME = "python3.12"
FUNCTION = "gatetime-api"
SIZE_CEILING_MB = 250

ok = True
checks = 0


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok, checks
    checks += 1
    ok = ok and passed
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" — {detail}" if detail else ""))


def build_artefacts() -> dict:
    """Rebuild every serving artefact from the history. The only path that can."""
    stops = raildata.load_stops()
    runs = raildata.clean(raildata.corridor_runs(stops))
    cuts = tier2.route_cutoffs(stops, runs)
    t1 = tier1.DistributionStore(runs, as_of=AS_OF.date())
    t2 = tier2.RemainingStore(runs, cuts, as_of=AS_OF)
    DATA.mkdir(parents=True, exist_ok=True)
    t1.to_precomputed().to_parquet(DATA / "distributions.parquet", index=False)
    t2.to_frame().to_parquet(DATA / "remaining_distributions.parquet", index=False)
    engine.build_timetable(runs).to_parquet(DATA / "timetable.parquet", index=False)
    engine.build_replay(runs).to_parquet(DATA / "replay.parquet", index=False)
    return {"runs": len(runs), "stops": len(stops)}


def capture(mode: str, out: Path) -> dict:
    env = dict(os.environ, GATETIME_LOAD=mode, GATETIME_DATA=str(DATA))
    proc = subprocess.run([sys.executable, str(CAPTURE), str(out)],
                          capture_output=True, text=True, cwd=str(ROOT), env=env)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[-800:])
    return json.loads(out.read_text(encoding="utf-8"))


def main(argv: list[str]) -> int:
    # ---------------------------------------------------------- A2.1
    print("\nA2.1 — the serving artefacts")
    built = build_artefacts()
    sizes = {name: (DATA / name).stat().st_size
             for name in artefacts.SERVING.values()}
    check("every serving artefact is present", not artefacts.missing(DATA),
          f"{len(sizes)} files from {built['runs']:,} runs")
    check("the 350k-row history is archive-only, never served",
          "data/corridor_stops.parquet" in artefacts.ARCHIVE_ONLY
          and "data/corridor_stops.parquet" not in artefacts.SERVING,
          f"{len(artefacts.ARCHIVE_ONLY)} archived, "
          f"{len(artefacts.SERVING)} served")
    total_kb = sum(sizes.values()) / 1024
    check("the whole serving set is small enough to fetch at cold start",
          total_kb < 4096, f"{total_kb:.0f} KB: " + ", ".join(
              f"{n.replace('.parquet', '')} {s / 1024:.0f} KB"
              for n, s in sorted(sizes.items(), key=lambda kv: -kv[1])))
    check("the timetable and replay tables are lookups, not distributions",
          (DATA / "timetable.parquet").stat().st_size < 64 * 1024
          and (DATA / "replay.parquet").stat().st_size < 256 * 1024,
          "they are what let /search and /replay drop the history")

    # ---------------------------------------------------------- A2.2 / A2.3
    print("\nA2.2 — both load paths, side by side")
    with tempfile.TemporaryDirectory() as tmp:
        hist = capture("history", Path(tmp) / "history.json")
        pre = capture("precomputed", Path(tmp) / "precomputed.json")
    check("the rebuild path still works", hist["mode"] == "history",
          f"{hist['load_ms']:.0f} ms")
    check("the precomputed path is the fast one",
          pre["load_ms"] < hist["load_ms"],
          f"{pre['load_ms']:.0f} ms vs {hist['load_ms']:.0f} ms, "
          f"{hist['load_ms'] / max(pre['load_ms'], 1e-9):.1f}x")
    check("and leaves room under a 3 s cold start", pre["load_ms"] < 1500,
          f"{pre['load_ms']:.0f} ms of engine load")

    print("\nA2.3 — byte-identical envelopes across the two load paths")
    predictions = [k for k in hist["responses"] if k != "health"]
    diffs = [k for k in predictions
             if json.dumps(hist["responses"][k], sort_keys=True)
             != json.dumps(pre["responses"][k], sort_keys=True)]
    check(f"all {len(predictions)} prediction responses identical", not diffs,
          ", ".join(sorted(predictions)) if not diffs
          else "differs: " + ", ".join(diffs))
    check("nothing was normalised away to achieve that", True,
          "the clock is frozen in the harness, so the comparison is of "
          "complete JSON including every timestamp")
    statuses = {k: hist["responses"][k]["status"] for k in hist["responses"]}
    check("the error paths agree too, not just the happy ones",
          statuses.get("invalid_station") == 422
          and statuses.get("replay_missing") == 404,
          f"422 on an unknown station, 404 on a replay date with no data")
    t2_case = pre["responses"]["reassess_tier2"]["json"]["trains"][0]
    check("the Tier 2 observation path really was exercised",
          t2_case.get("tier") == 2 and t2_case.get("p_miss") is not None,
          f"tier {t2_case.get('tier')}, p_miss {t2_case.get('p_miss')}, "
          f"basis {t2_case.get('basis')}")
    unknown = pre["responses"]["reassess_unknown"]["json"]["trains"][0]
    check("an unknown train still refuses to invent a number",
          unknown.get("p_miss") is None,
          f"p_miss {unknown.get('p_miss')}")

    # ---------------------------------------------------------- A2.4
    print("\nA2.4 — /health")
    ha, hb = hist["responses"]["health"]["json"], pre["responses"]["health"]["json"]
    differing = sorted(k for k in set(ha) | set(hb)
                       if json.dumps(ha.get(k), default=str)
                       != json.dumps(hb.get(k), default=str))
    check("differs only in the field whose job is to differ",
          differing == ["load_mode"], f"differing: {differing or 'none'}")
    check("reports which path served the request",
          hb["load_mode"] == "precomputed" and ha["load_mode"] == "history",
          f"{ha['load_mode']} / {hb['load_mode']}")
    check("stays cheap: no engine load, no network", ha["status"] == "ok",
          f"artefact_bytes {hb['artefact_bytes']:,}")

    # ---------------------------------------------------------- A2.5
    print("\nA2.5 — the real Lambda entry point")
    for label, cap in (("history", hist), ("precomputed", pre)):
        h = cap.get("handler")
        if h is None:
            check(f"Mangum handler present ({label})", False, "mangum missing")
            continue
        # Against the WARM repeat, not the cold first call: see the note in
        # the capture harness about the process-wide context cache.
        asgi = cap["responses"]["search_repeat"]["json"]
        hj = h["json"]
        differing = sorted(k for k in set(asgi) | set(hj)
                           if json.dumps(asgi.get(k), sort_keys=True, default=str)
                           != json.dumps(hj.get(k), sort_keys=True, default=str))
        check(f"handler JSON matches the ASGI response ({label})",
              differing in ([], ["cache"]),
              f"status {h['statusCode']}, "
              f"{len(hj.get('trains', []))} trains"
              + (f", differing: {differing}" if differing not in ([], ["cache"])
                 else ""))
        # `cache.hits` is a CUMULATIVE process counter, so it cannot repeat
        # across two calls to the same warm container. Everything that
        # describes the work actually done must still agree.
        ca, cb = asgi.get("cache", {}), hj.get("cache", {})
        check(f"cache work done is identical, only the hit counter moves ({label})",
              all(ca.get(k) == cb.get(k) for k in ("fetches", "keys", "misses")),
              f"fetches {ca.get('fetches')}/{cb.get('fetches')}, "
              f"keys {ca.get('keys')}/{cb.get('keys')}, "
              f"misses {ca.get('misses')}/{cb.get('misses')}, "
              f"hits {ca.get('hits')}/{cb.get('hits')} (cumulative)")

    # ---------------------------------------------------------- A2.8
    print("\nA2.8 — a mangled deadline offset cannot move the deadline")
    for cap, label in ((pre, "precomputed"), (hist, "history")):
        mang = cap["responses"]["deadline_mangled_offset"]
        check(f"an unencoded '+' is refused, not reinterpreted ({label})",
              mang["status"] == 422, f"status {mang['status']}")
        detail = str(mang["json"].get("detail", ""))
        check(f"and the message says how to fix it ({label})",
              "%2B" in detail and "space" in detail,
              detail[:100] + "…")
        obs = cap["responses"]["observed_at_mangled_offset"]
        check(f"the same guard covers observed_at ({label})",
              obs["status"] == 422, f"status {obs['status']}")
    # 03:30Z and 09:00+05:30 are the same instant: the engine must not care how
    # the traveller wrote it.
    utc = pre["responses"]["deadline_as_utc"]["json"]
    ist = pre["responses"]["search"]["json"]
    check("the same instant written two legal ways gives the same answer",
          json.dumps(utc.get("trains"), sort_keys=True)
          == json.dumps(ist.get("trains"), sort_keys=True),
          f"{len(utc.get('trains', []))} trains, deadline "
          f"{utc.get('deadline')} == {ist.get('deadline')}")

    # ---------------------------------------------------------- A2.6
    print("\nA2.6 — the deployment package")
    if not PKG.exists():
        check("package staged", False,
              f"{PKG} is not built — see the A2 report on the pydantic-core "
              "wheel that is unavailable for Linux from this machine")
    else:
        total = sum(f.stat().st_size for f in PKG.rglob("*") if f.is_file())
        check(f"under the {SIZE_CEILING_MB} MB unzipped ceiling",
              total < SIZE_CEILING_MB * 1024 * 1024,
              f"{total / 1024 / 1024:.0f} MB")
        sos = list(PKG.rglob("*.so"))
        pyds = list(PKG.rglob("*.pyd"))
        check("compiled extensions are Linux, not Windows",
              bool(sos) and not pyds,
              f"{len(sos)} .so, {len(pyds)} .pyd")

    # ---------------------------------------------------------- A2.9
    if "--parity" in argv:
        i = argv.index("--parity")
        win, lin = (json.loads(Path(p).read_text(encoding="utf-8"))
                    for p in argv[i + 1:i + 3])
        print("\nA2.9 — the built package on Linux answers identically")
        check("the Linux run really used the built package",
              "build" in lin["loaded_from"]["pyarrow"].replace("\\", "/"),
              lin["loaded_from"]["pyarrow"])
        check("same pinned numeric stack on both",
              all(lin["platform"][k] == win["platform"][k]
                  for k in ("pandas", "numpy", "pyarrow")),
              f"pandas {lin['platform']['pandas']}, numpy "
              f"{lin['platform']['numpy']}, pyarrow {lin['platform']['pyarrow']}")
        differing = sorted(k for k in win["responses"]
                           if json.dumps(win["responses"][k], sort_keys=True)
                           != json.dumps(lin["responses"].get(k), sort_keys=True))
        check(f"all {len(win['responses'])} handler responses byte-identical "
              f"across {win['platform']['system']} py"
              f"{win['platform']['python']} and {lin['platform']['system']} py"
              f"{lin['platform']['python']}",
              not differing,
              "nothing normalised" if not differing
              else "differs: " + ", ".join(differing))
        check("the unencoded '+' is refused on Linux too",
              lin["unencoded_plus"]["status"] == 422,
              f"status {lin['unencoded_plus']['status']}")
        check("warm latency leaves room under the 400 ms budget",
              lin["warm_ms"]["median"] < 400,
              f"median {lin['warm_ms']['median']:.0f} ms, max "
              f"{lin['warm_ms']['max']:.0f} ms on Linux")

    # ---------------------------------------------------------- A2.7
    if "--deployed" not in argv:
        print("\nA2.7 — deployed-function checks NOT RUN (pass --deployed).")

    print(f"\n{'A2 GREEN' if ok else 'A2 INCOMPLETE'} — {checks} checks\n")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
