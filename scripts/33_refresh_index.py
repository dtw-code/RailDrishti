"""Daily incremental refresh of the recent index and the weather grid.

The mechanism the plan requires before U4. It is deliberately a plain script
with no scheduler attached: *where* it runs is the decision recorded in
UPGRADE.md §12, and this script is what every one of those options invokes.

What it does, in order:

1. asks Hugging Face which collection days exist;
2. downloads only the days missing locally — never re-downloads a day it has;
3. prunes days older than the retention window, so the artefact set has a
   bounded size and a bounded cost;
4. rebuilds the weather grid only when its forecast no longer reaches far
   enough forward to cover the newest journeys;
5. verifies the result before reporting success, and leaves the previous
   artefacts in place if verification fails.

Network use per run, measured at U1 and unchanged: **one HTTP request per new
collection day** (typically 1, about 1.5 MB), plus **34 Open-Meteo requests**
only on the days the grid is rebuilt. Zero RailRadar quota. Open-Meteo's free
tier is 10,000 requests a day, so a daily rebuild uses 0.34% of it.

Run:  py -3.11 scripts\33_refresh_index.py --dry-run     (report, change nothing)
      py -3.11 scripts\33_refresh_index.py               (do it)
      py -3.11 scripts\33_refresh_index.py --force-grid  (rebuild the grid too)
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

DRY = "--dry-run" in sys.argv
FORCE_GRID = "--force-grid" in sys.argv

# A refresh is the one place that IS allowed to fetch. The request path still
# is not: nothing here runs inside the API.
if not DRY:
    os.environ.setdefault("GATETIME_ALLOW_FETCH", "1")

import pandas as pd

from gatetime import config, recent, stations, wxgrid

# How much forward forecast the grid must still hold for a refresh to leave it
# alone. Below this, a journey a few days out would have no forecast hours.
GRID_MIN_FORWARD_DAYS = 3

ok = True
actions: list[str] = []


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok
    ok = ok and bool(passed)
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" — {detail}" if detail else ""))


def seed_from_published() -> None:
    """Make the PUBLISHED artefact set present locally before anything else.

    DEFECT FIXED 20 Dec 2026, found by the first run that got far enough to be
    validated — the OIDC repair above it had been hiding this one.

    Everything below this function is incremental: it reads what is on disk,
    works out the difference against upstream, and writes only that. The
    docstring says so — "downloads only the days missing locally". That is
    true, and it is exactly the problem, because `data/` is gitignored in its
    entirety. On the development machine the directory is full, so the
    assumption holds and every local run passed. On a clean GitHub runner the
    directory is EMPTY, and nothing here rebuilds the four `dist/` model
    artefacts: they are outputs of the training checkpoints, not of a refresh.

    `artefacts.collect()` lists only files that exist, so the manifest came
    out describing a set with no `distributions.parquet` in it, and the
    validator refused to publish it — correctly, and with the exact words
    "the v2 engines cannot load". The guard worked. What was missing was the
    step that makes the candidate set a SUPERSET of the published one.

    So: download the published set first, then refresh on top of it. The
    candidate becomes "what is live, with a newer recent index", which is what
    an incremental refresh is supposed to mean. A run that cannot reach S3
    seeds nothing, the set stays short, and the validator stops it — the same
    safe outcome as before, never a silent partial publish.

    `ensure_local` is the function the Lambda's own cold start calls. Using it
    here is the same reasoning the workflow already applies to validation:
    the build side and the request side must not hold different ideas about
    what a complete dataset is. It downloads only gaps and deletes nothing, so
    on a developer's full `data/` it is a no-op.
    """
    from api import artefacts

    if DRY:
        remote = artefacts.fetch_remote_manifest()
        if remote is None:
            print("  seed: no published manifest readable — "
                  "would seed nothing")
            return
        gaps = [e for e in remote["artefacts"]
                if not (config.DATA / e["local"]).exists()]
        print(f"  seed: would download {len(gaps)} of "
              f"{len(remote['artefacts'])} published artefacts")
        actions.append(f"would seed {len(gaps)} artefacts from the "
                       f"published set ({remote['version']})")
        return

    report = artefacts.ensure_local(config.DATA)
    got = len(report.get("downloaded", []))
    version = report.get("manifest")
    if version is None:
        # No manifest in S3, or S3 is unreachable. Not fatal here: the
        # validator is what decides whether the result may be published.
        # collect() is only called here, on the branch that reports it:
        # it sha256s every artefact, which is not work a healthy run needs.
        present = artefacts.collect(config.DATA)
        print("  seed: no published manifest readable — "
              f"starting from the {len(present)} artefacts already on disk")
        actions.append("seed skipped: no published manifest was readable")
        return
    print(f"  seed: {got} artefact(s) downloaded from the published set "
          f"{version}, {len(report.get('already_present', []))} already here")
    actions.append(f"seeded {got} artefact(s) from published set {version}")


def refresh_station_master(stops: pd.DataFrame) -> int:
    """Grow the seeded station catalogue; only the recent index rolls forward.

    A station used exclusively on a pruned day must remain known. Rebuilding
    from DataMeet and only the retained days lost such codes and caused the
    Dec 29 and 30 refreshes to fail. Preserve names, sources and coordinates
    in the published master; use DataMeet only to bootstrap a missing master.
    """
    master_path = stations.path()
    observed = set(stops["station_code"].unique())
    exists = master_path.exists()
    if exists:
        master = stations.load()
        before = set(master["code"])
        candidate = stations.add_observed_codes(master, observed)
    else:
        before = set()
        candidate = stations.build(stops=stops)

    after = set(candidate["code"])
    # Checking identity, rather than row count alone, also catches an
    # equal-sized swap of an old code for a new one. Never write that result.
    lost = before - after
    missing = observed - after
    check("the station master retains every previously known code", not lost,
          f"{len(before):,} previous, {len(after):,} candidate; "
          f"{len(lost)} lost")
    check("the candidate station master covers the retained index", not missing,
          f"{len(missing)} missing")
    check("the candidate station master has unique nonempty codes",
          len(candidate) == len(after) and bool(after)
          and candidate["code"].notna().all() and "" not in after)
    if not ok:
        actions.append("station master NOT written: validation failed")
        return 0

    new_codes = len(after - before)
    if not exists or new_codes:
        # Replace only after a complete parquet has been written. Writing on
        # an unchanged refresh would alter the manifest unnecessarily.
        tmp = master_path.with_suffix(".parquet.tmp")
        candidate.to_parquet(tmp, index=False)
        tmp.replace(master_path)
    actions.append(f"station master: {len(after)} codes ({new_codes:+d})")
    return new_codes


def main() -> int:
    started = time.perf_counter()
    print("\nRailDrishti — incremental refresh"
          + ("  (dry run: nothing is written)" if DRY else "") + "\n")

    # Before anything incremental: start from what is actually live. On a
    # clean runner this is the whole dataset; on a developer's machine it is
    # a no-op. See the docstring -- this is the step whose absence made the
    # refresh unpublishable from GitHub Actions.
    seed_from_published()

    have = recent.local_days()
    print(f"  locally: {len(have)} collection days"
          + (f", {have[0]} to {have[-1]}" if have else ""))

    available = recent.available_days()
    want = available[-config.RECENT_DAYS:]
    missing = [d for d in want if d not in set(have)]
    stale = [d for d in have if d < want[0]] if want else []

    print(f"  upstream: {len(available)} days, newest {available[-1]}")
    print(f"  to fetch: {len(missing)}"
          + (f" ({', '.join(str(d) for d in missing)})" if missing else "")
          + f" · to prune: {len(stale)}")

    # DEFECT FIXED 19 Dec 2026, found by the first real (non-dry) run.
    #
    # This loop called `recent.fetch_day(day)` and counted the day as fetched.
    # `fetch_day` DOWNLOADS and RETURNS a frame; writing it into the index is
    # `build_index`'s job. So the file landed in the Hugging Face cache, never
    # in `data/recent/`, and the run reported "fetched 2026-12-18" for a day
    # the index did not gain. The prune below then removed the oldest day, so
    # every run net-LOST a day while claiming to have added one. On the daily
    # schedule this was about to be given, the index would have drained from
    # ten days to nothing in ten runs.
    #
    # Two changes, not one:
    #   - write the day, through `build_index`, which is the function that
    #     owns writing;
    #   - assert the file is on disk before calling it fetched, so a fetch
    #     that writes nothing can never again be reported as a fetch.
    fetched = 0
    for day in missing:
        if DRY:
            actions.append(f"would fetch {day}")
            continue
        recent.build_index(days=[day])
        path = recent.day_path(day)
        if not path.exists():
            actions.append(f"FETCH DID NOT LAND: {day} is not in the index")
            check("every day reported as fetched is on disk", False,
                  f"{path} is absent after fetching {day}")
            break
        fetched += 1
        actions.append(f"fetched {day} ({path.stat().st_size / 1e6:.1f} MB)")

    # Pruning happens only once the fetches have LANDED. It used to run
    # regardless, which is why the failure above shrank the index and why the
    # script's own "the previous artefacts are still in place" was untrue. A
    # refresh that cannot fetch must leave a stale-but-complete index, which
    # is strictly better than a fresh-but-short one.
    pruned = 0
    if not ok and not DRY:
        actions.append("prune skipped: a fetch did not land, so the existing "
                       "window is left whole rather than shortened")
        stale = []
    for day in stale:
        path = recent.day_path(day)
        if DRY:
            actions.append(f"would prune {day}")
            continue
        if path.exists():
            path.unlink()
            pruned += 1
            actions.append(f"pruned {day}")

    # --- the station master: only new codes matter -------------------------
    new_codes = 0
    if not DRY:
        stops = recent.load_days(n_days=config.RECENT_DAYS)
        if ok:
            new_codes = refresh_station_master(stops)

    # --- the weather grid: rebuilt only when its forecast runs short -------
    grid_rebuilt = False
    grid_reason = ""
    try:
        grid = wxgrid.grid()
        forward = (pd.Timestamp(grid.last_hour)
                   - pd.Timestamp.now().normalize()).days
    except Exception as exc:                            # noqa: BLE001
        grid, forward = None, -999
        grid_reason = f"not loadable ({type(exc).__name__})"
    if grid is not None:
        grid_reason = f"forecast reaches {forward} days forward"
    print(f"  weather grid: {grid_reason}")

    if FORCE_GRID or forward < GRID_MIN_FORWARD_DAYS:
        if DRY:
            actions.append("would rebuild the weather grid (34 requests)")
        else:
            master_frame = stations.load()
            coords = {r.code: (r.lat, r.lon) for r in master_frame.itertuples()
                      if pd.notna(r.lat) and pd.notna(r.lon)}
            cells = wxgrid.cells_for(coords)
            wx = wxgrid.fetch_grid(cells)
            # Written whole, after the fetch succeeds. A half-written grid is
            # worse than yesterday's complete one.
            wx.to_parquet(wxgrid.path(), index=False)
            grid_rebuilt = True
            actions.append(f"rebuilt the weather grid: {len(cells)} cells, "
                           f"{len(wx):,} rows")
    else:
        actions.append("weather grid left alone — still reaches far enough")

    # --- verification, before anything is called a success -----------------
    print("\n  Verification")
    if DRY:
        print("    (dry run — nothing was changed, so nothing is verified)")
    else:
        days_now = recent.local_days()
        check("the window is the retention length",
              len(days_now) == min(config.RECENT_DAYS, len(available)),
              f"{len(days_now)} days")
        check("the window is contiguous",
              all((days_now[i + 1] - days_now[i]).days == 1
                  for i in range(len(days_now) - 1)),
              f"{days_now[0]} to {days_now[-1]}")
        check("the newest local day matches upstream",
              days_now[-1] == available[-1], str(days_now[-1]))

        check("every expected column is present",
              all(c in stops.columns for c in recent.COLUMNS),
              f"{len(stops):,} stop rows")
        trips = recent.trips(stops)
        completed = int(trips["completed"].sum())
        check("completed journeys are present and a minority is excluded",
              completed > 0 and completed < len(trips),
              f"{completed:,} completed of {len(trips):,} runs")

        g = wxgrid.grid()
        fwd = (pd.Timestamp(g.last_hour) - pd.Timestamp.now().normalize()).days
        check("the grid still reaches forward far enough",
              fwd >= GRID_MIN_FORWARD_DAYS,
              f"{fwd} days, to {g.last_hour}")

        master_frame = stations.load()
        m = stations.StationMaster(master_frame)
        missing_codes = set(stops["station_code"].unique()) - set(master_frame["code"])
        check("the station master covers the index",
              not missing_codes and m.n > 0 and m.n_unlocated < m.n,
              f"{m.n:,} codes, {m.n_unlocated:,} without coordinates; "
              f"{len(missing_codes)} missing")

    # --- the manifest: what the serving path is allowed to read -----------
    #
    # Written ONLY when every verification above passed. The manifest is what a
    # warm Lambda polls (U6, Finding B), so publishing one for a dataset that
    # failed its checks would hand production exactly the bad day the checks
    # just caught. A failed refresh therefore leaves the PREVIOUS manifest in
    # place, and warm containers stay on the dataset it describes.
    manifest_version = None
    if not DRY:
        if ok:
            from api import artefacts as art
            m = art.build_manifest(config.DATA)
            art.write_manifest(config.DATA, m)
            manifest_version = m["version"]
            actions.append(f"manifest written: version {manifest_version}, "
                           f"{m['artefact_count']} artefacts, "
                           f"{m['total_bytes'] / 1e6:.1f} MB")
            print(f"  manifest: version {manifest_version} over "
                  f"{m['artefact_count']} artefacts")
        else:
            prior = None
            try:
                from api import artefacts as art
                prior = art.local_version(config.DATA)
            except Exception:                              # noqa: BLE001
                pass
            actions.append("manifest NOT written: verification failed, so the "
                           f"previous version ({prior}) stays published")
            print(f"  manifest: left at {prior} — this dataset did not pass")

    took = time.perf_counter() - started
    report = {
        "ran_at": dt.datetime.now().isoformat(timespec="seconds"),
        "dry_run": DRY,
        "days_fetched": fetched, "days_pruned": pruned,
        "new_station_codes": new_codes,
        "grid_rebuilt": grid_rebuilt,
        "manifest_version": manifest_version,
        "upstream_newest": str(available[-1]),
        "actions": actions,
        "seconds": round(took, 1),
        "passed": ok,
    }
    if not DRY:
        (config.DATA / "refresh_log.json").write_text(
            json.dumps(report, indent=2, default=str), encoding="utf-8")

    print(f"\n  {fetched} fetched · {pruned} pruned · grid "
          f"{'rebuilt' if grid_rebuilt else 'unchanged'} · {took:.1f} s")
    # The failure message says what is actually true of the artefacts now.
    # Claiming "the previous artefacts are still in place" while having
    # already pruned one is how a shrinking index goes unnoticed in a
    # scheduled job's log.
    print("\n" + ("refresh OK" if ok else
                  f"refresh FAILED — the index holds "
                  f"{len(recent.local_days())} collection days"
                  + (" and nothing was pruned" if not pruned else
                     f" and {pruned} day(s) were pruned")))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
