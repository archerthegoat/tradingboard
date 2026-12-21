#!/usr/bin/env python3
"""Generic One-Way Private Sync Bridge for TradingBoard v7.0.

Pure Python 3.12 stdlib (`BARE_IF_LIMIT = 0`), strictly open-source clean:
- ZERO hardcoded local paths, ZERO personal holdings, ZERO secrets.
- All input/output paths come exclusively from CLI arguments or environment variables.
- Uses ONLY `TB_AGENT_TOKEN` (`X-TB-Agent-Token` + `X-TB-Actor: agent`); refuses
  `TB_HUMAN_TOKEN` or `TB_WRITE_TOKEN` fail-closed.

Three composable one-way sync lanes:
1. `--ibkr-snapshot <path>`: converts a local IBKR JSON/CSV snapshot into strictly
   percentage-only `holdings_weights.json` (`{as_of, cash_weight_pct, positions:
   [{ticker, asset_class, weight_pct}]}`), stripping EVERY dollar, NLV, free-cash,
   cost-basis, account, share, and PnL field, then writes `--out <path>` and/or
   copies via optional `--scp-target <host:path>`.
2. `--tv-plan <file> --tv-portfolio <file>`: parses TradingView TXT/CSV exports
   (`NASDAQ:NVDA -> NVDA`, strips `###` section headers, enforces `portfolio > plan`
   precedence) and calls `PUT <TB_API>/api/watchlist/sync` (symbol + bucket ONLY).
3. `--grok-news-dir <dir>` (+ optional `--grok-metrics-file <file>`): parses new
   JSON/Markdown briefs, sanitizes text & URLs, deduplicates via a local state JSON,
   and pushes `POST <TB_API>/api/news/briefs` and `POST <TB_API>/api/news/metrics`.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_API_URL = "http://127.0.0.1:4200"
DEFAULT_TIMEOUT = 20.0
MAX_NEWS_BRIEFS_CHUNK = 50
MAX_SOURCE_URL_LEN = 500
MAX_REFRESH_SYMBOLS_CHUNK = 5

_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9._\-]{0,23}$")
_INLINE_SPLIT_RE = re.compile(r"[;\s]+")
_HEADER_NAMES: frozenset[str] = frozenset({"symbol", "ticker", "code"})
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_CONTROL_CHAR_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]"
)
_WHITESPACE_RE = re.compile(r"\s+")
_NEWS_SERIES_RE = re.compile(r"^NEWS_[A-Z0-9_]{2,48}$")
_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

_NON_US_EXCHANGE_PREFIXES: frozenset[str] = frozenset(
    {
        "TSE",
        "HKEX",
        "SSE",
        "SZSE",
        "LSE",
        "XETR",
        "EPA",
        "BIT",
        "TSX",
        "ASX",
        "KRX",
        "TWSE",
        "NSE",
        "BSE",
        "BINANCE",
        "COINBASE",
        "KRAKEN",
        "CRYPTO",
        "FX",
        "OANDA",
        "FOREXCOM",
        "INDEX",
        "TVC",
        "ECONOMICS",
        "FRED",
        "CBOE",
        "CME",
        "CBOT",
        "COMEX",
        "NYMEX",
    }
)

_FORBIDDEN_OUTPUT_KEYS: frozenset[str] = frozenset(
    {
        "market_value_usd",
        "market_value",
        "nlv",
        "net_liquidation",
        "free_cash_usd",
        "free_cash",
        "cash_usd",
        "cost_basis",
        "avg_cost",
        "account_id",
        "account",
        "shares",
        "quantity",
        "qty",
        "position",
        "pnl",
        "unrealized_pnl",
        "realized_pnl",
    }
)

_VALID_SCOPES: frozenset[str] = frozenset({"macro", "sector", "ticker"})
_VALID_PILLARS: frozenset[str] = frozenset({"trend", "vol", "credit", "rates", "cross"})
_VALID_CATALYSTS: frozenset[str] = frozenset(
    {"macro", "policy", "earnings", "guidance", "sector", "geopolitics", "risk"}
)


class BridgeError(RuntimeError):
    """Raised when sync inputs, privacy checks, or upstream HTTP requests fail."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        detail: str = "",
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


def _atomic_write_text(path: Path, content: str, *, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp.{os.getpid()}")
    tmp_path.write_text(content, encoding="utf-8")
    os.chmod(tmp_path, mode)
    os.replace(tmp_path, path)


def _atomic_write_json(path: Path, payload: dict[str, Any], *, mode: int = 0o600) -> None:
    _atomic_write_text(
        path,
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        mode=mode,
    )


def _sanitize_text(raw: Any, *, max_len: int) -> str:
    text = _HTML_TAG_RE.sub(" ", str(raw or ""))
    text = _CONTROL_CHAR_RE.sub("", text)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 1].rstrip() + "…"
    else:
        return text


def _sanitize_https_url(raw: Any) -> str | None:
    if raw is None:
        return None
    else:
        pass
    cleaned = _CONTROL_CHAR_RE.sub("", str(raw)).strip()
    if not cleaned:
        return None
    else:
        pass
    if any(ch.isspace() for ch in cleaned):
        return None
    else:
        pass
    parsed = urllib.parse.urlparse(cleaned)
    if (parsed.scheme or "").lower() != "https" or not parsed.netloc:
        return None
    else:
        return cleaned[:MAX_SOURCE_URL_LEN]


