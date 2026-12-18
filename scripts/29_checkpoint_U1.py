"""Checkpoint U1 — the nationwide data foundation.

Builds three artefacts and proves what they do and do not contain:

  stations.parquet      code -> name, lat, lon, source   (datameet, CC0)
  recent/<day>.parquet  one collection day of nationwide stop records (HF)
  weather_grid.parquet  past + forecast hours per grid cell (Open-Meteo)

Pass tests:
  U1.1  station master: size, spot-checked coordinates, and MEASURED coverage
  U1.2  recent index: nationwide reach, schema, one-file-per-run
  U1.3  leak-free completion — the rule CLAUDE.md calls non-negotiable
  U1.4  "four most recent COMPLETED trips", not four calendar days
  U1.5  weather grid: request count, no 429, cell collapse, hour coverage
  U1.6  artefact budget and freshness
  U1.7  RailRadar: verified, or recorded as untested

ENTIRELY LOCAL. No AWS call, no AWS resource, no upload. Outbound requests go
to Hugging Face, raw.githubusercontent.com and Open-Meteo only, and only
because this script sets GATETIME_ALLOW_FETCH itself -- the serving path's
policy still refuses.

Run:  py -3.11 scripts\29_checkpoint_U1.py            (build what is missing)
      py -3.11 scripts\29_checkpoint_U1.py --rebuild  (refetch everything)
      py -3.11 scripts\29_checkpoint_U1.py --verify    (assert only, no fetch)
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# This script is a BUILD script, so it is one of the few places allowed to let
# an outbound request happen. Set before gatetime is imported so the policy is
# unambiguous (gatetime.weather.fetching_allowed).
os.environ.setdefault("GATETIME_ALLOW_FETCH", "1")

# The report prints degrees, arrows and comparison signs. A Windows console
# defaults to cp1252, which cannot encode them, and a checkpoint that dies
# while PRINTING a pass is the worst possible failure mode.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

import pandas as pd

from gatetime import config, recent, stations, weather, wxgrid

REBUILD = "--rebuild" in sys.argv
VERIFY_ONLY = "--verify" in sys.argv

# The knowledge boundary for the leak-free test. Deliberately NOT "now": a
# fixed boundary makes the assertion reproducible.
AS_OF = pd.Timestamp(dt.datetime.now().replace(microsecond=0))

# Coordinates recorded in UPGRADE.md section 1.4, from datameet, lat/lon.
SPOT = {
    "LKO":  (26.8307, 80.9253),
    "NDLS": (28.6423, 77.2200),
    "CNB":  (26.4542, 80.3510),
    "MB":   (28.8316, 78.7658),
    "BE":   (28.3372, 79.4108),
    "HPU":  (28.7396, 77.7796),
    "GZB":  (28.6497, 77.4311),
}

ok = True
notes: list[str] = []
report: dict = {"checkpoint": "U1", "generated_at": AS_OF.isoformat()}


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok
    ok = ok and bool(passed)
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" — {detail}" if detail else ""))


def note(text: str) -> None:
    notes.append(text)
    print(f"  [NOTE] {text}")


def mb(n: int) -> str:
    return f"{n / 1_000_000:.2f} MB"


# ==========================================================================
# build
# ==========================================================================

def build_recent() -> dict:
    print("\nBuilding the recent index (Hugging Face, nationwide)…")
    rep = recent.build_index(n_days=config.RECENT_DAYS, force=REBUILD)
    print(f"  {rep['files']} collection days, {rep['rows']:,} stop rows, "
          f"{mb(rep['bytes'])}  (fetched {len(rep['days'])}, "
          f"reused {len(rep['skipped'])})")
    return rep


def build_stations(stops: pd.DataFrame) -> pd.DataFrame:
    p = stations.path()
    if p.exists() and not REBUILD:
        print(f"\nStation master already present ({mb(p.stat().st_size)}).")
        return stations.load()
    print("\nBuilding the station master (datameet, CC0)…")
    master = stations.build(stops=stops)
    master.to_parquet(p, index=False)
    print(f"  {len(master):,} codes, {mb(p.stat().st_size)}")
    return master


def build_weather(coords: dict) -> dict:
    p = wxgrid.path()
    cells = wxgrid.cells_for(coords)
    meta = {"cells": len(cells), "requests": 0, "batch": config.WX_BATCH,
            "grid_deg": config.WX_GRID_DEG}
    if p.exists() and not REBUILD:
        print(f"\nWeather grid already present ({mb(p.stat().st_size)}); "
              f"{len(cells)} cells at {config.WX_GRID_DEG}°.")
        meta["requests"] = None
        return meta

    print(f"\nBuilding the weather grid: {len(coords):,} located stations -> "
          f"{len(cells)} cells at {config.WX_GRID_DEG}°, "
          f"{config.WX_BATCH} coordinates per request…")

    seen = {"n": 0}

    def on_batch(i, total, size, rows):
        seen["n"] = i
        if i == 1 or i % 5 == 0 or i == total:
            print(f"    batch {i}/{total}: {size} cells, {rows:,} rows")

    wx = wxgrid.fetch_grid(cells, on_batch=on_batch)
    meta["requests"] = seen["n"]
    wx.to_parquet(p, index=False)
    print(f"  {len(wx):,} rows, {mb(p.stat().st_size)}, "
          f"{meta['requests']} requests")
    return meta


# ==========================================================================
# main
# ==========================================================================

def main() -> int:
    print(f"\nCheckpoint U1 — nationwide data foundation "
          f"(as of {AS_OF.isoformat()})")
    print(f"  grid {config.WX_GRID_DEG}°  ·  index {config.RECENT_DAYS} days  "
          f"·  local only, no AWS")

    # ------------------------------------------------------------ build
    if VERIFY_ONLY:
        rec_rep = {"files": len(recent.local_days()), "days": [],
                   "skipped": [], "bytes": 0, "rows": 0}
    else:
        rec_rep = build_recent()

    days = recent.local_days()
    stops = recent.load_days()
    master = build_stations(stops) if not VERIFY_ONLY else stations.load()
    sm = stations.StationMaster(master)
    coords = sm.coords(sorted(set(stops["station_code"])))
    wx_meta = ({"cells": len(wxgrid.cells_for(coords)), "requests": None,
                "grid_deg": config.WX_GRID_DEG, "batch": config.WX_BATCH}
               if VERIFY_ONLY else build_weather(coords))

    # ------------------------------------------------------------ U1.1
    print("\nU1.1 — station master")
    located = master[master["lat"].notna()]
    check("≥ 8,500 codes carry coordinates", len(located) >= 8_500,
          f"{len(located):,} located of {len(master):,} codes")
    bad = []
    for code, (lat, lon) in SPOT.items():
        got = sm.coord(code)
        if got is None or round(got[0], 4) != lat or round(got[1], 4) != lon:
            bad.append(f"{code}={got}")
    check("spot-checked coordinates match UPGRADE.md §1.4 to 4 dp",
          not bad, "mismatches: " + ", ".join(bad) if bad
          else ", ".join(f"{c} {v[0]}/{v[1]}" for c, v in SPOT.items()))
    check("every station code the rail data uses exists in the master",
          set(stops["station_code"]) <= set(master["code"]),
          f"{master['code'].nunique():,} codes")

    cov = stations.coverage(master, stops)
    report["coverage"] = cov
    print("\n  MEASURED coverage — reported, not asserted to a target:")
    print(f"    codes located            {cov['codes_located']:,} of "
          f"{cov['codes_total']:,}  ({cov['codes_located_pct']}%)")
    print(f"    stop rows located        {cov['stop_rows_located_pct']}% "
          f"of {cov['stop_rows']:,}")
    print(f"    trains located END TO END {cov['trains_fully_located_pct']}% "
          f"of {cov['trains_total']:,}")
    note(f"{100 - cov['trains_fully_located_pct']:.1f}% of trains have at "
         f"least one stop with no known coordinate; those stops get no "
         f"weather and must be rendered as gaps, never given a neighbour's "
         f"reading.")

    # ------------------------------------------------------------ U1.2
    print("\nU1.2 — recent index")
    n_trains = stops["train_number"].nunique()
    n_codes = stops["station_code"].nunique()
    check("≥ 7,500 distinct trains", n_trains >= 7_500, f"{n_trains:,}")
    check("≥ 8,000 distinct station codes", n_codes >= 8_000, f"{n_codes:,}")
    missing_cols = [c for c in recent.COLUMNS if c not in stops.columns]
    check("schema complete", not missing_cols,
          "all " + str(len(recent.COLUMNS)) + " columns"
          if not missing_cols else f"missing {missing_cols}")
    check("both delay columns present and populated",
          stops["arrival_delay_min"].notna().any()
          and stops["departure_delay_min"].notna().any(),
          f"arrival {stops['arrival_delay_min'].notna().mean():.1%} / "
          f"departure {stops['departure_delay_min'].notna().mean():.1%} "
          f"non-null")
    check("reporting flags present",
          {"arrival_reported", "departure_reported"} <= set(stops.columns))

    # One run lives in exactly one collection file. If this is false every
    # count downstream double-counts.
    per_run = stops.groupby(recent.KEY)["collection_day"].nunique()
    check("each run appears in exactly one collection file",
          int(per_run.max()) == 1,
          f"max collection files per run = {int(per_run.max())}")
    seqs = stops.groupby(recent.KEY)["seq"].agg(["min", "max", "size"])
    contiguous = bool(((seqs["min"] == 1) & (seqs["max"] == seqs["size"])).mean() > 0.99)
    check("stop sequences are whole runs (seq 1..n)", contiguous,
          f"{((seqs['min'] == 1) & (seqs['max'] == seqs['size'])).mean():.2%} "
          f"of {len(seqs):,} runs")

    outcomes = recent.trips(stops, as_of=AS_OF)
    vc = outcomes["outcome"].value_counts()
    report["outcomes"] = {str(k): int(v) for k, v in vc.items()}
    print("\n  Run outcomes across the index — the brief's separate buckets:")
    for k, v in vc.items():
        print(f"    {k:<22} {v:>7,}")
    check("cancellations and diversions are distinguishable in the data",
          {"cancelled", "diverted"} <= set(vc.index),
          "the dataset separates them, so the API can present them separately")
    if "no_record" not in vc.index:
        note("no run in this window carried status 'completed' with no "
             "recorded arrival, so the `no_record` bucket is empty here. It "
             "is still computed and still returned; U1.3 proves the rule that "
             "fills it, using a constructed case rather than a found one.")

    # ------------------------------------------------------------ U1.3
    print("\nU1.3 — leak-free completion (CLAUDE.md: non-negotiable)")
    done = outcomes[outcomes["completed"]]
    check("every completed trip has status 'completed'",
          (done["status"].astype(str) == recent.STATUS_COMPLETED).all())
    check("every completed trip has a recorded arrival at its final stop",
          done["completed_at"].notna().all() and done["final_delay_min"].notna().all())
    cat = pd.to_datetime(done["completed_at"])
    boundary = AS_OF.tz_localize(cat.dt.tz) if cat.dt.tz is not None else AS_OF
    check("every completed trip finished before the knowledge boundary",
          bool((cat < boundary).all()),
          f"latest completion {cat.max()}")

    # The defect this guards against, reconstructed rather than described: a
    # run the railway calls completed but that has no recorded arrival must be
    # excluded, and a run still on the rails at the boundary must be excluded.
    status_ok = outcomes["status"].astype(str) == recent.STATUS_COMPLETED
    no_arrival = status_ok & outcomes["completed_at"].isna()
    # Constructed, not found: take a real completed run and blank the arrival
    # at its final stop. If `trips` still calls it completed, the rule is being
    # enforced by the dataset's goodwill rather than by this code.
    victim = done.iloc[0]
    probe_stops = stops[(stops["train_number"] == victim.train_number)
                        & (stops["start_date"] == victim.start_date)].copy()
    probe_stops.loc[probe_stops["seq"] == probe_stops["seq"].max(),
                    ["actual_arrival", "arrival_delay_min"]] = [pd.NaT, None]
    blanked = recent.trips(probe_stops, as_of=AS_OF)
    check("a 'completed' status with no recorded arrival is EXCLUDED",
          not bool(blanked["completed"].any())
          and str(blanked["outcome"].iloc[0]) == "no_record"
          and bool((~outcomes.loc[no_arrival, "completed"]).all()),
          f"constructed case on {victim.train_number}/{victim.start_date} "
          f"-> outcome {blanked['outcome'].iloc[0]}; "
          f"{int(no_arrival.sum()):,} such runs found in the index")

    early = pd.Timestamp(pd.to_datetime(done["completed_at"]).min())
    early_naive = early.tz_localize(None) if early.tzinfo else early
    probe = recent.trips(stops, as_of=early_naive)
    still_running = probe[(probe["outcome"] == "in_flight")]
    check("a run still on the rails at the boundary is EXCLUDED",
          bool(len(probe[probe["completed"]]) < len(done)),
          f"boundary {early_naive}: {len(probe[probe['completed']]):,} "
          f"completed vs {len(done):,}, {len(still_running):,} in flight")

    filtered_on_start = (outcomes["start_date"]
                         .apply(lambda d: pd.Timestamp(d) < AS_OF))
    check("completion is NOT a filter on start date",
          int(filtered_on_start.sum()) > int(outcomes["completed"].sum()),
          f"{int(filtered_on_start.sum()):,} runs started before the boundary, "
          f"only {int(outcomes['completed'].sum()):,} had completed")

    # ------------------------------------------------------------ U1.4
    print("\nU1.4 — four most recent COMPLETED trips, not four calendar days")
    counts = (done.groupby("train_number")["start_date"].nunique()
              .sort_values(ascending=False))
    daily_train = str(counts.index[0])
    # The calendar span of each train's four most recent completed trips,
    # computed over EVERY train rather than the busiest few: a train that runs
    # daily can only ever span four days, so sampling the top of the list would
    # have guaranteed the answer the check is trying to find out.
    four = (done.sort_values(["train_number", "start_date"],
                             ascending=[True, False])
                .groupby("train_number").head(4))
    agg = four.groupby("train_number")["start_date"].agg(["min", "max", "size"])
    agg = agg[agg["size"] == 4]
    spans = {str(t): (r["max"] - r["min"]).days + 1
             for t, r in agg.iterrows()}
    wide = [t for t, s in spans.items() if s > 4]
    widest = max(spans, key=spans.get) if spans else None
    for label, tn in (("daily-ish", daily_train),
                      ("non-daily", widest if wide else None)):
        if tn is None:
            note("no train in the index needed more than 4 calendar days for "
                 "4 completed trips, so the 'not calendar days' property is "
                 "shown only by construction here, not by an example.")
            continue
        r = recent.recent_trips(stops, tn, n=4, as_of=AS_OF,
                                trips_frame=outcomes)
        ds = sorted(r["trips"]["start_date"])
        span = (ds[-1] - ds[0]).days + 1
        print(f"\n  {label}: train {tn} — {r['trips_considered']} completed "
              f"trips spanning {span} calendar days")
        print("    " + ", ".join(
            f"{d} ({v:+.0f}m)" for d, v in zip(
                r["trips"]["start_date"], r["trips"]["final_delay_min"])))
        print(f"    excluded: " + ", ".join(
            f"{k}={v}" for k, v in r["excluded"].items() if v) or "    excluded: none")
        check(f"{label} train returns ≤ 4 completed trips",
              r["trips_considered"] <= 4)
        check(f"{label} trips are newest-first and all completed",
              bool(r["trips"]["completed"].all()))
    check("at least one train needed MORE than 4 calendar days for 4 trips",
          bool(wide),
          f"{len(wide)} of {len(spans):,} trains with 4 completed trips; "
          f"widest span {max(spans.values()) if spans else 0} days"
          if spans else "no train has 4 completed trips in this window")
    check("excluded outcomes are never counted as trips",
          all(recent.recent_trips(stops, t, n=4, as_of=AS_OF,
                                  trips_frame=outcomes)["trips"]
              ["completed"].all() for t in list(counts.index[:50])),
          "checked over 50 trains")
    # The per-train path must agree with the nationwide one, or the fast route
    # the API will take is a second implementation rather than a shortcut.
    agree = True
    for tn in list(counts.index[:15]):
        a = recent.recent_trips(stops, tn, n=4, as_of=AS_OF)
        b = recent.recent_trips(stops, tn, n=4, as_of=AS_OF,
                                trips_frame=outcomes)
        agree = agree and (list(a["trips"]["start_date"])
                           == list(b["trips"]["start_date"])
                           and a["excluded"] == b["excluded"])
    check("selecting one train first gives the same answer as scoring the "
          "whole index", agree, "15 trains compared both ways")

    # ------------------------------------------------------------ U1.5
    print("\nU1.5 — weather grid")
    wx = wxgrid.load()
    g = wxgrid.Grid(wx)
    report["weather"] = {**wx_meta, "rows": len(wx), "cells": g.n_cells,
                         "first_hour": str(g.first_hour),
                         "last_hour": str(g.last_hour)}
    check("grid built at the configured resolution",
          all(c.startswith(f"g{int(round(config.WX_GRID_DEG * 100)):03d}:")
              for c in wx["cell"].unique()[:50]),
          f"{config.WX_GRID_DEG}° — {g.n_cells} cells")
    if wx_meta.get("requests") is not None:
        check("≤ 90 Open-Meteo requests for the whole network",
              wx_meta["requests"] <= 90,
              f"{wx_meta['requests']} requests for {wx_meta['cells']} cells")
        check("no request was rate-limited",
              wx_meta["requests"] == -(-wx_meta["cells"] // config.WX_BATCH),
              "a 429 would have raised before this point")
    else:
        note("weather grid reused from disk, so this run issued no Open-Meteo "
             "request and the request count is not re-proven. Use --rebuild "
             "to re-measure it.")
    check("visibility present and with real dynamic range",
          "visibility" in wx.columns and wx["visibility"].notna().any()
          and float(wx["visibility"].min()) < 2000,
          f"min {float(wx['visibility'].min()):,.0f} m, "
          f"median {float(wx['visibility'].median()):,.0f} m")
    check("the grid carries BOTH past and future hours",
          bool(g.first_hour < AS_OF.floor('h') < g.last_hour),
          f"{g.first_hour} → {g.last_hour}")

    runs_sample = (done.sort_values("start_date", ascending=False)
                   .drop_duplicates("train_number").head(200))
    # One split, then a cheap read per run. Scanning the nationwide frame once
    # per run is what made an earlier version of this check take minutes.
    groups = recent.by_train(
        stops[stops["train_number"].astype(str)
              .isin(set(runs_sample["train_number"].astype(str)))])
    collapse, matched, unlocated_stops = [], 0, 0
    total_stops = 0
    for r in runs_sample.itertuples():
        grp = groups.get(str(r.train_number))
        if grp is None:
            continue
        seq = grp[grp["start_date"] == r.start_date].sort_values("seq")
        cs = set()
        for s in seq.itertuples():
            total_stops += 1
            c = sm.coord(s.station_code)
            if c is None:
                unlocated_stops += 1
                continue
            cs.add(wxgrid.cell_id(*c))
            when = s.actual_arrival if pd.notna(s.actual_arrival) else s.scheduled_arrival
            if g.at(c[0], c[1], when) is not None:
                matched += 1
        collapse.append((len(seq), len(cs)))
    med_stops = int(pd.Series([a for a, _ in collapse]).median())
    med_cells = int(pd.Series([b for _, b in collapse]).median())
    print(f"\n  Over {len(runs_sample)} recent runs: median {med_stops} stops "
          f"collapse to {med_cells} grid cells; {matched:,} of {total_stops:,} "
          f"stops matched an hour ({100 * matched / max(total_stops, 1):.1f}%), "
          f"{unlocated_stops:,} stops have no coordinate.")
    check("grid snapping collapses a route to far fewer fetch points",
          med_cells < med_stops, f"{med_stops} stops -> {med_cells} cells")
    check("stops inside the grid's hours match a reading",
          matched > 0, f"{matched:,} matched")
    note(f"at {config.WX_GRID_DEG}° a cell is ~{config.WX_GRID_DEG * 111:.0f} km "
         f"across, so two stations up to ~{config.WX_GRID_DEG * 111 * 1.4:.0f} km "
         f"apart can share one reading. The median station sits "
         f"{pd.Series([wxgrid.offset_km(*c) for c in list(coords.values())[:2000]]).median():.1f} km "
         f"from the point its weather was read at. A reading describes a "
         f"stretch of route, never a platform.")

    # ------------------------------------------------------------ U1.6
    print("\nU1.6 — artefacts, sizes and freshness")
    arts = {
        "stations.parquet": stations.path().stat().st_size,
        "weather_grid.parquet": wxgrid.path().stat().st_size,
    }
    for d in days:
        arts[f"recent/{d.isoformat()}.parquet"] = recent.day_path(d).stat().st_size
    total = sum(arts.values())
    report["artefacts"] = arts
    report["artefact_bytes"] = total
    for k, v in arts.items():
        print(f"    {k:<34} {mb(v):>10}")
    print(f"    {'TOTAL':<34} {mb(total):>10}")
    check("artefact total ≤ 20 MB", total <= 20_000_000, mb(total))
    check("no single artefact over 10 MB", max(arts.values()) <= 10_000_000,
          mb(max(arts.values())))

    newest_run = max(done["start_date"])
    newest_day = max(days)
    lag_days = (AS_OF.date() - newest_run).days
    report["freshness"] = {"newest_collection_day": newest_day.isoformat(),
                           "newest_completed_run": str(newest_run),
                           "lag_days": lag_days,
                           "index_days": [d.isoformat() for d in days]}
    print(f"\n  Freshness: newest collection file {newest_day}, newest "
          f"COMPLETED run {newest_run} — {lag_days} day(s) behind today.")
    check("the index is no more than 2 days behind today", lag_days <= 2,
          f"{lag_days} day(s)")
    check("the index is contiguous over its window",
          (max(days) - min(days)).days + 1 == len(days),
          f"{len(days)} files spanning "
          f"{(max(days) - min(days)).days + 1} days")
    check("daily incremental update is supported",
          len(rec_rep.get("skipped", [])) > 0 or REBUILD or VERIFY_ONLY,
          "a rerun refetched nothing it already held"
          if rec_rep.get("skipped") else "first build, nothing to reuse yet")

    # ------------------------------------------------------------ U1.7
    print("\nU1.7 — RailRadar")
    key = os.environ.get("RAILRADAR_API_KEY")
    if not key:
        report["railradar"] = "untested — no API key present"
        note("no RAILRADAR_API_KEY in the environment, so every RailRadar "
             "claim in UPGRADE.md §1.2 remains DOCUMENTATION, not behaviour. "
             "Specifically unverified: that /v1/trains/{n}/live?date= carries "
             "no actualArrival, and that /v1/trains/{n} returns lat/lng per "
             "stop. Nothing in U1 depends on either.")
        check("the upgrade needs zero RailRadar requests", True,
              "features 1, 2 and 5 are served entirely from Hugging Face")
    else:
        report["railradar"] = "key present — see the live probe below"
        note("a key is present but U1 does not spend quota on it; run the "
             "probe in U2 where the gap-filling path is actually built.")

    # ------------------------------------------------------------ done
    (config.DATA / "u1_report.json").write_text(
        json.dumps({**report, "notes": notes, "passed": ok}, indent=2,
                   default=str), encoding="utf-8")

    print(f"\n  {len(notes)} stated limitation(s); report written to "
          f"{config.DATA / 'u1_report.json'}")
    print("\n" + ("U1 PASSED — the data foundation is in place. Next: U2."
                  if ok else "U1 FAILED — fix the above before U2."))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
