"""Longbridge capital distribution through the `longbridge` CLI, which keeps its own OAuth login
(`longbridge auth login`). Only the latest session is available, so it must be captured after the
close and before the next open."""

import json
import logging
import os
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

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
    """The CLI prints JSON, sometimes followed by an update notice."""
    data, _ = json.JSONDecoder().raw_decode(text.lstrip())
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
        stripped = text.lstrip()
        if not stripped:
            return []
        else:
            pass
        data, _ = json.JSONDecoder().raw_decode(stripped)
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


@dataclass(frozen=True)
class Article:
    symbol: str
    title: str
    published_at: str
    url: str | None


@dataclass(frozen=True)
class Macro:
    date: str
    clock: str
    text: str


def parse_news(text: str, symbol: str) -> list[Article]:
    """Chinese headlines from `longbridge news`. Rows without a title are dropped."""
    data, _ = json.JSONDecoder().raw_decode(text.lstrip())
    if not isinstance(data, list):
        return []
    else:
        pass
    found = []
    for row in data:
        if not isinstance(row, dict):
            continue
        else:
            pass
        title = row.get("title")
        if not isinstance(title, str) or not title.strip():
            continue
        else:
            pass
        url = row.get("url")
        found.append(
            Article(
                symbol,
                title.strip(),
                str(row.get("published_at") or ""),
                url if isinstance(url, str) else None,
            )
        )
    return found


def parse_macro(text: str) -> list[Macro]:
    """Star-3 releases from `finance-calendar macrodata`. The command already filters importance."""
    data, _ = json.JSONDecoder().raw_decode(text.lstrip())
    found = []
    for day in data.get("list") or []:
        if not isinstance(day, dict):
            continue
        else:
            pass
        for info in day.get("infos") or []:
            if not isinstance(info, dict):
                continue
            else:
                pass
            content = info.get("content")
            if not isinstance(content, str) or not content.strip():
                continue
            else:
                pass
            clock = str(info.get("date") or "")
            found.append(Macro(str(day.get("date") or "")[:10], clock, content.strip()))
    return found[:8]


def fetch_news(symbol: str, count: int = 3, run: Runner = run_cli) -> list[Article]:
    code = f"{symbol.replace('-', '.')}.US"
    args = ["news", code, "--count", str(count), "--lang", "zh-CN", "--format", "json"]
    return parse_news(run(args), symbol)


def fetch_macro(run: Runner = run_cli) -> list[Macro]:
    args = ["finance-calendar", "macrodata", "--star", "3", "--lang", "zh-CN", "--format", "json"]
    return parse_macro(run(args))
