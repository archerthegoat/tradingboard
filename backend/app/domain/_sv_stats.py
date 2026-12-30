"""Hypothesis family, Dev fingerprint, HAC Sharpe, DSR, bootstrap CI, and activity gates.

Strictly pure Python (stdlib + sibling `app.domain.*` only, zero I/O, zero Pydantic,
zero `pandas`/`numpy`, zero `adjclose`, `BARE_IF_LIMIT = 0`).
"""

from __future__ import annotations

import hashlib
import math
import random
import re
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any, Literal

from app.domain import calendar as cal
from app.domain import series_core as ev
from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import total_return as tr
from app.domain import verify_core
from app.domain._sv_types import (
    BOOTSTRAP_MEAN_BLOCK,
    BOOTSTRAP_RESAMPLES,
    DEV_EXPOSURE_MAX,
    DEV_EXPOSURE_MAX_MULTI_ASSET,
    DEV_EXPOSURE_MIN,
    DIP_BUY_DEPLOY_EPS,
    DSR_MIN_FAMILY_ROWS_FOR_EMP_VAR,
    MATERIAL_REBALANCE_L1_THRESHOLD,
    MIN_DEV_MATERIAL_REBALANCES,
    MIN_DEV_ROUND_TRIPS,
    MIN_DIP_BUY_EPISODES,
    MIN_HAC_SESSIONS,
    MIN_MULTI_ASSET_L1_DISPERSION,
    SCHMITT_DELTA,
    V16_DEV_EXPOSURE_MIN,
    V16_MIN_DEV_MATERIAL_REBALANCES,
    V16_MIN_DEV_MATERIAL_REBALANCES_PER_YEAR,
    V16_MIN_DEV_ROUND_TRIPS,
    V16_MIN_DEV_ROUND_TRIPS_PER_YEAR,
    ZIGZAG_BEAR_THRESHOLD,
    HacSharpeResult,
    PolitisRomanoCiResult,
    SchmittActivityResult,
    StrategyDsrResult,
)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _validate_domain_iso_date(raw: str, label: str) -> None:
    if not isinstance(raw, str) or _ISO_DATE_RE.fullmatch(raw) is None:
        raise ValueError(f"{label} 必须为 YYYY-MM-DD 规范日期，实测 {raw!r}")
    else:
        pass
    if date.fromisoformat(raw).isoformat() != raw:
        raise ValueError(f"{label} 非规范 YYYY-MM-DD 日期：{raw!r}")
    else:
        pass


def resolve_dev_scored_cutoff(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    *,
    oos_start: str = verify_core.FINAL_OOS_START,
) -> tuple[str, int]:
    """Compute `(dev_scored_end_date, n_purge)` strictly from common pre-OOS trading sessions."""
    _validate_domain_iso_date(oos_start, "oos_start")
    req_syms = sp.referenced_symbols(spec)
    common_dates: set[str] | None = None
    for sym in req_syms:
        s_dates = {b.date for b in bundle.bars_by_symbol.get(sym, ()) if b.date < oos_start}
        if common_dates is None:
            common_dates = s_dates
        else:
            common_dates &= s_dates
    dev_dates = sorted(common_dates) if common_dates else []
    if not dev_dates:
        raise ValueError("insufficient_dev_dates: no common pre-OOS trading sessions")
    else:
        pass
    emb = sp.effective_embargo_sessions(spec)
    n_purge = verify_core.effective_embargo_sessions(dev_dates, oos_start, embargo_days=emb)
    if len(dev_dates) <= n_purge:
        raise ValueError(
            f"insufficient_dev_dates: {len(dev_dates)} pre-OOS sessions <= embargo {n_purge}"
        )
    else:
        return dev_dates[len(dev_dates) - 1 - n_purge], n_purge


# ---------------------------------------------------------------------------
# 1. Server-side hypothesis family, multi-series Dev fingerprint & sub-seeds
# ---------------------------------------------------------------------------


def _collect_all_primitives(spec: sp.StrategySpec) -> list[sp.PrimitiveNode]:
    out: list[sp.PrimitiveNode] = []

    def _walk(node: sp.SignalNode | None) -> None:
        if node is None:
            return
        elif isinstance(node, sp.PrimitiveNode):
            out.append(node)
        else:
            for ch in node.children:
                _walk(ch)

    _walk(spec.regime.signal)
    for vnode in spec.regime.votes:
        _walk(vnode)
    _walk(spec.selection.filter_signal)
    return out


_V14_ASSET_BUCKET_MAP: Mapping[str, str] = {
    "EQUITY_SPX": "US_EQUITY_BROAD",
    "SPY": "US_EQUITY_BROAD",
    "QQQ": "US_EQUITY_BROAD",
    "IWM": "US_EQUITY_BROAD",
    "RSP": "US_EQUITY_BROAD",
    "VOO": "US_EQUITY_BROAD",
    "VTI": "US_EQUITY_BROAD",
    "DIA": "US_EQUITY_BROAD",
    "XLB": "US_SECTORS",
    "XLE": "US_SECTORS",
    "XLF": "US_SECTORS",
    "XLI": "US_SECTORS",
    "XLK": "US_SECTORS",
    "XLP": "US_SECTORS",
    "XLRE": "US_SECTORS",
    "XLU": "US_SECTORS",
    "XLV": "US_SECTORS",
    "XLY": "US_SECTORS",
    "XLC": "US_SECTORS",
    "SMH": "US_SECTORS",
    "TLT": "US_RATES",
    "IEF": "US_RATES",
    "SHY": "US_RATES",
    "AGG": "US_RATES",
    "BND": "US_RATES",
    "HYG": "CREDIT",
    "LQD": "CREDIT",
    "JNK": "CREDIT",
    "GLD": "COMMODITIES",
    "SLV": "COMMODITIES",
    "DBC": "COMMODITIES",
    "USO": "COMMODITIES",
    "EFA": "INTL_EQUITY",
    "EEM": "INTL_EQUITY",
    "VEA": "INTL_EQUITY",
    "VWO": "INTL_EQUITY",
}


