"""Isolated DeepSeek Active Command Harness Sidecar FastAPI server v9.0 (`127.0.0.1:4201`)."""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from sidecar import action_store, context_pack, deepseek_client, tb_client, tool_harness

RESEARCH_INBOX_ENV = "TB_RESEARCH_INBOX_DIR"
SIDECAR_CACHE_DIR_ENV = "TB_SIDECAR_CACHE_DIR"
HARNESS_VERSION = "9.0"

logger = logging.getLogger("sidecar.server")

_INBOX_FILE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}\.json$")
_LOOPBACK_ORIGIN_RE = re.compile(
    r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$", re.IGNORECASE
)
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_FS_PATH_LEAK_RE = re.compile(
    r"(?:/[Uu]sers/|/[Hh]ome/|/[Tt]mp/|/[Ee]tc/|/[Vv]ar/|/[Pp]rivate/|/[Oo]pt/|/[Rr]oot/|"
    r"[A-Za-z]:\\|\.local/|file://|"
    r"(?:^|[\s'\"(=:])/(?!api/)[A-Za-z0-9._-]+/[A-Za-z0-9._/-]+)"
)


class _StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChatMessageModel(_StrictBody):
    role: Literal["user", "assistant"]
    content: str


class SidecarChatRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    message: str = Field(min_length=1, max_length=4000)
    mode: Literal["fast", "deep"] = "fast"
    history: list[ChatMessageModel] = Field(default_factory=list)
    context: dict[str, Any] | None = None
    ui_context: dict[str, Any] | None = None
    conversation_id: str | None = None


class ActionConfirmRequest(_StrictBody):
    confirm_nonce: str = Field(min_length=1, max_length=256)


class ActionCancelRequest(_StrictBody):
    confirm_nonce: str | None = None


def _safe_http_detail(
    fallback: str,
    exc: Exception,
    *,
    sensitive_paths: tuple[str, ...] = (),
) -> str:
    """Log full internal error server-side and return a path-free HTTP detail string."""
    logger.warning("%s (%s: %s)", fallback, type(exc).__name__, exc)
    msg = str(exc).strip()
    if not msg or "\\" in msg or _FS_PATH_LEAK_RE.search(msg) is not None:
        return fallback
    else:
        pass
    for raw in sensitive_paths:
        cleaned = raw.strip()
        if cleaned and cleaned in msg:
            return fallback
        else:
            pass
    return msg


def _is_loopback_origin(raw_origin: str, request_host: str) -> bool:
    cleaned = raw_origin.strip().rstrip("/")
    if not cleaned or cleaned.lower() == "null":
        return False
    elif _LOOPBACK_ORIGIN_RE.fullmatch(cleaned) is not None:
        return True
    else:
        return bool(
            request_host
            and cleaned.lower()
            in (f"http://{request_host.lower()}", f"https://{request_host.lower()}")
        )


def _enforce_post_csrf_guard(request: Request) -> None:
    """Strict CSRF / Origin / Content-Type guard for all `POST /ai/*` endpoints."""
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site == "cross-site":
        raise HTTPException(status_code=403, detail="Cross-site POST request blocked by CSRF guard")
    else:
        pass
    content_type = (request.headers.get("content-type") or "").strip().lower()
    if not content_type.startswith("application/json"):
        raise HTTPException(
            status_code=415,
            detail="Content-Type must be application/json for POST /ai/* endpoints",
        )
    else:
        pass
    req_host = (request.headers.get("host") or "").strip()
    origin = (request.headers.get("origin") or "").strip()
    if origin:
        if not _is_loopback_origin(origin, req_host):
            raise HTTPException(status_code=403, detail="Origin not allowed by Sidecar CSRF guard")
        else:
            pass
    else:
        referer = (request.headers.get("referer") or "").strip()
        if referer:
            parts = referer.split("/")
            ref_origin = f"{parts[0]}//{parts[2]}" if len(parts) >= 3 else ""
            if not _is_loopback_origin(ref_origin, req_host):
                raise HTTPException(
                    status_code=403, detail="Referer not allowed by Sidecar CSRF guard"
                )
            else:
                pass
        else:
            pass


