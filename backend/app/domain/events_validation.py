"""Pure-Python quantitative validation engine for Events Protocol v2 (`v2.1`).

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
- Leave-one-crisis-out over fixed calendar windows (`DOTCOM_2000`, `GFC_2008`,
  `COVID_2020`, `RATE_SHOCK_2022`)
- Diagnostic Deflated Sharpe Ratio (DSR on non-overlapping Dev episodes), deterministic
  Bootstrap 95% CI, Walk-Forward Efficiency (`wfe_dev` / unsealed `wfe_oos`), and disjoint
  Macro Cycle Breakdown
- Two-level Simes (within family) + Benjamini-Hochberg FDR (across families, `q <= 0.10`)
- Sealed Final OOS directional evaluation using strictly Dev-fitted baselines
"""

from __future__ import annotations

import math
import random
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from app.domain.verify_core import (
    ADAPTIVE_P_THRESHOLD as ADAPTIVE_P_THRESHOLD,
)
from app.domain.verify_core import (
    BOOTSTRAP_DEFAULT_RESAMPLES as BOOTSTRAP_DEFAULT_RESAMPLES,
)
from app.domain.verify_core import (
    BOOTSTRAP_MIN_EPISODES as BOOTSTRAP_MIN_EPISODES,
)
from app.domain.verify_core import (
    BOOTSTRAP_SEED_XOR as BOOTSTRAP_SEED_XOR,
)
from app.domain.verify_core import (
    CRISIS_WINDOWS as CRISIS_WINDOWS,
)
from app.domain.verify_core import (
    DEFAULT_EMBARGO_DAYS as DEFAULT_EMBARGO_DAYS,
)
from app.domain.verify_core import (
    DEFAULT_PERM_ADAPTIVE as DEFAULT_PERM_ADAPTIVE,
)
from app.domain.verify_core import (
    DEFAULT_PERM_BASE as DEFAULT_PERM_BASE,
)
from app.domain.verify_core import (
    DSR_MIN_EPISODES as DSR_MIN_EPISODES,
)
from app.domain.verify_core import (
    EULER_MASCHERONI as EULER_MASCHERONI,
)
from app.domain.verify_core import (
    FDR_ALPHA as FDR_ALPHA,
)
from app.domain.verify_core import (
    FINAL_OOS_START as FINAL_OOS_START,
)
from app.domain.verify_core import (
    INSUFFICIENT_OOS_RECHECK_CALENDAR_DAYS as INSUFFICIENT_OOS_RECHECK_CALENDAR_DAYS,
)
from app.domain.verify_core import (
    MACRO_CYCLE_BUCKETS as MACRO_CYCLE_BUCKETS,
)
from app.domain.verify_core import (
    MAX_OOS_PEEKS_UNCONTAMINATED as MAX_OOS_PEEKS_UNCONTAMINATED,
)
from app.domain.verify_core import (
    PLATEAU_MIN_RETENTION as PLATEAU_MIN_RETENTION,
)
from app.domain.verify_core import (
    PLATEAU_STEP_FRACTION as PLATEAU_STEP_FRACTION,
)
from app.domain.verify_core import (
    WFE_DEV_MIN_STAT_PP as WFE_DEV_MIN_STAT_PP,
)
from app.domain.verify_core import (
    WFE_OOS_MIN_STAT_PP as WFE_OOS_MIN_STAT_PP,
)
from app.domain.verify_core import (
    BootstrapCiResult as BootstrapCiResult,
)
from app.domain.verify_core import (
    CrisisStatus as CrisisStatus,
)
from app.domain.verify_core import (
    CycleBucketResult as CycleBucketResult,
)
from app.domain.verify_core import (
    DeflatedSharpeResult as DeflatedSharpeResult,
)
from app.domain.verify_core import (
    FamilyFdrResult as FamilyFdrResult,
)
from app.domain.verify_core import (
    FdrTrialInput as FdrTrialInput,
)
from app.domain.verify_core import (
    FoldStatus as FoldStatus,
)
from app.domain.verify_core import (
    OosStatus as OosStatus,
)
from app.domain.verify_core import (
    PlateauStatus as PlateauStatus,
)
from app.domain.verify_core import (
    RegimeCell as RegimeCell,
)
from app.domain.verify_core import (
    SimesBHFdrResult as SimesBHFdrResult,
)
from app.domain.verify_core import (
    SpecFdrResult as SpecFdrResult,
)
from app.domain.verify_core import (
    ValidationMode as ValidationMode,
)
from app.domain.verify_core import (
    ValidationVerdict as ValidationVerdict,
)
from app.domain.verify_core import (
    _normalize_canonical as _normalize_canonical,
)
from app.domain.verify_core import (
    canonical_json as canonical_json,
)
from app.domain.verify_core import (
    canonical_spec_hash as canonical_spec_hash,
)
from app.domain.verify_core import (
    compute_bootstrap_ci as compute_bootstrap_ci,
)
from app.domain.verify_core import (
    compute_data_fingerprint as compute_data_fingerprint,
)
from app.domain.verify_core import (
    compute_deflated_sharpe_ratio as compute_deflated_sharpe_ratio,
)
from app.domain.verify_core import (
    compute_insufficient_oos_recheck_after as compute_insufficient_oos_recheck_after,
)
from app.domain.verify_core import (
    derive_perm_seed as derive_perm_seed,
)
from app.domain.verify_core import (
    effective_embargo_sessions as effective_embargo_sessions,
)
from app.domain.verify_core import (
    evaluate_simes_bh_fdr as evaluate_simes_bh_fdr,
)
from app.domain.verify_core import (
    norm_cdf as norm_cdf,
)
from app.domain.verify_core import (
    norm_ppf as norm_ppf,
)
from app.domain.verify_core import (
    normalize_state as normalize_state,
)