def canonical_v14_asset_bucket(sym: str) -> str:
    """Map a symbol or factor root into its canonical coarse `strategy-proto-v1.4` bucket."""
    upper = sym.strip().upper()
    if upper in _V14_ASSET_BUCKET_MAP:
        return _V14_ASSET_BUCKET_MAP[upper]
    else:
        root = ev.reading_root(sym)
        if root in _V14_ASSET_BUCKET_MAP:
            return _V14_ASSET_BUCKET_MAP[root]
        else:
            return root


def derive_strategy_hypothesis_family(
    spec: sp.StrategySpec,
    event_metadata: Mapping[str, sp.EventOrthogonalityMeta],
    *,
    protocol_version: str = sp.STRATEGY_PROTOCOL_VERSION,
) -> str:
    """Deterministically derive server-side `hypothesis_family` from semantic spec + event lineage.

    Format:
    - `strategy-proto-v1.4` / `v1.5`: `strategy:v14:{objective}:{'+'.join(sorted(buckets))}`
    - `strategy-proto-v1.0..v1.3`: `strategy:{objective}:{'+'.join(sorted(roots))}` (frozen)
    Clients may never supply or override this string.
    """
    is_v1_4_plus = protocol_version in sp.POOLED_V14_PLUS_PROTOCOL_VERSIONS

    def _sym_tok(raw_sym: str) -> str:
        return canonical_v14_asset_bucket(raw_sym) if is_v1_4_plus else ev.reading_root(raw_sym)

    tokens: set[str] = set()
    for sym in spec.universe.symbols:
        tokens.add(_sym_tok(sym))
    if spec.selection.rank_by_rel_strength_benchmark is not None:
        tokens.add(_sym_tok(spec.selection.rank_by_rel_strength_benchmark))
    else:
        pass

    for node in _collect_all_primitives(spec):
        if node.kind == "event_ref":
            ek = node.event_key or ""
            meta = event_metadata.get(ek)
            if meta is None:
                raise ValueError(f"missing_event_orthogonality_metadata: {ek!r}")
            else:
                fam = meta.hypothesis_family.strip()
                if not fam:
                    raise ValueError(f"empty_event_hypothesis_family: {ek!r}")
                else:
                    tokens.add(fam)
            if node.exit_event_ref is not None:
                ex_key = node.exit_event_ref.event_key
                ex_meta = event_metadata.get(ex_key)
                if ex_meta is None:
                    raise ValueError(f"missing_event_orthogonality_metadata: {ex_key!r}")
                else:
                    ex_fam = ex_meta.hypothesis_family.strip()
                    if not ex_fam:
                        raise ValueError(f"empty_event_hypothesis_family: {ex_key!r}")
                    else:
                        tokens.add(ex_fam)
            else:
                pass
        elif node.kind in {"series_level", "series_percentile"}:
            if node.series_key is not None:
                tokens.add(f"macro:{node.series_key}")
            else:
                pass
        else:
            if node.symbol and node.symbol != "$leg":
                tokens.add(_sym_tok(node.symbol))
            else:
                pass
            if node.benchmark is not None:
                tokens.add(_sym_tok(node.benchmark))
            else:
                pass

    if is_v1_4_plus:
        return f"strategy:v14:{spec.objective_enum}:{'+'.join(sorted(tokens))}"
    else:
        return f"strategy:{spec.objective_enum}:{'+'.join(sorted(tokens))}"


def _encode_event_status_float(status: str | None) -> float:
    if status == "triggered":
        return 1.0
    elif status == "not_triggered":
        return 0.0
    else:
        return -1.0


def compute_strategy_data_fingerprint(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    *,
    oos_start: str = verify_core.FINAL_OOS_START,
    dev_end_date: str | None = None,
) -> str:
    """Compute Dev-only multi-series SHA-256 fingerprint strictly over scored Dev data.

    Covers `close:/open:/high:/low:/div:` for every referenced symbol, `us3m` fixings when
    `cash_yield == "US3M"`, and `event:<key>` timelines. When `dev_end_date` is omitted,
    automatically applies `resolve_dev_scored_cutoff` (purging `effective_embargo_sessions`
    before `oos_start`) so calling this helper directly on a full bundle, a truncated `explore`
    bundle, or a mutated-OOS bundle always yields the exact same fingerprint as `validate_strategy`.
    """
    _validate_domain_iso_date(oos_start, "oos_start")
    if dev_end_date is not None:
        _validate_domain_iso_date(dev_end_date, "dev_end_date")
    else:
        pass
    req_syms = sp.referenced_symbols(spec)
    primary_sym = spec.universe.symbols[0]
    primary_bars = bundle.bars_by_symbol.get(primary_sym, ())

    eff_dev_end = dev_end_date
    if eff_dev_end is None:
        try:
            eff_dev_end, _ = resolve_dev_scored_cutoff(spec, bundle, oos_start=oos_start)
        except ValueError:
            eff_dev_end = None
    else:
        pass

    def _in_dev(d: str) -> bool:
        return d < oos_start and (eff_dev_end is None or d <= eff_dev_end)

    primary_dates: list[str] = []
    primary_closes: list[float] = []
    for bar in primary_bars:
        if _in_dev(bar.date):
            primary_dates.append(bar.date)
            primary_closes.append(float(bar.close))
        else:
            pass

    extra_series: dict[str, list[tuple[str, float]]] = {}
    for sym in req_syms:
        bars = bundle.bars_by_symbol.get(sym, ())
        closes: list[tuple[str, float]] = []
        opens: list[tuple[str, float]] = []
        highs: list[tuple[str, float]] = []
        lows: list[tuple[str, float]] = []
        for bar in bars:
            if _in_dev(bar.date):
                closes.append((bar.date, float(bar.close)))
                opens.append((bar.date, float(bar.open)))
                highs.append((bar.date, float(bar.high)))
                lows.append((bar.date, float(bar.low)))
            else:
                pass
        extra_series[f"close:{sym}"] = closes
        extra_series[f"open:{sym}"] = opens
        extra_series[f"high:{sym}"] = highs
        extra_series[f"low:{sym}"] = lows

        if spec.return_basis == "total_return":
            dmap = bundle.dividends_by_symbol.get(sym, {})
            extra_series[f"div:{sym}"] = [
                (d, float(v)) for d, v in sorted(dmap.items()) if _in_dev(d)
            ]
        else:
            pass

    if spec.execution.cash_yield == "US3M":
        extra_series["us3m"] = [(d, float(r)) for d, r in sorted(bundle.us3m_fixings) if _in_dev(d)]
    else:
        pass

    for ek in sp.referenced_event_keys(spec):
        tmap = bundle.event_timelines.get(ek, {})
        extra_series[f"event:{ek}"] = [
            (d, _encode_event_status_float(st)) for d, st in sorted(tmap.items()) if _in_dev(d)
        ]

    for mk in sp.referenced_macro_series(spec):
        m_rule = bundle.macro_avail_rules.get(mk, sp.MACRO_SERIES_DEFAULT_AVAIL_RULES.get(mk, "t1"))
        m_pts = bundle.macro_series.get(mk, ())
        extra_series[f"macro:{mk}"] = [
            (obs_d, float(v))
            for obs_d, v in sorted(m_pts)
            if _in_dev(obs_d) and _in_dev(cal.available_on(obs_d, m_rule))
        ]

    return verify_core.compute_data_fingerprint(
        primary_dates,
        primary_closes,
        oos_start=oos_start,
        extra_series=extra_series,
    )


