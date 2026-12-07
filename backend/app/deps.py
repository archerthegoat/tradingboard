"""Request dependencies; tests override these to use a temp database, fake FMP and a fixed clock."""

import os
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Annotated

import httpx
from fastapi import Depends, HTTPException

from app.data import cboe, cftc, cnbc, edgar, fmp, fred, massive, nasdaq, shiller, yahoo
from app.db import get_conn, get_read_conn


def get_fmp() -> Iterator[httpx.Client]:
    if not os.environ.get("FMP_API_KEY"):
        raise HTTPException(503, "未配置 FMP_API_KEY，请在 .env 中填写后重启后端")
    else:
        pass
    with fmp.client() as http:
        yield http


def get_optional_fmp() -> Iterator[httpx.Client | None]:
    """Yield an FMP client only when `FMP_API_KEY` is explicitly configured; otherwise None."""
    if not os.environ.get("FMP_API_KEY", "").strip():
        yield None
    else:
        with fmp.client() as http:
            yield http


def get_optional_massive() -> Iterator[httpx.Client | None]:
    """Yield a Massive client only when `MASSIVE_API_KEY` (or `POLYGON_API_KEY`) is set."""
    if not massive.is_configured():
        yield None
    else:
        with massive.client() as http:
            yield http


def get_yahoo() -> Iterator[httpx.Client]:
    with yahoo.client() as http:
        yield http


def get_fred() -> Iterator[httpx.Client]:
    with fred.client() as http:
        yield http


def get_cboe() -> Iterator[httpx.Client]:
    with cboe.client() as http:
        yield http


def get_cnbc() -> Iterator[httpx.Client]:
    with cnbc.client() as http:
        yield http


def get_cftc() -> Iterator[httpx.Client]:
    with cftc.client() as http:
        yield http


def get_optional_edgar() -> Iterator[httpx.Client | None]:
    """Yield an SEC EDGAR client only when `SEC_USER_AGENT` is configured; otherwise None."""
    if not edgar.is_configured():
        yield None
    else:
        with edgar.client() as http:
            yield http


def get_nasdaq() -> Iterator[httpx.Client]:
    with nasdaq.client() as http:
        yield http


def get_shiller() -> Iterator[httpx.Client]:
    with shiller.client() as http:
        yield http


def get_now() -> datetime:
    return datetime.now(UTC)


def get_deepseek() -> Iterator[httpx.Client]:
    if not os.environ.get("DEEPSEEK_API_KEY"):
        raise HTTPException(503, "未配置 DEEPSEEK_API_KEY，请在 .env 中填写后重启后端")
    else:
        pass
    with httpx.Client(base_url="https://api.deepseek.com", timeout=120) as http:
        yield http


Conn = Annotated[sqlite3.Connection, Depends(get_conn)]
ReadConn = Annotated[sqlite3.Connection, Depends(get_read_conn)]
Fmp = Annotated[httpx.Client, Depends(get_fmp)]
FmpOptional = Annotated[httpx.Client | None, Depends(get_optional_fmp)]
MassiveOptional = Annotated[httpx.Client | None, Depends(get_optional_massive)]
Yahoo = Annotated[httpx.Client, Depends(get_yahoo)]
Fred = Annotated[httpx.Client, Depends(get_fred)]
Cboe = Annotated[httpx.Client, Depends(get_cboe)]
Cnbc = Annotated[httpx.Client, Depends(get_cnbc)]
Cftc = Annotated[httpx.Client, Depends(get_cftc)]
EdgarOptional = Annotated[httpx.Client | None, Depends(get_optional_edgar)]
Nasdaq = Annotated[httpx.Client, Depends(get_nasdaq)]
Shiller = Annotated[httpx.Client, Depends(get_shiller)]
Now = Annotated[datetime, Depends(get_now)]
Deepseek = Annotated[httpx.Client, Depends(get_deepseek)]
