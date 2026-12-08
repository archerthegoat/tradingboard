"""Pure-Python quantitative validation engine for Events Protocol v2 (`v2.0`).

Strictly pure Python (standard library only, zero I/O, zero `pandas`/`numpy`, zero imports from
`app.domain.events` to avoid circular dependencies).

Implements:
- Canonical `spec_hash` and Dev-only `data_fingerprint`
- Cluster-based independent episode onset extraction (`idx - last_triggered_idx >= h`)
- Point-in-time regime-cell (`CHANNEL_TREND`, `CHANNEL_CREDIT`) mean baselines with density floors
  (`>= 252` control days and `>= 4` non-overlapping `h`-day windows) and explicit fallback chain
- Deterministic Stars-and-Bars non-overlapping onset placebo test (with exact DP unranking
  fallback for sparse calendars and deterministic adaptive extension `5,000 -> 20,000`)
- Merged 3-fold purged chronological walk-forward / sub-period validation
- Leave-one-episode-out & 40% contribution cap
- Leave-one-crisis-out over fixed calendar windows (`GFC_2008`, `COVID_2020`, `RATE_SHOCK_2022`)
- Two-level Simes (within family) + Benjamini-Hochberg FDR (across families, `q <= 0.10`)
- Sealed Final OOS directional evaluation using strictly Dev-fitted baselines
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

PROTOCOL_V2_VERSION = "v2.1"

# Fixed Sealed Final OOS boundary (NEVER rolling). Moving this requires bumping EVENTS_VERSION.
FINAL_OOS_START = "2022-12-01"
DEFAULT_EMBARGO_DAYS = 21

# Hard Dev & OOS floors (cannot be loosened by callers).
MIN_DEV_EPISODES = 8
MIN_SAME_SIGN_RATE = 0.65
DEFAULT_MIN_EXCESS_SPREAD_PP = 1.5
MAX_SINGLE_EPISODE_SHARE = 0.40
MIN_CRISIS_LOO_EPISODES = 6
MIN_WALK_FORWARD_FOLDS = 3
MIN_FOLD_EPISODES = 2
MIN_EVALUABLE_FOLDS = 2
MIN_PASSING_FOLDS = 2

# Regime-cell incremental baseline density floors.
MIN_CELL_CONTROL_DAYS = 252
MIN_CELL_CONTROL_WINDOWS = 4
MAX_FALLBACK_ONSET_SHARE = 0.25

# Placebo & multiple-testing constants.
FDR_ALPHA = 0.10
DEFAULT_PERM_BASE = 5_000
DEFAULT_PERM_ADAPTIVE = 20_000
ADAPTIVE_P_THRESHOLD = 0.01
_STARS_AND_BARS_MAX_ATTEMPTS = 64

# Parameter plateau constants (±20% perturbation on numeric spec parameters).
PLATEAU_STEP_FRACTION = 0.20
PLATEAU_MIN_RETENTION = 0.50
PLATEAU_MIN_EPISODES_FLOOR = 4

# Sealed Final OOS direction-check constants.
MIN_OOS_EPISODES = 2
MIN_OOS_WIN_RATE = 0.50
MAX_OOS_PEEKS_UNCONTAMINATED = 3

# Fixed historical crisis windows (start_date, end_date inclusive).
CRISIS_WINDOWS: tuple[tuple[str, str, str], ...] = (
    ("DOTCOM_2000", "2000-03-24", "2002-10-09"),
    ("GFC_2008", "2007-10-09", "2009-03-09"),
    ("COVID_2020", "2020-02-19", "2020-04-30"),
    ("RATE_SHOCK_2022", "2022-01-03", "2022-10-12"),
)

BaselineLevel = Literal["joint", "trend_only", "unconditional", "missing"]
IncrementalStatus = Literal["ok", "insufficient"]
FoldStatus = Literal["pass", "fail", "na"]
CrisisStatus = Literal["pass", "fail", "na"]
OosStatus = Literal["pass", "fail", "insufficient_oos"]
PlateauStatus = Literal["pass", "fail", "not_applicable"]
ValidationMode = Literal["descriptive", "explore", "promote_check"]
ValidationVerdict = Literal[
    "descriptive",
    "fail_dev",
    "pass_dev",
    "fail_fdr",
    "fail_oos",
    "insufficient_oos",
    "promotable",
    "error",
]
RegimeCell = tuple[str | None, str | None]


@dataclass(frozen=True)
class RegimeBaselineTable:
    """Fold-local Dev control mean baselines by `(CHANNEL_TREND, CHANNEL_CREDIT)`."""

    joint_means: Mapping[tuple[str, str], float]
    trend_means: Mapping[str, float]
    unconditional_mean: float | None
    joint_counts: Mapping[tuple[str, str], tuple[int, int]]
    trend_counts: Mapping[str, tuple[int, int]]
    unconditional_counts: tuple[int, int]

    def resolve(self, cell: RegimeCell) -> tuple[float | None, BaselineLevel]:
        """Resolve `(baseline_mean, level)` via `joint -> trend_only -> unconditional`."""
        trend, credit = cell
        if trend is not None and credit is not None and (trend, credit) in self.joint_means:
            return self.joint_means[(trend, credit)], "joint"
        elif trend is not None and trend in self.trend_means:
            return self.trend_means[trend], "trend_only"
        elif self.unconditional_mean is not None:
            return self.unconditional_mean, "unconditional"
        else:
            return None, "missing"


@dataclass(frozen=True)
class IncrementalEvaluation:
    """Dev incremental excess summary relative to `(CHANNEL_TREND, CHANNEL_CREDIT)` cells."""

    status: IncrementalStatus
    passed: bool
    n_onsets: int
    joint_onsets: int
    trend_only_onsets: int
    unconditional_onsets: int
    missing_onsets: int
    fallback_onset_share: float
    onset_levels: tuple[BaselineLevel, ...]
    reason: str | None = None


@dataclass(frozen=True)
class PlaceboResult:
    """Deterministic Stars-and-Bars non-overlapping onset placebo test output."""

    stat_obs: float
    p_value: float
    n_perm: int
    perm_seed: str
    ge_count: int
    k_onsets: int
    eligible_days: int
    extended_adaptive: bool
    sampler: Literal["stars_and_bars", "dp_exact"]


@dataclass(frozen=True)
class WalkForwardFoldResult:
    """One chronological purged walk-forward fold (= sub-period)."""

    fold_index: int
    date_start: str | None
    date_end: str | None
    evaluable_days: int
    n_episodes: int
    mean_excess_pp: float | None
    same_sign_rate: float | None
    status: FoldStatus


@dataclass(frozen=True)
class WalkForwardResult:
    """Merged 3-fold purged walk-forward / sub-period robustness check."""

    folds: tuple[WalkForwardFoldResult, ...]
    evaluable_folds: int
    passing_folds: int
    passed: bool
    reason: str | None = None


@dataclass(frozen=True)
class LeaveOneEpisodeOutResult:
    """Leave-one-episode-out & 40% single-episode contribution cap check."""

    total_excess_pp: float | None
    best_episode_excess_pp: float | None
    max_episode_share: float | None
    mean_without_best_pp: float | None
    passed: bool
    reason: str | None = None


@dataclass(frozen=True)
class CrisisLooItem:
    """Leave-one-crisis-out check for one fixed historical crisis window."""

    crisis_key: str
    window_start: str
    window_end: str
    covered: bool
    dropped_episodes: int
    remaining_episodes: int
    mean_excess_pp: float | None
    status: CrisisStatus


@dataclass(frozen=True)
class LeaveOneCrisisOutResult:
    """Aggregated leave-one-crisis-out robustness check across fixed crisis windows."""

    crises: tuple[CrisisLooItem, ...]
    covered_crises: int
    passed: bool
    reason: str | None = None


@dataclass(frozen=True)
class FdrTrialInput:
    """One historical explore trial record supplied to two-level Simes + BH-FDR."""

    spec_hash: str
    hypothesis_family: str
    p_value: float
    is_first_for_hash: bool = True


@dataclass(frozen=True)
class FamilyFdrResult:
    """Simes within-family p-value and BH-FDR across-family status for one family."""

    hypothesis_family: str
    n_specs: int
    simes_p: float
    rank: int
    bh_threshold: float
    q_value: float
    passed: bool


@dataclass(frozen=True)
class SpecFdrResult:
    """Stage-2 Benjamini-Bogomolov within-family test result for one distinct `spec_hash`."""

    spec_hash: str
    hypothesis_family: str
    registered_p: float
    rank_in_family: int
    n_specs_in_family: int
    within_family_alpha: float
    within_family_threshold: float
    within_family_q: float
    family_passed: bool
    passed: bool


@dataclass(frozen=True)
class SimesBHFdrResult:
    """Two-stage hierarchical FDR: Simes + BH across families + Benjamini-Bogomolov within."""

    alpha: float
    m_families: int
    passing_families: int
    families: Mapping[str, FamilyFdrResult]
    specs: Mapping[str, SpecFdrResult]


@dataclass(frozen=True)
class SealedOosResult:
    """Sealed Final OOS directional evaluation using strictly Dev-fitted baselines."""

    oos_start: str
    oos_end: str | None
    evaluable_days: int
    n_episodes: int
    missing_baseline_episodes: int
    mean_excess_pp: float | None
    median_excess_pp: float | None
    win_rate: float | None
    status: OosStatus
    passed: bool
    oos_peek_count: int
    oos_contaminated: bool
    onset_dates: tuple[str, ...]
    onset_excess_pp: tuple[float, ...]
    reason: str | None = None


def _normalize_canonical(obj: Any) -> Any:
    """Recursively normalize floats/mappings/sequences for deterministic canonical JSON."""
    if isinstance(obj, bool) or obj is None or isinstance(obj, (str, int)):
        return obj
    elif isinstance(obj, float):
        if not math.isfinite(obj):
            raise ValueError("canonical_spec_hash 不允许 NaN 或 Inf 数值")
        else:
            pass
        rounded = round(obj, 10)
        return 0.0 if rounded == 0.0 else rounded
    elif isinstance(obj, Mapping):
        return {str(k): _normalize_canonical(obj[k]) for k in sorted(obj.keys(), key=str)}
    elif isinstance(obj, (list, tuple)):
        return [_normalize_canonical(item) for item in obj]
    else:
        raise TypeError(f"canonical_spec_hash 不支持的类型：{type(obj).__name__}")


def canonical_json(payload: Mapping[str, Any]) -> str:
    """Serialize a mapping into canonical sorted-key compact JSON."""
    normalized = _normalize_canonical(payload)
    return json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def canonical_spec_hash(semantic_spec: Mapping[str, Any]) -> str:
    """Compute the 64-hex SHA-256 hash of a normalized semantic event spec."""
    encoded = canonical_json(semantic_spec).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def normalize_state(raw: str | None) -> str | None:
    """Normalize a risk channel state, mapping `None` / `'unknown'` / blank to `None`."""
    if raw is None:
        return None
    else:
        pass
    cleaned = raw.strip().lower()
    if not cleaned or cleaned == "unknown":
        return None
    else:
        return cleaned


def compute_data_fingerprint(
    dates: Sequence[str],
    prices: Sequence[float],
    *,
    oos_start: str = FINAL_OOS_START,
    regime_cells: Sequence[RegimeCell] | None = None,
    extra_series: Mapping[str, Sequence[tuple[str, float]]] | None = None,
) -> str:
    """Compute a deterministic SHA-256 fingerprint strictly over Dev data (`date < oos_start`).

    Never reads any entry with `date >= oos_start`, guaranteeing byte-identical fingerprints
    under arbitrary OOS mutation or truncation at `oos_start`. When `extra_series` is supplied
    (e.g. already-truncated Dev series referenced by the spec), hashes those series too so
    revising Dev condition data produces a distinct fingerprint and permutation seed.
    """
    if len(dates) != len(prices):
        raise ValueError("dates 与 prices 长度必须一致")
    else:
        pass
    if regime_cells is not None and len(regime_cells) != len(dates):
        raise ValueError("regime_cells 与 dates 长度必须一致")
    else:
        pass

    hasher = hashlib.sha256()
    hasher.update(f"oos_start={oos_start}\n".encode())
    for i, (day, price) in enumerate(zip(dates, prices, strict=True)):
        if day >= oos_start:
            continue
        else:
            pass
        if not math.isfinite(price):
            raise ValueError(f"Dev 基准价格存在非有限值：{day}")
        else:
            pass
        if regime_cells is not None:
            t_state, c_state = regime_cells[i]
            t_txt = normalize_state(t_state) or ""
            c_txt = normalize_state(c_state) or ""
            line = f"{day}|{price:.8f}|{t_txt}|{c_txt}\n"
        else:
            line = f"{day}|{price:.8f}||\n"
        hasher.update(line.encode("utf-8"))

    if extra_series:
        for s_key in sorted(extra_series):
            hasher.update(f"series:{s_key}\n".encode())
            for d, val in extra_series[s_key]:
                if d >= oos_start or not math.isfinite(val):
                    continue
                else:
                    hasher.update(f"{d}|{val:.8f}\n".encode())
    else:
        pass
    return hasher.hexdigest()


def derive_perm_seed(spec_hash: str, data_fingerprint: str) -> tuple[int, str]:
    """Derive deterministic 64-bit permutation RNG seed from `spec_hash` and Dev fingerprint."""
    if len(spec_hash) < 16 or len(data_fingerprint) < 16:
        raise ValueError("spec_hash 与 data_fingerprint 必须为至少 16 位十六进制串")
    else:
        pass
    seed_int = int(spec_hash[:16], 16) ^ int(data_fingerprint[:16], 16)
    return seed_int, f"{seed_int:016x}"


def effective_embargo_sessions(
    dev_dates: Sequence[str],
    oos_start: str = FINAL_OOS_START,
    embargo_days: int = DEFAULT_EMBARGO_DAYS,
) -> int:
    """Compute how many trailing Dev sessions must be purged to preserve `embargo_days`
    trading sessions before `oos_start`.

    When Dev reaches right up to `oos_start` (full DB or DB truncated at `oos_start`),
    returns `embargo_days` identically. When a short synthetic Dev dataset ends well before
    `oos_start`, reduces the trailing purge by the intervening weekday count so early periods
    are not spuriously truncated.
    """
    if embargo_days < 0:
        raise ValueError("embargo_days must be >= 0")
    else:
        pass
    if not dev_dates or embargo_days == 0:
        return 0
    else:
        pass

    last_dev = date.fromisoformat(dev_dates[-1][:10])
    oos_day = date.fromisoformat(oos_start[:10])
    if last_dev >= oos_day:
        return embargo_days
    else:
        pass

    # Count weekdays strictly between last_dev and oos_day (early-exit once >= embargo_days).
    gap_weekdays = 0
    cur = last_dev + timedelta(days=1)
    while cur < oos_day and gap_weekdays < embargo_days:
        if cur.weekday() < 5:
            gap_weekdays += 1
        else:
            pass
        cur += timedelta(days=1)
    return max(0, embargo_days - gap_weekdays)


def extract_cluster_onsets(triggered_indices: Sequence[int], min_gap: int) -> list[int]:
    """Extract independent episode cluster onsets: a new cluster starts ONLY when
    `idx - last_triggered_idx >= min_gap`, updating `last_triggered_idx` on every triggered day.

    Strictly causal (left-to-right): indices >= T never affect onsets < T.
    """
    if min_gap < 1:
        raise ValueError("min_gap must be >= 1")
    else:
        pass
    onsets: list[int] = []
    last_triggered: int | None = None
    for idx in sorted(set(triggered_indices)):
        if last_triggered is None or idx - last_triggered >= min_gap:
            onsets.append(idx)
        else:
            pass
        last_triggered = idx
    return onsets


def count_non_overlapping_windows(indices: Sequence[int], horizon: int) -> int:
    """Return the maximum number of non-overlapping `horizon`-session windows starting at `indices`.

    Greedy earliest-start packing is exact for equal-length intervals `[idx, idx + horizon)`.
    """
    if horizon < 1:
        raise ValueError("horizon must be >= 1")
    else:
        pass
    count = 0
    next_allowed = -1
    for idx in sorted(set(indices)):
        if idx >= next_allowed:
            count += 1
            next_allowed = idx + horizon
        else:
            pass
    return count


def compute_forward_metrics(
    prices: Sequence[float],
    horizon: int,
    metric: Literal["return", "drawdown"],
) -> list[float | None]:
    """Compute exact forward `horizon`-day return (%) or max drawdown (%) aligned with `risk.py`.

    Uses an O(N) monotonic deque for drawdown so long series run in < 1 ms while remaining
    bit-for-bit aligned with `(min(prices[i : i + h + 1]) / prices[i] - 1.0) * 100.0`.
    """
    if horizon < 1:
        raise ValueError("horizon must be >= 1")
    else:
        pass
    n = len(prices)
    out: list[float | None] = [None] * n
    if n <= horizon:
        return out
    else:
        pass

    if metric == "return":
        for i in range(n - horizon):
            p0 = prices[i]
            p1 = prices[i + horizon]
            if p0 > 0.0 and math.isfinite(p0) and math.isfinite(p1):
                out[i] = (p1 / p0 - 1.0) * 100.0
            else:
                pass
        return out
    elif metric == "drawdown":
        # Sliding minimum over inclusive window [i, i + horizon] (length = horizon + 1).
        win_len = horizon + 1
        dq: deque[int] = deque()
        for right in range(n):
            val = prices[right]
            while dq and prices[dq[-1]] >= val:
                dq.pop()
            dq.append(right)
            left = right - win_len + 1
            while dq and dq[0] < left:
                dq.popleft()
            if left >= 0:
                p0 = prices[left]
                p_min = prices[dq[0]]
                if p0 > 0.0 and math.isfinite(p0) and math.isfinite(p_min):
                    out[left] = (p_min / p0 - 1.0) * 100.0
                else:
                    pass
            else:
                pass
        return out
    else:
        raise ValueError(f"不支持的前瞻指标：{metric}")


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    else:
        return (ordered[mid - 1] + ordered[mid]) / 2.0


def compute_regime_baselines(
    evaluable_indices: Sequence[int],
    metric_values: Sequence[float | None],
    triggered_mask: Sequence[bool],
    onsets: Sequence[int],
    regime_cells: Sequence[RegimeCell],
    *,
    horizon: int,
    control_mask: Sequence[bool] | None = None,
    min_control_days: int = MIN_CELL_CONTROL_DAYS,
    min_control_windows: int = MIN_CELL_CONTROL_WINDOWS,
) -> RegimeBaselineTable:
    """Fit fold-local in-sample control-group regime-cell mean baselines strictly on one Dev span.

    Baseline definition:
      mu_cell(i) = mean{ metric_h(j) : j in evaluable_indices, cell(j) == cell(i),
                         j not triggered, j satisfies control_mask (if provided),
                         j not in [t_k, t_k + h) for any onset t_k }
    """
    excluded: set[int] = set()
    for onset in onsets:
        for k in range(onset, onset + horizon):
            excluded.add(k)

    joint_buckets: dict[tuple[str, str], list[int]] = {}
    trend_buckets: dict[str, list[int]] = {}
    uncond_indices: list[int] = []

    for j in evaluable_indices:
        if triggered_mask[j] or j in excluded:
            continue
        else:
            pass
        if control_mask is not None and not control_mask[j]:
            continue
        else:
            pass
        val = metric_values[j]
        if val is None or not math.isfinite(val):
            continue
        else:
            pass

        uncond_indices.append(j)
        t_raw, c_raw = regime_cells[j]
        t_norm = normalize_state(t_raw)
        c_norm = normalize_state(c_raw)
        if t_norm is not None:
            trend_buckets.setdefault(t_norm, []).append(j)
            if c_norm is not None:
                joint_buckets.setdefault((t_norm, c_norm), []).append(j)
            else:
                pass
        else:
            pass

    joint_means: dict[tuple[str, str], float] = {}
    joint_counts: dict[tuple[str, str], tuple[int, int]] = {}
    for cell_key, idxs in joint_buckets.items():
        n_days = len(idxs)
        n_wins = count_non_overlapping_windows(idxs, horizon)
        joint_counts[cell_key] = (n_days, n_wins)
        if n_days >= min_control_days and n_wins >= min_control_windows:
            joint_means[cell_key] = sum(float(metric_values[j]) for j in idxs) / n_days  # type: ignore[arg-type]
        else:
            pass

    trend_means: dict[str, float] = {}
    trend_counts: dict[str, tuple[int, int]] = {}
    for trend_key, idxs in trend_buckets.items():
        n_days = len(idxs)
        n_wins = count_non_overlapping_windows(idxs, horizon)
        trend_counts[trend_key] = (n_days, n_wins)
        if n_days >= min_control_days and n_wins >= min_control_windows:
            trend_means[trend_key] = sum(float(metric_values[j]) for j in idxs) / n_days  # type: ignore[arg-type]
        else:
            pass

    uncond_n = len(uncond_indices)
    uncond_wins = count_non_overlapping_windows(uncond_indices, horizon)
    if uncond_n > 0:
        uncond_mean: float | None = sum(float(metric_values[j]) for j in uncond_indices) / uncond_n  # type: ignore[arg-type]
    else:
        uncond_mean = None

    return RegimeBaselineTable(
        joint_means=joint_means,
        trend_means=trend_means,
        unconditional_mean=uncond_mean,
        joint_counts=joint_counts,
        trend_counts=trend_counts,
        unconditional_counts=(uncond_n, uncond_wins),
    )


def evaluate_incremental_coverage(
    onsets: Sequence[int],
    regime_cells: Sequence[RegimeCell],
    baselines: RegimeBaselineTable,
    *,
    max_fallback_share: float = MAX_FALLBACK_ONSET_SHARE,
) -> IncrementalEvaluation:
    """Assess whether Dev onsets have sufficient joint `(trend, credit)` baseline coverage."""
    n = len(onsets)
    if n == 0:
        return IncrementalEvaluation(
            status="insufficient",
            passed=False,
            n_onsets=0,
            joint_onsets=0,
            trend_only_onsets=0,
            unconditional_onsets=0,
            missing_onsets=0,
            fallback_onset_share=1.0,
            onset_levels=(),
            reason="Dev 区间独立事件为 0，无法验证相对趋势/信用状态格子的增量价值",
        )
    else:
        pass

    levels: list[BaselineLevel] = []
    joint_c = 0
    trend_c = 0
    uncond_c = 0
    miss_c = 0
    for onset in onsets:
        t_raw, c_raw = regime_cells[onset]
        _, level = baselines.resolve((normalize_state(t_raw), normalize_state(c_raw)))
        levels.append(level)
        if level == "joint":
            joint_c += 1
        elif level == "trend_only":
            trend_c += 1
        elif level == "unconditional":
            uncond_c += 1
        else:
            miss_c += 1

    fallback_c = n - joint_c
    fallback_share = fallback_c / n
    if miss_c > 0:
        return IncrementalEvaluation(
            status="insufficient",
            passed=False,
            n_onsets=n,
            joint_onsets=joint_c,
            trend_only_onsets=trend_c,
            unconditional_onsets=uncond_c,
            missing_onsets=miss_c,
            fallback_onset_share=round(fallback_share, 4),
            onset_levels=tuple(levels),
            reason=f"有 {miss_c}/{n} 轮 Dev 独立事件缺少可用对照基线",
        )
    elif fallback_share > max_fallback_share + 1e-12:
        return IncrementalEvaluation(
            status="insufficient",
            passed=False,
            n_onsets=n,
            joint_onsets=joint_c,
            trend_only_onsets=trend_c,
            unconditional_onsets=uncond_c,
            missing_onsets=0,
            fallback_onset_share=round(fallback_share, 4),
            onset_levels=tuple(levels),
            reason=(
                f"Dev 独立事件中 {fallback_c}/{n}（{fallback_share * 100:.1f}%）"
                f" 退回至非联合状态格子基线（上限 {max_fallback_share * 100:.0f}%），"
                "相对趋势/信用灯号的增量价值证据不足"
            ),
        )
    else:
        return IncrementalEvaluation(
            status="ok",
            passed=True,
            n_onsets=n,
            joint_onsets=joint_c,
            trend_only_onsets=trend_c,
            unconditional_onsets=uncond_c,
            missing_onsets=0,
            fallback_onset_share=round(fallback_share, 4),
            onset_levels=tuple(levels),
            reason=None,
        )


def _build_dp_unranker(
    eligible_indices: Sequence[int],
    k_onsets: int,
    horizon: int,
) -> tuple[list[int], list[list[int]]]:
    """Build exact DP counts `dp[k][i]` = number of ways to pick `k` indices from
    `eligible_indices[i:]` with consecutive session gap >= `horizon`."""
    n = len(eligible_indices)
    next_idx = [n] * n
    right = 0
    for left in range(n):
        target = eligible_indices[left] + horizon
        while right < n and eligible_indices[right] < target:
            right += 1
        next_idx[left] = right

    dp: list[list[int]] = [[0] * (n + 1) for _ in range(k_onsets + 1)]
    for i in range(n + 1):
        dp[0][i] = 1
    for k in range(1, k_onsets + 1):
        prev_row = dp[k - 1]
        cur_row = dp[k]
        for i in range(n - 1, -1, -1):
            cur_row[i] = cur_row[i + 1] + prev_row[next_idx[i]]
    return next_idx, dp


def _sample_dp_onsets(
    rng: random.Random,
    eligible_indices: Sequence[int],
    next_idx: Sequence[int],
    dp: Sequence[Sequence[int]],
    k_onsets: int,
) -> list[int]:
    """Sample one exact uniform `k_onsets`-tuple from `eligible_indices` using DP unranking."""
    n = len(eligible_indices)
    chosen: list[int] = []
    start = 0
    for rem in range(k_onsets, 0, -1):
        row = dp[rem]
        total = row[start]
        target = rng.randrange(total)
        # Binary search for j in [start, n - 1] where row[j + 1] <= target < row[j].
        lo = start
        hi = n - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if row[mid + 1] > target:
                lo = mid + 1
            else:
                hi = mid
        chosen.append(eligible_indices[lo])
        start = next_idx[lo]
    return chosen


def run_stars_and_bars_placebo(
    eligible_indices: Sequence[int],
    excess_by_index: Mapping[int, float],
    observed_onsets: Sequence[int],
    *,
    horizon: int,
    spec_hash: str,
    data_fingerprint: str,
    n_perm_base: int = DEFAULT_PERM_BASE,
    n_perm_adaptive: int = DEFAULT_PERM_ADAPTIVE,
    adaptive_p_threshold: float = ADAPTIVE_P_THRESHOLD,
) -> PlaceboResult:
    """Run deterministic Stars-and-Bars non-overlapping onset placebo test on Dev excess series.

    Null hypothesis: trigger timing carries zero information beyond the regime-cell baseline.
    Samples `K` non-overlapping onsets (`gap >= horizon`) uniformly from `eligible_indices`:
      - Primary path: Stars-and-Bars (`M = span - (K - 1) * (h - 1)`, sample `K` sorted `s_j`
        from `range(M)`, map to `first_elig + s_j + j * (h - 1)`, reject/redraw on calendar hole).
      - Sparse-calendar fallback: exact DP unranking over the identical uniform distribution if
        rejection sampling hits `_STARS_AND_BARS_MAX_ATTEMPTS` on any draw.
    """
    k = len(observed_onsets)
    if k < 1:
        raise ValueError("observed_onsets 不能为空")
    else:
        pass
    if n_perm_base < 1 or n_perm_adaptive < n_perm_base:
        raise ValueError("n_perm_base 必须 >= 1 且 n_perm_adaptive >= n_perm_base")
    else:
        pass

    ordered_elig = sorted(set(eligible_indices))
    if not ordered_elig:
        raise ValueError("eligible_indices 不能为空")
    else:
        pass
    elig_set = set(ordered_elig)
    for onset in observed_onsets:
        if onset not in elig_set or onset not in excess_by_index:
            raise ValueError(f"observed onset {onset} 不在 Dev 合格集合内")
        else:
            pass

    obs_values = [excess_by_index[t] for t in observed_onsets]
    stat_obs = sum(obs_values) / k
    seed_int, perm_seed = derive_perm_seed(spec_hash, data_fingerprint)
    rng = random.Random(seed_int)

    first_elig = ordered_elig[0]
    last_elig = ordered_elig[-1]
    span = last_elig - first_elig + 1
    m_space = span - (k - 1) * (horizon - 1)
    if m_space < k:
        raise ValueError(f"Dev 合格区间长度 {span} 无法容纳 {k} 个间隔 ≥ {horizon} 的独立窗口")
    else:
        pass

    x_by_offset: list[float | None] = [None] * span
    for idx in ordered_elig:
        x_by_offset[idx - first_elig] = excess_by_index[idx]

    has_holes = len(ordered_elig) < span
    step_gap = horizon - 1
    sampler_used: Literal["stars_and_bars", "dp_exact"] = "stars_and_bars"
    dp_cache: tuple[list[int], list[list[int]]] | None = None

    def _draw_one_mean() -> float:
        nonlocal sampler_used, dp_cache
        if sampler_used == "stars_and_bars":
            if not has_holes:
                picks = rng.sample(range(m_space), k)
                picks.sort()
                total = 0.0
                for j, s_j in enumerate(picks):
                    val = x_by_offset[s_j + j * step_gap]
                    assert val is not None
                    total += val
                return total / k
            else:
                for _ in range(_STARS_AND_BARS_MAX_ATTEMPTS):
                    picks = rng.sample(range(m_space), k)
                    picks.sort()
                    total = 0.0
                    valid = True
                    for j, s_j in enumerate(picks):
                        val = x_by_offset[s_j + j * step_gap]
                        if val is None:
                            valid = False
                            break
                        else:
                            total += val
                    if valid:
                        return total / k
                    else:
                        pass
                # Switch seamlessly to exact DP unranking over the identical uniform distribution.
                next_idx, dp = _build_dp_unranker(ordered_elig, k, horizon)
                if dp[k][0] == 0:
                    raise ValueError(f"Dev 合格集合无法容纳 {k} 个间隔 ≥ {horizon} 的非重叠窗口")
                else:
                    pass
                dp_cache = (next_idx, dp)
                sampler_used = "dp_exact"
        else:
            pass

        assert dp_cache is not None
        next_idx_arr, dp_table = dp_cache
        chosen = _sample_dp_onsets(rng, ordered_elig, next_idx_arr, dp_table, k)
        return sum(excess_by_index[idx] for idx in chosen) / k

    ge_count = 0
    for _ in range(n_perm_base):
        if _draw_one_mean() >= stat_obs:
            ge_count += 1
        else:
            pass

    p_base = (1 + ge_count) / (1 + n_perm_base)
    if n_perm_adaptive > n_perm_base and p_base < adaptive_p_threshold:
        extra = n_perm_adaptive - n_perm_base
        for _ in range(extra):
            if _draw_one_mean() >= stat_obs:
                ge_count += 1
            else:
                pass
        final_perm = n_perm_adaptive
        final_p = (1 + ge_count) / (1 + final_perm)
        extended = True
    else:
        final_perm = n_perm_base
        final_p = p_base
        extended = False

    return PlaceboResult(
        stat_obs=stat_obs,
        p_value=final_p,
        n_perm=final_perm,
        perm_seed=perm_seed,
        ge_count=ge_count,
        k_onsets=k,
        eligible_days=len(ordered_elig),
        extended_adaptive=extended,
        sampler=sampler_used,
    )


def evaluate_leave_one_episode_out(onset_excess: Sequence[float]) -> LeaveOneEpisodeOutResult:
    """Evaluate leave-one-episode-out robustness and the 40% single-episode contribution cap."""
    n = len(onset_excess)
    if n < 2:
        return LeaveOneEpisodeOutResult(
            total_excess_pp=sum(onset_excess) if n == 1 else None,
            best_episode_excess_pp=onset_excess[0] if n == 1 else None,
            max_episode_share=None,
            mean_without_best_pp=None,
            passed=False,
            reason="独立事件不足 2 轮，无法执行留一事件检验",
        )
    else:
        pass

    total = sum(onset_excess)
    best_idx = max(range(n), key=lambda i: onset_excess[i])
    best_val = onset_excess[best_idx]
    remaining = [v for i, v in enumerate(onset_excess) if i != best_idx]
    mean_without_best = sum(remaining) / len(remaining)

    if total <= 0.0:
        return LeaveOneEpisodeOutResult(
            total_excess_pp=round(total, 4),
            best_episode_excess_pp=round(best_val, 4),
            max_episode_share=None,
            mean_without_best_pp=round(mean_without_best, 4),
            passed=False,
            reason=f"Dev 独立事件累计超额 ≤ 0（{total:+.2f} pp），未通过留一检验",
        )
    else:
        pass

    share = best_val / total
    reasons: list[str] = []
    if share > MAX_SINGLE_EPISODE_SHARE + 1e-12:
        reasons.append(
            f"最大单轮事件贡献占比 {share * 100:.1f}% "
            f"超过上限 {MAX_SINGLE_EPISODE_SHARE * 100:.0f}%"
        )
    else:
        pass
    if mean_without_best <= 0.0:
        reasons.append(f"剔除最强单轮后均值超额转非正（{mean_without_best:+.2f} pp）")
    else:
        pass

    return LeaveOneEpisodeOutResult(
        total_excess_pp=round(total, 4),
        best_episode_excess_pp=round(best_val, 4),
        max_episode_share=round(share, 4),
        mean_without_best_pp=round(mean_without_best, 4),
        passed=len(reasons) == 0,
        reason="；".join(reasons) if reasons else None,
    )


def evaluate_purged_walk_forward(
    dev_dates: Sequence[str],
    dev_evaluable_indices: Sequence[int],
    dev_onsets: Sequence[int],
    metric_values: Sequence[float | None],
    triggered_mask: Sequence[bool],
    regime_cells: Sequence[RegimeCell],
    *,
    horizon: int,
    dir_sign: int,
    dev_price_limit_excl: int,
    control_mask: Sequence[bool] | None = None,
    all_dev_onsets: Sequence[int] | None = None,
    n_folds: int = MIN_WALK_FORWARD_FOLDS,
) -> WalkForwardResult:
    """Merged 3-fold purged chronological sub-period validation on Dev.

    Splits the evaluable Dev span `[first_elig, dev_price_limit_excl)` into `n_folds` equal
    chronological folds. Inside each fold `[f_start, f_end_excl)`:
      - Purges any day `i` whose forward window `[i, i + h]` crosses `f_end_excl`.
      - Fits a fold-local in-sample `RegimeBaselineTable` strictly using purged controls in that
        fold, excluding `[t_k, t_k + h)` for ALL Dev onsets (including boundary onsets from the
        preceding fold whose post-event window extends into the start of this fold).
      - Marks a fold with `< 2` episodes as `'na'`.
      - Passes iff `>= 2` folds are evaluable AND `>= 2` folds have same-sign mean (`> 0`).
    """
    if not dev_evaluable_indices or n_folds < 1:
        empty_folds = tuple(
            WalkForwardFoldResult(
                fold_index=f,
                date_start=None,
                date_end=None,
                evaluable_days=0,
                n_episodes=0,
                mean_excess_pp=None,
                same_sign_rate=None,
                status="na",
            )
            for f in range(n_folds)
        )
        return WalkForwardResult(
            folds=empty_folds,
            evaluable_folds=0,
            passing_folds=0,
            passed=False,
            reason="Dev 无有效评估样本，无法执行 3 折清洗滚动验证",
        )
    else:
        pass

    span_start = min(dev_evaluable_indices)
    span_end_excl = min(dev_price_limit_excl, len(dev_dates))
    total_len = max(0, span_end_excl - span_start)
    evaluable_set = set(dev_evaluable_indices)
    exclusion_onsets = all_dev_onsets if all_dev_onsets is not None else dev_onsets

    fold_results: list[WalkForwardFoldResult] = []
    evaluable_folds = 0
    passing_folds = 0

    for f in range(n_folds):
        f_start = span_start + (f * total_len) // n_folds
        f_end_excl = span_start + ((f + 1) * total_len) // n_folds
        d_start = dev_dates[f_start] if f_start < f_end_excl else None
        d_end = dev_dates[f_end_excl - 1] if f_start < f_end_excl else None

        # Strictly purge any window crossing the fold boundary `f_end_excl`.
        fold_eval = [
            i for i in range(f_start, f_end_excl) if i in evaluable_set and i + horizon < f_end_excl
        ]
        fold_eval_set = set(fold_eval)
        fold_onsets = [t for t in dev_onsets if t in fold_eval_set]

        if len(fold_onsets) < MIN_FOLD_EPISODES:
            fold_results.append(
                WalkForwardFoldResult(
                    fold_index=f,
                    date_start=d_start,
                    date_end=d_end,
                    evaluable_days=len(fold_eval),
                    n_episodes=len(fold_onsets),
                    mean_excess_pp=None,
                    same_sign_rate=None,
                    status="na",
                )
            )
            continue
        else:
            pass

        # Exclude `[t, t + h)` for ALL Dev onsets (< f_end_excl) so post-event days from a
        # boundary onset purged at the end of fold f-1 never contaminate fold f's controls.
        fold_excl_onsets = [t for t in exclusion_onsets if t < f_end_excl]
        fold_baselines = compute_regime_baselines(
            fold_eval,
            metric_values,
            triggered_mask,
            fold_excl_onsets,
            regime_cells,
            horizon=horizon,
            control_mask=control_mask,
        )
        fold_excess: list[float] = []
        missing_baseline = False
        for t in fold_onsets:
            t_raw, c_raw = regime_cells[t]
            mu, level = fold_baselines.resolve((normalize_state(t_raw), normalize_state(c_raw)))
            m_val = metric_values[t]
            if mu is None or level == "missing" or m_val is None:
                missing_baseline = True
                break
            else:
                fold_excess.append(dir_sign * (m_val - mu))

        if missing_baseline or not fold_excess:
            fold_results.append(
                WalkForwardFoldResult(
                    fold_index=f,
                    date_start=d_start,
                    date_end=d_end,
                    evaluable_days=len(fold_eval),
                    n_episodes=len(fold_onsets),
                    mean_excess_pp=None,
                    same_sign_rate=None,
                    status="na",
                )
            )
            continue
        else:
            pass

        mean_ex = sum(fold_excess) / len(fold_excess)
        win_rate = sum(1 for x in fold_excess if x > 0.0) / len(fold_excess)
        evaluable_folds += 1
        if mean_ex > 0.0:
            status: FoldStatus = "pass"
            passing_folds += 1
        else:
            status = "fail"
        fold_results.append(
            WalkForwardFoldResult(
                fold_index=f,
                date_start=d_start,
                date_end=d_end,
                evaluable_days=len(fold_eval),
                n_episodes=len(fold_onsets),
                mean_excess_pp=round(mean_ex, 4),
                same_sign_rate=round(win_rate, 4),
                status=status,
            )
        )

    passed = evaluable_folds >= MIN_EVALUABLE_FOLDS and passing_folds >= MIN_PASSING_FOLDS
    if passed:
        reason: str | None = None
    elif evaluable_folds < MIN_EVALUABLE_FOLDS:
        reason = (
            f"3 折清洗滚动验证仅 {evaluable_folds} 折满足 ≥ {MIN_FOLD_EPISODES} 轮独立事件"
            f"（要求至少 {MIN_EVALUABLE_FOLDS} 折可评估）"
        )
    else:
        reason = (
            f"3 折清洗滚动验证仅 {passing_folds}/{evaluable_folds} 折同向为正"
            f"（要求至少 {MIN_PASSING_FOLDS} 折同向为正）"
        )

    return WalkForwardResult(
        folds=tuple(fold_results),
        evaluable_folds=evaluable_folds,
        passing_folds=passing_folds,
        passed=passed,
        reason=reason,
    )


def evaluate_leave_one_crisis_out(
    dev_dates: Sequence[str],
    dev_onsets: Sequence[int],
    onset_excess_map: Mapping[int, float],
    *,
    horizon: int,
    dev_evaluable_indices: Sequence[int] | None = None,
    crisis_windows: Sequence[tuple[str, str, str]] = CRISIS_WINDOWS,
) -> LeaveOneCrisisOutResult:
    """Evaluate leave-one-crisis-out stability across fixed crisis windows.

    - When `dev_evaluable_indices` is provided, a crisis is `covered` iff at least one evaluable
      forward window `[dev_dates[i], dev_dates[i + horizon]]` overlaps `[window_start, window_end]`.
      This prevents shorter-history indicators on a long SPX benchmark from faking crisis passes.
    - Uncovered crises are marked `'na'` (never a fake pass).
    - For each covered crisis, drops every Dev onset `t` whose `[date[t], date[t + h]]`
      overlaps `[window_start, window_end]` and requires `K' >= 6` and `mean > 0`.
    """
    n_dev = len(dev_dates)
    dev_start = dev_dates[0] if dev_dates else None
    dev_end = dev_dates[-1] if dev_dates else None
    items: list[CrisisLooItem] = []
    covered_count = 0
    failed_keys: list[str] = []

    for crisis_key, c_start, c_end in crisis_windows:
        if dev_evaluable_indices is not None:
            covered = any(
                dev_dates[i] <= c_end and dev_dates[min(i + horizon, n_dev - 1)] >= c_start
                for i in dev_evaluable_indices
                if 0 <= i < n_dev
            )
        else:
            covered = (
                dev_start is not None
                and dev_end is not None
                and dev_start <= c_end
                and dev_end >= c_start
            )
        if not covered:
            items.append(
                CrisisLooItem(
                    crisis_key=crisis_key,
                    window_start=c_start,
                    window_end=c_end,
                    covered=False,
                    dropped_episodes=0,
                    remaining_episodes=len(dev_onsets),
                    mean_excess_pp=None,
                    status="na",
                )
            )
            continue
        else:
            pass

        covered_count += 1
        remaining: list[float] = []
        dropped = 0
        for onset in dev_onsets:
            t_start_date = dev_dates[onset]
            t_end_date = dev_dates[onset + horizon]
            if t_start_date <= c_end and t_end_date >= c_start:
                dropped += 1
            else:
                remaining.append(onset_excess_map[onset])

        rem_k = len(remaining)
        mean_rem = (sum(remaining) / rem_k) if rem_k > 0 else None
        if rem_k >= MIN_CRISIS_LOO_EPISODES and mean_rem is not None and mean_rem > 0.0:
            status: CrisisStatus = "pass"
        else:
            status = "fail"
            failed_keys.append(crisis_key)

        items.append(
            CrisisLooItem(
                crisis_key=crisis_key,
                window_start=c_start,
                window_end=c_end,
                covered=True,
                dropped_episodes=dropped,
                remaining_episodes=rem_k,
                mean_excess_pp=round(mean_rem, 4) if mean_rem is not None else None,
                status=status,
            )
        )

    if covered_count == 0:
        return LeaveOneCrisisOutResult(
            crises=tuple(items),
            covered_crises=0,
            passed=False,
            reason="Dev 区间未覆盖任何固定危机窗口，无法声称危机剔除稳健性",
        )
    elif failed_keys:
        return LeaveOneCrisisOutResult(
            crises=tuple(items),
            covered_crises=covered_count,
            passed=False,
            reason=(
                f"剔除危机窗口（{'、'.join(failed_keys)}）后"
                f"独立轮次 < {MIN_CRISIS_LOO_EPISODES} 或均值超额转非正"
            ),
        )
    else:
        return LeaveOneCrisisOutResult(
            crises=tuple(items),
            covered_crises=covered_count,
            passed=True,
            reason=None,
        )


def evaluate_simes_bh_fdr(
    trials: Sequence[FdrTrialInput],
    *,
    alpha: float = FDR_ALPHA,
) -> SimesBHFdrResult:
    """Two-stage hierarchical multiple-testing control (Simes + BH + Benjamini-Bogomolov):

    1. Deduplication invariant: each distinct `spec_hash` counts at most once using its first
       explore row's `p_value`; `is_first_for_hash=False` rows are excluded; reassigning a
       `spec_hash` to a different `hypothesis_family` raises ValueError.
    2. Stage 1 (family selection): Simes within each family -> BH step-up across `M` families
       at level `alpha` -> selects `R = passing_families`.
    3. Stage 2 (Benjamini-Bogomolov candidate selection within selected families): within each
       selected family, runs BH across its `n_f` distinct specs at selective level
       `alpha_within = alpha * (R / M)` so a weak sibling cannot ride a strong sibling's coattails.
    """
    if alpha <= 0.0 or alpha > 1.0:
        raise ValueError("alpha 必须在 (0, 1] 内")
    else:
        pass

    seen_family: dict[str, str] = {}
    counted_hashes: set[str] = set()
    family_specs: dict[str, list[tuple[str, float]]] = {}

    for row in trials:
        fam = row.hypothesis_family.strip()
        if not fam:
            raise ValueError("hypothesis_family 不能为空")
        else:
            pass
        prev_fam = seen_family.get(row.spec_hash)
        if prev_fam is not None:
            if prev_fam != fam:
                raise ValueError(
                    f"spec_hash {row.spec_hash[:12]} 不可跨 hypothesis_family 变更"
                    f"（{prev_fam} -> {fam}）"
                )
            else:
                pass
        else:
            seen_family[row.spec_hash] = fam

        if not row.is_first_for_hash or row.spec_hash in counted_hashes:
            continue
        else:
            pass
        if not math.isfinite(row.p_value) or row.p_value < 0.0 or row.p_value > 1.0:
            raise ValueError(f"非法 p_value：{row.p_value}")
        else:
            pass
        counted_hashes.add(row.spec_hash)
        family_specs.setdefault(fam, []).append((row.spec_hash, float(row.p_value)))

    if not family_specs:
        return SimesBHFdrResult(
            alpha=alpha, m_families=0, passing_families=0, families={}, specs={}
        )
    else:
        pass

    # Stage 1a: Simes within each hypothesis family.
    family_simes: list[tuple[str, int, float]] = []
    for fam in sorted(family_specs):
        ordered_p = sorted(p for _, p in family_specs[fam])
        n_f = len(ordered_p)
        simes_p = min(1.0, min((n_f * p) / (j + 1) for j, p in enumerate(ordered_p)))
        family_simes.append((fam, n_f, simes_p))

    # Stage 1b: Benjamini-Hochberg step-up across M families (deterministic tie-break by name).
    family_simes.sort(key=lambda item: (item[2], item[0]))
    m = len(family_simes)

    q_values = [0.0] * m
    running_min = 1.0
    for idx in range(m - 1, -1, -1):
        rank = idx + 1
        raw_q = min(1.0, (m / rank) * family_simes[idx][2])
        if raw_q < running_min:
            running_min = raw_q
        else:
            pass
        q_values[idx] = running_min

    max_pass_rank = 0
    for idx in range(m):
        rank = idx + 1
        if family_simes[idx][2] * m <= rank * alpha + 1e-15:
            max_pass_rank = rank
        else:
            pass

    results: dict[str, FamilyFdrResult] = {}
    for idx, (fam, n_f, simes_p) in enumerate(family_simes):
        rank = idx + 1
        bh_threshold = (rank / m) * alpha
        passed = rank <= max_pass_rank
        results[fam] = FamilyFdrResult(
            hypothesis_family=fam,
            n_specs=n_f,
            simes_p=simes_p,
            rank=rank,
            bh_threshold=bh_threshold,
            q_value=q_values[idx],
            passed=passed,
        )

    # Stage 2: Benjamini-Bogomolov within-family BH at selective level alpha * (R / M).
    alpha_within = alpha * (max_pass_rank / m) if max_pass_rank > 0 else 0.0
    spec_results: dict[str, SpecFdrResult] = {}
    for fam, entries in family_specs.items():
        fam_res = results[fam]
        ordered = sorted(entries, key=lambda item: (item[1], item[0]))
        n_f = len(ordered)

        within_q = [0.0] * n_f
        run_q = 1.0
        for idx in range(n_f - 1, -1, -1):
            r_in = idx + 1
            raw_wq = min(1.0, (n_f / r_in) * ordered[idx][1])
            if raw_wq < run_q:
                run_q = raw_wq
            else:
                pass
            within_q[idx] = run_q

        max_within_rank = 0
        if fam_res.passed and alpha_within > 0.0:
            for idx in range(n_f):
                r_in = idx + 1
                if ordered[idx][1] * n_f <= r_in * alpha_within + 1e-15:
                    max_within_rank = r_in
                else:
                    pass
        else:
            pass

        for idx, (sh, p_val) in enumerate(ordered):
            r_in = idx + 1
            w_thr = (r_in / n_f) * alpha_within
            spec_passed = fam_res.passed and r_in <= max_within_rank
            spec_results[sh] = SpecFdrResult(
                spec_hash=sh,
                hypothesis_family=fam,
                registered_p=p_val,
                rank_in_family=r_in,
                n_specs_in_family=n_f,
                within_family_alpha=alpha_within,
                within_family_threshold=w_thr,
                within_family_q=within_q[idx],
                family_passed=fam_res.passed,
                passed=spec_passed,
            )

    return SimesBHFdrResult(
        alpha=alpha,
        m_families=m,
        passing_families=max_pass_rank,
        families=results,
        specs=spec_results,
    )


def evaluate_sealed_oos(
    all_dates: Sequence[str],
    oos_evaluable_indices: Sequence[int],
    oos_onsets: Sequence[int],
    metric_values: Sequence[float | None],
    regime_cells: Sequence[RegimeCell],
    dev_baselines: RegimeBaselineTable,
    *,
    oos_start: str = FINAL_OOS_START,
    dir_sign: int,
    oos_peek_count: int = 0,
) -> SealedOosResult:
    """Evaluate Sealed Final OOS strictly against Dev-fitted `dev_baselines` (zero refitting).

    `oos_peek_count` is the total OOS peek count for this hypothesis family INCLUDING the current
    check (1..3 allowed; `> 3` is contaminated and immediately fails without leaking OOS metrics).

    Direction check only:
      - `oos_peek_count > 3` -> immediate contaminated failure (zero OOS metrics exposed).
      - `0..1` OOS episodes -> `status='insufficient_oos'`, `passed=False` (blocks promotion,
        not recorded as a statistical failure).
      - `>= 2` OOS episodes -> passes iff `mean_excess > 0` and `win_rate >= 0.50`.
    """
    contaminated = oos_peek_count > MAX_OOS_PEEKS_UNCONTAMINATED
    if contaminated:
        return SealedOosResult(
            oos_start=oos_start,
            oos_end=None,
            evaluable_days=0,
            n_episodes=0,
            missing_baseline_episodes=0,
            mean_excess_pp=None,
            median_excess_pp=None,
            win_rate=None,
            status="fail",
            passed=False,
            oos_peek_count=oos_peek_count,
            oos_contaminated=True,
            onset_dates=(),
            onset_excess_pp=(),
            reason=(
                f"同一假设族封存 OOS 查看次数已达 {oos_peek_count} 次"
                f"（> {MAX_OOS_PEEKS_UNCONTAMINATED}），样本外已污染，阻断读取并禁止晋升"
            ),
        )
    else:
        pass

    oos_dates = [d for d in all_dates if d >= oos_start]
    oos_end = oos_dates[-1] if oos_dates else None

    onset_dates: list[str] = []
    onset_excess: list[float] = []
    missing_baseline_episodes = 0
    for onset in oos_onsets:
        m_val = metric_values[onset]
        t_raw, c_raw = regime_cells[onset]
        mu, level = dev_baselines.resolve((normalize_state(t_raw), normalize_state(c_raw)))
        if m_val is None or mu is None or level == "missing":
            missing_baseline_episodes += 1
        else:
            onset_dates.append(all_dates[onset])
            onset_excess.append(dir_sign * (m_val - mu))

    n_ep = len(onset_excess)
    if n_ep < MIN_OOS_EPISODES:
        mean_ex = round(sum(onset_excess) / n_ep, 4) if n_ep > 0 else None
        med_ex = round(_median(onset_excess), 4) if n_ep > 0 else None
        win_r = round(sum(1 for x in onset_excess if x > 0.0) / n_ep, 4) if n_ep > 0 else None
        extra_miss = (
            f"（另有 {missing_baseline_episodes} 轮缺少 Dev 对照基线）"
            if missing_baseline_episodes > 0
            else ""
        )
        return SealedOosResult(
            oos_start=oos_start,
            oos_end=oos_end,
            evaluable_days=len(oos_evaluable_indices),
            n_episodes=n_ep,
            missing_baseline_episodes=missing_baseline_episodes,
            mean_excess_pp=mean_ex,
            median_excess_pp=med_ex,
            win_rate=win_r,
            status="insufficient_oos",
            passed=False,
            oos_peek_count=oos_peek_count,
            oos_contaminated=False,
            onset_dates=tuple(onset_dates),
            onset_excess_pp=tuple(round(v, 4) for v in onset_excess),
            reason=(
                f"封存 OOS 区间仅触发 {n_ep} 轮有效独立事件"
                f"（要求 ≥ {MIN_OOS_EPISODES} 轮）{extra_miss}，阻断晋升"
            ),
        )
    else:
        pass

    mean_ex_val = sum(onset_excess) / n_ep
    med_ex_val = _median(onset_excess)
    win_rate_val = sum(1 for x in onset_excess if x > 0.0) / n_ep

    reasons: list[str] = []
    if mean_ex_val <= 0.0:
        reasons.append(f"封存 OOS 均值超额非正（{mean_ex_val:+.2f} pp）")
    else:
        pass
    if win_rate_val < MIN_OOS_WIN_RATE - 1e-12:
        reasons.append(
            f"封存 OOS 同向胜率 {win_rate_val * 100:.1f}% 低于 {MIN_OOS_WIN_RATE * 100:.0f}%"
        )
    else:
        pass

    if reasons:
        status: OosStatus = "fail"
        passed = False
        reason_str: str | None = "；".join(reasons)
    else:
        status = "pass"
        passed = True
        reason_str = None

    return SealedOosResult(
        oos_start=oos_start,
        oos_end=oos_end,
        evaluable_days=len(oos_evaluable_indices),
        n_episodes=n_ep,
        missing_baseline_episodes=missing_baseline_episodes,
        mean_excess_pp=round(mean_ex_val, 4),
        median_excess_pp=round(med_ex_val, 4),
        win_rate=round(win_rate_val, 4),
        status=status,
        passed=passed,
        oos_peek_count=oos_peek_count,
        oos_contaminated=False,
        onset_dates=tuple(onset_dates),
        onset_excess_pp=tuple(round(v, 4) for v in onset_excess),
        reason=reason_str,
    )
