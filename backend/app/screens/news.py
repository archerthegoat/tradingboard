"""GrokBot Dual-Lane News Briefs & Point-in-Time `NEWS_*` Metrics HTTP Router.

Lane 1 (`POST/GET /api/news/briefs`):
- Structured macro / sector / ticker catalysts pushed by an external agent (`TB_AGENT_TOKEN`),
  sanitized (HTML/control/zero-width stripping), privacy-linted against personal position/prompt
  words & local paths, `https://`-only URLs, deduplicated by `dedup_hash`, and TTL-pruned (>90d).
- Read via `memo.cached_response` with ETag, pre-gzipped bytes, and SWR `Cache-Control`.

Lane 2 (`POST /api/news/metrics`):
- Daily point-in-time `NEWS_*` counters written into `series_points`.
- Rejects historical backfill (`obs_date < today_ny - 3 days`) and non-`NEWS_` prefixes with
  HTTP 422; Migration #27 SQLite `BEFORE UPDATE` / `BEFORE DELETE` triggers block >2d edits.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.data import store
from app.deps import Conn, Now, ReadConn, require_write_token
from app.domain import macro_zh
from app.domain.bars import NEW_YORK
from app.domain.dossier import (
    FORBIDDEN_POSITION_WORDS_ZH,
    FORBIDDEN_TEXT_REGEXES_EN,
    FORBIDDEN_TEXT_WORDS_ZH,
    LOCAL_PATH_RE,
    SHA256_HEX_RE,
)
from app.screens import memo

router = APIRouter()

NewsScope = Literal["macro", "sector", "ticker"]
NewsPillar = Literal["trend", "vol", "credit", "rates", "cross"]
NewsProvenance = Literal["fact", "attribution_hypothesis", "mixed"]
NewsCatalystType = Literal[
    "macro",
    "policy",
    "earnings",
    "guidance",
    "sector",
    "geopolitics",
    "risk",
]

_PRIMARY_FACT_SOURCES: tuple[str, ...] = (
    "sec",
    "edgar",
    "fed",
    "fomc",
    "bls",
    "bea",
    "treasury",
    "ecb",
    "boj",
    "cboe",
    "fred",
    "reuters",
    "bloomberg",
    "wsj",
    "ft",
    "ap",
    "cnbc",
    "official",
    "press release",
    "8-k",
    "10-k",
    "10-q",
)
_ATTRIBUTION_SOURCES: tuple[str, ...] = (
    "grok",
    "x.com",
    "twitter",
    "reddit",
    "social",
    "opinion",
    "commentary",
    "blog",
    "rumor",
    "analyst",
    "research",
    "substack",
    "seeking alpha",
    "hypothesis",
    "attribution",
)


def _derive_news_provenance(
    catalyst_type: str,
    source_name: str,
    explicit: NewsProvenance | None = None,
) -> NewsProvenance:
    """Derive objective provenance (`fact` | `attribution_hypothesis` | `mixed`) cleanly."""
    if explicit is not None:
        return explicit
    else:
        pass
    src = source_name.strip().lower()
    cat = catalyst_type.strip().lower()
    is_attribution_src = any(tok in src for tok in _ATTRIBUTION_SOURCES)
    is_primary_src = any(tok in src for tok in _PRIMARY_FACT_SOURCES)

    if is_attribution_src:
        if cat in ("earnings", "policy", "macro"):
            return "mixed"
        else:
            return "attribution_hypothesis"
    elif cat in ("earnings", "policy", "guidance"):
        return "fact"
    elif cat in ("macro", "geopolitics"):
        if is_primary_src:
            return "fact"
        else:
            return "mixed"
    else:
        return "mixed"


MAX_TITLE_LEN = 200
MAX_SUMMARY_LEN = 600
MAX_SOURCE_NAME_LEN = 80
MAX_SOURCE_URL_LEN = 500
MAX_TAG_LEN = 40
MAX_TAGS = 16
MAX_BRIEFS_PER_BATCH = 100
MAX_METRICS_PER_BATCH = 200
MAX_TTL_DAYS = 90
MAX_METRIC_BACKFILL_DAYS = 2

_SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9._\-]{0,23}$")
_NEWS_SERIES_RE = re.compile(r"^NEWS_[A-Z0-9_]{1,58}$")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


def _sanitize_text(raw: str) -> str:
    """Strip HTML tags, zero-width & control chars, and collapse runs of whitespace."""
    no_html = _HTML_TAG_RE.sub(" ", raw)
    no_zw = _ZERO_WIDTH_RE.sub("", no_html)
    no_ctrl = _CONTROL_CHAR_RE.sub(" ", no_zw)
    return " ".join(no_ctrl.split())


def _lint_untrusted_text(field_name: str, text: str) -> str:
    if LOCAL_PATH_RE.search(text) is not None:
        raise ValueError(f"{field_name} 禁止包含本机绝对路径或 .local/ 路径")
    else:
        pass
    for word in FORBIDDEN_POSITION_WORDS_ZH:
        if word in text:
            raise ValueError(f"{field_name} 禁止包含个人持仓敏感词：{word!r}")
        else:
            pass
    for word in FORBIDDEN_TEXT_WORDS_ZH:
        if word in text:
            raise ValueError(f"{field_name} 禁止包含交易指令/持仓敏感词：{word!r}")
        else:
            pass
    for label, pattern in FORBIDDEN_TEXT_REGEXES_EN:
        if pattern.search(text) is not None:
            raise ValueError(f"{field_name} 禁止包含个人持仓/指令词：{label!r}")
        else:
            pass
    return text


def _normalize_iso_timestamp(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("published_at 不能为空")
    else:
        pass
    if len(cleaned) == 10:
        try:
            day = date.fromisoformat(cleaned)
        except ValueError as exc:
            raise ValueError(f"published_at 日期格式无效：{raw!r}") from exc
        return f"{day.isoformat()}T00:00:00Z"
    else:
        pass
    iso_candidate = cleaned[:-1] + "+00:00" if cleaned.endswith(("Z", "z")) else cleaned
    try:
        dt = datetime.fromisoformat(iso_candidate)
    except ValueError as exc:
        raise ValueError(f"published_at 必须为 ISO-8601 时间戳：{raw!r}") from exc
    dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def _validate_https_url(raw: str | None) -> str | None:
    if raw is None:
        return None
    else:
        pass
    cleaned = _CONTROL_CHAR_RE.sub("", _ZERO_WIDTH_RE.sub("", raw)).strip()
    if not cleaned:
        return None
    else:
        pass
    if len(cleaned) > MAX_SOURCE_URL_LEN:
        raise ValueError(f"source_url 长度不能超过 {MAX_SOURCE_URL_LEN} 字符")
    else:
        pass
    if any(ch.isspace() for ch in cleaned):
        raise ValueError("source_url 不能包含空白字符")
    else:
        pass
    if LOCAL_PATH_RE.search(cleaned) is not None:
        raise ValueError("source_url 禁止包含本机路径")
    else:
        pass
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise ValueError("source_url 仅允许合法的 https:// 链接")
    else:
        return cleaned


def compute_brief_dedup_hash(
    scope: str,
    symbol: str | None,
    published_at: str,
    title: str,
) -> str:
    """Compute a deterministic 64-hex SHA-256 deduplication key for a news brief."""
    canonical = f"{scope}|{symbol or ''}|{published_at[:10]}|{title.lower()}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class _StrictNewsModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewsBriefInput(_StrictNewsModel):
    scope: NewsScope
    symbol: str | None = None
    pillar: NewsPillar | None = None
    catalyst_type: NewsCatalystType
    sentiment: Literal[-1, 0, 1]
    importance: int = Field(ge=1, le=3)
    title: str
    summary: str
    tags: list[str] = Field(default_factory=list)
    source_name: str
    source_url: str | None = None
    published_at: str
    dedup_hash: str | None = None
    ttl_days: int = Field(default=MAX_TTL_DAYS, ge=1, le=MAX_TTL_DAYS)
    provenance: NewsProvenance | None = None

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls, value: str | None) -> str | None:
        if value is None:
            return None
        else:
            pass
        cleaned = value.strip().upper()
        if not cleaned:
            return None
        else:
            pass
        if not _SYMBOL_RE.match(cleaned):
            raise ValueError(f"symbol 格式无效：{value!r}")
        else:
            return cleaned

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        cleaned = _sanitize_text(value)
        if not cleaned:
            raise ValueError("title 不能为空")
        else:
            pass
        if len(cleaned) > MAX_TITLE_LEN:
            raise ValueError(f"title 长度不能超过 {MAX_TITLE_LEN} 字符")
        else:
            pass
        return _lint_untrusted_text("title", cleaned)

    @field_validator("summary")
    @classmethod
    def validate_summary(cls, value: str) -> str:
        cleaned = _sanitize_text(value)
        if not cleaned:
            raise ValueError("summary 不能为空")
        else:
            pass
        if len(cleaned) > MAX_SUMMARY_LEN:
            raise ValueError(f"summary 长度不能超过 {MAX_SUMMARY_LEN} 字符")
        else:
            pass
        return _lint_untrusted_text("summary", cleaned)

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, values: list[str]) -> list[str]:
        if len(values) > MAX_TAGS:
            raise ValueError(f"tags 数量不能超过 {MAX_TAGS}")
        else:
            pass
        out: list[str] = []
        seen: set[str] = set()
        for raw_tag in values:
            cleaned = _sanitize_text(raw_tag)
            if not cleaned:
                continue
            else:
                pass
            if len(cleaned) > MAX_TAG_LEN:
                raise ValueError(f"单个 tag 长度不能超过 {MAX_TAG_LEN} 字符")
            else:
                pass
            _lint_untrusted_text("tags", cleaned)
            key = cleaned.lower()
            if key not in seen:
                seen.add(key)
                out.append(cleaned)
            else:
                pass
        return out

    @field_validator("source_name")
    @classmethod
    def validate_source_name(cls, value: str) -> str:
        cleaned = _sanitize_text(value)
        if not cleaned:
            raise ValueError("source_name 不能为空")
        else:
            pass
        if len(cleaned) > MAX_SOURCE_NAME_LEN:
            raise ValueError(f"source_name 长度不能超过 {MAX_SOURCE_NAME_LEN} 字符")
        else:
            pass
        return _lint_untrusted_text("source_name", cleaned)

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str | None) -> str | None:
        return _validate_https_url(value)

    @field_validator("published_at")
    @classmethod
    def validate_published_at(cls, value: str) -> str:
        return _normalize_iso_timestamp(value)

    @field_validator("dedup_hash")
    @classmethod
    def validate_dedup_hash(cls, value: str | None) -> str | None:
        if value is None:
            return None
        else:
            pass
        cleaned = value.strip().lower()
        if not cleaned:
            return None
        else:
            pass
        if SHA256_HEX_RE.fullmatch(cleaned) is None:
            raise ValueError("dedup_hash 必须为 64 位小写十六进制 SHA-256 字符串")
        else:
            return cleaned

    @model_validator(mode="after")
    def validate_scope_symbol(self) -> NewsBriefInput:
        if self.scope in ("sector", "ticker") and not self.symbol:
            raise ValueError(f"scope={self.scope!r} 时必须提供 symbol")
        else:
            pass
        return self


class NewsBriefBatchRequest(_StrictNewsModel):
    briefs: list[NewsBriefInput] = Field(min_length=1, max_length=MAX_BRIEFS_PER_BATCH)


class NewsBriefItem(BaseModel):
    id: int
    dedup_hash: str
    scope: NewsScope
    symbol: str | None
    pillar: NewsPillar | None
    catalyst_type: NewsCatalystType
    sentiment: int
    importance: int
    title: str
    summary: str
    tags: list[str]
    source_name: str
    source_url: str | None
    published_at: str
    ingested_at: str
    expires_at: str
    provenance: NewsProvenance = "fact"
    title_en: str | None = None
    summary_en: str | None = None
    lang: Literal["en", "zh"] = "en"
    translated_at: str | None = None
    previous: str | None = None
    estimate: str | None = None
    actual: str | None = None


@dataclass(frozen=True)
class PreparedNewsBrief:
    """Validated brief paired with original English fields and translation cache metadata."""

    brief: NewsBriefInput
    dedup_hash: str
    title_en: str | None = None
    summary_en: str | None = None
    lang: Literal["en", "zh"] = "en"
    translated_at: str | None = None
    dict_covered: bool = False


class NewsBriefListResponse(BaseModel):
    schema_version: Literal["tb.news.briefs/1"] = "tb.news.briefs/1"
    as_of: str | None
    count: int
    items: list[NewsBriefItem]


class NewsBriefIngestResponse(BaseModel):
    inserted: int
    updated: int
    pruned: int
    generation: int
    dedup_hashes: list[str]
    provenances: list[NewsProvenance] = Field(default_factory=list)


class NewsMetricInput(_StrictNewsModel):
    series: str
    obs_date: str
    value: float
    source: str = "grokbot"

    @field_validator("series")
    @classmethod
    def validate_series(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned.startswith("NEWS_") or _NEWS_SERIES_RE.fullmatch(cleaned) is None:
            raise ValueError("series 必须以 'NEWS_' 开头并仅包含大写字母、数字或下划线")
        else:
            return cleaned

    @field_validator("obs_date")
    @classmethod
    def validate_obs_date(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) != 10:
            raise ValueError(f"obs_date 必须为 YYYY-MM-DD 格式：{value!r}")
        else:
            pass
        try:
            parsed = date.fromisoformat(cleaned)
        except ValueError as exc:
            raise ValueError(f"obs_date 日期无效：{value!r}") from exc
        return parsed.isoformat()

    @field_validator("value")
    @classmethod
    def validate_value(cls, value: float) -> float:
        fval = float(value)
        if not math.isfinite(fval):
            raise ValueError("value 必须为有限数值")
        else:
            return fval

    @field_validator("source")
    @classmethod
    def validate_source(cls, value: str) -> str:
        cleaned = _sanitize_text(value)
        if not cleaned:
            raise ValueError("source 不能为空")
        else:
            pass
        if len(cleaned) > 40:
            raise ValueError("source 长度不能超过 40 字符")
        else:
            pass
        return _lint_untrusted_text("source", cleaned)


class NewsMetricsBatchRequest(_StrictNewsModel):
    metrics: list[NewsMetricInput] = Field(min_length=1, max_length=MAX_METRICS_PER_BATCH)


class NewsMetricsIngestResponse(BaseModel):
    written: int
    series: list[str]
    generation: int


def _row_to_brief_item(row: sqlite3.Row) -> NewsBriefItem:
    try:
        raw_tags = json.loads(str(row["tags_json"]))
        tags = [str(t) for t in raw_tags] if isinstance(raw_tags, list) else []
    except (TypeError, json.JSONDecodeError):
        tags = []
    summary_text = str(row["summary"])
    prev_val, est_val, act_val = macro_zh.parse_macro_kv(summary_text)
    raw_lang = str(row["lang"] or "en").strip().lower()
    lang_val: Literal["en", "zh"] = "zh" if raw_lang == "zh" else "en"
    return NewsBriefItem(
        id=int(row["id"]),
        dedup_hash=str(row["dedup_hash"]),
        scope=row["scope"],
        symbol=str(row["symbol"]) if row["symbol"] else None,
        pillar=row["pillar"],
        catalyst_type=row["catalyst_type"],
        sentiment=int(row["sentiment"]),
        importance=int(row["importance"]),
        title=str(row["title"]),
        summary=summary_text,
        tags=tags,
        source_name=str(row["source_name"]),
        source_url=str(row["source_url"]) if row["source_url"] else None,
        published_at=str(row["published_at"]),
        ingested_at=str(row["ingested_at"]),
        expires_at=str(row["expires_at"]),
        provenance=_derive_news_provenance(str(row["catalyst_type"]), str(row["source_name"])),
        title_en=str(row["title_en"]) if row["title_en"] else None,
        summary_en=str(row["summary_en"]) if row["summary_en"] else None,
        lang=lang_val,
        translated_at=str(row["translated_at"]) if row["translated_at"] else None,
        previous=prev_val,
        estimate=est_val,
        actual=act_val,
    )


def read_news_briefs(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    scope: NewsScope | None = None,
    symbol: str | None = None,
    pillar: NewsPillar | None = None,
    min_importance: int = 1,
    hours: int = 72,
    limit: int = 50,
) -> NewsBriefListResponse:
    """Read GrokBot news briefs filtered by scope/symbol/pillar/importance/recency."""
    since_iso = (
        (now.astimezone(UTC) - timedelta(hours=hours))
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    rows = store.list_news_briefs(
        conn,
        scope=scope,
        symbol=symbol,
        pillar=pillar,
        min_importance=min_importance,
        since_iso=since_iso,
        limit=limit,
    )
    items = [_row_to_brief_item(r) for r in rows]
    as_of = items[0].published_at if items else None
    return NewsBriefListResponse(as_of=as_of, count=len(items), items=items)


def ingest_pretranslated_briefs(
    conn: sqlite3.Connection,
    prepared: Sequence[PreparedNewsBrief],
    now: datetime,
    *,
    freshness_source: str = "wave3_feeds",
) -> NewsBriefIngestResponse:
    """Persist pre-localized news briefs with explicit `dedup_hash` & bilingual cache columns."""
    now_utc = now.astimezone(UTC)
    ingested_iso = now_utc.isoformat(timespec="seconds").replace("+00:00", "Z")
    max_age_iso = (
        (now_utc - timedelta(days=MAX_TTL_DAYS))
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    today_ny = now.astimezone(NEW_YORK).date().isoformat()

    db_rows: list[dict[str, Any]] = []
    resolved_provenances: list[NewsProvenance] = []
    for entry in prepared:
        item = entry.brief
        dh = (
            entry.dedup_hash
            or item.dedup_hash
            or compute_brief_dedup_hash(item.scope, item.symbol, item.published_at, item.title)
        )
        resolved_provenances.append(
            _derive_news_provenance(item.catalyst_type, item.source_name, item.provenance)
        )
        expires_iso = (
            (now_utc + timedelta(days=item.ttl_days))
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z")
        )
        db_rows.append(
            {
                "dedup_hash": dh,
                "scope": item.scope,
                "symbol": item.symbol,
                "pillar": item.pillar,
                "catalyst_type": item.catalyst_type,
                "sentiment": int(item.sentiment),
                "importance": int(item.importance),
                "title": item.title,
                "summary": item.summary,
                "tags_json": json.dumps(item.tags, ensure_ascii=False, separators=(",", ":")),
                "source_name": item.source_name,
                "source_url": item.source_url,
                "published_at": item.published_at,
                "ingested_at": ingested_iso,
                "expires_at": expires_iso,
                "title_en": entry.title_en,
                "summary_en": entry.summary_en,
                "lang": entry.lang,
                "translated_at": entry.translated_at,
            }
        )

    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    try:
        inserted, updated, hashes = store.upsert_news_briefs(conn, db_rows)
        pruned = store.prune_expired_news_briefs(
            conn, now_iso=ingested_iso, max_age_cutoff_iso=max_age_iso
        )
        store.upsert_freshness(
            conn,
            dataset_key="NEWS_BRIEFS",
            dataset_group="news",
            source=freshness_source,
            as_of=today_ny,
            sla_sessions=1,
            state="ok",
            last_error=None,
            updated_at=ingested_iso,
        )
        gen = store.bump_generation(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    memo.invalidate(conn, "news")
    memo.invalidate(conn, "market")
    memo.invalidate(conn, "screen_radar")
    memo.invalidate(conn, "status")
    return NewsBriefIngestResponse(
        inserted=inserted,
        updated=updated,
        pruned=pruned,
        generation=gen,
        dedup_hashes=hashes,
        provenances=resolved_provenances,
    )


def ingest_validated_briefs(
    conn: sqlite3.Connection,
    briefs: Sequence[NewsBriefInput],
    now: datetime,
    *,
    freshness_source: str = "grokbot",
) -> NewsBriefIngestResponse:
    """Persist validated news briefs idempotently by `dedup_hash` and refresh cache/state."""
    prepared: list[PreparedNewsBrief] = []
    for item in briefs:
        dh = item.dedup_hash or compute_brief_dedup_hash(
            item.scope, item.symbol, item.published_at, item.title
        )
        lang_val: Literal["en", "zh"] = "zh" if macro_zh.has_cjk(item.title) else "en"
        prepared.append(
            PreparedNewsBrief(
                brief=item,
                dedup_hash=dh,
                title_en=None,
                summary_en=None,
                lang=lang_val,
                translated_at=None,
                dict_covered=False,
            )
        )
    return ingest_pretranslated_briefs(conn, prepared, now, freshness_source=freshness_source)


@router.post(
    "/api/news/briefs",
    operation_id="ingestNewsBriefs",
    response_model=NewsBriefIngestResponse,
    dependencies=[Depends(require_write_token)],
)
def ingest_news_briefs(
    body: NewsBriefBatchRequest | NewsBriefInput,
    conn: Conn,
    now: Now,
) -> NewsBriefIngestResponse:
    """Ingest sanitized GrokBot news briefs idempotently by `dedup_hash` (token-gated)."""
    briefs_in = body.briefs if isinstance(body, NewsBriefBatchRequest) else [body]
    return ingest_validated_briefs(conn, briefs_in, now, freshness_source="grokbot")


@router.get(
    "/api/news/briefs",
    operation_id="listNewsBriefs",
    response_model=NewsBriefListResponse,
)
def list_news_briefs(
    conn: ReadConn,
    now: Now,
    scope: Annotated[NewsScope | None, Query()] = None,
    symbol: Annotated[str | None, Query()] = None,
    pillar: Annotated[NewsPillar | None, Query()] = None,
    min_importance: Annotated[int, Query(ge=1, le=3)] = 1,
    hours: Annotated[int, Query(ge=1, le=2160)] = 72,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """List cached GrokBot news briefs filtered by scope, symbol, pillar, importance, hours."""
    sym_norm = symbol.strip().upper() if symbol and symbol.strip() else ""
    cache_key = (
        f"news:briefs:sc={scope or ''}:sym={sym_norm}:pil={pillar or ''}:"
        f"imp={min_importance}:h={hours}:lim={limit}"
    )
    day_bucket = memo.ny_session_day(now)

    def _build() -> NewsBriefListResponse:
        return read_news_briefs(
            conn,
            now,
            scope=scope,
            symbol=sym_norm or None,
            pillar=pillar,
            min_importance=min_importance,
            hours=hours,
            limit=limit,
        )

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build, session_day=day_bucket)
    else:
        return memo.remember(conn, cache_key, _build, session_day=day_bucket)


@router.post(
    "/api/news/metrics",
    operation_id="ingestNewsMetrics",
    response_model=NewsMetricsIngestResponse,
    dependencies=[Depends(require_write_token)],
)
def ingest_news_metrics(
    body: NewsMetricsBatchRequest | NewsMetricInput,
    conn: Conn,
    now: Now,
) -> NewsMetricsIngestResponse:
    """Write daily point-in-time `NEWS_*` counters into `series_points` (blocks >2d backfill)."""
    metrics_in = body.metrics if isinstance(body, NewsMetricsBatchRequest) else [body]
    today_ny = now.astimezone(NEW_YORK).date()
    earliest_allowed = today_ny - timedelta(days=MAX_METRIC_BACKFILL_DAYS)
    latest_allowed = today_ny + timedelta(days=1)

    for item in metrics_in:
        obs = date.fromisoformat(item.obs_date)
        if obs < earliest_allowed:
            raise HTTPException(
                422,
                f"拒绝历史回填：{item.series} 的 obs_date={item.obs_date} "
                f"早于允许下限 {earliest_allowed.isoformat()}（today_ny - 2d）",
            )
        elif obs > latest_allowed:
            raise HTTPException(
                422,
                f"拒绝未来日期：{item.series} 的 obs_date={item.obs_date} "
                f"晚于允许上限 {latest_allowed.isoformat()}",
            )
        else:
            pass

    fetched_at = now.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    by_series_source: dict[tuple[str, str], list[tuple[str, float]]] = {}
    series_latest_date: dict[str, tuple[str, str]] = {}
    for item in metrics_in:
        by_series_source.setdefault((item.series, item.source), []).append(
            (item.obs_date, item.value)
        )
        prev = series_latest_date.get(item.series)
        if prev is None or item.obs_date > prev[0]:
            series_latest_date[item.series] = (item.obs_date, item.source)
        else:
            pass

    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    try:
        written = 0
        for (series_key, src), pts in by_series_source.items():
            written += store.upsert_series(conn, series_key, pts, src, fetched_at)
        for series_key, (max_date, src) in series_latest_date.items():
            store.upsert_freshness(
                conn,
                dataset_key=series_key,
                dataset_group="news",
                source=src,
                as_of=max_date,
                sla_sessions=1,
                state="ok",
                last_error=None,
                updated_at=fetched_at,
            )
        gen = store.bump_generation(conn)
        conn.commit()
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise HTTPException(422, f"PIT 不可变约束拦截写入：{exc}") from exc
    except Exception:
        conn.rollback()
        raise

    memo.invalidate(conn, "news")
    memo.invalidate(conn, "market")
    memo.invalidate(conn, "screen_radar")
    memo.invalidate(conn, "status")
    return NewsMetricsIngestResponse(
        written=written,
        series=sorted(series_latest_date.keys()),
        generation=gen,
    )
