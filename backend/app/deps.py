"""Request dependencies; tests override these to use a temp database, fake FMP and a fixed clock."""

import hashlib
import hmac
import logging
import os
import sqlite3
from collections.abc import AsyncIterator, Iterator
from contextvars import ContextVar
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


AGENT_TOKEN_ENV = "TB_AGENT_TOKEN"
HUMAN_TOKEN_ENV = "TB_HUMAN_TOKEN"
LEGACY_WRITE_TOKEN_ENV = "TB_WRITE_TOKEN"
OOS_PEEK_POLICY_ENV = "TB_OOS_PEEK_POLICY"
VALID_OOS_PEEK_POLICIES: frozenset[str] = frozenset({"confirm", "human_only"})

logger = logging.getLogger(__name__)
_LEGACY_TOKEN_WARNED_DIGESTS: set[str] = set()
_REQUEST_WRITE_TOKENS: ContextVar[tuple[str | None, str | None] | None] = ContextVar(
    "_REQUEST_WRITE_TOKENS", default=None
)


def _reset_legacy_write_token_warning() -> None:
    """Clear throttled deprecation warning cache (intended for unit tests)."""
    _LEGACY_TOKEN_WARNED_DIGESTS.clear()


def _warn_legacy_write_token(legacy_tok: str) -> None:
    """Emit a throttled deprecation warning once per distinct `TB_WRITE_TOKEN` digest."""
    digest = hashlib.sha256(legacy_tok.encode("utf-8")).hexdigest()
    if digest not in _LEGACY_TOKEN_WARNED_DIGESTS:
        if len(_LEGACY_TOKEN_WARNED_DIGESTS) >= 64:
            _LEGACY_TOKEN_WARNED_DIGESTS.clear()
        else:
            pass
        _LEGACY_TOKEN_WARNED_DIGESTS.add(digest)
        logger.warning(
            "%s is deprecated (已弃用); migrate to %s for standard writes and %s for "
            "privileged human OOS unseal / publish / promote operations.",
            LEGACY_WRITE_TOKEN_ENV,
            AGENT_TOKEN_ENV,
            HUMAN_TOKEN_ENV,
        )
    else:
        pass


def _configured_tokens() -> tuple[str, str, str]:
    """Return stripped `(agent_token, human_token, legacy_write_token)` from environment."""
    agent_tok = os.environ.get(AGENT_TOKEN_ENV, "").strip()
    human_tok = os.environ.get(HUMAN_TOKEN_ENV, "").strip()
    legacy_tok = os.environ.get(LEGACY_WRITE_TOKEN_ENV, "").strip()
    return agent_tok, human_tok, legacy_tok


def _tokens_equal(supplied: str, expected: str) -> bool:
    if not supplied or not expected:
        return False
    else:
        return hmac.compare_digest(supplied, expected)


def _extract_bearer(authorization: str | None) -> str:
    if not authorization:
        return ""
    else:
        pass
    auth = authorization.strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    else:
        return ""


def _extract_write_token_supplied(
    x_tb_agent_token: str | None,
    x_tb_human_token: str | None,
    x_tb_write_token: str | None,
    authorization: str | None,
) -> str:
    """Extract token for agent-level write routes (priority: Agent > Human > Write > Bearer)."""
    for candidate in (
        (x_tb_agent_token or "").strip(),
        (x_tb_human_token or "").strip(),
        (x_tb_write_token or "").strip(),
        _extract_bearer(authorization),
    ):
        if candidate:
            return candidate
        else:
            pass
    return ""


def _extract_human_token_supplied(request: Request | None) -> str:
    """Extract token for human-privileged routes (priority: Human > Write > Bearer; never Agent)."""
    if request is None:
        return ""
    else:
        pass
    for candidate in (
        (request.headers.get("X-TB-Human-Token") or "").strip(),
        (request.headers.get("X-TB-Write-Token") or "").strip(),
        _extract_bearer(request.headers.get("Authorization")),
    ):
        if candidate:
            return candidate
        else:
            pass
    return ""


def _request_presents_agent_token(request: Request | None, agent_tok: str) -> bool:
    """True when any supplied token header matches the configured `TB_AGENT_TOKEN`."""
    if request is None or not agent_tok:
        return False
    else:
        pass
    candidates = (
        (request.headers.get("X-TB-Agent-Token") or "").strip(),
        (request.headers.get("X-TB-Human-Token") or "").strip(),
        (request.headers.get("X-TB-Write-Token") or "").strip(),
        _extract_bearer(request.headers.get("Authorization")),
    )
    for cand in candidates:
        if _tokens_equal(cand, agent_tok):
            return True
        else:
            pass
    return False


