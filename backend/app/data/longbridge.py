"""Longbridge capital distribution through the `longbridge` CLI, which keeps its own OAuth login
(`longbridge auth login`). Only the latest session is available, so it must be captured after the
close and before the next open."""

import json
import logging
import math
import os
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from app.domain.bars import NEW_YORK, Bar

# US listings only: plain codes and one-letter share classes (BRK.B / BRK-B); CCO.TO is not.
US_SYMBOL = re.compile(r"^[A-Z]{1,5}([.-][A-Z])?$")
# Cash indexes use a leading dot. Yields, currencies and commodities are not these listings.
INDEX_SYMBOL = {"SPX": ".SPX.US", "NDX": ".NDX.US", "DJI": ".DJI.US", "VIX": ".VIX.US"}
NO_DAILY = frozenset(
    {
        "RUT",
        "MOVE",
        "DXY",
        "US3M",
        "US10Y",
        "US30Y",
        "GOLD",
        "SILVER",
        "COPPER",
        "WTI",
        "USDJPY",
        "USDTWD",
        "YCA.L",
    }
)

Runner = Callable[[list[str]], str]

logger = logging.getLogger(__name__)

DEFAULT_REGION = "global"
AUTH_LOGIN_COMMAND = "LONGBRIDGE_REGION=global longbridge auth login --auth-code"
DAILY_MAX_RETRIES = 3
DAILY_RETRY_DELAY = 2.0

AUTH_ERROR_MARKERS = (
    "authentication failed",
    "token refresh request failed",
    "token expired",
    "unauthorized",
)
TRANSIENT_ERROR_MARKERS = (
    "connections limitation",
    "code=403",
    "code=429",
    "rate limit",
    "too many requests",
    "timed out",
    "timeout",
    "connection reset",
    "connection closed",
    "connection refused",
    "broken pipe",
    "unexpected eof",
    "error sending request",
    "temporarily unavailable",
    "websocket",
    "tls",
    "handshake",
    "502",
    "503",
    "504",
)


class AuthError(RuntimeError):
    """Raised when the Longbridge CLI reports expired or invalid OAuth credentials."""

    def __init__(self, message: str, *, fmp_quota: bool = False) -> None:
        super().__init__(message)
        self.fmp_quota = fmp_quota


def is_auth_error(message: str) -> bool:
    lowered = message.lower()
    return any(marker in lowered for marker in AUTH_ERROR_MARKERS)


def is_transient_error(message: str) -> bool:
    lowered = message.lower()
    return any(marker in lowered for marker in TRANSIENT_ERROR_MARKERS)


def auth_error_message(detail: str) -> str:
    if AUTH_LOGIN_COMMAND in detail:
        return detail
    else:
        return f"{detail}（请执行：{AUTH_LOGIN_COMMAND}）"


@dataclass(frozen=True)
class Flow:
    date: str
    large_in: float
    large_out: float
    medium_in: float
    medium_out: float
    small_in: float
    small_out: float


@dataclass(frozen=True)
class OptionVolumeSnapshot:
    symbol: str
    call_volume: int
    put_volume: int
    volume_pcr: float | None


def _decode_cli_json(text: str) -> Any:
    """Decode JSON object/array from CLI output, ignoring banners with inline braces/brackets."""
    if not text.strip():
        raise ValueError("longbridge CLI 输出为空")
    else:
        pass
    decoder = json.JSONDecoder()
    length = len(text)
    line_candidates: list[tuple[Any, int]] = []
    fallback_candidates: list[tuple[Any, int, int]] = []

    line_pos = 0
    while line_pos < length:
        nl_idx = text.find("\n", line_pos)
        line_end = length if nl_idx == -1 else nl_idx
        ws_idx = line_pos
        while ws_idx < line_end and text[ws_idx] in " \t\r":
            ws_idx += 1
        if ws_idx < line_end and text[ws_idx] in "{[":
            try:
                decoded, end_pos = decoder.raw_decode(text, ws_idx)
            except json.JSONDecodeError:
                pass
            else:
                if isinstance(decoded, (dict, list)):
                    next_nl = text.find("\n", end_pos)
                    tail_end = length if next_nl == -1 else next_nl
                    if not text[end_pos:tail_end].strip():
                        line_candidates.append((decoded, end_pos - ws_idx))
                    else:
                        pass
                else:
                    pass
        else:
            pass
        line_pos = line_end + 1

    if line_candidates:
        best_obj, _ = max(line_candidates, key=lambda pair: pair[1])
        return best_obj
    else:
        pass

    pos = 0
    while pos < length:
        brace_idx = text.find("{", pos)
        bracket_idx = text.find("[", pos)
        if brace_idx == -1 and bracket_idx == -1:
            break
        elif brace_idx == -1:
            start = bracket_idx
        elif bracket_idx == -1:
            start = brace_idx
        else:
            start = brace_idx if brace_idx < bracket_idx else bracket_idx
        try:
            decoded, end_pos = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            pos = start + 1
            continue
        if isinstance(decoded, (dict, list)):
            next_nl = text.find("\n", end_pos)
            tail_end = length if next_nl == -1 else next_nl
            at_line_end = 1 if not text[end_pos:tail_end].strip() else 0
            fallback_candidates.append((decoded, at_line_end, end_pos - start))
            pos = end_pos
        else:
            pos = start + 1

    if not fallback_candidates:
        raise ValueError("longbridge CLI 输出中未找到有效 JSON")
    else:
        best_fb, _, _ = max(fallback_candidates, key=lambda item: (item[1], item[2]))
        return best_fb


