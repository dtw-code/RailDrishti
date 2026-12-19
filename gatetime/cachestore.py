"""Checkpoint A4 — the shared cache, in DynamoDB or in this process.

`ContextCache` was already shaped like a DynamoDB get/put, so this adds a
second implementation behind the same three methods rather than a second way
of calling a cache.

Two decisions here are load-bearing:

1. **TTL is never trusted for correctness.** DynamoDB deletes expired items on
   its own schedule, typically within 48 hours, and until it does a `get_item`
   still returns them. So every read checks `ttl` itself and treats an expired
   item as absent. TTL is for storage, not for freshness.

2. **The counters are per request, not per process.** This is the A2 defect:
   `hits` was a process-lifetime counter, so two identical requests to the same
   warm container returned different envelopes and the byte-identical
   comparison had to exclude the cache block. The store stays shared -- that is
   the whole point of a warm container -- while each request counts its own
   hits. Field names and types are untouched, so API contract v2 is unchanged
   in shape; what changes is that `hits` now answers "in this request" instead
   of "since this container started".
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable

# Keys are prefixed by kind so one table can hold more than one thing, as the
# plan intends: ctx# for shared route context, rr# for RailRadar responses,
# trip# for saved journeys.
# These are the kinds `gatetime.warnings.cache_key` already emits, not a new
# naming scheme. It builds "gt:<kind>:<parts...>" and has done since before A4,
# with the comment that A4 could put DynamoDB in front "without touching
# logic" -- so the store reads that format rather than inventing one.
KIND_CONTEXT = "ctx"            # gt:ctx:<waypoints>:<window>
KIND_FOG = "fog"                # gt:fog:<station>:<hour>
KIND_BOARD = "board"            # gt:board:<hour>
KIND_RAILRADAR = "rr"
KIND_TRIP = "trip"

KEY_PREFIX = "gt"

DEFAULT_TTL_SECONDS = 3600

# TTL is chosen by the KIND of item, never by the store. A saved journey is a
# user's record, not a cached retrieval: expiring it after an hour because it
# happens to share a table with route context would be data loss dressed up as
# a cache policy. `None` means no `ttl` attribute is written at all, so
# DynamoDB's TTL sweeper never touches the item.
TTL_BY_KIND: dict[str, int | None] = {
    KIND_CONTEXT: DEFAULT_TTL_SECONDS,      # a route-hour's weather and notices
    KIND_FOG: DEFAULT_TTL_SECONDS,          # a station-hour's visibility
    KIND_BOARD: DEFAULT_TTL_SECONDS,        # a live board, stale within the hour
    KIND_RAILRADAR: DEFAULT_TTL_SECONDS,    # a quota-protecting response cache
    KIND_TRIP: None,                        # the user's own saved journey
}


def kind_of(key: str) -> str:
    """The kind inside a "gt:<kind>:..." key.

    A key that does not carry the project's prefix has no kind this table
    knows, and `ttl_for` then falls back to expiring it rather than keeping it
    forever: an unrecognised key is far likelier to be a new cache than a new
    user record.
    """
    parts = key.split(":", 2)
    if len(parts) >= 2 and parts[0] == KEY_PREFIX:
        return parts[1]
    return ""


def table_name() -> str | None:
    """The table to use, or None for the in-process cache (local-first)."""
    return os.environ.get("GATETIME_CACHE_TABLE") or None


def expiry(ttl_seconds: int = DEFAULT_TTL_SECONDS, now: float | None = None) -> int:
    """An absolute expiry in EPOCH SECONDS.

    DynamoDB's TTL reads this attribute as seconds. Writing milliseconds -- the
    unit almost everything else in a JavaScript-adjacent stack uses -- yields a
    timestamp about 50,000 years in the future, which DynamoDB accepts and
    never acts on. The item then lives forever and the table grows without
    bound, which is precisely the A4 failure mode.
    """
    return int((now if now is not None else time.time()) + ttl_seconds)


class _Counters:
    """Per-request counters over a shared store."""

    def __init__(self, store: "CacheStore") -> None:
        self._store = store
        self.hits = 0
        self.misses = 0
        self.fetches = 0

    def get(self, key: str):
        value = self._store.read(scoped(key))
        if value is None:
            self.misses += 1
        else:
            self.hits += 1
        return value

    def put(self, key: str, value: Any) -> None:
        self._store.write(scoped(key), value)

    def get_or_fetch(self, key: str, fetch: Callable[[], Any]) -> Any:
        hit = self.get(key)
        if hit is not None:
            return hit
        self.fetches += 1
        value = fetch()
        self.put(key, value)
        return value

    @property
    def stats(self) -> dict:
        # Contract v2 ships these as diagnostics. hits/misses/fetches are per
        # request. `keys` is store-dependent and the name is frozen: in memory
        # it is a true total; behind DynamoDB it is only what this container
        # wrote, so a pure hit reports 0. See PLAN.md, contract v2.
        return {"hits": self.hits, "misses": self.misses,
                "fetches": self.fetches, "keys": self._store.size()}


# U6: the artefact version a cached value was computed from.
#
# A refreshed dataset makes every cached DERIVED value wrong, and nothing in a
# TTL notices: a route context cached at 09:00 under yesterday's index is still
# "fresh" at 09:04 under today's. So the version is part of the key, and a
# refresh orphans the old entries instead of serving them. They expire on their
# own TTL; nothing has to delete them.
#
# KIND_TRIP is deliberately NOT scoped. A saved journey is the user's own
# record, not a derived value, and versioning it would make a refresh look like
# deletion -- which this module already refuses to do with TTLs, for the same
# reason.
VERSIONED_KINDS = {KIND_CONTEXT, KIND_FOG, KIND_BOARD, KIND_RAILRADAR}


def data_version() -> str:
    """The artefact version this process is serving, or "0" if unknown.

    Read lazily and tolerantly: the cache must not acquire a hard dependency on
    the artefact layer, and a version that cannot be read is simply an
    unversioned scope rather than an error.
    """
    try:
        from api import artefacts
        return artefacts.local_version() or "0"
    except Exception:                                      # noqa: BLE001
        return "0"


def scoped(key: str, version: str | None = None) -> str:
    """Insert the artefact version after the kind, for kinds that derive from data.

    "gt:ctx:LKO:9" -> "gt:ctx:d<version>:LKO:9"

    The version goes AFTER the kind so `kind_of` still reads the kind from
    position 1 and `ttl_for` keeps working unchanged -- the TTL table is keyed
    on kind and must not have to learn about versions.
    """
    kind = kind_of(key)
    if kind not in VERSIONED_KINDS:
        return key
    v = data_version() if version is None else version
    parts = key.split(":", 2)
    rest = f":{parts[2]}" if len(parts) > 2 else ""
    return f"{KEY_PREFIX}:{kind}:d{v}{rest}"


class CacheStore:
    """Base: a keyed store with its own idea of expiry."""

    ttl_seconds: int = DEFAULT_TTL_SECONDS

    def read(self, key: str) -> Any: ...
    def write(self, key: str, value: Any) -> None: ...
    def size(self) -> int: ...

    def ttl_for(self, key: str) -> int | None:
        """Seconds this key should live for, or None for no expiry at all.

        A kind the table does not know about falls back to the store's own TTL
        rather than to "forever": an unrecognised key is far more likely to be
        a new cache than a new kind of user record, and the safe default for a
        cache is to expire.
        """
        kind = kind_of(key)
        if kind in TTL_BY_KIND:
            return TTL_BY_KIND[kind]
        return self.ttl_seconds

    def session(self) -> _Counters:
        """A per-request view. Callers use this, never the store directly."""
        return _Counters(self)


@dataclass
class MemoryStore(CacheStore):
    """The local-first path, and what a warm Lambda container falls back to."""

    ttl_seconds: int = DEFAULT_TTL_SECONDS
    _store: dict[str, tuple[int, Any]] = field(default_factory=dict)

    def read(self, key: str) -> Any:
        row = self._store.get(key)
        if row is None:
            return None
        ttl, value = row
        if ttl is not None and ttl <= time.time():
            # Same rule as DynamoDB's: expired is absent, whatever is still
            # physically present.
            del self._store[key]
            return None
        return value

    def write(self, key: str, value: Any) -> None:
        seconds = self.ttl_for(key)
        self._store[key] = (expiry(seconds) if seconds is not None else None,
                            value)

    def size(self) -> int:
        return len(self._store)


class DynamoStore(CacheStore):
    """The deployed path. One table, one partition key, TTL on `ttl`."""

    def __init__(self, table: str, *, region: str | None = None,
                 ttl_seconds: int = DEFAULT_TTL_SECONDS, client: Any = None):
        self.table = table
        self.ttl_seconds = ttl_seconds      # fallback for unrecognised kinds
        self._client = client
        self._region = region or os.environ.get("GATETIME_REGION",
                                               "ap-southeast-2")
        self._written = 0

    @property
    def client(self):
        if self._client is None:
            import boto3
            self._client = boto3.client("dynamodb", region_name=self._region)
        return self._client

    def read(self, key: str) -> Any:
        try:
            got = self.client.get_item(
                TableName=self.table, Key={"pk": {"S": key}},
                # Strong consistency is not worth paying for here: a cache miss
                # costs one rebuild, and an eventually-consistent read is half
                # the price.
                ConsistentRead=False)
        except Exception:                                  # noqa: BLE001
            # A cache that cannot be reached is a cache miss, never an error:
            # the prediction does not depend on it.
            return None
        item = got.get("Item")
        if not item:
            return None
        # A MISSING ttl means "never expires", not "expired in 1970". Reading
        # it as 0 would make every saved journey invisible the moment it was
        # written -- the item would be there and the application would deny it
        # exists.
        raw_ttl = item.get("ttl", {}).get("N")
        if raw_ttl is not None and int(raw_ttl) <= time.time():
            return None                     # expired, deletion pending
        try:
            return json.loads(item["body"]["S"])
        except Exception:                                  # noqa: BLE001
            return None

    def write(self, key: str, value: Any) -> None:
        try:
            body = json.dumps(value, default=_jsonable, sort_keys=True)
        except Exception:                                  # noqa: BLE001
            return
        item: dict[str, Any] = {"pk": {"S": key}, "body": {"S": body}}
        seconds = self.ttl_for(key)
        if seconds is not None:
            item["ttl"] = {"N": str(expiry(seconds))}
        try:
            self.client.put_item(TableName=self.table, Item=item)
            self._written += 1
        except Exception:                                  # noqa: BLE001
            return                          # an unwritable cache is still a cache

    def size(self) -> int:
        # Deliberately NOT a Scan. `keys` in the envelope means "entries this
        # store knows about", and scanning a table on every request to fill in
        # a diagnostic number would cost more than the cache saves.
        return self._written


def _jsonable(obj: Any) -> Any:
    """Last resort for values json cannot encode.

    Anything reaching here is a bug worth seeing, not something to paper over
    with str(): a pandas Timestamp quietly stringified would make a cached
    answer differ from a fresh one, which is the opposite of what a cache is
    for.
    """
    raise TypeError(
        f"{type(obj).__name__} is not JSON-serialisable, so caching it would "
        f"change the answer on a cache hit. Convert it before caching.")


def build(ttl_seconds: int = DEFAULT_TTL_SECONDS, client: Any = None) -> CacheStore:
    """The store this process should use. Env decides; local is the default."""
    name = table_name()
    if name:
        return DynamoStore(name, ttl_seconds=ttl_seconds, client=client)
    return MemoryStore(ttl_seconds=ttl_seconds)