def _request_presents_human_token(
    request: Request | None,
    human_tok: str,
    agent_tok: str,
) -> bool:
    """True when request carries a valid `TB_HUMAN_TOKEN` distinct from `TB_AGENT_TOKEN`."""
    if request is None or not human_tok:
        return False
    else:
        pass
    if agent_tok and _tokens_equal(agent_tok, human_tok):
        return False
    else:
        pass
    if (request.headers.get("X-TB-Agent-Token") or "").strip():
        return False
    else:
        pass
    supplied = _extract_human_token_supplied(request)
    return _tokens_equal(supplied, human_tok)


def check_write_token(
    x_tb_write_token: str | None,
    authorization: str | None,
    *,
    x_tb_agent_token: str | None = None,
    x_tb_human_token: str | None = None,
) -> None:
    """Enforce agent/human dual tokens (or deprecated `TB_WRITE_TOKEN`) on standard write routes.

    Priority when `TB_AGENT_TOKEN` or `TB_HUMAN_TOKEN` is configured: require match against either.
    Legacy fallback: when neither dual token is configured and `TB_WRITE_TOKEN` is set, validate
    against `TB_WRITE_TOKEN` and emit a throttled deprecation warning.
    When none of the 3 tokens is configured, local loopback development remains open for
    agent-level writes (NEVER for privileged human OOS unseal / publish / promote routes).
    """
    if x_tb_agent_token is None and x_tb_human_token is None:
        ctx_tokens = _REQUEST_WRITE_TOKENS.get()
        if ctx_tokens is not None:
            x_tb_agent_token, x_tb_human_token = ctx_tokens
        else:
            pass
    else:
        pass

    agent_tok, human_tok, legacy_tok = _configured_tokens()
    if agent_tok or human_tok:
        supplied = _extract_write_token_supplied(
            x_tb_agent_token,
            x_tb_human_token,
            x_tb_write_token,
            authorization,
        )
        if not (_tokens_equal(supplied, agent_tok) or _tokens_equal(supplied, human_tok)):
            raise HTTPException(
                401,
                f"写入操作需要有效的 {AGENT_TOKEN_ENV} 或 {HUMAN_TOKEN_ENV} 凭证",
            )
        else:
            pass
    elif legacy_tok:
        _warn_legacy_write_token(legacy_tok)
        supplied = _extract_write_token_supplied(
            x_tb_agent_token,
            x_tb_human_token,
            x_tb_write_token,
            authorization,
        )
        if not _tokens_equal(supplied, legacy_tok):
            raise HTTPException(401, f"写入操作需要有效的 {LEGACY_WRITE_TOKEN_ENV} 凭证")
        else:
            pass
    else:
        return


async def require_write_token(request: Request) -> AsyncIterator[None]:
    """FastAPI dependency enforcing agent/human (or legacy write) token on mutating HTTP routes."""
    x_agent = request.headers.get("X-TB-Agent-Token")
    x_human = request.headers.get("X-TB-Human-Token")
    check_write_token(
        request.headers.get("X-TB-Write-Token"),
        request.headers.get("Authorization"),
        x_tb_agent_token=x_agent,
        x_tb_human_token=x_human,
    )
    ctx_tok = _REQUEST_WRITE_TOKENS.set((x_agent, x_human))
    try:
        yield
    finally:
        _REQUEST_WRITE_TOKENS.reset(ctx_tok)


require_agent_or_human_token = require_write_token


def resolve_oos_peek_policy() -> str:
    """Return active OOS peek/publish gate policy (`human_only` default fail-closed)."""
    raw = os.environ.get(OOS_PEEK_POLICY_ENV, "").strip().lower()
    if not raw:
        return "human_only"
    elif raw in VALID_OOS_PEEK_POLICIES:
        return raw
    else:
        # Fail closed on unrecognized policy values.
        return "human_only"


