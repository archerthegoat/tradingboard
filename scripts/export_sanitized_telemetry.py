#!/usr/bin/env python3
"""Read-only sanitized telemetry exporter for Mode B Demand Miner.

Reads a TradingBoard SQLite database strictly in read-only URI mode (`?mode=ro`)
and optional API latency logs, emitting `schema_version: "tb.telemetry.signals/1"`
with zero PII, zero private holdings, zero dollar amounts, zero prices/balances,
zero query secrets, and zero OOS trial rows. Pure Python 3.12 stdlib.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import sys
import urllib.parse
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "tb.telemetry.signals/1"
DEFAULT_SLOW_THRESHOLD_MS = 500.0
DEFAULT_MAX_SYMBOLS = 50
DEFAULT_MAX_ENDPOINTS = 25

SAFE_SYMBOL_RE = re.compile(r"^[A-Z0-9._^=-]{1,16}$")
SAFE_ROUTE_RE = re.compile(r"^/[A-Za-z0-9_./{}-]{0,119}$")
UUID_SEG_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
HEX_SEG_RE = re.compile(r"^[0-9a-fA-F]{16,}$")
DIGITS_SEG_RE = re.compile(r"^\d+$")
ALLOWED_METHODS: frozenset[str] = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
TEXT_LOG_RE = re.compile(
    r"\b(?P<method>GET|POST|PUT|PATCH|DELETE)\s+(?P<path>/\S+)\s+"
    r"(?:\d{3}\s+)?(?P<ms>\d+(?:\.\d+)?)\s*ms\b"
)
KV_PATH_RE = re.compile(r"\b(?:path|route|endpoint)=(?P<path>/[^\s\"']+)")
KV_MS_RE = re.compile(r"\b(?:duration_ms|latency_ms|elapsed_ms|p95_ms)=(?P<ms>\d+(?:\.\d+)?)")
PRIVATE_ROUTE_PREFIXES: tuple[str, ...] = ("/ai/private", "/api/private")
GAP_FRESHNESS_STATES: tuple[str, ...] = ("stale", "quarantined", "missing")


class TelemetryExportError(RuntimeError):
    """Raised when sanitized telemetry export fails."""


def sanitize_api_route(raw_path: str) -> str | None:
    """Strip query/fragment secrets and normalize dynamic path IDs."""
    text = (raw_path or "").strip()
    if not text:
        return None
    else:
        pass
    parsed = urllib.parse.urlsplit(text)
    path = parsed.path.strip()
    if not path.startswith("/"):
        return None
    else:
        pass
    norm_segs: list[str] = []
    for seg in path.split("/"):
        if not seg:
            continue
        elif UUID_SEG_RE.match(seg):
            norm_segs.append("{uuid}")
        elif DIGITS_SEG_RE.match(seg):
            norm_segs.append("{id}")
        elif HEX_SEG_RE.match(seg):
            norm_segs.append("{token}")
        else:
            norm_segs.append(seg)
    clean = "/" + "/".join(norm_segs)
    if any(
        clean.startswith(prefix) for prefix in PRIVATE_ROUTE_PREFIXES
    ) or not SAFE_ROUTE_RE.match(clean):
        return None
    else:
        return clean


def _compute_p95(values: list[float]) -> float:
    ordered = sorted(values)
    idx = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return round(ordered[idx], 2)


def _extract_latency_sample(line: str) -> tuple[str, str, float, bool] | None:
    stripped = line.strip()
    if not stripped:
        return None
    else:
        pass
    if stripped.startswith("{"):
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            return None
        if not isinstance(obj, dict):
            return None
        else:
            pass
        method = str(obj.get("method") or "GET").upper()
        if method not in ALLOWED_METHODS:
            method = "GET"
        else:
            pass
        raw_route = str(
            obj.get("route") or obj.get("path") or obj.get("endpoint") or obj.get("url") or ""
        )
        route = sanitize_api_route(raw_route)
        if route is None:
            return None
        else:
            pass
        raw_p95 = obj.get("p95_ms")
        raw_dur = (
            obj.get("duration_ms")
            if obj.get("duration_ms") is not None
            else (
                obj.get("latency_ms")
                if obj.get("latency_ms") is not None
                else obj.get("elapsed_ms")
            )
        )
        if isinstance(raw_dur, (int, float)) and not isinstance(raw_dur, bool):
            return method, route, float(raw_dur), False
        elif isinstance(raw_p95, (int, float)) and not isinstance(raw_p95, bool):
            return method, route, float(raw_p95), True
        else:
            return None
    else:
        match = TEXT_LOG_RE.search(stripped)
        if match is not None:
            route = sanitize_api_route(match.group("path"))
            if route is None:
                return None
            else:
                return match.group("method"), route, float(match.group("ms")), False
        else:
            p_m = KV_PATH_RE.search(stripped)
            ms_m = KV_MS_RE.search(stripped)
            if p_m is not None and ms_m is not None:
                route = sanitize_api_route(p_m.group("path"))
                if route is None:
                    return None
                else:
                    is_p95 = stripped.find("p95_ms=") >= 0
                    return "GET", route, float(ms_m.group("ms")), is_p95
            else:
                return None


def read_slow_endpoints(
    log_paths: list[Path],
    *,
    threshold_ms: float = DEFAULT_SLOW_THRESHOLD_MS,
    max_endpoints: int = DEFAULT_MAX_ENDPOINTS,
) -> list[dict[str, Any]]:
    """Aggregate sanitized API routes with `p95_ms > threshold_ms`."""
    samples: dict[tuple[str, str], list[float]] = {}
    direct_p95: dict[tuple[str, str], float] = {}
    for path in log_paths:
        if not path.is_file():
            continue
        else:
            pass
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        stripped_doc = text.lstrip()
        if stripped_doc.startswith("{"):
            parsed_warm = None
            try:
                candidate = json.loads(stripped_doc)
                if (
                    isinstance(candidate, dict)
                    and candidate.get("command") == "warm"
                    and isinstance(candidate.get("data"), dict)
                    and isinstance(candidate["data"].get("screens"), list)
                ):
                    parsed_warm = candidate["data"]["screens"]
                else:
                    pass
            except json.JSONDecodeError:
                parsed_warm = None
            if parsed_warm is not None:
                for item in parsed_warm:
                    if not isinstance(item, dict):
                        continue
                    else:
                        pass
                    route = sanitize_api_route(str(item.get("path") or ""))
                    raw_ms = item.get("ms")
                    if (
                        route is not None
                        and isinstance(raw_ms, (int, float))
                        and not isinstance(raw_ms, bool)
                    ):
                        val = float(raw_ms)
                        if val >= 0.0 and math.isfinite(val):
                            samples.setdefault(("GET", route), []).append(val)
                        else:
                            pass
                    else:
                        pass
                continue
            else:
                pass
        else:
            pass
        for line in text.splitlines():
            extracted = _extract_latency_sample(line)
            if extracted is None:
                continue
            else:
                pass
            method, route, val, is_p95 = extracted
            if val < 0.0 or not math.isfinite(val):
                continue
            else:
                pass
            key = (method, route)
            if is_p95:
                prev = direct_p95.get(key, 0.0)
                direct_p95[key] = max(prev, round(val, 2))
            else:
                samples.setdefault(key, []).append(val)

    results: list[dict[str, Any]] = []
    all_keys = sorted(set(samples) | set(direct_p95))
    for method, route in all_keys:
        vals = samples.get((method, route), [])
        p95 = _compute_p95(vals) if vals else direct_p95[(method, route)]
        if p95 > threshold_ms:
            results.append(
                {
                    "method": method,
                    "route": route,
                    "p95_ms": p95,
                    "sample_count": len(vals) if vals else 1,
                }
            )
        else:
            pass
    results.sort(key=lambda item: (-item["p95_ms"], item["method"], item["route"]))
    return results[: max(0, max_endpoints)]


def _sanitize_symbols(rows: list[tuple[Any, ...]], max_symbols: int) -> tuple[int, list[str]]:
    clean: list[str] = []
    seen: set[str] = set()
    for row in rows:
        sym = str(row[0] or "").strip().upper()
        if sym and SAFE_SYMBOL_RE.match(sym) and sym not in seen:
            seen.add(sym)
            clean.append(sym)
        else:
            pass
    return len(clean), clean[: max(0, max_symbols)]


def read_coverage_gaps(db_path: Path, *, max_symbols: int = DEFAULT_MAX_SYMBOLS) -> dict[str, Any]:
    """Read public catalog coverage gaps strictly via `?mode=ro` (zero private holdings)."""
    if not db_path.is_file():
        raise TelemetryExportError(f"sqlite database not found: {db_path}")
    else:
        pass
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10.0)
    try:
        tables = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        missing_bars_cnt, missing_bars_syms = 0, []
        missing_holdings_cnt, missing_holdings_syms = 0, []
        missing_div_cnt, missing_div_syms = 0, []
        freshness_gaps: list[dict[str, str]] = []

        if "instruments" in tables and "daily_bars" in tables:
            rows = conn.execute(
                "SELECT i.symbol FROM instruments i "
                "WHERE i.kind IN ('stock', 'etf', 'index', 'future', 'rate', 'fx') "
                "AND NOT EXISTS (SELECT 1 FROM daily_bars b WHERE b.symbol = i.symbol) "
                "ORDER BY i.symbol"
            ).fetchall()
            missing_bars_cnt, missing_bars_syms = _sanitize_symbols(rows, max_symbols)
        else:
            pass

        if "instruments" in tables and "etf_holdings" in tables:
            rows = conn.execute(
                "SELECT i.symbol FROM instruments i "
                "WHERE i.kind = 'etf' "
                "AND NOT EXISTS (SELECT 1 FROM etf_holdings h WHERE h.etf = i.symbol) "
                "ORDER BY i.symbol"
            ).fetchall()
            missing_holdings_cnt, missing_holdings_syms = _sanitize_symbols(rows, max_symbols)
        else:
            pass

        if "instruments" in tables and "dividend_coverage" in tables:
            rows = conn.execute(
                "SELECT i.symbol FROM instruments i "
                "WHERE i.kind IN ('stock', 'etf') "
                "AND NOT EXISTS (SELECT 1 FROM dividend_coverage d WHERE d.symbol = i.symbol) "
                "ORDER BY i.symbol"
            ).fetchall()
            missing_div_cnt, missing_div_syms = _sanitize_symbols(rows, max_symbols)
        elif "instruments" in tables and "dividends" in tables:
            rows = conn.execute(
                "SELECT i.symbol FROM instruments i "
                "WHERE i.kind IN ('stock', 'etf') "
                "AND NOT EXISTS (SELECT 1 FROM dividends d WHERE d.symbol = i.symbol) "
                "ORDER BY i.symbol"
            ).fetchall()
            missing_div_cnt, missing_div_syms = _sanitize_symbols(rows, max_symbols)
        else:
            pass

        if "dataset_freshness" in tables:
            placeholders = ",".join("?" for _ in GAP_FRESHNESS_STATES)
            f_rows = conn.execute(
                f"SELECT dataset_key, dataset_group, state FROM dataset_freshness "
                f"WHERE state IN ({placeholders}) ORDER BY dataset_key",
                GAP_FRESHNESS_STATES,
            ).fetchall()
            for key, grp, state in f_rows[: max(0, max_symbols)]:
                freshness_gaps.append(
                    {
                        "dataset_key": str(key)[:64],
                        "dataset_group": str(grp)[:32],
                        "state": str(state)[:32],
                    }
                )
        else:
            pass
    finally:
        conn.close()

    return {
        "missing_bars_count": missing_bars_cnt,
        "missing_bars_symbols": missing_bars_syms,
        "missing_holdings_count": missing_holdings_cnt,
        "missing_holdings_symbols": missing_holdings_syms,
        "missing_dividends_count": missing_div_cnt,
        "missing_dividends_symbols": missing_div_syms,
        "freshness_gap_count": len(freshness_gaps),
        "freshness_gaps": freshness_gaps,
    }


def export_telemetry(
    db_path: Path,
    *,
    latency_logs: list[Path] | None = None,
    slow_threshold_ms: float = DEFAULT_SLOW_THRESHOLD_MS,
    max_symbols: int = DEFAULT_MAX_SYMBOLS,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Build sanitized telemetry payload without mutating SQLite or exposing PII."""
    ts = (now_utc if now_utc is not None else datetime.now(UTC)).astimezone(UTC).isoformat()
    slow_endpoints = read_slow_endpoints(latency_logs or [], threshold_ms=slow_threshold_ms)
    coverage_gaps = read_coverage_gaps(db_path, max_symbols=max_symbols)
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": ts,
        "read_only": True,
        "slow_endpoints": slow_endpoints,
        "coverage_gaps": coverage_gaps,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--db",
        type=Path,
        default=Path(os.environ.get("TB_DB_PATH", "data/tradingboard.sqlite")),
    )
    p.add_argument("--latency-log", action="append", type=Path, default=[])
    p.add_argument(
        "--out",
        type=Path,
        default=Path(os.environ["TB_TELEMETRY_EXPORT_PATH"])
        if os.environ.get("TB_TELEMETRY_EXPORT_PATH", "").strip()
        else None,
    )
    p.add_argument("--slow-threshold-ms", type=float, default=DEFAULT_SLOW_THRESHOLD_MS)
    p.add_argument("--max-symbols", type=int, default=DEFAULT_MAX_SYMBOLS)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logs = list(args.latency_log)
    env_log = os.environ.get("TB_LATENCY_LOG_PATH", "").strip()
    if env_log and Path(env_log) not in logs:
        logs.append(Path(env_log))
    else:
        pass
    try:
        payload = export_telemetry(
            args.db,
            latency_logs=logs,
            slow_threshold_ms=args.slow_threshold_ms,
            max_symbols=args.max_symbols,
        )
    except (TelemetryExportError, sqlite3.Error, OSError) as exc:
        print(f"export-telemetry: ERROR: {exc}", file=sys.stderr)
        return 1

    rendered = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        tmp = args.out.with_suffix(args.out.suffix + ".tmp")
        tmp.write_text(rendered, encoding="utf-8")
        os.chmod(tmp, 0o644)
        os.replace(tmp, args.out)
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
else:
    pass
