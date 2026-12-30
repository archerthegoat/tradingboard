#!/usr/bin/env python3
"""Isolated verification harness for TradingBoard (Web UI, HTTP API, and `tb` CLI).

Never touches port 4200 or `data/tradingboard.sqlite`. Every run uses a deterministic,
100% synthetic disposable SQLite database under `/tmp/tb-verify-<run_id>/`.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
FRONTEND_INDEX = FRONTEND_DIR / "dist" / "index.html"
DATA_DIR = (REPO_ROOT / "data").resolve()
PROD_DB_NAME = "tradingboard.sqlite"
RESERVED_PORT = 4200
DEFAULT_RUN_ID = "default"
STATE_PREFIX = "/tmp/tb-verify-"
EVIDENCE_PREFIX = "/tmp/tb-verify-evidence-"
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
PATH_OPTIONS: frozenset[str] = frozenset(
    {
        "--db",
        "--dir",
        "--panel",
        "--workstation",
        "--legacy-panel",
        "--legacy-workstation",
        "--spec",
        "--file",
        "--symbols-file",
        "--budget-file",
        "--plan",
        "--portfolio",
    }
)
DIGESTED_PATH_OPTIONS: frozenset[str] = frozenset(
    {
        "--db",
        "--workstation",
        "--legacy-workstation",
    }
)
KNOWN_FULL_FLAGS: frozenset[str] = frozenset(
    {
        "--active",
        "--actor",
        "--actor-id",
        "--adf-autolag",
        "--adf-regression",
        "--all",
        "--alpha",
        "--api",
        "--apply",
        "--as-of",
        "--audit-screening",
        "--backfill-limit",
        "--base",
        "--base-friction-bps",
        "--basis",
        "--batch",
        "--blackout-days",
        "--budget-file",
        "--causal-garch",
        "--commit",
        "--compact",
        "--confirm-oos-peek",
        "--confirm-publish",
        "--confirm-purge",
        "--cross-asset-symbols",
        "--db",
        "--dedupe-key",
        "--delta-lookback",
        "--dev-only",
        "--dir",
        "--dist",
        "--dividend-symbols",
        "--dry-run",
        "--edgar-symbols",
        "--engine",
        "--etf",
        "--event",
        "--events-version",
        "--exclude-sectors",
        "--exclude-subindustries",
        "--expected-peeks-used",
        "--factor",
        "--factors",
        "--family",
        "--file",
        "--force",
        "--force-explore",
        "--force-new",
        "--format",
        "--group",
        "--groups",
        "--heal",
        "--help",
        "--holding",
        "--horizon",
        "--horizon-days",
        "--id",
        "--if-exists",
        "--if-match",
        "--if-not-exists",
        "--inactive",
        "--include-archived",
        "--include-cross-asset",
        "--innovations",
        "--json",
        "--key",
        "--kind",
        "--lam",
        "--legacy-panel",
        "--legacy-workstation",
        "--limit",
        "--list",
        "--max-acf-lag",
        "--max-ann-vol",
        "--max-atr",
        "--max-daily-trials",
        "--max-dd-pct",
        "--max-ema-gap",
        "--max-pullback",
        "--max-rvol",
        "--max-single-day-gap",
        "--max-symbols",
        "--max-ttm-pe",
        "--mc-horizon",
        "--mc-paths",
        "--mean-block-length",
        "--method",
        "--metric",
        "--min-active-ratio",
        "--min-adr20",
        "--min-adv",
        "--min-episodes",
        "--min-excess-pp",
        "--min-gross-margin",
        "--min-market-cap",
        "--min-median-excess-pp",
        "--min-price",
        "--min-pullback",
        "--min-regime-sessions",
        "--min-rel-1m",
        "--min-revenue-yoy",
        "--min-same-sign-pct",
        "--min-sharpe",
        "--min-ttm-revenue",
        "--n-paths",
        "--no-fit-mle",
        "--no-hac",
        "--no-lw",
        "--no-overextended",
        "--no-validate-stock",
        "--note",
        "--off",
        "--only-pullback",
        "--op",
        "--panel",
        "--per-sector-cap",
        "--period",
        "--persist-snapshots",
        "--pick-count",
        "--pick-top-pool",
        "--plan",
        "--portfolio",
        "--protocol",
        "--protocol-version",
        "--prune",
        "--prune-buckets",
        "--prune-watch",
        "--purge",
        "--require-positive-net-income",
        "--require-positive-ocf",
        "--ruin-threshold",
        "--save",
        "--scenario",
        "--scopes",
        "--scorecard-days",
        "--sector",
        "--sector-scope",
        "--seed-window",
        "--series-key",
        "--source",
        "--spec",
        "--spec-hash",
        "--split",
        "--sr-benchmark",
        "--state",
        "--status",
        "--strategy",
        "--streak-top",
        "--streak-window",
        "--strong-theme-top-k",
        "--strong-xl-top-k",
        "--student-t-df",
        "--symbol",
        "--symbols",
        "--symbols-file",
        "--sync",
        "--tail-points",
        "--target",
        "--tier",
        "--timeout",
        "--top",
        "--top-n",
        "--use-returns",
        "--value",
        "--version",
        "--vol-scale",
        "--w126",
        "--w252",
        "--w63",
        "--window",
        "--with-valuation-brief",
        "--workers",
        "--workstation",
        "--write-token-env",
    }
)
PROXY_ENV_KEYS: tuple[str, ...] = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)
SCRUBBED_ENV_KEYS: tuple[str, ...] = (
    "FMP_API_KEY",
    "DEEPSEEK_API_KEY",
    "MASSIVE_API_KEY",
    "POLYGON_API_KEY",
    "FRED_API_KEY",
    "SEC_USER_AGENT",
    "TB_WRITE_TOKEN",
    "TB_ACTOR",
    "TB_ACTOR_ID",
    "TB_OOS_PEEK_POLICY",
    "TRADINGBOARD_API_URL",
    "TB_ENABLE_YAHOO_ESTIMATES",
    "LONGBRIDGE",
)


def _validate_run_id(run_id: str) -> str:
    if not run_id or ".." in run_id or RUN_ID_RE.fullmatch(run_id) is None:
        raise ValueError(
            f"invalid --run-id {run_id!r}: must match ^[A-Za-z0-9][A-Za-z0-9._-]{{0,63}}$ "
            "without '..'"
        )
    else:
        return run_id


def _samefile_safe(left: Path, right: Path) -> bool:
    try:
        return left.exists() and right.exists() and os.path.samefile(left, right)
    except OSError:
        return False


def _assert_isolated_db_path(raw_path: str | Path) -> Path:
    raw_text = str(raw_path)
    stripped = raw_text.strip()
    if not stripped:
        raise ValueError("empty --db path is not allowed")
    else:
        pass
    raw_p = Path(raw_text)
    expanded_p = Path(stripped).expanduser()
    resolved_for_tb = raw_p.resolve() if raw_p.is_absolute() else (BACKEND_DIR / raw_p).resolve()

    candidates: list[Path] = []
    for p in (raw_p, expanded_p):
        if p.is_absolute():
            candidates.append(p.resolve())
        else:
            candidates.extend(
                [
                    (BACKEND_DIR / p).resolve(),
                    p.resolve(),
                    (REPO_ROOT / p).resolve(),
                ]
            )

    data_parts = tuple(part.casefold() for part in DATA_DIR.parts)
    prod_name_cf = PROD_DB_NAME.casefold()
    prod_db_path = DATA_DIR / PROD_DB_NAME
    for cand in candidates:
        cand_parts = tuple(part.casefold() for part in cand.parts)
        in_data_dir = cand_parts[: len(data_parts)] == data_parts
        name_cf = cand.name.casefold()
        is_prod_name = name_cf == prod_name_cf or name_cf.startswith(f"{prod_name_cf}-")
        same_as_prod = _samefile_safe(cand, prod_db_path)
        same_dir_ancestor = any(_samefile_safe(anc, DATA_DIR) for anc in (cand, *cand.parents))
        if in_data_dir or is_prod_name or same_as_prod or same_dir_ancestor:
            raise ValueError(
                f"refused non-isolated database path {raw_text!r}: "
                "verify-tradingboard never touches data/ or tradingboard.sqlite"
            )
        else:
            pass
    return resolved_for_tb


def _extract_db_args(tb_args: list[str]) -> tuple[list[Path], bool]:
    """Validate every path-bearing CLI option against isolation rules and reject abbreviations."""
    digested_paths: list[Path] = []
    has_db = False
    i = 0
    while i < len(tb_args):
        tok = tb_args[i]
        if tok == "--":
            raise ValueError("embedded '--' separator is not allowed in tb arguments")
        else:
            pass
        opt, has_eq, inline_val = tok.partition("=")
        if opt in PATH_OPTIONS:
            if has_eq:
                raw_val = inline_val
                step = 1
            else:
                if i + 1 >= len(tb_args):
                    raise ValueError(f"{opt} requires a path argument")
                else:
                    pass
                raw_val = tb_args[i + 1]
                step = 2
            resolved = _assert_isolated_db_path(raw_val)
            if opt == "--db":
                has_db = True
            else:
                pass
            if opt in DIGESTED_PATH_OPTIONS:
                digested_paths.append(resolved)
            else:
                pass
            i += step
        elif (
            opt.startswith("--")
            and len(opt) >= 3
            and opt not in KNOWN_FULL_FLAGS
            and any(flag.startswith(opt) for flag in PATH_OPTIONS)
        ):
            raise ValueError(
                f"abbreviated path option {opt!r} is not allowed; pass the full option name"
            )
        else:
            i += 1
    return digested_paths, has_db


def _assert_isolated_base_url(raw_url: str, *, expected_url: str | None = None) -> str:
    text = raw_url.strip()
    if not text:
        raise ValueError("empty --base URL is not allowed")
    else:
        pass
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"refused --base URL {raw_url!r}: scheme must be http or https")
    else:
        pass
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"refused --base URL {raw_url!r}: embedded credentials are not allowed")
    else:
        pass
    if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError(
            f"refused non-loopback --base URL {raw_url!r}: "
            "verify-tradingboard only targets an isolated local loopback server"
        )
    else:
        pass
    port = parsed.port
    if port is None or port == RESERVED_PORT:
        raise ValueError(
            f"refused --base URL {raw_url!r}: must specify an explicit isolated port != "
            f"{RESERVED_PORT}"
        )
    else:
        pass
    if expected_url is not None:
        exp = urllib.parse.urlparse(expected_url.strip())
        if (parsed.scheme, parsed.hostname, port) != (
            exp.scheme,
            exp.hostname,
            exp.port,
        ):
            raise ValueError(
                f"refused --base URL {raw_url!r}: must match this run's isolated instance "
                f"{expected_url!r}"
            )
        else:
            pass
    else:
        pass
    return text


GLOBAL_FLAG_NO_VALUE: frozenset[str] = frozenset({"--json", "--compact", "--dry-run", "--help"})
GLOBAL_FLAG_WITH_VALUE: frozenset[str] = frozenset(
    {"--format", "--db", "--api", "--write-token-env", "--actor", "--actor-id"}
)


def _extract_cli_subcommand(tb_args: list[str]) -> tuple[str | None, str | None]:
    """Extract `(command, subcommand)` skipping any leading global flags and their values."""
    positionals: list[str] = []
    i = 0
    while i < len(tb_args) and len(positionals) < 2:
        tok = tb_args[i]
        if tok == "--":
            raise ValueError("embedded '--' separator is not allowed in tb arguments")
        else:
            pass
        if tok.startswith("--"):
            opt, has_eq, _ = tok.partition("=")
            if has_eq or opt in GLOBAL_FLAG_NO_VALUE:
                i += 1
            elif opt in GLOBAL_FLAG_WITH_VALUE:
                i += 2
            else:
                i += 1
        elif tok.startswith("-") and tok != "-":
            i += 1
        else:
            positionals.append(tok)
            i += 1
    first = positionals[0] if len(positionals) >= 1 else None
    second = positionals[1] if len(positionals) >= 2 else None
    return first, second


def _extract_url_args(tb_args: list[str], *, expected_url: str) -> tuple[bool, bool]:
    """Validate every `--base` and `--api` option (plus abbreviations) against `expected_url`.

    Returns `(has_base, has_api)`.
    """
    has_base = False
    has_api = False
    i = 0
    while i < len(tb_args):
        tok = tb_args[i]
        if tok == "--":
            raise ValueError("embedded '--' separator is not allowed in tb arguments")
        else:
            pass
        opt, has_eq, inline_val = tok.partition("=")
        if opt in ("--base", "--api"):
            if opt == "--base":
                has_base = True
            else:
                has_api = True
            if has_eq:
                raw_val = inline_val
                step = 1
            else:
                if i + 1 >= len(tb_args):
                    raise ValueError(f"{opt} requires a URL argument")
                else:
                    pass
                raw_val = tb_args[i + 1]
                step = 2
            _assert_isolated_base_url(raw_val, expected_url=expected_url)
            i += step
        elif (
            opt.startswith("--")
            and len(opt) >= 3
            and opt not in KNOWN_FULL_FLAGS
            and ("--base".startswith(opt) or "--api".startswith(opt))
        ):
            matched_flag = "--base" if "--base".startswith(opt) else "--api"
            raise ValueError(
                f"abbreviated {matched_flag} option {opt!r} is not allowed; "
                f"pass explicit {matched_flag}"
            )
        else:
            i += 1
    return has_base, has_api


def _extract_base_args(tb_args: list[str], *, expected_url: str) -> bool:
    """Validate every `--base` / `--api` option against `expected_url` and return `has_base`."""
    has_base, _ = _extract_url_args(tb_args, expected_url=expected_url)
    return has_base


def _prepare_cli_args(
    raw_tb_args: list[str],
    *,
    db_path: Path,
    isolated_url: str,
) -> tuple[list[str], list[Path]]:
    """Validate isolation guards unconditionally and inject isolated `--base` / `--db` as needed."""
    tb_args = list(raw_tb_args)
    if tb_args and tb_args[0] == "--":
        tb_args = tb_args[1:]
    else:
        pass
    validated_url = _assert_isolated_base_url(isolated_url)
    override_dbs, has_db_flag = _extract_db_args(tb_args)
    has_base, has_api = _extract_url_args(tb_args, expected_url=validated_url)
    cmd_first, cmd_second = _extract_cli_subcommand(tb_args)
    is_legacy_check = cmd_first == "legacy" and cmd_second == "check"
    is_warm = cmd_first == "warm"
    is_schema = cmd_first == "schema"
    if is_warm and not has_base:
        tb_args = [*tb_args, "--base", validated_url]
    else:
        pass
    uses_isolated_db = (
        not has_db_flag and not has_api and not is_legacy_check and not is_warm and not is_schema
    )
    if uses_isolated_db:
        tb_args = [*tb_args, "--db", str(db_path)]
    else:
        pass
    return tb_args, override_dbs


def _isolated_env(db_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    for key in PROXY_ENV_KEYS:
        env.pop(key, None)
    for key in list(env):
        if key.startswith("LONGBRIDGE"):
            env.pop(key, None)
        else:
            pass
    for key in SCRUBBED_ENV_KEYS:
        env[key] = ""
    env["NO_PROXY"] = "127.0.0.1,localhost,::1"
    env["no_proxy"] = "127.0.0.1,localhost,::1"
    env["TRADINGBOARD_DB"] = str(db_path)
    env["TRADINGBOARD_LEGACY_DIR"] = str(db_path.parent / "absent-legacy")
    env["TRADINGBOARD_LEGACY_PANEL"] = ""
    env["TRADINGBOARD_LEGACY_WORKSTATION"] = ""
    return env


def _state_dir(run_id: str) -> Path:
    return Path(f"{STATE_PREFIX}{_validate_run_id(run_id)}")


def _state_file(run_id: str) -> Path:
    return _state_dir(run_id) / "state.json"


def _default_evidence_dir(run_id: str) -> Path:
    return Path(f"{EVIDENCE_PREFIX}{_validate_run_id(run_id)}")


def _git_head_short() -> str:
    res = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode == 0:
        return res.stdout.strip()
    else:
        return "unknown"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _db_state_digest(db_path: Path) -> str:
    """Hash both the main SQLite file and any accompanying `-wal` file."""
    h = hashlib.sha256()
    h.update(b"main:")
    with db_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    wal_path = Path(f"{db_path}-wal")
    if wal_path.is_file():
        h.update(b"\0wal:")
        with wal_path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
    else:
        h.update(b"\0no-wal")
    return h.hexdigest()


def _pick_free_port() -> int:
    for _ in range(20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port != RESERVED_PORT:
            return port
        else:
            pass
    raise RuntimeError("unable to allocate an isolated local port")


def _reap_if_child(pid: int) -> None:
    with contextlib.suppress(ChildProcessError, OSError):
        os.waitpid(pid, os.WNOHANG)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    else:
        pass
    _reap_if_child(pid)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    else:
        return True


def _http_request(
    url: str,
    *,
    method: str = "GET",
    json_body: dict[str, Any] | list[Any] | None = None,
    timeout: float = 5.0,
) -> tuple[int, bytes, str]:
    data: bytes | None = None
    headers: dict[str, str] = {}
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    else:
        pass
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "")
            return int(resp.status), resp.read(), ctype
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read(), exc.headers.get("Content-Type", "")


def _http_get(url: str, timeout: float = 5.0) -> tuple[int, bytes, str]:
    return _http_request(url, method="GET", timeout=timeout)


def _business_days(end_day: date, count: int) -> list[str]:
    days: list[str] = []
    cur = end_day
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    days.reverse()
    return days


def _synth_bars(days: list[str], base: float, drift: float, amp: float, phase: float, vol: float):
    from app.domain.bars import Bar

    bars = []
    n = len(days)
    for i, day in enumerate(days):
        trend = base * (1.0 + drift * (i / max(1, n - 1)))
        wave = 1.0 + amp * math.sin(i / 14.0 + phase)
        close = round(max(1.0, trend * wave), 4)
        open_p = round(max(1.0, close * (1.0 - 0.002 * math.cos(i + phase))), 4)
        high = round(max(open_p, close) * 1.008, 4)
        low = round(min(open_p, close) * 0.992, 4)
        v = None if vol <= 0 else round(vol * (1.0 + 0.15 * math.sin(i / 5.0 + phase)), 1)
        bars.append(Bar(day, open_p, high, low, close, v))
    return bars


def _synthetic_valuation_fundamentals(
    *,
    sector: str,
    industry: str,
    eps_fy: tuple[float, float],
    gm_start: float,
    gm_end: float,
    nm_start: float,
    nm_end: float,
    equity: float,
    end_day: date,
) -> dict[str, Any]:
    q_count = 20
    q_dates = [end_day - timedelta(days=91 * (q_count - 1 - i)) for i in range(q_count)]
    inc: list[dict[str, Any]] = []
    cf: list[dict[str, Any]] = []
    bs: list[dict[str, Any]] = []
    for i, d in enumerate(q_dates):
        frac = i / max(1, q_count - 1)
        rev = 20e9 + 5e9 * frac
        gm = gm_start + (gm_end - gm_start) * frac
        nm = nm_start + (nm_end - nm_start) * frac
        ni = rev * nm
        filing_day = (d + timedelta(days=20)).isoformat()
        inc.append(
            {
                "date": d.isoformat(),
                "filingDate": filing_day,
                "period": f"Q{(i % 4) + 1}",
                "reportedCurrency": "USD",
                "revenue": rev,
                "grossProfit": rev * gm,
                "netIncome": ni,
                "ebitda": rev * (nm + 0.08),
                "epsDiluted": ni / 1e9,
                "weightedAverageShsOutDil": 1e9,
            }
        )
        cf.append(
            {
                "date": d.isoformat(),
                "filingDate": filing_day,
                "reportedCurrency": "USD",
                "operatingCashFlow": max(ni * 1.05, 1.5e9),
                "freeCashFlow": max(ni * 0.85, 1.0e9),
                "stockBasedCompensation": 0.4e9,
                "capitalExpenditure": -1.0e9,
            }
        )
        bs.append(
            {
                "date": d.isoformat(),
                "filingDate": filing_day,
                "reportedCurrency": "USD",
                "totalStockholdersEquity": equity,
                "netReceivables": rev * 0.12,
                "cashAndShortTermInvestments": 15e9,
                "totalDebt": 10e9,
                "netDebt": -5e9,
            }
        )
    fy1_end = date(end_day.year + 1, 3, 31).isoformat()
    fy2_end = date(end_day.year + 2, 3, 31).isoformat()
    return {
        "profile": [
            {
                "companyName": f"{industry} Synthetic Corp",
                "sector": sector,
                "industry": industry,
                "currency": "USD",
                "beta": 1.05,
                "price": 120.0,
                "marketCap": 120e9,
                "isAdr": False,
            }
        ],
        "income_quarter": inc,
        "cashflow_quarter": cf,
        "balance_quarter": bs,
        "estimates": [
            {
                "date": fy1_end,
                "epsAvg": eps_fy[0],
                "revenueAvg": 100e9,
                "numAnalystsEps": 20,
            },
            {
                "date": fy2_end,
                "epsAvg": eps_fy[1],
                "revenueAvg": 115e9,
                "numAnalystsEps": 18,
            },
        ],
        "price_target": [{"targetLow": 100.0, "targetMedian": 135.0, "targetHigh": 170.0}],
    }


def _seed_synthetic_db(db_path: Path) -> str:
    """Populate a deterministic, 100% synthetic disposable SQLite database."""
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    else:
        pass

    from app.actions.watchlist import ensure_fixed
    from app.data import cftc, fmp, longbridge, store
    from app.db import connect
    from app.domain import strategy_spec as sp
    from app.screens import strategies as strategies_screen
    from app.universe import (
        BASKET_MEMBERS,
        CORE_INDEX_FLOW_ETFS,
        INDEX,
        SECTOR_ETFS,
        TRACKED,
    )

    end_day = date(2026, 11, 27)
    days = _business_days(end_day, 280)
    strat_days = _business_days(end_day, 2000)
    as_of = days[-1]
    now = datetime(2026, 11, 28, 0, 0, tzinfo=UTC)
    stamp = now.isoformat(timespec="seconds")

    if db_path.exists():
        db_path.unlink()
    else:
        pass
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        ensure_fixed(conn, now)

        fixed_profiles: dict[str, tuple[float, float, float, float]] = {
            "SPX": (5200.0, 0.16, 0.015, 0.0),
            "NDX": (18200.0, 0.22, 0.02, 0.0),
            "DJI": (40500.0, 0.11, 0.012, 0.0),
            "RUT": (2100.0, 0.10, 0.025, 0.0),
            "VIX": (14.5, -0.05, 0.08, 0.0),
            "MOVE": (94.0, -0.04, 0.05, 0.0),
            "DXY": (103.5, 0.01, 0.015, 0.0),
            "US3M": (4.45, -0.04, 0.02, 0.0),
            "US10Y": (4.20, 0.02, 0.03, 0.0),
            "US30Y": (4.45, 0.02, 0.025, 0.0),
            "GOLD": (2500.0, 0.18, 0.02, 100000.0),
            "SILVER": (30.0, 0.20, 0.03, 50000.0),
            "COPPER": (4.3, 0.12, 0.025, 40000.0),
            "WTI": (72.0, -0.03, 0.04, 200000.0),
            "USDJPY": (151.0, 0.01, 0.01, 0.0),
            "USDTWD": (32.1, 0.01, 0.008, 0.0),
            "SPY": (520.0, 0.16, 0.015, 65_000_000.0),
            "QQQ": (450.0, 0.22, 0.02, 42_000_000.0),
            "IWM": (205.0, 0.10, 0.025, 28_000_000.0),
            "RSP": (165.0, 0.13, 0.015, 8_000_000.0),
            "HYG": (78.5, 0.04, 0.008, 22_000_000.0),
            "IEF": (95.0, 0.01, 0.009, 9_000_000.0),
            "TLT": (91.0, -0.02, 0.015, 18_000_000.0),
        }
        fixed_syms = [s for s, _, _ in INDEX] + [s for s, _, _ in TRACKED]
        for idx, sym in enumerate(fixed_syms):
            base, drift, amp, vol = fixed_profiles.get(
                sym,
                (100.0 + (idx % 9) * 18.0, 0.06 + (idx % 7) * 0.035, 0.02, 6_500_000.0),
            )
            if sym == "SPY":
                # Phase 3.30 finishes near a local peak above 50DMA so the seeded total-return
                # strategy is active (`active_full`) with a live `atr_trail` reference_stop.
                bars = _synth_bars(strat_days, 310.0, 0.92, 0.045, phase=3.3, vol=vol)
            else:
                bars = _synth_bars(days, base, drift, amp, phase=idx * 0.4, vol=vol)
            store.upsert_bars(conn, sym, bars, "synthetic", stamp)
            store.mark_full_history(conn, sym, stamp)

        # Synthetic total-return dividends + contiguous coverage for SPY (v3.3 strategies).
        spy_divs = [
            (day, round(1.35 + 0.02 * (i // 63), 4))
            for i, day in enumerate(strat_days)
            if i > 0 and i % 63 == 0
        ]
        store.replace_dividends(
            conn,
            "SPY",
            strat_days[0],
            as_of,
            spy_divs,
            "synthetic",
            stamp,
        )

        spx_path = BACKEND_DIR / "app" / "data" / "spx_members.json"
        spx_loaded = json.loads(spx_path.read_text()) if spx_path.is_file() else []
        equity_pool: list[str] = []
        seen_eq: set[str] = set(fixed_syms)
        for sym in spx_loaded[:36]:
            if isinstance(sym, str) and sym not in seen_eq:
                seen_eq.add(sym)
                equity_pool.append(sym)
            else:
                pass
        for members in BASKET_MEMBERS.values():
            for sym in members[:2]:
                if sym not in seen_eq:
                    seen_eq.add(sym)
                    equity_pool.append(sym)
                else:
                    pass

        for idx, sym in enumerate(equity_pool):
            store.ensure_instrument(conn, sym, "stock", f"SYNTH_{idx + 1:02d}")
            drift = 0.05 + (idx % 12) * 0.04
            bars = _synth_bars(
                days,
                base=60.0 + (idx % 10) * 22.0,
                drift=drift,
                amp=0.025,
                phase=idx * 0.55,
                vol=3_200_000.0,
            )
            store.upsert_bars(conn, sym, bars, "synthetic", stamp)
            store.mark_full_history(conn, sym, stamp)

        # Synthetic stateless valuation watchlist archetypes (Page 6 /valuation + tb valuation).
        val_days = _business_days(end_day, 550)
        val_archetypes = (
            (
                "STOCK_GROWTH",
                "STOCK_GROWTH Corp",
                _synth_bars(val_days, 105.0, 0.18, 0.015, phase=0.2, vol=4_000_000.0),
                _synthetic_valuation_fundamentals(
                    sector="Technology",
                    industry="Consumer Electronics",
                    eps_fy=(6.0, 7.0),
                    gm_start=0.44,
                    gm_end=0.46,
                    nm_start=0.20,
                    nm_end=0.22,
                    equity=40e9,
                    end_day=end_day,
                ),
            ),
            (
                "STOCK_CYCLE",
                "STOCK_CYCLE Corp",
                _synth_bars(val_days, 70.0, 0.55, 0.01, phase=0.7, vol=5_000_000.0),
                _synthetic_valuation_fundamentals(
                    sector="Technology",
                    industry="Semiconductor Memory",
                    eps_fy=(35.0, 22.0),
                    gm_start=0.20,
                    gm_end=0.62,
                    nm_start=0.03,
                    nm_end=0.42,
                    equity=30e9,
                    end_day=end_day,
                ),
            ),
        )
        fy1_end = date(end_day.year + 1, 3, 31).isoformat()
        for sym, name, bars, payload in val_archetypes:
            store.upsert_instrument(conn, sym, "stock", name)
            store.insert_watchlist(conn, sym, "watch", False, stamp)
            store.upsert_bars(conn, sym, bars, "synthetic", stamp)
            store.mark_full_history(conn, sym, stamp)
            store.replace_fundamentals(conn, sym, payload, stamp)
        for offset_days, eps_val, rev_val in (
            (95, 5.4, 95e9),
            (32, 5.7, 98e9),
            (0, 6.0, 100e9),
        ):
            snap_day = (end_day - timedelta(days=offset_days)).isoformat() if offset_days else as_of
            store.upsert_estimate_snapshots(
                conn,
                "STOCK_GROWTH",
                snap_day,
                [
                    {
                        "date": fy1_end,
                        "epsAvg": eps_val,
                        "revenueAvg": rev_val,
                        "numAnalystsEps": 20,
                    }
                ],
                stamp,
            )

        fred_profiles = {
            "VIX3M": (17.2, -0.02, 0.04),
            "HY_OAS": (3.15, -0.03, 0.03),
            "US2Y": (4.05, -0.02, 0.02),
            "REAL10Y": (1.85, 0.01, 0.02),
            "SOFR": (4.55, -0.02, 0.01),
        }
        for key, (base, drift, amp) in fred_profiles.items():
            pts = [
                (
                    day,
                    round(
                        base * (1.0 + drift * (i / len(days))) * (1.0 + amp * math.sin(i / 18)),
                        3,
                    ),
                )
                for i, day in enumerate(days)
            ]
            store.upsert_series(conn, key, pts, "fred", stamp)
        nfci_pts = [
            (day, round(-0.35 + 0.05 * math.sin(i / 5.0), 3))
            for i, day in enumerate(days)
            if i % 5 == 4
        ]
        store.upsert_series(conn, "NFCI", nfci_pts, "fred", stamp)
        us3m_pts = [
            (
                day,
                round(
                    4.25 * (1.0 + 0.08 * math.sin(i / 120.0)),
                    3,
                ),
            )
            for i, day in enumerate(strat_days)
        ]
        store.upsert_series(conn, "US3M", us3m_pts, "fred", stamp)

        # CBOE official IV curve series (Page 3 /volatility + TB-P4 events).
        cboe_profiles = {
            "CBOE_VIX9D": (13.4, -0.04, 0.09),
            "CBOE_VIX": (14.5, -0.05, 0.08),
            "CBOE_VIX3M": (17.2, -0.02, 0.04),
            "CBOE_VIX6M": (19.0, -0.01, 0.03),
            "CBOE_VXN": (18.8, -0.03, 0.06),
            "CBOE_SKEW": (141.0, 0.02, 0.03),
        }
        for key, (base, drift, amp) in cboe_profiles.items():
            pts = [
                (
                    day,
                    round(
                        base * (1.0 + drift * (i / len(days))) * (1.0 + amp * math.sin(i / 15)),
                        3,
                    ),
                )
                for i, day in enumerate(days)
            ]
            store.upsert_series(conn, key, pts, "cboe", stamp)

        # CFTC COT weekly institutional positioning (Page 4 /sectors + Page 1 payload).
        cot_dates = [day for i, day in enumerate(days) if i % 5 == 1]
        for idx, sym in enumerate(cftc.CONTRACTS):
            reports = [
                fmp.CotReport(
                    date=day,
                    long=float(120_000 + (i + idx) * 900),
                    short=float(100_000 + (i % 7) * 1_100),
                )
                for i, day in enumerate(cot_dates)
            ]
            store.upsert_cot(conn, sym, reports, stamp)

        flow_syms = list(dict.fromkeys([*SECTOR_ETFS, *CORE_INDEX_FLOW_ETFS]))
        for idx, etf in enumerate(flow_syms):
            flow = longbridge.Flow(
                date=as_of,
                large_in=float(90_000_000 + idx * 1_500_000),
                large_out=float(75_000_000 + (idx % 5) * 1_000_000),
                medium_in=30_000_000.0,
                medium_out=28_000_000.0,
                small_in=15_000_000.0,
                small_out=14_000_000.0,
            )
            store.upsert_flow(conn, etf, flow, stamp)

        for etf_idx, etf in enumerate(("XLK", "XLF", "SMH")):
            chunk = equity_pool[etf_idx * 5 : etf_idx * 5 + 5]
            holdings = [
                fmp.Holding(asset=s, name=f"SYNTH_{i}", weight=10.0 - i, as_of=as_of)
                for i, s in enumerate(chunk)
            ]
            store.replace_holdings(conn, etf, holdings, stamp)

        blackout_day = (end_day + timedelta(days=7)).isoformat()
        future_day = (end_day + timedelta(days=30)).isoformat()
        store.replace_earnings(
            conn,
            [
                ("STOCK_GROWTH", blackout_day),
                *((sym, future_day) for sym in equity_pool[:10]),
            ],
            stamp,
        )

        # Pre-seed 1 synthetic declarative strategy (v3.3 strategy/1: TR + US3M + atr_trail).
        seeded_spec_raw: dict[str, Any] = {
            "schema_version": "strategy/1",
            "name": "合成 SPY 50日均线全收益择时",
            "description": "隔离合成库验证策略（total_return + US3M + 原始价 atr_trail）",
            "category": "trend_following",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": ["SPY"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "SPY",
                    "window": 50,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "hysteresis": {"persist_days": 2, "min_hold_days": 5, "cooldown_days": 0},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {
                "mode": "atr_trail",
                "atr_window": 14,
                "k_atr": 3.0,
                "reentry_policy": "signal_on_after_cooldown",
            },
            "execution": {
                "fill_convention": "next_open",
                "cash_yield": "US3M",
                "commission_bps": 1.0,
                "spread_bps": 2.0,
                "slippage_bps": 3.0,
            },
        }
        seeded_spec = sp.parse_strategy_spec(seeded_spec_raw)
        store.create_strategy_version(
            conn,
            key="synth_spy_sma50_tr",
            spec_hash=seeded_spec.spec_hash(),
            definition_json=json.dumps(
                strategies_screen.spec_to_full_dict(seeded_spec),
                ensure_ascii=False,
            ),
            created_at=stamp,
            status="draft",
        )
        conn.commit()
    finally:
        conn.close()
    return as_of


def _load_state(run_id: str) -> dict[str, Any]:
    path = _state_file(run_id)
    if not path.is_file():
        raise RuntimeError(f"no active verification instance for run-id={run_id} ({path} missing)")
    else:
        return json.loads(path.read_text())


def cmd_launch(args: argparse.Namespace) -> int:
    run_id: str = args.run_id
    port: int = args.port if args.port else _pick_free_port()
    if port == RESERVED_PORT:
        print(
            f"error: port {RESERVED_PORT} is reserved for the live TradingBoard instance; "
            "pick an isolated port",
            file=sys.stderr,
        )
        return 1
    else:
        pass

    sdir = _state_dir(run_id)
    edir = Path(args.evidence_dir).resolve() if args.evidence_dir else _default_evidence_dir(run_id)
    if edir == sdir.resolve() or sdir.resolve() in edir.parents:
        print(
            "error: --evidence-dir must be outside the disposable state dir so proof survives "
            "cleanup",
            file=sys.stderr,
        )
        return 1
    else:
        pass

    if _state_file(run_id).is_file():
        prev = _load_state(run_id)
        if _pid_alive(int(prev["pid"])):
            print(
                f"error: run-id={run_id} is already running on pid={prev['pid']} "
                f"port={prev['port']}; run cleanup first",
                file=sys.stderr,
            )
            return 1
        else:
            pass
    else:
        pass

    if args.rebuild or not FRONTEND_INDEX.is_file():
        res = subprocess.run(["npm", "run", "build"], cwd=str(FRONTEND_DIR), check=False)
        if res.returncode != 0:
            print("error: frontend build failed", file=sys.stderr)
            return res.returncode
        else:
            pass
    else:
        pass

    sdir.mkdir(parents=True, exist_ok=True)
    edir.mkdir(parents=True, exist_ok=True)
    db_path = sdir / "verify.sqlite"
    as_of = _seed_synthetic_db(db_path)
    log_path = sdir / "server.log"

    env = _isolated_env(db_path)

    log_fh = log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    log_fh.close()

    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 20.0
    ready = False
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        else:
            pass
        try:
            code, _, _ = _http_get(f"{url}/api/screens/market", timeout=2.0)
            if code == 200:
                ready = True
                break
            else:
                pass
        except OSError:
            pass
        time.sleep(0.25)

    if not ready:
        with contextlib.suppress(OSError):
            os.kill(proc.pid, signal.SIGTERM)
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
        print(
            f"error: isolated server failed to become ready on {url}\n{tail}",
            file=sys.stderr,
        )
        shutil.rmtree(sdir, ignore_errors=True)
        return 1
    else:
        pass

    state = {
        "run_id": run_id,
        "pid": proc.pid,
        "port": port,
        "url": url,
        "db_path": str(db_path),
        "evidence_dir": str(edir),
        "log_path": str(log_path),
        "as_of": as_of,
        "git_head": _git_head_short(),
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    _state_file(run_id).write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(state, indent=2))
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    try:
        state = _load_state(args.run_id)
    except RuntimeError as exc:
        print(f"doctor FAIL: {exc}", file=sys.stderr)
        return 1

    pid = int(state["pid"])
    port = int(state["port"])
    url = str(state["url"])
    db_path = str(state["db_path"])
    try:
        _assert_isolated_base_url(url)
        url_isolated = urllib.parse.urlparse(url).port == port
    except ValueError:
        url_isolated = False
    try:
        resolved_db = _assert_isolated_db_path(db_path)
        run_state_root = _state_dir(args.run_id).resolve()
        db_isolated = resolved_db.is_relative_to(run_state_root) and resolved_db.is_file()
    except ValueError:
        db_isolated = False
    checks: dict[str, Any] = {
        "run_id": args.run_id,
        "pid": pid,
        "pid_alive": _pid_alive(pid),
        "port": port,
        "port_isolated": port != RESERVED_PORT and url_isolated,
        "db_isolated": db_isolated,
        "launched_git_head": state.get("git_head"),
        "current_git_head": _git_head_short(),
        "endpoints": {},
    }
    ok = bool(checks["pid_alive"] and checks["port_isolated"] and checks["db_isolated"])
    if not checks["port_isolated"]:
        checks["healthy"] = False
        print(json.dumps(checks, indent=2))
        return 1
    else:
        pass
    for ep in (
        "/",
        "/openapi.json",
        "/api/status",
        "/api/status/stale",
        "/api/screens/market",
        "/api/screens/breadth",
        "/api/screens/volatility",
        "/api/screens/sectors",
        "/api/screens/momentum",
        "/api/screens/valuation",
        "/api/valuation/dossiers",
        "/api/events",
        "/api/events/radar",
        "/api/events/trials",
        "/api/strategies",
        "/api/strategies/trials",
        "/api/strategies/1/signal",
    ):
        try:
            code, body, _ = _http_get(f"{url}{ep}", timeout=5.0)
            detail: dict[str, Any] = {"status": code, "bytes": len(body)}
            if ep == "/openapi.json" and code == 200:
                spec = json.loads(body.decode("utf-8"))
                detail["title"] = spec.get("info", {}).get("title")
                ok = ok and detail["title"] == "tradingboard"
            elif ep == "/api/status" and code == 200:
                status_obj = json.loads(body.decode("utf-8"))
                detail["as_of"] = status_obj.get("as_of")
                ok = ok and "freshness" in status_obj
            elif ep == "/api/events" and code == 200:
                ev_obj = json.loads(body.decode("utf-8"))
                detail["events_version"] = ev_obj.get("events_version")
                ok = ok and detail["events_version"] == "v2.1"
            elif ep == "/api/events/radar" and code == 200:
                rd_obj = json.loads(body.decode("utf-8"))
                detail["events_version"] = rd_obj.get("events_version")
                detail["chain_valid"] = rd_obj.get("chain_valid")
                ok = (
                    ok
                    and detail["events_version"] == "v2.1"
                    and detail["chain_valid"] is True
                    and "confluence" in rd_obj
                )
            elif ep == "/api/events/trials" and code == 200:
                tr_obj = json.loads(body.decode("utf-8"))
                detail["events_version"] = tr_obj.get("events_version")
                detail["chain_valid"] = tr_obj.get("chain_valid")
                ok = ok and detail["events_version"] == "v2.1" and detail["chain_valid"] is True
            elif ep == "/api/strategies" and code == 200:
                st_obj = json.loads(body.decode("utf-8"))
                detail["engine_version"] = st_obj.get("engine_version")
                detail["protocol_version"] = st_obj.get("protocol_version")
                detail["chain_valid"] = st_obj.get("chain_valid")
                detail["count"] = len(st_obj.get("items", []))
                ok = (
                    ok
                    and detail["engine_version"] == "strategy-v1.0"
                    and detail["protocol_version"]
                    in ("strategy-proto-v1.0", "strategy-proto-v1.1", "strategy-proto-v1.2")
                    and detail["chain_valid"] is True
                    and detail["count"] >= 1
                )
            elif ep == "/api/strategies/trials" and code == 200:
                str_obj = json.loads(body.decode("utf-8"))
                detail["engine_version"] = str_obj.get("engine_version")
                detail["protocol_version"] = str_obj.get("protocol_version")
                detail["chain_valid"] = str_obj.get("chain_valid")
                ok = (
                    ok
                    and detail["engine_version"] == "strategy-v1.0"
                    and detail["protocol_version"]
                    in ("strategy-proto-v1.0", "strategy-proto-v1.1", "strategy-proto-v1.2")
                    and detail["chain_valid"] is True
                )
            elif ep == "/api/strategies/1/signal" and code == 200:
                sig_obj = json.loads(body.decode("utf-8"))
                detail["schema_version"] = sig_obj.get("schema_version")
                detail["complete"] = sig_obj.get("complete")
                detail["return_basis"] = sig_obj.get("return_basis")
                ok = (
                    ok
                    and detail["schema_version"] == "target_exposure/1"
                    and detail["complete"] is True
                    and detail["return_basis"] == "total_return"
                )
            else:
                ok = ok and code == 200
            checks["endpoints"][ep] = detail
        except OSError as exc:
            checks["endpoints"][ep] = {"status": 0, "error": str(exc)}
            ok = False

    checks["healthy"] = ok
    print(json.dumps(checks, indent=2))
    return 0 if ok else 1


def cmd_http(args: argparse.Namespace) -> int:
    state = _load_state(args.run_id)
    port = int(state["port"])
    if port == RESERVED_PORT:
        raise ValueError(f"refused HTTP request against reserved port {RESERVED_PORT}")
    else:
        pass
    base_url = _assert_isolated_base_url(str(state["url"])).rstrip("/")
    if urllib.parse.urlparse(base_url).port != port:
        raise ValueError(f"state url port mismatch: url={base_url!r}, port={port}")
    else:
        pass
    path = args.path if args.path.startswith("/") else f"/{args.path}"
    url = _assert_isolated_base_url(f"{base_url}{path}")
    method = str(getattr(args, "method", "GET")).upper()
    raw_json: str = getattr(args, "json_body", "") or ""
    body_obj: dict[str, Any] | list[Any] | None = None
    if raw_json:
        if raw_json.startswith("@"):
            body_obj = json.loads(Path(raw_json[1:]).read_text(encoding="utf-8"))
        else:
            body_obj = json.loads(raw_json)
    else:
        pass
    expect_status = int(getattr(args, "expect_status", 200))
    code, body, ctype = _http_request(url, method=method, json_body=body_obj, timeout=10.0)
    if args.save:
        ext = "json" if "json" in ctype else "html"
        out_path = Path(state["evidence_dir"]) / "http" / f"{args.save}.{ext}"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(body)
    else:
        pass
    summary = {
        "method": method,
        "url": url,
        "status": code,
        "expected_status": expect_status,
        "bytes": len(body),
        "content_type": ctype,
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if code == expect_status else 1


def cmd_cli(args: argparse.Namespace) -> int:
    state = _load_state(args.run_id)
    db_path = _assert_isolated_db_path(state["db_path"])
    tb_args, override_dbs = _prepare_cli_args(
        list(args.tb_args),
        db_path=db_path,
        isolated_url=str(state["url"]),
    )

    before_file_sha = _sha256(db_path) if db_path.is_file() else None
    before_sha = _db_state_digest(db_path) if db_path.is_file() else None
    override_before = {p: _db_state_digest(p) for p in override_dbs if p.is_file()}
    override_missing = [p for p in override_dbs if not p.exists()]
    cmd = [sys.executable, "-m", "app.cli", *tb_args]
    res = subprocess.run(
        cmd,
        cwd=str(BACKEND_DIR),
        env=_isolated_env(db_path),
        capture_output=True,
        text=True,
        check=False,
    )
    after_sha = _db_state_digest(db_path) if db_path.is_file() else None
    if before_sha is not None and after_sha != before_sha:
        print("error: CLI mutated the read-only disposable database!", file=sys.stderr)
        return 1
    else:
        pass
    for p, prev_hash in override_before.items():
        if not p.is_file() or _db_state_digest(p) != prev_hash:
            print(f"error: CLI mutated isolated override database {p}!", file=sys.stderr)
            return 1
        else:
            pass
    for p in override_missing:
        if p.exists():
            print(
                f"error: CLI created previously nonexistent override database {p}!",
                file=sys.stderr,
            )
            return 1
        else:
            pass

    if args.save:
        out_path = Path(state["evidence_dir"]) / "cli" / f"{args.save}.txt"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            f"CMD: tb {' '.join(tb_args)}\n"
            f"EXIT: {res.returncode}\n"
            f"DB_FILE_SHA256: {before_file_sha or 'n/a'}\n"
            f"DB_STATE_DIGEST_SHA256: {before_sha or 'n/a'}\n"
            f"--- STDOUT ---\n{res.stdout}\n"
            f"--- STDERR ---\n{res.stderr}\n",
            encoding="utf-8",
        )
    else:
        pass

    if res.stdout:
        sys.stdout.write(res.stdout)
    else:
        pass
    if res.stderr:
        sys.stderr.write(res.stderr)
    else:
        pass
    return res.returncode


def cmd_cleanup(args: argparse.Namespace) -> int:
    sdir = _state_dir(args.run_id)
    sfile = _state_file(args.run_id)
    stopped_pid: int | None = None
    evidence_dir: str | None = None
    if sfile.is_file():
        state = json.loads(sfile.read_text())
        pid = int(state["pid"])
        if pid <= 0:
            raise ValueError(f"invalid pid in state.json: {pid}")
        else:
            pass
        evidence_dir = str(state.get("evidence_dir", ""))
        stopped_pid = pid
        if _pid_alive(pid):
            try:
                os.killpg(pid, signal.SIGTERM)
            except OSError:
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGTERM)
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and _pid_alive(pid):
                time.sleep(0.1)
            if _pid_alive(pid):
                try:
                    os.killpg(pid, signal.SIGKILL)
                except OSError:
                    with contextlib.suppress(OSError):
                        os.kill(pid, signal.SIGKILL)
                kill_deadline = time.monotonic() + 2.0
                while time.monotonic() < kill_deadline and _pid_alive(pid):
                    time.sleep(0.05)
            else:
                pass
        else:
            pass
    else:
        pass

    if sdir.exists():
        shutil.rmtree(sdir)
    else:
        pass

    still_alive = stopped_pid is not None and _pid_alive(stopped_pid)
    result = {
        "run_id": args.run_id,
        "stopped_pid": stopped_pid,
        "pid_still_alive": still_alive,
        "state_dir_removed": not sdir.exists(),
        "evidence_dir_preserved": bool(evidence_dir and Path(evidence_dir).exists()),
        "evidence_dir": evidence_dir,
    }
    print(json.dumps(result, indent=2))
    return 1 if still_alive else 0


def cmd_smoke(args: argparse.Namespace) -> int:
    run_id = args.run_id or f"smoke-{os.getpid()}"
    edir = (
        Path(args.evidence_dir).resolve()
        if args.evidence_dir
        else Path(f"/tmp/tb-verify-smoke-evidence-{os.getpid()}")
    )
    launch_ns = argparse.Namespace(
        run_id=run_id,
        port=args.port,
        evidence_dir=str(edir),
        rebuild=args.rebuild,
    )
    if cmd_launch(launch_ns) != 0:
        return 1
    else:
        pass

    failures: list[str] = []
    try:
        if cmd_doctor(argparse.Namespace(run_id=run_id)) != 0:
            failures.append("doctor failed")
        else:
            pass

        state = _load_state(run_id)
        url = str(state["url"])
        db_path = Path(state["db_path"])
        db_before = _db_state_digest(db_path)

        for route, name in (
            ("/", "spa-root"),
            ("/market", "spa-market"),
            ("/valuation", "spa-valuation"),
            ("/events", "spa-events"),
            ("/events?view=strategies", "spa-events-strategies"),
            ("/overview", "spa-overview-legacy"),
            ("/breadth", "spa-breadth-legacy"),
            ("/volatility", "spa-volatility-legacy"),
            ("/sectors", "spa-sectors-legacy"),
            ("/screener", "spa-screener-legacy"),
            ("/momentum", "spa-momentum-legacy"),
        ):
            code, body, _ = _http_get(f"{url}{route}")
            if code != 200 or b'id="root"' not in body:
                failures.append(f"GET {route} invalid (status={code})")
            else:
                out_p = edir / "http" / f"{name}.html"
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_bytes(body)

        no_as_of_paths = {
            "/api/status/stale",
            "/api/valuation/dossiers",
            "/api/events",
            "/api/events/trials",
            "/api/strategies",
            "/api/strategies/trials",
            "/api/strategies/1/signal",
            "/api/news/briefs",
            "/api/watchlist/triggers",
            "/api/screens/research-inbox",
        }
        http_strategy_signal: dict[str, Any] | None = None
        for api_path, name in (
            ("/api/status", "api-status"),
            ("/api/status/stale", "api-status-stale"),
            ("/api/screens/market", "api-market"),
            ("/api/screens/breadth", "api-breadth"),
            ("/api/screens/volatility", "api-volatility"),
            ("/api/screens/sectors", "api-sectors"),
            ("/api/screens/momentum", "api-momentum"),
            ("/api/screens/valuation", "api-valuation"),
            ("/api/screens/radar", "api-radar"),
            ("/api/screens/search-index", "api-search-index"),
            ("/api/screens/research-inbox", "api-research-inbox"),
            ("/api/news/briefs", "api-news-briefs"),
            ("/api/watchlist/triggers", "api-watchlist-triggers"),
            ("/api/valuation/dossiers", "api-valuation-dossiers"),
            ("/api/events", "api-events"),
            ("/api/events/radar", "api-events-radar"),
            ("/api/events/trials", "api-events-trials"),
            ("/api/strategies", "api-strategies"),
            ("/api/strategies/trials", "api-strategies-trials"),
            ("/api/strategies/1/signal", "api-strategy-signal"),
        ):
            code, body, _ = _http_get(f"{url}{api_path}")
            if code != 200:
                failures.append(f"GET {api_path} status={code}")
                continue
            else:
                pass
            payload = json.loads(body.decode("utf-8"))
            if api_path not in no_as_of_paths and not payload.get("as_of"):
                failures.append(f"GET {api_path} missing as_of")
            else:
                pass
            if api_path == "/api/status":
                if "freshness" not in payload:
                    failures.append("GET /api/status missing freshness")
                else:
                    pass
            elif api_path == "/api/status/stale":
                if not isinstance(payload.get("items"), list):
                    failures.append("GET /api/status/stale missing items list")
                else:
                    pass
            elif api_path == "/api/screens/market":
                env_obj = payload.get("today", {}).get("environment", {})
                if "cash_floor" in env_obj or "tiers_version" in env_obj:
                    failures.append("GET /api/screens/market leaked legacy cash_floor/tiers")
                else:
                    pass
                if "event_prompts" not in payload:
                    failures.append("GET /api/screens/market missing event_prompts")
                else:
                    pass
                if "plumbing" not in payload:
                    failures.append("GET /api/screens/market missing plumbing")
                else:
                    pass
            elif api_path == "/api/screens/momentum":
                if payload.get("version") != "v4" or payload.get("screener_version") != "v5":
                    failures.append(
                        f"GET /api/screens/momentum unexpected version={payload.get('version')}/"
                        f"{payload.get('screener_version')}"
                    )
                else:
                    pass
            elif api_path == "/api/screens/valuation":
                if not payload.get("rows"):
                    failures.append("GET /api/screens/valuation returned empty rows")
                else:
                    pass
            elif api_path == "/api/screens/radar":
                if (
                    payload.get("schema_version") != "tb.radar/1"
                    or not isinstance(payload.get("market_summary"), dict)
                    or not isinstance(payload.get("backlog_counts"), dict)
                    or not isinstance(payload.get("promoted_strategies"), list)
                    or not isinstance(payload.get("active_events"), list)
                ):
                    failures.append("GET /api/screens/radar invalid tb.radar/1 response")
                else:
                    pass
            elif api_path == "/api/screens/search-index":
                if (
                    payload.get("schema_version") != "tb.search_index/1"
                    or not isinstance(payload.get("stocks"), list)
                    or not isinstance(payload.get("etfs"), list)
                    or not isinstance(payload.get("strategies"), list)
                    or not isinstance(payload.get("events"), list)
                ):
                    failures.append(
                        "GET /api/screens/search-index invalid tb.search_index/1 response"
                    )
                else:
                    pass
            elif api_path == "/api/screens/research-inbox":
                if (
                    payload.get("schema_version") != "tb.research_inbox/1"
                    or payload.get("oos_accessed") is not False
                    or not isinstance(payload.get("days"), list)
                    or not isinstance(payload.get("promote_ready_cards"), list)
                ):
                    failures.append(
                        "GET /api/screens/research-inbox invalid tb.research_inbox/1 response"
                    )
                else:
                    pass
            elif api_path == "/api/news/briefs":
                if (
                    payload.get("schema_version") != "tb.news.briefs/1"
                    or not isinstance(payload.get("items"), list)
                ):
                    failures.append("GET /api/news/briefs invalid tb.news.briefs/1 response")
                else:
                    pass
            elif api_path == "/api/watchlist/triggers":
                if not isinstance(payload.get("items"), list):
                    failures.append("GET /api/watchlist/triggers missing items list")
                else:
                    pass
            elif api_path == "/api/valuation/dossiers":
                if payload.get("dossier_version") != "v1.0" or not isinstance(
                    payload.get("items"), list
                ):
                    failures.append("GET /api/valuation/dossiers invalid response")
                else:
                    pass
            elif api_path == "/api/events":
                if payload.get("events_version") != "v2.1":
                    failures.append(
                        f"GET /api/events unexpected events_version={payload.get('events_version')}"
                    )
                else:
                    pass
                allowed_targets = payload.get("allowed_targets")
                if not isinstance(allowed_targets, list) or "SPX" not in allowed_targets:
                    failures.append("GET /api/events missing v3.0 allowed_targets")
                else:
                    pass
            elif api_path == "/api/events/radar":
                if (
                    payload.get("events_version") != "v2.1"
                    or payload.get("chain_valid") is not True
                    or not isinstance(payload.get("confluence"), dict)
                    or not isinstance(payload.get("watch_pool"), list)
                ):
                    failures.append("GET /api/events/radar invalid v2.1 radar/confluence response")
                else:
                    pass
            elif api_path == "/api/events/trials":
                if (
                    payload.get("events_version") != "v2.1"
                    or payload.get("chain_valid") is not True
                ):
                    failures.append(
                        "GET /api/events/trials invalid version or chain_valid "
                        f"(v={payload.get('events_version')}, chain={payload.get('chain_valid')})"
                    )
                else:
                    pass
            elif api_path == "/api/strategies":
                if (
                    payload.get("engine_version") != "strategy-v1.0"
                    or payload.get("protocol_version")
                    not in (
                        "strategy-proto-v1.0",
                        "strategy-proto-v1.1",
                        "strategy-proto-v1.2",
                        "strategy-proto-v1.3",
                    )
                    or payload.get("chain_valid") is not True
                    or not isinstance(payload.get("items"), list)
                    or len(payload.get("items", [])) < 1
                ):
                    failures.append("GET /api/strategies invalid strategy-v1.0 list response")
                else:
                    pass
            elif api_path == "/api/strategies/trials":
                if (
                    payload.get("engine_version") != "strategy-v1.0"
                    or payload.get("protocol_version")
                    not in (
                        "strategy-proto-v1.0",
                        "strategy-proto-v1.1",
                        "strategy-proto-v1.2",
                        "strategy-proto-v1.3",
                    )
                    or payload.get("chain_valid") is not True
                    or not isinstance(payload.get("trials"), list)
                ):
                    failures.append("GET /api/strategies/trials invalid version or chain_valid")
                else:
                    pass
            elif api_path == "/api/strategies/1/signal":
                http_strategy_signal = payload
                legs = payload.get("legs")
                first_leg = legs[0] if isinstance(legs, list) and legs else {}
                ref_stop = first_leg.get("reference_stop") if isinstance(first_leg, dict) else None
                if (
                    payload.get("schema_version") != "target_exposure/1"
                    or payload.get("producer") != "tradingboard"
                    or payload.get("complete") is not True
                    or payload.get("return_basis") != "total_return"
                    or payload.get("sleeve_exposure") != 1.0
                    or not isinstance(legs, list)
                    or len(legs) != 1
                    or first_leg.get("symbol") != "SPY"
                    or first_leg.get("state", {}).get("code") != "active_full"
                    or not isinstance(ref_stop, dict)
                    or ref_stop.get("type") != "atr_trail"
                    or ref_stop.get("price_basis_enum", {}).get("code") != "split_adj_div_unadj"
                ):
                    failures.append(
                        "GET /api/strategies/1/signal invalid active target_exposure/1 payload"
                    )
                else:
                    pass
            else:
                pass
            out_p = edir / "http" / f"{name}.json"
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_bytes(body)

        # Stateless POST /api/valuation/calc check (pure function, never writes DB).
        calc_payload = {
            "method": "forward_pe",
            "symbol": "STOCK_GROWTH",
            "bear": 18.0,
            "base": 22.0,
            "bull": 26.0,
        }
        calc_code, calc_body, _ = _http_request(
            f"{url}/api/valuation/calc",
            method="POST",
            json_body=calc_payload,
            timeout=10.0,
        )
        if calc_code != 200:
            failures.append(f"POST /api/valuation/calc status={calc_code}")
        else:
            calc_resp = json.loads(calc_body.decode("utf-8"))
            if len(calc_resp.get("scenarios", [])) != 3 or not calc_resp.get("sensitivity"):
                failures.append("POST /api/valuation/calc missing scenarios or sensitivity")
            else:
                out_p = edir / "http" / "api-valuation-calc.json"
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_bytes(calc_body)

        # Retired 1.0 plan route must stay absent (404).
        plan_code, _, _ = _http_get(f"{url}/api/screens/plan")
        if plan_code != 404:
            failures.append(f"retired /api/screens/plan returned status={plan_code} (expected 404)")
        else:
            pass

        # Temporary specs inside disposable state dir for stateless & event-backtest CLI checks.
        tmp_val_spec = db_path.parent / "smoke-valuation-calc.json"
        tmp_val_spec.write_text(json.dumps(calc_payload, ensure_ascii=False), encoding="utf-8")
        tmp_dossier_spec = db_path.parent / "smoke-dossier.json"
        tmp_dossier_spec.write_text(
            json.dumps(
                {
                    "schema_version": "dossier/1",
                    "symbol": "STOCK_GROWTH",
                    "title": "Synthetic Growth Valuation Verification Dossier",
                    "source_label": "synthetic-verify",
                    "research_as_of": "2026-11-20",
                    "review_by": "2027-02-15",
                    "business_model": "growth",
                    "thesis": {
                        "summary": "Synthetic recurring platform growth with stable margins.",
                        "pillars": [
                            {
                                "id": "P1",
                                "title": "Core growth",
                                "detail": "Synthetic revenue compounds steadily.",
                                "evidence": ["E1"],
                            }
                        ],
                        "variant_perception": "Synthetic base case assumes 22x forward EPS.",
                    },
                    "runway": {
                        "horizon_months": 12,
                        "drivers": [
                            {
                                "metric": "revenue_growth_pct",
                                "label": "Revenue YoY",
                                "current": 12.0,
                                "target": 15.0,
                                "unit": "%",
                                "by": "FY2027",
                                "evidence": ["E1"],
                            }
                        ],
                        "catalysts": [
                            {
                                "window_start": "2027-01-20",
                                "window_end": "2027-01-31",
                                "label": "Next quarterly release",
                                "skew": "binary",
                                "links": ["base"],
                                "evidence": ["E1"],
                            }
                        ],
                    },
                    "peers": {
                        "basis": "forward_pe",
                        "rows": [
                            {
                                "symbol": "STOCK_CYCLE",
                                "role": "adjacent",
                                "rationale": "Synthetic peer contrast.",
                                "authored_metrics": {},
                            }
                        ],
                    },
                    "valuation": {
                        "method": "forward_pe",
                        "target_horizon": "2027-11-30",
                        "capital_structure": "live",
                        "pinned": None,
                        "scenarios": {
                            "bear": {
                                "probability": 0.25,
                                "multiple": 18.0,
                                "driver_value": 6.0,
                                "driver_label": "FY1 EPS",
                                "narrative": "Synthetic bear case.",
                            },
                            "base": {
                                "probability": 0.50,
                                "multiple": 22.0,
                                "driver_value": 6.0,
                                "driver_label": "FY1 EPS",
                                "narrative": "Synthetic base case.",
                            },
                            "bull": {
                                "probability": 0.25,
                                "multiple": 26.0,
                                "driver_value": 6.0,
                                "driver_label": "FY1 EPS",
                                "narrative": "Synthetic bull case.",
                            },
                        },
                    },
                    "triggers": [
                        {
                            "id": "T1",
                            "effect": "invalidate",
                            "check": {
                                "kind": "metric",
                                "metric": "forward_pe_fy1",
                                "op": "gt",
                                "value": 30.0,
                            },
                            "label": "Forward PE above 30x",
                            "review_note": "Invalidate multiple thesis.",
                        }
                    ],
                    "evidence": [
                        {
                            "id": "E1",
                            "kind": "dataset",
                            "title": "Synthetic verification fixture",
                            "publisher": "tradingboard",
                            "as_of": "2026-11-20",
                            "url": "https://example.invalid/synthetic-dossier",
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        tmp_spec = db_path.parent / "smoke-event-spec.json"
        tmp_spec.write_text(
            json.dumps(
                {
                    "key": "smoke_dxy_check",
                    "name": "冒烟美元测试",
                    "rationale": "验证声明式事件回测 CLI 只读路径",
                    "conditions": [
                        {
                            "kind": "value",
                            "reading": "DXY",
                            "op": "ge",
                            "threshold": 100.0,
                        }
                    ],
                    "gate": {
                        "metric": "return",
                        "direction": "better",
                        "primary_horizon": 63,
                        "min_samples": 100,
                        "min_spread_pp": 1.5,
                    },
                    "prompt_active": "美元处于 100 上方区间",
                    "prompt_inactive": "美元位于 100 下方区间",
                    "invalidation_conditions": ["美元跌破 100"],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        tmp_strategy_spec = db_path.parent / "smoke-strategy-spec.json"
        tmp_strategy_spec.write_text(
            json.dumps(
                {
                    "schema_version": "strategy/1",
                    "name": "合成 SPY 50日均线全收益择时",
                    "description": "验证只读 tb strategy backtest 物理截断 Dev 试算",
                    "category": "trend_following",
                    "objective_enum": "risk_adjusted",
                    "return_basis": "total_return",
                    "universe": {"symbols": ["SPY"]},
                    "regime": {
                        "mode": "signal",
                        "signal": {
                            "type": "primitive",
                            "kind": "close_above_sma",
                            "symbol": "SPY",
                            "window": 50,
                        },
                        "exposure_ladder": [0.0, 1.0],
                    },
                    "hysteresis": {"persist_days": 2, "min_hold_days": 5, "cooldown_days": 0},
                    "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
                    "stops": {
                        "mode": "atr_trail",
                        "atr_window": 14,
                        "k_atr": 3.0,
                        "reentry_policy": "signal_on_after_cooldown",
                    },
                    "execution": {
                        "fill_convention": "next_open",
                        "cash_yield": "US3M",
                        "commission_bps": 1.0,
                        "spread_bps": 2.0,
                        "slippage_bps": 3.0,
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        absent_legacy = db_path.parent / "absent-legacy-dir"

        cli_cases: tuple[tuple[list[str], str, str, bool, bool], ...] = (
            (
                ["snapshot", "market", "--format", "json"],
                "tb-market-json",
                "envelope",
                True,
                True,
            ),
            (
                ["snapshot", "market", "--format", "md"],
                "tb-market-md",
                "md",
                True,
                False,
            ),
            (
                ["snapshot", "breadth", "--format", "json"],
                "tb-breadth-json",
                "envelope",
                True,
                True,
            ),
            (
                ["snapshot", "volatility", "--format", "json"],
                "tb-volatility-json",
                "envelope",
                True,
                True,
            ),
            (
                ["snapshot", "sectors", "--format", "json"],
                "tb-sectors-json",
                "envelope",
                True,
                True,
            ),
            (
                ["snapshot", "holdings", "--format", "json"],
                "tb-holdings-json",
                "envelope",
                True,
                True,
            ),
            (
                ["momentum", "scan", "--format", "json"],
                "tb-momentum-json",
                "envelope",
                True,
                True,
            ),
            (
                ["valuation", "facts", "--format", "json"],
                "tb-valuation-json",
                "envelope",
                True,
                True,
            ),
            (
                ["valuation", "calc", "--spec", str(tmp_val_spec), "--format", "json"],
                "tb-valuation-calc-json",
                "envelope",
                True,
                True,
            ),
            (
                ["valuation", "dossier", "list", "--format", "json"],
                "tb-valuation-dossier-list-json",
                "envelope",
                True,
                False,
            ),
            (
                [
                    "valuation",
                    "dossier",
                    "validate",
                    "--file",
                    str(tmp_dossier_spec),
                    "--format",
                    "json",
                ],
                "tb-valuation-dossier-validate-json",
                "envelope",
                True,
                True,
            ),
            (
                ["event-backtest", "--spec", str(tmp_spec), "--format", "json"],
                "tb-event-backtest-json",
                "envelope",
                True,
                True,
            ),
            (
                [
                    "strategy",
                    "backtest",
                    "--spec",
                    str(tmp_strategy_spec),
                    "--format",
                    "json",
                ],
                "tb-strategy-backtest-json",
                "envelope",
                True,
                True,
            ),
            (
                ["strategy", "signal", "--spec", "1", "--format", "json"],
                "tb-strategy-signal-json",
                "envelope",
                True,
                True,
            ),
            (
                [
                    "strategy",
                    "signal",
                    "--spec",
                    "1",
                    "--as-of",
                    "2019-04-01",
                    "--format",
                    "json",
                ],
                "tb-strategy-signal-failclosed-json",
                "envelope",
                True,
                False,
            ),
            (
                ["legacy", "check", "--dir", str(absent_legacy), "--format", "json"],
                "tb-legacy-check-json",
                "envelope",
                False,
                False,
            ),
            (
                ["schema", "list", "--format", "json"],
                "tb-schema-list-json",
                "envelope",
                False,
                False,
            ),
            (
                ["schema", "market", "--format", "json"],
                "tb-schema-market-json",
                "json_schema",
                False,
                False,
            ),
            (
                ["warm", "--base", url, "--format", "json"],
                "tb-warm-json",
                "envelope",
                False,
                True,
            ),
        )
        cli_env = _isolated_env(db_path)
        for tb_cmd, save_name, output_kind, needs_db, expect_as_of in cli_cases:
            full_cmd = [sys.executable, "-m", "app.cli", *tb_cmd]
            if needs_db:
                full_cmd.extend(["--db", str(db_path)])
            else:
                pass
            res = subprocess.run(
                full_cmd,
                cwd=str(BACKEND_DIR),
                env=cli_env,
                capture_output=True,
                text=True,
                check=False,
            )
            out_p = edir / "cli" / f"{save_name}.txt"
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(
                f"CMD: tb {' '.join(tb_cmd)}\nEXIT: {res.returncode}\n"
                f"--- STDOUT ---\n{res.stdout}\n--- STDERR ---\n{res.stderr}\n",
                encoding="utf-8",
            )
            if res.returncode != 0:
                failures.append(f"tb {' '.join(tb_cmd)} exited {res.returncode}")
                continue
            else:
                pass
            if output_kind == "envelope":
                env_obj = json.loads(res.stdout)
                schema_ver = env_obj.get("schema_version")
                has_valid_ver = isinstance(schema_ver, str) and schema_ver.startswith("tb.")
                if (
                    "data" not in env_obj
                    or env_obj.get("envelope_version") != "1.0"
                    or not has_valid_ver
                    or (expect_as_of and not env_obj.get("as_of"))
                ):
                    failures.append(f"tb {' '.join(tb_cmd)} invalid envelope")
                else:
                    pass
                if save_name == "tb-market-json":
                    env_block = env_obj.get("data", {}).get("environment", {})
                    if "cash_floor" in env_block:
                        failures.append("tb snapshot market leaked cash_floor")
                    else:
                        pass
                elif save_name == "tb-strategy-backtest-json":
                    sb_data = env_obj.get("data", {})
                    dev_end = sb_data.get("dev_end")
                    if (
                        schema_ver != "tb.strategy.backtest/1"
                        or sb_data.get("verdict") != "descriptive"
                        or not isinstance(dev_end, str)
                        or dev_end >= "2022-12-01"
                        or sb_data.get("report", {}).get("oos") is not None
                        or sb_data.get("return_basis") != "total_return"
                        or sb_data.get("data_tier") != "tradeable_etf"
                    ):
                        failures.append(
                            "tb strategy backtest invalid Dev-truncated output "
                            f"(dev_end={dev_end!r})"
                        )
                    else:
                        pass
                elif save_name == "tb-strategy-signal-json":
                    cli_sig = env_obj.get("data")
                    cli_canon = json.dumps(
                        cli_sig, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                    )
                    http_canon = json.dumps(
                        http_strategy_signal,
                        sort_keys=True,
                        separators=(",", ":"),
                        ensure_ascii=False,
                    )
                    if schema_ver != "tb.strategy.signal/1" or cli_canon != http_canon:
                        failures.append(
                            "tb strategy signal data is not byte-identical to HTTP GET /signal"
                        )
                    else:
                        pass
                elif save_name == "tb-strategy-signal-failclosed-json":
                    fc = env_obj.get("data", {})
                    if (
                        schema_ver != "tb.strategy.signal/1"
                        or fc.get("schema_version") != "target_exposure/1"
                        or fc.get("complete") is not False
                        or fc.get("sleeve_exposure") is not None
                        or fc.get("actionable") is not False
                        or not fc.get("missing_reasons")
                    ):
                        failures.append(
                            "tb strategy signal fail-closed check failed "
                            f"(complete={fc.get('complete')!r}, "
                            f"exposure={fc.get('sleeve_exposure')!r})"
                        )
                    else:
                        pass
                else:
                    pass
            elif output_kind == "json_schema":
                schema_doc = json.loads(res.stdout)
                if "$schema" not in schema_doc or "$id" not in schema_doc:
                    failures.append(f"tb {' '.join(tb_cmd)} missing $schema/$id")
                else:
                    pass
            elif save_name == "tb-market-md":
                for forbidden in ("现金不低于", "保持保守", "可以主动做"):
                    if forbidden in res.stdout:
                        failures.append(f"tb snapshot market md leaked {forbidden}")
                    else:
                        pass
            else:
                pass

        missing_db = Path(f"/tmp/tb-verify-missing-{os.getpid()}.sqlite")
        if missing_db.exists():
            missing_db.unlink()
        else:
            pass
        neg = subprocess.run(
            [
                sys.executable,
                "-m",
                "app.cli",
                "snapshot",
                "market",
                "--db",
                str(missing_db),
            ],
            cwd=str(BACKEND_DIR),
            env=cli_env,
            capture_output=True,
            text=True,
            check=False,
        )
        if neg.returncode != 20 or missing_db.exists():
            failures.append(f"missing-db check failed (rc={neg.returncode}, expected 20)")
        else:
            pass

        db_after = _db_state_digest(db_path)
        if db_after != db_before:
            failures.append("disposable DB mutated during read-only smoke checks")
        else:
            pass
    finally:
        cleanup_rc = cmd_cleanup(argparse.Namespace(run_id=run_id))
        if cleanup_rc != 0:
            failures.append("cleanup failed")
        else:
            pass

    expected_proof = edir / "cli" / "tb-market-json.txt"
    if not expected_proof.is_file():
        failures.append("proof artifacts did not survive cleanup")
    else:
        pass

    summary = {
        "status": "PASS" if not failures else "FAIL",
        "evidence_dir": str(edir),
        "proof_survives_cleanup": expected_proof.is_file(),
        "failures": failures,
    }
    (edir / "smoke-summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if not failures else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_launch = sub.add_parser("launch", help="Seed synthetic DB and start isolated server")
    p_launch.add_argument("--run-id", default=DEFAULT_RUN_ID)
    p_launch.add_argument("--port", type=int, default=0)
    p_launch.add_argument("--evidence-dir", default="")
    p_launch.add_argument("--rebuild", action="store_true")

    p_doctor = sub.add_parser("doctor", help="Verify isolated instance health")
    p_doctor.add_argument("--run-id", default=DEFAULT_RUN_ID)

    p_http = sub.add_parser(
        "http",
        help="Send GET/POST/PUT/PATCH/DELETE to an endpoint on the isolated instance",
    )
    p_http.add_argument("--run-id", default=DEFAULT_RUN_ID)
    p_http.add_argument(
        "--method", choices=("GET", "POST", "PUT", "PATCH", "DELETE"), default="GET"
    )
    p_http.add_argument("--json", dest="json_body", default="", help="JSON body string or @file")
    p_http.add_argument("--expect-status", type=int, default=200)
    p_http.add_argument("--save", default="")
    p_http.add_argument("path")

    p_cli = sub.add_parser("cli", help="Run read-only `tb` CLI against the isolated DB")
    p_cli.add_argument("--run-id", default=DEFAULT_RUN_ID)
    p_cli.add_argument("--save", default="")
    p_cli.add_argument("tb_args", nargs=argparse.REMAINDER)

    p_clean = sub.add_parser("cleanup", help="Stop only our PID and remove disposable state")
    p_clean.add_argument("--run-id", default=DEFAULT_RUN_ID)

    p_smoke = sub.add_parser("smoke", help="End-to-end offline launch, doctor, drive, cleanup")
    p_smoke.add_argument("--run-id", default="")
    p_smoke.add_argument("--port", type=int, default=0)
    p_smoke.add_argument("--evidence-dir", default="")
    p_smoke.add_argument("--rebuild", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    dispatch = {
        "launch": cmd_launch,
        "doctor": cmd_doctor,
        "http": cmd_http,
        "cli": cmd_cli,
        "cleanup": cmd_cleanup,
        "smoke": cmd_smoke,
    }
    try:
        return dispatch[args.command](args)
    except (ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
else:
    pass
