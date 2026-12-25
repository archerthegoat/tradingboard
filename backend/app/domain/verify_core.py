"""Shared pure-Python quantitative verification protocol primitives (Events & Strategies).

Strictly pure Python (standard library only, zero I/O, zero `pandas`/`numpy`, zero imports from
other `app.*` modules to guarantee an acyclic dependency root for `events_validation` and
`strategy_validation`).

Contains behavior-preserving shared protocol invariants extracted from `events_validation.py`:
- Canonical JSON serialization, `canonical_spec_hash`, Dev-only `compute_data_fingerprint`,
  deterministic `derive_perm_seed`, `effective_embargo_sessions`, and fixed 182-day recheck dates
- Shared sealed OOS boundary (`FINAL_OOS_START`), `CRISIS_WINDOWS`, and `MACRO_CYCLE_BUCKETS`
- Two-stage hierarchical FDR (`evaluate_simes_bh_fdr`: Simes + BH across families +
  Benjamini-Bogomolov within selected families)
- Standard normal CDF/PPF (`norm_cdf`, `norm_ppf`), Deflated Sharpe Ratio
  (`compute_deflated_sharpe_ratio`), and deterministic nonparametric Bootstrap 95% CI
  (`compute_bootstrap_ci`)
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

# Fixed Sealed Final OOS boundary (NEVER rolling). Moving this requires bumping protocol versions.
FINAL_OOS_START = "2022-12-01"
DEFAULT_EMBARGO_DAYS = 21

# Placebo & multiple-testing constants.
FDR_ALPHA = 0.10
DEFAULT_PERM_BASE = 5_000
DEFAULT_PERM_ADAPTIVE = 20_000
ADAPTIVE_P_THRESHOLD = 0.01

# Parameter plateau constants (±20% perturbation on numeric spec parameters).
PLATEAU_STEP_FRACTION = 0.20
PLATEAU_MIN_RETENTION = 0.50

# Sealed Final OOS peek budget & fixed re-check cadence (~126 trading days / 26 weeks).
MAX_OOS_PEEKS_UNCONTAMINATED = 3
INSUFFICIENT_OOS_RECHECK_CALENDAR_DAYS = 182

# Fixed historical crisis windows (start_date, end_date inclusive).
CRISIS_WINDOWS: tuple[tuple[str, str, str], ...] = (
    ("DOTCOM_2000", "2000-03-24", "2002-10-09"),
    ("GFC_2008", "2007-10-09", "2009-03-09"),
    ("COVID_2020", "2020-02-19", "2020-04-30"),
    ("RATE_SHOCK_2022", "2022-01-03", "2022-10-12"),
)

# Disjoint macro cycle buckets aligned with CRISIS_WINDOWS and FINAL_OOS_START (Dev only).
MACRO_CYCLE_BUCKETS: tuple[tuple[str, str, str, str], ...] = (
    ("EXPANSION_1990S", "1990s 扩张期", "1990-01-01", "1999-12-31"),
    ("DOTCOM_2000_2002", "2000–2002 互联网泡沫", "2000-01-01", "2002-12-31"),
    ("HOUSING_2003_2007", "2003–2007 信用扩张", "2003-01-01", "2007-10-08"),
    ("GFC_2007_2009", "2008 全球金融危机", "2007-10-09", "2009-03-09"),
    ("QE_BULL_2009_2019", "2009–2019 QE 长牛", "2009-03-10", "2019-12-31"),
    ("COVID_RATE_2020_2022", "2020–2022 疫情与加息", "2020-01-01", "2022-11-30"),
)

# Diagnostic anti-overfitting constants (DSR / Bootstrap CI / WFE).
DSR_MIN_EPISODES = 8
BOOTSTRAP_MIN_EPISODES = 4
BOOTSTRAP_DEFAULT_RESAMPLES = 1_000
BOOTSTRAP_SEED_XOR = 0xB007574A
WFE_DEV_MIN_STAT_PP = 0.5
WFE_OOS_MIN_STAT_PP = 1.5
EULER_MASCHERONI = 0.5772156649015329

FoldStatus = Literal["pass", "fail", "na"]
CrisisStatus = Literal["pass", "fail", "na"]
OosStatus = Literal["pass", "fail", "insufficient_oos"]
PlateauStatus = Literal["pass", "fail", "not_applicable"]
ValidationMode = Literal["descriptive", "explore", "promote_check"]
ValidationVerdict = Literal[
    "descriptive",
    "fail_dev",
    "pass_dev",
    "inconclusive_underpowered",
    "fail_fdr",
    "fail_oos",
    "insufficient_oos",
    "promotable",
    "error",
]
RegimeCell = tuple[str | None, str | None]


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
class DeflatedSharpeResult:
    """Diagnostic Deflated Sharpe Ratio on non-overlapping independent Dev episodes."""

    dsr: float | None
    sr_episode: float | None
    sr_star: float | None
    skewness: float | None
    kurtosis: float | None
    n_trials: int
    k_episodes: int
    valid: bool
    reason: str | None = None


@dataclass(frozen=True)
class BootstrapCiResult:
    """Deterministic nonparametric Bootstrap 95% CI on independent Dev episode excess."""

    mean_pp: float
    ci_low_pp: float
    ci_high_pp: float
    n_boot: int
    k_episodes: int
    excludes_zero: bool


@dataclass(frozen=True)
class CycleBucketResult:
    """Disjoint macro cycle regime breakdown bucket (strictly Dev unless OOS unsealed)."""

    cycle_key: str
    label: str
    start_date: str
    end_date: str | None
    split: Literal["dev", "oos"]
    covered: bool
    evaluable_days: int
    n_episodes: int
    mean_excess_pp: float | None
    win_rate_pct: float | None


def compute_insufficient_oos_recheck_after(
    anchor_date: str,
    prior_insufficient_count: int,
) -> str:
    """Compute fixed pre-committed ISO re-check date anchored to the first `insufficient_oos`."""
    steps = max(1, int(prior_insufficient_count))
    base = date.fromisoformat(anchor_date[:10])
    return (base + timedelta(days=INSUFFICIENT_OOS_RECHECK_CALENDAR_DAYS * steps)).isoformat()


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


def norm_cdf(x: float) -> float:
    """Standard normal CDF Phi(x) implemented via stdlib `math.erf`."""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_ppf(p: float) -> float:
    """Standard normal quantile Phi^{-1}(p) via Acklam's rational approximation (<1.15e-9 error)."""
    if not math.isfinite(p) or p <= 0.0 or p >= 1.0:
        raise ValueError(f"norm_ppf requires p strictly in (0, 1), got {p}")
    else:
        pass

    a1 = -3.969683028665376e01
    a2 = 2.209460984245205e02
    a3 = -2.759285104469687e02
    a4 = 1.383577518672690e02
    a5 = -3.066479806614716e01
    a6 = 2.506628277459239e00

    b1 = -5.447609879822406e01
    b2 = 1.615858368580409e02
    b3 = -1.556989798598866e02
    b4 = 6.680131188771972e01
    b5 = -1.328068155288572e01

    c1 = -7.784894002430293e-03
    c2 = -3.223964580411365e-01
    c3 = -2.400758277161838e00
    c4 = -2.549732539343734e00
    c5 = 4.374664141464968e00
    c6 = 2.938163982698783e00

    d1 = 7.784695709041462e-03
    d2 = 3.224671290700398e-01
    d3 = 2.445134137142996e00
    d4 = 3.754408661907416e00

    p_low = 0.02425
    p_high = 1.0 - p_low

    if p < p_low:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c1 * q + c2) * q + c3) * q + c4) * q + c5) * q + c6) / (
            (((d1 * q + d2) * q + d3) * q + d4) * q + 1.0
        )
    elif p <= p_high:
        q = p - 0.5
        r = q * q
        return (
            (((((a1 * r + a2) * r + a3) * r + a4) * r + a5) * r + a6)
            * q
            / (((((b1 * r + b2) * r + b3) * r + b4) * r + b5) * r + 1.0)
        )
    else:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        return -(((((c1 * q + c2) * q + c3) * q + c4) * q + c5) * q + c6) / (
            (((d1 * q + d2) * q + d3) * q + d4) * q + 1.0
        )


