"""`tb warm`: sequentially warm the live server's in-process screen cache over loopback HTTP."""

from __future__ import annotations

import argparse
import time
from datetime import datetime
from typing import Any

import httpx

from app.cli.envelope import markdown_header, markdown_warnings, table
from app.cli.transport import CliRuntime

DEFAULT_BASE_URL = "http://127.0.0.1:4200"
DEFAULT_TIMEOUT_SECONDS = 120.0
MAX_WARM_TEARSHEETS = 5

# Ordered so sectors populates Memo v2 before momentum reads sectors.read_screen.
WARM_ENDPOINTS: tuple[tuple[str, str], ...] = (
    ("market", "/api/screens/market"),
    ("macro_charts", "/api/screens/macro-charts?range=5Y"),
    ("breadth", "/api/screens/breadth"),
    ("volatility", "/api/screens/volatility"),
    ("sectors", "/api/screens/sectors"),
    ("momentum", "/api/screens/momentum?sector_scope=all&only_pullback=false&top_n=0"),
    ("momentum_default", "/api/screens/momentum"),
    ("valuation", "/api/screens/valuation"),
    ("radar", "/api/screens/radar"),
    ("search_index", "/api/screens/search-index"),
    ("events_radar", "/api/events/radar"),
    ("events", "/api/events"),
    ("events_trials", "/api/events/trials?limit=500"),
    ("strategies", "/api/strategies"),
    ("strategies_trials", "/api/strategies/trials?limit=500"),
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


def run_warm(
    args: argparse.Namespace,
    *,
    runtime: CliRuntime | None = None,
    client: httpx.Client | None = None,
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

    results: list[dict[str, Any]] = []
    warnings: list[str] = []
    as_of: str | None = None
    generation: int | None = None
    all_ok = True

    owns_client = client is None
    http = client if client is not None else httpx.Client(base_url=base, timeout=timeout)
    tearsheet_ids: list[int] = []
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
                if ok and name == "status":
                    body = resp.json()
                    as_of = body.get("as_of")
                    generation = body.get("generation")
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

        for sid in tearsheet_ids:
            ts_name = f"strategy_tearsheet_{sid}"
            ts_path = f"/api/strategies/{sid}/tearsheet?split=dev_only"
            started = time.perf_counter()
            try:
                resp = http.get(ts_path)
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
                ok = resp.status_code == 200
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