def derive_sub_seed(perm_seed: str, null_id: str, window_id: str) -> tuple[int, str]:
    """Derive deterministic 64-bit RNG sub-seed via SHA-256 (never built-in `hash()`)."""
    digest = hashlib.sha256(f"{perm_seed}|{null_id}|{window_id}".encode()).hexdigest()[:16]
    return int(digest, 16), digest


def resolve_strategy_data_tier(symbol_data_tiers: Mapping[str, tr.DataTier]) -> tr.DataTier:
    """Conservative worst-tier rollup across universe symbols."""
    tiers = set(symbol_data_tiers.values())
    if "synthetic_tr" in tiers:
        return "synthetic_tr"
    elif "untradeable_index" in tiers:
        return "untradeable_index"
    else:
        return "tradeable_etf"


def is_long_history_dev_tier_allowed(
    protocol_version: str,
    data_tier: tr.DataTier,
    *,
    mode: verify_core.ValidationMode,
) -> bool:
    """Return True when `v1.4` / `v1.5` allows `untradeable_index` bars strictly in Dev.

    `synthetic_tr` stays forbidden for promotion across all protocols, and promotion always
    requires `tradeable_etf` with `FINAL_OOS_START = 2022-12-01`.
    """
    if (
        data_tier != "untradeable_index"
        or protocol_version not in sp.POOLED_V14_PLUS_PROTOCOL_VERSIONS
    ):
        return False
    else:
        return mode in {"descriptive", "explore", "promote_check"}


# ---------------------------------------------------------------------------
# 2. Core statistics: HAC Sharpe, Mertens SE, Strategy DSR, Politis–Romano CI
# ---------------------------------------------------------------------------


def compute_hac_sharpe(excess_returns: Sequence[float]) -> HacSharpeResult:
    """Lo(2002)-style Newey–West / Bartlett HAC annualized Sharpe (`1/T` PSD autocovariances).

    Returns `sr_ann = None` with `missing_reason = "lo_variance_degenerate"` whenever
    `T < 252`, any value is non-finite, `gamma_0 <= 1e-18`, or `eta <= 1e-12`.
    """
    t_len = len(excess_returns)
    lag_l = int(math.floor(4.0 * ((t_len / 100.0) ** (2.0 / 9.0)))) if t_len > 0 else 0
    if t_len < MIN_HAC_SESSIONS:
        return HacSharpeResult(
            sr_ann=None,
            sr_daily_hac=None,
            sr_daily_raw=None,
            mean_daily=None,
            gamma_0=None,
            eta=None,
            lag_l=lag_l,
            n_obs=t_len,
            skewness=None,
            kurtosis=None,
            missing_reason="lo_variance_degenerate",
        )
    else:
        pass

    x_bar = math.fsum(excess_returns) / t_len
    if not math.isfinite(x_bar):
        return HacSharpeResult(
            sr_ann=None,
            sr_daily_hac=None,
            sr_daily_raw=None,
            mean_daily=None,
            gamma_0=None,
            eta=None,
            lag_l=lag_l,
            n_obs=t_len,
            skewness=None,
            kurtosis=None,
            missing_reason="lo_variance_degenerate",
        )
    else:
        pass

    centered = [x - x_bar for x in excess_returns]
    gamma_0 = math.sumprod(centered, centered) / t_len
    if not math.isfinite(gamma_0) or gamma_0 <= 1e-18:
        return HacSharpeResult(
            sr_ann=None,
            sr_daily_hac=None,
            sr_daily_raw=None,
            mean_daily=x_bar,
            gamma_0=gamma_0 if math.isfinite(gamma_0) else None,
            eta=None,
            lag_l=lag_l,
            n_obs=t_len,
            skewness=None,
            kurtosis=None,
            missing_reason="lo_variance_degenerate",
        )
    else:
        pass

    max_k = min(lag_l, t_len - 1)
    eta_sum = 0.0
    inv_t_g0 = 1.0 / (t_len * gamma_0)
    denom_w = lag_l + 1.0
    for k in range(1, max_k + 1):
        # 1/T denominator guarantees Bartlett long-run variance is positive semi-definite.
        rho_k = math.sumprod(centered[k:], centered[:-k]) * inv_t_g0
        eta_sum += (1.0 - k / denom_w) * rho_k
    eta = 1.0 + 2.0 * eta_sum
    if not math.isfinite(eta) or eta <= 1e-12:
        return HacSharpeResult(
            sr_ann=None,
            sr_daily_hac=None,
            sr_daily_raw=None,
            mean_daily=x_bar,
            gamma_0=gamma_0,
            eta=eta if math.isfinite(eta) else None,
            lag_l=lag_l,
            n_obs=t_len,
            skewness=None,
            kurtosis=None,
            missing_reason="lo_variance_degenerate",
        )
    else:
        pass

    sd_raw = math.sqrt(gamma_0)
    sr_daily_raw = x_bar / sd_raw
    sr_daily_hac = x_bar / math.sqrt(gamma_0 * eta)
    sr_ann = math.sqrt(252.0) * sr_daily_hac

    c_sq = [u * u for u in centered]
    m3 = math.sumprod(c_sq, centered) / t_len
    m4 = math.sumprod(c_sq, c_sq) / t_len
    skew = m3 / (gamma_0 * sd_raw)
    kurt = m4 / (gamma_0 * gamma_0)

    if not (math.isfinite(sr_ann) and math.isfinite(skew) and math.isfinite(kurt)):
        return HacSharpeResult(
            sr_ann=None,
            sr_daily_hac=None,
            sr_daily_raw=None,
            mean_daily=x_bar,
            gamma_0=gamma_0,
            eta=eta,
            lag_l=lag_l,
            n_obs=t_len,
            skewness=None,
            kurtosis=None,
            missing_reason="lo_variance_degenerate",
        )
    else:
        return HacSharpeResult(
            sr_ann=sr_ann,
            sr_daily_hac=sr_daily_hac,
            sr_daily_raw=sr_daily_raw,
            mean_daily=x_bar,
            gamma_0=gamma_0,
            eta=eta,
            lag_l=lag_l,
            n_obs=t_len,
            skewness=skew,
            kurtosis=kurt,
            missing_reason=None,
        )


