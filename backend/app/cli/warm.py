"""`tb warm`: sequentially warm the live server's screen cache and optionally persist
pre-gzipped snapshots into SQLite `screen_snapshots` so cache survives restarts/deploys."""

from __future__ import annotations

import argparse
import gzip
import sqlite3
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from app import db as db_mod
from app.cli.envelope import markdown_header, markdown_warnings, table
from app.cli.transport import CliRuntime
from app.data import store

DEFAULT_BASE_URL = "http://127.0.0.1:4200"
DEFAULT_TIMEOUT_SECONDS = 120.0
MAX_WARM_TEARSHEETS = 5
MAX_WARM_EVENT_TIMELINES = 20

# Ordered so sectors populates Memo v2 before momentum reads sectors.read_screen;
# `status` stays last so it reports final warmed generation and as_of.
WARM_ENDPOINTS: tuple[tuple[str, str], ...] = (
    ("market", "/api/screens/market"),
    ("macro_charts", "/api/screens/macro-charts?range=5Y"),
    ("macro_charts_max", "/api/screens/macro-charts?range=MAX"),
    ("breadth", "/api/screens/breadth"),
    ("volatility", "/api/screens/volatility"),
    ("sectors", "/api/screens/sectors"),
    ("momentum", "/api/screens/momentum?sector_scope=all&only_pullback=false&top_n=0"),
    ("momentum_default", "/api/screens/momentum"),
    ("valuation", "/api/screens/valuation"),
    ("dossiers", "/api/valuation/dossiers"),
    ("radar", "/api/screens/radar"),
    ("search_index", "/api/screens/search-index"),
    ("events_radar", "/api/events/radar"),
    ("events", "/api/events"),
    ("events_trials", "/api/events/trials?limit=500"),
    ("strategies", "/api/strategies"),
    ("strategies_trials", "/api/strategies/trials?limit=500"),
    ("simulations", "/api/simulations"),
    ("cross_asset_profile", "/api/math/cross-asset-profile?window=252"),
    ("status", "/api/status"),
)


def add_arguments(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--base",
        default=None,
        help=(
            "本机或远程 TradingBoard 服务地址"
            f"（省略时优先使用 --api / TRADINGBOARD_API_URL，否则默认 {DEFAULT_BASE_URL}）"
        ),
    )
    sub.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"单接口最大超时秒数（默认 {int(DEFAULT_TIMEOUT_SECONDS)}）",
    )
    sub.add_argument(
        "--persist-snapshots",
        action="store_true",
        help="将预热响应预压缩后落盘到 SQLite `screen_snapshots` 表（重启/部署后零冷启动）",
    )


def persist_warm_snapshots(
    conn: sqlite3.Connection,
    snapshots: list[tuple[str, int, str, str, str, bytes]],
    *,
    keep_generation: int | None = None,
) -> int:
    """Persist pre-gzipped warm snapshots into `screen_snapshots` (never bumps generation)."""
    if not snapshots:
        return 0
    else:
        pass
    now_iso = datetime.now(UTC).isoformat(timespec="seconds")
    written = 0
    for key, gen, session_day, etag, content_type, raw_bytes in snapshots:
        if not key or gen <= 0 or not etag:
            continue
        else:
            pass
        gz_blob = gzip.compress(raw_bytes, compresslevel=6)
        store.upsert_screen_snapshot(
            conn,
            key=key,
            generation=gen,
            session_day=session_day,
            etag=etag,
            content_type=content_type,
            gzip_blob=gz_blob,
            updated_at=now_iso,
        )
        written += 1
    if keep_generation is not None and keep_generation > 0:
        store.delete_stale_screen_snapshots(conn, keep_generation=keep_generation)
    else:
        pass
    conn.commit()
    return written


def _capture_snapshot_record(
    resp: httpx.Response,
    collected: list[tuple[str, int, str, str, str, bytes]],
) -> None:
    cache_key = (resp.headers.get("x-tb-cache-key") or "").strip()
    etag = (resp.headers.get("etag") or "").strip()
    gen_raw = (resp.headers.get("x-tb-generation") or "").strip()
    session_day = resp.headers.get("x-tb-session-day") or ""
    content_type = (resp.headers.get("content-type") or "application/json").split(";", 1)[0].strip()
    if not cache_key or not etag or not gen_raw.isdigit():
        return
    else:
        pass
    gen_val = int(gen_raw)
    if gen_val <= 0:
        return
    else:
        pass
    collected.append((cache_key, gen_val, session_day, etag, content_type, resp.content))


