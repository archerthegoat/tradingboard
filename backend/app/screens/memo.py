"""Bounded, single-flight, generation-aware screen cache with pre-gzipped bytes, ETags,
pinned core screen namespaces, and SQLite `screen_snapshots` read-through/write-through.

Daily pages only change when new data is committed (bumping `meta.generation`) or when a
session-date-sensitive screen rolls over to a new New York trading day or close boundary.
Pre-serializing and pre-gzipping payloads once per generation avoids repeated JSON serialization
and gzip compression, supports instant ETag / 304 and pre-compressed 200 responses, and survives
process restarts via `screen_snapshots`.

Stamp discipline:
- Keyed purely on `(meta.generation, db_inode, PRAGMA schema_version)` (NO `wal_size` or
  `mtime_ns`, and NO connection-local `PRAGMA data_version` which differs across pooled read
  connections and increments on WAL TRUNCATE checkpoints or `screen_snapshots` writes).
- Consequently, SQLite WAL checkpoints (`PASSIVE` / `TRUNCATE`) and snapshot writes never nuke
  the in-process RAM cache, while every app mutation (`meta.generation`), file replacement
  (`db_inode`), and DDL change (`PRAGMA schema_version`) invalidates immediately.

Locking discipline (AB-BA deadlock-free by construction):
- Fast path (cache hit): acquires only `_LOCK`.
- Slow path (cache miss): briefly acquires leaf lock `_LOCKS_GUARD` to fetch/ref-count a
  per-cache-key re-entrant `RLock` in `_KEY_LOCKS`, releases `_LOCKS_GUARD`, then acquires that
  key's `RLock` before re-checking `_CACHE` under `_LOCK` and calling `build()`.
- Distinct cache keys build concurrently (a slow miss on key A never stalls key B), while
  concurrent misses on the same key coalesce (single-flight: `build()` runs once), nested
  same-thread `remember()` calls (e.g. `momentum` -> `sectors`) stay deadlock-free, and
  unused per-key locks are released safely when their waiter count drops to zero.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
import threading
import zlib
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import Request, Response
from pydantic import BaseModel

from app.data import store
from app.domain.bars import DAILY_BAR_FINAL, MARKET_CLOSE, NEW_YORK

MAX_ENTRIES = 512
MAX_BYTES = 256 * 1024 * 1024
SCREEN_CACHE_CONTROL = "private, no-cache"

Stamp = tuple[int, int, int]

_NO_VALUE = object()

_DRILLDOWN_PREFIXES: tuple[str, ...] = (
    "macro-charts:vol:",
    "sector:",
    "screen_radar:wl:",
    "valuation:history:",
    "valuation:peer-mult:",
    "valuation:quick-fact:",
    "dossier:view:",
    "dossier:versions:",
    "dossier:version:",
    "strategy:",
    "strategies:get:",
    "strategies:tearsheet:",
    "strategies:compare:",
    "strategies:combine:",
    "events:get:",
    "simulations:",
)

_WATCHLIST_SCOPED: tuple[str, ...] = (
    "valuation",
    "watchlist",
    "search_index",
    "status",
    "quick-fact",
    "screen_radar:wl",
    "dossier",
    "instruments_snapshot",
)

_PINNED_CORE_EXACT: frozenset[str] = frozenset(
    {
        "market",
        "breadth",
        "volatility",
        "sectors",
        "momentum",
        "screen_radar",
        "search_index",
        "events-radar",
        "status:freshness",
        "valuation:s=:o=:a=",
        "valuation:facts:s=:o=:a=",
    }
)

_PINNED_CORE_PREFIXES: tuple[str, ...] = (
    "market:",
    "macro-charts:r=",
    "macro-charts:ca36:",
    "sectors:",
    "momentum:",
    "screen_radar:",
    "search_index:",
    "events:list",
    "events:trials",
    "event-timeline:",
    "strategies:list",
    "strategies:trials",
    "dossier:list",
    "news:briefs",
    "math:cross_asset",
    "rotation-pullbacks:v1:",
    "risk_signals:",
)


@dataclass(frozen=True)
class CacheEntry:
    stamp: Stamp
    value: Any
    json_bytes: bytes
    etag: str
    size_bytes: int
    gzip_bytes: bytes = b""
    pinned: bool = False
    has_value: bool = True
    object_only: bool = False


_LOCK = threading.Lock()
_LOCKS_GUARD = threading.Lock()
_KEY_LOCKS: dict[tuple[str, str], threading.RLock] = {}
_KEY_LOCK_REFS: dict[tuple[str, str], int] = {}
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


def is_watchlist_scoped(key: str) -> bool:
    """Return True when `key` belongs to a watchlist-scoped namespace (boundary-matched)."""
    base = key.split("|", 1)[0]
    for prefix in _WATCHLIST_SCOPED:
        if base == prefix or base.startswith(f"{prefix}:") or base.startswith(f"{prefix}|"):
            return True
        else:
            pass
    return False


def _compose_full_key(
    conn: sqlite3.Connection,
    key: str,
    session_day: str | None,
) -> tuple[str, bool]:
    full_key = f"{key}|day={session_day}" if session_day is not None else key
    wl_scoped = is_watchlist_scoped(key)
    if wl_scoped:
        full_key = f"{full_key}|wl={store.read_watchlist_generation(conn)}"
    else:
        pass
    return full_key, wl_scoped


def is_pinned_key(key: str) -> bool:
    """Return True when `key` belongs to a core screen namespace protected from drilldowns."""
    base = key.split("|", 1)[0]
    for dp in _DRILLDOWN_PREFIXES:
        if base.startswith(dp):
            return False
        else:
            pass
    if base in _PINNED_CORE_EXACT:
        return True
    else:
        pass
    for pp in _PINNED_CORE_PREFIXES:
        if base.startswith(pp):
            return True
        else:
            pass
    return False


def _db_file(conn: sqlite3.Connection) -> str:
    row = conn.execute("PRAGMA database_list").fetchone()
    if row is None or not row[2]:
        return ""
    else:
        return str(Path(row[2]).resolve())


def _stamp(conn: sqlite3.Connection, path: str) -> Stamp:
    """DB-global `(meta.generation, db_inode, PRAGMA schema_version)` stamp (WAL safe)."""
    gen = store.read_generation(conn)
    file = Path(path)
    try:
        ino = file.stat().st_ino
    except OSError:
        ino = 0
    try:
        sv_row = conn.execute("PRAGMA schema_version").fetchone()
        schema_ver = int(sv_row[0]) if sv_row is not None else 0
    except sqlite3.Error:
        schema_ver = 0
    return gen, ino, schema_ver


def _serialize(value: Any) -> bytes:
    if isinstance(value, BaseModel):
        return value.model_dump_json().encode("utf-8")
    else:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _gzip_compress(payload: bytes) -> bytes:
    return gzip.compress(payload, compresslevel=6)


def _etag(payload: bytes) -> str:
    return f'"{hashlib.sha256(payload).hexdigest()[:16]}"'


def _evict_locked(max_entries: int, max_bytes: int, *, allow_evict_pinned: bool) -> None:
    global _total_bytes
    while _CACHE and (len(_CACHE) > max_entries or _total_bytes > max_bytes):
        victim: tuple[str, str] | None = None
        for ck, ent in _CACHE.items():
            if not ent.pinned:
                victim = ck
                break
            else:
                pass
        if victim is None:
            if allow_evict_pinned:
                victim = next(iter(_CACHE))
            else:
                break
        else:
            pass
        evicted = _CACHE.pop(victim)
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
    if not entry.pinned:
        pinned_count = sum(1 for ent in _CACHE.values() if ent.pinned)
        pinned_bytes = sum(ent.size_bytes for ent in _CACHE.values() if ent.pinned)
        if pinned_count >= entry_cap or (pinned_bytes + entry.size_bytes) > byte_cap:
            return
        else:
            pass
    else:
        pass
    _CACHE[cache_key] = entry
    _total_bytes += entry.size_bytes
    _evict_locked(entry_cap, byte_cap, allow_evict_pinned=entry.pinned)


def load_persisted_snapshot(
    conn: sqlite3.Connection,
    key: str,
    *,
    session_day: str | None = None,
    path: str | None = None,
) -> CacheEntry | None:
    """Read-only lookup of a persisted pre-gzipped snapshot from SQLite `screen_snapshots`."""
    eff_path = _db_file(conn) if path is None else path
    if not eff_path:
        return None
    else:
        pass
    stamp = _stamp(conn, eff_path)
    eff_day = session_day or ""
    row = store.get_screen_snapshot(conn, key, generation=stamp[0], session_day=eff_day)
    if row is None:
        return None
    else:
        pass
    gz_bytes = bytes(row["gzip_blob"])
    try:
        raw_bytes = gzip.decompress(gz_bytes)
    except (OSError, zlib.error, EOFError):
        return None
    return CacheEntry(
        stamp=stamp,
        value=_NO_VALUE,
        json_bytes=raw_bytes,
        etag=str(row["etag"]),
        size_bytes=len(raw_bytes) + len(gz_bytes),
        gzip_bytes=gz_bytes,
        pinned=is_pinned_key(key),
        has_value=False,
    )


def preload_persisted_snapshots(conn: sqlite3.Connection) -> int:
    """Bulk-load matching-generation SQLite `screen_snapshots` into in-process `memo` RAM cache."""
    path = _db_file(conn)
    if not path:
        return 0
    else:
        pass
    stamp = _stamp(conn, path)
    if stamp[0] <= 0:
        return 0
    else:
        pass
    rows = store.list_screen_snapshots(conn, generation=stamp[0])
    if not rows:
        return 0
    else:
        pass
    loaded = 0
    for row in rows:
        key = str(row["key"])
        sess_day = str(row["session_day"] or "")
        full_key = f"{key}|day={sess_day}" if sess_day else key
        gz_bytes = bytes(row["gzip_blob"])
        try:
            raw_bytes = gzip.decompress(gz_bytes)
        except (OSError, zlib.error, EOFError):
            continue
        entry = CacheEntry(
            stamp=stamp,
            value=_NO_VALUE,
            json_bytes=raw_bytes,
            etag=str(row["etag"]),
            size_bytes=len(raw_bytes) + len(gz_bytes),
            gzip_bytes=gz_bytes,
            pinned=is_pinned_key(full_key),
            has_value=False,
        )
        with _LOCK:
            _put_locked((path, full_key), entry)
        loaded += 1
    return loaded


def save_persisted_snapshot(
    conn: sqlite3.Connection,
    key: str,
    entry: CacheEntry,
    *,
    session_day: str | None = None,
    content_type: str = "application/json",
    updated_at: str | None = None,
    commit: bool = True,
) -> bool:
    """Persist a pre-gzipped `CacheEntry` into SQLite `screen_snapshots` (no-op on query_only)."""
    try:
        qo = conn.execute("PRAGMA query_only").fetchone()
        if qo is not None and int(qo[0]) == 1:
            return False
        else:
            pass
    except sqlite3.Error:
        return False
    gen = entry.stamp[0] if entry.stamp[0] > 0 else store.read_generation(conn)
    gz_blob = entry.gzip_bytes if entry.gzip_bytes else _gzip_compress(entry.json_bytes)
    ts = updated_at or datetime.now(UTC).isoformat(timespec="seconds")
    try:
        store.upsert_screen_snapshot(
            conn,
            key=key,
            generation=gen,
            session_day=session_day or "",
            etag=entry.etag,
            content_type=content_type,
            gzip_blob=gz_blob,
            updated_at=ts,
        )
        if commit:
            conn.commit()
        else:
            pass
    except sqlite3.Error:
        return False
    return True


def remember_entry(
    conn: sqlite3.Connection,
    key: str,
    build: Callable[[], Any],
    *,
    session_day: str | None = None,
    cacheable: bool = True,
    require_value: bool = True,
    persist: bool = False,
    etag_fn: Callable[[Any], str] | None = None,
) -> CacheEntry:
    """Return a cached (or single-flight built) CacheEntry with pre-gzipped bytes and ETag."""
    path = _db_file(conn)
    if not path or not cacheable:
        value = build()
        raw = _serialize(value)
        gz = _gzip_compress(raw)
        entry_etag = etag_fn(value) if etag_fn is not None else _etag(raw)
        return CacheEntry(
            (0, 0, 0),
            value,
            raw,
            entry_etag,
            len(raw) + len(gz),
            gzip_bytes=gz,
            pinned=False,
            has_value=True,
        )
    else:
        pass

    full_key, wl_scoped = _compose_full_key(conn, key, session_day)
    eff_persist = persist and (not wl_scoped)
    cache_key = (path, full_key)
    stamp = _stamp(conn, path)

    with _LOCK:
        found = _CACHE.get(cache_key)
        if (
            found is not None
            and found.stamp == stamp
            and (require_value or not found.object_only)
            and (not require_value or found.has_value)
        ):
            _CACHE.move_to_end(cache_key)
            return found
        else:
            pass

    with _LOCKS_GUARD:
        key_lock = _KEY_LOCKS.get(cache_key)
        if key_lock is None:
            key_lock = threading.RLock()
            _KEY_LOCKS[cache_key] = key_lock
        else:
            pass
        _KEY_LOCK_REFS[cache_key] = _KEY_LOCK_REFS.get(cache_key, 0) + 1

    try:
        with key_lock:
            stamp = _stamp(conn, path)
            with _LOCK:
                found = _CACHE.get(cache_key)
                if (
                    found is not None
                    and found.stamp == stamp
                    and (require_value or not found.object_only)
                    and (not require_value or found.has_value)
                ):
                    _CACHE.move_to_end(cache_key)
                    return found
                else:
                    pass
            if not require_value and not wl_scoped:
                snap = load_persisted_snapshot(conn, key, session_day=session_day, path=path)
                if snap is not None and snap.stamp == stamp:
                    with _LOCK:
                        _put_locked(cache_key, snap)
                    return snap
                else:
                    pass
            else:
                pass
            value = build()
            raw = _serialize(value)
            gz = _gzip_compress(raw)
            entry_etag = etag_fn(value) if etag_fn is not None else _etag(raw)
            entry = CacheEntry(
                stamp=stamp,
                value=value,
                json_bytes=raw,
                etag=entry_etag,
                size_bytes=len(raw) + len(gz),
                gzip_bytes=gz,
                pinned=is_pinned_key(full_key),
                has_value=True,
            )
            with _LOCK:
                _put_locked(cache_key, entry)
            if eff_persist:
                save_persisted_snapshot(conn, key, entry, session_day=session_day)
            else:
                pass
            return entry
    finally:
        with _LOCKS_GUARD:
            remaining = _KEY_LOCK_REFS.get(cache_key, 1) - 1
            if remaining <= 0:
                _KEY_LOCK_REFS.pop(cache_key, None)
                if _KEY_LOCKS.get(cache_key) is key_lock:
                    _KEY_LOCKS.pop(cache_key, None)
                else:
                    pass
            else:
                _KEY_LOCK_REFS[cache_key] = remaining


def peek(
    conn: sqlite3.Connection,
    key: str,
    *,
    session_day: str | None = None,
) -> tuple[bool, Any]:
    """Non-building cache lookup for batch callers that want to fetch only cache misses."""
    path = _db_file(conn)
    if not path:
        return False, None
    else:
        pass
    full_key, _ = _compose_full_key(conn, key, session_day)
    cache_key = (path, full_key)
    stamp = _stamp(conn, path)
    with _LOCK:
        found = _CACHE.get(cache_key)
        if found is not None and found.stamp == stamp and found.has_value:
            _CACHE.move_to_end(cache_key)
            return True, found.value
        else:
            return False, None


def remember_obj[T](
    conn: sqlite3.Connection,
    key: str,
    build: Callable[[], T],
    *,
    session_day: str | None = None,
    cacheable: bool = True,
) -> T:
    """Cache an internal Python object in RAM without JSON/gzip serialization or DB persistence."""
    path = _db_file(conn)
    if not path or not cacheable:
        return build()
    else:
        pass

    full_key, _ = _compose_full_key(conn, key, session_day)
    cache_key = (path, full_key)
    stamp = _stamp(conn, path)

    with _LOCK:
        found = _CACHE.get(cache_key)
        if found is not None and found.stamp == stamp and found.has_value:
            _CACHE.move_to_end(cache_key)
            return found.value
        else:
            pass

    with _LOCKS_GUARD:
        key_lock = _KEY_LOCKS.get(cache_key)
        if key_lock is None:
            key_lock = threading.RLock()
            _KEY_LOCKS[cache_key] = key_lock
        else:
            pass
        _KEY_LOCK_REFS[cache_key] = _KEY_LOCK_REFS.get(cache_key, 0) + 1

    try:
        with key_lock:
            stamp = _stamp(conn, path)
            with _LOCK:
                found = _CACHE.get(cache_key)
                if found is not None and found.stamp == stamp and found.has_value:
                    _CACHE.move_to_end(cache_key)
                    return found.value
                else:
                    pass
            value = build()
            entry = CacheEntry(
                stamp=stamp,
                value=value,
                json_bytes=b"",
                etag="",
                size_bytes=256,
                gzip_bytes=b"",
                pinned=False,
                has_value=True,
                object_only=True,
            )
            with _LOCK:
                _put_locked(cache_key, entry)
            return value
    finally:
        with _LOCKS_GUARD:
            remaining = _KEY_LOCK_REFS.get(cache_key, 1) - 1
            if remaining <= 0:
                _KEY_LOCK_REFS.pop(cache_key, None)
                if _KEY_LOCKS.get(cache_key) is key_lock:
                    _KEY_LOCKS.pop(cache_key, None)
                else:
                    pass
            else:
                _KEY_LOCK_REFS[cache_key] = remaining


def remember[T](
    conn: sqlite3.Connection,
    key: str,
    build: Callable[[], T],
    *,
    session_day: str | None = None,
    cacheable: bool = True,
) -> T:
    """Return the last computed model value for this database generation."""
    return remember_entry(
        conn, key, build, session_day=session_day, cacheable=cacheable, require_value=True
    ).value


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


def _accepts_gzip(request: Request | None) -> bool:
    """Return True when the client advertises `gzip` with positive quality in Accept-Encoding."""
    if request is None:
        return False
    else:
        pass
    raw = request.headers.get("accept-encoding")
    if not raw:
        return False
    else:
        pass
    gzip_q: float | None = None
    star_q: float | None = None
    for part in raw.split(","):
        pieces = [p.strip().lower() for p in part.split(";") if p.strip()]
        if not pieces:
            continue
        else:
            pass
        encoding = pieces[0]
        q_val = 1.0
        for param in pieces[1:]:
            if param.startswith("q="):
                try:
                    q_val = float(param[2:])
                except ValueError:
                    q_val = 0.0
            else:
                pass
        if encoding == "gzip":
            gzip_q = q_val
        elif encoding == "*":
            star_q = q_val
        else:
            pass
    if gzip_q is not None:
        return gzip_q > 0.0
    elif star_q is not None:
        return star_q > 0.0
    else:
        return False


def cached_response(
    request: Request | None,
    conn: sqlite3.Connection,
    key: str,
    build: Callable[[], Any],
    *,
    session_day: str | None = None,
    cacheable: bool = True,
    persist: bool = False,
    etag_fn: Callable[[Any], str] | None = None,
    cache_control: str | None = None,
) -> Response:
    """Serve pre-serialized / pre-gzipped JSON bytes with ETag, 304, and revalidating
    Cache-Control (ETag 304 without stale-while-revalidate ghosting)."""
    entry = remember_entry(
        conn,
        key,
        build,
        session_day=session_day,
        cacheable=cacheable,
        require_value=False,
        persist=persist,
        etag_fn=etag_fn,
    )
    if cache_control is not None:
        cc_value = cache_control
    elif cacheable and entry.stamp[0] > 0:
        cc_value = SCREEN_CACHE_CONTROL
    else:
        cc_value = "no-cache"
    headers = {
        "ETag": entry.etag,
        "Cache-Control": cc_value,
        "Vary": "Accept-Encoding",
        "X-TB-Cache-Key": key,
        "X-TB-Session-Day": session_day or "",
        "X-TB-Generation": str(entry.stamp[0]),
    }
    inm = request.headers.get("if-none-match") if request is not None else None
    if _etag_matches(inm, entry.etag):
        return Response(status_code=304, headers=headers)
    elif _accepts_gzip(request) and entry.gzip_bytes:
        headers["Content-Encoding"] = "gzip"
        return Response(content=entry.gzip_bytes, media_type="application/json", headers=headers)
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
    with _LOCKS_GUARD:
        idle_keys = [ck for ck in to_delete if _KEY_LOCK_REFS.get(ck, 0) <= 0]
        for ck in idle_keys:
            _KEY_LOCKS.pop(ck, None)
            _KEY_LOCK_REFS.pop(ck, None)


def clear() -> None:
    """Evict every cached entry across all databases (primarily for tests)."""
    global _total_bytes
    with _LOCK:
        _CACHE.clear()
        _total_bytes = 0
    with _LOCKS_GUARD:
        idle_keys = [ck for ck in _KEY_LOCKS if _KEY_LOCK_REFS.get(ck, 0) <= 0]
        for ck in idle_keys:
            _KEY_LOCKS.pop(ck, None)
            _KEY_LOCK_REFS.pop(ck, None)


def stats() -> tuple[int, int]:
    """Return `(entry_count, total_serialized_bytes)` currently held in the LRU."""
    with _LOCK:
        return len(_CACHE), _total_bytes