def compute_deflated_sharpe_ratio(
    onset_excess_pp: Sequence[float],
    *,
    n_trials: int,
    empirical_sr_var: float | None = None,
) -> DeflatedSharpeResult:
    """Compute Bailey-Lopez de Prado Deflated Sharpe Ratio on `K` independent Dev episodes.

    Never run on overlapping daily triggered returns (which artificially inflate sqrt(T)).
    Uses the null Sharpe variance floor `1 / (K - 1)` when `n_trials < 10` or empirical variance
    is unavailable/smaller, and guards small-`K` non-positive moment denominators.
    Purely diagnostic: never overrides permutation p-value or hierarchical FDR gates.
    """
    k = len(onset_excess_pp)
    n_eff = max(1, int(n_trials))
    if k < DSR_MIN_EPISODES:
        return DeflatedSharpeResult(
            dsr=None,
            sr_episode=None,
            sr_star=None,
            skewness=None,
            kurtosis=None,
            n_trials=n_eff,
            k_episodes=k,
            valid=False,
            reason=f"独立轮次 K={k} < {DSR_MIN_EPISODES}，DSR 样本不足",
        )
    else:
        pass

    mean_x = sum(onset_excess_pp) / k
    diffs = [x - mean_x for x in onset_excess_pp]
    ss = sum(d * d for d in diffs)
    var_sample = ss / (k - 1)
    sd = math.sqrt(var_sample) if var_sample > 0.0 else 0.0
    if sd <= 1e-12:
        return DeflatedSharpeResult(
            dsr=None,
            sr_episode=None,
            sr_star=None,
            skewness=None,
            kurtosis=None,
            n_trials=n_eff,
            k_episodes=k,
            valid=False,
            reason="Dev 独立轮次超额方差为零，无法计算 DSR",
        )
    else:
        pass

    sr = mean_x / sd
    m2 = ss / k
    m3 = sum(d * d * d for d in diffs) / k
    m4 = sum(d * d * d * d for d in diffs) / k
    g3 = m3 / (m2**1.5) if m2 > 0.0 else 0.0
    kappa = m4 / (m2 * m2) if m2 > 0.0 else 3.0

    denom = 1.0 - g3 * sr + ((kappa - 1.0) / 4.0) * (sr * sr)
    if denom <= 1e-9 or not math.isfinite(denom):
        return DeflatedSharpeResult(
            dsr=None,
            sr_episode=round(sr, 4),
            sr_star=None,
            skewness=round(g3, 4),
            kurtosis=round(kappa, 4),
            n_trials=n_eff,
            k_episodes=k,
            valid=False,
            reason="高阶矩修正分母非正（小样本极端偏度），DSR 置空",
        )
    else:
        pass

    null_var = 1.0 / (k - 1)
    if n_eff <= 1:
        sr_star = 0.0
    else:
        if empirical_sr_var is not None and math.isfinite(empirical_sr_var) and n_eff >= 10:
            var_sr = max(empirical_sr_var, null_var)
        else:
            var_sr = null_var
        p1 = min(1.0 - 1e-12, max(1e-12, 1.0 - 1.0 / n_eff))
        p2 = min(1.0 - 1e-12, max(1e-12, 1.0 - 1.0 / (n_eff * math.e)))
        sr_star = math.sqrt(var_sr) * (
            (1.0 - EULER_MASCHERONI) * norm_ppf(p1) + EULER_MASCHERONI * norm_ppf(p2)
        )

    z_score = (sr - sr_star) * math.sqrt(k - 1) / math.sqrt(denom)
    dsr_val = norm_cdf(z_score)
    return DeflatedSharpeResult(
        dsr=round(dsr_val, 4),
        sr_episode=round(sr, 4),
        sr_star=round(sr_star, 4),
        skewness=round(g3, 4),
        kurtosis=round(kappa, 4),
        n_trials=n_eff,
        k_episodes=k,
        valid=True,
        reason=None,
    )