def _fast_hac_sharpe_ann(excess_returns: Sequence[float]) -> float | None:
    """Fast scalar-only HAC annualized Sharpe used inside the 5,000-draw null loop."""
    t_len = len(excess_returns)
    if t_len < MIN_HAC_SESSIONS:
        return None
    else:
        pass
    x_bar = math.fsum(excess_returns) / t_len
    if not math.isfinite(x_bar):
        return None
    else:
        pass
    centered = [x - x_bar for x in excess_returns]
    gamma_0 = math.sumprod(centered, centered) / t_len
    if not math.isfinite(gamma_0) or gamma_0 <= 1e-18:
        return None
    else:
        pass
    lag_l = int(math.floor(4.0 * ((t_len / 100.0) ** (2.0 / 9.0))))
    max_k = min(lag_l, t_len - 1)
    inv_t_g0 = 1.0 / (t_len * gamma_0)
    denom_w = lag_l + 1.0
    eta_sum = 0.0
    for k in range(1, max_k + 1):
        eta_sum += (1.0 - k / denom_w) * (math.sumprod(centered[k:], centered[:-k]) * inv_t_g0)
    eta = 1.0 + 2.0 * eta_sum
    if not math.isfinite(eta) or eta <= 1e-12:
        return None
    else:
        sr = math.sqrt(252.0) * x_bar / math.sqrt(gamma_0 * eta)
        return sr if math.isfinite(sr) else None


def compute_hac_sharpe_segmented(return_segments: Sequence[Sequence[float]]) -> float | None:
    """Gap-safe Lo(2002) Bartlett HAC annualized Sharpe over contiguous segments (G4).

    Sums within-segment lag-`k` autocovariance cross-products ONLY, never pairing
    `seg_before[-1]` with `seg_after[0]` across an excised crisis gap. Guaranteed PSD via
    the sum of Bartlett-weighted segment quadratic forms and bit-identical to
    `_fast_hac_sharpe_ann` when `len(return_segments) == 1`.
    """
    non_empty = [seg for seg in return_segments if len(seg) > 0]
    t_len = sum(len(seg) for seg in non_empty)
    if t_len < MIN_HAC_SESSIONS:
        return None
    else:
        pass
    x_bar = math.fsum(math.fsum(seg) for seg in non_empty) / t_len
    if not math.isfinite(x_bar):
        return None
    else:
        pass
    c_segs = [[x - x_bar for x in seg] for seg in non_empty]
    gamma_0 = math.fsum(math.sumprod(c, c) for c in c_segs) / t_len
    if not math.isfinite(gamma_0) or gamma_0 <= 1e-18:
        return None
    else:
        pass
    lag_l = int(math.floor(4.0 * ((t_len / 100.0) ** (2.0 / 9.0))))
    max_seg_len = max(len(c) for c in c_segs)
    max_k = min(lag_l, max_seg_len - 1)
    inv_t_g0 = 1.0 / (t_len * gamma_0)
    denom_w = lag_l + 1.0
    eta_sum = 0.0
    for k in range(1, max_k + 1):
        cov_k = 0.0
        for c in c_segs:
            if len(c) > k:
                cov_k += math.sumprod(c[k:], c[:-k])
            else:
                pass
        eta_sum += (1.0 - k / denom_w) * (cov_k * inv_t_g0)
    eta = 1.0 + 2.0 * eta_sum
    if not math.isfinite(eta) or eta <= 1e-12:
        return None
    else:
        sr = math.sqrt(252.0) * x_bar / math.sqrt(gamma_0 * eta)
        return sr if math.isfinite(sr) else None


def _split_contiguous_runs(global_indices: Sequence[int]) -> list[tuple[int, int]]:
    """Split sorted global indices into contiguous position slices `[(pos_s, pos_e_excl), ...]`."""
    n = len(global_indices)
    if n == 0:
        return []
    else:
        pass
    runs: list[tuple[int, int]] = []
    run_s = 0
    for pos in range(1, n):
        if global_indices[pos] != global_indices[pos - 1] + 1:
            runs.append((run_s, pos))
            run_s = pos
        else:
            pass
    runs.append((run_s, n))
    return runs


def _segmented_ulcer_cagr(
    return_segments: Sequence[Sequence[float]],
) -> tuple[float | None, float | None, float | None]:
    """Gap-safe `(cagr_pct, ulcer_pct, martin_ratio)` resetting HWM at each excised gap boundary."""
    non_empty = [seg for seg in return_segments if len(seg) > 0]
    n_total = sum(len(seg) for seg in non_empty)
    if n_total == 0:
        return None, None, None
    else:
        pass
    eq_total = 1.0
    sq_dd_sum = 0.0
    for seg in non_empty:
        seg_eq = 1.0
        seg_peak = 1.0
        for r in seg:
            gross = 1.0 + r
            if not math.isfinite(gross) or gross <= 0.0:
                return None, None, None
            else:
                pass
            eq_total *= gross
            seg_eq *= gross
            if seg_eq > seg_peak:
                seg_peak = seg_eq
            else:
                pass
            dd_pct = (1.0 - seg_eq / seg_peak) * 100.0
            sq_dd_sum += dd_pct * dd_pct
    ulcer_pct = math.sqrt(sq_dd_sum / n_total)
    cagr_pct = (eq_total ** (252.0 / n_total) - 1.0) * 100.0
    mr = cagr_pct / ulcer_pct if ulcer_pct > 1e-12 else None
    return cagr_pct, ulcer_pct, mr


