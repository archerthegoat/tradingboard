"""Options structure panel, volume PCR summary, and full-chain snapshot ingest router."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from datetime import UTC, date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.data import squeezemetrics, store
from app.deps import Conn, Now, ReadConn, require_write_token
from app.domain import options_chain, volatility
from app.domain.bars import NEW_YORK
from app.domain.dossier import (
    FORBIDDEN_POSITION_WORDS_ZH,
    FORBIDDEN_TEXT_REGEXES_EN,
    FORBIDDEN_TEXT_WORDS_ZH,
    LOCAL_PATH_RE,
)
from app.screens import memo

router = APIRouter()

OPTIONS_SYMBOLS: tuple[tuple[str, str], ...] = (
    ("SPY", "标普500 ETF"),
    ("QQQ", "纳指100 ETF"),
    ("IWM", "罗素2000 ETF"),
)

_SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9._\-]{0,15}$")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_MAX_SOURCE_LEN = 60
_MAX_CONTRACTS_PER_SNAPSHOT = 25000


def _sanitize_text(raw: str) -> str:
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


CHAIN_MISSING_NOTE = (
    "尚未接入全量期权链快照（full_chain）；GEX、Gamma Flip、Call/Put Wall 与 Max Pain "
    "均保持空值，不作虚构估算。"
)
CHAIN_EXPIRIES_ONLY_NOTE = (
    "当前仅存有期权到期日列表（expiries_only），尚未接入全量合约 OI/IV 快照；"
    "GEX、Gamma Flip、Call/Put Wall 与 Max Pain 均保持空值，不作虚构估算。"
)
CHAIN_AVAILABLE_NOTE = (
    "基于已入库的收盘期权链快照计算；GEX 口径为做市商多 Call / 空 Put 静态估算"
    "（eod_oi_dealer_long_call_short_put），非实时成交方向。"
)


class _StrictOptionsModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OptionContractInputModel(_StrictOptionsModel):
    expiry: str
    strike: float
    right: Literal["call", "put"]
    oi: int = Field(ge=0)
    volume: int | None = Field(default=None, ge=0)
    iv: float | None = None
    gamma: float | None = None

    @field_validator("expiry")
    @classmethod
    def validate_expiry(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) != 10:
            raise ValueError(f"expiry 必须为 YYYY-MM-DD 格式：{value!r}")
        else:
            pass
        try:
            return date.fromisoformat(cleaned).isoformat()
        except ValueError as exc:
            raise ValueError(f"expiry 日期无效：{value!r}") from exc

    @field_validator("strike")
    @classmethod
    def validate_strike(cls, value: float) -> float:
        fval = float(value)
        if not math.isfinite(fval) or fval <= 0.0:
            raise ValueError("strike 必须为正有限数值")
        else:
            return fval

    @field_validator("iv")
    @classmethod
    def validate_iv(cls, value: float | None) -> float | None:
        if value is None:
            return None
        else:
            pass
        fval = float(value)
        if not math.isfinite(fval) or fval <= 0.0 or fval > 10.0:
            raise ValueError("iv 必须位于 (0, 10] 区间内")
        else:
            return fval

    @field_validator("gamma")
    @classmethod
    def validate_gamma(cls, value: float | None) -> float | None:
        if value is None:
            return None
        else:
            pass
        fval = float(value)
        if not math.isfinite(fval) or fval < 0.0:
            raise ValueError("gamma 必须为非负有限数值")
        else:
            return fval


class OptionsChainSnapshotRequest(_StrictOptionsModel):
    symbol: str
    as_of: str
    source: str
    spot: float
    risk_free_rate: float = options_chain.DEFAULT_RISK_FREE_RATE
    contracts: list[OptionContractInputModel] = Field(
        min_length=1, max_length=_MAX_CONTRACTS_PER_SNAPSHOT
    )

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not _SYMBOL_RE.fullmatch(cleaned):
            raise ValueError(f"symbol 格式无效：{value!r}")
        else:
            return cleaned

    @field_validator("as_of")
    @classmethod
    def validate_as_of(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) != 10:
            raise ValueError(f"as_of 必须为 YYYY-MM-DD 格式：{value!r}")
        else:
            pass
        try:
            return date.fromisoformat(cleaned).isoformat()
        except ValueError as exc:
            raise ValueError(f"as_of 日期无效：{value!r}") from exc

    @field_validator("source")
    @classmethod
    def validate_source(cls, value: str) -> str:
        cleaned = _sanitize_text(value)
        if not cleaned:
            raise ValueError("source 不能为空")
        else:
            pass
        if len(cleaned) > _MAX_SOURCE_LEN:
            raise ValueError(f"source 长度不能超过 {_MAX_SOURCE_LEN} 字符")
        else:
            pass
        return _lint_untrusted_text("source", cleaned)

    @field_validator("spot")
    @classmethod
    def validate_spot(cls, value: float) -> float:
        fval = float(value)
        if not math.isfinite(fval) or fval <= 0.0:
            raise ValueError("spot 必须为正有限数值")
        else:
            return fval

    @field_validator("risk_free_rate")
    @classmethod
    def validate_r(cls, value: float) -> float:
        fval = float(value)
        if not math.isfinite(fval) or fval < -0.05 or fval > 0.25:
            raise ValueError("risk_free_rate 必须位于 [-0.05, 0.25] 区间内")
        else:
            return fval


class ExpiryChainSummaryModel(BaseModel):
    expiry: str
    call_oi: int
    put_oi: int
    oi_pcr: float | None = None
    net_gex_bn: float
    call_wall: float | None = None
    put_wall: float | None = None
    max_pain: float | None = None


class OptionsVolumePcrRowModel(BaseModel):
    symbol: str
    label: str
    as_of: str | None = None
    call_volume: int | None = None
    put_volume: int | None = None
    volume_pcr: float | None = None
    volume_pcr_1y_pct: float | None = None


class OpexContextModel(BaseModel):
    as_of: str
    next_monthly_opex: str
    days_to_opex: int
    prev_monthly_opex: str
    days_since_prev_opex: int
    opex_window: options_chain.OpexWindow
    gex_regime: volatility.GexRegime
    regime_explainer_zh: str


class OptionsStructurePanelModel(BaseModel):
    symbol: str = "SPY"
    as_of: str | None = None
    volume_pcr: list[OptionsVolumePcrRowModel] = Field(default_factory=list)
    opex: OpexContextModel | None = None
    expiries: list[str] = Field(default_factory=list)
    expiries_as_of: str | None = None
    chain_available: bool = False
    chain_source: str | None = None
    chain_as_of: str | None = None
    chain_spot: float | None = None
    basis: str | None = None
    total_net_gex_bn: float | None = None
    gamma_flip: float | None = None
    call_wall: float | None = None
    put_wall: float | None = None
    max_pain: float | None = None
    oi_pcr: float | None = None
    per_expiry: list[ExpiryChainSummaryModel] = Field(default_factory=list)
    chain_note: str = CHAIN_MISSING_NOTE


class OptionsChainIngestResponse(BaseModel):
    symbol: str
    as_of: str
    snapshot_kind: Literal["full_chain"] = "full_chain"
    contract_count: int
    expiries_count: int
    total_net_gex_bn: float
    gamma_flip: float | None = None
    call_wall: float | None = None
    put_wall: float | None = None
    max_pain: float | None = None
    oi_pcr: float | None = None
    basis: str
    generation: int


def _parse_str_list_json(raw: object) -> list[str]:
    if not isinstance(raw, str) or not raw.strip():
        return []
    else:
        pass
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(parsed, list):
        return []
    else:
        return [str(item) for item in parsed if isinstance(item, str) and len(item) == 10]


def _parse_analytics_json(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    else:
        pass
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None
    if isinstance(parsed, dict):
        return parsed
    else:
        return None


def _opt_float(val: object) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    elif isinstance(val, (int, float)):
        fval = float(val)
        return fval if math.isfinite(fval) else None
    else:
        return None


def _serialize_chain_analytics(analytics: options_chain.ChainAnalytics) -> dict[str, Any]:
    return {
        "spot": analytics.spot,
        "as_of": analytics.as_of,
        "total_net_gex_bn": analytics.total_net_gex_bn,
        "gamma_flip": analytics.gamma_flip,
        "call_wall": analytics.call_wall,
        "put_wall": analytics.put_wall,
        "max_pain": analytics.max_pain,
        "oi_pcr": analytics.oi_pcr,
        "basis": analytics.basis,
        "per_expiry": [
            {
                "expiry": item.expiry,
                "call_oi": item.call_oi,
                "put_oi": item.put_oi,
                "oi_pcr": item.oi_pcr,
                "net_gex_bn": item.net_gex_bn,
                "call_wall": item.call_wall,
                "put_wall": item.put_wall,
                "max_pain": item.max_pain,
            }
            for item in analytics.per_expiry
        ],
    }


def _build_per_expiry_models(raw_list: object) -> list[ExpiryChainSummaryModel]:
    if not isinstance(raw_list, list):
        return []
    else:
        pass
    out: list[ExpiryChainSummaryModel] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        else:
            pass
        expiry = item.get("expiry")
        net_gex = _opt_float(item.get("net_gex_bn"))
        if not isinstance(expiry, str) or net_gex is None:
            continue
        else:
            pass
        out.append(
            ExpiryChainSummaryModel(
                expiry=expiry,
                call_oi=int(item.get("call_oi", 0)),
                put_oi=int(item.get("put_oi", 0)),
                oi_pcr=_opt_float(item.get("oi_pcr")),
                net_gex_bn=net_gex,
                call_wall=_opt_float(item.get("call_wall")),
                put_wall=_opt_float(item.get("put_wall")),
                max_pain=_opt_float(item.get("max_pain")),
            )
        )
    return out


def build_options_structure(
    conn: sqlite3.Connection,
    *,
    gex_value_bn: float | None = None,
    gex_regime: volatility.GexRegime = "unavailable",
    as_of: str | None = None,
    opex_ref_date: str | None = None,
    symbol: str = "SPY",
) -> OptionsStructurePanelModel:
    """Assemble honest options structure panel from independent volume PCR & chain snapshots."""
    sym = symbol.strip().upper() or "SPY"
    opt_series = store.list_series_by_prefix(conn, "OPT_VOL_")

    vol_rows: list[OptionsVolumePcrRowModel] = []
    candidate_dates: list[str] = []
    for row_sym, row_label in OPTIONS_SYMBOLS:
        summary = options_chain.build_volume_pcr_row(
            row_sym,
            row_label,
            call_series=opt_series.get(f"OPT_VOL_CALL_{row_sym}", []),
            put_series=opt_series.get(f"OPT_VOL_PUT_{row_sym}", []),
            pcr_series=opt_series.get(f"OPT_VOL_PCR_{row_sym}", []),
            as_of=as_of,
        )
        if summary.as_of is not None:
            candidate_dates.append(summary.as_of)
        else:
            pass
        vol_rows.append(
            OptionsVolumePcrRowModel(
                symbol=summary.symbol,
                label=summary.label,
                as_of=summary.as_of,
                call_volume=summary.call_volume,
                put_volume=summary.put_volume,
                volume_pcr=summary.volume_pcr,
                volume_pcr_1y_pct=summary.volume_pcr_1y_pct,
            )
        )

    exp_snap = store.get_latest_options_chain_snapshot(conn, sym, "expiries_only", as_of=as_of)
    full_snap = store.get_latest_options_chain_snapshot(conn, sym, "full_chain", as_of=as_of)

    exp_list_only = _parse_str_list_json(exp_snap["expiries_json"]) if exp_snap is not None else []
    exp_date_only = str(exp_snap["as_of"]) if exp_snap is not None else None
    if exp_date_only is not None:
        candidate_dates.append(exp_date_only)
    else:
        pass

    full_analytics = (
        _parse_analytics_json(full_snap["analytics_json"]) if full_snap is not None else None
    )
    full_date: str | None = None
    full_expiries: list[str] = []
    if full_snap is not None and full_analytics is not None:
        full_date = str(full_snap["as_of"])
        candidate_dates.append(full_date)
        full_expiries = _parse_str_list_json(full_snap["expiries_json"])
    else:
        pass

    if as_of is not None:
        effective_as_of: str | None = as_of[:10]
    elif candidate_dates:
        effective_as_of = max(candidate_dates)
    else:
        effective_as_of = None

    filter_as_of = (
        as_of[:10]
        if as_of is not None
        else (opex_ref_date[:10] if opex_ref_date is not None else effective_as_of)
    )
    if filter_as_of is not None:
        exp_list_only = [d for d in exp_list_only if d[:10] >= filter_as_of]
        full_expiries = [d for d in full_expiries if d[:10] >= filter_as_of]
    else:
        pass

    if full_snap is not None and full_analytics is not None and full_date is not None:
        if exp_date_only is not None and exp_list_only and exp_date_only >= full_date:
            expiries = exp_list_only
            expiries_as_of: str | None = exp_date_only
        elif full_expiries:
            expiries = full_expiries
            expiries_as_of = full_date
        else:
            expiries = exp_list_only
            expiries_as_of = exp_date_only
        chain_available = True
        chain_source: str | None = str(full_snap["source"])
        chain_as_of: str | None = full_date
        chain_spot: float | None = _opt_float(full_snap["spot"])
        basis: str | None = str(full_analytics.get("basis") or options_chain.DEALER_GEX_BASIS)
        total_net_gex_bn = _opt_float(full_analytics.get("total_net_gex_bn"))
        gamma_flip = _opt_float(full_analytics.get("gamma_flip"))
        call_wall = _opt_float(full_analytics.get("call_wall"))
        put_wall = _opt_float(full_analytics.get("put_wall"))
        max_pain = _opt_float(full_analytics.get("max_pain"))
        oi_pcr = _opt_float(full_analytics.get("oi_pcr"))
        per_expiry = _build_per_expiry_models(full_analytics.get("per_expiry"))
        chain_note = CHAIN_AVAILABLE_NOTE
    else:
        expiries = exp_list_only
        expiries_as_of = exp_date_only
        chain_available = False
        chain_source = None
        chain_as_of = None
        chain_spot = None
        basis = None
        total_net_gex_bn = None
        gamma_flip = None
        call_wall = None
        put_wall = None
        max_pain = None
        oi_pcr = None
        per_expiry = []
        chain_note = CHAIN_EXPIRIES_ONLY_NOTE if expiries else CHAIN_MISSING_NOTE

    opex_day_str = filter_as_of
    if opex_day_str is not None:
        opex_ctx: OpexContextModel | None = None
        try:
            ctx = options_chain.build_opex_context(
                date.fromisoformat(opex_day_str), gex_value_bn, gex_regime
            )
            opex_ctx = OpexContextModel(
                as_of=ctx.as_of,
                next_monthly_opex=ctx.next_monthly_opex,
                days_to_opex=ctx.days_to_opex,
                prev_monthly_opex=ctx.prev_monthly_opex,
                days_since_prev_opex=ctx.days_since_prev_opex,
                opex_window=ctx.opex_window,
                gex_regime=ctx.gex_regime,
                regime_explainer_zh=ctx.regime_explainer_zh,
            )
        except ValueError:
            opex_ctx = None
    else:
        opex_ctx = None

    return OptionsStructurePanelModel(
        symbol=sym,
        as_of=effective_as_of,
        volume_pcr=vol_rows,
        opex=opex_ctx,
        expiries=expiries,
        expiries_as_of=expiries_as_of,
        chain_available=chain_available,
        chain_source=chain_source,
        chain_as_of=chain_as_of,
        chain_spot=chain_spot,
        basis=basis,
        total_net_gex_bn=total_net_gex_bn,
        gamma_flip=gamma_flip,
        call_wall=call_wall,
        put_wall=put_wall,
        max_pain=max_pain,
        oi_pcr=oi_pcr,
        per_expiry=per_expiry,
        chain_note=chain_note,
    )


@router.post(
    "/api/options/chain-snapshot",
    operation_id="ingestOptionsChainSnapshot",
    response_model=OptionsChainIngestResponse,
    dependencies=[Depends(require_write_token)],
)
def ingest_options_chain_snapshot(
    body: OptionsChainSnapshotRequest,
    conn: Conn,
    now: Now,
) -> OptionsChainIngestResponse:
    """Validate, analyze, and persist a full options chain snapshot (token-gated)."""
    domain_contracts = [
        options_chain.OptionContractInput(
            expiry=c.expiry,
            strike=c.strike,
            right=c.right,
            oi=c.oi,
            volume=c.volume,
            iv=c.iv,
            gamma=c.gamma,
        )
        for c in body.contracts
    ]
    try:
        analytics = options_chain.compute_chain_analytics(
            body.spot,
            body.as_of,
            domain_contracts,
            r=body.risk_free_rate,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    expiries = sorted({c.expiry for c in domain_contracts})
    contracts_payload = [
        {
            "expiry": c.expiry,
            "strike": c.strike,
            "right": c.right,
            "oi": c.oi,
            "volume": c.volume,
            "iv": c.iv,
            "gamma": c.gamma,
        }
        for c in domain_contracts
    ]
    analytics_payload = _serialize_chain_analytics(analytics)
    fetched_at = now.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")

    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    else:
        pass
    try:
        store.upsert_options_chain_snapshot(
            conn,
            symbol=body.symbol,
            as_of=body.as_of,
            snapshot_kind="full_chain",
            source=body.source,
            spot=analytics.spot,
            expiries_json=json.dumps(expiries, separators=(",", ":")),
            contracts_json=json.dumps(contracts_payload, separators=(",", ":")),
            analytics_json=json.dumps(analytics_payload, ensure_ascii=False, separators=(",", ":")),
            fetched_at=fetched_at,
        )
        store.upsert_freshness(
            conn,
            dataset_key=f"OPTIONS_CHAIN_{body.symbol}",
            dataset_group="iv",
            source=body.source,
            as_of=body.as_of,
            sla_sessions=1,
            state="ok",
            last_error=None,
            updated_at=fetched_at,
        )
        gen = store.bump_generation(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    memo.invalidate(conn, "volatility")
    memo.invalidate(conn, "options")
    memo.invalidate(conn, "status")
    return OptionsChainIngestResponse(
        symbol=body.symbol,
        as_of=body.as_of,
        contract_count=len(domain_contracts),
        expiries_count=len(expiries),
        total_net_gex_bn=analytics.total_net_gex_bn,
        gamma_flip=analytics.gamma_flip,
        call_wall=analytics.call_wall,
        put_wall=analytics.put_wall,
        max_pain=analytics.max_pain,
        oi_pcr=analytics.oi_pcr,
        basis=analytics.basis,
        generation=gen,
    )


@router.get(
    "/api/options/summary",
    operation_id="getOptionsSummary",
    response_model=OptionsStructurePanelModel,
)
def get_options_summary(
    conn: ReadConn,
    now: Now,
    symbol: Annotated[str, Query()] = "SPY",
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """Return honest options volume PCR, OPEX context, expiries, and stored chain analytics."""
    sym = symbol.strip().upper()
    if not _SYMBOL_RE.fullmatch(sym):
        raise HTTPException(422, f"symbol 格式无效：{symbol!r}")
    else:
        pass
    cache_key = f"options:summary:sym={sym}"
    day_bucket = memo.ny_session_day(now)
    today_ny = now.astimezone(NEW_YORK).date().isoformat()

    def _build() -> OptionsStructurePanelModel:
        gex_rows = store.get_series(conn, squeezemetrics.GEX_KEY)
        if gex_rows:
            gex_val: float | None = float(gex_rows[-1][1])
            gex_regime = volatility.classify_gex_regime(gex_val)
        else:
            gex_val = None
            gex_regime = "unavailable"
        return build_options_structure(
            conn,
            gex_value_bn=gex_val,
            gex_regime=gex_regime,
            as_of=None,
            opex_ref_date=today_ny,
            symbol=sym,
        )

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build, session_day=day_bucket)
    else:
        return memo.remember(conn, cache_key, _build, session_day=day_bucket)
