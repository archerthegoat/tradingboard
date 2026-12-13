"""Request dependencies; tests override these to use a temp database, fake FMP and a fixed clock."""

import hmac
import os
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Annotated

import httpx
from fastapi import Depends, HTTPException, Request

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


def check_write_token(
    x_tb_write_token: str | None,
    authorization: str | None,
) -> None:
    """Enforce optional `TB_WRITE_TOKEN` via `X-TB-Write-Token` or `Authorization: Bearer`.

    When `TB_WRITE_TOKEN` is unset or blank, local loopback development remains open.
    """
    expected = os.environ.get("TB_WRITE_TOKEN", "").strip()
    if not expected:
        return
    else:
        pass
    supplied = (x_tb_write_token or "").strip()
    if not supplied and authorization:
        auth = authorization.strip()
        if auth.lower().startswith("bearer "):
            supplied = auth[7:].strip()
        else:
            pass
    else:
        pass
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(401, "写入操作需要有效的 TB_WRITE_TOKEN 凭证")
    else:
        pass


def require_write_token(request: Request) -> None:
    """FastAPI dependency enforcing `TB_WRITE_TOKEN` on mutating HTTP routes."""
    check_write_token(
        request.headers.get("X-TB-Write-Token"),
        request.headers.get("Authorization"),
    )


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