def _parse_non_negative_int(raw: object, field_name: str) -> int:
    if isinstance(raw, bool):
        raise ValueError(f"{field_name} 不能为布尔值")
    elif isinstance(raw, int):
        value = raw
    elif isinstance(raw, float):
        if not math.isfinite(raw) or not raw.is_integer():
            raise ValueError(f"{field_name} 必须为有限整数：{raw!r}")
        else:
            value = int(raw)
    elif isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned:
            raise ValueError(f"{field_name} 不能为空")
        else:
            pass
        try:
            value = int(cleaned)
        except ValueError as exc:
            raise ValueError(f"{field_name} 必须为整数：{raw!r}") from exc
    else:
        raise ValueError(f"{field_name} 类型无效：{raw!r}")
    if value < 0:
        raise ValueError(f"{field_name} 不能为负数：{value}")
    else:
        return value


def _normalize_option_cli_symbol(symbol: str) -> tuple[str, str]:
    cleaned = symbol.strip().upper()
    base = cleaned[:-3] if cleaned.endswith(".US") else cleaned
    if not base:
        raise ValueError("期权标的 symbol 不能为空")
    else:
        return base, f"{base.replace('-', '.')}.US"


def binary() -> str:
    """The server's PATH does not include /usr/local/bin, where the cask installs this."""
    override = os.environ.get("LONGBRIDGE")
    if override:
        return override
    else:
        pass
    for path in ("/usr/local/bin/longbridge", "/opt/homebrew/bin/longbridge"):
        if os.path.isfile(path):
            return path
        else:
            pass
    return "longbridge"


def run_cli(args: list[str]) -> str:
    env = os.environ.copy()
    if not env.get("LONGBRIDGE_REGION"):
        env["LONGBRIDGE_REGION"] = DEFAULT_REGION
    else:
        pass
    try:
        done = subprocess.run(
            [binary(), *args],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"longbridge 命令不可用：{exc}") from exc
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip() or "longbridge 命令失败"
        if is_auth_error(detail):
            raise AuthError(auth_error_message(detail))
        else:
            raise RuntimeError(detail)
    else:
        pass
    return done.stdout


def parse_capital(text: str) -> Flow:
    """The CLI prints JSON, sometimes prefixed or followed by an update notice."""
    data = _decode_cli_json(text)
    session = datetime.fromisoformat(data["timestamp"].replace("Z", "+00:00"))
    cin, cout = data["capital_in"], data["capital_out"]
    return Flow(
        date=session.astimezone(NEW_YORK).date().isoformat(),
        large_in=float(cin["large"]),
        large_out=float(cout["large"]),
        medium_in=float(cin["medium"]),
        medium_out=float(cout["medium"]),
        small_in=float(cin["small"]),
        small_out=float(cout["small"]),
    )


def fetch_capital(symbol: str, run: Runner = run_cli) -> Flow:
    return parse_capital(run(["capital", f"{symbol.replace('-', '.')}.US", "--format", "json"]))


