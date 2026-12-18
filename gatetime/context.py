"""Shared route-level context with per-train relevance (API contract v2).

The point of v2 is NOT a smaller payload. It is that a search over twelve
trains used to fetch and repeat the same corridor and weather context twelve
times. This module fetches once per cache key and then decides, per train,
which of those shared warnings actually applies to that train.

The trap v2 must avoid: hoisting context to the root makes it tempting to show
every root warning on every result. A fog warning at Kanpur at 03:00 is not
relevant to an afternoon train on the same corridor. Relevance is therefore
recomputed per train from its own journey window, never inherited.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import pandas as pd

from . import warnings as W

# How close a train must pass a location for a time-bound warning to apply.
RELEVANCE_WINDOW_MIN = 90

# Warning codes that are inherently about ONE train and must never be shared.
TRAIN_SPECIFIC_CODES = {"cancelled", "diverted"}


@dataclass
class ContextCache:
    """Backend-side dedupe. One retrieval per cache key, not per train.

    Deliberately the same shape as a DynamoDB get/put so A4 can slot in
    without touching callers: `get(key)` / `put(key, value)`.
    """

    _store: dict[str, Any] = field(default_factory=dict)
    hits: int = 0
    misses: int = 0
    fetches: int = 0

    def get(self, key: str):
        if key in self._store:
            self.hits += 1
            return self._store[key]
        self.misses += 1
        return None

    def put(self, key: str, value: Any) -> None:
        self._store[key] = value

    def get_or_fetch(self, key: str, fetch: Callable[[], Any]) -> Any:
        """The only path callers should use. Counts real external fetches."""
        hit = self.get(key)
        if hit is not None:
            return hit
        self.fetches += 1
        value = fetch()
        self.put(key, value)
        return value

    @property
    def stats(self) -> dict:
        return {"hits": self.hits, "misses": self.misses,
                "fetches": self.fetches, "keys": len(self._store)}

    # --- the A4 store interface -------------------------------------------
    # `get`/`put` above stay exactly as they were, because scripts and tests
    # use them. These three plus `session()` let this class stand in wherever
    # a cachestore.CacheStore is expected, so the in-process cache and the
    # DynamoDB one are interchangeable rather than merely similar.

    def read(self, key: str):
        return self._store.get(key)

    def write(self, key: str, value: Any) -> None:
        self._store[key] = value

    def size(self) -> int:
        return len(self._store)

    def session(self):
        """A per-request counter view sharing this store. See cachestore."""
        from .cachestore import _Counters
        return _Counters(self)


def _passes_near(train_window: tuple[pd.Timestamp, pd.Timestamp],
                 warn_time: pd.Timestamp | None) -> bool:
    """Does this train's journey overlap the moment the warning describes?"""
    if warn_time is None:
        return True                      # not time-bound (e.g. a historical note)
    start, end = train_window
    pad = pd.Timedelta(minutes=RELEVANCE_WINDOW_MIN)
    return (start - pad) <= pd.Timestamp(warn_time) <= (end + pad)


def applies_to_train(warning: dict, *, stations: set[str],
                     window: tuple[pd.Timestamp, pd.Timestamp]) -> bool:
    """Rule 4: relevance is per train, never inherited from the root.

    A shared warning applies only if the train actually touches the warning's
    location AND its journey overlaps the warning's time.
    """
    if warning.get("code") in TRAIN_SPECIFIC_CODES:
        return False                     # never shared, by rule 2

    loc = warning.get("location")
    # Route-wide statements (corridor slowdowns, data status) have no station.
    if loc not in (None, "route", "") and loc not in stations:
        if loc not in {"Lucknow-Delhi corridor"}:
            return False

    raw = warning.get("observed_at")
    try:
        wt = pd.Timestamp(raw) if raw else None
    except (ValueError, TypeError):
        wt = None
    return _passes_near(window, wt)


def build_shared_context(
    *,
    now: pd.Timestamp,
    waypoints: list[str],
    window_start: pd.Timestamp,
    window_end: pd.Timestamp,
    cache: ContextCache | None = None,
    **sources: Any,
) -> dict:
    """Fetch route-level context ONCE and give every warning a stable id.

    Rule 5: the fetch is keyed, so repeating a search in the same hour costs
    zero external requests.
    """
    cache = cache if cache is not None else ContextCache()
    key = W.cache_key("ctx", ",".join(sorted(waypoints)),
                      str(window_start)[:13], str(window_end)[:13])

    def _fetch() -> dict:
        return W.build_context(now=now, waypoints=waypoints,
                               window_start=window_start,
                               window_end=window_end, **sources)

    ctx = cache.get_or_fetch(key, _fetch)
    shared, specific = [], []
    for i, w in enumerate(ctx["warnings"], start=1):
        if w.get("code") in TRAIN_SPECIFIC_CODES:
            specific.append(w)           # rule 2: stays with its own train
        else:
            shared.append({**w, "id": f"ctx_{i}"})

    return {
        "context": {"warnings": shared, "counts": ctx["counts"],
                    "sources_failed": ctx["sources_failed"],
                    "generated_at": ctx["generated_at"],
                    "freshness_policy_min": ctx["freshness_policy_min"],
                    "cache_key": key},
        "train_specific": specific,
        "cache_stats": cache.stats,
    }


def attach_refs(trains: list[dict], shared: list[dict],
                train_windows: dict[str, tuple[pd.Timestamp, pd.Timestamp]],
                train_stations: dict[str, set[str]],
                train_specific: list[dict] | None = None) -> list[dict]:
    """Give each train its own `context_refs`, and fill `applies_to`.

    Also attaches genuinely train-specific warnings (cancellations,
    diversions) inline on the train they belong to.
    """
    by_train: dict[str, list[dict]] = {}
    for w in train_specific or []:
        tn = str((w.get("detail") or {}).get("train_number") or "")
        if tn:
            by_train.setdefault(tn, []).append(w)

    applies: dict[str, list[str]] = {w["id"]: [] for w in shared}
    out = []
    for t in trains:
        tn = str(t["train_number"])
        win = train_windows.get(tn)
        sta = train_stations.get(tn, set())
        refs = []
        if win is not None:
            for w in shared:
                if applies_to_train(w, stations=sta, window=win):
                    refs.append(w["id"])
                    applies[w["id"]].append(tn)
        own = by_train.get(tn, [])
        out.append({**t, "context_refs": refs, "warnings": own,
                    "is_cancelled": any(
                        (w.get("detail") or {}).get("is_cancellation")
                        for w in own)})
    for w in shared:
        w["applies_to"] = applies[w["id"]]
    return out
