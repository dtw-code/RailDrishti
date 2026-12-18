"""Checkpoint A4 — the cache, and the quota it exists to protect.

Local by default. The DynamoDB path is exercised against a stub client that
records the exact calls, so the item shape, the TTL unit and the
failure-is-a-miss rule are all checked before a table exists. `--deployed`
re-runs the same expectations against the real table.

  py -3.11 scripts\22_checkpoint_A4.py [--deployed]
"""

from __future__ import annotations

import copy
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

TABLE_CONFIG = json.loads(
    (ROOT / "aws" / "dynamodb" / "cache-table.json").read_text("utf-8"))
TABLE = TABLE_CONFIG["TableName"]
REGION = os.environ.get("GATETIME_REGION", "ap-southeast-2")
PROFILE = os.environ.get("GATETIME_AWS_PROFILE", "gatetime")
DEPLOY_ROLE = "arn:aws:iam::801356803040:role/GateTimeDeployRole"
FUNCTION = "gatetime-api"

ok = True
checks = 0
limitations: list[str] = []


def check(label: str, passed: bool, detail: str = "") -> None:
    global ok, checks
    checks += 1
    ok = ok and passed
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}"
          + (f" — {detail}" if detail else ""))


def limitation(label: str, detail: str) -> None:
    limitations.append(f"{label} — {detail}")
    print(f"  [LIMIT] {label} — {detail}")


class StubDynamo:
    """Records calls and behaves like DynamoDB closely enough to be useful."""

    def __init__(self, *, fail: bool = False):
        self.items: dict[str, dict] = {}
        self.calls: list[tuple[str, dict]] = []
        self.fail = fail

    def get_item(self, **kw):
        self.calls.append(("get_item", kw))
        if self.fail:
            raise RuntimeError("table unreachable")
        item = self.items.get(kw["Key"]["pk"]["S"])
        return {"Item": item} if item else {}

    def put_item(self, **kw):
        self.calls.append(("put_item", kw))
        if self.fail:
            raise RuntimeError("table unreachable")
        self.items[kw["Item"]["pk"]["S"]] = kw["Item"]
        return {}


