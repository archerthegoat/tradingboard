"""Isolated DeepSeek Active Command Harness Sidecar FastAPI server (`127.0.0.1:4201`).

Run under the existing backend environment with zero new dependencies:
    uv run --project backend uvicorn sidecar.server:app --host 127.0.0.1 --port 4201

Hard isolation & 3-Ring security guarantees (`BARE_IF_LIMIT = 0`):
- Refuses to boot if `TB_HUMAN_TOKEN`, `TB_WRITE_TOKEN`, `GITHUB_TOKEN`, or `GH_TOKEN`
  is set in the environment.
- Preserves all v7 GET endpoints (`/ai/health`, `/ai/morning-brief`, `/ai/synthesize`,
  `/ai/research-inbox`) 100% backwards-compatible.
- Adds v8.0 Active Command Harness & Buy-Side Research Analyst endpoints:
  - `POST /ai/chat` (SSE streaming `meta`, `tool_trace`, `rich_card`, `action_proposal`,
    `reasoning`, `delta`, `error`, `done`)
  - `POST /ai/actions/{proposal_id}/confirm` (single-use `confirm_nonce` Ring 1 executor)
  - `POST /ai/actions/{proposal_id}/cancel`
  - `GET /ai/jobs/{job_id}` (1-slot background job polling)
  - `GET /ai/research/triggers` (Stage 3 re-valuation trigger scanner)
  - `POST /ai/research/run-incremental` (explicitly confirmed or cron-triggered incremental run)
- Enforces loopback/same-origin CORS + CSRF/Origin guard (`Sec-Fetch-Site: cross-site` blocked,
  `Content-Type: application/json` required) on EVERY `POST /ai/*` route.
- Never echoes local filesystem paths in ANY HTTP 4xx/5xx or SSE error response.
- Never touches OOS data (`oos_accessed=false`) and never allows `PUT`/`PATCH`/`DELETE` routes.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from sidecar import (
    action_store,
    context_pack,
    deepseek_client,
    holdings_overlay,
    research_analyst,
    tb_client,
    tool_harness,
)

RESEARCH_INBOX_ENV = "TB_RESEARCH_INBOX_DIR"
SIDECAR_CACHE_DIR_ENV = "TB_SIDECAR_CACHE_DIR"
HARNESS_VERSION = "8.0"

logger = logging.getLogger("sidecar.server")

_INBOX_FILE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}\.json$")
_LOOPBACK_ORIGIN_RE = re.compile(
    r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$", re.IGNORECASE
)
_LOOPBACK_HOST_RE = re.compile(
    r"^(127\.0\.0\.1|localhost|\[::1\]|testserver)(:\d+)?$", re.IGNORECASE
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


class RunIncrementalRequest(_StrictBody):
    symbol: str | None = None
    symbols: list[str] | None = None
    max_symbols: int = Field(default=3, ge=1, le=10)
    async_job: bool = True
    dry_run: bool = False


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
    else:
        pass
    if _LOOPBACK_ORIGIN_RE.fullmatch(cleaned) is not None:
        return True
    else:
        pass
    return bool(
        request_host
        and cleaned.lower()
        in (
            f"http://{request_host.lower()}",
            f"https://{request_host.lower()}",
        )
    )


def _enforce_post_csrf_guard(
    request: Request,
    *,
    allow_agent_token_bypass: bool = False,
    expected_agent_token: str = "",
) -> None:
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

    if allow_agent_token_bypass:
        provided_tok = (request.headers.get("x-tb-agent-token") or "").strip()
        has_valid_tok = bool(
            expected_agent_token
            and provided_tok
            and hmac.compare_digest(provided_tok, expected_agent_token)
        )
        has_browser_csrf = (
            request.headers.get("x-requested-with") or ""
        ).strip() == "TradingBoard-Sidecar" and (
            bool(origin) or _LOOPBACK_HOST_RE.fullmatch(req_host) is not None
        )
        if not has_valid_tok and not has_browser_csrf:
            raise HTTPException(
                status_code=403,
                detail=(
                    "POST /ai/research/run-incremental requires X-TB-Agent-Token or "
                    "same-origin X-Requested-With: TradingBoard-Sidecar"
                ),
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
        holdings_file: str | Path | None = None,
        inbox_dir: str | Path | None = None,
        cache_dir: str | Path | None = None,
        proposals: action_store.ActionStore | None = None,
        job_queue: action_store.SingleSlotJobQueue | None = None,
        notifier_fn: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.tb_client = tb_client
        self.ds_client = ds_client
        self.holdings_file = holdings_file
        self.inbox_dir = inbox_dir
        self.cache_dir = cache_dir
        self.morning_brief_cache: dict[tuple[int, str, str], dict[str, Any]] = {}
        self.cached_morning_brief_gen: int | None = None
        self._action_store = (
            proposals
            if proposals is not None
            else action_store.ActionStore(cache_dir=self.get_cache_dir())
        )
        self._job_queue = job_queue if job_queue is not None else action_store.SingleSlotJobQueue()
        self.notifier_fn = notifier_fn

    def get_tb_client(self) -> context_pack.TradingBoardReadClient:
        if self.tb_client is not None:
            return self.tb_client
        else:
            return tb_client.TradingBoardClient()

    def get_core_client(self) -> tb_client.TradingBoardClient:
        """Return a Ring 0/1 allowlisted `TradingBoardClient` (wrapping v7 read clients)."""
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
        if self.ds_client is not None:
            return self.ds_client
        else:
            return deepseek_client.DeepSeekClient()

    def get_action_store(self) -> action_store.ActionStore:
        return self._action_store

    def get_job_queue(self) -> action_store.SingleSlotJobQueue:
        return self._job_queue

    def get_inbox_dir(self) -> Path | None:
        raw = (
            str(self.inbox_dir).strip()
            if self.inbox_dir is not None
            else str(os.environ.get(RESEARCH_INBOX_ENV) or "").strip()
        )
        if not raw:
            return None
        else:
            return Path(raw)

    def get_cache_dir(self) -> Path | None:
        raw = (
            str(self.cache_dir).strip()
            if self.cache_dir is not None
            else str(os.environ.get(SIDECAR_CACHE_DIR_ENV) or "").strip()
        )
        if not raw:
            return None
        else:
            return Path(raw)

    @staticmethod
    def _brief_cache_key(
        generation: int,
        *,
        holdings_as_of: str | None = None,
        latest_news_id: str | None = None,
    ) -> tuple[int, str, str]:
        return (
            int(generation),
            str(holdings_as_of or "").strip(),
            str(latest_news_id or "").strip(),
        )

    @staticmethod
    def _brief_cache_filename(key: tuple[int, str, str]) -> str:
        raw = f"{key[0]}|{key[1]}|{key[2]}"
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
        return f"morning_brief_gen_{key[0]}_{digest}.json"

    def load_cached_brief(
        self,
        generation: int,
        *,
        holdings_as_of: str | None = None,
        latest_news_id: str | None = None,
    ) -> dict[str, Any] | None:
        key = self._brief_cache_key(
            generation,
            holdings_as_of=holdings_as_of,
            latest_news_id=latest_news_id,
        )
        if key in self.morning_brief_cache:
            return dict(self.morning_brief_cache[key])
        else:
            pass
        cdir = self.get_cache_dir()
        if cdir is None:
            return None
        else:
            pass
        cache_file = cdir / self._brief_cache_filename(key)
        if not cache_file.is_file():
            return None
        else:
            pass
        try:
            loaded = json.loads(cache_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if isinstance(loaded, dict) and loaded.get("generation") == generation:
            self.morning_brief_cache[key] = loaded
            self.cached_morning_brief_gen = generation
            return dict(loaded)
        else:
            return None

    def store_cached_brief(
        self,
        generation: int,
        payload: dict[str, Any],
        *,
        holdings_as_of: str | None = None,
        latest_news_id: str | None = None,
    ) -> None:
        key = self._brief_cache_key(
            generation,
            holdings_as_of=holdings_as_of,
            latest_news_id=latest_news_id,
        )
        self.morning_brief_cache[key] = dict(payload)
        self.cached_morning_brief_gen = generation
        cdir = self.get_cache_dir()
        if cdir is None:
            return
        else:
            pass
        try:
            cdir.mkdir(parents=True, exist_ok=True)
            cache_file = cdir / self._brief_cache_filename(key)
            tmp_file = cache_file.with_suffix(f".json.tmp.{os.getpid()}")
            tmp_file.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp_file, cache_file)
        except OSError:
            pass


def _format_sse(event: str, data: dict[str, Any]) -> str:
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {encoded}\n\n"


def _read_research_inbox_files(inbox_dir: Path | None, *, days: int) -> dict[str, Any]:
    """Read-only scanner for Loop (b) `inbox/YYYY-MM-DD.json` files (blocks symlink escapes)."""
    clamped_days = max(1, min(30, int(days)))
    if inbox_dir is None:
        return {
            "configured": False,
            "days_requested": clamped_days,
            "oos_accessed": False,
            "days": [],
            "promote_ready_cards": [],
        }
    else:
        pass
    if not inbox_dir.is_dir():
        return {
            "configured": True,
            "days_requested": clamped_days,
            "oos_accessed": False,
            "days": [],
            "promote_ready_cards": [],
        }
    else:
        pass

    resolved_root = inbox_dir.resolve()
    candidates: list[Path] = []
    for entry in inbox_dir.iterdir():
        if not _INBOX_FILE_RE.match(entry.name):
            continue
        else:
            pass
        try:
            resolved_entry = entry.resolve()
        except OSError:
            continue
        if not resolved_entry.is_relative_to(resolved_root) or not resolved_entry.is_file():
            continue
        else:
            candidates.append(entry)

    candidates.sort(key=lambda p: p.name, reverse=True)

    day_summaries: list[dict[str, Any]] = []
    promote_ready_cards: list[dict[str, Any]] = []

    for path in candidates[:clamped_days]:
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
        survivors = raw.get("survivors")
        if not isinstance(survivors, list):
            continue
        else:
            pass
        for item in survivors:
            if not isinstance(item, dict):
                continue
            else:
                pass
            qd = item.get("qualify_data") if isinstance(item.get("qualify_data"), dict) else {}
            s2 = qd.get("stage2") if isinstance(qd.get("stage2"), dict) else {}
            pref = qd.get("prefilter") if isinstance(qd.get("prefilter"), dict) else {}
            obs = pref.get("observed") if isinstance(pref.get("observed"), dict) else {}
            promote_ready_cards.append(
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
        "days_requested": clamped_days,
        "oos_accessed": False,
        "days": day_summaries,
        "promote_ready_cards": promote_ready_cards,
    }


def create_app(
    runtime: SidecarRuntime | None = None,
    *,
    enforce_isolation: bool = True,
) -> FastAPI:
    """Create the isolated v8.0 DeepSeek Command Harness Sidecar FastAPI application."""
    rt = SidecarRuntime() if runtime is None else runtime

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if enforce_isolation:
            context_pack.validate_sidecar_environment()
        else:
            pass
        try:
            yield
        finally:
            rt.get_job_queue().shutdown(wait=False)

    api = FastAPI(
        title="TradingBoard Isolated Sidecar AI Command Harness",
        version="8.0.0",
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
        vals: list[str] = []
        for raw in (
            os.environ.get("DEEPSEEK_KEY_FILE") or "",
            os.environ.get(holdings_overlay.PRIVATE_HOLDINGS_ENV) or "",
            os.environ.get(RESEARCH_INBOX_ENV) or "",
            os.environ.get(SIDECAR_CACHE_DIR_ENV) or "",
            str(rt.holdings_file) if rt.holdings_file is not None else "",
            str(rt.inbox_dir) if rt.inbox_dir is not None else "",
            str(rt.cache_dir) if rt.cache_dir is not None else "",
        ):
            cleaned = raw.strip()
            if cleaned:
                vals.append(cleaned)
            else:
                pass
        return tuple(vals)

    @api.get("/ai/health")
    def ai_health() -> dict[str, Any]:
        tb_reachable = False
        try:
            status_payload = rt.get_tb_client().get_json("/api/status")
            tb_reachable = isinstance(status_payload, dict)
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

        holdings_active = False
        holdings_as_of: str | None = None
        try:
            loaded_overlay = holdings_overlay.load_holdings_overlay(rt.holdings_file)
            if loaded_overlay is not None:
                holdings_active = True
                raw_as_of = str(loaded_overlay.get("as_of") or "").strip()
                holdings_as_of = raw_as_of if raw_as_of else None
            else:
                holdings_active = False
        except holdings_overlay.HoldingsPrivacyError:
            holdings_active = False
            holdings_as_of = None

        overall_status = "ok" if (tb_reachable and ds_configured) else "degraded"
        jobs = rt.get_job_queue()
        return {
            "status": overall_status,
            "tb_reachable": tb_reachable,
            "deepseek_configured": ds_configured,
            "holdings_overlay_active": holdings_active,
            "holdings_as_of": holdings_as_of,
            "cached_morning_brief_gen": rt.cached_morning_brief_gen,
            "fast_model": fast_model,
            "deep_model": deep_model,
            "harness_version": HARNESS_VERSION,
            "active_tools_enabled": True,
            "tools_enabled": True,
            "pending_proposals_count": rt.get_action_store().pending_count(),
            "running_job_id": jobs.running_job_id(),
            "active_jobs": jobs.active_jobs_count(),
        }

    @api.get("/ai/portfolio/summary")
    def ai_portfolio_summary() -> JSONResponse:
        try:
            loaded_overlay = holdings_overlay.load_holdings_overlay(rt.holdings_file)
        except holdings_overlay.HoldingsPrivacyError as exc:
            raise HTTPException(
                status_code=422,
                detail=_safe_http_detail(
                    "Holdings overlay invalid or unreadable",
                    exc,
                    sensitive_paths=_sensitive_paths(),
                ),
            ) from exc

        if loaded_overlay is None:
            return JSONResponse(content=holdings_overlay.empty_portfolio_summary())
        else:
            pass

        client = rt.get_tb_client()
        extra_warnings: list[str] = []
        radar_payload: Any = None
        news_payload: Any = None
        valuation_payload: Any = None

        try:
            radar_payload = client.get_json("/api/screens/radar")
        except (context_pack.TradingBoardReadError, context_pack.SidecarIsolationError):
            extra_warnings.append("Core radar screen unavailable; joined metrics are partial")

        try:
            news_payload = client.get_json("/api/news/briefs?hours=72")
        except (context_pack.TradingBoardReadError, context_pack.SidecarIsolationError):
            extra_warnings.append("Core news briefs unavailable; 72h catalyst counts omitted")

        try:
            valuation_payload = client.get_json("/api/screens/valuation")
        except (context_pack.TradingBoardReadError, context_pack.SidecarIsolationError):
            valuation_payload = None

        summary = holdings_overlay.build_portfolio_summary(
            loaded_overlay,
            radar_payload=radar_payload if isinstance(radar_payload, dict) else None,
            news_payload=news_payload,
            valuation_payload=valuation_payload if isinstance(valuation_payload, dict) else None,
            extra_warnings=extra_warnings,
        )
        return JSONResponse(content=summary)

    @api.get("/ai/morning-brief")
    def ai_morning_brief(refresh: int = Query(default=0, ge=0, le=1)) -> JSONResponse:
        client = rt.get_tb_client()
        try:
            status_payload = client.get_json("/api/status")
        except context_pack.TradingBoardReadError as exc:
            raise HTTPException(
                status_code=503,
                detail=_safe_http_detail(
                    "TradingBoard unreachable", exc, sensitive_paths=_sensitive_paths()
                ),
            ) from exc

        try:
            loaded_overlay = holdings_overlay.load_holdings_overlay(rt.holdings_file)
        except holdings_overlay.HoldingsPrivacyError as exc:
            raise HTTPException(
                status_code=422,
                detail=_safe_http_detail(
                    "Holdings overlay invalid or unreadable",
                    exc,
                    sensitive_paths=_sensitive_paths(),
                ),
            ) from exc

        try:
            ds_client = rt.get_ds_client()
        except deepseek_client.DeepSeekConfigError as exc:
            raise HTTPException(
                status_code=503,
                detail=_safe_http_detail(
                    "DeepSeek configuration error", exc, sensitive_paths=_sensitive_paths()
                ),
            ) from exc

        gen, as_of = context_pack._extract_generation_and_as_of(status_payload)
        holdings_as_of = (
            str(loaded_overlay.get("as_of") or "").strip() or None
            if loaded_overlay is not None
            else None
        )
        latest_news_id: str | None = None
        try:
            probe_news = client.get_json("/api/news/briefs?hours=72")
            latest_news_id = context_pack.extract_latest_news_id(probe_news)
        except (context_pack.TradingBoardReadError, context_pack.SidecarIsolationError):
            latest_news_id = None

        if not refresh and gen is not None:
            cached = rt.load_cached_brief(
                gen,
                holdings_as_of=holdings_as_of,
                latest_news_id=latest_news_id,
            )
            if cached is not None:
                cached["cached"] = True
                return JSONResponse(content=cached)
            else:
                pass
        else:
            pass

        try:
            pack = context_pack.build_context_pack(
                client,
                page="morning",
                holdings_file=rt.holdings_file,
            )
        except holdings_overlay.HoldingsPrivacyError as exc:
            raise HTTPException(
                status_code=422,
                detail=_safe_http_detail(
                    "Holdings overlay invalid or unreadable",
                    exc,
                    sensitive_paths=_sensitive_paths(),
                ),
            ) from exc
        except (context_pack.TradingBoardReadError, ValueError) as exc:
            raise HTTPException(
                status_code=502,
                detail=_safe_http_detail(
                    "Failed to build TradingBoard context pack",
                    exc,
                    sensitive_paths=_sensitive_paths(),
                ),
            ) from exc

        radar_fact = pack.facts.get("radar") if isinstance(pack.facts.get("radar"), dict) else None
        val_fact = (
            pack.facts.get("valuation") if isinstance(pack.facts.get("valuation"), dict) else None
        )
        portfolio_summary = holdings_overlay.build_portfolio_summary(
            pack.holdings_weights,
            radar_payload=radar_fact,
            news_payload=pack.news_items,
            valuation_payload=val_fact,
        )
        fallback_md, fallback_structured = context_pack.build_deterministic_morning_brief(
            pack,
            portfolio_summary=portfolio_summary,
        )

        brief_md = fallback_md
        structured = fallback_structured
        used_model = "deterministic_fallback"

        if ds_client.is_configured():
            messages = context_pack.build_llm_messages(pack, mode="fast", morning_brief=True)
            try:
                ds_resp = ds_client.chat_complete(
                    messages,
                    model=ds_client.config.fast_model,
                    temperature=0.2,
                    max_tokens=1600,
                )
                brief_md, structured = context_pack.parse_llm_morning_brief(
                    ds_resp.content,
                    fallback_structured=fallback_structured,
                )
                used_model = ds_resp.model
            except (deepseek_client.DeepSeekAPIError, deepseek_client.DeepSeekConfigError) as exc:
                logger.warning(
                    "Morning brief DeepSeek call failed (%s); serving deterministic_fallback",
                    type(exc).__name__,
                )
                brief_md = fallback_md
                structured = fallback_structured
                used_model = "deterministic_fallback"
        else:
            pass

        effective_gen = pack.generation if pack.generation is not None else gen
        effective_holdings_as_of = (
            str(pack.holdings_weights.get("as_of") or "").strip() or None
            if pack.holdings_weights is not None
            else holdings_as_of
        )
        effective_news_id = (
            latest_news_id
            if latest_news_id is not None
            else context_pack.extract_latest_news_id(pack.news_items)
        )
        result: dict[str, Any] = {
            "cached": False,
            "generation": effective_gen,
            "as_of": pack.as_of or as_of,
            "tb_data_hash": pack.pack_hash,
            "citation": f"[tb_data_hash:{pack.pack_hash[:12]}]",
            "model": used_model,
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "brief_md": brief_md,
            "holdings_overlay_active": pack.holdings_overlay_active,
            "oos_accessed": False,
            "structured": structured,
        }
        if effective_gen is not None:
            rt.store_cached_brief(
                effective_gen,
                result,
                holdings_as_of=effective_holdings_as_of,
                latest_news_id=effective_news_id,
            )
        else:
            pass
        return JSONResponse(content=result)

    @api.get("/ai/synthesize")
    def ai_synthesize(
        page: str = Query(default="radar"),
        symbol: str = Query(default=""),
        strategy_id: str = Query(default=""),
        mode: Literal["fast", "deep"] = Query(default="fast"),
        q: str = Query(default=""),
    ) -> StreamingResponse:
        client = rt.get_tb_client()
        try:
            ds_client = rt.get_ds_client()
        except deepseek_client.DeepSeekConfigError as exc:
            raise HTTPException(
                status_code=503,
                detail=_safe_http_detail(
                    "DeepSeek configuration error", exc, sensitive_paths=_sensitive_paths()
                ),
            ) from exc
        if not ds_client.is_configured():
            raise HTTPException(status_code=503, detail="DeepSeek API key not configured")
        else:
            pass

        try:
            pack = context_pack.build_context_pack(
                client,
                page=page,
                symbol=symbol or None,
                strategy_id=strategy_id or None,
                holdings_file=rt.holdings_file,
            )
        except holdings_overlay.HoldingsPrivacyError as exc:
            raise HTTPException(
                status_code=422,
                detail=_safe_http_detail(
                    "Holdings overlay invalid or unreadable",
                    exc,
                    sensitive_paths=_sensitive_paths(),
                ),
            ) from exc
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
        temperature = None if mode == "deep" else 0.2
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
                    "holdings_overlay_active": pack.holdings_overlay_active,
                    "oos_accessed": False,
                },
            )
            try:
                for chunk in ds_client.stream_chat(
                    messages,
                    model=chosen_model,
                    temperature=temperature,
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
            _event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @api.get("/ai/research-inbox")
    def ai_research_inbox(days: int = Query(default=7, ge=1, le=30)) -> dict[str, Any]:
        return _read_research_inbox_files(rt.get_inbox_dir(), days=days)

    # ------------------------------------------------------------------
    # v8.0 Active Command Harness & Autonomous Buy-Side Analyst Routes
    # ------------------------------------------------------------------

    @api.post("/ai/chat")
    def ai_chat(body: SidecarChatRequest, request: Request) -> StreamingResponse:
        _enforce_post_csrf_guard(request)
        try:
            ds_client = rt.get_ds_client()
        except deepseek_client.DeepSeekConfigError as exc:
            raise HTTPException(
                status_code=503,
                detail=_safe_http_detail(
                    "DeepSeek configuration error", exc, sensitive_paths=_sensitive_paths()
                ),
            ) from exc
        if not ds_client.is_configured():
            raise HTTPException(status_code=503, detail="DeepSeek API key not configured")
        else:
            pass

        # Validate holdings overlay upfront so privacy errors return HTTP 422 (zero path leak).
        try:
            holdings_overlay.load_holdings_overlay(rt.holdings_file)
        except holdings_overlay.HoldingsPrivacyError as exc:
            raise HTTPException(
                status_code=422,
                detail=_safe_http_detail(
                    "Holdings overlay invalid or unreadable",
                    exc,
                    sensitive_paths=_sensitive_paths(),
                ),
            ) from exc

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
                    holdings_file=rt.holdings_file,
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
            _chat_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @api.post("/ai/actions/{proposal_id}/confirm")
    def ai_action_confirm(
        proposal_id: str,
        body: ActionConfirmRequest,
        request: Request,
    ) -> dict[str, Any]:
        _enforce_post_csrf_guard(request)
        clean_id = proposal_id.strip()
        if _SAFE_ID_RE.fullmatch(clean_id) is None:
            raise HTTPException(status_code=400, detail="Invalid proposal_id")
        else:
            pass

        store = rt.get_action_store()
        try:
            proposal = store.consume_for_confirm(clean_id, body.confirm_nonce)
        except action_store.ProposalNotFoundError as exc:
            raise HTTPException(
                status_code=404,
                detail=_safe_http_detail("Action proposal not found", exc),
            ) from exc
        except action_store.ProposalExpiredError as exc:
            raise HTTPException(
                status_code=410,
                detail=_safe_http_detail("Action proposal has expired", exc),
            ) from exc
        except action_store.ProposalNonceError as exc:
            raise HTTPException(
                status_code=403,
                detail=_safe_http_detail("Invalid confirm_nonce", exc),
            ) from exc
        except action_store.ProposalStateError as exc:
            raise HTTPException(
                status_code=409,
                detail=_safe_http_detail("Action proposal cannot be confirmed", exc),
            ) from exc

        try:
            ds_client = rt.get_ds_client()
        except deepseek_client.DeepSeekConfigError:
            ds_client = deepseek_client.DeepSeekClient(
                deepseek_client.DeepSeekConfig(
                    api_base=deepseek_client.DEFAULT_API_BASE,
                    fast_model=deepseek_client.DEFAULT_FAST_MODEL,
                    deep_model=deepseek_client.DEFAULT_DEEP_MODEL,
                    api_key=None,
                )
            )

        try:
            out = tool_harness.execute_confirmed_proposal(
                proposal,
                client=rt.get_core_client(),
                ds_client=ds_client,
                job_queue=rt.get_job_queue(),
                notifier_fn=rt.notifier_fn,
            )
        except context_pack.SidecarIsolationError as exc:
            store.mark_failed(proposal.proposal_id)
            raise HTTPException(
                status_code=403,
                detail=_safe_http_detail(
                    "Blocked by Sidecar Ring 2 isolation wall",
                    exc,
                    sensitive_paths=_sensitive_paths(),
                ),
            ) from exc
        except tb_client.TradingBoardClientError as exc:
            store.mark_failed(proposal.proposal_id)
            code = exc.status_code if exc.status_code in (400, 404, 409, 412, 422) else 502
            raise HTTPException(
                status_code=code,
                detail=_safe_http_detail(
                    "TradingBoard Core rejected confirmed action",
                    exc,
                    sensitive_paths=_sensitive_paths(),
                ),
            ) from exc
        except Exception as exc:
            store.mark_failed(proposal.proposal_id)
            raise HTTPException(
                status_code=500,
                detail=_safe_http_detail(
                    "Failed to execute confirmed action",
                    exc,
                    sensitive_paths=_sensitive_paths(),
                ),
            ) from exc

        store.record_execution(
            proposal.proposal_id,
            result=out.get("result"),
            new_generation=out.get("new_generation"),
            job_id=out.get("job_id"),
        )
        return out

    @api.post("/ai/actions/{proposal_id}/cancel")
    def ai_action_cancel(
        proposal_id: str,
        request: Request,
        body: ActionCancelRequest | None = None,
    ) -> dict[str, Any]:
        _enforce_post_csrf_guard(request)
        clean_id = proposal_id.strip()
        if _SAFE_ID_RE.fullmatch(clean_id) is None:
            raise HTTPException(status_code=400, detail="Invalid proposal_id")
        else:
            pass
        nonce = body.confirm_nonce if body is not None else None
        try:
            cancelled = rt.get_action_store().cancel_proposal(clean_id, confirm_nonce=nonce)
        except action_store.ProposalNotFoundError as exc:
            raise HTTPException(
                status_code=404,
                detail=_safe_http_detail("Action proposal not found", exc),
            ) from exc
        except action_store.ProposalExpiredError as exc:
            raise HTTPException(
                status_code=410,
                detail=_safe_http_detail("Action proposal has expired", exc),
            ) from exc
        except action_store.ProposalNonceError as exc:
            raise HTTPException(
                status_code=403,
                detail=_safe_http_detail("Invalid confirm_nonce", exc),
            ) from exc
        except action_store.ProposalStateError as exc:
            raise HTTPException(
                status_code=409,
                detail=_safe_http_detail("Action proposal cannot be cancelled", exc),
            ) from exc

        return {
            "ok": True,
            "proposal_id": cancelled.proposal_id,
            "status": cancelled.status,
        }

    @api.get("/ai/jobs/{job_id}")
    def ai_job_status(job_id: str) -> dict[str, Any]:
        clean_id = job_id.strip()
        if _SAFE_ID_RE.fullmatch(clean_id) is None:
            raise HTTPException(status_code=400, detail="Invalid job_id")
        else:
            pass
        job = rt.get_job_queue().get_job(clean_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Background job not found")
        else:
            return job.to_dict()

    @api.get("/ai/research/triggers")
    def ai_research_triggers(
        symbols: str | None = Query(default=None),
        as_of: str | None = Query(default=None),
    ) -> dict[str, Any]:
        sym_list = (
            [s.strip().upper() for s in symbols.split(",") if s.strip()]
            if symbols and symbols.strip()
            else None
        )
        try:
            return research_analyst.detect_revaluation_triggers(
                rt.get_core_client(),
                symbols=sym_list,
                as_of=as_of,
            )
        except (tb_client.TradingBoardClientError, context_pack.SidecarIsolationError) as exc:
            raise HTTPException(
                status_code=502,
                detail=_safe_http_detail(
                    "Failed to scan re-valuation triggers",
                    exc,
                    sensitive_paths=_sensitive_paths(),
                ),
            ) from exc

    @api.post("/ai/research/run-incremental")
    def ai_research_run_incremental(
        body: RunIncrementalRequest,
        request: Request,
    ) -> dict[str, Any]:
        core_client = rt.get_core_client()
        expected_tok = (
            core_client._agent_token or str(os.environ.get("TB_AGENT_TOKEN") or "").strip()
        )
        _enforce_post_csrf_guard(
            request,
            allow_agent_token_bypass=True,
            expected_agent_token=expected_tok,
        )
        try:
            ds_client = rt.get_ds_client()
        except deepseek_client.DeepSeekConfigError as exc:
            raise HTTPException(
                status_code=503,
                detail=_safe_http_detail(
                    "DeepSeek configuration error", exc, sensitive_paths=_sensitive_paths()
                ),
            ) from exc
        if not ds_client.is_configured():
            raise HTTPException(status_code=503, detail="DeepSeek API key not configured")
        else:
            pass

        requested_syms: list[str] = []
        if body.symbol and body.symbol.strip():
            requested_syms.append(body.symbol.strip().upper())
        else:
            pass
        if body.symbols:
            for s in body.symbols:
                cleaned = s.strip().upper()
                if cleaned and cleaned not in requested_syms:
                    requested_syms.append(cleaned)
                else:
                    pass
        else:
            pass

        try:
            scanned = research_analyst.detect_revaluation_triggers(
                core_client,
                symbols=requested_syms or None,
            )
        except (tb_client.TradingBoardClientError, context_pack.SidecarIsolationError) as exc:
            raise HTTPException(
                status_code=502,
                detail=_safe_http_detail(
                    "Failed to detect re-valuation triggers",
                    exc,
                    sensitive_paths=_sensitive_paths(),
                ),
            ) from exc

        targets_to_run: list[tuple[str, list[dict[str, Any]] | None]] = []
        triggered_by_sym = {
            str(it["symbol"]): list(it.get("triggers") or []) for it in scanned.get("items", [])
        }
        if requested_syms:
            for sym in requested_syms[: body.max_symbols]:
                targets_to_run.append((sym, triggered_by_sym.get(sym)))
        else:
            for it in scanned.get("items", [])[: body.max_symbols]:
                targets_to_run.append((str(it["symbol"]), list(it.get("triggers") or [])))

        if not targets_to_run:
            return {
                "ok": True,
                "status": "noop",
                "triggered_count": 0,
                "symbols": [],
                "results": [],
                "invalidate_scopes": [],
                "job_id": None,
                "oos_accessed": False,
            }
        else:
            pass

        scopes = ["dossiers_pending", "dossier", "radar"] + [
            f"dossier:{sym}" for sym, _ in targets_to_run
        ]

        def _execute_batch(progress: action_store.JobProgressCallback | None) -> dict[str, Any]:
            results: list[dict[str, Any]] = []
            last_gen: int | None = None
            total = len(targets_to_run)
            for idx, (sym, trig_list) in enumerate(targets_to_run, start=1):
                if progress is not None:
                    progress(
                        int(((idx - 1) / total) * 100),
                        f"revaluing_{sym}",
                        f"正在增量重估 {sym} ({idx}/{total})",
                    )
                else:
                    pass
                res_one = research_analyst.run_incremental_revaluation(
                    core_client,
                    ds_client,
                    symbol=sym,
                    triggers=trig_list,
                    persist=not body.dry_run,
                )
                if isinstance(res_one.get("generation"), int):
                    last_gen = int(res_one["generation"])
                else:
                    pass
                results.append(res_one)
            if progress is not None:
                progress(100, "done", f"已完成 {len(results)} 只标的增量重估")
            else:
                pass
            return {
                "ok": True,
                "status": "dry_run" if body.dry_run else "completed",
                "symbols": [s for s, _ in targets_to_run],
                "results": results,
                "generation": last_gen,
                "invalidate_scopes": scopes,
                "oos_accessed": False,
            }

        if body.async_job:
            job = rt.get_job_queue().submit_job(
                tool_name="run_incremental_revaluation",
                fn=_execute_batch,
                invalidate_scopes=scopes,
                initial_stage="queued",
                summary=f"增量重估队列：{', '.join(s for s, _ in targets_to_run)}",
            )
            return {
                "ok": True,
                "status": "queued",
                "triggered_count": len(targets_to_run),
                "symbols": [s for s, _ in targets_to_run],
                "job_id": job.job_id,
                "invalidate_scopes": scopes,
                "oos_accessed": False,
            }
        else:
            try:
                batch_out = _execute_batch(None)
            except (
                research_analyst.ResearchAnalystError,
                deepseek_client.DeepSeekAPIError,
                tb_client.TradingBoardClientError,
                ValueError,
            ) as exc:
                raise HTTPException(
                    status_code=502,
                    detail=_safe_http_detail(
                        "Incremental re-valuation failed",
                        exc,
                        sensitive_paths=_sensitive_paths(),
                    ),
                ) from exc
            batch_out["triggered_count"] = len(targets_to_run)
            batch_out["job_id"] = None
            return batch_out

    return api


app = create_app()
