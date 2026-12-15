"""Dual-transport (`--db` direct SQLite vs `--api` HTTP JSON), actor metadata, and stdin I/O."""

from __future__ import annotations

import argparse
import hmac
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import httpx

from app.cli.errors import (
    CliError,
    data_or_sla_error,
    from_http_status,
    not_found_error,
    validation_error,
)

ActorType = Literal["agent", "human"]
OutputFormat = Literal["json", "md"]

AGENT_TOKEN_ENV = "TB_AGENT_TOKEN"
HUMAN_TOKEN_ENV = "TB_HUMAN_TOKEN"
DEFAULT_WRITE_TOKEN_ENV = "TB_WRITE_TOKEN"
API_URL_ENV = "TRADINGBOARD_API_URL"
ACTOR_ENV = "TB_ACTOR"
ACTOR_ID_ENV = "TB_ACTOR_ID"
DEFAULT_API_TIMEOUT_SECONDS = 180.0
_ENV_VAR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_VALID_ACTORS = frozenset({"agent", "human"})


@dataclass(frozen=True)
class ActorContext:
    type: ActorType
    id: str | None = None

    def to_dict(self) -> dict[str, str | None]:
        return {"type": self.type, "id": self.id}


@dataclass(frozen=True)
class CliRuntime:
    output_format: OutputFormat
    compact: bool
    db_path: Path | None
    api_url: str | None
    write_token_env: str
    dry_run: bool
    actor: ActorContext
    explicit_db: bool
    explicit_api: bool
    explicit_write_token_env: bool = False
    explicit_actor: bool = False

    def resolve_agent_token(self) -> str | None:
        raw = os.environ.get(AGENT_TOKEN_ENV, "").strip()
        return raw if raw else None

    def resolve_human_token(self) -> str | None:
        raw = os.environ.get(HUMAN_TOKEN_ENV, "").strip()
        return raw if raw else None

    def resolve_legacy_write_token(self) -> str | None:
        raw = os.environ.get(self.write_token_env, "").strip()
        return raw if raw else None

    def resolve_write_token(self) -> str | None:
        if self.explicit_write_token_env:
            return self.resolve_legacy_write_token()
        else:
            return (
                self.resolve_agent_token()
                or self.resolve_human_token()
                or self.resolve_legacy_write_token()
            )

    def resolve_effective_actor(self, *, privileged: bool = False) -> ActorType:
        if not privileged or self.explicit_actor:
            return self.actor.type
        else:
            agent_tok = self.resolve_agent_token()
            human_tok = self.resolve_human_token()
            if human_tok and not (agent_tok and hmac.compare_digest(agent_tok, human_tok)):
                return "human"
            else:
                return "agent"

    def resolve_write_headers(self, *, privileged: bool = False) -> dict[str, str]:
        """Build auth token headers without ever upgrading `TB_AGENT_TOKEN` into human privilege."""
        if self.explicit_write_token_env:
            tok = self.resolve_legacy_write_token()
            if not tok:
                return {}
            elif self.write_token_env == HUMAN_TOKEN_ENV:
                return {"X-TB-Human-Token": tok}
            elif self.write_token_env == AGENT_TOKEN_ENV:
                return {"X-TB-Agent-Token": tok}
            else:
                return {"X-TB-Write-Token": tok}
        else:
            pass

        agent_tok = self.resolve_agent_token()
        human_tok = self.resolve_human_token()
        legacy_tok = self.resolve_legacy_write_token()

        if privileged:
            if self.explicit_actor and self.actor.type == "agent":
                return {"X-TB-Agent-Token": agent_tok} if agent_tok else {}
            elif human_tok:
                if agent_tok and hmac.compare_digest(agent_tok, human_tok):
                    return {"X-TB-Human-Token": human_tok, "X-TB-Agent-Token": agent_tok}
                else:
                    return {"X-TB-Human-Token": human_tok}
            elif agent_tok:
                return {"X-TB-Agent-Token": agent_tok}
            elif legacy_tok:
                return {"X-TB-Write-Token": legacy_tok}
            else:
                return {}
        else:
            if agent_tok:
                return {"X-TB-Agent-Token": agent_tok}
            elif human_tok:
                return {"X-TB-Human-Token": human_tok}
            elif legacy_tok:
                return {"X-TB-Write-Token": legacy_tok}
            else:
                return {}

    def use_api(self) -> bool:
        """True when dual-transport commands should talk over HTTP rather than direct SQLite."""
        if self.explicit_api:
            return True
        elif self.explicit_db:
            return False
        else:
            return bool(
                self.api_url is not None and not os.environ.get("TRADINGBOARD_DB", "").strip()
            )

    def api_base_url(self) -> str:
        if self.api_url is None:
            raise validation_error("未指定 --api 或 TRADINGBOARD_API_URL")
        else:
            return self.api_url


