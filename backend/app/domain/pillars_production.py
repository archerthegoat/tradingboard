"""Pure zero-I/O Production 3-Pillar Signal Engine (`pillars-production-v1`).

Implements the three orthogonal, low-DOF production decision pillars:
- **P1 (`compute_p1_tail_overlay`)**: Ultra-low-frequency macro tail-risk overlay built directly
  on `macro_stress.evaluate_macro_stress_series` (`BAA10Y` long-history credit leg; `VIX/VIX3M` and
  `SOFR-IORB` explicitly tagged as `live_only_modifiers`). `RED` activates after `macro_stress`
  reaches `high` (`>=3/4` stressed) for 3 consecutive trading days (exit with 2-day hysteresis to
  `<=1` stressed); `CAUTION` activates on `caution` (`2/4` stressed) or unconfirmed `high`.
  Haircut multiplier: `1.0` (normal), `0.5` (caution), `0.0` (confirmed `RED`), `None` (unknown).
- **P2 (`compute_p2_index_cta`)**: Fixed low-DOF index CTA timing model on `SPX` and `QQQ`
  (`TSMOM` 21/63/252 trading-day votes -> `0 / 1/3 / 2/3 / 1` discrete rung * `min(1, 0.15/EWMA)`
  * `P1 haircut`) with exact deterministic distance-to-flip prices and a read-only `annotations`
  slot (`affects_sizing = False`).
- **P3 (`compute_p3_sector_rotation`)**: Fixed weekly Top-3 inverse-vol sector rotation strictly
  over the 11 liquid GICS SPDR ETFs (`XLK..XLC`, never custom themes) with `EXIT_RANK_BUFFER = 5`,
  `SPY > 200DMA` trend filter (rotating equity sleeve into `IEF`/`SHY` by 63D return when false),
  Wilder ATR20 reference stop, delta vs prior week, and per-SPDR live overlay state.

Hard invariants:
- Strictly pure Python (stdlib + `app.domain.{bars,macro_stress}` only, zero I/O, zero Pydantic,
  zero `pandas`/`numpy`, zero `adjclose`, zero RNG, zero private data, `BARE_IF_LIMIT = 0`).
- Strictly causal (`<= as_of`); missing/insufficient history fails closed with `None` / `"unknown"`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from app.domain import macro_stress as ms
from app.domain.bars import Bar

PILLARS_VERSION = "v1"
ALERT_BUDGET_PER_YEAR = 3.0
P1_EVIDENCE_STATUS = "unvalidated_baseline"
P1_EVIDENCE_LABEL_ZH = "未过账本验真基线"
P2_EVIDENCE_STATUS = "unvalidated_baseline"
P2_EVIDENCE_LABEL_ZH = "未过账本验真基线"
P3_EVIDENCE_STATUS = "unvalidated_dev_negative_shadow"
P3_EVIDENCE_LABEL_ZH = "影子 Dev 负超额 · 未验真基线"

P1_ENTER_DAYS = 3
P1_EXIT_DAYS = 2
P1_FWD_HORIZON = 63
P1_PRECISION_DD_THRESHOLD_PCT = 10.0
P1_RECALL_DD_THRESHOLD_PCT = 15.0
P1_LIVE_ONLY_MODIFIERS: tuple[str, ...] = ("VIX/VIX3M", "SOFR-IORB")
P1_LONG_HISTORY_CREDIT_LEG = "BAA10Y"

P2_LOOKBACKS: tuple[int, ...] = (21, 63, 252)
P2_VOL_TARGET = 0.15
P2_EWMA_LAMBDA = 0.94
P2_EWMA_SEED_WINDOW = 20

SPDR_11: tuple[str, ...] = (
    "XLK",
    "XLF",
    "XLV",
    "XLI",
    "XLY",
    "XLP",
    "XLE",
    "XLU",
    "XLB",
    "XLRE",
    "XLC",
)
P3_TOP_K = 3
P3_EXIT_RANK_BUFFER = 5
P3_RS_MID_WINDOW = 126
P3_RS_LONG_WINDOW = 252
P3_RS_SKIP_WINDOW = 21
P3_VOL_WINDOW = 63
P3_TREND_SMA_WINDOW = 200
P3_DEFENSIVE_MOM_WINDOW = 63
P3_ATR_WINDOW = 20
P3_ATR_STOP_MULT = 2.0

P1State = Literal["normal", "caution", "red", "unknown"]
PostureCode = Literal["full", "reduced", "neutral", "defensive", "off", "unknown"]
P3OverlayStatus = Literal["held", "entering", "exiting", "blocked_by_trend", "idle"]
P3State = Literal["ok", "insufficient_data"]


# ---------------------------------------------------------------------------
# Frozen Pure Output Dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class P1Episode:
    start_date: str
    end_date: str
    duration_days: int
    peak_dd_63d_pct: float | None
    lead_days: int | None
    fwd_63d_ret_pct: float | None
    is_hit_10pct: bool | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_date": self.start_date,
            "end_date": self.end_date,
            "duration_days": self.duration_days,
            "peak_dd_63d_pct": self.peak_dd_63d_pct,
            "lead_days": self.lead_days,
            "fwd_63d_ret_pct": self.fwd_63d_ret_pct,
            "is_hit_10pct": self.is_hit_10pct,
        }


@dataclass(frozen=True, slots=True)
class P1Transition:
    date: str
    from_state: P1State
    to_state: P1State
    haircut: float | None
    stressed_pillar_count: int
    available_pillar_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "from_state": self.from_state,
            "to_state": self.to_state,
            "haircut": self.haircut,
            "stressed_pillar_count": self.stressed_pillar_count,
            "available_pillar_count": self.available_pillar_count,
        }


@dataclass(frozen=True, slots=True)
class P1Stats:
    evaluated_days: int
    red_days: int
    major_dd_episodes: int
    recalled_dd_episodes: int
    precision_dd10_63d: float | None
    recall_dd15: float | None
    base_rate_dd10_63d: float | None
    false_alarms_per_year: float | None
    alert_budget_per_year: float
    within_alert_budget: bool | None
    median_lead_days: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "evaluated_days": self.evaluated_days,
            "red_days": self.red_days,
            "major_dd_episodes": self.major_dd_episodes,
            "recalled_dd_episodes": self.recalled_dd_episodes,
            "precision_dd10_63d": self.precision_dd10_63d,
            "recall_dd15": self.recall_dd15,
            "base_rate_dd10_63d": self.base_rate_dd10_63d,
            "false_alarms_per_year": self.false_alarms_per_year,
            "alert_budget_per_year": self.alert_budget_per_year,
            "within_alert_budget": self.within_alert_budget,
            "median_lead_days": self.median_lead_days,
        }


@dataclass(frozen=True, slots=True)
class P1TailOverlayResult:
    version: str
    as_of: str | None
    state: P1State
    state_label: str
    haircut: float | None
    stressed_pillar_count: int
    available_pillar_count: int
    enter_streak: int
    enter_required_days: int
    calm_streak: int
    exit_required_days: int
    hysteresis_active: bool
    credit_source_active: str
    long_history_credit_leg: str
    live_only_modifiers: tuple[str, ...]
    summary_zh: str
    episodes: tuple[P1Episode, ...]
    stats: P1Stats
    transitions: tuple[P1Transition, ...]
    evidence_status: str = P1_EVIDENCE_STATUS
    evidence_label_zh: str = P1_EVIDENCE_LABEL_ZH

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "as_of": self.as_of,
            "state": self.state,
            "state_label": self.state_label,
            "haircut": self.haircut,
            "stressed_pillar_count": self.stressed_pillar_count,
            "available_pillar_count": self.available_pillar_count,
            "enter_streak": self.enter_streak,
            "enter_required_days": self.enter_required_days,
            "calm_streak": self.calm_streak,
            "exit_required_days": self.exit_required_days,
            "hysteresis_active": self.hysteresis_active,
            "credit_source_active": self.credit_source_active,
            "long_history_credit_leg": self.long_history_credit_leg,
            "live_only_modifiers": list(self.live_only_modifiers),
            "summary_zh": self.summary_zh,
            "evidence_status": self.evidence_status,
            "evidence_label_zh": self.evidence_label_zh,
            "episodes": [ep.to_dict() for ep in self.episodes],
            "stats": self.stats.to_dict(),
            "transitions": [tr.to_dict() for tr in self.transitions],
        }


@dataclass(frozen=True, slots=True)
class P2VoteDetail:
    lookback_days: int
    active: bool | None
    flip_price: float | None
    distance_pct: float | None
    action_hint_zh: str
    distance_sigma: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "lookback_days": self.lookback_days,
            "active": self.active,
            "flip_price": self.flip_price,
            "distance_pct": self.distance_pct,
            "distance_sigma": self.distance_sigma,
            "action_hint_zh": self.action_hint_zh,
        }


@dataclass(frozen=True, slots=True)
class P2PricePoint:
    date: str
    close: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "close": self.close,
        }


@dataclass(frozen=True, slots=True)
class P2AnchorSchedulePoint:
    day_offset: int
    lookback_days: int
    trigger_price: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "day_offset": self.day_offset,
            "lookback_days": self.lookback_days,
            "trigger_price": self.trigger_price,
        }


@dataclass(frozen=True, slots=True)
class ProductionPosture:
    code: PostureCode
    label_zh: str
    summary_zh: str
    evidence_status: str
    affects_personal_holdings: Literal[False] = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "label_zh": self.label_zh,
            "summary_zh": self.summary_zh,
            "evidence_status": self.evidence_status,
            "affects_personal_holdings": False,
        }


@dataclass(frozen=True, slots=True)
class ProductionChangeItem:
    source: Literal["p1_macro", "p2_cta", "p3_sector"]
    kind: str
    title_zh: str
    detail_zh: str
    delta_pp: float | None = None
    symbol: str | None = None
    is_shadow: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "kind": self.kind,
            "title_zh": self.title_zh,
            "detail_zh": self.detail_zh,
            "delta_pp": self.delta_pp,
            "symbol": self.symbol,
            "is_shadow": self.is_shadow,
        }


@dataclass(frozen=True, slots=True)
class ProductionNextTriggerItem:
    symbol: str
    direction: Literal["up", "down"]
    lookback_days: int
    trigger_price: float
    distance_pct: float | None
    distance_sigma: float | None
    next_rung_label: str
    next_effective_exposure: float | None
    applies_to_session: str | None
    condition_zh: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "direction": self.direction,
            "lookback_days": self.lookback_days,
            "trigger_price": self.trigger_price,
            "distance_pct": self.distance_pct,
            "distance_sigma": self.distance_sigma,
            "next_rung_label": self.next_rung_label,
            "next_effective_exposure": self.next_effective_exposure,
            "applies_to_session": self.applies_to_session,
            "condition_zh": self.condition_zh,
        }


@dataclass(frozen=True, slots=True)
class P2FlipEvent:
    date: str
    symbol: str
    from_votes_on: int
    to_votes_on: int
    from_rung: float
    to_rung: float
    close: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "symbol": self.symbol,
            "from_votes_on": self.from_votes_on,
            "to_votes_on": self.to_votes_on,
            "from_rung": self.from_rung,
            "to_rung": self.to_rung,
            "close": self.close,
        }


@dataclass(frozen=True, slots=True)
class P2Annotation:
    key: str
    kind: Literal["event_washout", "event_context", "stretch_context"]
    title: str
    detail: str
    as_of: str | None
    active: bool
    affects_sizing: Literal[False] = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "kind": self.kind,
            "title": self.title,
            "detail": self.detail,
            "as_of": self.as_of,
            "active": self.active,
            "affects_sizing": False,
        }


@dataclass(frozen=True, slots=True)
class P2IndexCtaItem:
    symbol: str
    as_of: str | None
    close: float | None
    votes_on: int | None
    votes_total: int
    rung: float | None
    rung_label: str
    ewma_vol_pct: float | None
    vol_target_mult: float | None
    target_exposure: float | None
    p1_haircut: float | None
    effective_exposure: float | None
    votes: tuple[P2VoteDetail, ...]
    next_down_price: float | None
    next_up_price: float | None
    recent_flips: tuple[P2FlipEvent, ...]
    status: Literal["ok", "insufficient_data"]
    price_series: tuple[P2PricePoint, ...] = ()
    anchor_schedule: tuple[P2AnchorSchedulePoint, ...] = ()
    flips_126d_count: int = 0
    prev_votes_on: int | None = None
    prev_effective_exposure: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "as_of": self.as_of,
            "close": self.close,
            "votes_on": self.votes_on,
            "votes_total": self.votes_total,
            "rung": self.rung,
            "rung_label": self.rung_label,
            "ewma_vol_pct": self.ewma_vol_pct,
            "vol_target_mult": self.vol_target_mult,
            "target_exposure": self.target_exposure,
            "p1_haircut": self.p1_haircut,
            "effective_exposure": self.effective_exposure,
            "votes": [v.to_dict() for v in self.votes],
            "next_down_price": self.next_down_price,
            "next_up_price": self.next_up_price,
            "recent_flips": [f.to_dict() for f in self.recent_flips],
            "status": self.status,
            "price_series": [pt.to_dict() for pt in self.price_series],
            "anchor_schedule": [pt.to_dict() for pt in self.anchor_schedule],
            "flips_126d_count": self.flips_126d_count,
            "prev_votes_on": self.prev_votes_on,
            "prev_effective_exposure": self.prev_effective_exposure,
        }


@dataclass(frozen=True, slots=True)
class P2IndexCtaResult:
    version: str
    lookbacks: tuple[int, ...]
    vol_target: float
    items: tuple[P2IndexCtaItem, ...]
    annotations: tuple[P2Annotation, ...]
    evidence_status: str = P2_EVIDENCE_STATUS
    evidence_label_zh: str = P2_EVIDENCE_LABEL_ZH

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "lookbacks": list(self.lookbacks),
            "vol_target": self.vol_target,
            "evidence_status": self.evidence_status,
            "evidence_label_zh": self.evidence_label_zh,
            "items": [it.to_dict() for it in self.items],
            "annotations": [an.to_dict() for an in self.annotations],
        }


@dataclass(frozen=True, slots=True)
class P3SectorItem:
    symbol: str
    as_of: str | None
    close: float | None
    status: P3OverlayStatus
    rank: int | None
    ret_126d_pct: float | None
    ret_252_ex21d_pct: float | None
    composite_rs_pct: float | None
    vol_63d_pct: float | None
    sleeve_weight: float
    allocated_weight: float
    delta_sleeve_weight_1w: float
    delta_allocated_weight_1w: float
    atr20: float | None
    atr20_stop_ref: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "as_of": self.as_of,
            "close": self.close,
            "status": self.status,
            "rank": self.rank,
            "ret_126d_pct": self.ret_126d_pct,
            "ret_252_ex21d_pct": self.ret_252_ex21d_pct,
            "composite_rs_pct": self.composite_rs_pct,
            "vol_63d_pct": self.vol_63d_pct,
            "sleeve_weight": self.sleeve_weight,
            "allocated_weight": self.allocated_weight,
            "delta_sleeve_weight_1w": self.delta_sleeve_weight_1w,
            "delta_allocated_weight_1w": self.delta_allocated_weight_1w,
            "atr20": self.atr20,
            "atr20_stop_ref": self.atr20_stop_ref,
        }


@dataclass(frozen=True, slots=True)
class P3RebalanceEvent:
    date: str
    spy_above_200dma: bool
    selected: tuple[str, ...]
    defensive_asset: str | None
    entered: tuple[str, ...]
    exited: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "spy_above_200dma": self.spy_above_200dma,
            "selected": list(self.selected),
            "defensive_asset": self.defensive_asset,
            "entered": list(self.entered),
            "exited": list(self.exited),
        }


@dataclass(frozen=True, slots=True)
class P3SectorRotationResult:
    version: str
    status: P3State
    as_of: str | None
    universe: tuple[str, ...]
    top_k: int
    exit_rank_buffer: int
    spy_close: float | None
    spy_sma200: float | None
    spy_above_200dma: bool | None
    defensive_asset: str | None
    effective_equity_budget: float | None
    allocated_weights: Mapping[str, float]
    defensive_weight: float | None
    cash_weight: float | None
    top_symbols: tuple[str, ...]
    items: tuple[P3SectorItem, ...]
    recent_rebalances: tuple[P3RebalanceEvent, ...]
    summary_zh: str
    evidence_status: str = P3_EVIDENCE_STATUS
    evidence_label_zh: str = P3_EVIDENCE_LABEL_ZH

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "status": self.status,
            "as_of": self.as_of,
            "universe": list(self.universe),
            "top_k": self.top_k,
            "exit_rank_buffer": self.exit_rank_buffer,
            "spy_close": self.spy_close,
            "spy_sma200": self.spy_sma200,
            "spy_above_200dma": self.spy_above_200dma,
            "defensive_asset": self.defensive_asset,
            "effective_equity_budget": self.effective_equity_budget,
            "allocated_weights": dict(self.allocated_weights),
            "defensive_weight": self.defensive_weight,
            "cash_weight": self.cash_weight,
            "top_symbols": list(self.top_symbols),
            "items": [it.to_dict() for it in self.items],
            "recent_rebalances": [rb.to_dict() for rb in self.recent_rebalances],
            "summary_zh": self.summary_zh,
            "evidence_status": self.evidence_status,
            "evidence_label_zh": self.evidence_label_zh,
        }


# ---------------------------------------------------------------------------
# Internal Helpers
# ---------------------------------------------------------------------------


_P1_STATE_LABELS: dict[P1State, str] = {
    "normal": "常态运行",
    "caution": "预警观察",
    "red": "尾部红灯",
    "unknown": "数据不足",
}


def _step_p1_state(
    prev_state: P1State,
    prev_enter_streak: int,
    prev_calm_streak: int,
    macro_state: ms.MacroStressState,
    macro_raw_state: ms.MacroStressState,
    available_pillars: int,
) -> tuple[P1State, float | None, int, int, bool]:
    """Advance P1 tail-risk state directly from unified `macro_stress` series.

    - `RED (0.0×)`: `macro_raw_state == "high"` (`>=3/4` stressed) confirmed for
      `P1_ENTER_DAYS = 3` consecutive trading days (2-day exit hysteresis to `<=1` stressed).
    - `CAUTION (0.5×)`: `macro_raw_state == "caution"` (`2/4` stressed), unconfirmed `high`,
      or `macro_state` held elevated by 2-day exit hysteresis.
    - `NORMAL (1.0×)`: otherwise.
    """
    if available_pillars < 2 or macro_state == "unknown":
        return "unknown", None, 0, 0, False
    else:
        pass

    if prev_state == "red":
        if macro_raw_state == "high":
            return "red", 0.0, prev_enter_streak + 1, 0, False
        elif macro_raw_state == "caution":
            return "caution", 0.5, 0, 0, False
        else:
            nxt_calm = prev_calm_streak + 1
            if nxt_calm >= P1_EXIT_DAYS:
                return "normal", 1.0, 0, nxt_calm, False
            else:
                return "red", 0.0, 0, nxt_calm, True
    elif macro_raw_state == "high":
        nxt_enter = prev_enter_streak + 1
        if nxt_enter >= P1_ENTER_DAYS:
            return "red", 0.0, nxt_enter, 0, False
        else:
            return "caution", 0.5, nxt_enter, 0, False
    elif macro_raw_state == "caution":
        return "caution", 0.5, 0, 0, False
    elif macro_state in ("high", "caution"):
        nxt_calm = prev_calm_streak + 1
        if nxt_calm >= P1_EXIT_DAYS:
            return "normal", 1.0, 0, nxt_calm, False
        else:
            return "caution", 0.5, 0, nxt_calm, True
    else:
        return "normal", 1.0, 0, prev_calm_streak + 1, False


def _median(values: Sequence[int | float]) -> float | None:
    if not values:
        return None
    else:
        ordered = sorted(float(v) for v in values)
        mid = len(ordered) // 2
        if len(ordered) % 2 == 1:
            return ordered[mid]
        else:
            return 0.5 * (ordered[mid - 1] + ordered[mid])


def _find_major_drawdown_episodes(
    closes: Sequence[float],
    *,
    dd_threshold_pct: float = P1_RECALL_DD_THRESHOLD_PCT,
    recovery_pct: float = 10.0,
) -> list[tuple[int, int]]:
    """Identify distinct non-overlapping peak-to-trough drawdowns exceeding `dd_threshold_pct`."""
    n = len(closes)
    if n < 2:
        return []
    else:
        pass
    episodes: list[tuple[int, int]] = []
    peak_idx = 0
    peak_val = closes[0]
    in_dd = False
    trough_idx = 0
    trough_val = closes[0]

    for idx in range(1, n):
        px = closes[idx]
        if not in_dd:
            if px >= peak_val:
                peak_idx = idx
                peak_val = px
            else:
                dd_pct = (1.0 - px / peak_val) * 100.0 if peak_val > 0.0 else 0.0
                if dd_pct > dd_threshold_pct:
                    in_dd = True
                    trough_idx = idx
                    trough_val = px
                else:
                    pass
        else:
            if px <= trough_val:
                trough_idx = idx
                trough_val = px
            elif px >= peak_val or (
                trough_val > 0.0 and (px / trough_val - 1.0) * 100.0 >= recovery_pct
            ):
                episodes.append((peak_idx, trough_idx))
                in_dd = False
                peak_idx = idx
                peak_val = px
            else:
                pass
    if in_dd:
        episodes.append((peak_idx, trough_idx))
    else:
        pass
    return episodes


def _compute_p1_forward_metrics(
    dates: Sequence[str],
    closes: Sequence[float],
    states: Sequence[P1State],
    episode_spans: Sequence[tuple[int, int]],
) -> tuple[tuple[P1Episode, ...], P1Stats]:
    n = len(dates)
    eval_days = 0
    base_hits = 0
    red_eval_days = 0
    red_hits = 0
    hit_flags: list[bool | None] = [None] * n

    for idx in range(n):
        if idx + P1_FWD_HORIZON >= n:
            continue
        else:
            pass
        base_px = closes[idx]
        if base_px <= 0.0:
            continue
        else:
            pass
        eval_days += 1
        min_fwd = min(closes[idx + 1 : idx + P1_FWD_HORIZON + 1])
        dd_pct = (min_fwd / base_px - 1.0) * 100.0
        is_hit = dd_pct < -P1_PRECISION_DD_THRESHOLD_PCT
        hit_flags[idx] = is_hit
        if is_hit:
            base_hits += 1
        else:
            pass
        if states[idx] == "red":
            red_eval_days += 1
            if is_hit:
                red_hits += 1
            else:
                pass
        else:
            pass

    episodes: list[P1Episode] = []
    lead_days_list: list[int] = []
    false_alarm_count = 0
    for s_idx, e_idx in episode_spans:
        base_px = closes[s_idx]
        if s_idx + P1_FWD_HORIZON < n and base_px > 0.0:
            window = closes[s_idx + 1 : s_idx + P1_FWD_HORIZON + 1]
            min_val = min(window)
            min_offset = window.index(min_val) + 1
            peak_dd_63 = round((min_val / base_px - 1.0) * 100.0, 2)
            fwd_63_ret = round((closes[s_idx + P1_FWD_HORIZON] / base_px - 1.0) * 100.0, 2)
            is_hit_ep = peak_dd_63 < -P1_PRECISION_DD_THRESHOLD_PCT
            if is_hit_ep:
                lead: int | None = min_offset
                lead_days_list.append(min_offset)
            else:
                lead = None
                false_alarm_count += 1
        else:
            peak_dd_63 = None
            fwd_63_ret = None
            is_hit_ep = None
            lead = None
        episodes.append(
            P1Episode(
                start_date=dates[s_idx],
                end_date=dates[e_idx],
                duration_days=e_idx - s_idx + 1,
                peak_dd_63d_pct=peak_dd_63,
                lead_days=lead,
                fwd_63d_ret_pct=fwd_63_ret,
                is_hit_10pct=is_hit_ep,
            )
        )

    major_eps = _find_major_drawdown_episodes(closes, dd_threshold_pct=P1_RECALL_DD_THRESHOLD_PCT)
    recalled = 0
    for p_idx, t_idx in major_eps:
        if any(states[k] == "red" for k in range(p_idx, t_idx + 1)):
            recalled += 1
        else:
            pass

    years = float(eval_days) / 252.0 if eval_days > 0 else 0.0
    false_per_yr = round(false_alarm_count / years, 2) if years > 0.0 else None
    within_budget = (false_per_yr <= ALERT_BUDGET_PER_YEAR) if false_per_yr is not None else None
    precision = round(red_hits / red_eval_days, 4) if red_eval_days > 0 else None
    base_rate = round(base_hits / eval_days, 4) if eval_days > 0 else None
    recall = round(recalled / len(major_eps), 4) if major_eps else None
    med_lead = _median(lead_days_list)

    stats = P1Stats(
        evaluated_days=eval_days,
        red_days=sum(1 for st in states if st == "red"),
        major_dd_episodes=len(major_eps),
        recalled_dd_episodes=recalled,
        precision_dd10_63d=precision,
        recall_dd15=recall,
        base_rate_dd10_63d=base_rate,
        false_alarms_per_year=false_per_yr,
        alert_budget_per_year=ALERT_BUDGET_PER_YEAR,
        within_alert_budget=within_budget,
        median_lead_days=round(med_lead, 1) if med_lead is not None else None,
    )
    return tuple(episodes), stats


# ---------------------------------------------------------------------------
# Pillar 1: Ultra-Low-Frequency Macro Tail-Risk Overlay
# ---------------------------------------------------------------------------


def compute_p1_tail_overlay(
    *,
    spx: Sequence[tuple[str, float]] | None,
    breadth_above_50ma_pct: Sequence[tuple[str, float]] | None = None,
    vix: Sequence[tuple[str, float]] | None = None,
    vix3m: Sequence[tuple[str, float]] | None = None,
    hy_oas: Sequence[tuple[str, float]] | None = None,
    baa10y: Sequence[tuple[str, float]] | None = None,
    sofr_iorb_5d_bp: Sequence[tuple[str, float]] | None = None,
    real10y: Sequence[tuple[str, float]] | None = None,
    us10y: Sequence[tuple[str, float]] | None = None,
    us2y: Sequence[tuple[str, float]] | None = None,
    as_of: str | None = None,
    min_obs: int = ms.MIN_PERCENTILE_OBS,
    max_lag_days: int = ms.MAX_INPUT_LAG_CALENDAR_DAYS,
) -> P1TailOverlayResult:
    """Compute P1 ultra-low-frequency macro tail-risk overlay causally from `macro_stress`."""
    stress_series = ms.evaluate_macro_stress_series(
        spx=spx,
        breadth_above_50ma_pct=breadth_above_50ma_pct,
        vix=vix,
        vix3m=vix3m,
        hy_oas=hy_oas,
        baa10y=baa10y,
        sofr_iorb_5d_bp=sofr_iorb_5d_bp,
        real10y=real10y,
        us10y=us10y,
        us2y=us2y,
        as_of=as_of,
        min_obs=min_obs,
        max_lag_days=max_lag_days,
    )
    if not stress_series:
        empty_stats = P1Stats(
            evaluated_days=0,
            red_days=0,
            major_dd_episodes=0,
            recalled_dd_episodes=0,
            precision_dd10_63d=None,
            recall_dd15=None,
            base_rate_dd10_63d=None,
            false_alarms_per_year=None,
            alert_budget_per_year=ALERT_BUDGET_PER_YEAR,
            within_alert_budget=None,
            median_lead_days=None,
        )
        return P1TailOverlayResult(
            version=PILLARS_VERSION,
            as_of=as_of[:10] if as_of is not None else None,
            state="unknown",
            state_label=_P1_STATE_LABELS["unknown"],
            haircut=None,
            stressed_pillar_count=0,
            available_pillar_count=0,
            enter_streak=0,
            enter_required_days=P1_ENTER_DAYS,
            calm_streak=0,
            exit_required_days=P1_EXIT_DAYS,
            hysteresis_active=False,
            credit_source_active="none",
            long_history_credit_leg=P1_LONG_HISTORY_CREDIT_LEG,
            live_only_modifiers=P1_LIVE_ONLY_MODIFIERS,
            summary_zh="SPX 历史数据不足，P1 尾部风险预警暂置 unknown。",
            episodes=(),
            stats=empty_stats,
            transitions=(),
        )
    else:
        pass

    eff_as_of = as_of[:10] if as_of is not None else stress_series[-1].date
    dates: list[str] = []
    closes: list[float] = []
    states: list[P1State] = []
    transitions: list[P1Transition] = []
    episode_spans: list[tuple[int, int]] = []
    active_ep_start: int | None = None

    state: P1State = "unknown"
    haircut: float | None = None
    enter_streak = 0
    calm_streak = 0
    hysteresis_active = False
    stressed_count = 0
    available_pillars = 0

    for idx, pt in enumerate(stress_series):
        dates.append(pt.date)
        closes.append(pt.spx_close)
        available_pillars = pt.available_pillar_count
        stressed_count = pt.stressed_pillar_count
        nxt_state, nxt_hc, nxt_enter, nxt_calm, nxt_hyst = _step_p1_state(
            state,
            enter_streak,
            calm_streak,
            pt.state,
            pt.raw_state,
            available_pillars,
        )
        if state != "unknown" and nxt_state != "unknown" and nxt_state != state:
            transitions.append(
                P1Transition(
                    date=pt.date,
                    from_state=state,
                    to_state=nxt_state,
                    haircut=nxt_hc,
                    stressed_pillar_count=stressed_count,
                    available_pillar_count=available_pillars,
                )
            )
        else:
            pass

        if nxt_state == "red" and active_ep_start is None:
            active_ep_start = idx
        elif nxt_state != "red" and active_ep_start is not None:
            episode_spans.append((active_ep_start, idx - 1))
            active_ep_start = None
        else:
            pass

        state = nxt_state
        haircut = nxt_hc
        enter_streak = nxt_enter
        calm_streak = nxt_calm
        hysteresis_active = nxt_hyst
        states.append(state)

    if active_ep_start is not None:
        episode_spans.append((active_ep_start, len(dates) - 1))
    else:
        pass

    credit_src_active = "none"
    for pil in stress_series[-1].pillars:
        if pil.key == "credit_funding":
            for met in pil.metrics:
                if met.key == "credit_spread" and met.raw_value is not None and not met.stale:
                    credit_src_active = met.source_key
                    break
                else:
                    pass
            break
        else:
            pass

    episodes, stats = _compute_p1_forward_metrics(dates, closes, states, episode_spans)
    if state == "unknown":
        summary_zh = "可用宏观指标不足 2 项，风险系数暂无法判定。"
    elif state == "red" and hysteresis_active:
        summary_zh = (
            f"宏观高压回落（平稳确认 {calm_streak}/{P1_EXIT_DAYS} 日），"
            "暂维持防守红灯（风险系数 0.0×）。"
        )
    elif state == "red":
        summary_zh = (
            f"{available_pillars} 项宏观指标中 {stressed_count} 项连续 ≥{P1_ENTER_DAYS} 日高压，"
            "触发防守红灯（风险系数 0.0×）。"
        )
    elif state == "caution" and hysteresis_active:
        summary_zh = (
            f"宏观压力已回落（平稳确认 {calm_streak}/{P1_EXIT_DAYS} 日），"
            "暂维持警戒观察（风险系数 0.5×）。"
        )
    elif state == "caution" and enter_streak > 0:
        summary_zh = (
            f"{available_pillars} 项宏观指标中 {stressed_count} 项承压"
            f"（连续观察 {enter_streak}/{P1_ENTER_DAYS} 日），风险系数降至 0.5×。"
        )
    elif state == "caution":
        summary_zh = (
            f"{available_pillars} 项宏观指标中 {stressed_count} 项承压（警戒区间），"
            "风险系数降至 0.5×。"
        )
    else:
        summary_zh = (
            f"{available_pillars} 项宏观指标中 {stressed_count} 项承压，"
            "市场环境常态运行（风险系数 1.0×）。"
        )

    return P1TailOverlayResult(
        version=PILLARS_VERSION,
        as_of=eff_as_of,
        state=state,
        state_label=_P1_STATE_LABELS[state],
        haircut=haircut,
        stressed_pillar_count=stressed_count,
        available_pillar_count=available_pillars,
        enter_streak=enter_streak,
        enter_required_days=P1_ENTER_DAYS,
        calm_streak=calm_streak,
        exit_required_days=P1_EXIT_DAYS,
        hysteresis_active=hysteresis_active,
        credit_source_active=credit_src_active,
        long_history_credit_leg=P1_LONG_HISTORY_CREDIT_LEG,
        live_only_modifiers=P1_LIVE_ONLY_MODIFIERS,
        summary_zh=summary_zh,
        episodes=episodes[-20:],
        stats=stats,
        transitions=tuple(transitions[-30:]),
    )


# ---------------------------------------------------------------------------
# Pillar 2: Fixed Low-DOF Index CTA Timing (SPX & QQQ)
# ---------------------------------------------------------------------------


def _clean_close_series(
    bars_or_series: Sequence[Bar] | Sequence[tuple[str, float]] | None,
    as_of: str | None = None,
) -> list[tuple[str, float]]:
    if not bars_or_series:
        return []
    else:
        pass
    cutoff = as_of[:10] if as_of is not None else None
    dedup: dict[str, float] = {}
    for item in bars_or_series:
        if isinstance(item, Bar):
            day = item.date[:10]
            val = float(item.close)
        else:
            day = str(item[0])[:10]
            val = float(item[1])
        if cutoff is not None and day > cutoff:
            continue
        else:
            pass
        if math.isfinite(val) and val > 0.0:
            dedup[day] = val
        else:
            pass
    return sorted(dedup.items(), key=lambda kv: kv[0])


def _ewma_annualized_vol_decimal(
    closes: Sequence[float],
    *,
    lam: float = P2_EWMA_LAMBDA,
    seed_window: int = P2_EWMA_SEED_WINDOW,
) -> float | None:
    if len(closes) < seed_window + 1:
        return None
    else:
        pass
    rets: list[float] = []
    for idx in range(1, len(closes)):
        prev = closes[idx - 1]
        cur = closes[idx]
        if prev > 0.0 and cur > 0.0:
            rets.append(cur / prev - 1.0)
        else:
            return None
    if len(rets) < seed_window:
        return None
    else:
        pass
    var_t = math.fsum(r * r for r in rets[:seed_window]) / float(seed_window)
    one_minus_lam = 1.0 - lam
    for r in rets[seed_window:]:
        var_t = lam * var_t + one_minus_lam * r * r
    if not math.isfinite(var_t) or var_t <= 0.0:
        return None
    else:
        return math.sqrt(var_t * 252.0)


def _compute_single_p2_cta(
    symbol: str,
    series: list[tuple[str, float]],
    *,
    p1_haircut: float | None,
    prev_p1_haircut: float | None = None,
) -> P2IndexCtaItem:
    max_lb = max(P2_LOOKBACKS)
    if len(series) < max_lb + 1:
        return P2IndexCtaItem(
            symbol=symbol,
            as_of=series[-1][0] if series else None,
            close=round(series[-1][1], 2) if series else None,
            votes_on=None,
            votes_total=len(P2_LOOKBACKS),
            rung=None,
            rung_label="数据不足",
            ewma_vol_pct=None,
            vol_target_mult=None,
            target_exposure=None,
            p1_haircut=p1_haircut,
            effective_exposure=None,
            votes=(),
            next_down_price=None,
            next_up_price=None,
            recent_flips=(),
            status="insufficient_data",
            price_series=(),
            anchor_schedule=(),
            flips_126d_count=0,
            prev_votes_on=None,
            prev_effective_exposure=None,
        )
    else:
        pass

    dates = [d for d, _ in series]
    closes = [c for _, c in series]
    last_idx = len(closes) - 1
    spot = closes[last_idx]

    recent_flips: list[P2FlipEvent] = []
    loop_prev_votes_on: int | None = None
    scan_start = max(max_lb, len(closes) - 126)
    for idx in range(scan_start, len(closes)):
        cur_c = closes[idx]
        cur_on = sum(1 for lb in P2_LOOKBACKS if cur_c > closes[idx - lb])
        if loop_prev_votes_on is not None and cur_on != loop_prev_votes_on:
            recent_flips.append(
                P2FlipEvent(
                    date=dates[idx],
                    symbol=symbol,
                    from_votes_on=loop_prev_votes_on,
                    to_votes_on=cur_on,
                    from_rung=round(loop_prev_votes_on / float(len(P2_LOOKBACKS)), 4),
                    to_rung=round(cur_on / float(len(P2_LOOKBACKS)), 4),
                    close=round(cur_c, 2),
                )
            )
        else:
            pass
        loop_prev_votes_on = cur_on

    flips_126d_count = len(recent_flips)

    ewma_dec = _ewma_annualized_vol_decimal(closes)
    vol_21d = (
        ewma_dec * math.sqrt(21.0 / 252.0) if ewma_dec is not None and ewma_dec > 1e-6 else None
    )

    votes: list[P2VoteDetail] = []
    on_flip_prices: list[float] = []
    off_flip_prices: list[float] = []
    votes_on = 0
    for lb in P2_LOOKBACKS:
        flip_px = closes[last_idx - lb]
        active = spot > flip_px
        dist_pct = (spot / flip_px - 1.0) * 100.0 if flip_px > 0.0 else None
        if vol_21d is not None and vol_21d > 0.0 and flip_px > 0.0:
            dist_sigma: float | None = round(((spot / flip_px) - 1.0) / vol_21d, 2)
        else:
            dist_sigma = None
        if active:
            votes_on += 1
            on_flip_prices.append(flip_px)
            hint = f"跌破 {flip_px:,.2f} 降一档"
        else:
            off_flip_prices.append(flip_px)
            hint = f"站上 {flip_px:,.2f} 升一档"
        votes.append(
            P2VoteDetail(
                lookback_days=lb,
                active=active,
                flip_price=round(flip_px, 2),
                distance_pct=round(dist_pct, 2) if dist_pct is not None else None,
                action_hint_zh=hint,
                distance_sigma=dist_sigma,
            )
        )

    rung = round(votes_on / float(len(P2_LOOKBACKS)), 4)
    rung_label = f"{votes_on}/{len(P2_LOOKBACKS)} 票"
    if ewma_dec is not None and ewma_dec > 1e-6:
        vol_mult: float | None = round(min(1.0, P2_VOL_TARGET / ewma_dec), 4)
        ewma_pct: float | None = round(ewma_dec * 100.0, 2)
        target_exp: float | None = round(min(1.0, max(0.0, rung * vol_mult)), 4)
    else:
        vol_mult = None
        ewma_pct = None
        target_exp = None

    eff_exp = (
        round(min(1.0, max(0.0, target_exp * p1_haircut)), 4)
        if target_exp is not None and p1_haircut is not None
        else None
    )
    next_down = round(max(on_flip_prices), 2) if on_flip_prices else None
    next_up = round(min(off_flip_prices), 2) if off_flip_prices else None

    price_start = max(0, len(closes) - 252)
    price_series = tuple(
        P2PricePoint(date=dates[i], close=round(closes[i], 2))
        for i in range(price_start, len(closes))
    )

    schedule_points: list[P2AnchorSchedulePoint] = []
    for lb in P2_LOOKBACKS:
        for k in range(1, 6):
            src_idx = last_idx + k - lb
            if 0 <= src_idx <= last_idx:
                schedule_points.append(
                    P2AnchorSchedulePoint(
                        day_offset=k,
                        lookback_days=lb,
                        trigger_price=round(closes[src_idx], 2),
                    )
                )
            else:
                pass

    prev_idx = last_idx - 1
    eff_prev_hc = p1_haircut if prev_p1_haircut is None else prev_p1_haircut
    if prev_idx >= max_lb:
        prev_spot = closes[prev_idx]
        prev_votes_on: int | None = sum(
            1 for lb in P2_LOOKBACKS if prev_spot > closes[prev_idx - lb]
        )
        prev_rung = round(prev_votes_on / float(len(P2_LOOKBACKS)), 4)
        prev_ewma_dec = _ewma_annualized_vol_decimal(closes[:last_idx])
        if prev_ewma_dec is not None and prev_ewma_dec > 1e-6 and eff_prev_hc is not None:
            prev_vol_mult = round(min(1.0, P2_VOL_TARGET / prev_ewma_dec), 4)
            prev_target_exp = round(min(1.0, max(0.0, prev_rung * prev_vol_mult)), 4)
            prev_eff_exp: float | None = round(min(1.0, max(0.0, prev_target_exp * eff_prev_hc)), 4)
        else:
            prev_eff_exp = None
    else:
        prev_votes_on = None
        prev_eff_exp = None

    return P2IndexCtaItem(
        symbol=symbol,
        as_of=dates[last_idx],
        close=round(spot, 2),
        votes_on=votes_on,
        votes_total=len(P2_LOOKBACKS),
        rung=rung,
        rung_label=rung_label,
        ewma_vol_pct=ewma_pct,
        vol_target_mult=vol_mult,
        target_exposure=target_exp,
        p1_haircut=p1_haircut,
        effective_exposure=eff_exp,
        votes=tuple(votes),
        next_down_price=next_down,
        next_up_price=next_up,
        recent_flips=tuple(recent_flips[-12:]),
        status="ok",
        price_series=price_series,
        anchor_schedule=tuple(schedule_points),
        flips_126d_count=flips_126d_count,
        prev_votes_on=prev_votes_on,
        prev_effective_exposure=prev_eff_exp,
    )


def compute_p2_index_cta(
    *,
    spx_bars: Sequence[Bar] | Sequence[tuple[str, float]] | None,
    qqq_bars: Sequence[Bar] | Sequence[tuple[str, float]] | None = None,
    p1_haircut: float | None = None,
    prev_p1_haircut: float | None = None,
    annotations: Sequence[P2Annotation] = (),
    as_of: str | None = None,
) -> P2IndexCtaResult:
    """Compute fixed low-DOF TSMOM(21/63/252) + EWMA vol-target index CTA for SPX & QQQ."""
    spx_clean = _clean_close_series(spx_bars, as_of=as_of)
    qqq_clean = _clean_close_series(qqq_bars, as_of=as_of)
    items = (
        _compute_single_p2_cta(
            "SPX", spx_clean, p1_haircut=p1_haircut, prev_p1_haircut=prev_p1_haircut
        ),
        _compute_single_p2_cta(
            "QQQ", qqq_clean, p1_haircut=p1_haircut, prev_p1_haircut=prev_p1_haircut
        ),
    )
    return P2IndexCtaResult(
        version=PILLARS_VERSION,
        lookbacks=P2_LOOKBACKS,
        vol_target=P2_VOL_TARGET,
        items=items,
        annotations=tuple(annotations),
    )


# ---------------------------------------------------------------------------
# Pillar 3: Weekly SPDR 11 Sector Rotation (Top-3 Inverse-Vol, Buffer=5)
# ---------------------------------------------------------------------------


def _clean_ohlc_bars(bars: Sequence[Bar] | None, as_of: str | None = None) -> list[Bar]:
    if not bars:
        return []
    else:
        pass
    cutoff = as_of[:10] if as_of is not None else None
    dedup: dict[str, Bar] = {}
    for b in bars:
        day = b.date[:10]
        if cutoff is not None and day > cutoff:
            continue
        else:
            pass
        if (
            math.isfinite(b.close)
            and b.close > 0.0
            and math.isfinite(b.high)
            and math.isfinite(b.low)
        ):
            dedup[day] = b
        else:
            pass
    return [dedup[d] for d in sorted(dedup)]


def _wilder_atr(bars: Sequence[Bar], period: int = P3_ATR_WINDOW) -> float | None:
    if len(bars) < period + 1:
        return None
    else:
        pass
    trs: list[float] = []
    for idx in range(1, len(bars)):
        hi = bars[idx].high
        lo = bars[idx].low
        prev_c = bars[idx - 1].close
        tr = max(hi - lo, abs(hi - prev_c), abs(lo - prev_c))
        if not math.isfinite(tr):
            return None
        else:
            trs.append(max(0.0, tr))
    atr = math.fsum(trs[:period]) / float(period)
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / float(period)
    return atr if math.isfinite(atr) and atr >= 0.0 else None


def _realized_vol_ann(
    closes: Sequence[float], end_idx: int, window: int = P3_VOL_WINDOW
) -> float | None:
    if end_idx < window:
        return None
    else:
        pass
    rets: list[float] = []
    for i in range(end_idx - window + 1, end_idx + 1):
        prev = closes[i - 1]
        cur = closes[i]
        if prev <= 0.0 or cur <= 0.0:
            return None
        else:
            rets.append(cur / prev - 1.0)
    mean = math.fsum(rets) / float(window)
    var = math.fsum((r - mean) * (r - mean) for r in rets) / float(max(1, window - 1))
    if not math.isfinite(var) or var <= 0.0:
        return None
    else:
        return math.sqrt(var * 252.0)


def _select_top_with_buffer(
    ranked_symbols: Sequence[str],
    prev_held: Sequence[str],
    *,
    top_k: int = P3_TOP_K,
    exit_buffer: int = P3_EXIT_RANK_BUFFER,
) -> list[str]:
    rank_of = {sym: idx + 1 for idx, sym in enumerate(ranked_symbols)}
    kept = [sym for sym in prev_held if sym in rank_of and rank_of[sym] <= exit_buffer]
    kept.sort(key=lambda s: rank_of[s])
    selected = kept[:top_k]
    for sym in ranked_symbols:
        if len(selected) >= top_k:
            break
        elif sym not in selected:
            selected.append(sym)
        else:
            pass
    return selected


def _week_end_indices(dates: Sequence[str]) -> list[int]:
    if not dates:
        return []
    else:
        pass
    out: list[int] = []
    prev_wk: tuple[int, int] | None = None
    for idx, d_str in enumerate(dates):
        iso = date.fromisoformat(d_str[:10]).isocalendar()
        wk = (iso.year, iso.week)
        if prev_wk is not None and wk != prev_wk:
            out.append(idx - 1)
        else:
            pass
        prev_wk = wk
    out.append(len(dates) - 1)
    return out


def _choose_defensive_asset(
    ief_map: Mapping[str, float],
    shy_map: Mapping[str, float],
    ief_dates: Sequence[str],
    shy_dates: Sequence[str],
    day: str,
) -> str:
    def _ret_63d(d_list: Sequence[str], p_map: Mapping[str, float]) -> float | None:
        eligible = [d for d in d_list if d <= day]
        if len(eligible) <= P3_DEFENSIVE_MOM_WINDOW:
            return None
        else:
            pass
        c_now = p_map[eligible[-1]]
        c_prev = p_map[eligible[-1 - P3_DEFENSIVE_MOM_WINDOW]]
        if c_prev <= 0.0:
            return None
        else:
            return c_now / c_prev - 1.0

    r_ief = _ret_63d(ief_dates, ief_map) if ief_dates else None
    r_shy = _ret_63d(shy_dates, shy_map) if shy_dates else None
    if r_ief is not None and r_shy is not None:
        return "IEF" if r_ief >= r_shy else "SHY"
    elif r_ief is not None:
        return "IEF"
    elif r_shy is not None:
        return "SHY"
    else:
        return "CASH"


def _score_spdr_at_date(
    day: str,
    sym_dates: Mapping[str, list[str]],
    sym_closes: Mapping[str, list[float]],
    sym_date_pos: Mapping[str, Mapping[str, int]],
) -> tuple[
    list[tuple[str, float, float, float, float | None]],
    dict[str, tuple[float, float, float, float | None]],
]:
    """Return `(ranked_rows_desc, metrics_by_symbol)` strictly using bars `<= day`."""
    ranked: list[tuple[str, float, float, float, float | None]] = []
    metrics: dict[str, tuple[float, float, float, float | None]] = {}
    for sym in SPDR_11:
        dates = sym_dates.get(sym)
        closes = sym_closes.get(sym)
        if not dates or not closes:
            continue
        else:
            pass
        pos_map = sym_date_pos[sym]
        idx = pos_map.get(day)
        if idx is None:
            # Find last observation strictly <= day (only if not stale).
            eligible_idx = -1
            for k in range(len(dates) - 1, -1, -1):
                if dates[k] <= day:
                    eligible_idx = k
                    break
                else:
                    pass
            idx = eligible_idx
        else:
            pass
        if idx < P3_RS_LONG_WINDOW:
            continue
        else:
            pass
        c_now = closes[idx]
        c_126 = closes[idx - P3_RS_MID_WINDOW]
        c_21 = closes[idx - P3_RS_SKIP_WINDOW]
        c_252 = closes[idx - P3_RS_LONG_WINDOW]
        if c_126 <= 0.0 or c_252 <= 0.0 or c_21 <= 0.0:
            continue
        else:
            pass
        r126 = c_now / c_126 - 1.0
        r252_ex21 = c_21 / c_252 - 1.0
        comp_rs = 0.5 * r126 + 0.5 * r252_ex21
        vol63 = _realized_vol_ann(closes, idx, P3_VOL_WINDOW)
        ranked.append((sym, r126, r252_ex21, comp_rs, vol63))
        metrics[sym] = (r126, r252_ex21, comp_rs, vol63)
    ranked.sort(key=lambda row: (-row[3], row[0]))
    return ranked, metrics


def _inv_vol_weights(
    selected: Sequence[str],
    metrics: Mapping[str, tuple[float, float, float, float | None]],
) -> dict[str, float]:
    if not selected:
        return {}
    else:
        pass
    raw: dict[str, float] = {}
    for sym in selected:
        vol = metrics[sym][3] if sym in metrics else None
        if vol is not None and math.isfinite(vol) and vol > 1e-4:
            raw[sym] = 1.0 / vol
        else:
            raw[sym] = 1.0
    total = math.fsum(raw.values())
    if total <= 0.0:
        eq = 1.0 / float(len(selected))
        return {sym: eq for sym in selected}
    else:
        return {sym: val / total for sym, val in raw.items()}


def compute_p3_sector_rotation(
    *,
    spdr_bars: Mapping[str, Sequence[Bar]],
    spy_bars: Sequence[Bar] | None,
    ief_bars: Sequence[Bar] | None = None,
    shy_bars: Sequence[Bar] | None = None,
    effective_equity_budget: float | None = None,
    as_of: str | None = None,
) -> P3SectorRotationResult:
    """Compute fixed weekly Top-3 inverse-vol SPDR 11 sector rotation with SPY>200DMA filter."""
    spy_clean = _clean_ohlc_bars(spy_bars, as_of=as_of)
    eff_as_of = (
        as_of[:10] if as_of is not None else (spy_clean[-1].date[:10] if spy_clean else None)
    )
    clean_spdr: dict[str, list[Bar]] = {
        sym: _clean_ohlc_bars(spdr_bars.get(sym), as_of=eff_as_of) for sym in SPDR_11
    }
    sym_dates = {sym: [b.date[:10] for b in bars] for sym, bars in clean_spdr.items()}
    sym_closes = {sym: [float(b.close) for b in bars] for sym, bars in clean_spdr.items()}
    sym_date_pos = {sym: {d: i for i, d in enumerate(ds)} for sym, ds in sym_dates.items()}

    ief_clean = _clean_ohlc_bars(ief_bars, as_of=eff_as_of)
    shy_clean = _clean_ohlc_bars(shy_bars, as_of=eff_as_of)
    ief_dates = [b.date[:10] for b in ief_clean]
    shy_dates = [b.date[:10] for b in shy_clean]
    ief_map = {b.date[:10]: float(b.close) for b in ief_clean}
    shy_map = {b.date[:10]: float(b.close) for b in shy_clean}

    spy_dates = [b.date[:10] for b in spy_clean]
    spy_closes = [float(b.close) for b in spy_clean]
    wk_indices = _week_end_indices(spy_dates)

    if len(spy_closes) < P3_TREND_SMA_WINDOW or not wk_indices:
        empty_items = tuple(
            P3SectorItem(
                symbol=sym,
                as_of=sym_dates[sym][-1] if sym_dates[sym] else None,
                close=round(sym_closes[sym][-1], 2) if sym_closes[sym] else None,
                status="idle",
                rank=None,
                ret_126d_pct=None,
                ret_252_ex21d_pct=None,
                composite_rs_pct=None,
                vol_63d_pct=None,
                sleeve_weight=0.0,
                allocated_weight=0.0,
                delta_sleeve_weight_1w=0.0,
                delta_allocated_weight_1w=0.0,
                atr20=None,
                atr20_stop_ref=None,
            )
            for sym in SPDR_11
        )
        return P3SectorRotationResult(
            version=PILLARS_VERSION,
            status="insufficient_data",
            as_of=eff_as_of,
            universe=SPDR_11,
            top_k=P3_TOP_K,
            exit_rank_buffer=P3_EXIT_RANK_BUFFER,
            spy_close=round(spy_closes[-1], 2) if spy_closes else None,
            spy_sma200=None,
            spy_above_200dma=None,
            defensive_asset=None,
            effective_equity_budget=effective_equity_budget,
            allocated_weights={},
            defensive_weight=None,
            cash_weight=None,
            top_symbols=(),
            items=empty_items,
            recent_rebalances=(),
            summary_zh="SPY 或 SPDR 板块日线不足（需 ≥253 日），P3 暂置 insufficient_data。",
        )
    else:
        pass

    prev_held: list[str] = []
    prev_sleeve_w: dict[str, float] = {}
    last_sleeve_w: dict[str, float] = {}
    last_selected: list[str] = []
    last_metrics: dict[str, tuple[float, float, float, float | None]] = {}
    last_rank_map: dict[str, int] = {}
    last_spy_above: bool | None = None
    last_defensive: str | None = None
    rebalances: list[P3RebalanceEvent] = []
    last_prior_held: list[str] = []

    scan_wk_indices = wk_indices[-56:] if len(wk_indices) > 56 else wk_indices
    for w_idx in scan_wk_indices:
        if w_idx < P3_TREND_SMA_WINDOW - 1:
            continue
        else:
            pass
        w_day = spy_dates[w_idx]
        sma200 = math.fsum(spy_closes[w_idx - P3_TREND_SMA_WINDOW + 1 : w_idx + 1]) / float(
            P3_TREND_SMA_WINDOW
        )
        spy_above = spy_closes[w_idx] > sma200
        ranked, metrics = _score_spdr_at_date(w_day, sym_dates, sym_closes, sym_date_pos)
        if len(ranked) < P3_TOP_K:
            continue
        else:
            pass
        ranked_syms = [r[0] for r in ranked]
        selected = _select_top_with_buffer(
            ranked_syms, prev_held, top_k=P3_TOP_K, exit_buffer=P3_EXIT_RANK_BUFFER
        )
        if spy_above:
            cur_sleeve_w = _inv_vol_weights(selected, metrics)
            cur_held = list(selected)
            def_asset: str | None = None
        else:
            cur_sleeve_w = {}
            cur_held = []
            def_asset = _choose_defensive_asset(ief_map, shy_map, ief_dates, shy_dates, w_day)

        entered = tuple(s for s in cur_held if s not in prev_held)
        exited = tuple(s for s in prev_held if s not in cur_held)
        if entered or exited or (last_spy_above is not None and spy_above != last_spy_above):
            rebalances.append(
                P3RebalanceEvent(
                    date=w_day,
                    spy_above_200dma=spy_above,
                    selected=tuple(selected),
                    defensive_asset=def_asset,
                    entered=entered,
                    exited=exited,
                )
            )
        else:
            pass

        last_prior_held = list(prev_held)
        prev_sleeve_w = dict(last_sleeve_w)
        last_sleeve_w = dict(cur_sleeve_w)
        prev_held = cur_held
        last_selected = selected
        last_metrics = metrics
        last_rank_map = {s: i + 1 for i, s in enumerate(ranked_syms)}
        last_spy_above = spy_above
        last_defensive = def_asset

    spy_latest_idx = len(spy_closes) - 1
    spy_latest_close = round(spy_closes[spy_latest_idx], 2)
    spy_latest_sma200 = round(
        math.fsum(spy_closes[-P3_TREND_SMA_WINDOW:]) / float(P3_TREND_SMA_WINDOW), 2
    )
    if not last_rank_map:
        empty_items = tuple(
            P3SectorItem(
                symbol=sym,
                as_of=sym_dates[sym][-1] if sym_dates[sym] else None,
                close=round(sym_closes[sym][-1], 2) if sym_closes[sym] else None,
                status="idle",
                rank=None,
                ret_126d_pct=None,
                ret_252_ex21d_pct=None,
                composite_rs_pct=None,
                vol_63d_pct=None,
                sleeve_weight=0.0,
                allocated_weight=0.0,
                delta_sleeve_weight_1w=0.0,
                delta_allocated_weight_1w=0.0,
                atr20=None,
                atr20_stop_ref=None,
            )
            for sym in SPDR_11
        )
        return P3SectorRotationResult(
            version=PILLARS_VERSION,
            status="insufficient_data",
            as_of=eff_as_of,
            universe=SPDR_11,
            top_k=P3_TOP_K,
            exit_rank_buffer=P3_EXIT_RANK_BUFFER,
            spy_close=spy_latest_close,
            spy_sma200=spy_latest_sma200,
            spy_above_200dma=(spy_closes[spy_latest_idx] > spy_latest_sma200),
            defensive_asset=None,
            effective_equity_budget=effective_equity_budget,
            allocated_weights={},
            defensive_weight=None,
            cash_weight=None,
            top_symbols=(),
            items=empty_items,
            recent_rebalances=(),
            summary_zh="满足 ≥253 日历史的 SPDR 板块 ETF 不足 3 只，P3 暂置 insufficient_data。",
        )
    else:
        pass

    budget = effective_equity_budget if effective_equity_budget is not None else 0.0
    has_budget = effective_equity_budget is not None
    allocated_weights: dict[str, float] = {}
    if last_spy_above and has_budget:
        for sym, w_s in sorted(last_sleeve_w.items()):
            allocated_weights[sym] = round(w_s * budget, 6)
        def_weight: float | None = 0.0
        cash_weight: float | None = round(max(0.0, 1.0 - math.fsum(allocated_weights.values())), 6)
    elif has_budget and last_defensive is not None:
        if last_defensive == "CASH":
            def_weight = 0.0
            cash_weight = 1.0
        else:
            def_weight = round(budget, 6)
            cash_weight = round(max(0.0, 1.0 - budget), 6)
    else:
        def_weight = None
        cash_weight = None

    items: list[P3SectorItem] = []
    for sym in SPDR_11:
        bars = clean_spdr[sym]
        last_close = round(float(bars[-1].close), 2) if bars else None
        last_day = bars[-1].date[:10] if bars else None
        atr20 = _wilder_atr(bars, P3_ATR_WINDOW) if bars else None
        stop_ref = (
            round(max(0.0, float(bars[-1].close) - P3_ATR_STOP_MULT * atr20), 2)
            if bars and atr20 is not None
            else None
        )
        m = last_metrics.get(sym)
        sw = round(last_sleeve_w.get(sym, 0.0), 6)
        prev_sw = prev_sleeve_w.get(sym, 0.0)
        aw = round(allocated_weights.get(sym, 0.0), 6)
        prev_aw = prev_sw * budget if (has_budget and last_spy_above) else 0.0

        if not last_spy_above:
            if sym in last_selected:
                ov_status: P3OverlayStatus = "blocked_by_trend"
            elif sym in last_prior_held:
                ov_status = "exiting"
            else:
                ov_status = "idle"
        elif sym in last_selected and sym in last_prior_held:
            ov_status = "held"
        elif sym in last_selected:
            ov_status = "entering"
        elif sym in last_prior_held:
            ov_status = "exiting"
        else:
            ov_status = "idle"

        items.append(
            P3SectorItem(
                symbol=sym,
                as_of=last_day,
                close=last_close,
                status=ov_status,
                rank=last_rank_map.get(sym),
                ret_126d_pct=round(m[0] * 100.0, 2) if m is not None else None,
                ret_252_ex21d_pct=round(m[1] * 100.0, 2) if m is not None else None,
                composite_rs_pct=round(m[2] * 100.0, 2) if m is not None else None,
                vol_63d_pct=round(m[3] * 100.0, 2)
                if (m is not None and m[3] is not None)
                else None,
                sleeve_weight=sw,
                allocated_weight=aw,
                delta_sleeve_weight_1w=round(sw - prev_sw, 6),
                delta_allocated_weight_1w=round(aw - prev_aw, 6) if has_budget else 0.0,
                atr20=round(atr20, 4) if atr20 is not None else None,
                atr20_stop_ref=stop_ref,
            )
        )

    if last_spy_above:
        top_txt = " / ".join(last_selected)
        summary_zh = (
            f"SPY 高于 200 日线，P3 周频动量持有 Top-3：{top_txt}"
            f"（缓冲带 #{P3_EXIT_RANK_BUFFER}）。"
        )
    else:
        def_label = last_defensive or "CASH"
        summary_zh = f"SPY 低于 200 日线，P3 趋势滤波启动，股票袖套切换至防御资产 {def_label}。"

    return P3SectorRotationResult(
        version=PILLARS_VERSION,
        status="ok",
        as_of=eff_as_of,
        universe=SPDR_11,
        top_k=P3_TOP_K,
        exit_rank_buffer=P3_EXIT_RANK_BUFFER,
        spy_close=spy_latest_close,
        spy_sma200=spy_latest_sma200,
        spy_above_200dma=bool(last_spy_above),
        defensive_asset=last_defensive,
        effective_equity_budget=round(budget, 6) if has_budget else None,
        allocated_weights=allocated_weights,
        defensive_weight=def_weight,
        cash_weight=cash_weight,
        top_symbols=tuple(last_selected),
        items=tuple(items),
        recent_rebalances=tuple(rebalances[-12:]),
        summary_zh=summary_zh,
    )


# ---------------------------------------------------------------------------
# Pure Deterministic Synthesis: Posture, Today's Changes, Next Triggers
# ---------------------------------------------------------------------------

_POSTURE_LABELS_ZH: dict[PostureCode, str] = {
    "full": "顺势满档参考",
    "neutral": "中性修复参考",
    "reduced": "谨慎降档参考",
    "defensive": "防御低配参考",
    "off": "防御空仓参考",
    "unknown": "数据不足",
}


def compute_production_posture(
    p1: P1TailOverlayResult,
    p2: P2IndexCtaResult,
) -> ProductionPosture:
    """Map P1 macro tail state and SPX P2 trend votes to a deterministic reference posture."""
    spx = next((it for it in p2.items if it.symbol.upper() == "SPX"), None)
    if p1.state == "unknown" or spx is None or spx.status != "ok" or spx.votes_on is None:
        return ProductionPosture(
            code="unknown",
            label_zh=_POSTURE_LABELS_ZH["unknown"],
            summary_zh="P1 宏观或 SPX 趋势数据不足，暂无法判定参考姿态。",
            evidence_status=p1.evidence_status,
            affects_personal_holdings=False,
        )
    else:
        pass

    votes_on = spx.votes_on
    if p1.state == "red" or votes_on == 0:
        code: PostureCode = "off"
    elif (p1.state == "caution" and votes_on <= 1) or (p1.state == "normal" and votes_on == 1):
        code = "defensive"
    elif p1.state == "caution" and votes_on >= 2:
        code = "reduced"
    elif p1.state == "normal" and votes_on == 2:
        code = "neutral"
    else:
        code = "full"

    exp_txt = (
        f"{spx.effective_exposure * 100.0:.0f}%" if spx.effective_exposure is not None else "—"
    )
    summary_zh = (
        f"P1={p1.state_label} · SPX {votes_on}/{spx.votes_total} 票，"
        f"模型参考净多敞口 {exp_txt}（仅供市场参考，不直接映射个人持仓）。"
    )
    return ProductionPosture(
        code=code,
        label_zh=_POSTURE_LABELS_ZH[code],
        summary_zh=summary_zh,
        evidence_status=p1.evidence_status,
        affects_personal_holdings=False,
    )


def compute_production_changes(
    as_of: str | None,
    p1: P1TailOverlayResult,
    p2: P2IndexCtaResult,
    p3: P3SectorRotationResult,
) -> tuple[ProductionChangeItem, ...]:
    """Emit strictly causal session-over-session deltas matching `as_of`."""
    target_day = as_of[:10] if as_of is not None else None
    if target_day is None:
        return ()
    else:
        pass

    changes: list[ProductionChangeItem] = []

    for tr in p1.transitions:
        if tr.date[:10] != target_day:
            continue
        else:
            pass
        hc_txt = f"{tr.haircut:.1f}×" if tr.haircut is not None else "—"
        changes.append(
            ProductionChangeItem(
                source="p1_macro",
                kind="state_transition",
                title_zh=f"P1 宏观风险灯切换：{tr.from_state} → {tr.to_state}",
                detail_zh=(
                    f"{tr.available_pillar_count} 支柱中 {tr.stressed_pillar_count} 项承压，"
                    f"风险系数 {hc_txt}"
                ),
                delta_pp=None,
                symbol="SPX",
                is_shadow=False,
            )
        )

    for cta in p2.items:
        if cta.status != "ok" or cta.as_of is None or cta.as_of[:10] != target_day:
            continue
        else:
            pass
        today_flips = [fl for fl in cta.recent_flips if fl.date[:10] == target_day]
        if cta.effective_exposure is not None and cta.prev_effective_exposure is not None:
            delta_pp: float | None = round(
                (cta.effective_exposure - cta.prev_effective_exposure) * 100.0, 2
            )
        else:
            delta_pp = None
        if today_flips:
            exp_txt = (
                f"{cta.effective_exposure * 100.0:.1f}%"
                if cta.effective_exposure is not None
                else "—"
            )
            d_txt = f"（{delta_pp:+.1f}pp）" if delta_pp is not None else ""
            for fl in today_flips:
                changes.append(
                    ProductionChangeItem(
                        source="p2_cta",
                        kind="vote_flip",
                        title_zh=(
                            f"P2 {cta.symbol} 票档切换："
                            f"{fl.from_votes_on}/{cta.votes_total} → "
                            f"{fl.to_votes_on}/{cta.votes_total}"
                        ),
                        detail_zh=f"收盘 {fl.close:,.2f}，参考净多敞口 {exp_txt}{d_txt}",
                        delta_pp=delta_pp,
                        symbol=cta.symbol,
                        is_shadow=False,
                    )
                )
        elif delta_pp is not None and abs(delta_pp) >= 1.0:
            prev_txt = (
                f"{cta.prev_effective_exposure * 100.0:.1f}%"
                if cta.prev_effective_exposure is not None
                else "—"
            )
            cur_txt = (
                f"{cta.effective_exposure * 100.0:.1f}%"
                if cta.effective_exposure is not None
                else "—"
            )
            changes.append(
                ProductionChangeItem(
                    source="p2_cta",
                    kind="exposure_delta",
                    title_zh=f"P2 {cta.symbol} 敞口变化：{delta_pp:+.1f}pp",
                    detail_zh=(
                        f"受波动率缩放或 P1 风险系数影响，参考净多敞口由 {prev_txt} 调至 {cur_txt}"
                    ),
                    delta_pp=delta_pp,
                    symbol=cta.symbol,
                    is_shadow=False,
                )
            )
        else:
            pass

    for rb in p3.recent_rebalances:
        if rb.date[:10] != target_day:
            continue
        else:
            pass
        if rb.spy_above_200dma:
            detail_zh = (
                f"影子 Top-3：{'/'.join(rb.selected)}"
                f"{' · 入: ' + ','.join(rb.entered) if rb.entered else ''}"
                f"{' · 出: ' + ','.join(rb.exited) if rb.exited else ''}"
            )
        else:
            detail_zh = f"SPY 低于 200DMA，影子袖套切换至防御资产 {rb.defensive_asset or 'CASH'}"
        changes.append(
            ProductionChangeItem(
                source="p3_sector",
                kind="shadow_rebalance",
                title_zh="P3 影子板块轮动调仓",
                detail_zh=detail_zh,
                delta_pp=None,
                symbol=None,
                is_shadow=True,
            )
        )

    return tuple(changes)


def compute_production_next_triggers(
    as_of: str | None,
    p1: P1TailOverlayResult,
    p2: P2IndexCtaResult,
) -> tuple[ProductionNextTriggerItem, ...]:
    """Emit nearest causal up/down vote-flip triggers for each ready P2 index."""
    total = len(P2_LOOKBACKS)
    session_day = as_of[:10] if as_of is not None else None
    triggers: list[ProductionNextTriggerItem] = []

    for cta in p2.items:
        if cta.status != "ok" or cta.close is None or cta.close <= 0.0 or cta.votes_on is None:
            continue
        else:
            pass
        active_votes = [v for v in cta.votes if v.active is True and v.flip_price is not None]
        inactive_votes = [v for v in cta.votes if v.active is False and v.flip_price is not None]

        candidates: list[tuple[Literal["down", "up"], P2VoteDetail]] = []
        if active_votes:
            nearest_down = max(active_votes, key=lambda v: (v.flip_price or 0.0, -v.lookback_days))
            candidates.append(("down", nearest_down))
        else:
            pass
        if inactive_votes:
            nearest_up = min(inactive_votes, key=lambda v: (v.flip_price or 0.0, v.lookback_days))
            candidates.append(("up", nearest_up))
        else:
            pass

        applies_session = session_day if session_day is not None else cta.as_of
        for direction, vote in candidates:
            flip_px = vote.flip_price
            if flip_px is None or flip_px <= 0.0:
                continue
            else:
                pass
            if direction == "down":
                next_votes = max(0, cta.votes_on - 1)
                verb = "跌破"
                move_verb = "降至"
            else:
                next_votes = min(total, cta.votes_on + 1)
                verb = "站上"
                move_verb = "升至"
            next_rung_label = f"{next_votes}/{total} 票"
            if cta.vol_target_mult is not None and p1.haircut is not None:
                raw_next = (next_votes / float(total)) * cta.vol_target_mult * p1.haircut
                next_eff: float | None = round(min(1.0, max(0.0, raw_next)), 4)
            else:
                next_eff = None

            move_pct = (flip_px / cta.close - 1.0) * 100.0
            if vote.distance_sigma is not None:
                signed_sigma = (
                    -abs(vote.distance_sigma) if direction == "down" else abs(vote.distance_sigma)
                )
                sigma_txt = f" / {signed_sigma:+.1f}σ(21d)"
            else:
                sigma_txt = ""
            if next_eff is not None:
                if p1.haircut == 0.0 and next_eff == 0.0:
                    outcome_txt = "参考敞口仍受 P1 红灯封顶 0%"
                else:
                    outcome_txt = f"参考敞口{move_verb} {round(next_eff * 100.0):.0f}%"
            else:
                outcome_txt = "参考敞口待确认"
            condition_zh = (
                f"若 {cta.symbol} 收盘{verb} {flip_px:,.2f}"
                f"（{move_pct:+.1f}%{sigma_txt}）→ {outcome_txt}"
            )
            triggers.append(
                ProductionNextTriggerItem(
                    symbol=cta.symbol,
                    direction=direction,
                    lookback_days=vote.lookback_days,
                    trigger_price=flip_px,
                    distance_pct=vote.distance_pct,
                    distance_sigma=vote.distance_sigma,
                    next_rung_label=next_rung_label,
                    next_effective_exposure=next_eff,
                    applies_to_session=applies_session,
                    condition_zh=condition_zh,
                )
            )

    return tuple(triggers)


__all__ = [
    "ALERT_BUDGET_PER_YEAR",
    "P1_ENTER_DAYS",
    "P1_EVIDENCE_LABEL_ZH",
    "P1_EVIDENCE_STATUS",
    "P1_EXIT_DAYS",
    "P1_LIVE_ONLY_MODIFIERS",
    "P1_LONG_HISTORY_CREDIT_LEG",
    "P2_EVIDENCE_LABEL_ZH",
    "P2_EVIDENCE_STATUS",
    "P2_LOOKBACKS",
    "P2_VOL_TARGET",
    "P3_EVIDENCE_LABEL_ZH",
    "P3_EVIDENCE_STATUS",
    "P3_EXIT_RANK_BUFFER",
    "P3_TOP_K",
    "PILLARS_VERSION",
    "SPDR_11",
    "P1Episode",
    "P1Stats",
    "P1TailOverlayResult",
    "P1Transition",
    "P2AnchorSchedulePoint",
    "P2Annotation",
    "P2FlipEvent",
    "P2IndexCtaItem",
    "P2IndexCtaResult",
    "P2PricePoint",
    "P2VoteDetail",
    "P3OverlayStatus",
    "P3RebalanceEvent",
    "P3SectorItem",
    "P3SectorRotationResult",
    "PostureCode",
    "ProductionChangeItem",
    "ProductionNextTriggerItem",
    "ProductionPosture",
    "compute_p1_tail_overlay",
    "compute_p2_index_cta",
    "compute_p3_sector_rotation",
    "compute_production_changes",
    "compute_production_next_triggers",
    "compute_production_posture",
]