PROTOCOL_V2_VERSION = "v2.1"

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

# Stars-and-Bars retry ceiling.
_STARS_AND_BARS_MAX_ATTEMPTS = 64

# Events-specific parameter plateau episode floor.
PLATEAU_MIN_EPISODES_FLOOR = 4

# Sealed Final OOS direction-check constants (events-specific).
MIN_OOS_EPISODES = 2
MIN_OOS_WIN_RATE = 0.50

BaselineLevel = Literal["joint", "trend_only", "unconditional", "missing"]
IncrementalStatus = Literal["ok", "insufficient"]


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


def compute_forward_runup(prices: Sequence[float], horizon: int) -> list[float | None]:
    """Compute raw price forward `horizon`-day max run-up (MFE, `>= 0.0`) in O(N) time.

    Aligned identically with `(max(prices[i : i + h + 1]) / prices[i] - 1.0) * 100.0`.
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

    win_len = horizon + 1
    dq: deque[int] = deque()
    for right in range(n):
        val = prices[right]
        while dq and prices[dq[-1]] <= val:
            dq.pop()
        dq.append(right)
        left = right - win_len + 1
        while dq and dq[0] < left:
            dq.popleft()
        if left >= 0:
            p0 = prices[left]
            p_max = prices[dq[0]]
            if p0 > 0.0 and math.isfinite(p0) and math.isfinite(p_max):
                out[left] = max(0.0, (p_max / p0 - 1.0) * 100.0)
            else:
                pass
        else:
            pass
    return out


def compute_walk_forward_efficiency(
    walk_forward: WalkForwardResult | None,
    stat_obs: float | None,
    oos: SealedOosResult | None,
) -> tuple[float | None, float | None]:
    """Compute `(wfe_dev, wfe_oos)` strictly preserving sealed OOS isolation.

    - `wfe_dev`: `min(evaluable fold mean_excess_pp) / stat_obs` when `stat_obs >= 0.5 pp`.
    - `wfe_oos`: `oos.mean_excess_pp / stat_obs` ONLY when OOS is unsealed, uncontaminated,
      has `>= 2` episodes, and `stat_obs >= 1.5 pp`.
    """
    wfe_dev: float | None = None
    if walk_forward is not None and stat_obs is not None and stat_obs >= WFE_DEV_MIN_STAT_PP:
        fold_means = [
            f.mean_excess_pp
            for f in walk_forward.folds
            if f.status != "na" and f.mean_excess_pp is not None
        ]
        if fold_means:
            wfe_dev = round(min(fold_means) / stat_obs, 4)
        else:
            pass
    else:
        pass

    wfe_oos: float | None = None
    if (
        oos is not None
        and not oos.oos_contaminated
        and oos.n_episodes >= MIN_OOS_EPISODES
        and oos.mean_excess_pp is not None
        and stat_obs is not None
        and stat_obs >= WFE_OOS_MIN_STAT_PP
    ):
        wfe_oos = round(oos.mean_excess_pp / stat_obs, 4)
    else:
        pass
    return wfe_dev, wfe_oos


def evaluate_cycle_breakdown(
    dev_dates: Sequence[str],
    dev_evaluable_indices: Sequence[int],
    dev_onsets: Sequence[int],
    dev_onset_excess_map: Mapping[int, float],
    *,
    oos_result: SealedOosResult | None = None,
) -> tuple[CycleBucketResult, ...]:
    """Summarize Dev episode excess across disjoint historical macro cycles (+ unsealed OOS).

    Explicitly marks `covered = False` when a cycle has zero evaluable days (e.g. pre-2010
    cycles for 2010+ series) so callers never confuse missing history with zero triggers.
    """
    eval_dates = [dev_dates[i] for i in dev_evaluable_indices]
    onset_pairs: list[tuple[str, float]] = [
        (dev_dates[idx], dev_onset_excess_map[idx])
        for idx in dev_onsets
        if idx in dev_onset_excess_map
    ]
    buckets: list[CycleBucketResult] = []
    for key, label, start_d, end_d in MACRO_CYCLE_BUCKETS:
        eval_count = sum(1 for d in eval_dates if start_d <= d <= end_d)
        covered = eval_count > 0
        vals = [ex for d, ex in onset_pairs if start_d <= d <= end_d]
        n_ep = len(vals)
        if n_ep > 0:
            mean_ex: float | None = round(sum(vals) / n_ep, 4)
            win_pct: float | None = round(sum(1 for v in vals if v > 0.0) / n_ep * 100.0, 2)
        else:
            mean_ex = None
            win_pct = None
        buckets.append(
            CycleBucketResult(
                cycle_key=key,
                label=label,
                start_date=start_d,
                end_date=end_d,
                split="dev",
                covered=covered,
                evaluable_days=eval_count,
                n_episodes=n_ep,
                mean_excess_pp=mean_ex,
                win_rate_pct=win_pct,
            )
        )

    if oos_result is not None and not oos_result.oos_contaminated:
        oos_n = oos_result.n_episodes
        oos_mean = (
            round(oos_result.mean_excess_pp, 4) if oos_result.mean_excess_pp is not None else None
        )
        oos_win = round(oos_result.win_rate * 100.0, 2) if oos_result.win_rate is not None else None
        buckets.append(
            CycleBucketResult(
                cycle_key="SEALED_OOS_2023_PLUS",
                label="2023+ 封存 OOS",
                start_date=oos_result.oos_start,
                end_date=oos_result.oos_end,
                split="oos",
                covered=oos_result.evaluable_days > 0,
                evaluable_days=oos_result.evaluable_days,
                n_episodes=oos_n,
                mean_excess_pp=oos_mean,
                win_rate_pct=oos_win,
            )
        )
    else:
        pass
    return tuple(buckets)