def validate_api_url(raw_url: str) -> str:
    cleaned = raw_url.strip().rstrip("/")
    if not cleaned:
        raise validation_error("参数无效：--api URL 不能为空", code="invalid_api_url")
    else:
        pass
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise validation_error(
            f"参数无效：--api 必须是合法的 http(s) URL（收到 {raw_url!r}）",
            code="invalid_api_url",
        )
    else:
        pass
    return cleaned


def resolve_runtime(args: argparse.Namespace) -> CliRuntime:
    """Resolve global CLI flags & environment defaults into a validated `CliRuntime`."""
    explicit_format = getattr(args, "format", None)
    json_flag = bool(getattr(args, "json_mode", False))
    if json_flag and explicit_format == "md":
        raise validation_error(
            "参数无效：--json 与 --format md 不能同时指定",
            code="conflicting_flags",
        )
    else:
        pass
    output_format: OutputFormat = "md" if explicit_format == "md" else "json"

    db_path: Path | None = getattr(args, "db", None)
    raw_api: str | None = getattr(args, "api", None)
    explicit_db = db_path is not None
    explicit_api = raw_api is not None
    if explicit_db and explicit_api:
        raise validation_error(
            "参数无效：--db 与 --api 不能同时指定",
            code="conflicting_flags",
        )
    else:
        pass

    api_url: str | None
    if raw_api is not None:
        api_url = validate_api_url(raw_api)
    elif explicit_db:
        api_url = None
    else:
        env_api = os.environ.get(API_URL_ENV, "").strip()
        api_url = validate_api_url(env_api) if env_api else None

    raw_token_env = getattr(args, "write_token_env", None)
    explicit_write_token_env = raw_token_env is not None
    token_env_raw = raw_token_env or DEFAULT_WRITE_TOKEN_ENV
    token_env = str(token_env_raw).strip()
    if not _ENV_VAR_RE.fullmatch(token_env):
        raise validation_error(
            f"参数无效：--write-token-env 必须是合法环境变量名（收到 {token_env_raw!r}）",
            code="invalid_env_var_name",
        )
    else:
        pass

    raw_actor = getattr(args, "actor", None)
    if raw_actor is None:
        env_actor = os.environ.get(ACTOR_ENV, "").strip().lower()
        if not env_actor:
            actor_type: ActorType = "agent"
            explicit_actor = False
        elif env_actor in _VALID_ACTORS:
            actor_type = env_actor  # type: ignore[assignment]
            explicit_actor = True
        else:
            raise validation_error(
                f"环境变量 {ACTOR_ENV} 无效：{env_actor!r}（仅支持 agent 或 human）",
                code="invalid_actor",
            )
    else:
        actor_type = raw_actor
        explicit_actor = True

    raw_actor_id = getattr(args, "actor_id", None)
    if raw_actor_id is not None:
        actor_id: str | None = str(raw_actor_id).strip() or None
    else:
        actor_id = os.environ.get(ACTOR_ID_ENV, "").strip() or None

    return CliRuntime(
        output_format=output_format,
        compact=bool(getattr(args, "compact", False)),
        db_path=db_path,
        api_url=api_url,
        write_token_env=token_env,
        dry_run=bool(getattr(args, "dry_run", False)),
        actor=ActorContext(type=actor_type, id=actor_id),
        explicit_db=explicit_db,
        explicit_api=explicit_api,
        explicit_write_token_env=explicit_write_token_env,
        explicit_actor=explicit_actor,
    )


def read_spec_text(spec_arg: str | Path, *, label: str = "规格文件") -> str:
    """Read UTF-8 JSON text from a file path or from `sys.stdin` when `spec_arg` is `'-'`."""
    raw_str = str(spec_arg).strip()
    if raw_str == "-":
        text = sys.stdin.read()
        if not text.strip():
            raise validation_error(
                f"参数无效：标准输入（stdin）为空，无法读取{label}",
                code="empty_stdin",
            )
        else:
            return text
    else:
        path = Path(spec_arg)
        if not path.is_file():
            raise not_found_error(f"{label}不存在：{path}", code="spec_file_not_found")
        else:
            pass
        try:
            return path.read_text(encoding="utf-8")
        except OSError as exc:
            raise validation_error(
                f"无法读取{label}（{path}）：{exc}",
                code="spec_read_error",
            ) from exc