def run_warm(
    args: argparse.Namespace,
    *,
    runtime: CliRuntime | None = None,
    client: httpx.Client | None = None,
    persist_conn: sqlite3.Connection | None = None,
) -> tuple[str | None, dict[str, Any], list[str], bool]:
    raw_base = getattr(args, "base", None)
    if raw_base is not None:
        base = str(raw_base).strip().rstrip("/")
        if not base:
            raise ValueError("--base 不能为空")
        else:
            pass
    elif runtime is not None and runtime.api_url is not None:
        base = runtime.api_url.rstrip("/")
    else:
        base = DEFAULT_BASE_URL
    timeout = float(args.timeout)
    if timeout <= 0:
        raise ValueError("--timeout 必须大于 0")
    else:
        pass
    want_persist = bool(getattr(args, "persist_snapshots", False)) or persist_conn is not None

    results: list[dict[str, Any]] = []
    warnings: list[str] = []
    as_of: str | None = None
    generation: int | None = None
    all_ok = True
    collected_snapshots: list[tuple[str, int, str, str, str, bytes]] = []

    owns_client = client is None
    http = client if client is not None else httpx.Client(base_url=base, timeout=timeout)
    tearsheet_ids: list[int] = []
    event_timeline_ids: list[int] = []
    try:
        for name, path in WARM_ENDPOINTS:
            started = time.perf_counter()
            try:
                resp = http.get(path)
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
                ok = resp.status_code == 200
                item: dict[str, Any] = {
                    "screen": name,
                    "path": path,
                    "status": resp.status_code,
                    "bytes": len(resp.content),
                    "ms": elapsed_ms,
                    "ok": ok,
                }
                if ok and want_persist:
                    _capture_snapshot_record(resp, collected_snapshots)
                else:
                    pass
                if ok and name == "status":
                    body = resp.json()
                    as_of = body.get("as_of")
                    generation = body.get("generation")
                elif ok and name == "events_radar":
                    body = resp.json()
                    pub_all = body.get("published_all") if isinstance(body, dict) else None
                    if isinstance(pub_all, list):
                        seen_eids: set[int] = set()
                        for rec in pub_all:
                            if not isinstance(rec, dict):
                                continue
                            else:
                                pass
                            eid = rec.get("event_id")
                            if (
                                isinstance(eid, int)
                                and not isinstance(eid, bool)
                                and eid > 0
                                and eid not in seen_eids
                            ):
                                seen_eids.add(eid)
                                event_timeline_ids.append(eid)
                                if len(event_timeline_ids) >= MAX_WARM_EVENT_TIMELINES:
                                    break
                                else:
                                    pass
                            else:
                                pass
                    else:
                        pass
                elif ok and name == "strategies":
                    body = resp.json()
                    raw_items = body.get("items") if isinstance(body, dict) else None
                    if isinstance(raw_items, list):
                        promoted_ids: list[int] = []
                        backtested_ids: list[int] = []
                        for rec in raw_items:
                            if not isinstance(rec, dict):
                                continue
                            else:
                                pass
                            sid = rec.get("id")
                            st = rec.get("status")
                            if not isinstance(sid, int) or sid <= 0:
                                continue
                            else:
                                pass
                            if st == "promoted":
                                promoted_ids.append(sid)
                            elif st == "backtested":
                                backtested_ids.append(sid)
                            else:
                                pass
                        tearsheet_ids = (promoted_ids + backtested_ids)[:MAX_WARM_TEARSHEETS]
                    else:
                        pass
                elif not ok:
                    all_ok = False
                    warnings.append(f"{name} 预热失败（HTTP {resp.status_code}）")
                else:
                    pass
                results.append(item)
            except httpx.HTTPError as exc:
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
                all_ok = False
                warnings.append(f"{name} 预热异常：{exc}")
                results.append(
                    {
                        "screen": name,
                        "path": path,
                        "status": 0,
                        "bytes": 0,
                        "ms": elapsed_ms,
                        "ok": False,
                        "error": str(exc),
                    }
                )

        for eid in event_timeline_ids:
            et_name = f"event_timeline_{eid}"
            et_path = f"/api/events/{eid}/timeline"
            started = time.perf_counter()
            try:
                resp = http.get(et_path)
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
                ok = resp.status_code == 200
                if ok and want_persist:
                    _capture_snapshot_record(resp, collected_snapshots)
                else:
                    pass
                if not ok:
                    warnings.append(f"{et_name} 预热失败（HTTP {resp.status_code}）")
                else:
                    pass
                results.append(
                    {
                        "screen": et_name,
                        "path": et_path,
                        "status": resp.status_code,
                        "bytes": len(resp.content),
                        "ms": elapsed_ms,
                        "ok": ok,
                    }
                )
            except httpx.HTTPError as exc:
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
                warnings.append(f"{et_name} 预热异常：{exc}")
                results.append(
                    {
                        "screen": et_name,
                        "path": et_path,
                        "status": 0,
                        "bytes": 0,
                        "ms": elapsed_ms,
                        "ok": False,
                        "error": str(exc),
                    }
                )

        for sid in tearsheet_ids:
            ts_name = f"strategy_tearsheet_{sid}"
            ts_path = f"/api/strategies/{sid}/tearsheet?split=dev_only"
            started = time.perf_counter()
            try:
                resp = http.get(ts_path)
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
                ok = resp.status_code == 200
                if ok and want_persist:
                    _capture_snapshot_record(resp, collected_snapshots)
                else:
                    pass
                if not ok:
                    warnings.append(f"{ts_name} 预热失败（HTTP {resp.status_code}）")
                else:
                    pass
                results.append(
                    {
                        "screen": ts_name,
                        "path": ts_path,
                        "status": resp.status_code,
                        "bytes": len(resp.content),
                        "ms": elapsed_ms,
                        "ok": ok,
                    }
                )
            except httpx.HTTPError as exc:
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
                warnings.append(f"{ts_name} 预热异常：{exc}")
                results.append(
                    {
                        "screen": ts_name,
                        "path": ts_path,
                        "status": 0,
                        "bytes": 0,
                        "ms": elapsed_ms,
                        "ok": False,
                        "error": str(exc),
                    }
                )
    finally:
        if owns_client:
            http.close()
        else:
            pass

    if want_persist and collected_snapshots:
        if persist_conn is not None:
            try:
                persist_warm_snapshots(
                    persist_conn, collected_snapshots, keep_generation=generation
                )
            except sqlite3.Error as exc:
                warnings.append(f"screen_snapshots 持久化失败（非致命）：{exc}")
        else:
            target_db = (
                runtime.db_path
                if runtime is not None and runtime.db_path is not None
                else db_mod.db_path()
            )
            if target_db.is_file():
                owned_conn: sqlite3.Connection | None = None
                try:
                    owned_conn = db_mod.connect(target_db, readonly=False)
                    persist_warm_snapshots(
                        owned_conn, collected_snapshots, keep_generation=generation
                    )
                except sqlite3.Error as exc:
                    warnings.append(f"screen_snapshots 持久化失败（非致命）：{exc}")
                finally:
                    if owned_conn is not None:
                        owned_conn.close()
                    else:
                        pass
            else:
                warnings.append(f"未找到本地 SQLite 文件 {target_db}，跳过 screen_snapshots 持久化")
    else:
        pass

    total_ms = round(sum(float(r["ms"]) for r in results), 1)
    data = {
        "base": base,
        "generation": generation,
        "total_ms": total_ms,
        "ok": all_ok,
        "screens": results,
    }
    return as_of, data, warnings, all_ok


def warm_markdown(payload: dict[str, Any], _now: datetime | None = None) -> str:
    data = payload["data"]
    lines = [
        *markdown_header("TradingBoard 缓存预热", payload),
        f"- 服务地址：`{data['base']}`",
        f"- Generation：`{data['generation']}` · 总耗时：`{data['total_ms']} ms`",
        "",
    ]
    rows = [
        [
            str(r["screen"]),
            str(r["status"]),
            f"{r['bytes']} B",
            f"{r['ms']} ms",
            "PASS" if r["ok"] else "FAIL",
        ]
        for r in data["screens"]
    ]
    lines.extend(table(["页面", "HTTP", "大小", "耗时", "结果"], rows))
    lines.extend(markdown_warnings(payload.get("warnings", [])))
    return "\n".join(lines).rstrip() + "\n"