def compute_mertens_hac_se(hac: HacSharpeResult) -> float | None:
    """HAC-inflated Mertens annualized Sharpe SE for OOS check #1 (`None` -> `se_degenerate`)."""
    if (
        hac.sr_daily_raw is None
        or hac.eta is None
        or hac.skewness is None
        or hac.kurtosis is None
        or hac.n_obs < MIN_HAC_SESSIONS
        or hac.eta <= 1e-12
    ):
        return None
    else:
        pass
    sr_d = hac.sr_daily_raw
    radicand = 1.0 + (-hac.skewness * sr_d + ((hac.kurtosis - 1.0) / 4.0) * sr_d * sr_d) / hac.eta
    if not math.isfinite(radicand) or radicand <= 1e-12:
        return None
    else:
        se = math.sqrt(252.0 / hac.n_obs) * math.sqrt(radicand)
        return se if math.isfinite(se) and se > 0.0 else None


def compute_strategy_dsr(
    hac: HacSharpeResult,
    *,
    n_trials_lineage: int,
    empirical_sr_var: float | None = None,
    same_family_strategy_rows: int = 0,
) -> StrategyDsrResult:
    """Strategy-local diagnostic DSR using effective sample size `T_eff = T / eta`.

    Reuses `verify_core.norm_ppf`, `norm_cdf`, and `EULER_MASCHERONI` without altering
    `verify_core.compute_deflated_sharpe_ratio`.
    """
    n_eff = max(1, int(n_trials_lineage))
    if (
        hac.sr_daily_raw is None
        or hac.eta is None
        or hac.skewness is None
        or hac.kurtosis is None
        or hac.eta <= 1e-12
    ):
        return StrategyDsrResult(
            dsr=None,
            sr_d=hac.sr_daily_raw,
            sr_star=None,
            eta=hac.eta,
            t_eff=None,
            skewness=hac.skewness,
            kurtosis=hac.kurtosis,
            n_trials_lineage=n_eff,
            used_empirical_var=False,
            valid=False,
            reason="HAC 矩退化，无法计算策略 DSR",
        )
    else:
        pass

    t_eff = hac.n_obs / hac.eta
    if not math.isfinite(t_eff) or t_eff <= 2.0:
        return StrategyDsrResult(
            dsr=None,
            sr_d=hac.sr_daily_raw,
            sr_star=None,
            eta=hac.eta,
            t_eff=t_eff if math.isfinite(t_eff) else None,
            skewness=hac.skewness,
            kurtosis=hac.kurtosis,
            n_trials_lineage=n_eff,
            used_empirical_var=False,
            valid=False,
            reason="有效样本量 T_eff <= 2，无法计算策略 DSR",
        )
    else:
        pass

    sr_d = hac.sr_daily_raw
    denom = 1.0 - hac.skewness * sr_d + ((hac.kurtosis - 1.0) / 4.0) * (sr_d * sr_d)
    if not math.isfinite(denom) or denom <= 1e-9:
        return StrategyDsrResult(
            dsr=None,
            sr_d=sr_d,
            sr_star=None,
            eta=hac.eta,
            t_eff=t_eff,
            skewness=hac.skewness,
            kurtosis=hac.kurtosis,
            n_trials_lineage=n_eff,
            used_empirical_var=False,
            valid=False,
            reason="高阶矩分母非正，策略 DSR 置空",
        )
    else:
        pass

    null_var = 1.0 / (t_eff - 1.0)
    used_emp = False
    if (
        empirical_sr_var is not None
        and math.isfinite(empirical_sr_var)
        and empirical_sr_var > 0.0
        and same_family_strategy_rows >= DSR_MIN_FAMILY_ROWS_FOR_EMP_VAR
    ):
        var_sr = max(null_var, empirical_sr_var)
        used_emp = empirical_sr_var > null_var
    else:
        var_sr = null_var

    if n_eff <= 1:
        sr_star = 0.0
    else:
        p1 = min(1.0 - 1e-12, max(1e-12, 1.0 - 1.0 / n_eff))
        p2 = min(1.0 - 1e-12, max(1e-12, 1.0 - 1.0 / (n_eff * math.e)))
        sr_star = math.sqrt(var_sr) * (
            (1.0 - verify_core.EULER_MASCHERONI) * verify_core.norm_ppf(p1)
            + verify_core.EULER_MASCHERONI * verify_core.norm_ppf(p2)
        )

    z_score = (sr_d - sr_star) * math.sqrt(t_eff - 1.0) / math.sqrt(denom)
    dsr_val = verify_core.norm_cdf(z_score)
    return StrategyDsrResult(
        dsr=round(dsr_val, 6),
        sr_d=sr_d,
        sr_star=sr_star,
        eta=hac.eta,
        t_eff=t_eff,
        skewness=hac.skewness,
        kurtosis=hac.kurtosis,
        n_trials_lineage=n_eff,
        used_empirical_var=used_emp,
        valid=True,
        reason=None,
    )