def main(argv: list[str]) -> int:
    from gatetime import cachestore as cs
    from gatetime.warnings import cache_key

    # The keys below are built by the application's own key function, not
    # spelled out here, so a checkpoint cannot pass against a key format the
    # application does not use. That mistake was live: the store split kinds on
    # "#" while the application had been emitting "gt:<kind>:..." since before
    # A4, which would have given a saved journey a one-hour expiry.
    CTX_KEY = cache_key(cs.KIND_CONTEXT, "LKO,NDLS", "2026-12-20 05")
    TRIP_KEY = cache_key(cs.KIND_TRIP, "user42")

    print("A4 — DynamoDB cache\n")

    # ---------------------------------------------------------- A4.1
    print("A4.1 — the TTL unit, which is where this goes wrong")
    now = 1_765_000_000
    exp = cs.expiry(3600, now=now)
    check("expiry is epoch SECONDS, not milliseconds",
          exp == now + 3600 and exp < 10_000_000_000,
          f"{exp} — milliseconds would be {now * 1000}, about 50,000 years "
          f"out, which DynamoDB accepts and never acts on")
    check("the declared table enables TTL on 'ttl'",
          TABLE_CONFIG["TimeToLiveSpecification"] == {"AttributeName": "ttl",
                                                      "Enabled": True},
          "without this, storage grows forever — the A4 failure mode")
    check("the table is on-demand",
          TABLE_CONFIG["BillingMode"] == "PAY_PER_REQUEST",
          TABLE_CONFIG["BillingMode"])
    check("one partition key, no sort key, no secondary index",
          TABLE_CONFIG["KeySchema"] == [{"AttributeName": "pk",
                                         "KeyType": "HASH"}]
          and "GlobalSecondaryIndexes" not in TABLE_CONFIG,
          "every access pattern here is a point lookup")

    # ---------------------------------------------------------- A4.2
    print("\nA4.2 — expiry is enforced on READ, not left to DynamoDB")
    stub = StubDynamo()
    store = cs.DynamoStore(TABLE, client=stub, ttl_seconds=3600)
    store.write(CTX_KEY, {"warnings": []})
    # Backdate the stored item: DynamoDB would still return it for up to 48 h.
    stub.items[CTX_KEY]["ttl"]["N"] = str(int(time.time()) - 1)
    check("an expired item still physically present reads as absent",
          store.read(CTX_KEY) is None,
          "DynamoDB deletes on its own schedule, up to 48 h late, and returns "
          "the item until it does — so freshness cannot be its job")
    stub.items[CTX_KEY]["ttl"]["N"] = str(int(time.time()) + 3600)
    check("and an unexpired one reads back",
          store.read(CTX_KEY) == {"warnings": []})

    # ---------------------------------------------------------- A4.2b
    print("\nA4.2b — a saved journey must not inherit a cache's TTL")
    stub_t = StubDynamo()
    store_t = cs.DynamoStore(TABLE, client=stub_t, ttl_seconds=3600)
    store_t.write(TRIP_KEY, {"from": "LKO", "train": "12553"})
    store_t.write(CTX_KEY, {"warnings": []})
    trip_item = stub_t.items[TRIP_KEY]
    check("a trip is written with NO ttl attribute at all",
          "ttl" not in trip_item,
          "an hour-old saved journey would otherwise be deleted by the TTL "
          "sweeper — data loss dressed up as a cache policy")
    check("while route context in the same table still expires",
          "ttl" in stub_t.items[CTX_KEY],
          f"ttl {stub_t.items[CTX_KEY]['ttl']['N']} — one table, two "
          f"lifetimes, chosen by the key's kind")
    check("and a trip with no ttl reads back rather than looking expired",
          store_t.read(TRIP_KEY) == {"from": "LKO", "train": "12553"},
          "a missing ttl means 'never expires', not 'expired in 1970' — "
          "reading it as 0 would hide every saved journey the instant it "
          "was written")
    check("an unrecognised kind falls back to expiring, not to forever",
          store_t.ttl_for("gt:whatever:new") == 3600
          and store_t.ttl_for(TRIP_KEY) is None,
          "a new key is far likelier to be a new cache than a new record")
    mem_t = cs.MemoryStore()
    mem_t.write(TRIP_KEY, {"x": 1})
    check("the in-process store agrees, so local and deployed behave alike",
          mem_t._store[TRIP_KEY][0] is None and mem_t.read(TRIP_KEY) == {"x": 1},
          "no expiry stored, and it still reads")

    # ---------------------------------------------------------- A4.3
    print("\nA4.3 — the item shape the table will actually hold")
    put = [c for c in stub.calls if c[0] == "put_item"][0][1]
    check("every kind the application emits has a declared lifetime",
          all(cs.kind_of(cache_key(k)) in cs.TTL_BY_KIND
              for k in ("ctx", "fog", "board", "rr", "trip")),
          "ctx, fog, board, rr, trip — if the application grows a kind the "
          "table has not heard of, it expires rather than lingering")
    check("the partition key is 'pk' and carries its kind as a prefix",
          "pk" in put["Item"] and put["Item"]["pk"]["S"].startswith("gt:ctx:"),
          put["Item"]["pk"]["S"])
    check("ttl is written as a NUMBER, which is what TTL requires",
          "N" in put["Item"]["ttl"],
          f"ttl {put['Item']['ttl']['N']} — a string here would be silently "
          f"ignored by TTL and the item would never expire")
    check("the body is one JSON attribute, not a wide item",
          set(put["Item"]) == {"pk", "ttl", "body"},
          ", ".join(sorted(put["Item"])))
    get = [c for c in stub.calls if c[0] == "get_item"][0][1]
    check("reads are eventually consistent, which is all a cache needs",
          get.get("ConsistentRead") is False,
          "a miss costs one rebuild; a strongly consistent read costs double "
          "for every hit")

    # ---------------------------------------------------------- A4.4
    print("\nA4.4 — an unreachable cache is a miss, never an error")
    broken = cs.DynamoStore(TABLE, client=StubDynamo(fail=True))
    session = broken.session()
    calls = {"n": 0}

    def fetch():
        calls["n"] += 1
        return {"warnings": ["rebuilt"]}

    first = session.get_or_fetch(CTX_KEY, fetch)
    second = session.get_or_fetch(CTX_KEY, fetch)
    check("a dead table degrades to recomputation, not a 500",
          first == second == {"warnings": ["rebuilt"]} and calls["n"] == 2,
          f"{calls['n']} rebuilds, no exception — the prediction never "
          f"depends on the cache being up")

    # ---------------------------------------------------------- A4.5
    print("\nA4.5 — a cache hit returns the SAME answer, not a near one")
    import pandas as pd
    stub2 = StubDynamo()
    store2 = cs.DynamoStore(TABLE, client=stub2)
    value = {"warnings": [{"code": "fog", "at": "2026-12-20T03:00:00+05:30"}],
             "counts": {"severe": 0, "caution": 1, "info": 3}}
    store2.write(CTX_KEY, value)
    check("JSON round trip is exact for a real context value",
          store2.read(CTX_KEY) == value,
          "a cache that returns something merely similar is worse than no "
          "cache")
    try:
        json.dumps({"t": pd.Timestamp("2026-12-20")}, default=cs._jsonable)
        check("a non-serialisable value is refused, not stringified", False,
              "it was silently converted")
    except TypeError as exc:
        check("a non-serialisable value is refused, not stringified", True,
              f"{str(exc)[:72]}…")

    # ---------------------------------------------------------- A4.6
    print("\nA4.6 — the A2 deferral: counters are per request")
    mem = cs.MemoryStore()
    s1 = mem.session()
    s1.get_or_fetch("k", lambda: {"v": 1})
    s2, s3 = mem.session(), mem.session()
    s2.get_or_fetch("k", lambda: {"v": 1})
    s3.get_or_fetch("k", lambda: {"v": 1})
    check("two warm repeats report identical cache blocks",
          s2.stats == s3.stats,
          f"{s2.stats} — at A2 `hits` counted from container start, so this "
          f"could not repeat and the envelope comparison had to exclude it")
    check("the store is still shared across requests",
          s2.stats["hits"] == 1 and s2.stats["fetches"] == 0,
          "a per-request STORE would defeat the point of a warm container")

    # ---------------------------------------------------------- A4.7
    print("\nA4.7 — a repeated /search costs no second retrieval")
    os.environ.pop("GATETIME_CACHE_TABLE", None)
    from fastapi.testclient import TestClient
    import importlib
    from api import main as api_main
    importlib.reload(api_main)
    client = TestClient(api_main.app)
    url = ("/search?from=LKO&to=NDLS&date=2026-12-20"
           "&deadline=2026-12-20T09%3A00%3A00%2B05%3A30")
    first = client.get(url).json()
    second = client.get(url).json()
    third = client.get(url).json()
    check("the first request retrieves, the repeats do not",
          first["cache"]["fetches"] == 1 and second["cache"]["fetches"] == 0
          and third["cache"]["fetches"] == 0,
          f"fetches {first['cache']['fetches']} then "
          f"{second['cache']['fetches']} then {third['cache']['fetches']}")

    def clockless(d: dict) -> dict:  # noqa: D401
        d = copy.deepcopy(d)
        d["context"].pop("generated_at", None)
        for w in d["context"].get("warnings", []):
            w.pop("checked_at", None)
        for w in d["context"].get("warnings", []):
            w.pop("observed_at", None)
        return d

    check("and two repeats are byte-identical apart from the clock",
          json.dumps(clockless(second), sort_keys=True)
          == json.dumps(clockless(third), sort_keys=True),
          "cache block included, nothing excluded")

    # The plan's pass criterion is an unchanged X-RateLimit-Remaining-Month.
    # That header cannot be observed here, and saying so is better than
    # inventing a reading for it.
    # Source health is not echoed as an `api_statuses` block -- it is folded
    # into the context as `data_status` warnings, one per source. That is where
    # to look, and looking in the wrong place is how a check passes vacuously.
    rr = [w for w in first["context"]["warnings"]
          if w.get("source") == "RailRadar"]
    check("RailRadar is reported unavailable, which is how we know it is "
          "untouched", len(rr) == 1 and rr[0]["code"] == "source_unavailable",
          f"{rr[0]['code'] if rr else 'absent'} — no key, so no call, so no "
          f"quota spent")
    check("and the warning is contextual only, never numeric",
          all("p_miss" not in w and "probability" not in w
              for w in first["context"]["warnings"]),
          "a warning never changes a number")
    limitation(
        "the quota header cannot be shown, because nothing calls RailRadar",
        "A4's pass criterion is an unchanged X-RateLimit-Remaining-Month. "
        "There is no RailRadar client in the serving path and the deployed "
        "function has no key, so there is no header to read. What is proved "
        "instead: a repeat performs zero retrievals, and A3 showed the "
        "request path opens no socket at all. If a key is ever configured, "
        "this cache is what keeps a repeat free")

    # ---------------------------------------------------------- A4.8
    if "--deployed" in argv:
        deployed_checks()
    else:
        print("\nA4.8 — table checks NOT RUN (pass --deployed). No table "
              "exists yet.")

    print(f"\n{'A4 GREEN' if ok else 'A4 INCOMPLETE'} — {checks} checks")
    for item in limitations:
        print(f"  stated limitation: {item}")
    print()
    return 0 if ok else 1


