"""Bounded, single-flight, generation-aware screen cache with pre-serialized bytes and ETags.

Daily pages only change when new data is committed (bumping `meta.generation`) or when a
session-date-sensitive screen rolls over to a new New York trading day or close boundary.
Pre-serializing Pydantic payloads once per generation avoids repeated JSON serialization
and allows instant ETag / 304 responses.

Locking discipline (AB-BA deadlock-free by construction):
- Fast path (cache hit): acquires only `_LOCK`.
- Slow path (cache miss): acquires `_BUILD_LOCK` (re-entrant `RLock`) first, then re-checks
  `_CACHE` under `_LOCK`. This guarantees single-flight deduplication across threads,
  serializes cold builds 1-at-a-time on small-core VMs, and allows nested same-thread
  `remember()` calls (e.g. `momentum` -> `sectors.read_screen`) without any cross-lock cycle.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import Request, Response
from pydantic import BaseModel

from app.data import store
from app.domain.bars import DAILY_BAR_FINAL, MARKET_CLOSE, NEW_YORK

MAX_ENTRIES = 64
MAX_BYTES = 64 * 1024 * 1024

Stamp = tuple[int, int, int, int]


@dataclass(frozen=True)
class CacheEntry:
    stamp: Stamp
    value: Any
    json_bytes: bytes
    etag: str
    size_bytes: int


_LOCK = threading.Lock()
_BUILD_LOCK = threading.RLock()
_CACHE: OrderedDict[tuple[str, str], CacheEntry] = OrderedDict()
_total_bytes = 0


def ny_session_day(now: datetime) -> str:
    """New York session bucket distinguishing open, post-16:00 close, and post-17:00 final."""
    local = now.astimezone(NEW_YORK)
    cur = local.time()
    if cur >= DAILY_BAR_FINAL:
        phase = "final"
    elif cur >= MARKET_CLOSE:
        phase = "closed"
    else:
        phase = "open"
    return f"{local.date().isoformat()}:{phase}"


def _db_file(conn: sqlite3.Connection) -> str:
    row = conn.execute("PRAGMA database_list").fetchone()
    if row is None or not row[2]:
        return ""
    else:
        return str(Path(row[2]).resolve())


def _stamp(conn: sqlite3.Connection, path: str) -> Stamp:
    """Explicit generation counter plus inode/mtime/WAL size belt-and-suspenders."""
    gen = store.read_generation(conn)
    file = Path(path)
    try:
        st = file.stat()
        ino = st.st_ino
        mtime_ns = st.st_mtime_ns
    except OSError:
        ino = 0
        mtime_ns = 0
    wal = Path(path + "-wal")
    try:
        wal_size = wal.stat().st_size if wal.is_file() else 0
    except OSError:
        wal_size = 0
    return gen, ino, mtime_ns, wal_size


def _serialize(value: Any) -> bytes:
    if isinstance(value, BaseModel):
        return value.model_dump_json().encode("utf-8")
    else:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _etag(payload: bytes) -> str:
    return f'"{hashlib.sha256(payload).hexdigest()[:16]}"'


def _evict_locked(max_entries: int, max_bytes: int) -> None:
    global _total_bytes
    while _CACHE and (len(_CACHE) > max_entries or _total_bytes > max_bytes):
        _, evicted = _CACHE.popitem(last=False)
        _total_bytes -= evicted.size_bytes


def _put_locked(
    cache_key: tuple[str, str],
    entry: CacheEntry,
    *,
    max_entries: int | None = None,
    max_bytes: int | None = None,
) -> None:
    global _total_bytes
    entry_cap = MAX_ENTRIES if max_entries is None else max_entries
    byte_cap = MAX_BYTES if max_bytes is None else max_bytes
    previous = _CACHE.pop(cache_key, None)
    if previous is not None:
        _total_bytes -= previous.size_bytes
    else:
        pass
    if entry.size_bytes > byte_cap or entry_cap <= 0:
        return
    else:
        pass
    _CACHE[cache_key] = entry
    _total_bytes += entry.size_bytes
    _evict_locked(entry_cap, byte_cap)


def remember_entry(
    conn: sqlite3.Connection,
    key: str,
    build: Callable[[], Any],
    *,
    session_day: str | None = None,
    cacheable: bool = True,
) -> CacheEntry:
    """Return a cached (or single-flight built) CacheEntry with pre-serialized bytes and ETag."""
    path = _db_file(conn)
    if not path or not cacheable:
        value = build()
        raw = _serialize(value)
        return CacheEntry((0, 0, 0, 0), value, raw, _etag(raw), len(raw))
    else:
        pass

    full_key = f"{key}|day={session_day}" if session_day is not None else key
    cache_key = (path, full_key)
    stamp = _stamp(conn, path)

    with _LOCK:
        found = _CACHE.get(cache_key)
        if found is not None and found.stamp == stamp:
            _CACHE.move_to_end(cache_key)
            return found
        else:
            pass

    with _BUILD_LOCK:
        stamp = _stamp(conn, path)
        with _LOCK:
            found = _CACHE.get(cache_key)
            if found is not None and found.stamp == stamp:
                _CACHE.move_to_end(cache_key)
                return found
            else:
                pass
        value = build()
        raw = _serialize(value)
        entry = CacheEntry(stamp, value, raw, _etag(raw), len(raw))
        with _LOCK:
            _put_locked(cache_key, entry)
        return entry


def remember[T](
    conn: sqlite3.Connection,
    key: str,
    build: Callable[[], T],
    *,
    session_day: str | None = None,
    cacheable: bool = True,
) -> T:
    """Return the last computed model value for this database generation."""
    return remember_entry(conn, key, build, session_day=session_day, cacheable=cacheable).value


def _etag_matches(header_value: str | None, etag: str) -> bool:
    if not header_value:
        return False
    else:
        pass
    for token in header_value.split(","):
        cleaned = token.strip()
        if cleaned == "*":
            return True
        else:
            pass
        if cleaned.startswith("W/"):
            cleaned = cleaned[2:].strip()
        else:
            pass
        if cleaned == etag:
            return True
        else:
            pass
    return False


def cached_response(
    request: Request | None,
    conn: sqlite3.Connection,
    key: str,
    build: Callable[[], Any],
    *,
    session_day: str | None = None,
    cacheable: bool = True,
) -> Response:
    """Serve pre-serialized JSON bytes with ETag / 304 Not Modified support."""
    entry = remember_entry(conn, key, build, session_day=session_day, cacheable=cacheable)
    headers = {"ETag": entry.etag, "Cache-Control": "no-cache"}
    inm = request.headers.get("if-none-match") if request is not None else None
    if _etag_matches(inm, entry.etag):
        return Response(status_code=304, headers=headers)
    else:
        return Response(content=entry.json_bytes, media_type="application/json", headers=headers)


def invalidate(conn: sqlite3.Connection, key: str | None = None) -> None:
    """Drop cached entries for this database (matching prefix `key`, or all when `key` is None)."""
    global _total_bytes
    path = _db_file(conn)
    if not path:
        return
    else:
        pass
    with _LOCK:
        to_delete = [
            ck
            for ck in _CACHE
            if ck[0] == path
            and (
                key is None
                or ck[1] == key
                or ck[1].startswith(f"{key}|")
                or ck[1].startswith(f"{key}:")
            )
        ]
        for ck in to_delete:
            removed = _CACHE.pop(ck)
            _total_bytes -= removed.size_bytes


def clear() -> None:
    """Evict every cached entry across all databases (primarily for tests)."""
    global _total_bytes
    with _LOCK:
        _CACHE.clear()
        _total_bytes = 0


def stats() -> tuple[int, int]:
    """Return `(entry_count, total_serialized_bytes)` currently held in the LRU."""
    with _LOCK:
        return len(_CACHE), _total_bytes