def compute_politis_romano_ci(
    stage_b_active_returns: Sequence[float],
    *,
    perm_seed: str,
    window_id: str = "dev",
    n_boot: int = BOOTSTRAP_RESAMPLES,
    mean_block_length: int = BOOTSTRAP_MEAN_BLOCK,
) -> PolitisRomanoCiResult | None:
    """Exact O(B * T / L) Politis–Romano stationary bootstrap 95% CI via doubled prefix sums."""
    t_len = len(stage_b_active_returns)
    if t_len < 2 or n_boot < 100 or mean_block_length < 1:
        return None
    else:
        pass

    pref = [0.0] * (2 * t_len + 1)
    acc = 0.0
    for idx in range(t_len):
        val = float(stage_b_active_returns[idx])
        if not math.isfinite(val):
            return None
        else:
            pass
        acc += val
        pref[idx + 1] = acc
    for idx in range(t_len):
        acc += float(stage_b_active_returns[idx])
        pref[t_len + idx + 1] = acc

    mean_ann_pp = (pref[t_len] / t_len) * 252.0 * 100.0
    p_geo = 1.0 / float(mean_block_length)
    log_1mp = math.log(1.0 - p_geo) if p_geo < 1.0 else -1e30

    seed_int, _ = derive_sub_seed(perm_seed, "politis_romano", window_id)
    rng = random.Random(seed_int)
    randrange = rng.randrange
    rand_u = rng.random
    log_fn = math.log
    scale = (252.0 * 100.0) / t_len

    boot_vals: list[float] = [0.0] * n_boot
    for b_idx in range(n_boot):
        rem = t_len
        tot = 0.0
        while rem > 0:
            start = randrange(t_len)
            blk = 1 if p_geo >= 1.0 else 1 + int(log_fn(1.0 - rand_u()) / log_1mp)
            take = blk if blk < rem else rem
            tot += pref[start + take] - pref[start]
            rem -= take
        boot_vals[b_idx] = tot * scale

    boot_vals.sort()
    lo_idx = int(0.025 * n_boot)
    hi_idx = min(n_boot - 1, max(0, int(0.975 * n_boot) - 1))
    ci_lo = boot_vals[lo_idx]
    ci_hi = boot_vals[hi_idx]
    return PolitisRomanoCiResult(
        mean_ann_pp=mean_ann_pp,
        ci_low_pp=ci_lo,
        ci_high_pp=ci_hi,
        mean_block_length=mean_block_length,
        n_boot=n_boot,
        n_obs=t_len,
        excludes_zero=(ci_lo > 0.0 or ci_hi < 0.0),
    )


# ---------------------------------------------------------------------------
# 3. Equity / Drawdown / Martin Ratio / Schmitt Activity / ZigZag helpers
# ---------------------------------------------------------------------------


def _curve_drawdown_ulcer_cagr(
    daily_returns: Sequence[float],
) -> tuple[float | None, float | None, float, float | None]:
    """Compute `(cagr_pct, ulcer_pct, mdd_frac, martin_ratio)` matching `strategy_engine`."""
    n = len(daily_returns)
    if n == 0:
        return None, None, 0.0, None
    else:
        pass
    eq = 1.0
    peak = 1.0
    sq_dd_sum = 0.0
    mdd_frac = 0.0
    for r in daily_returns:
        gross = 1.0 + r
        if not math.isfinite(gross) or gross <= 0.0:
            return None, None, 1.0, None
        else:
            pass
        eq *= gross
        if eq > peak:
            peak = eq
        else:
            pass
        dd_frac = 1.0 - eq / peak
        if dd_frac > mdd_frac:
            mdd_frac = dd_frac
        else:
            pass
        dd_pct = dd_frac * 100.0
        sq_dd_sum += dd_pct * dd_pct
    ulcer_pct = math.sqrt(sq_dd_sum / n)
    cagr_pct = (eq ** (252.0 / n) - 1.0) * 100.0
    mr = cagr_pct / ulcer_pct if ulcer_pct > 1e-12 else None
    return cagr_pct, ulcer_pct, mdd_frac, mr


def _primary_stat_from_returns(
    objective: sp.ObjectiveEnum,
    r_strat: Sequence[float],
    r_bench: Sequence[float],
    *,
    bench_mr: float | None = None,
    bench_cagr_pct: float | None = None,
    bench_precomputed: bool = False,
) -> float | None:
    """Compute pre-registered primary statistic `S` for `objective` on `(r_strat, r_bench)`."""
    n = len(r_strat)
    if n == 0 or len(r_bench) != n:
        return None
    else:
        pass

    if objective == "risk_adjusted":
        d = [r_strat[i] - r_bench[i] for i in range(n)]
        return _fast_hac_sharpe_ann(d)
    elif objective == "dip_buy":
        return 252.0 * (math.fsum(r_strat[i] - r_bench[i] for i in range(n)) / n)
    else:
        # `drawdown`: MR(strat) - MR(B), strictly matching `strategy_engine._martin_ratio`.
        # Negative-CAGR Martin Ratio is non-monotone in Ulcer -> fail-closed `None`.
        if bench_precomputed:
            b_cagr = bench_cagr_pct
            b_mr = bench_mr
        elif bench_cagr_pct is None or bench_mr is None:
            b_cagr, _, _, b_mr = _curve_drawdown_ulcer_cagr(r_bench)
        else:
            b_cagr = bench_cagr_pct
            b_mr = bench_mr
        if b_cagr is None or b_cagr <= 0.0 or b_mr is None:
            return None
        else:
            pass
        s_mr = eng._martin_ratio(r_strat)
        if s_mr is None:
            return None
        else:
            return s_mr - b_mr


def extract_dip_buy_episodes(exposures: Sequence[float]) -> tuple[float, list[tuple[int, int]]]:
    """Extract `(e_base, [(start, end_exclusive), ...])` where `e_t > e_base + 0.025`."""
    if not exposures:
        return 0.0, []
    else:
        pass
    e_base = min(exposures)
    thr = e_base + DIP_BUY_DEPLOY_EPS
    episodes: list[tuple[int, int]] = []
    in_ep = False
    ep_start = 0
    for idx, e_val in enumerate(exposures):
        deployed = e_val > thr
        if deployed and not in_ep:
            in_ep = True
            ep_start = idx
        elif not deployed and in_ep:
            in_ep = False
            episodes.append((ep_start, idx))
        else:
            pass
    if in_ep:
        episodes.append((ep_start, len(exposures)))
    else:
        pass
    return e_base, episodes