def resolve_request_actor(
    request: Request | None,
    *,
    explicit_actor: str | None = None,
    default: str = "agent",
) -> str:
    """Resolve effective actor (`human` | `agent`) fail-closed (`agent` by default).

    Fail-closed rules:
    - An `X-TB-Actor: agent` header or supplied `TB_AGENT_TOKEN` can NEVER be elevated to `human`.
    - A valid `TB_HUMAN_TOKEN` (without explicit `agent` actor or `X-TB-Agent-Token`) proves
      `human`.
    - Missing or invalid actor headers/fields default to `agent`.
    """
    agent_tok, human_tok, _ = _configured_tokens()
    hdr = (request.headers.get("X-TB-Actor") or "").strip().lower() if request is not None else ""
    if (
        hdr == "agent"
        or _request_presents_agent_token(request, agent_tok)
        or (explicit_actor is not None and explicit_actor.strip().lower() == "agent")
    ):
        return "agent"
    elif _request_presents_human_token(request, human_tok, agent_tok):
        return "human"
    elif explicit_actor is not None and explicit_actor.strip():
        cand = explicit_actor.strip().lower()
    elif hdr:
        cand = hdr
    else:
        cand = default.strip().lower()
    if cand in ("human", "agent"):
        return cand
    else:
        return "agent"


def require_human_privilege(
    request: Request | None,
    *,
    action: str,
    explicit_actor: str | None = None,
) -> str:
    """Enforce physical isolation on privileged human-only OOS unseal / publish / promote routes.

    Returns the cryptographically/policy-verified actor (`"human"`) or raises HTTP `403`.
    """
    policy = resolve_oos_peek_policy()
    agent_tok, human_tok, legacy_tok = _configured_tokens()

    if agent_tok and human_tok and _tokens_equal(agent_tok, human_tok):
        raise HTTPException(
            status_code=403,
            detail=(
                f"安全配置错误：{HUMAN_TOKEN_ENV} 不得与 {AGENT_TOKEN_ENV} 相同，"
                f"拒绝执行特权操作 {action}"
            ),
        )
    else:
        pass

    hdr_agent = (
        (request.headers.get("X-TB-Agent-Token") or "").strip() if request is not None else ""
    )
    if _request_presents_agent_token(request, agent_tok) or bool(hdr_agent):
        raise HTTPException(
            status_code=403,
            detail=(
                f"{AGENT_TOKEN_ENV} 物理隔离：代理密钥永久禁止执行 {action}，"
                f"必须由人工使用 {HUMAN_TOKEN_ENV} 执行"
            ),
        )
    else:
        pass

    hdr_actor = (
        (request.headers.get("X-TB-Actor") or "").strip().lower() if request is not None else ""
    )
    if hdr_actor == "agent":
        raise HTTPException(
            status_code=403,
            detail=f"X-TB-Actor=agent 禁止执行特权操作 {action}，请由人工确认执行",
        )
    elif explicit_actor is not None and explicit_actor.strip().lower() == "agent":
        raise HTTPException(
            status_code=403,
            detail=f"actor=agent 禁止执行特权操作 {action}，请由人工确认执行",
        )
    else:
        pass

    human_supplied = _extract_human_token_supplied(request)

    if human_tok:
        if not _tokens_equal(human_supplied, human_tok):
            raise HTTPException(
                status_code=403,
                detail=(
                    f"特权操作 {action} 需要有效的 {HUMAN_TOKEN_ENV}"
                    "（X-TB-Human-Token / Authorization: Bearer）"
                ),
            )
        else:
            return "human"
    elif agent_tok:
        raise HTTPException(
            status_code=403,
            detail=(
                f"当前仅配置了 {AGENT_TOKEN_ENV} 而未配置 {HUMAN_TOKEN_ENV}，"
                f"禁止执行特权操作 {action}"
            ),
        )
    elif legacy_tok:
        _warn_legacy_write_token(legacy_tok)
        if policy == "human_only":
            raise HTTPException(
                status_code=403,
                detail=(
                    f"{OOS_PEEK_POLICY_ENV}=human_only：已弃用的 {LEGACY_WRITE_TOKEN_ENV} "
                    f"禁止执行特权操作 {action}，必须配置独立的 {HUMAN_TOKEN_ENV}"
                ),
            )
        else:
            pass
        if not _tokens_equal(human_supplied, legacy_tok):
            raise HTTPException(
                status_code=403,
                detail=(
                    f"特权操作 {action} 缺少有效的 {LEGACY_WRITE_TOKEN_ENV}"
                    f"（已弃用，请迁移至 {HUMAN_TOKEN_ENV}）"
                ),
            )
        else:
            pass
        eff_actor = resolve_request_actor(request, explicit_actor=explicit_actor, default="agent")
        if eff_actor != "human":
            raise HTTPException(
                status_code=403,
                detail=f"特权操作 {action} 需要显式人工主体（actor=human）",
            )
        else:
            return "human"
    else:
        if policy == "human_only":
            raise HTTPException(
                status_code=403,
                detail=(
                    f"{OOS_PEEK_POLICY_ENV}=human_only：执行 {action} 必须配置并提供 "
                    f"{HUMAN_TOKEN_ENV}（禁止未鉴权或伪造 actor=human 执行）"
                ),
            )
        else:
            eff_actor = resolve_request_actor(
                request, explicit_actor=explicit_actor, default="agent"
            )
            if eff_actor != "human":
                raise HTTPException(
                    status_code=403,
                    detail=(
                        f"特权操作 {action} 需要显式人工主体（X-TB-Actor: human 或 actor=human）"
                    ),
                )
            else:
                return "human"