class SidecarRuntime:
    """In-process state container (injectable for deterministic offline testing)."""

    def __init__(
        self,
        *,
        tb_client: context_pack.TradingBoardReadClient | None = None,
        ds_client: deepseek_client.DeepSeekClient | None = None,
        inbox_dir: str | Path | None = None,
        cache_dir: str | Path | None = None,
        proposals: action_store.ActionStore | None = None,
        job_queue: action_store.SingleSlotJobQueue | None = None,
    ) -> None:
        self.tb_client = tb_client
        self.ds_client = ds_client
        self.inbox_dir = inbox_dir
        self.cache_dir = cache_dir
        self._action_store = (
            proposals
            if proposals is not None
            else action_store.ActionStore(cache_dir=self.get_cache_dir())
        )
        self._job_queue = job_queue if job_queue is not None else action_store.SingleSlotJobQueue()

    def get_tb_client(self) -> context_pack.TradingBoardReadClient:
        return self.tb_client if self.tb_client is not None else tb_client.TradingBoardClient()

    def get_core_client(self) -> tb_client.TradingBoardClient:
        """Return a Ring 0/1 allowlisted `TradingBoardClient` (wrapping read clients)."""
        if isinstance(self.tb_client, tb_client.TradingBoardClient):
            return self.tb_client
        elif self.tb_client is not None:
            return tb_client.TradingBoardClient(
                base_url=self.tb_client.base_url,
                agent_token=self.tb_client._agent_token,
                timeout=self.tb_client.timeout,
                opener=self.tb_client._opener,
            )
        else:
            return tb_client.TradingBoardClient()

    def get_ds_client(self) -> deepseek_client.DeepSeekClient:
        return self.ds_client if self.ds_client is not None else deepseek_client.DeepSeekClient()

    def get_action_store(self) -> action_store.ActionStore:
        return self._action_store

    def get_job_queue(self) -> action_store.SingleSlotJobQueue:
        return self._job_queue

    def _env_path(self, override: str | Path | None, env_key: str) -> Path | None:
        raw = (
            str(override).strip()
            if override is not None
            else str(os.environ.get(env_key) or "").strip()
        )
        return Path(raw) if raw else None

    def get_inbox_dir(self) -> Path | None:
        return self._env_path(self.inbox_dir, RESEARCH_INBOX_ENV)

    def get_cache_dir(self) -> Path | None:
        return self._env_path(self.cache_dir, SIDECAR_CACHE_DIR_ENV)


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return (
        f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n"
    )


def _read_research_inbox_files(inbox_dir: Path | None, *, days: int) -> dict[str, Any]:
    """Read-only scanner for Loop (b) `inbox/YYYY-MM-DD.json` files (blocks symlink escapes)."""
    clamped = max(1, min(30, int(days)))
    base = {"days_requested": clamped, "oos_accessed": False, "days": [], "promote_ready_cards": []}
    if inbox_dir is None:
        return {"configured": False, **base}
    elif not inbox_dir.is_dir():
        return {"configured": True, **base}
    else:
        pass
    root = inbox_dir.resolve()
    files: list[Path] = []
    for entry in inbox_dir.iterdir():
        if _INBOX_FILE_RE.match(entry.name):
            try:
                res = entry.resolve()
            except OSError:
                continue
            if res.is_relative_to(root) and res.is_file():
                files.append(entry)
            else:
                pass
        else:
            pass
    files.sort(key=lambda p: p.name, reverse=True)
    day_summaries: list[dict[str, Any]] = []
    cards: list[dict[str, Any]] = []
    for path in files[:clamped]:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        else:
            pass
        utc_date = str(raw.get("utc_date") or path.stem)
        day_summaries.append(
            {
                "utc_date": utc_date,
                "status": raw.get("status"),
                "generated_at": raw.get("generated_at"),
                "run_count": int(raw.get("run_count") or 1),
                "oos_accessed": False,
                "budget": raw.get("budget") or {},
                "counts": raw.get("counts") or {},
            }
        )
        for item in raw.get("survivors") if isinstance(raw.get("survivors"), list) else ():
            if not isinstance(item, dict):
                continue
            else:
                pass
            qd = item.get("qualify_data") if isinstance(item.get("qualify_data"), dict) else {}
            s2 = qd.get("stage2") if isinstance(qd.get("stage2"), dict) else {}
            pf = qd.get("prefilter") if isinstance(qd.get("prefilter"), dict) else {}
            obs = pf.get("observed") if isinstance(pf.get("observed"), dict) else {}
            cards.append(
                {
                    "utc_date": utc_date,
                    "kind": str(item.get("kind") or "strategy"),
                    "name": str(item.get("name") or item.get("file") or "unnamed"),
                    "spec_hash": str(item.get("spec_hash") or ""),
                    "strategy_id": qd.get("strategy_id"),
                    "event_id": qd.get("event_id"),
                    "hypothesis_family": qd.get("hypothesis_family"),
                    "oos_accessed": False,
                    "metrics": {
                        "dev_sharpe_b": obs.get("dev_sharpe_b"),
                        "dev_max_dd_pct": obs.get("dev_max_dd_pct"),
                        "fdr_q": s2.get("fdr_q"),
                        "worst_mc_mdd_p95_pct": s2.get("worst_mc_mdd_p95_pct"),
                        "min_trl_passed": s2.get("min_trl_passed"),
                    },
                    "critic": item.get("critic"),
                    "human_next_command": qd.get("human_next_command"),
                }
            )
    return {
        "configured": True,
        "days_requested": clamped,
        "oos_accessed": False,
        "days": day_summaries,
        "promote_ready_cards": cards,
    }


