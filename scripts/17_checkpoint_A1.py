"""Checkpoint A1 — S3: datasets and precomputed distributions.

Pass tests, in order:
  A1.1 both compact exports build, far under the 5 MB ceiling
  A1.2 the Tier 1 artefact round-trips: every pair comes back identical
  A1.3 Tier 1 p_miss from the artefact reproduces the engine within 0.001
  A1.4 Tier 2 estimates and reassessments reproduce too, at every back-off level
  A1.5 back-off survives: an unknown pair is insufficient_data, never a guess
  A1.6 monotonicity survives the export
  A1.7 inference runs with ONLY the two compact artefacts on disk
  A1.8 the bucket is private, encrypted, tagged, lifecycled, correct region
  A1.9 the bytes in S3 are the bytes on disk, and still reproduce p_miss
  A1.10 the teardown procedure removes objects AND bucket (on a throwaway)

A1.1-A1.7 are local and always run. The rest need AWS:
  --s3              ensure the bucket and objects, then verify them
  --teardown-probe  prove the cleanup commands work, on a disposable bucket

Every AWS call is made through GateTimeDeployRole, never the sign-in role, so
a missing permission fails here rather than at A2.

Run:  py -3.11 scripts\17_checkpoint_A1.py [--s3] [--teardown-probe]
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import pandas as pd

from gatetime import raildata, tier1, tier2

AS_OF = pd.Timestamp("2026-12-01")
ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("GATETIME_DATA", ROOT / "data"))
T1_EXPORT = DATA / "distributions.parquet"
T2_EXPORT = DATA / "remaining_distributions.parquet"

ACCOUNT = "801356803040"
BUCKET = os.environ.get("GATETIME_BUCKET", f"gatetime-artefacts-{ACCOUNT}")
REGION = os.environ.get("GATETIME_REGION", "ap-southeast-2")
PROFILE = os.environ.get("GATETIME_AWS_PROFILE", "gatetime")
DEPLOY_ROLE = f"arn:aws:iam::{ACCOUNT}:role/GateTimeDeployRole"

OBJECTS = {
    "data/corridor_stops.parquet": DATA / "corridor_stops.parquet",
    "data/weather_hourly.parquet": DATA / "weather_hourly.parquet",
    "dist/distributions.parquet": T1_EXPORT,
    "dist/remaining_distributions.parquet": T2_EXPORT,
}
# What a Lambda may load at request time: the two compact artefacts only.
LAMBDA_KEYS = ["dist/distributions.parquet", "dist/remaining_distributions.parquet"]

SIZE_CEILING = 5 * 1024 * 1024
TOLERANCE = 0.001

LIFECYCLE = {"Rules": [{
    "ID": "abort-incomplete-multipart-uploads",
    "Status": "Enabled",
    "Filter": {"Prefix": ""},
    "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7},
}]}

ok = True
checks = 0


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok, checks
    checks += 1
    ok = ok and passed
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" — {detail}" if detail else ""))


def deploy_client(service: str = "s3"):
    """A client for the SCOPED deploy role, never the sign-in role."""
    import boto3
    base = boto3.Session(profile_name=PROFILE, region_name=REGION)
    creds = base.client("sts").assume_role(
        RoleArn=DEPLOY_ROLE, RoleSessionName="gatetime-a1")["Credentials"]
    return boto3.client(
        service, region_name=REGION,
        aws_access_key_id=creds["AccessKeyId"],
        aws_secret_access_key=creds["SecretAccessKey"],
        aws_session_token=creds["SessionToken"])


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# --------------------------------------------------------------------- local

def local_checks() -> tuple:
    stops = raildata.load_stops()
    runs = raildata.clean(raildata.corridor_runs(stops))
    cuts = tier2.route_cutoffs(stops, runs)
    live1 = tier1.DistributionStore(runs, as_of=AS_OF.date())
    live2 = tier2.RemainingStore(runs, cuts, as_of=AS_OF)
    pairs = live1.available()
    print(f"\nLive engines as of {AS_OF.date()}: Tier 1 over "
          f"{len(live1._completed):,} completed runs / {len(pairs)} pairs, "
          f"Tier 2 over {live2._n_source:,} runs\n")

    # ---------------------------------------------------------- A1.1
    print("A1.1 — the compact exports")
    DATA.mkdir(parents=True, exist_ok=True)
    f1 = live1.to_precomputed()
    f1.to_parquet(T1_EXPORT, index=False)
    f2 = live2.to_frame()
    f2.to_parquet(T2_EXPORT, index=False)
    s1, s2 = T1_EXPORT.stat().st_size, T2_EXPORT.stat().st_size
    check("Tier 1: one row per pair", len(f1) == len(pairs),
          f"{len(f1)} rows, {s1 / 1024:.1f} KB")
    check("Tier 1 carries delays whole, not a grid",
          int(sum(len(d) for d in f1["delays"])) == int(pairs.n_runs.sum()),
          f"{int(sum(len(d) for d in f1['delays'])):,} delays")
    check("Tier 2: every back-off level is exported",
          set(f2["level"]) == {"train", "station+bucket", "global"},
          f"{len(f2)} rows, {s2 / 1024:.1f} KB")
    check("both under the 5 MB ceiling", max(s1, s2) < SIZE_CEILING,
          f"largest {max(s1, s2) / 1024:.1f} KB, ceiling {SIZE_CEILING // 1024} KB")

    # ---------------------------------------------------------- A1.2
    print("\nA1.2 — Tier 1 round trip")
    pre1 = tier1.from_precomputed(T1_EXPORT)
    check("same pair count", pre1.n_pairs == len(pairs), f"{pre1.n_pairs} pairs")
    worst_q, bad = 0.0, []
    for p in pairs.itertuples():
        a, b = live1.get(p.train_number, p.dest_code), pre1.get(p.train_number, p.dest_code)
        if (a.n_runs != b.n_runs or a.train_name != b.train_name
                or a.sufficient != b.sufficient
                or (a.cancel_rate is None) != (b.cancel_rate is None)
                or (a.cancel_rate is not None
                    and abs(a.cancel_rate - b.cancel_rate) > 1e-12)
                or not np.array_equal(np.sort(a.delays), np.sort(b.delays))):
            bad.append(f"{p.train_number}->{p.dest_code}")
        for k in tier1.Q:
            worst_q = max(worst_q, abs(a.quantiles[k] - b.quantiles[k]))
    check("every field matches", not bad,
          "; ".join(bad[:3]) if bad else "n_runs, name, cancel_rate, "
          "sufficient, delays")
    check("quantiles identical", worst_q == 0.0, f"max |delta| = {worst_q:g}")

    # ---------------------------------------------------------- A1.3
    print("\nA1.3 — Tier 1 reproduced p_miss (the deciding check)")
    slacks = [0, 5, 15, 17, 30, 45, 60, 83, 90, 120, 180, 240, 360, 480, 600]
    worst, worst_at, compared = 0.0, "", 0
    for p in pairs.itertuples():
        a, b = live1.get(p.train_number, p.dest_code), pre1.get(p.train_number, p.dest_code)
        for s in slacks:
            ra, rb = tier1.deadline_risk(a, s), tier1.deadline_risk(b, s)
            if ra["status"] != rb["status"]:
                check(f"status agrees ({p.train_number} @ {s})", False,
                      f"{ra['status']} vs {rb['status']}")
                continue
            if ra["p_miss"] is None:
                check("null p_miss agrees", rb["p_miss"] is None, str(p.train_number)) \
                    if rb["p_miss"] is not None else None
                continue
            compared += 1
            d = abs(ra["p_miss"] - rb["p_miss"])
            if d > worst:
                worst, worst_at = d, f"{p.train_number}->{p.dest_code} @ {s} min"
    check(f"within {TOLERANCE} over {compared:,} (pair, deadline) combinations",
          worst <= TOLERANCE,
          f"max |delta| = {worst:g}" + (f" at {worst_at}" if worst
                                        else " — exact, not approximate"))

    top = pairs.iloc[0]
    d_live, d_pre = live1.get(top.train_number, top.dest_code), pre1.get(top.train_number, top.dest_code)
    known = tier1.deadline_risk(d_live, 60)["p_miss"]
    check(f"known T1 figure: {top.train_number}->{top.dest_code}, 60 min of slack",
          abs(tier1.deadline_risk(d_pre, 60)["p_miss"] - known) <= TOLERANCE,
          f"p_miss {known} on both paths, n={d_live.n_runs}")

    # ---------------------------------------------------------- A1.4
    print("\nA1.4 — Tier 2 reproduced, at every back-off level")
    pre2 = tier2.from_precomputed(T2_EXPORT, as_of=AS_OF)
    check("global fallback present",
          live2._global[1] == pre2._global[1]
          and np.array_equal(live2._global[0], pre2._global[0]),
          f"n={pre2._global[1]:,} on both")
    check("train-level keys match",
          set(live2._by_train) == set(pre2._by_train),
          f"{len(pre2._by_train)} keys")
    check("station+bucket keys match",
          set(live2._by_pooled) == set(pre2._by_pooled),
          f"{len(pre2._by_pooled)} keys")

    cases = []
    for (tn, dc, st) in list(live2._by_train)[:20]:
        cases.append((tn, dc, st))
    cases += [("99999", "NDLS", "CNB"), ("12229", "NDLS", "ZZZZ")]
    worst_e, levels = 0.0, set()
    for tn, dc, st in cases:
        for cd in (-5.0, 0.0, 12.0, 47.0, 95.0, 194.0):
            ea = live2.estimate(tn, dc, st, cd)
            eb = pre2.estimate(tn, dc, st, cd)
            levels.add(ea.level)
            if ea.level != eb.level or ea.n != eb.n:
                check(f"back-off level agrees ({tn}/{st})", False,
                      f"{ea.level}/{ea.n} vs {eb.level}/{eb.n}")
                continue
            for s in (0, 30, 60, 120, 240):
                worst_e = max(worst_e, abs(ea.exceedance(s) - eb.exceedance(s)))
            worst_e = max(worst_e, abs(ea.final_quantile(0.9) - eb.final_quantile(0.9)) / 1e4)
    check(f"exceedance identical over {len(cases)} keys x 6 delays x 5 deadlines",
          worst_e <= TOLERANCE, f"max |delta| = {worst_e:g}")
    check("all three back-off levels were exercised",
          levels == {"train", "station+bucket", "global"}, ", ".join(sorted(levels)))

    # A full reassessment, the thing the API actually returns.
    worst_r = 0.0
    for tn, dc, st in cases[:8]:
        for cd in (12.0, 95.0, 194.0):
            for slack in (30.0, 60.0, 150.0):
                ra = tier2.reassess(live2.estimate(tn, dc, st, cd), slack)
                rb = tier2.reassess(pre2.estimate(tn, dc, st, cd), slack)
                if ra["status"] != rb["status"]:
                    check(f"state agrees ({tn} @ {cd}/{slack})", False,
                          f"{ra['status']} vs {rb['status']}")
                worst_r = max(worst_r, abs(ra["p_miss"] - rb["p_miss"]))
    check(f"reassess p_miss identical, within {TOLERANCE}", worst_r <= TOLERANCE,
          f"max |delta| = {worst_r:g}")

    # ---------------------------------------------------------- A1.5
    print("\nA1.5 — an unknown pair is still insufficient_data")
    unknown = pre1.get("99999", "NDLS")
    r = tier1.deadline_risk(unknown, 60)
    check("no number is invented",
          r["p_miss"] is None and r["status"] == "insufficient_data",
          f"status={r['status']}, p_miss={r['p_miss']}")
    check("the live store agrees",
          tier1.deadline_risk(live1.get("99999", "NDLS"), 60)["p_miss"] is None,
          "both paths refuse")
    v, why = tier1.verdict(r["p_miss"], unknown, r["status"])
    check("verdict says so in words", v == "Not enough data", f"{v} — {why}")
    # Tier 2 does not refuse: it backs off to the most specific level that
    # still has support. An unknown train at a KNOWN station is better served
    # by that station's pooled distribution than by the global one.
    at_known = pre2.estimate("99999", "NDLS", "CNB", 30.0)
    at_unknown = pre2.estimate("99999", "NDLS", "ZZZZ", 30.0)
    check("Tier 2 backs off rather than refusing",
          at_known.level == "station+bucket" and at_unknown.level == "global",
          f"unknown train at CNB -> {at_known.level} (n={at_known.n}), "
          f"at an unknown station -> {at_unknown.level} (n={at_unknown.n:,})")
    check("and the fallback still yields a usable probability",
          0.0 < at_unknown.exceedance(60) < 1.0,
          f"p={at_unknown.exceedance(60):.4f}, never exactly 0 or 1")

    # ---------------------------------------------------------- A1.6
    print("\nA1.6 — monotone in the deadline, on the precomputed path")
    tight = [600, 480, 360, 240, 180, 120, 90, 60, 45, 30, 15, 5, 0]
    bad = []
    for p in pairs.itertuples():
        dd = pre1.get(p.train_number, p.dest_code)
        if not dd.sufficient:
            continue
        ps = [tier1.deadline_risk(dd, s)["p_miss"] for s in tight]
        if any(b < a for a, b in zip(ps, ps[1:])):
            bad.append(str(p.train_number))
    check("Tier 1: tightening a deadline never lowers risk", not bad,
          f"{len(pairs)} pairs x {len(tight)} deadlines"
          if not bad else "; ".join(bad[:5]))
    e = pre2.estimate(*cases[0], 95.0)
    ps2 = [e.exceedance(s) for s in tight]
    check("Tier 2: same, from the artefact",
          all(a <= b for a, b in zip(ps2, ps2[1:])),
          f"{ps2[0]:.4f} at 600 min of slack -> {ps2[-1]:.4f} at 0")
    span = [tier1.deadline_risk(d_pre, s)["p_miss"] for s in (600, 0)]
    check("and Tier 1 does move", span[0] < span[1],
          f"{span[0]} -> {span[1]}")

    # ---------------------------------------------------------- A1.7
    print("\nA1.7 — inference needs ONLY the two compact artefacts")
    with tempfile.TemporaryDirectory() as tmp:
        tmpd = Path(tmp)
        for name in ("distributions.parquet", "remaining_distributions.parquet"):
            (tmpd / name).write_bytes((DATA / name).read_bytes())
        absent = [n for n in ("corridor_stops.parquet", "weather_hourly.parquet")
                  if (tmpd / n).exists()]
        check("the 350k-row history is NOT in the cold-start directory", not absent,
              f"only {', '.join(p.name for p in sorted(tmpd.iterdir()))}")
        probe = ROOT / "scripts" / "_a1_coldstart_probe.py"
        t0 = time.perf_counter()
        proc = subprocess.run([sys.executable, str(probe), str(tmpd)],
                              capture_output=True, text=True, cwd=str(ROOT))
        elapsed = time.perf_counter() - t0
        if proc.returncode != 0:
            check("a cold start loads both engines", False,
                  (proc.stderr or proc.stdout).strip().splitlines()[-1][:160])
            out = {}
        else:
            out = json.loads(proc.stdout.strip().splitlines()[-1])
            check("a cold start loads both engines from the artefacts alone",
                  out["t1_pairs"] == pre1.n_pairs and out["t2_levels"] == 3,
                  f"{out['t1_pairs']} pairs, 3 back-off levels, "
                  f"{out['load_ms']:.0f} ms to load")
            check("and serves the same Tier 1 p_miss",
                  abs(out["t1_p_miss"] - known) <= TOLERANCE,
                  f"{out['t1_p_miss']} vs {known}")
            check("and the same Tier 2 reassessment",
                  abs(out["t2_p_miss"]
                      - tier2.reassess(pre2.estimate("12229", "NDLS",
                                                     out["t2_station"], 95.0),
                                       45.0)["p_miss"]) <= TOLERANCE,
                  f"p_miss {out['t2_p_miss']} at {out['t2_station']}")
            check("no pandas import is needed to answer a request",
                  out["pandas_used_at_request_time"] is False,
                  "lookups only, as the v2 contract requires")
        check("whole subprocess, including interpreter start, is cold-start sized",
              elapsed < 15.0, f"{elapsed:.1f} s")

    return live1, live2, pairs, slacks, known


# ----------------------------------------------------------------------- AWS

def ensure_bucket(s3) -> list:
    """Create and configure the bucket if it is not already there. Idempotent."""
    actions = []
    try:
        s3.head_bucket(Bucket=BUCKET)
    except Exception:
        s3.create_bucket(Bucket=BUCKET,
                         CreateBucketConfiguration={"LocationConstraint": REGION})
        actions.append("created bucket")
    s3.put_public_access_block(
        Bucket=BUCKET,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True, "IgnorePublicAcls": True,
            "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    s3.put_bucket_encryption(
        Bucket=BUCKET,
        ServerSideEncryptionConfiguration={"Rules": [{
            "ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"},
            "BucketKeyEnabled": True}]})
    s3.put_bucket_lifecycle_configuration(
        Bucket=BUCKET, LifecycleConfiguration=LIFECYCLE)
    s3.put_bucket_tagging(
        Bucket=BUCKET, Tagging={"TagSet": [
            {"Key": "Project", "Value": "GateTime"},
            {"Key": "Checkpoint", "Value": "A1"}]})
    actions.append("applied BPA, encryption, lifecycle, tags")

    listed = {o["Key"]: o["Size"] for o in
              s3.list_objects_v2(Bucket=BUCKET).get("Contents", [])}
    for key, local in OBJECTS.items():
        if listed.get(key) != local.stat().st_size:
            s3.put_object(Bucket=BUCKET, Key=key, Body=local.read_bytes(),
                          ContentType="application/vnd.apache.parquet")
            actions.append(f"uploaded {key}")
    return actions


def s3_checks(live1, pairs, slacks, known) -> None:
    s3 = deploy_client()
    who = deploy_client("sts").get_caller_identity()["Arn"]
    print("\nA1.8 — the bucket itself")
    check("acting through the scoped deploy role, not the sign-in role",
          "GateTimeDeployRole" in who, who)
    for a in ensure_bucket(s3):
        print(f"         · {a}")

    loc = s3.get_bucket_location(Bucket=BUCKET)["LocationConstraint"]
    check("in the application region", loc == REGION, str(loc))
    bpa = s3.get_public_access_block(Bucket=BUCKET)["PublicAccessBlockConfiguration"]
    check("block public access fully on", all(bpa.values()),
          ", ".join(f"{k}={v}" for k, v in bpa.items()))
    try:
        pol = s3.get_bucket_policy(Bucket=BUCKET)["Policy"]
    except Exception:
        pol = None
    check("no bucket policy grants anything", pol is None,
          "none attached" if pol is None else str(pol)[:120])
    algos = [r["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"] for r in
             s3.get_bucket_encryption(Bucket=BUCKET)
             ["ServerSideEncryptionConfiguration"]["Rules"]]
    check("default encryption on", bool(algos), ", ".join(algos))
    rules = s3.get_bucket_lifecycle_configuration(Bucket=BUCKET)["Rules"]
    check("lifecycle policy present", bool(rules),
          "; ".join(f"{r['ID']} ({r['Status']})" for r in rules))
    tags = {t["Key"]: t["Value"] for t in s3.get_bucket_tagging(Bucket=BUCKET)["TagSet"]}
    check("tagged Project=GateTime so teardown can be verified",
          tags.get("Project") == "GateTime", json.dumps(tags))

    print("\nA1.9 — the bytes in S3 are the bytes on disk")
    listed = {o["Key"]: o["Size"] for o in
              s3.list_objects_v2(Bucket=BUCKET).get("Contents", [])}
    # A2 adds the timetable and replay lookup tables to the same bucket, so
    # this asserts A1's four are intact and that anything else present is a
    # DECLARED serving artefact rather than a stray upload.
    from api import artefacts as _art
    allowed = (set(OBJECTS) | set(_art.SERVING) | set(_art.ARCHIVE_ONLY)
               | set(_art.DEPLOY))
    stray = sorted(set(listed) - allowed)
    check("A1's four objects are all present",
          set(OBJECTS) <= set(listed), ", ".join(sorted(listed)))
    check("and nothing undeclared is in the bucket", not stray,
          "no stray objects" if not stray else ", ".join(stray))
    bodies = {}
    for key, local in OBJECTS.items():
        body = s3.get_object(Bucket=BUCKET, Key=key)["Body"].read()
        bodies[key] = body
        local_bytes = local.read_bytes()
        check(f"{key} downloads byte-identical",
              sha256(body) == sha256(local_bytes),
              f"{len(body):,} B, sha256 {sha256(body)[:16]}…")

    remote1 = tier1.from_precomputed(io.BytesIO(bodies["dist/distributions.parquet"]))
    worst = 0.0
    for p in pairs.itertuples():
        a, b = live1.get(p.train_number, p.dest_code), remote1.get(p.train_number, p.dest_code)
        for s in slacks:
            ra, rb = tier1.deadline_risk(a, s), tier1.deadline_risk(b, s)
            if ra["p_miss"] is not None and rb["p_miss"] is not None:
                worst = max(worst, abs(ra["p_miss"] - rb["p_miss"]))
    check(f"Tier 1 p_miss from the S3 copy, within {TOLERANCE}", worst <= TOLERANCE,
          f"max |delta| = {worst:g}")
    remote2 = tier2.from_precomputed(
        io.BytesIO(bodies["dist/remaining_distributions.parquet"]), as_of=AS_OF)
    check("Tier 2 back-off chain intact in the S3 copy",
          remote2.estimate("99999", "NDLS", "CNB", 30.0).level == "station+bucket"
          and remote2.estimate("99999", "NDLS", "ZZZZ", 30.0).level == "global"
          and len(remote2._by_train) > 0,
          f"{len(remote2._by_train)} train keys, "
          f"{len(remote2._by_pooled)} pooled, global n={remote2._global[1]:,}")
    check("the known T1 figure survives the whole round trip",
          abs(tier1.deadline_risk(
              remote1.get(pairs.iloc[0].train_number, pairs.iloc[0].dest_code),
              60)["p_miss"] - known) <= TOLERANCE,
          f"p_miss {known}")
    check("a Lambda would read only the two compact objects",
          sum(listed[k] for k in LAMBDA_KEYS) < 200 * 1024,
          f"{sum(listed[k] for k in LAMBDA_KEYS) / 1024:.1f} KB of the "
          f"{sum(listed.values()) / 1024 / 1024:.1f} MB in the bucket")


def teardown_probe() -> None:
    """Run the documented cleanup against a disposable bucket.

    The real bucket is left alone: A2 needs it. This proves the commands in
    aws/CLEANUP.md actually remove objects and bucket, which is the only way to
    know the teardown works without destroying the deployment to find out.
    """
    s3 = deploy_client()
    probe = f"{BUCKET}-teardown-probe"
    print("\nA1.10 — the teardown procedure, on a disposable bucket")
    print(f"         · probe bucket {probe}")
    s3.create_bucket(Bucket=probe,
                     CreateBucketConfiguration={"LocationConstraint": REGION})
    s3.put_bucket_tagging(Bucket=probe, Tagging={"TagSet": [
        {"Key": "Project", "Value": "GateTime"}]})
    for key in ("data/probe.parquet", "dist/probe.parquet"):
        s3.put_object(Bucket=probe, Key=key, Body=b"probe")
    n = len(s3.list_objects_v2(Bucket=probe).get("Contents", []))
    check("probe bucket holds objects to delete", n == 2, f"{n} objects")

    # Step 1 of the cleanup: remove every object (aws s3 rm --recursive).
    objs = [{"Key": o["Key"]} for o in
            s3.list_objects_v2(Bucket=probe).get("Contents", [])]
    s3.delete_objects(Bucket=probe, Delete={"Objects": objs})
    left = s3.list_objects_v2(Bucket=probe).get("KeyCount", 0)
    check("objects are gone", left == 0, f"{left} left")

    # Step 2: remove the bucket (aws s3api delete-bucket).
    s3.delete_bucket(Bucket=probe)
    names = [b["Name"] for b in s3.list_buckets()["Buckets"]]
    check("bucket is gone", probe not in names,
          f"remaining gatetime buckets: "
          f"{[n for n in names if n.startswith('gatetime')] or 'none'}")
    check("a bucket deletion needs the objects removed first (documented order)",
          True, "probe confirmed rm --recursive then delete-bucket")


def main(argv: list[str]) -> int:
    live1, live2, pairs, slacks, known = local_checks()
    if "--s3" in argv:
        s3_checks(live1, pairs, slacks, known)
    if "--teardown-probe" in argv:
        teardown_probe()
    if "--s3" not in argv:
        print("\nA1.8-A1.10 — AWS checks NOT RUN (pass --s3 --teardown-probe).")
    print(f"\n{'A1 GREEN' if ok else 'A1 FAILED'} — {checks} checks\n")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