def compute_bootstrap_ci(
    onset_excess_pp: Sequence[float],
    *,
    perm_seed: str,
    n_boot: int = BOOTSTRAP_DEFAULT_RESAMPLES,
) -> BootstrapCiResult | None:
    """Compute deterministic nonparametric Bootstrap 95% CI on independent Dev episodes."""
    k = len(onset_excess_pp)
    if k < BOOTSTRAP_MIN_EPISODES or n_boot < 100:
        return None
    else:
        pass

    base_seed = int(perm_seed[:16], 16) ^ BOOTSTRAP_SEED_XOR
    rng = random.Random(base_seed)
    vals = [float(x) for x in onset_excess_pp]
    means: list[float] = []
    for _ in range(n_boot):
        sample_sum = 0.0
        for _ in range(k):
            sample_sum += vals[rng.randrange(k)]
        means.append(sample_sum / k)
    means.sort()
    lo_idx = max(0, min(n_boot - 1, int(0.025 * n_boot)))
    hi_idx = max(0, min(n_boot - 1, int(0.975 * n_boot) - 1))
    ci_low = means[lo_idx]
    ci_high = means[hi_idx]
    mean_obs = sum(vals) / k
    return BootstrapCiResult(
        mean_pp=round(mean_obs, 4),
        ci_low_pp=round(ci_low, 4),
        ci_high_pp=round(ci_high, 4),
        n_boot=n_boot,
        k_episodes=k,
        excludes_zero=ci_low > 0.0,
    )