def compute_schmitt_switches(
    exposures: Sequence[float],
    *,
    center: float | None = None,
    delta: float = SCHMITT_DELTA,
) -> tuple[float, int, list[int], list[str | None]]:
    """Compute Schmitt-band `(center, switches, switch_indices, states)` on an exposure path.

    State becomes `'H'` when `e_t >= center + delta`, `'L'` when `e_t <= center - delta`,
    holds prior state inside the hysteresis band, and never counts the initial state assignment
    as a switch.
    """
    n = len(exposures)
    if n == 0:
        return 0.0, 0, [], []
    else:
        pass
    e_bar = (math.fsum(exposures) / n) if center is None else float(center)
    hi = e_bar + delta
    lo = e_bar - delta
    state: str | None = None
    switches = 0
    switch_indices: list[int] = []
    states: list[str | None] = [None] * n

    for idx, e_val in enumerate(exposures):
        if e_val >= hi:
            new_state: str | None = "H"
        elif e_val <= lo:
            new_state = "L"
        else:
            new_state = state

        if new_state is not None:
            if state is not None and new_state != state:
                switches += 1
                switch_indices.append(idx)
            else:
                pass
            state = new_state
        else:
            pass
        states[idx] = state
    return e_bar, switches, switch_indices, states


def compute_weight_vector_activity(
    weight_rows: Sequence[Sequence[float]],
) -> tuple[float, int]:
    """Compute multi-asset `(mean_l1_dispersion, material_rebalances)` (G5).

    - `mean_l1_dispersion = mean_t ||w_t - w_bar||_1`
    - `material_rebalances = count(t >= 1 : ||w_t - w_{t-1}||_1 >= 0.10)`
    Static buy-and-hold portfolios always yield `(0.0, 0)`.
    """
    t_len = len(weight_rows)
    if t_len == 0 or len(weight_rows[0]) == 0:
        return 0.0, 0
    else:
        pass
    n_syms = len(weight_rows[0])
    w_bar = [math.fsum(row[i] for row in weight_rows) / t_len for i in range(n_syms)]
    disp_sum = 0.0
    for row in weight_rows:
        disp_sum += math.fsum(abs(row[i] - w_bar[i]) for i in range(n_syms))
    mean_l1_disp = disp_sum / t_len

    mat_rebal = 0
    thr = MATERIAL_REBALANCE_L1_THRESHOLD - 1e-12
    for t in range(1, t_len):
        prev_row = weight_rows[t - 1]
        cur_row = weight_rows[t]
        step_l1 = math.fsum(abs(cur_row[i] - prev_row[i]) for i in range(n_syms))
        if step_l1 >= thr:
            mat_rebal += 1
        else:
            pass
    return mean_l1_disp, mat_rebal


def evaluate_dev_activity_gate(
    exposures: Sequence[float],
    *,
    objective: sp.ObjectiveEnum,
    weight_rows: Sequence[Sequence[float]] | None = None,
) -> SchmittActivityResult:
    """Apply Dev exposure & activity gates (`N == 1`: `[0.10, 0.95]` + Schmitt; `N >= 2`: G5).

    - Single-asset timing (`N == 1`): keeps `e_bar in [0.10, 0.95]` and `round_trips >= 10`
      strictly intact.
    - Multi-asset portfolios (`N >= 2`, G5): allows `e_bar in [0.10, 1.00]` and accepts either
      scalar Schmitt `round_trips >= 10` OR weight-vector rotation (`mean_l1_dispersion >= 0.15`
      AND `material_rebalances >= 10`). Static buy-and-hold fails both.
    - `dip_buy` always additionally requires `n_dip_episodes >= 10`.
    """
    e_bar, switches, _, _ = compute_schmitt_switches(exposures)
    round_trips = switches // 2
    n_dip: int | None = None
    if objective == "dip_buy":
        _, eps = extract_dip_buy_episodes(exposures)
        n_dip = len(eps)
    else:
        pass

    n_assets = len(weight_rows[0]) if (weight_rows and len(weight_rows[0]) > 0) else 1
    is_multi_asset = n_assets >= 2
    max_exp = DEV_EXPOSURE_MAX_MULTI_ASSET if is_multi_asset else DEV_EXPOSURE_MAX

    mean_l1_disp: float | None = None
    mat_rebal: int | None = None
    if weight_rows is not None and len(weight_rows) > 0:
        mean_l1_disp, mat_rebal = compute_weight_vector_activity(weight_rows)
    else:
        pass

    scalar_active = round_trips >= MIN_DEV_ROUND_TRIPS
    rotation_active = (
        is_multi_asset
        and mean_l1_disp is not None
        and mat_rebal is not None
        and mean_l1_disp >= MIN_MULTI_ASSET_L1_DISPERSION - 1e-12
        and mat_rebal >= MIN_DEV_MATERIAL_REBALANCES
    )
    dip_ok = objective != "dip_buy" or (n_dip is not None and n_dip >= MIN_DIP_BUY_EPISODES)

    if e_bar < DEV_EXPOSURE_MIN - 1e-12 or e_bar > max_exp + 1e-12:
        passed = False
        code: str | None = "exposure_out_of_band"
    elif (not scalar_active and not rotation_active) or not dip_ok:
        passed = False
        code = "insufficient_dev"
    else:
        passed = True
        code = None

    act_mode: Literal["scalar_schmitt", "multi_asset_rotation"] = (
        "multi_asset_rotation" if (rotation_active and not scalar_active) else "scalar_schmitt"
    )
    return SchmittActivityResult(
        e_bar=e_bar,
        low_band=e_bar - SCHMITT_DELTA,
        high_band=e_bar + SCHMITT_DELTA,
        switches=switches,
        round_trips=round_trips,
        n_dip_episodes=n_dip,
        passed=passed,
        block_code=code,
        n_assets=n_assets,
        mean_l1_dispersion=mean_l1_disp,
        material_rebalances=mat_rebal,
        activity_mode=act_mode,
    )


