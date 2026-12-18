"""Isolated DeepSeek Sidecar AI Desk FastAPI server (`127.0.0.1:4201`).

Run under the existing backend environment with zero new dependencies:
    uv run --project backend uvicorn sidecar.server:app --host 127.0.0.1 --port 4201

Hard isolation & read-only guarantees (`BARE_IF_LIMIT = 0`):
- Refuses to boot if `TB_HUMAN_TOKEN`, `TB_WRITE_TOKEN`, `GITHUB_TOKEN`, or `GH_TOKEN`
  is set in the environment.
- Exposes strictly `GET`-only endpoints (`/ai/health`, `/ai/morning-brief`,
  `/ai/synthesize`, `/ai/research-inbox`) so TradingBoard frontend stays 100%
  `0 useMutation` / `0 POST`.
- Never writes to SQLite and never touches OOS data (`oos_accessed=false`).
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from sidecar import context_pack, deepseek_client, holdings_overlay

RESEARCH_INBOX_ENV = "TB_RESEARCH_INBOX_DIR"
SIDECAR_CACHE_DIR_ENV = "TB_SIDECAR_CACHE_DIR"

logger = logging.getLogger("sidecar.server")

_INBOX_FILE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}\.json$")
_FS_PATH_LEAK_RE = re.compile(
    r"(?:/[Uu]sers/|/[Hh]ome/|/[Tt]mp/|/[Ee]tc/|/[Vv]ar/|/[Pp]rivate/|/[Oo]pt/|/[Rr]oot/|"
    r"[A-Za-z]:\\|\.local/|file://|"
    r"(?:^|[\s'\"(=:])/(?!api/)[A-Za-z0-9._-]+/[A-Za-z0-9._/-]+)"
)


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
    ) -> None:
        self.tb_client = tb_client
        self.ds_client = ds_client
        self.holdings_file = holdings_file
        self.inbox_dir = inbox_dir
        self.cache_dir = cache_dir
        self.morning_brief_cache: dict[int, dict[str, Any]] = {}
        self.cached_morning_brief_gen: int | None = None

    def get_tb_client(self) -> context_pack.TradingBoardReadClient:
        if self.tb_client is not None:
            return self.tb_client
        else:
            return context_pack.TradingBoardReadClient()

    def get_ds_client(self) -> deepseek_client.DeepSeekClient:
        if self.ds_client is not None:
            return self.ds_client
        else:
            return deepseek_client.DeepSeekClient()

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

    def load_cached_brief(self, generation: int) -> dict[str, Any] | None:
        if generation in self.morning_brief_cache:
            return dict(self.morning_brief_cache[generation])
        else:
            pass
        cdir = self.get_cache_dir()
        if cdir is None:
            return None
        else:
            pass
        cache_file = cdir / f"morning_brief_gen_{generation}.json"
        if not cache_file.is_file():
            return None
        else:
            pass
        try:
            loaded = json.loads(cache_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if isinstance(loaded, dict) and loaded.get("generation") == generation:
            self.morning_brief_cache[generation] = loaded
            self.cached_morning_brief_gen = generation
            return dict(loaded)
        else:
            return None

    def store_cached_brief(self, generation: int, payload: dict[str, Any]) -> None:
        self.morning_brief_cache[generation] = dict(payload)
        self.cached_morning_brief_gen = generation
        cdir = self.get_cache_dir()
        if cdir is None:
            return
        else:
            pass
        try:
            cdir.mkdir(parents=True, exist_ok=True)
            cache_file = cdir / f"morning_brief_gen_{generation}.json"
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
    """Create the isolated GET-only DeepSeek Sidecar FastAPI application."""
    rt = SidecarRuntime() if runtime is None else runtime

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if enforce_isolation:
            context_pack.validate_sidecar_environment()
        else:
            pass
        yield

    api = FastAPI(
        title="TradingBoard Isolated Sidecar AI Desk",
        version="7.0.0",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    api.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^http://(127\.0\.0\.1|localhost)(:\d+)?$",
        allow_methods=["GET", "OPTIONS"],
        allow_headers=["Accept", "Cache-Control"],
        allow_credentials=False,
    )
    api.state.runtime = rt

    def _sensitive_paths() -> tuple[str, ...]:
        vals: list[str] = []
        for raw in (
            os.environ.get("DEEPSEEK_KEY_FILE") or "",
            os.environ.get(holdings_overlay.PRIVATE_HOLDINGS_ENV) or "",
            str(rt.holdings_file) if rt.holdings_file is not None else "",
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
        try:
            loaded_overlay = holdings_overlay.load_holdings_overlay(rt.holdings_file)
            holdings_active = loaded_overlay is not None
        except holdings_overlay.HoldingsPrivacyError:
            holdings_active = False

        overall_status = "ok" if (tb_reachable and ds_configured) else "degraded"
        return {
            "status": overall_status,
            "tb_reachable": tb_reachable,
            "deepseek_configured": ds_configured,
            "holdings_overlay_active": holdings_active,
            "cached_morning_brief_gen": rt.cached_morning_brief_gen,
            "fast_model": fast_model,
            "deep_model": deep_model,
        }

    @api.get("/ai/morning-brief")
    def ai_morning_brief(refresh: int = Query(default=0, ge=0, le=1)) -> JSONResponse:
        tb_client = rt.get_tb_client()
        try:
            status_payload = tb_client.get_json("/api/status")
        except context_pack.TradingBoardReadError as exc:
            raise HTTPException(
                status_code=503,
                detail=_safe_http_detail(
                    "TradingBoard unreachable", exc, sensitive_paths=_sensitive_paths()
                ),
            ) from exc

        gen, as_of = context_pack._extract_generation_and_as_of(status_payload)
        if not refresh and gen is not None:
            cached = rt.load_cached_brief(gen)
            if cached is not None:
                cached["cached"] = True
                return JSONResponse(content=cached)
            else:
                pass
        else:
            pass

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
                tb_client,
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

        messages = context_pack.build_llm_messages(pack, mode="fast", morning_brief=True)
        try:
            ds_resp = ds_client.chat_complete(
                messages,
                model=ds_client.config.fast_model,
                temperature=0.2,
                max_tokens=1600,
            )
        except (deepseek_client.DeepSeekAPIError, deepseek_client.DeepSeekConfigError) as exc:
            raise HTTPException(
                status_code=502,
                detail=_safe_http_detail(
                    "Upstream DeepSeek request failed", exc, sensitive_paths=_sensitive_paths()
                ),
            ) from exc

        effective_gen = pack.generation if pack.generation is not None else gen
        result: dict[str, Any] = {
            "cached": False,
            "generation": effective_gen,
            "as_of": pack.as_of or as_of,
            "tb_data_hash": pack.pack_hash,
            "citation": f"[tb_data_hash:{pack.pack_hash[:12]}]",
            "model": ds_resp.model,
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "brief_md": ds_resp.content,
            "holdings_overlay_active": pack.holdings_overlay_active,
            "oos_accessed": False,
        }
        if effective_gen is not None:
            rt.store_cached_brief(effective_gen, result)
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
        tb_client = rt.get_tb_client()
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
                tb_client,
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

    return api


app = create_app()
