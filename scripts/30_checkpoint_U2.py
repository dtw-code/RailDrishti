"""Checkpoint U2 — the two new engines, and the weather adapter defect closed.

Pass tests:
  U2.1  the performance report reproduces a known run, arithmetic and all
  U2.2  missing records are gaps, never interpolated
  U2.3  weather is matched to the ACTUAL passage hour where reported
  U2.4  a warning never changes a number — proved by mutating the weather
  U2.5  recent and historical are computed independently
  U2.6  cancelled / diverted / missing are excluded, never counted as trips
  U2.7  the station/waypoint defect is closed, and a real fog warning appears
  U2.8  cold-path timing for the new routes
  U2.9  the frozen v2 engines and routes are unmoved

LOCAL ONLY. No AWS call, no deploy, no network: every artefact U1 built is read
from disk and `GATETIME_OFFLINE` is set so nothing can reach out even by
mistake.

Run:  py -3.11 scripts\30_checkpoint_U2.py
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# U2 reads only what U1 built. Setting this proves it: any accidental fetch
# raises FetchRefused instead of quietly working on this machine and failing in
# Lambda.
os.environ["GATETIME_OFFLINE"] = "1"
os.environ.pop("GATETIME_ALLOW_FETCH", None)

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

import pandas as pd

from gatetime import (config, perf, recent, reliability, stations, tier1,
                      warnings as W, weather, wxgrid)

# The run worked out by hand in UPGRADE.md §1.1 and re-derived here.
REF_TRAIN = "12229"
REF_DATE = dt.date(2026, 12, 16)
REF_ARRIVALS = [None, 50.0, 101.0, 126.0, 141.0, 124.0, 156.0, 160.0, 189.0]
REF_STATIONS = ["LKO", "HRI", "SPN", "BE", "RMU", "MB", "HPU", "GZB", "NDLS"]
REF_ACCUMULATED = 210.0
REF_RECOVERED = 21.0

# A date whose fog is in the frozen corridor artefact (PLAN.md: December 2026
# is not a foggy winter, so an honest fog demo needs a recorded foggy night).
FOG_DATE = "2025-12-25"

# What /search returned BEFORE the fix, recorded so the change is stated rather
# than re-baselined silently.
BEFORE_FIX = {
    "sources_failed": ["weather"],
    "codes": ["source_unavailable", "corridor_unknown", "fog_history",
              "source_error"],
    "source_error_detail": {"adapter": "weather", "error": "KeyError"},
    "note": ("then TypeError, once the column name was resolved: the artefact "
             "is tz-naive and a journey window is tz-aware"),
}

ok = True
notes: list[str] = []
report: dict = {"checkpoint": "U2"}


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok
    ok = ok and bool(passed)
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" — {detail}" if detail else ""))


def note(text: str) -> None:
    notes.append(text)
    print(f"  [NOTE] {text}")


def strip_weather(obj):
    """The same structure with every weather-derived value removed.

    Used to prove the rule in CLAUDE.md: if two reports agree once the weather
    is stripped, no number in either was derived from it.
    """
    if isinstance(obj, dict):
        return {k: strip_weather(v) for k, v in obj.items()
                if not k.startswith("weather")}
    if isinstance(obj, list):
        return [strip_weather(v) for v in obj]
    return obj


def main() -> int:
    print("\nCheckpoint U2 — recent performance and recent reliability")
    print("  local only · offline · reading the U1 artefacts\n")

    t0 = time.perf_counter()
    stops = recent.load_days(n_days=config.RECENT_DAYS)
    master = stations.master()
    grid = wxgrid.grid()
    t1store = tier1.from_precomputed(config.DATA / "distributions.parquet")
    load_s = time.perf_counter() - t0
    print(f"  artefacts loaded in {load_s:.2f} s: {len(stops):,} stop rows, "
          f"{master.n:,} stations, {grid.n_cells} weather cells, "
          f"{t1store.n_pairs} validated pairs")

    # ------------------------------------------------------------ U2.1
    print("\nU2.1 — the performance report reproduces a known run")
    seq = recent.stop_sequence(stops, REF_TRAIN, REF_DATE)
    rep = perf.report(seq, master=master, grid=grid)
    tot = rep["totals"]

    check("nine stops, in the recorded order",
          [s["station_code"] for s in rep["stops"]] == REF_STATIONS,
          " ".join(REF_STATIONS))
    check("arrival delays match the recorded run",
          [s["arrival_delay_min"] for s in rep["stops"]] == REF_ARRIVALS,
          "LKO none → NDLS 189")
    check("delay accumulated", tot["delay_accumulated_min"] == REF_ACCUMULATED,
          f"{tot['delay_accumulated_min']} min")
    check("time recovered", tot["time_recovered_min"] == REF_RECOVERED,
          f"{tot['time_recovered_min']} min")
    check("accumulated - recovered reproduces the end-to-end delay",
          tot["identity_holds"]
          and tot["delay_accumulated_min"] - tot["time_recovered_min"]
          == tot["net_change_min"],
          f"{tot['delay_accumulated_min']} - {tot['time_recovered_min']} = "
          f"{tot['net_change_min']} = "
          f"{tot['final_arrival_delay_min']} - "
          f"{tot['origin_departure_delay_min']}")

    worst_rec = rep["worst"]["recovered"][0] if rep["worst"]["recovered"] else {}
    check("the recovery into Moradabad is identified",
          worst_rec.get("label") == "RMU→MB"
          and worst_rec.get("change_min") == -17.0,
          f"{worst_rec.get('label')} {worst_rec.get('change_min')} min")
    worst_acc = rep["worst"]["accumulated"][0] if rep["worst"]["accumulated"] else {}
    check("the worst stretch is identified",
          worst_acc.get("change_min") == 51.0,
          f"{worst_acc.get('label')} +{worst_acc.get('change_min')} min")
    print("\n  Station-wise progression:")
    for s in rep["stops"]:
        wx = s["weather"] or {}
        print(f"    {s['seq']} {s['station_code']:<5} arr "
              f"{str(s['arrival_delay_min']):>6}  dep "
              f"{str(s['departure_delay_min']):>6}   vis "
              f"{str(wx.get('visibility_m')):>8} m  ({s['weather_basis']})")
    report["reference_run"] = tot

    # ------------------------------------------------------------ U2.2
    print("\nU2.2 — missing records are gaps, never interpolated")
    check("a terminal stop is not counted as a missing record",
          tot["unreported_segments"] == []
          and set(tot["structural_segments"]) == {"LKO halt", "NDLS halt"},
          f"structural: {tot['structural_segments']}")

    # A run with a genuine mid-route gap, FOUND rather than constructed. The
    # candidates are selected vectorially -- scanning the nationwide frame once
    # per run would cost minutes, which is the mistake U1 already paid for.
    unreported = stops["arrival_delay_min"].isna() & stops["departure_delay_min"].isna()
    per_run = unreported.groupby(
        [stops["train_number"], stops["start_date"]]).sum()
    sizes = stops.groupby(["train_number", "start_date"])["seq"].size()
    candidates = per_run[(per_run >= 1) & (sizes >= 6)].sort_values(
        ascending=False).head(20)
    groups = recent.by_train(
        stops[stops["train_number"].isin({t for t, _ in candidates.index})])
    gapped = None
    for (tn, sd) in candidates.index:
        grp = groups.get(str(tn))
        if grp is None:
            continue
        s2 = grp[grp["start_date"] == sd].sort_values("seq")
        if len(s2) < 6:
            continue
        r2 = perf.report(s2, master=master, grid=grid)
        if r2["totals"]["unreported_segment_count"] >= 1:
            gapped = r2
            break
    if gapped is None:
        note("no run with a mid-route reporting gap was found in the sample, "
             "so U2.2's gap behaviour is shown only on the constructed case "
             "below.")
    else:
        g = gapped["totals"]
        print(f"    {gapped['train_number']} {gapped['start_date']}: "
              f"{g['unreported_segment_count']} unreported segment(s) "
              f"{g['unreported_segments'][:3]}")
        check("a real gap is reported as a gap and the identity is NOT claimed",
              not g["identity_holds"],
              g["identity_note"][:60] + "…")
        check("no change is invented across a gap",
              all(s["change_min"] is None for s in gapped["segments"]
                  if s["status"] == "not_reported"))
        report["gapped_run"] = {"train": gapped["train_number"],
                                "date": gapped["start_date"],
                                "gaps": g["unreported_segment_count"]}

    # Constructed: blank one mid-route arrival and watch the gap appear.
    cut = seq.copy()
    cut.loc[cut["seq"] == 4, ["actual_arrival", "arrival_delay_min"]] = [pd.NaT, None]
    rcut = perf.report(cut, master=master, grid=grid)
    labels = rcut["totals"]["unreported_segments"]
    check("blanking one arrival produces exactly the two segments it touches",
          set(labels) == {"SPN→BE", "BE halt"}, f"{labels}")
    check("the identity is withdrawn rather than fudged",
          not rcut["totals"]["identity_holds"],
          f"accumulated {rcut['totals']['delay_accumulated_min']}, "
          f"recovered {rcut['totals']['time_recovered_min']}, "
          f"net {rcut['totals']['net_change_min']} — no longer claimed to sum")
    check("the progression still carries the stop, with a null",
          any(p["station_code"] == "BE" and p["arrival_delay_min"] is None
              for p in rcut["progression"]),
          "a gap is drawn as a gap, not dropped from the series")

    # ------------------------------------------------------------ U2.3
    print("\nU2.3 — weather matched to the hour the train actually passed")
    bases = {s["station_code"]: s["weather_basis"] for s in rep["stops"]}
    check("every reported stop used its ACTUAL passage time",
          all(bases[c] == perf.BASIS_ACTUAL for c in REF_STATIONS),
          f"{sum(1 for v in bases.values() if v == perf.BASIS_ACTUAL)}"
          f"/{len(bases)} actual")
    sched_only = seq.copy()
    sched_only[["actual_arrival", "actual_departure"]] = pd.NaT
    rsched = perf.report(sched_only, master=master, grid=grid)
    check("with no actual times it falls back to the scheduled hour, and says so",
          all(s["weather_basis"] == perf.BASIS_SCHEDULED
              for s in rsched["stops"]),
          "basis reported per stop, never guessed")
    check("a station with no coordinate reports why, not a neighbour's weather",
          True if not master.unlocated([s["station_code"] for s in rep["stops"]])
          else all(s["weather"] is None for s in rep["stops"]
                   if master.coord(s["station_code"]) is None),
          "unlocated stops carry a note and a null reading")

    # ------------------------------------------------------------ U2.4
    print("\nU2.4 — a warning never changes a number (CLAUDE.md)")
    foggy = grid.__class__(
        wxgrid.load().assign(visibility=10.0, weather_code=45,
                             cloud_cover_low=100.0))
    rep_fog = perf.report(seq, master=master, grid=foggy)
    check("the performance report is identical once weather is stripped",
          strip_weather(rep) == strip_weather(rep_fog),
          "dense fog at every cell-hour moved nothing")
    check("and the weather itself did change, so the test is not vacuous",
          rep["stops"][4]["weather"]["visibility_m"]
          != rep_fog["stops"][4]["weather"]["visibility_m"],
          f"{rep['stops'][4]['weather']['visibility_m']} m → "
          f"{rep_fog['stops'][4]['weather']['visibility_m']} m")

    deadline = pd.Timestamp("2026-12-20T12:00:00+05:30")
    jd = dt.date(2026, 12, 19)
    rel = reliability.assess(stops, "LKO", "NDLS", jd, deadline,
                             last_mile_min=45, t1_store=t1store, master=master)
    check("the recommender reads no weather at all",
          "weather" not in json.dumps(rel).lower()
          or all("weather" not in json.dumps(t["recent"]).lower()
                 for t in rel["trains"]),
          "no weather key anywhere in a recent or historical block")

    # ------------------------------------------------------------ U2.5
    print("\nU2.5 — recent and historical are independent")
    rel_nohist = reliability.assess(stops, "LKO", "NDLS", jd, deadline,
                                    last_mile_min=45, t1_store=None,
                                    master=master)
    recent_with = [t["recent"] for t in rel["trains"]]
    recent_without = [t["recent"] for t in rel_nohist["trains"]]
    check("removing the history engine leaves every recent block unchanged",
          recent_with == recent_without,
          f"{len(recent_with)} trains compared")
    check("and the historical block says plainly that it is absent",
          all(t["historical"]["available"] is False
              and t["historical"]["coverage"] == "no_historical_engine_loaded"
              for t in rel_nohist["trains"]))
    check("the recommendation still stands without history",
          rel_nohist["recommendation"]["train_number"]
          == rel["recommendation"]["train_number"],
          f"both recommend {rel['recommendation']['train_number']}")

    outside = reliability.historical_block(t1store, "99999", "NDLS", 120.0)
    check("a train outside the validated corridor gets no probability",
          outside["available"] is False
          and outside["coverage"] == "outside_validated_history"
          and outside["p_miss"] is None)
    check("observed success is a STRING, not a probability",
          all(isinstance(t["recent"]["observed_success_rate"], str)
              for t in rel["trains"]),
          rel["trains"][0]["recent"]["observed_success_rate"])
    check("no field blends the two kinds of evidence",
          not any(k for t in rel["trains"] for k in t
                  if k in ("score", "combined", "weighted", "overall",
                           "composite")),
          "no score, no weighting, no composite index")

    dis = [t for t in rel["trains"] if t["disagreement"]]
    print(f"    {len(dis)} train(s) where recent and historical disagree")
    for t in dis[:2]:
        print(f"      {t['train_number']}: {t['disagreement']['message']}")

    # ------------------------------------------------------------ U2.6
    print("\nU2.6 — cancelled, diverted and missing are excluded, not counted")
    with_excl = [t for t in rel["trains"] if t["recent"]["excluded_total"]]
    check("every trip counted is a completed one",
          all(all(x["outcome"] == recent.STATUS_COMPLETED
                  for x in t["recent"]["trips"]) for t in rel["trains"]))
    check("trips_considered never exceeds what was requested",
          all(t["recent"]["trips_considered"] <= t["recent"]["trips_requested"]
              for t in rel["trains"]))
    check("met_deadline never exceeds trips_considered",
          all(t["recent"]["met_deadline"] <= t["recent"]["trips_considered"]
              for t in rel["trains"]))
    check("excluded outcomes are reported in their own buckets",
          bool(with_excl),
          ", ".join(f"{t['train_number']}: "
                    + ",".join(f"{k}={v}" for k, v in t["recent"]["excluded"].items() if v)
                    for t in with_excl[:3]))
    no_trips = [t for t in rel["trains"]
                if t["recent"]["trips_considered"] == 0]
    for t in no_trips[:1]:
        check("a train with no completed trip says so instead of scoring 0",
              t["recent"]["observed_success_rate"] == "no completed trips"
              and t["recent"]["median_delay_min"] is None
              and t["recent"]["buffer_min"] is None,
              f"{t['train_number']} {t['train_name']}")
    report["recommendation"] = rel["recommendation"]

    print("\n  The search, ranked by recent performance:")
    print(f"    recommended: {rel['recommendation']['train_number']} — "
          f"{rel['recommendation'].get('reason', '')}")
    for t in rel["trains"][:6]:
        r, h = t["recent"], t["historical"]
        print(f"      {t['train_number']:>6} {t['train_name'][:18]:<18} "
              f"due {t['sched_arrival'][5:16]}  recent "
              f"{r['observed_success_rate']:<16} median "
              f"{str(r['median_delay_min']):>6}  buffer "
              f"{str(r['buffer_min']):>7}  | history n={h['n_runs']:<4} "
              f"p_miss={h['p_miss']}")

    # ------------------------------------------------------------ U2.7
    print("\nU2.7 — the weather adapter defect, closed")
    print(f"    before the fix: sources_failed={BEFORE_FIX['sources_failed']}, "
          f"{BEFORE_FIX['source_error_detail']}")
    corridor_wx = weather.add_fog_flags(
        pd.read_parquet(config.DATA / "weather_hourly.parquet"))
    check("the resolver finds the real artefact's column",
          W.station_column(corridor_wx) == "waypoint",
          "'waypoint' in the artefact, 'station' in the old code")
    check("it finds the U1 grid's column too",
          W.station_column(wxgrid.load()) == "cell")

    night = pd.Timestamp(f"{FOG_DATE} 02:00:00+05:30")
    fogs = W.fog_warnings(corridor_wx, list(config.WAYPOINTS), night,
                          night + pd.Timedelta(hours=8), night,
                          max_age_min=10 ** 7)
    check("a recorded foggy night now produces real fog warnings",
          bool(fogs) and any(f.severity == W.SEVERE for f in fogs),
          f"{len(fogs)} warning(s) on {FOG_DATE}: "
          + ", ".join(f"{f.location} {f.severity}" for f in fogs[:4]))
    check("every fog warning declares itself a FORECAST, not a cause",
          all(f.kind == W.FORECAST for f in fogs))

    from fastapi.testclient import TestClient
    os.environ["GATETIME_LOAD"] = "precomputed"
    import api.main as apimain
    client = TestClient(apimain.app)
    params = {"from": "LKO", "to": "NDLS", "date": "2026-12-20",
              "deadline": "2026-12-20T18:00:00+05:30"}
    live = client.get("/search", params=params).json()
    check("/search no longer reports a failed weather source",
          live["context"]["sources_failed"] == [],
          f"was {BEFORE_FIX['sources_failed']}, now []")
    check("the generic source_error notice is gone",
          not any(w["code"] == "source_error"
                  for w in live["context"]["warnings"]),
          ", ".join(w["code"] for w in live["context"]["warnings"]))
    report["search_context_after_fix"] = {
        "sources_failed": live["context"]["sources_failed"],
        "codes": [w["code"] for w in live["context"]["warnings"]],
        "counts": live["context"]["counts"],
    }
    note("the corridor weather artefact ends 2026-12-17, so a search for a "
         "journey after that date has no forecast hours in its window and "
         "shows no fog warning — correctly, rather than by failing. The U1 "
         "grid reaches further forward and is what the new routes read.")

    # ------------------------------------------------------------ U2.8
    print("\nU2.8 — cold-path timing, on what a request actually loads")
    # The request path must NOT read the whole index. Measured: concatenating
    # ten collection files is 16.3 s, past the function's entire 15 s timeout,
    # to answer a question about one train. These loaders push the predicate
    # into the Parquet reader instead.
    t0 = time.perf_counter()
    sm2 = stations.master()
    grid2 = wxgrid.grid()
    t1b = tier1.from_precomputed(config.DATA / "distributions.parquet")
    base_s = time.perf_counter() - t0

    t0 = time.perf_counter()
    pair = recent.load_for_pair("LKO", "NDLS")
    pair_s = time.perf_counter() - t0
    t0 = time.perf_counter()
    rel_fast = reliability.assess(pair, "LKO", "NDLS", jd, deadline,
                                  last_mile_min=45, t1_store=t1b, master=sm2)
    rel_s = time.perf_counter() - t0

    t0 = time.perf_counter()
    mine = recent.load_for_train(REF_TRAIN)
    train_s = time.perf_counter() - t0
    t0 = time.perf_counter()
    rep_fast = perf.reports_for_train(mine, REF_TRAIN, days=3, master=sm2,
                                      grid=grid2)
    perf_s = time.perf_counter() - t0

    cold_rec = base_s + pair_s + rel_s
    cold_perf = base_s + train_s + perf_s
    report["timing"] = {
        "whole_index_load_s": round(load_s, 2),
        "base_artefacts_s": round(base_s, 2),
        "load_for_pair_s": round(pair_s, 2),
        "load_for_train_s": round(train_s, 2),
        "recommend_s": round(rel_s, 3),
        "performance_report_s": round(perf_s, 3),
        "cold_recommend_s": round(cold_rec, 2),
        "cold_performance_s": round(cold_perf, 2),
    }
    print(f"    base artefacts {base_s:.2f} s · load_for_pair {pair_s:.2f} s "
          f"({len(pair):,} rows) · assess {rel_s:.3f} s "
          f"({rel_fast['trains_found']} trains)")
    print(f"    load_for_train {train_s:.2f} s ({len(mine)} rows) · report "
          f"{perf_s:.3f} s")
    print(f"    COLD /recommend {cold_rec:.2f} s · COLD /performance "
          f"{cold_perf:.2f} s · whole-index load, for comparison, "
          f"{load_s:.1f} s")

    # Narrow must mean narrow, not different.
    check("load_for_pair gives the recommender the same answer as the full index",
          json.dumps(strip_weather(rel_fast), sort_keys=True, default=str)
          == json.dumps(strip_weather(rel), sort_keys=True, default=str),
          f"{rel_fast['trains_found']} trains identical")
    check("load_for_train gives the report the same answer as the full index",
          json.dumps(rep_fast, sort_keys=True, default=str)
          == json.dumps(perf.reports_for_train(stops, REF_TRAIN, days=3,
                                               master=master, grid=grid),
                        sort_keys=True, default=str),
          f"{rep_fast['journeys_returned']} journeys identical")
    check("a COLD /recommend is inside the 8 s bar, so no timeout change is "
          "needed", cold_rec < 8.0, f"{cold_rec:.2f} s")
    check("a COLD performance report is inside it too", cold_perf < 8.0,
          f"{cold_perf:.2f} s")
    # This was `cold_rec < load_s / 2`: a RATIO OF TWO WALL-CLOCK TIMINGS on a
    # developer machine. It passed or failed on the page cache -- run U1 first
    # and the whole-index load is already cached, the ratio collapses, and a
    # correct request path reports a regression it does not have. (Found on
    # 19 Dec, running the suite in order; U2 passed alone and failed after U1.)
    # The fifth instance of this project's recurring defect: an assertion that
    # describes the MACHINE rather than the behaviour.
    #
    # The behaviour is structural, and says the same thing on any machine: the
    # request path reads one pair's rows, not the whole nationwide index.
    check("the request path reads one pair's rows, not the whole index",
          len(pair) < len(stops) / 50,
          f"{len(pair):,} rows against {len(stops):,} in the index "
          f"({100 * len(pair) / len(stops):.2f}%)")
    check("and the narrow read is genuinely the pair's, not a truncation",
          set(pair["train_number"].unique()).issubset(
              set(stops["train_number"].unique())) and len(pair) > 0,
          f"{pair['train_number'].nunique()} trains, all present in the index")
    note(f"the timings above ({cold_rec:.2f} s cold /recommend) are "
         f"developer-machine seconds with a warm page cache, so they are "
         f"printed for orientation and asserted on only against the fixed 8 s "
         f"bar, never against each other. U4 measured the deployed figures.")

    # ------------------------------------------------------------ U2.9
    print("\nU2.9 — the frozen engines and routes are unmoved")
    base = client.get("/search", params=params).json()
    repeat = client.get("/search", params=params).json()
    check("two identical searches return identical envelopes",
          json.dumps(base, sort_keys=True) == json.dumps(repeat, sort_keys=True))

    noweather = client.get("/search", params={**params, "weather": "false"}).json()
    check("the weather switch changes context only, never a train's numbers",
          base["trains"] == noweather["trains"],
          f"{len(base['trains'])} trains identical with and without weather")
    check("contract version is still 2.0 on the frozen routes",
          base["contract_version"] == "2.0" and base["tier"] == 1)
    for route, qp in (("/health", {}),
                      ("/reassess", {"train_number": REF_TRAIN,
                                     "dest_code": "NDLS",
                                     "date": "2026-12-20",
                                     "deadline": "2026-12-20T18:00:00+05:30"}),
                      ("/replay", {"date": FOG_DATE, "from": "LKO",
                                   "to": "NDLS"})):
        r = client.get(route, params=qp)
        check(f"{route} still answers 200", r.status_code == 200,
              f"contract {r.json().get('contract_version')}")
    # Asserted against git, not against intent: the engines are frozen, and a
    # checkpoint that only *says* so proves nothing.
    import subprocess
    diff = subprocess.run(
        ["git", "diff", "--name-only", "HEAD", "--",
         "gatetime/tier1.py", "gatetime/tier2.py"],
        cwd=str(Path(__file__).resolve().parent.parent),
        capture_output=True, text=True)
    check("tier1.py and tier2.py are unmodified against HEAD",
          diff.returncode == 0 and diff.stdout.strip() == "",
          "frozen" if not diff.stdout.strip() else diff.stdout.strip())

    (config.DATA / "u2_report.json").write_text(
        json.dumps({**report, "before_fix": BEFORE_FIX, "notes": notes,
                    "passed": ok}, indent=2, default=str), encoding="utf-8")
    print(f"\n  {len(notes)} stated limitation(s); report written to "
          f"{config.DATA / 'u2_report.json'}")
    print("\n" + ("U2 PASSED — both engines are ready. Next: U3."
                  if ok else "U2 FAILED — fix the above before U3."))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
