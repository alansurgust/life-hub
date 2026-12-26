"""Bounded in-memory dictionary and list helpers to stay under Render 512 MB RAM."""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional, TypeVar

K = TypeVar("K")
V = TypeVar("V")


def prune_bounded_dict(
    store: Dict[K, V],
    max_items: int,
    ttl_sec: Optional[float] = None,
    ts_getter: Optional[Callable[[V], Optional[float]]] = None,
    now: Optional[float] = None,
) -> int:
    """Drop expired entries (when ttl_sec & ts_getter given) and evict oldest keys past max_items."""
    removed = 0
    if not store:
        return 0

    if ttl_sec is not None and ttl_sec > 0 and ts_getter is not None:
        current = time.time() if now is None else now
        expired_keys: List[K] = []
        for k, v in list(store.items()):
            try:
                ts = ts_getter(v)
            except Exception:
                ts = None
            if ts is not None and (current - float(ts)) > ttl_sec:
                expired_keys.append(k)
        for k in expired_keys:
            if k in store:
                store.pop(k, None)
                removed += 1

    cap = max(0, int(max_items))
    while len(store) > cap:
        try:
            oldest_key = next(iter(store))
        except StopIteration:
            break
        store.pop(oldest_key, None)
        removed += 1

    return removed


def bounded_set(
    store: Dict[K, V],
    key: K,
    value: V,
    max_items: int = 256,
    ttl_sec: Optional[float] = None,
    ts_getter: Optional[Callable[[V], Optional[float]]] = None,
    now: Optional[float] = None,
) -> None:
    """Insert or refresh key at the newest position and enforce TTL/size limits."""
    if key in store:
        store.pop(key, None)
    store[key] = value
    prune_bounded_dict(store, max_items=max_items, ttl_sec=ttl_sec, ts_getter=ts_getter, now=now)


def bounded_append_list(
    store: Dict[K, List[V]],
    key: K,
    item: V,
    max_keys: int = 64,
    max_len: int = 24,
) -> List[V]:
    """Append item to a bounded per-key list and keep total keys capped."""
    if key in store:
        items = store.pop(key)
    else:
        items = []
    items.append(item)
    limit = max(1, int(max_len))
    if len(items) > limit:
        del items[:-limit]
    store[key] = items
    prune_bounded_dict(store, max_items=max_keys)
    return items