def enforce_cli_human_privilege(
    *,
    action: str,
    actor: str,
    explicit_actor: bool = False,
) -> str:
    """Enforce physical human-privilege isolation for direct local `--db` CLI execution.

    Under default `TB_OOS_PEEK_POLICY=human_only`, bare `--actor human` is NOT trusted: a
    non-empty `TB_HUMAN_TOKEN` environment variable (distinct from `TB_AGENT_TOKEN`) is mandatory.
    Raises `HTTPException(403)` (mapped by CLI to exit code `14`) on any violation.
    """
    policy = resolve_oos_peek_policy()
    agent_tok, human_tok, legacy_tok = _configured_tokens()
    norm_actor = actor.strip().lower()

    if agent_tok and human_tok and _tokens_equal(agent_tok, human_tok):
        raise HTTPException(
            status_code=403,
            detail=(
                f"安全配置错误：{HUMAN_TOKEN_ENV} 不得与 {AGENT_TOKEN_ENV} 相同，"
                f"拒绝执行特权操作 {action}"
            ),
        )
    else:
        pass

    if explicit_actor and norm_actor != "human":
        raise HTTPException(
            status_code=403,
            detail=f"显式声明 actor={norm_actor or 'agent'} 禁止执行特权操作 {action}",
        )
    else:
        pass

    if agent_tok and not human_tok:
        raise HTTPException(
            status_code=403,
            detail=(
                f"{AGENT_TOKEN_ENV} 物理隔离：仅配置代理密钥时永久禁止执行 {action}，"
                f"必须提供 {HUMAN_TOKEN_ENV}"
            ),
        )
    else:
        pass

    if policy == "human_only":
        if human_tok:
            return "human"
        elif legacy_tok:
            _warn_legacy_write_token(legacy_tok)
            raise HTTPException(
                status_code=403,
                detail=(
                    f"{OOS_PEEK_POLICY_ENV}=human_only：本地直连执行 {action} 禁止使用已弃用的 "
                    f"{LEGACY_WRITE_TOKEN_ENV}，必须在环境变量中配置独立的 {HUMAN_TOKEN_ENV}"
                ),
            )
        else:
            raise HTTPException(
                status_code=403,
                detail=(
                    f"{OOS_PEEK_POLICY_ENV}=human_only：本地直连执行 {action} 禁止信任裸 "
                    f"--actor human，必须在环境变量中配置 {HUMAN_TOKEN_ENV}"
                ),
            )
    else:
        if human_tok:
            return "human"
        elif norm_actor == "human":
            if legacy_tok:
                _warn_legacy_write_token(legacy_tok)
            else:
                pass
            return "human"
        else:
            raise HTTPException(
                status_code=403,
                detail=(
                    f"特权操作 {action} 需要显式人工主体（--actor human 或配置 {HUMAN_TOKEN_ENV}）"
                ),
            )


def enforce_oos_peek_policy(
    actor: str,
    *,
    action: str,
    request: Request | None = None,
) -> str:
    """Enforce OOS unseal / publish / promote privilege policy (delegates to fail-closed guards)."""
    if request is not None:
        return require_human_privilege(request, action=action, explicit_actor=actor)
    else:
        return enforce_cli_human_privilege(action=action, actor=actor, explicit_actor=True)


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