def _extract_http_error_detail(resp: httpx.Response) -> tuple[str, str | None, dict[str, Any]]:
    fallback = f"HTTP {resp.status_code}"
    try:
        body = resp.json()
    except ValueError:
        text = resp.text.strip()
        return (text or fallback), None, {}

    if isinstance(body, Mapping):
        err_obj = body.get("error")
        if isinstance(err_obj, Mapping) and isinstance(err_obj.get("message"), str):
            code_val = err_obj.get("code")
            det = err_obj.get("details")
            return (
                str(err_obj["message"]),
                str(code_val) if isinstance(code_val, str) else None,
                dict(det) if isinstance(det, Mapping) else {},
            )
        else:
            pass
        detail = body.get("detail")
        if isinstance(detail, str) and detail.strip():
            return detail.strip(), None, {}
        elif isinstance(detail, list) and detail:
            msgs: list[str] = []
            for item in detail:
                if isinstance(item, Mapping) and isinstance(item.get("msg"), str):
                    loc = item.get("loc")
                    loc_str = ".".join(str(p) for p in loc) if isinstance(loc, list) else ""
                    msgs.append(f"{loc_str}: {item['msg']}" if loc_str else str(item["msg"]))
                else:
                    pass
            return ("；".join(msgs) if msgs else fallback), None, {"errors": detail}
        elif isinstance(detail, Mapping):
            msg = str(detail.get("message") or fallback)
            code_val = detail.get("code")
            return msg, (str(code_val) if isinstance(code_val, str) else None), dict(detail)
        else:
            return fallback, None, {}
    else:
        return fallback, None, {}


class ApiClient:
    """Thin HTTP JSON transport client for `tb --api <url>` commands."""

    def __init__(
        self,
        base_url: str,
        *,
        write_token: str | None = None,
        agent_token: str | None = None,
        human_token: str | None = None,
        actor: str | None = None,
        actor_id: str | None = None,
        timeout: float = DEFAULT_API_TIMEOUT_SECONDS,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = validate_api_url(base_url)
        self.write_token = write_token
        self.agent_token = agent_token
        self.human_token = human_token
        self.actor = actor
        self.actor_id = actor_id
        self.timeout = timeout
        self._injected = client

    def _headers(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        headers: dict[str, str] = {"Accept": "application/json"}
        if self.agent_token:
            headers["X-TB-Agent-Token"] = self.agent_token
        else:
            pass
        if self.human_token:
            headers["X-TB-Human-Token"] = self.human_token
        else:
            pass
        if self.write_token:
            headers["X-TB-Write-Token"] = self.write_token
        else:
            pass
        if self.actor:
            headers["X-TB-Actor"] = self.actor
        else:
            pass
        if self.actor_id:
            headers["X-TB-Actor-Id"] = self.actor_id
        else:
            pass
        if extra is not None:
            headers.update(extra)
        else:
            pass
        return headers

    def request_json(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        owns = self._injected is None
        http = (
            self._injected
            if self._injected is not None
            else httpx.Client(base_url=self.base_url, timeout=self.timeout)
        )
        try:
            try:
                resp = http.request(
                    method,
                    path,
                    params=params,
                    json=json_body,
                    headers=self._headers(headers),
                )
            except httpx.HTTPError as exc:
                raise data_or_sla_error(
                    f"无法连接 TradingBoard API（{self.base_url}{path}）：{exc}",
                    code="api_connection_error",
                    retryable=True,
                    details={"url": f"{self.base_url}{path}"},
                ) from exc
            if resp.status_code >= 400:
                msg, code, details = _extract_http_error_detail(resp)
                raise from_http_status(
                    resp.status_code,
                    msg,
                    code=code,
                    details={"path": path, **details},
                )
            else:
                pass
            if resp.status_code == 204 or not resp.content:
                return None
            else:
                pass
            try:
                return resp.json()
            except ValueError as exc:
                raise data_or_sla_error(
                    f"TradingBoard API 返回非法 JSON（{path}）",
                    code="api_invalid_json",
                    retryable=False,
                    details={"path": path, "status": resp.status_code},
                ) from exc
        finally:
            if owns:
                http.close()
            else:
                pass

    def get_json(self, path: str, *, params: Mapping[str, Any] | None = None) -> Any:
        return self.request_json("GET", path, params=params)


def build_read_api_client(
    runtime: CliRuntime,
    api_client: ApiClient | None = None,
) -> ApiClient:
    """Build a read-only `ApiClient` that never requires or forwards write/privilege tokens."""
    if api_client is not None:
        return api_client
    else:
        return ApiClient(
            runtime.api_base_url(),
            actor=runtime.actor.type,
            actor_id=runtime.actor.id,
        )


def raise_if_cli_error(exc: Exception) -> None:
    """Re-raise `CliError` untouched; used in helper boundaries."""
    if isinstance(exc, CliError):
        raise exc
    else:
        pass