def _resolve_agent_token(token_env: str) -> str:
    clean_env = token_env.strip()
    if clean_env.upper() in ("TB_HUMAN_TOKEN", "TB_WRITE_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
        raise BridgeError(f"Privileged token env {clean_env!r} is forbidden in sync_private_bridge")
    else:
        pass
    token = str(os.environ.get(clean_env) or "").strip()
    return token


def _http_json_request(
    *,
    method: str,
    url: str,
    payload: dict[str, Any],
    agent_token: str,
    timeout: float = DEFAULT_TIMEOUT,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    if not agent_token:
        raise BridgeError(
            "TB_AGENT_TOKEN is required to push to TradingBoard API (use --dry-run to preview)"
        )
    else:
        pass
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-TB-Agent-Token": agent_token,
        "X-TB-Actor": "agent",
        "User-Agent": "TradingBoard-PrivateBridge/7.0",
    }
    req = urllib.request.Request(url, data=encoded, headers=headers, method=method)
    open_fn = urllib.request.urlopen if opener is None else opener
    try:
        with open_fn(req, timeout=timeout) as resp:
            raw_bytes = resp.read()
            status_code = getattr(resp, "status", 200)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise BridgeError(
            f"{method} {url} -> HTTP {exc.code}: {detail}",
            status_code=int(exc.code),
            detail=detail,
        ) from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise BridgeError(f"{method} {url} transport error: {exc}") from exc

    body: Any = {}
    if raw_bytes.strip():
        try:
            body = json.loads(raw_bytes.decode("utf-8"))
        except ValueError:
            body = {"raw": raw_bytes.decode("utf-8", errors="replace")[:300]}
    else:
        pass
    return {"status": int(status_code), "body": body}


# ---------------------------------------------------------------------------
# Lane 1: IBKR Snapshot -> Strict Percentage-Only `holdings_weights.json`
# ---------------------------------------------------------------------------


def _as_finite_float(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    else:
        pass
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    else:
        return num


def _normalize_asset_class(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    mapping = {
        "stk": "equity",
        "stock": "equity",
        "stocks": "equity",
        "equity": "equity",
        "etf": "etf",
        "fund": "etf",
        "bond": "bond",
        "fixed_income": "bond",
        "treasury": "bond",
        "cmdty": "commodity",
        "commodity": "commodity",
        "opt": "option",
        "option": "option",
        "fut": "future",
        "future": "future",
        "cash": "cash",
    }
    if val in mapping:
        return mapping[val]
    elif val and re.match(r"^[a-z0-9 _\-/]{1,32}$", val):
        return val
    else:
        return "equity"


def _assert_percentage_only_output(payload: dict[str, Any]) -> None:
    """Fail-closed double-check guaranteeing zero dollar/account/share keys leave this host."""
    if set(payload.keys()) != {"as_of", "cash_weight_pct", "positions"}:
        raise BridgeError(f"Sanitized holdings has unexpected keys: {sorted(payload.keys())}")
    else:
        pass
    for key in payload:
        if key.lower() in _FORBIDDEN_OUTPUT_KEYS:
            raise BridgeError(f"Forbidden key leaked into output: {key}")
        else:
            pass
    for idx, pos in enumerate(payload["positions"]):
        if set(pos.keys()) != {"ticker", "asset_class", "weight_pct"}:
            raise BridgeError(
                f"Sanitized position[{idx}] has unexpected keys: {sorted(pos.keys())}"
            )
        else:
            pass
        wt = pos["weight_pct"]
        if not isinstance(wt, (int, float)) or not math.isfinite(wt) or wt < 0.0 or wt > 100.0:
            raise BridgeError(f"Sanitized position[{idx}] invalid weight_pct: {wt!r}")
        else:
            pass


def sanitize_ibkr_snapshot(raw_snapshot: dict[str, Any]) -> dict[str, Any]:
    """Strip ALL dollar/account/cost/share/PnL fields and emit percentage-only weights."""
    if not isinstance(raw_snapshot, dict):
        raise BridgeError("IBKR snapshot root must be a JSON object")
    else:
        pass

    raw_as_of = (
        raw_snapshot.get("as_of")
        or raw_snapshot.get("asOf")
        or raw_snapshot.get("date")
        or raw_snapshot.get("timestamp")
    )
    if isinstance(raw_as_of, str) and raw_as_of.strip():
        as_of = raw_as_of.strip()[:32]
    else:
        as_of = datetime.now(UTC).date().isoformat()

    raw_positions = (
        raw_snapshot.get("positions")
        if isinstance(raw_snapshot.get("positions"), list)
        else raw_snapshot.get("holdings")
        if isinstance(raw_snapshot.get("holdings"), list)
        else raw_snapshot.get("assets")
        if isinstance(raw_snapshot.get("assets"), list)
        else []
    )

    nlv: float | None = None
    for nlv_key in ("nlv", "net_liquidation", "netLiquidation", "total_value_usd", "total_value"):
        cand = _as_finite_float(raw_snapshot.get(nlv_key))
        if cand is not None and cand > 0.0:
            nlv = cand
            break
        else:
            pass

    cash_val: float | None = None
    for cash_key in ("free_cash_usd", "free_cash", "freeCash", "cash_usd", "cash"):
        cand = _as_finite_float(raw_snapshot.get(cash_key))
        if cand is not None and cand >= 0.0:
            cash_val = cand
            break
        else:
            pass

    # Compute denominator if NLV wasn't explicitly supplied.
    pos_values: list[tuple[str, str, float | None, float | None]] = []
    sum_mv = 0.0
    for item in raw_positions:
        if not isinstance(item, dict):
            continue
        else:
            pass
        raw_sym = str(item.get("ticker") or item.get("symbol") or "").strip().upper()
        if ":" in raw_sym:
            raw_sym = raw_sym.split(":")[-1].strip().upper()
        else:
            pass
        if not _TICKER_RE.match(raw_sym):
            continue
        else:
            pass
        ac = _normalize_asset_class(
            item.get("asset_class")
            or item.get("assetClass")
            or item.get("secType")
            or item.get("category")
        )
        direct_pct = _as_finite_float(item.get("weight_pct"))
        mv: float | None = None
        for mv_key in ("market_value_usd", "market_value", "marketValue", "value"):
            cand_mv = _as_finite_float(item.get(mv_key))
            if cand_mv is not None:
                mv = cand_mv
                break
            else:
                pass
        if mv is not None and mv > 0.0:
            sum_mv += mv
        else:
            pass
        pos_values.append((raw_sym, ac, direct_pct, mv))

    denom = nlv
    if denom is None:
        inferred = sum_mv + (cash_val if cash_val is not None else 0.0)
        denom = inferred if inferred > 0.0 else None
    else:
        pass

    aggregated: dict[str, tuple[str, float]] = {}
    for sym, ac, direct_pct, mv in pos_values:
        pct: float | None
        if direct_pct is not None and 0.0 <= direct_pct <= 100.0:
            pct = direct_pct
        elif mv is not None and denom is not None and denom > 0.0:
            pct = max(0.0, min(100.0, (mv / denom) * 100.0))
        else:
            pct = None
        if pct is None or pct <= 0.0:
            continue
        else:
            pass
        if sym in aggregated:
            prev_ac, prev_pct = aggregated[sym]
            aggregated[sym] = (prev_ac, prev_pct + pct)
        else:
            aggregated[sym] = (ac, pct)

    direct_cash_pct = _as_finite_float(raw_snapshot.get("cash_weight_pct"))
    if direct_cash_pct is not None and 0.0 <= direct_cash_pct <= 100.0:
        cash_weight_pct = round(direct_cash_pct, 2)
    elif cash_val is not None and denom is not None and denom > 0.0:
        cash_weight_pct = round(max(0.0, min(100.0, (cash_val / denom) * 100.0)), 2)
    else:
        used_pct = sum(v[1] for v in aggregated.values())
        cash_weight_pct = round(max(0.0, min(100.0, 100.0 - used_pct)), 2)

    positions_out = [
        {
            "ticker": sym,
            "asset_class": ac,
            "weight_pct": round(min(100.0, wt), 2),
        }
        for sym, (ac, wt) in aggregated.items()
    ]
    positions_out.sort(key=lambda row: (-float(row["weight_pct"]), str(row["ticker"])))

    # Normalize gently if floating rounding pushes sum > 100.5%.
    total_pct = cash_weight_pct + sum(float(p["weight_pct"]) for p in positions_out)
    if total_pct > 100.5 and total_pct > 0.0:
        scale = 100.0 / total_pct
        cash_weight_pct = round(cash_weight_pct * scale, 2)
        for pos in positions_out:
            pos["weight_pct"] = round(float(pos["weight_pct"]) * scale, 2)
    else:
        pass

    result = {
        "as_of": as_of,
        "cash_weight_pct": cash_weight_pct,
        "positions": positions_out,
    }
    _assert_percentage_only_output(result)
    return result


def load_ibkr_snapshot_file(path: Path) -> dict[str, Any]:
    """Load an IBKR JSON or CSV snapshot file into a normalized raw dict."""
    if not path.is_file():
        raise BridgeError(f"IBKR snapshot file not found: {path}")
    else:
        pass
    raw_text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".csv":
        reader = csv.DictReader(io.StringIO(raw_text))
        rows = [dict(r) for r in reader]
        return {"positions": rows}
    else:
        try:
            parsed = json.loads(raw_text)
        except ValueError as exc:
            raise BridgeError(f"Invalid IBKR snapshot JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            raise BridgeError("IBKR snapshot JSON must be an object")
        else:
            return parsed


def _scp_upload(local_file: Path, scp_target: str) -> None:
    target = scp_target.strip()
    if not target or target.startswith("-") or ":" not in target:
        raise BridgeError(f"Invalid --scp-target {scp_target!r} (expected host:/path)")
    else:
        pass
    proc = subprocess.run(
        ["scp", "-q", "--", str(local_file), target],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if proc.returncode != 0:
        raise BridgeError(f"scp to {target} failed (rc={proc.returncode}): {proc.stderr.strip()}")
    else:
        pass


# ---------------------------------------------------------------------------
# Lane 2: TradingView TXT/CSV Parser -> `PUT /api/watchlist/sync`
# ---------------------------------------------------------------------------


def _find_csv_header(rows: list[list[str]]) -> tuple[int, int] | None:
    """Return `(header_row_idx, symbol_col_idx)` when the first substantive row is a CSV header."""
    for row_idx, row in enumerate(rows):
        if not any(cell.strip() for cell in row):
            continue
        else:
            pass
        if len(row) == 1 and row[0].strip().startswith("#"):
            continue
        else:
            pass
        for col_idx, cell in enumerate(row):
            if cell.strip().strip('"').strip("'").lower() in _HEADER_NAMES:
                return row_idx, col_idx
            else:
                pass
        return None
    return None


def parse_tradingview_symbols(content: str, *, is_csv: bool = False) -> list[str]:
    """Parse TradingView TXT/CSV export: strip BOM, headers, and non-US exchange prefixes."""
    cleaned_text = content.lstrip("\ufeff")
    if not cleaned_text.strip():
        return []
    else:
        pass

    rows = list(csv.reader(io.StringIO(cleaned_text)))
    header_info = _find_csv_header(rows)

    raw_tokens: list[str] = []
    if header_info is not None:
        header_idx, sym_col = header_info
        for row in rows[header_idx + 1 :]:
            if sym_col >= len(row):
                continue
            else:
                pass
            cell = row[sym_col].strip()
            if not cell or cell.startswith("#"):
                continue
            else:
                raw_tokens.append(cell)
    elif is_csv:
        for row in rows:
            if not row:
                continue
            else:
                pass
            cell = row[0].strip()
            if not cell or cell.startswith("#"):
                continue
            else:
                raw_tokens.append(cell)
    else:
        for row in rows:
            if not any(cell.strip() for cell in row):
                continue
            else:
                pass
            if len(row) == 1:
                cell = row[0].strip()
                if not cell or cell.startswith("#"):
                    continue
                else:
                    pass
                for piece in _INLINE_SPLIT_RE.split(cell):
                    tok = piece.strip()
                    if tok and not tok.startswith("#"):
                        raw_tokens.append(tok)
                    else:
                        pass
            else:
                for cell in row:
                    tok = cell.strip()
                    if tok and not tok.startswith("#"):
                        raw_tokens.append(tok)
                    else:
                        pass

    seen: set[str] = set()
    symbols: list[str] = []
    for tok in raw_tokens:
        cleaned = tok.strip().strip('"').strip("'").upper()
        if not cleaned or cleaned.startswith("#"):
            continue
        else:
            pass
        if ":" in cleaned:
            exchange, sym = cleaned.split(":", 1)
            exchange = exchange.strip()
            sym = sym.strip()
            if exchange in _NON_US_EXCHANGE_PREFIXES:
                continue
            else:
                pass
        else:
            sym = cleaned
        if not _TICKER_RE.match(sym):
            continue
        else:
            pass
        if sym not in seen:
            seen.add(sym)
            symbols.append(sym)
        else:
            pass
    return symbols


def load_tv_file(path: Path) -> list[str]:
    if not path.is_file():
        raise BridgeError(f"TradingView file not found: {path}")
    else:
        pass
    return parse_tradingview_symbols(
        path.read_text(encoding="utf-8-sig"),
        is_csv=path.suffix.lower() == ".csv",
    )


def build_watchlist_sync_payload(
    *,
    plan_symbols: list[str],
    portfolio_symbols: list[str],
    prune: bool = False,
    prune_watch: bool = False,
    prune_buckets: list[str] | None = None,
) -> dict[str, Any]:
    """Apply `portfolio > plan` precedence (1 row/symbol, zero dupes, zero holding metadata)."""
    portfolio_set = set(portfolio_symbols)
    dedup_plan = [s for s in plan_symbols if s not in portfolio_set]
    payload: dict[str, Any] = {
        "plan": dedup_plan,
        "portfolio": list(portfolio_symbols),
        "prune": bool(prune),
    }
    if prune_watch:
        payload["prune_watch"] = True
    else:
        pass
    if prune_buckets is not None:
        payload["prune_buckets"] = list(dict.fromkeys(prune_buckets))
    else:
        pass
    return payload


# ---------------------------------------------------------------------------
# Lane 3: GrokBot News & Metrics Push (`POST /api/news/briefs` & `/metrics`)
# ---------------------------------------------------------------------------


def _compute_brief_dedup_hash(brief: dict[str, Any]) -> str:
    """Compute SHA-256 dedup key matching Core `app.screens.news.compute_brief_dedup_hash`."""
    scope = str(brief.get("scope") or "").strip().lower()
    symbol = str(brief.get("symbol") or "").strip().upper()
    published_at = str(brief.get("published_at") or "").strip()
    title = str(brief.get("title") or "").strip().lower()
    canonical = f"{scope}|{symbol}|{published_at[:10]}|{title}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def normalize_news_brief(raw: dict[str, Any], *, fallback_ts: str) -> dict[str, Any] | None:
    """Normalize & sanitize a single GrokBot brief object for `POST /api/news/briefs`."""
    if not isinstance(raw, dict):
        return None
    else:
        pass
    title = _sanitize_text(raw.get("title"), max_len=200)
    summary = _sanitize_text(raw.get("summary") or raw.get("body"), max_len=600)
    if not title or not summary:
        return None
    else:
        pass

    scope = str(raw.get("scope") or "macro").strip().lower()
    if scope not in _VALID_SCOPES:
        scope = "macro"
    else:
        pass

    symbol_raw = raw.get("symbol")
    symbol: str | None = None
    if isinstance(symbol_raw, str) and symbol_raw.strip():
        cand_sym = symbol_raw.strip().upper()
        if _TICKER_RE.match(cand_sym):
            symbol = cand_sym
        else:
            pass
    else:
        pass

    pillar_raw = str(raw.get("pillar") or "").strip().lower()
    pillar = pillar_raw if pillar_raw in _VALID_PILLARS else None

    catalyst = str(raw.get("catalyst_type") or "macro").strip().lower()
    if catalyst not in _VALID_CATALYSTS:
        catalyst = "macro"
    else:
        pass

    raw_sent = raw.get("sentiment", 0)
    try:
        sent_int = int(raw_sent)
    except (TypeError, ValueError):
        sent_int = 0
    sentiment = -1 if sent_int < 0 else (1 if sent_int > 0 else 0)

    raw_imp = raw.get("importance", 2)
    try:
        imp_int = int(raw_imp)
    except (TypeError, ValueError):
        imp_int = 2
    importance = max(1, min(3, imp_int))

    tags_raw = raw.get("tags")
    tags: list[str] = []
    if isinstance(tags_raw, list):
        for t in tags_raw[:8]:
            ct = _sanitize_text(t, max_len=32)
            if ct:
                tags.append(ct)
            else:
                pass
    elif isinstance(tags_raw, str) and tags_raw.strip():
        for t in tags_raw.split(",")[:8]:
            ct = _sanitize_text(t, max_len=32)
            if ct:
                tags.append(ct)
            else:
                pass
    else:
        pass

    source_name = _sanitize_text(raw.get("source_name") or "grokbot", max_len=64) or "grokbot"
    source_url = _sanitize_https_url(raw.get("source_url"))
    published_at = _sanitize_text(raw.get("published_at") or fallback_ts, max_len=32) or fallback_ts

    normalized: dict[str, Any] = {
        "scope": scope,
        "symbol": symbol,
        "pillar": pillar,
        "catalyst_type": catalyst,
        "sentiment": sentiment,
        "importance": importance,
        "title": title,
        "summary": summary,
        "tags": tags,
        "source_name": source_name,
        "source_url": source_url,
        "published_at": published_at,
    }
    raw_hash = str(raw.get("dedup_hash") or "").strip().lower()
    normalized["dedup_hash"] = (
        raw_hash if _HEX64_RE.match(raw_hash) else _compute_brief_dedup_hash(normalized)
    )
    return normalized


def parse_markdown_brief(content: str, *, fallback_ts: str) -> dict[str, Any] | None:
    """Parse a structured Markdown brief (frontmatter or `key: value` metadata + `# Title`)."""
    meta: dict[str, Any] = {}
    body_lines: list[str] = []
    lines = content.splitlines()
    idx = 0

    if lines and lines[0].strip() == "---":
        idx = 1
        while idx < len(lines) and lines[idx].strip() != "---":
            line = lines[idx]
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip().lower()] = v.strip().strip('"').strip("'")
            else:
                pass
            idx += 1
        idx += 1
    else:
        pass

    title_from_heading = ""
    while idx < len(lines):
        line = lines[idx].strip()
        if line.startswith("# ") and not title_from_heading:
            title_from_heading = line[2:].strip()
        elif re.match(
            r"^(scope|symbol|pillar|catalyst_type|sentiment|importance|source_name|source_url|published_at|tags)\s*:",
            line,
            re.IGNORECASE,
        ):
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip()
        elif line:
            body_lines.append(line)
        else:
            pass
        idx += 1

    if "title" not in meta and title_from_heading:
        meta["title"] = title_from_heading
    else:
        pass
    if "summary" not in meta and body_lines:
        meta["summary"] = " ".join(body_lines)
    else:
        pass
    return normalize_news_brief(meta, fallback_ts=fallback_ts)


def discover_grok_news_briefs(news_dir: Path, *, fallback_ts: str) -> list[dict[str, Any]]:
    """Discover and normalize JSON/Markdown briefs inside `news_dir` (blocks symlink escapes)."""
    if not news_dir.is_dir():
        raise BridgeError(f"GrokBot news directory not found: {news_dir}")
    else:
        pass
    resolved_root = news_dir.resolve()
    briefs: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()

    for path in sorted(news_dir.rglob("*")):
        if path.name.startswith("."):
            continue
        else:
            pass
        if path.suffix.lower() not in (".json", ".md"):
            continue
        else:
            pass
        try:
            resolved_p = path.resolve()
        except OSError:
            continue
        if not resolved_p.is_relative_to(resolved_root) or not resolved_p.is_file():
            continue
        else:
            pass

        text = path.read_text(encoding="utf-8")
        candidates: list[dict[str, Any]] = []
        if path.suffix.lower() == ".json":
            try:
                parsed = json.loads(text)
            except ValueError:
                continue
            raw_list: list[Any]
            if isinstance(parsed, list):
                raw_list = parsed
            elif isinstance(parsed, dict):
                inner = parsed.get("briefs")
                if not isinstance(inner, list):
                    inner = parsed.get("items")
                else:
                    pass
                raw_list = inner if isinstance(inner, list) else [parsed]
            else:
                raw_list = []
            for item in raw_list:
                if isinstance(item, dict):
                    norm = normalize_news_brief(item, fallback_ts=fallback_ts)
                    if norm is not None:
                        candidates.append(norm)
                    else:
                        pass
                else:
                    pass
        else:
            norm = parse_markdown_brief(text, fallback_ts=fallback_ts)
            if norm is not None:
                candidates.append(norm)
            else:
                pass

        for brief in candidates:
            dhash = str(brief["dedup_hash"])
            if dhash not in seen_hashes:
                seen_hashes.add(dhash)
                briefs.append(brief)
            else:
                pass

    return briefs


def load_grok_metrics_file(metrics_path: Path) -> list[dict[str, Any]]:
    """Parse `NEWS_*` daily PIT metric points from a JSON file."""
    if not metrics_path.is_file():
        raise BridgeError(f"GrokBot metrics file not found: {metrics_path}")
    else:
        pass
    try:
        parsed = json.loads(metrics_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise BridgeError(f"Invalid metrics JSON: {exc}") from exc

    raw_items: list[Any]
    if isinstance(parsed, list):
        raw_items = parsed
    elif isinstance(parsed, dict):
        inner = parsed.get("metrics")
        if not isinstance(inner, list):
            inner = parsed.get("points")
        else:
            pass
        raw_items = inner if isinstance(inner, list) else [parsed]
    else:
        raise BridgeError("Metrics JSON must be an object or array")

    cleaned: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        else:
            pass
        series = str(item.get("series") or item.get("series_key") or "").strip().upper()
        if not _NEWS_SERIES_RE.match(series):
            raise BridgeError(f"Invalid NEWS_* series key in metrics file: {series!r}")
        else:
            pass
        obs_date = str(item.get("obs_date") or item.get("date") or "").strip()
        if not _DATE_RE.match(obs_date):
            raise BridgeError(f"Invalid obs_date in metrics file: {obs_date!r}")
        else:
            pass
        val = _as_finite_float(item.get("value"))
        if val is None:
            raise BridgeError(f"Non-finite metric value for {series} on {obs_date}")
        else:
            pass
        cleaned.append({"series": series, "obs_date": obs_date, "value": val})
    return cleaned


def load_bridge_state(state_path: Path) -> dict[str, Any]:
    default_state: dict[str, Any] = {
        "schema_version": "tb.private_bridge.state/1",
        "sent_news_hashes": [],
        "sent_metric_keys": [],
        "updated_at": None,
    }
    if not state_path.is_file():
        return default_state
    else:
        pass
    try:
        loaded = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default_state
    if not isinstance(loaded, dict):
        return default_state
    else:
        pass
    sent_news = loaded.get("sent_news_hashes")
    sent_metrics = loaded.get("sent_metric_keys")
    return {
        "schema_version": "tb.private_bridge.state/1",
        "sent_news_hashes": [str(x) for x in sent_news] if isinstance(sent_news, list) else [],
        "sent_metric_keys": (
            [str(x) for x in sent_metrics] if isinstance(sent_metrics, list) else []
        ),
        "updated_at": loaded.get("updated_at"),
    }


def run_bridge(
    args: argparse.Namespace,
    *,
    opener: Callable[..., Any] | None = None,
    now_iso: str | None = None,
) -> dict[str, Any]:
    """Execute requested one-way sync lanes and return a deterministic JSON report."""
    ts = now_iso if now_iso is not None else datetime.now(UTC).isoformat(timespec="seconds")
    api_base = str(args.api or os.environ.get("TB_API_URL") or DEFAULT_API_URL).strip().rstrip("/")
    agent_token = _resolve_agent_token(args.token_env)
    report: dict[str, Any] = {
        "schema_version": "tb.private_bridge.report/1",
        "dry_run": bool(args.dry_run),
        "timestamp": ts,
        "lanes": {},
    }

    # Lane 1: IBKR percentage-only holdings overlay
    if args.ibkr_snapshot:
        snap_path = Path(args.ibkr_snapshot)
        raw_snap = load_ibkr_snapshot_file(snap_path)
        sanitized = sanitize_ibkr_snapshot(raw_snap)
        out_path_str = str(args.out or "").strip()
        if out_path_str and not args.dry_run:
            out_path = Path(out_path_str)
            _atomic_write_json(out_path, sanitized, mode=0o600)
            if args.scp_target:
                _scp_upload(out_path, args.scp_target)
            else:
                pass
        elif args.scp_target and not out_path_str and not args.dry_run:
            raise BridgeError("--scp-target requires --out <path> to stage the sanitized file")
        else:
            pass
        report["lanes"]["ibkr_holdings"] = {
            "as_of": sanitized["as_of"],
            "cash_weight_pct": sanitized["cash_weight_pct"],
            "positions_count": len(sanitized["positions"]),
            "written_to": out_path_str or None,
            "scp_target": args.scp_target or None,
            "percentage_only_verified": True,
        }
    else:
        pass

    # Lane 2: TradingView watchlist sync
    if args.tv_plan or args.tv_portfolio:
        plan_syms = load_tv_file(Path(args.tv_plan)) if args.tv_plan else []
        port_syms = load_tv_file(Path(args.tv_portfolio)) if args.tv_portfolio else []
        prune_flag = bool(args.prune)
        prune_watch_flag = bool(getattr(args, "prune_watch", False))
        prune_buckets: list[str] | None = None
        if prune_flag and bool(args.tv_plan) != bool(args.tv_portfolio):
            supplied_bucket = "plan" if args.tv_plan else "portfolio"
            prune_buckets = [supplied_bucket]
            if prune_watch_flag:
                prune_buckets.append("watch")
            else:
                pass
        else:
            pass
        wl_payload = build_watchlist_sync_payload(
            plan_symbols=plan_syms,
            portfolio_symbols=port_syms,
            prune=prune_flag,
            prune_watch=prune_watch_flag,
            prune_buckets=prune_buckets,
        )
        pushed = False
        api_resp: dict[str, Any] | None = None
        if not args.dry_run:
            api_resp = _http_json_request(
                method="PUT",
                url=f"{api_base}/api/watchlist/sync",
                payload=wl_payload,
                agent_token=agent_token,
                timeout=float(args.timeout),
                opener=opener,
            )
            pushed = True
        else:
            pass
        if not prune_flag and not prune_watch_flag:
            wl_guidance: str | None = (
                "Tip: pass --prune-watch to remove legacy 'watch' rows (or --prune to remove "
                "all unlisted symbols) so stale watch rows do not linger in Core SQLite."
            )
        else:
            wl_guidance = None
        pruned_count: int | None = None
        added_syms: list[str] = []
        if api_resp is not None and isinstance(api_resp.get("body"), dict):
            raw_pruned = api_resp["body"].get("pruned")
            if isinstance(raw_pruned, list):
                pruned_count = len(raw_pruned)
            else:
                pass
            raw_added = api_resp["body"].get("added")
            if isinstance(raw_added, list):
                added_syms = [
                    str(s).strip().upper()
                    for s in raw_added
                    if isinstance(s, str) and str(s).strip()
                ]
            else:
                pass
        else:
            pass

        refresh_triggered: list[str] = []
        refresh_errors: list[str] = []
        if added_syms and not args.dry_run:
            for start in range(0, len(added_syms), MAX_REFRESH_SYMBOLS_CHUNK):
                chunk = added_syms[start : start + MAX_REFRESH_SYMBOLS_CHUNK]
                try:
                    _http_json_request(
                        method="POST",
                        url=f"{api_base}/api/data/refresh/symbols",
                        payload={"symbols": chunk},
                        agent_token=agent_token,
                        timeout=float(args.timeout),
                        opener=opener,
                    )
                    refresh_triggered.extend(chunk)
                except BridgeError as exc:
                    refresh_errors.append(_sanitize_text(str(exc), max_len=160))
        else:
            pass

        report["lanes"]["watchlist_sync"] = {
            "plan_count": len(wl_payload["plan"]),
            "portfolio_count": len(wl_payload["portfolio"]),
            "prune": wl_payload["prune"],
            "prune_watch": prune_watch_flag,
            "prune_buckets": prune_buckets,
            "pushed": pushed,
            "api_status": api_resp["status"] if api_resp is not None else None,
            "pruned_count": pruned_count,
            "added_count": len(added_syms),
            "refresh_triggered": refresh_triggered,
            "refresh_errors": refresh_errors,
            "guidance": wl_guidance,
        }
    else:
        pass

    # Lane 3: GrokBot news briefs & optional metrics push
    if args.grok_news_dir or args.grok_metrics_file:
        state_path = Path(
            args.state_file
            or os.environ.get("TB_BRIDGE_STATE_FILE")
            or ".tb_private_bridge_state.json"
        )
        state = load_bridge_state(state_path)
        sent_news = set(state["sent_news_hashes"])
        sent_metrics = set(state["sent_metric_keys"])
        state_dirty = False

        def _flush_state() -> None:
            if state_dirty and not args.dry_run:
                state["sent_news_hashes"] = sorted(sent_news)[-5000:]
                state["sent_metric_keys"] = sorted(sent_metrics)[-5000:]
                state["updated_at"] = ts
                _atomic_write_json(state_path, state, mode=0o600)
            else:
                pass

        if args.grok_news_dir:
            discovered = discover_grok_news_briefs(Path(args.grok_news_dir), fallback_ts=ts)
            new_briefs = [b for b in discovered if str(b["dedup_hash"]) not in sent_news]
            skipped_dupes = len(discovered) - len(new_briefs)
            pushed_count = 0
            batches_sent = 0
            quarantined: list[dict[str, str]] = []
            if new_briefs and not args.dry_run:
                try:
                    for start in range(0, len(new_briefs), MAX_NEWS_BRIEFS_CHUNK):
                        chunk = new_briefs[start : start + MAX_NEWS_BRIEFS_CHUNK]
                        batches_sent += 1
                        try:
                            _http_json_request(
                                method="POST",
                                url=f"{api_base}/api/news/briefs",
                                payload={"briefs": chunk},
                                agent_token=agent_token,
                                timeout=float(args.timeout),
                                opener=opener,
                            )
                        except BridgeError as exc:
                            if exc.status_code != 422:
                                raise
                            else:
                                pass
                            if len(chunk) == 1:
                                only_item = chunk[0]
                                quarantined.append(
                                    {
                                        "dedup_hash": str(only_item["dedup_hash"])[:12],
                                        "title": _sanitize_text(only_item.get("title"), max_len=80),
                                        "reason": _sanitize_text(
                                            exc.detail or str(exc), max_len=160
                                        ),
                                    }
                                )
                            else:
                                for item in chunk:
                                    try:
                                        _http_json_request(
                                            method="POST",
                                            url=f"{api_base}/api/news/briefs",
                                            payload={"briefs": [item]},
                                            agent_token=agent_token,
                                            timeout=float(args.timeout),
                                            opener=opener,
                                        )
                                    except BridgeError as item_exc:
                                        if item_exc.status_code != 422:
                                            raise
                                        else:
                                            quarantined.append(
                                                {
                                                    "dedup_hash": str(item["dedup_hash"])[:12],
                                                    "title": _sanitize_text(
                                                        item.get("title"), max_len=80
                                                    ),
                                                    "reason": _sanitize_text(
                                                        item_exc.detail or str(item_exc),
                                                        max_len=160,
                                                    ),
                                                }
                                            )
                                    else:
                                        sent_news.add(str(item["dedup_hash"]))
                                        pushed_count += 1
                                        state_dirty = True
                        else:
                            for b in chunk:
                                sent_news.add(str(b["dedup_hash"]))
                            pushed_count += len(chunk)
                            state_dirty = True
                except BridgeError:
                    _flush_state()
                    raise
            else:
                pass
            report["lanes"]["grok_news"] = {
                "discovered": len(discovered),
                "skipped_dedup": skipped_dupes,
                "pending_or_pushed": len(new_briefs),
                "pushed": pushed_count,
                "batches": batches_sent,
                "quarantined_count": len(quarantined),
                "quarantined_reasons": quarantined,
            }
        else:
            pass

        if args.grok_metrics_file:
            metrics = load_grok_metrics_file(Path(args.grok_metrics_file))
            new_metrics: list[dict[str, Any]] = []
            for m in metrics:
                m_key = f"{m['series']}|{m['obs_date']}|{m['value']}"
                if m_key not in sent_metrics:
                    new_metrics.append(m)
                else:
                    pass
            pushed_m = 0
            if new_metrics and not args.dry_run:
                try:
                    _http_json_request(
                        method="POST",
                        url=f"{api_base}/api/news/metrics",
                        payload={"metrics": new_metrics},
                        agent_token=agent_token,
                        timeout=float(args.timeout),
                        opener=opener,
                    )
                except BridgeError:
                    _flush_state()
                    raise
                for m in new_metrics:
                    sent_metrics.add(f"{m['series']}|{m['obs_date']}|{m['value']}")
                pushed_m = len(new_metrics)
                state_dirty = True
            else:
                pass
            report["lanes"]["grok_metrics"] = {
                "discovered": len(metrics),
                "skipped_dedup": len(metrics) - len(new_metrics),
                "pushed": pushed_m,
            }
        else:
            pass

        _flush_state()
    else:
        pass

    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="TradingBoard v7.0 generic one-way private sync bridge."
    )
    parser.add_argument("--api", default=None, help="TradingBoard API base URL (or $TB_API_URL)")
    parser.add_argument(
        "--token-env",
        default="TB_AGENT_TOKEN",
        help="Environment variable holding agent token (default: TB_AGENT_TOKEN)",
    )
    parser.add_argument(
        "--ibkr-snapshot", default=None, help="Path to local IBKR JSON/CSV snapshot"
    )
    parser.add_argument(
        "--out", default=None, help="Output path for sanitized holdings_weights.json"
    )
    parser.add_argument("--scp-target", default=None, help="Optional scp destination host:/path")
    parser.add_argument("--tv-plan", default=None, help="TradingView plan watchlist TXT/CSV file")
    parser.add_argument(
        "--tv-portfolio", default=None, help="TradingView portfolio watchlist TXT/CSV file"
    )
    parser.add_argument(
        "--prune",
        action="store_true",
        help="Prune all removed plan/portfolio/watch symbols on /api/watchlist/sync",
    )
    parser.add_argument(
        "--prune-watch",
        action="store_true",
        help="Prune ONLY legacy 'watch' rows (keeping plan/portfolio) on /api/watchlist/sync",
    )
    parser.add_argument(
        "--grok-news-dir", default=None, help="Directory containing GrokBot JSON/Markdown briefs"
    )
    parser.add_argument(
        "--grok-metrics-file", default=None, help="Optional JSON file of daily NEWS_* metrics"
    )
    parser.add_argument(
        "--state-file",
        default=None,
        help="Local dedup state JSON file (or $TB_BRIDGE_STATE_FILE)",
    )
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="HTTP timeout (s)")
    parser.add_argument("--dry-run", action="store_true", help="Preview without writes or pushes")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not any(
        (
            args.ibkr_snapshot,
            args.tv_plan,
            args.tv_portfolio,
            args.grok_news_dir,
            args.grok_metrics_file,
        )
    ):
        parser.error(
            "Provide at least one sync input: --ibkr-snapshot, --tv-plan, --tv-portfolio, "
            "--grok-news-dir, or --grok-metrics-file"
        )
    else:
        pass
    try:
        report = run_bridge(args)
    except BridgeError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
else:
    pass