def evaluate_v16_dev_activity_gate(
    exposures: Sequence[float],
    *,
    objective: sp.ObjectiveEnum,
    weight_rows: Sequence[Sequence[float]] | None = None,
) -> tuple[SchmittActivityResult, dict[str, Any]]:
    """Strict `strategy-proto-v1.6` Dev exposure & activity gate (`e_bar >= 0.30`).

    - Single-asset (`N == 1`): `round_trips >= 40` AND `round_trips_per_year >= 2.0`.
    - Multi-asset (`N >= 2`): `material_rebalances >= 100` AND `>= 6.0 / year`.
    - `dip_buy` additionally preserves `n_dip_episodes >= 10`.
    """
    n_sessions = len(exposures)
    years = (float(n_sessions) / 252.0) if n_sessions > 0 else 0.0
    e_bar, switches, _, _ = compute_schmitt_switches(exposures)
    round_trips = switches // 2
    rt_per_year = (float(round_trips) / years) if years > 0.0 else None

    n_dip: int | None = None
    if objective == "dip_buy":
        _, eps = extract_dip_buy_episodes(exposures)
        n_dip = len(eps)
    else:
        pass

    n_assets = len(weight_rows[0]) if (weight_rows and len(weight_rows[0]) > 0) else 1
    is_multi_asset = n_assets >= 2
    max_exp = DEV_EXPOSURE_MAX_MULTI_ASSET if is_multi_asset else DEV_EXPOSURE_MAX

    mean_l1_disp: float | None = None
    mat_rebal: int | None = None
    mat_rebal_per_year: float | None = None
    if weight_rows is not None and len(weight_rows) > 0:
        mean_l1_disp, mat_rebal = compute_weight_vector_activity(weight_rows)
        mat_rebal_per_year = (float(mat_rebal) / years) if years > 0.0 else None
    else:
        pass

    exposure_ok = (
        math.isfinite(e_bar) and e_bar >= V16_DEV_EXPOSURE_MIN - 1e-12 and e_bar <= max_exp + 1e-12
    )
    if is_multi_asset:
        activity_ok = (
            years > 0.0
            and mat_rebal is not None
            and mat_rebal >= V16_MIN_DEV_MATERIAL_REBALANCES
            and mat_rebal_per_year is not None
            and mat_rebal_per_year >= V16_MIN_DEV_MATERIAL_REBALANCES_PER_YEAR - 1e-12
        )
        act_mode: Literal["scalar_schmitt", "multi_asset_rotation"] = "multi_asset_rotation"
    else:
        activity_ok = (
            years > 0.0
            and round_trips >= V16_MIN_DEV_ROUND_TRIPS
            and rt_per_year is not None
            and rt_per_year >= V16_MIN_DEV_ROUND_TRIPS_PER_YEAR - 1e-12
        )
        act_mode = "scalar_schmitt"

    dip_ok = objective != "dip_buy" or (n_dip is not None and n_dip >= MIN_DIP_BUY_EPISODES)

    fail_codes: list[str] = []
    if not exposure_ok:
        fail_codes.append("v16_exposure_out_of_band")
    else:
        pass
    if not activity_ok or not dip_ok:
        fail_codes.append("v16_activity_insufficient")
    else:
        pass

    passed = len(fail_codes) == 0
    block_code: str | None = fail_codes[0] if fail_codes else None
    result = SchmittActivityResult(
        e_bar=e_bar,
        low_band=e_bar - SCHMITT_DELTA,
        high_band=e_bar + SCHMITT_DELTA,
        switches=switches,
        round_trips=round_trips,
        n_dip_episodes=n_dip,
        passed=passed,
        block_code=block_code,
        n_assets=n_assets,
        mean_l1_dispersion=mean_l1_disp,
        material_rebalances=mat_rebal,
        activity_mode=act_mode,
    )
    details: dict[str, Any] = {
        "n_sessions": n_sessions,
        "years": round(years, 6),
        "n_assets": n_assets,
        "is_multi_asset": is_multi_asset,
        "e_bar": e_bar,
        "exposure_min": V16_DEV_EXPOSURE_MIN,
        "exposure_max": max_exp,
        "exposure_pass": exposure_ok,
        "round_trips": round_trips,
        "round_trips_per_year": rt_per_year,
        "min_round_trips": V16_MIN_DEV_ROUND_TRIPS,
        "min_round_trips_per_year": V16_MIN_DEV_ROUND_TRIPS_PER_YEAR,
        "material_rebalances": mat_rebal,
        "material_rebalances_per_year": mat_rebal_per_year,
        "min_material_rebalances": V16_MIN_DEV_MATERIAL_REBALANCES,
        "min_material_rebalances_per_year": V16_MIN_DEV_MATERIAL_REBALANCES_PER_YEAR,
        "mean_l1_dispersion": mean_l1_disp,
        "dip_ok": dip_ok,
        "activity_pass": activity_ok and dip_ok,
        "passed": passed,
        "fail_codes": fail_codes,
    }
    return result, details


def _zigzag_bear_troughs(
    equity: Sequence[float], threshold: float = ZIGZAG_BEAR_THRESHOLD
) -> list[int]:
    """Identify trough indices of ZigZag down-legs with peak-to-trough drop `>= threshold`."""
    n = len(equity)
    if n < 2:
        return []
    else:
        pass
    troughs: list[int] = []
    trend = 0  # 0: undecided, +1: upswing, -1: downswing
    hi_val = equity[0]
    lo_idx = 0
    lo_val = equity[0]

    for i in range(1, n):
        v = equity[i]
        if trend == 0:
            if v > hi_val:
                hi_val = v
            else:
                pass
            if v < lo_val:
                lo_val = v
                lo_idx = i
            else:
                pass
            if hi_val > 0.0 and v <= hi_val * (1.0 - threshold):
                trend = -1
                lo_idx = i
                lo_val = v
            elif lo_val > 0.0 and v >= lo_val * (1.0 + threshold):
                trend = 1
                hi_val = v
            else:
                pass
        elif trend == 1:
            if v > hi_val:
                hi_val = v
            elif hi_val > 0.0 and v <= hi_val * (1.0 - threshold):
                trend = -1
                lo_idx = i
                lo_val = v
            else:
                pass
        else:
            if v < lo_val:
                lo_val = v
                lo_idx = i
            elif lo_val > 0.0 and v >= lo_val * (1.0 + threshold):
                troughs.append(lo_idx)
                trend = 1
                hi_val = v
            else:
                pass

    if trend == -1:
        troughs.append(lo_idx)
    else:
        pass
    return troughs