def parse_option_volume(symbol: str, text: str) -> OptionVolumeSnapshot:
    """Parse `longbridge option volume <SYM>.US --format json` payload."""
    base, _ = _normalize_option_cli_symbol(symbol)
    data = _decode_cli_json(text)
    if not isinstance(data, dict):
        raise ValueError("option volume JSON 必须为对象")
    else:
        pass
    if "c" in data and data["c"] is not None:
        raw_call = data["c"]
    elif "call_volume" in data and data["call_volume"] is not None:
        raw_call = data["call_volume"]
    else:
        raise ValueError("option volume JSON 缺少 c / call_volume 字段")
    if "p" in data and data["p"] is not None:
        raw_put = data["p"]
    elif "put_volume" in data and data["put_volume"] is not None:
        raw_put = data["put_volume"]
    else:
        raise ValueError("option volume JSON 缺少 p / put_volume 字段")
    call_vol = _parse_non_negative_int(raw_call, "call_volume")
    put_vol = _parse_non_negative_int(raw_put, "put_volume")
    pcr = round(put_vol / call_vol, 4) if call_vol > 0 else None
    return OptionVolumeSnapshot(
        symbol=base,
        call_volume=call_vol,
        put_volume=put_vol,
        volume_pcr=pcr,
    )


def fetch_option_volume(symbol: str, run: Runner = run_cli) -> OptionVolumeSnapshot:
    base, quoted = _normalize_option_cli_symbol(symbol)
    return parse_option_volume(base, run(["option", "volume", quoted, "--format", "json"]))


def parse_option_expiries(text: str) -> list[str]:
    """Parse `longbridge option chain <SYM>.US --format json` (no `--date`) expiry dates."""
    data = _decode_cli_json(text)
    if not isinstance(data, list):
        raise ValueError("option chain expiries JSON 必须为数组")
    else:
        pass
    expiries: set[str] = set()
    for item in data:
        if isinstance(item, dict):
            raw_date = item.get("expiry_date")
        elif isinstance(item, str):
            raw_date = item
        else:
            raw_date = None
        if not isinstance(raw_date, str):
            continue
        else:
            pass
        cleaned = raw_date.strip()
        if len(cleaned) != 10:
            continue
        else:
            pass
        try:
            expiries.add(date.fromisoformat(cleaned).isoformat())
        except ValueError:
            continue
    return sorted(expiries)


def fetch_option_expiries(symbol: str, run: Runner = run_cli) -> list[str]:
    _, quoted = _normalize_option_cli_symbol(symbol)
    return parse_option_expiries(run(["option", "chain", quoted, "--format", "json"]))


def daily_symbol(symbol: str) -> str | None:
    """Longbridge code for a daily bar, or None when that feed is a different instrument."""
    if symbol in NO_DAILY:
        return None
    else:
        if symbol in INDEX_SYMBOL:
            return INDEX_SYMBOL[symbol]
        else:
            if US_SYMBOL.match(symbol):
                return symbol.replace("-", ".") + ".US"
            else:
                return None


def fetch_daily(
    symbol: str,
    start: str,
    end: str,
    run: Runner | None = None,
    *,
    adjust: str = "none",
) -> list[Bar]:
    """Daily bars from Longbridge CLI (`adjust='none'` unadjusted by default; avoids div drift)."""
    quoted = daily_symbol(symbol)
    if quoted is None:
        return []
    else:
        runner = run_cli if run is None else run
        attempt = 0
        while True:
            try:
                text = runner(
                    [
                        "kline",
                        "history",
                        quoted,
                        "--period",
                        "day",
                        "--start",
                        start,
                        "--end",
                        end,
                        "--adjust",
                        adjust,
                        "--format",
                        "json",
                    ]
                )
            except AuthError:
                raise
            except RuntimeError as exc:
                if is_auth_error(str(exc)):
                    raise AuthError(auth_error_message(str(exc))) from exc
                elif is_transient_error(str(exc)) and attempt < DAILY_MAX_RETRIES:
                    attempt += 1
                    time.sleep(DAILY_RETRY_DELAY * (2 ** (attempt - 1)))
                    continue
                else:
                    logger.warning(
                        "longbridge fetch_daily(%s) failed after %d attempt(s): %s",
                        symbol,
                        attempt + 1,
                        exc,
                    )
                    return []
            else:
                break
        stripped = text.strip()
        if not stripped:
            return []
        else:
            pass
        data = _decode_cli_json(stripped)
        if not isinstance(data, list):
            return []
        else:
            pass
        bars = []
        for row in data:
            day = (
                datetime.fromisoformat(row["time"].replace("Z", "+00:00"))
                .astimezone(NEW_YORK)
                .date()
                .isoformat()
            )
            bars.append(
                Bar(
                    day,
                    float(row["open"]),
                    float(row["high"]),
                    float(row["low"]),
                    float(row["close"]),
                    float(row["volume"]) or None,
                )
            )
        bars.sort(key=lambda bar: bar.date)
        return bars