__all__ = [
    "ADAPTIVE_P_THRESHOLD",
    "BOOTSTRAP_DEFAULT_RESAMPLES",
    "BOOTSTRAP_MIN_EPISODES",
    "BOOTSTRAP_SEED_XOR",
    "CRISIS_WINDOWS",
    "DEFAULT_EMBARGO_DAYS",
    "DEFAULT_PERM_ADAPTIVE",
    "DEFAULT_PERM_BASE",
    "DSR_MIN_EPISODES",
    "EULER_MASCHERONI",
    "FDR_ALPHA",
    "FINAL_OOS_START",
    "INSUFFICIENT_OOS_RECHECK_CALENDAR_DAYS",
    "MACRO_CYCLE_BUCKETS",
    "MAX_OOS_PEEKS_UNCONTAMINATED",
    "PLATEAU_MIN_RETENTION",
    "PLATEAU_STEP_FRACTION",
    "WFE_DEV_MIN_STAT_PP",
    "WFE_OOS_MIN_STAT_PP",
    "BootstrapCiResult",
    "CrisisStatus",
    "CycleBucketResult",
    "DeflatedSharpeResult",
    "FamilyFdrResult",
    "FdrTrialInput",
    "FoldStatus",
    "OosStatus",
    "PlateauStatus",
    "RegimeCell",
    "SimesBHFdrResult",
    "SpecFdrResult",
    "ValidationMode",
    "ValidationVerdict",
    "_normalize_canonical",
    "canonical_json",
    "canonical_spec_hash",
    "compute_bootstrap_ci",
    "compute_data_fingerprint",
    "compute_deflated_sharpe_ratio",
    "compute_insufficient_oos_recheck_after",
    "derive_perm_seed",
    "effective_embargo_sessions",
    "evaluate_simes_bh_fdr",
    "norm_cdf",
    "norm_ppf",
    "normalize_state",
]