def _sse_stream_headers() -> dict[str, str]:
    return {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def create_app(runtime: SidecarRuntime | None = None, *, enforce_isolation: bool = True) -> FastAPI:
    rt = SidecarRuntime() if runtime is None else runtime

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        _ = context_pack.validate_sidecar_environment() if enforce_isolation else None
        try:
            yield
        finally:
            rt.get_job_queue().shutdown(wait=False)

    api = FastAPI(
        title="TradingBoard Isolated Sidecar AI Command Harness",
        version="9.0.0",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )

    @api.middleware("http")
    async def _post_csrf_middleware(request: Request, call_next: Any) -> Any:
        if request.method.upper() == "POST" and request.url.path.startswith("/ai/"):
            try:
                _enforce_post_csrf_guard(request)
            except HTTPException as exc:
                return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        else:
            pass
        return await call_next(request)

    api.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^http://(127\.0\.0\.1|localhost)(:\d+)?$",
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=[
            "Accept",
            "Cache-Control",
            "Content-Type",
            "X-Requested-With",
            "X-TB-Agent-Token",
        ],
        allow_credentials=False,
    )
    api.state.runtime = rt

    def _sensitive_paths() -> tuple[str, ...]:
        raw_vals = (
            os.environ.get("DEEPSEEK_KEY_FILE") or "",
            os.environ.get(RESEARCH_INBOX_ENV) or "",
            os.environ.get(SIDECAR_CACHE_DIR_ENV) or "",
            str(rt.inbox_dir) if rt.inbox_dir is not None else "",
            str(rt.cache_dir) if rt.cache_dir is not None else "",
        )
        return tuple(v.strip() for v in raw_vals if v.strip())

    def _require_ds_client() -> deepseek_client.DeepSeekClient:
        try:
            ds = rt.get_ds_client()
        except deepseek_client.DeepSeekConfigError as exc:
            raise HTTPException(
                status_code=503,
                detail=_safe_http_detail(
                    "DeepSeek configuration error", exc, sensitive_paths=_sensitive_paths()
                ),
            ) from exc
        if not ds.is_configured():
            raise HTTPException(status_code=503, detail="DeepSeek API key not configured")
        else:
            return ds

    @api.get("/ai/health")
    def ai_health() -> dict[str, Any]:
        tb_reachable = False
        try:
            tb_reachable = isinstance(rt.get_tb_client().get_json("/api/status"), dict)
        except (context_pack.TradingBoardReadError, context_pack.SidecarIsolationError):
            tb_reachable = False
        ds_configured = False
        fast_model = deepseek_client.DEFAULT_FAST_MODEL
        deep_model = deepseek_client.DEFAULT_DEEP_MODEL
        try:
            ds = rt.get_ds_client()
            ds_configured = ds.is_configured()
            fast_model = ds.config.fast_model
            deep_model = ds.config.deep_model
        except deepseek_client.DeepSeekConfigError:
            ds_configured = False
        jobs = rt.get_job_queue()
        return {
            "status": "ok" if (tb_reachable and ds_configured) else "degraded",
            "tb_reachable": tb_reachable,
            "deepseek_configured": ds_configured,
            "fast_model": fast_model,
            "deep_model": deep_model,
            "harness_version": HARNESS_VERSION,
            "active_tools_enabled": True,
            "tools_enabled": True,
            "pending_proposals_count": rt.get_action_store().pending_count(),
            "running_job_id": jobs.running_job_id(),
            "active_jobs": jobs.active_jobs_count(),
        }

    @api.get("/ai/synthesize")
    def ai_synthesize(
        page: str = Query(default="radar"),
        symbol: str = Query(default=""),
        strategy_id: str = Query(default=""),
        mode: Literal["fast", "deep"] = Query(default="fast"),
        q: str = Query(default=""),
    ) -> StreamingResponse:
        ds_client = _require_ds_client()
        try:
            pack = context_pack.build_context_pack(
                rt.get_tb_client(),
                page=page,
                symbol=symbol or None,
                strategy_id=strategy_id or None,
            )
        except context_pack.TradingBoardReadError as exc:
            raise HTTPException(
                status_code=502,
                detail=_safe_http_detail(
                    "TradingBoard unreachable", exc, sensitive_paths=_sensitive_paths()
                ),
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail=_safe_http_detail(
                    "Invalid synthesis query parameter", exc, sensitive_paths=_sensitive_paths()
                ),
            ) from exc
        chosen_model = (
            ds_client.config.deep_model if mode == "deep" else ds_client.config.fast_model
        )
        messages = context_pack.build_llm_messages(pack, question=q, mode=mode)

        def _event_stream() -> Iterator[str]:
            yield _format_sse(
                "meta",
                {
                    "tb_data_hash": pack.pack_hash,
                    "citation": f"[tb_data_hash:{pack.pack_hash[:12]}]",
                    "as_of": pack.as_of,
                    "generation": pack.generation,
                    "page": pack.page,
                    "mode": mode,
                    "model": chosen_model,
                    "oos_accessed": False,
                },
            )
            try:
                for chunk in ds_client.stream_chat(
                    messages,
                    model=chosen_model,
                    temperature=None if mode == "deep" else 0.2,
                    max_tokens=2048,
                ):
                    ctype = str(chunk.get("type") or "")
                    if ctype == "reasoning":
                        yield _format_sse("reasoning", {"text": str(chunk.get("text") or "")})
                    elif ctype == "delta":
                        yield _format_sse("delta", {"text": str(chunk.get("text") or "")})
                    elif ctype == "done":
                        yield _format_sse(
                            "done",
                            {
                                "tb_data_hash": pack.pack_hash,
                                "citation": f"[tb_data_hash:{pack.pack_hash[:12]}]",
                                "finish_reason": chunk.get("finish_reason") or "stop",
                                "usage": chunk.get("usage") or {},
                            },
                        )
                    else:
                        pass
            except (deepseek_client.DeepSeekAPIError, deepseek_client.DeepSeekConfigError) as exc:
                yield _format_sse(
                    "error",
                    {
                        "error": _safe_http_detail(
                            "Upstream DeepSeek stream failed",
                            exc,
                            sensitive_paths=_sensitive_paths(),
                        )
                    },
                )

        return StreamingResponse(
            _event_stream(), media_type="text/event-stream", headers=_sse_stream_headers()
        )

    @api.get("/ai/research-inbox")
    def ai_research_inbox(days: int = Query(default=7, ge=1, le=30)) -> dict[str, Any]:
        return _read_research_inbox_files(rt.get_inbox_dir(), days=days)

    @api.post("/ai/chat")
    def ai_chat(body: SidecarChatRequest, request: Request) -> StreamingResponse:
        _enforce_post_csrf_guard(request)
        ds_client = _require_ds_client()
        core_client = rt.get_core_client()
        merged_ui_context = body.context if body.context is not None else body.ui_context
        history_dicts = [m.model_dump() for m in body.history]

        def _chat_stream() -> Iterator[str]:
            try:
                for ev_name, ev_data in tool_harness.stream_harness_chat(
                    message=body.message,
                    history=history_dicts,
                    mode=body.mode,
                    ui_context=merged_ui_context,
                    conversation_id=body.conversation_id,
                    client=core_client,
                    ds_client=ds_client,
                    store=rt.get_action_store(),
                    inbox_reader=lambda d: _read_research_inbox_files(rt.get_inbox_dir(), days=d),
                ):
                    yield _format_sse(ev_name, ev_data)
            except (
                deepseek_client.DeepSeekAPIError,
                deepseek_client.DeepSeekConfigError,
                tb_client.TradingBoardClientError,
                context_pack.SidecarIsolationError,
                ValueError,
            ) as exc:
                yield _format_sse(
                    "error",
                    {
                        "error": _safe_http_detail(
                            "Sidecar chat stream failed",
                            exc,
                            sensitive_paths=_sensitive_paths(),
                        )
                    },
                )

        return StreamingResponse(
            _chat_stream(), media_type="text/event-stream", headers=_sse_stream_headers()
        )

    def _map_store_err(exc: Exception, verb: str) -> HTTPException:
        if isinstance(exc, action_store.ProposalNotFoundError):
            return HTTPException(404, _safe_http_detail("Action proposal not found", exc))
        elif isinstance(exc, action_store.ProposalExpiredError):
            return HTTPException(410, _safe_http_detail("Action proposal has expired", exc))
        elif isinstance(exc, action_store.ProposalNonceError):
            return HTTPException(403, _safe_http_detail("Invalid confirm_nonce", exc))
        else:
            return HTTPException(409, _safe_http_detail(f"Action proposal cannot be {verb}", exc))

    def _check_id(raw: str, label: str) -> str:
        cleaned = raw.strip()
        if _SAFE_ID_RE.fullmatch(cleaned) is None:
            raise HTTPException(status_code=400, detail=f"Invalid {label}")
        else:
            return cleaned

    def _err_resp(code: int, fallback: str, exc: Exception) -> HTTPException:
        return HTTPException(
            code, _safe_http_detail(fallback, exc, sensitive_paths=_sensitive_paths())
        )

    @api.post("/ai/actions/{proposal_id}/confirm")
    def ai_action_confirm(
        proposal_id: str, body: ActionConfirmRequest, request: Request
    ) -> dict[str, Any]:
        _enforce_post_csrf_guard(request)
        clean_id, store = _check_id(proposal_id, "proposal_id"), rt.get_action_store()
        try:
            proposal = store.consume_for_confirm(clean_id, body.confirm_nonce)
        except (
            action_store.ProposalNotFoundError,
            action_store.ProposalExpiredError,
            action_store.ProposalNonceError,
            action_store.ProposalStateError,
        ) as exc:
            raise _map_store_err(exc, "confirmed") from exc
        try:
            ds_client = rt.get_ds_client()
        except deepseek_client.DeepSeekConfigError:
            ds_client = deepseek_client.DeepSeekClient(
                deepseek_client.DeepSeekConfig(
                    deepseek_client.DEFAULT_API_BASE,
                    deepseek_client.DEFAULT_FAST_MODEL,
                    deepseek_client.DEFAULT_DEEP_MODEL,
                    None,
                )
            )
        try:
            out = tool_harness.execute_confirmed_proposal(
                proposal,
                client=rt.get_core_client(),
                ds_client=ds_client,
                job_queue=rt.get_job_queue(),
            )
        except context_pack.SidecarIsolationError as exc:
            store.mark_failed(proposal.proposal_id)
            raise _err_resp(403, "Blocked by Sidecar Ring 2 isolation wall", exc) from exc
        except tb_client.TradingBoardClientError as exc:
            store.mark_failed(proposal.proposal_id)
            code = exc.status_code if exc.status_code in (400, 404, 409, 412, 422) else 502
            raise _err_resp(code, "TradingBoard Core rejected confirmed action", exc) from exc
        except Exception as exc:
            store.mark_failed(proposal.proposal_id)
            raise _err_resp(500, "Failed to execute confirmed action", exc) from exc
        store.record_execution(
            proposal.proposal_id,
            result=out.get("result"),
            new_generation=out.get("new_generation"),
            job_id=out.get("job_id"),
        )
        return out

    @api.post("/ai/actions/{proposal_id}/cancel")
    def ai_action_cancel(
        proposal_id: str, request: Request, body: ActionCancelRequest | None = None
    ) -> dict[str, Any]:
        _enforce_post_csrf_guard(request)
        clean_id = _check_id(proposal_id, "proposal_id")
        try:
            cancelled = rt.get_action_store().cancel_proposal(
                clean_id, confirm_nonce=body.confirm_nonce if body is not None else None
            )
        except (
            action_store.ProposalNotFoundError,
            action_store.ProposalExpiredError,
            action_store.ProposalNonceError,
            action_store.ProposalStateError,
        ) as exc:
            raise _map_store_err(exc, "cancelled") from exc
        return {"ok": True, "proposal_id": cancelled.proposal_id, "status": cancelled.status}

    @api.get("/ai/jobs/{job_id}")
    def ai_job_status(job_id: str) -> dict[str, Any]:
        job = rt.get_job_queue().get_job(_check_id(job_id, "job_id"))
        if job is None:
            raise HTTPException(status_code=404, detail="Background job not found")
        else:
            return job.to_dict()

    return api


app = create_app()