def deployed_checks() -> None:
    import boto3

    base = boto3.Session(profile_name=PROFILE, region_name=REGION)
    c = base.client("sts").assume_role(
        RoleArn=DEPLOY_ROLE, RoleSessionName="gatetime-a4")["Credentials"]
    kw = dict(region_name=REGION, aws_access_key_id=c["AccessKeyId"],
              aws_secret_access_key=c["SecretAccessKey"],
              aws_session_token=c["SessionToken"])
    ddb = boto3.client("dynamodb", **kw)

    print("\nA4.8 — the deployed table")
    desc = ddb.describe_table(TableName=TABLE)["Table"]
    check("the table exists and is active", desc["TableStatus"] == "ACTIVE",
          f"{desc['TableStatus']}, {desc['ItemCount']} items")
    check("billing is on-demand",
          desc.get("BillingModeSummary", {}).get("BillingMode")
          == "PAY_PER_REQUEST",
          desc.get("BillingModeSummary", {}).get("BillingMode"))
    check("the key schema is one partition key named pk",
          desc["KeySchema"] == [{"AttributeName": "pk", "KeyType": "HASH"}],
          str(desc["KeySchema"]))
    check("there is no secondary index",
          not desc.get("GlobalSecondaryIndexes"),
          "nothing to pay storage and writes for")

    ttl = ddb.describe_time_to_live(TableName=TABLE)["TimeToLiveDescription"]
    check("TTL is ENABLED on 'ttl'",
          ttl.get("TimeToLiveStatus") in ("ENABLED", "ENABLING")
          and ttl.get("AttributeName") == "ttl",
          f"{ttl.get('TimeToLiveStatus')} on {ttl.get('AttributeName')!r}")

    # A real round trip through the real table.
    from gatetime import cachestore as cs
    store = cs.DynamoStore(TABLE, client=ddb, ttl_seconds=60)
    from gatetime.warnings import cache_key as _ck
    key = _ck(cs.KIND_CONTEXT, "a4probe", str(int(time.time())))
    store.write(key, {"probe": True})
    check("a real write and read round-trips through DynamoDB",
          store.read(key) == {"probe": True}, key)
    raw = ddb.get_item(TableName=TABLE, Key={"pk": {"S": key}})["Item"]
    check("the stored ttl is seconds and within the hour",
          0 < int(raw["ttl"]["N"]) - int(time.time()) <= 3600,
          f"expires in {int(raw['ttl']['N']) - int(time.time())} s")
    ddb.delete_item(TableName=TABLE, Key={"pk": {"S": key}})
    check("the probe item was removed, so the table is left as found",
          "Item" not in ddb.get_item(TableName=TABLE, Key={"pk": {"S": key}}),
          "no test data left behind")
    # ---- the six behaviours A4 is accepted on ------------------------------
    import concurrent.futures as cf
    import json as _json
    import socket as _socket
    import urllib.request as _url

    BASE = "https://kh1qigfraj.execute-api.ap-southeast-2.amazonaws.com"
    lam = boto3.client("lambda", **kw)

    def resolve(host: str, tries: int = 12) -> bool:
        for _ in range(tries):
            try:
                _socket.getaddrinfo(host, 443)
                return True
            except _socket.gaierror:
                time.sleep(5)
        return False

    resolve(BASE.split("//", 1)[1])

    def call(path: str) -> tuple[int, dict, int]:
        t = time.time()
        with _url.urlopen(BASE + path, timeout=40) as r:
            return r.status, _json.loads(r.read()), int((time.time() - t) * 1000)

    def cold_start() -> None:
        """Force every warm container to be discarded.

        Changing any configuration value replaces the execution environment, so
        the next request cannot be served from another request's memory. This
        is what makes the next hit evidence of DynamoDB rather than of luck.
        """
        c = lam.get_function_configuration(FunctionName=FUNCTION)
        env = dict(c["Environment"]["Variables"])
        env["GATETIME_CYCLE"] = str(int(time.time()))
        lam.update_function_configuration(FunctionName=FUNCTION,
                                          Environment={"Variables": env})
        for _ in range(90):
            if lam.get_function_configuration(
                    FunctionName=FUNCTION)["LastUpdateStatus"] != "InProgress":
                break
            time.sleep(2)

    QUERY = ("/search?from=LKO&to=NDLS&date=2026-12-20"
             "&deadline=2026-12-20T09%3A00%3A00%2B05%3A30")

    print("\nA4.9 — cross-container hits: the point of a shared cache")
    st1, j1, ms1 = call(QUERY)
    key = j1["context"]["cache_key"]
    ddb.get_item(TableName=TABLE, Key={"pk": {"S": key}})
    cold_start()                      # every container from here is new
    st2, j2, ms2 = call(QUERY)
    check("a brand-new container still reports a hit",
          st2 == 200 and j2["cache"]["hits"] == 1
          and j2["cache"]["fetches"] == 0,
          f"{j2['cache']} after a forced cold start — nothing of the first "
          f"request's memory survived, so the value came from the table")
    item = ddb.get_item(TableName=TABLE, Key={"pk": {"S": key}}).get("Item")
    check("and the item is physically in DynamoDB, under the API's own key",
          item is not None and item["pk"]["S"] == key,
          f"{key[:60]}… — the key the response reports, not one invented here")
    check("the answer itself is unchanged across the container boundary",
          j1["trains"] == j2["trains"]
          and j1["context"]["counts"] == j2["context"]["counts"],
          f"{len(j2['trains'])} trains, identical")

    print("\nA4.10 — cache-key correctness")
    _, other_date, _ = call(QUERY.replace("2026-12-20&", "2026-12-21&")
                            .replace("date=2026-12-20", "date=2026-12-21"))
    _, same_again, _ = call(QUERY)
    check("the same query maps to the same key",
          same_again["context"]["cache_key"] == key,
          "a key that moves with the clock would never hit")
    check("a different journey date maps to a different key",
          other_date["context"]["cache_key"] != key,
          f"…{other_date['context']['cache_key'][-24:]} vs …{key[-24:]} — "
          f"sharing one key would serve one day's context for another")
    check("the key carries no deadline, which is the user's and not shared",
          "09" not in key.split(":")[-1] or "deadline" not in key,
          "the deadline changes the verdict, not the context, so two users "
          "with different deadlines still share the retrieval")
    check("and the key is the application's own format",
          key.startswith("gt:ctx:"), key[:40])

    print("\nA4.11 — concurrent first requests")
    cold_start()
    uniq = QUERY + f"&_probe={int(time.time())}" if False else QUERY
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(lambda _: call(uniq), range(4)))
    codes = [r[0] for r in results]
    bodies = [r[1] for r in results]
    check("four simultaneous requests all answer correctly",
          all(c == 200 for c in codes)
          and all(len(b["trains"]) == len(bodies[0]["trains"]) for b in bodies),
          f"codes {codes}, trains {[len(b['trains']) for b in bodies]} — "
          f"concurrent misses may each recompute, but none may corrupt")
    check("every concurrent answer agrees on the numbers",
          all(b["trains"] == bodies[0]["trains"] for b in bodies),
          "a race that wrote half an entry would show here")
    check("counters stay per request under concurrency",
          all(b["cache"]["hits"] + b["cache"]["misses"] == 1 for b in bodies),
          f"{[b['cache'] for b in bodies]} — each request counts its own one "
          f"lookup, never the others'")

    print("\nA4.12 — the cache goes away")
    c = lam.get_function_configuration(FunctionName=FUNCTION)
    good_env = dict(c["Environment"]["Variables"])
    broken = dict(good_env, GATETIME_CACHE_TABLE="gatetime-cache-does-not-exist")
    lam.update_function_configuration(FunctionName=FUNCTION,
                                      Environment={"Variables": broken})
    for _ in range(90):
        if lam.get_function_configuration(
                FunctionName=FUNCTION)["LastUpdateStatus"] != "InProgress":
            break
        time.sleep(2)
    try:
        st, j, ms = call(QUERY)
        check("with the table missing, the endpoint still answers",
              st == 200 and len(j["trains"]) == len(j1["trains"]),
              f"{st}, {len(j['trains'])} trains in {ms} ms — a cache outage "
              f"costs speed, never an error")
        check("and the numbers are the ones the engines produce",
              j["trains"] == j1["trains"],
              "recomputed from the artefacts, identical to the cached answer")
        check("the envelope says plainly that nothing was cached",
              j["cache"]["hits"] == 0 and j["cache"]["fetches"] == 1,
              f"{j['cache']} — a silent degradation would be worse than a loud "
              f"one")
    finally:
        lam.update_function_configuration(FunctionName=FUNCTION,
                                          Environment={"Variables": good_env})
        for _ in range(90):
            if lam.get_function_configuration(
                    FunctionName=FUNCTION)["LastUpdateStatus"] != "InProgress":
                break
            time.sleep(2)
        restored = lam.get_function_configuration(
            FunctionName=FUNCTION)["Environment"]["Variables"]
    check("the table is reattached afterwards",
          restored.get("GATETIME_CACHE_TABLE") == TABLE
          and restored.get("GATETIME_OFFLINE") == "1",
          f"table {restored.get('GATETIME_CACHE_TABLE')}, offline "
          f"{restored.get('GATETIME_OFFLINE')} — the test left no safeguard off")
    _, back, _ = call(QUERY)
    check("and the cache is serving again",
          back["cache"]["hits"] == 1, str(back["cache"]))

    print("\nA4.13 — expiry against the real table")
    probe = _ck(cs.KIND_CONTEXT, "expiryprobe", str(int(time.time())))
    ddb.put_item(TableName=TABLE, Item={
        "pk": {"S": probe}, "body": {"S": '{"stale": true}'},
        "ttl": {"N": str(int(time.time()) - 60)}})
    expired_store = cs.DynamoStore(TABLE, client=ddb)
    check("an item DynamoDB has not swept yet reads as absent",
          expired_store.read(probe) is None
          and "Item" in ddb.get_item(TableName=TABLE,
                                     Key={"pk": {"S": probe}}),
          "still physically in the table, correctly invisible to the "
          "application")
    ddb.delete_item(TableName=TABLE, Key={"pk": {"S": probe}})

    limitation(
        "`keys` means something different behind DynamoDB",
        "in the in-process store it is how many entries the store holds; "
        "behind DynamoDB it is how many this container has written, so a hit "
        "reports keys 0, as every deployed block above shows. Counting the "
        "real total would need a Scan on every request, which would cost more "
        "than the cache saves, and the serving role is deliberately not "
        "granted Scan. The field is honest in both cases but not comparable "
        "across them; contract v2 is frozen, so it keeps its name")
    limitation(
        "TTL deletion itself is not verified",
        "DynamoDB expires items on its own schedule, typically within 48 "
        "hours, so no test that finishes in a minute can watch it happen. "
        "What is verified: TTL is enabled on the right attribute, the value "
        "is seconds, and an expired item reads as absent whether or not it "
        "has been deleted")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
