"""Pure zero-I/O Production Signal Engine (`pillars-production-v2`).

Implements the two low-DOF regime pillars plus Tier A cross-sectional sector leadership:
- **P1 (`compute_p1_tail_overlay`)**: Ultra-low-frequency macro tail-risk overlay built directly
  on `macro_stress.evaluate_macro_stress_series` (`BAA10Y` long-history credit leg; `VIX/VIX3M` and
  `SOFR-IORB` explicitly tagged as `live_only_modifiers`). `RED` activates after `macro_stress`
  reaches `high` (`>=3/4` stressed) for 3 consecutive trading days (exit with 2-day hysteresis to
  `<=1` stressed); `CAUTION` activates on `caution` (`2/4` stressed) or unconfirmed `high`.
- **P2 (`compute_p2_index_cta`)**: Fixed low-DOF index TSMOM regime gauge on `SPX` and `QQQ`
  (21/63/252 trading-day votes -> `0 / 1/3 / 2/3 / 1` discrete rung) with deterministic
  distance-to-flip prices and a read-only `annotations` slot (`affects_sizing = False`).
- **Sector CS Leadership (`rank_tier_a_sectors_f1_f2`)**: Replaces the retired dev-negative P3
  shadow baseline with Tier A cross-sectional `F1_MOM + F2_LOW_RISK` sector ETF ranks.

D2 Option A (`tb.production_signals/2`):
- Until P1/P2 hold `status == 'promoted'` under `strategy-proto-v1.6`, synthesis helpers run with
  `descriptive_only=True`: regime labels, pillar counts, votes, and flip prices are emitted, with
  ZERO unvalidated `%` exposure recommendation strings.

Hard invariants:
- Strictly pure Python (stdlib + `app.domain.{bars,macro_stress}` only, zero I/O, zero Pydantic,
  zero `pandas`/`numpy`, zero `adjclose`, zero RNG, zero private data, `BARE_IF_LIMIT = 0`).
- Strictly causal (`<= as_of`); missing/insufficient history fails closed with `None` / `"unknown"`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from app.domain import macro_stress as ms
from app.domain.bars import Bar

PILLARS_VERSION = "v2"
ALERT_BUDGET_PER_YEAR = 3.0
P1_EVIDENCE_STATUS = "candidate_unpromoted"
P1_EVIDENCE_LABEL_ZH = "候选未晋升 · 仅描述性体制"
P2_EVIDENCE_STATUS = "candidate_unpromoted"
P2_EVIDENCE_LABEL_ZH = "候选未晋升 · 仅描述性体制"
SECTOR_CS_EVIDENCE_STATUS = "tier_a_cs_descriptive"
SECTOR_CS_EVIDENCE_LABEL_ZH = "Tier A 截面 F1+F2 排序"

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
SECTOR_CS_TOP_K = 3
SECTOR_CS_FACTORS: tuple[str, ...] = ("F1_MOM", "F2_LOW_RISK")

P1State = Literal["normal", "caution", "red", "unknown"]
PostureCode = Literal["full", "reduced", "neutral", "defensive", "off", "unknown"]
SectorCsState = Literal["ok", "insufficient_data"]
SectorLeaderStatus = Literal["leader", "middle", "laggard", "insufficient_data"]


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
class SectorCsRankItem:
    symbol: str
    as_of: str | None
    rank: int | None
    status: SectorLeaderStatus
    f1_mom_z: float | None
    f2_low_risk_z: float | None
    combined_z: float | None
    f1_decile: int | None
    f2_decile: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "as_of": self.as_of,
            "rank": self.rank,
            "status": self.status,
            "f1_mom_z": self.f1_mom_z,
            "f2_low_risk_z": self.f2_low_risk_z,
            "combined_z": self.combined_z,
            "f1_decile": self.f1_decile,
            "f2_decile": self.f2_decile,
        }


@dataclass(frozen=True, slots=True)
class SectorCsRanksResult:
    version: str
    status: SectorCsState
    as_of: str | None
    tier: Literal["A"]
    factors: tuple[str, ...]
    top_k: int
    top_symbols: tuple[str, ...]
    items: tuple[SectorCsRankItem, ...]
    summary_zh: str
    evidence_status: str = SECTOR_CS_EVIDENCE_STATUS
    evidence_label_zh: str = SECTOR_CS_EVIDENCE_LABEL_ZH

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "status": self.status,
            "as_of": self.as_of,
            "tier": self.tier,
            "factors": list(self.factors),
            "top_k": self.top_k,
            "top_symbols": list(self.top_symbols),
            "items": [it.to_dict() for it in self.items],
            "summary_zh": self.summary_zh,
            "evidence_status": self.evidence_status,
            "evidence_label_zh": self.evidence_label_zh,
        }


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
# Tier A Cross-Sectional Sector Leadership (`F1_MOM + F2_LOW_RISK`)
# ---------------------------------------------------------------------------


def _finite_or_none(val: float | None) -> float | None:
    if val is None or isinstance(val, bool) or not math.isfinite(val):
        return None
    else:
        return round(float(val), 4)


def rank_tier_a_sectors_f1_f2(
    *,
    f1_scores: Mapping[str, tuple[float | None, int | None]],
    f2_scores: Mapping[str, tuple[float | None, int | None]],
    as_of: str | None,
    universe: Sequence[str] = SPDR_11,
    top_k: int = SECTOR_CS_TOP_K,
) -> SectorCsRanksResult:
    """Rank SPDR sectors using precomputed Tier A `F1_MOM` + `F2_LOW_RISK` z-scores."""
    scored: list[tuple[float, str, float | None, float | None, int | None, int | None]] = []
    missing_items: list[SectorCsRankItem] = []
    for raw_sym in universe:
        sym = raw_sym.upper()
        f1_z_raw, f1_dec = f1_scores.get(sym, (None, None))
        f2_z_raw, f2_dec = f2_scores.get(sym, (None, None))
        f1_z = _finite_or_none(f1_z_raw)
        f2_z = _finite_or_none(f2_z_raw)
        if f1_z is not None and f2_z is not None:
            comb = round((f1_z + f2_z) / 2.0, 4)
            scored.append((comb, sym, f1_z, f2_z, f1_dec, f2_dec))
        else:
            missing_items.append(
                SectorCsRankItem(
                    symbol=sym,
                    as_of=as_of,
                    rank=None,
                    status="insufficient_data",
                    f1_mom_z=f1_z,
                    f2_low_risk_z=f2_z,
                    combined_z=None,
                    f1_decile=f1_dec,
                    f2_decile=f2_dec,
                )
            )

    if not scored:
        return SectorCsRanksResult(
            version=PILLARS_VERSION,
            status="insufficient_data",
            as_of=as_of,
            tier="A",
            factors=SECTOR_CS_FACTORS,
            top_k=top_k,
            top_symbols=(),
            items=tuple(missing_items),
            summary_zh="Tier A cs_scores 尚无 F1_MOM + F2_LOW_RISK 板块快照。",
        )
    else:
        pass

    scored.sort(key=lambda row: (-row[0], row[1]))
    n_scored = len(scored)
    ranked_items: list[SectorCsRankItem] = []
    top_syms: list[str] = []
    laggard_start = max(top_k + 1, n_scored - top_k + 1)
    for idx, (comb, sym, f1_z, f2_z, f1_dec, f2_dec) in enumerate(scored, start=1):
        if idx <= top_k:
            st: SectorLeaderStatus = "leader"
            top_syms.append(sym)
        elif idx >= laggard_start:
            st = "laggard"
        else:
            st = "middle"
        ranked_items.append(
            SectorCsRankItem(
                symbol=sym,
                as_of=as_of,
                rank=idx,
                status=st,
                f1_mom_z=f1_z,
                f2_low_risk_z=f2_z,
                combined_z=comb,
                f1_decile=f1_dec,
                f2_decile=f2_dec,
            )
        )
    ranked_items.extend(missing_items)
    summary_zh = (
        f"Tier A F1_MOM + F2_LOW_RISK 领跑板块：{' / '.join(top_syms)}"
        f"（共 {n_scored}/{len(universe)} 只板块完成截面打分）。"
    )
    return SectorCsRanksResult(
        version=PILLARS_VERSION,
        status="ok",
        as_of=as_of,
        tier="A",
        factors=SECTOR_CS_FACTORS,
        top_k=top_k,
        top_symbols=tuple(top_syms),
        items=tuple(ranked_items),
        summary_zh=summary_zh,
    )


# ---------------------------------------------------------------------------
# Pure Deterministic Synthesis: Posture, Today's Changes, Next Triggers
# ---------------------------------------------------------------------------

_POSTURE_LABELS_ZH: dict[PostureCode, str] = {
    "full": "顺势扩张体制",
    "neutral": "中性修复体制",
    "reduced": "谨慎承压体制",
    "defensive": "防御偏弱体制",
    "off": "尾部避险体制",
    "unknown": "数据不足",
}


def compute_production_posture(
    p1: P1TailOverlayResult,
    p2: P2IndexCtaResult,
    *,
    descriptive_only: bool = True,
) -> ProductionPosture:
    """Map P1 macro tail state and SPX P2 trend votes to a deterministic regime label."""
    spx = next((it for it in p2.items if it.symbol.upper() == "SPX"), None)
    if p1.state == "unknown" or spx is None or spx.status != "ok" or spx.votes_on is None:
        return ProductionPosture(
            code="unknown",
            label_zh=_POSTURE_LABELS_ZH["unknown"],
            summary_zh="P1 宏观或 SPX 趋势数据不足，暂无法判定市场体制。",
            evidence_status=("candidate_unpromoted" if descriptive_only else "promoted"),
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

    if descriptive_only:
        summary_zh = (
            f"P1={p1.state_label} · SPX 趋势 {votes_on}/{spx.votes_total} 票"
            "（候选未晋升，仅作客观市场体制描述，不输出未验证仓位百分比）。"
        )
        ev_status = "candidate_unpromoted"
    else:
        exp_txt = (
            f"{spx.effective_exposure * 100.0:.0f}%" if spx.effective_exposure is not None else "—"
        )
        summary_zh = (
            f"P1={p1.state_label} · SPX {votes_on}/{spx.votes_total} 票，"
            f"已晋升模型净多敞口 {exp_txt}（不直接映射个人持仓）。"
        )
        ev_status = "promoted"
    return ProductionPosture(
        code=code,
        label_zh=_POSTURE_LABELS_ZH[code],
        summary_zh=summary_zh,
        evidence_status=ev_status,
        affects_personal_holdings=False,
    )


def compute_production_changes(
    as_of: str | None,
    p1: P1TailOverlayResult,
    p2: P2IndexCtaResult,
    *,
    descriptive_only: bool = True,
) -> tuple[ProductionChangeItem, ...]:
    """Emit strictly causal session-over-session regime deltas matching `as_of`."""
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
        if descriptive_only:
            detail_zh = f"{tr.available_pillar_count} 支柱中 {tr.stressed_pillar_count} 项承压"
        else:
            hc_txt = f"{tr.haircut:.1f}×" if tr.haircut is not None else "—"
            detail_zh = (
                f"{tr.available_pillar_count} 支柱中 {tr.stressed_pillar_count} 项承压，"
                f"风险系数 {hc_txt}"
            )
        changes.append(
            ProductionChangeItem(
                source="p1_macro",
                kind="state_transition",
                title_zh=f"P1 宏观风险灯切换：{tr.from_state} → {tr.to_state}",
                detail_zh=detail_zh,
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
        if (
            not descriptive_only
            and cta.effective_exposure is not None
            and cta.prev_effective_exposure is not None
        ):
            delta_pp: float | None = round(
                (cta.effective_exposure - cta.prev_effective_exposure) * 100.0, 2
            )
        else:
            delta_pp = None
        if today_flips:
            for fl in today_flips:
                if descriptive_only:
                    detail_zh = f"收盘 {fl.close:,.2f}（候选未晋升，仅记录票档变化）"
                else:
                    exp_txt = (
                        f"{cta.effective_exposure * 100.0:.1f}%"
                        if cta.effective_exposure is not None
                        else "—"
                    )
                    d_txt = f"（{delta_pp:+.1f}pp）" if delta_pp is not None else ""
                    detail_zh = f"收盘 {fl.close:,.2f}，模型净多敞口 {exp_txt}{d_txt}"
                changes.append(
                    ProductionChangeItem(
                        source="p2_cta",
                        kind="vote_flip",
                        title_zh=(
                            f"P2 {cta.symbol} 票档切换："
                            f"{fl.from_votes_on}/{cta.votes_total} → "
                            f"{fl.to_votes_on}/{cta.votes_total}"
                        ),
                        detail_zh=detail_zh,
                        delta_pp=delta_pp,
                        symbol=cta.symbol,
                        is_shadow=False,
                    )
                )
        elif not descriptive_only and delta_pp is not None and abs(delta_pp) >= 1.0:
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
                        f"受波动率缩放或 P1 风险系数影响，模型净多敞口由 {prev_txt} 调至 {cur_txt}"
                    ),
                    delta_pp=delta_pp,
                    symbol=cta.symbol,
                    is_shadow=False,
                )
            )
        else:
            pass

    return tuple(changes)


def compute_production_next_triggers(
    as_of: str | None,
    p1: P1TailOverlayResult,
    p2: P2IndexCtaResult,
    *,
    descriptive_only: bool = True,
) -> tuple[ProductionNextTriggerItem, ...]:
    """Emit nearest causal up/down vote-flip price triggers for each ready P2 index."""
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
            if descriptive_only:
                next_eff: float | None = None
                outcome_txt = f"趋势票档{move_verb} {next_rung_label}"
            elif cta.vol_target_mult is not None and p1.haircut is not None:
                raw_next = (next_votes / float(total)) * cta.vol_target_mult * p1.haircut
                next_eff = round(min(1.0, max(0.0, raw_next)), 4)
                if p1.haircut == 0.0 and next_eff == 0.0:
                    outcome_txt = "模型敞口仍受 P1 红灯封顶 0%"
                else:
                    outcome_txt = f"模型敞口{move_verb} {round(next_eff * 100.0):.0f}%"
            else:
                next_eff = None
                outcome_txt = f"趋势票档{move_verb} {next_rung_label}"

            move_pct = (flip_px / cta.close - 1.0) * 100.0
            if vote.distance_sigma is not None:
                signed_sigma = (
                    -abs(vote.distance_sigma) if direction == "down" else abs(vote.distance_sigma)
                )
                sigma_txt = f" / {signed_sigma:+.1f}σ(21d)"
            else:
                sigma_txt = ""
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
    "PILLARS_VERSION",
    "SECTOR_CS_EVIDENCE_LABEL_ZH",
    "SECTOR_CS_EVIDENCE_STATUS",
    "SECTOR_CS_FACTORS",
    "SECTOR_CS_TOP_K",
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
    "PostureCode",
    "ProductionChangeItem",
    "ProductionNextTriggerItem",
    "ProductionPosture",
    "SectorCsRankItem",
    "SectorCsRanksResult",
    "SectorCsState",
    "SectorLeaderStatus",
    "compute_p1_tail_overlay",
    "compute_p2_index_cta",
    "compute_production_changes",
    "compute_production_next_triggers",
    "compute_production_posture",
    "rank_tier_a_sectors_f1_f2",
]
