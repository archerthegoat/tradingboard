"""Market state for the dashboard: reading states, three channels and the named conclusion.
Thresholds are starting values (see docs/modules/market.md) and are re-validated in v0.2;
change them only together with RISK_VERSION."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from app.domain.market import Series

RISK_VERSION = "v2"
RISK_COPY_VERSION = "v2.2"

EpisodeStatus = Literal["insufficient_episodes", "not_significant", "notable"]
MIN_EPISODE_COUNT = 8
MIN_NOTABLE_EXCESS_PP = 1.5
MIN_SAME_SIGN_RATE_PCT = 65.0


@dataclass(frozen=True)
class EmpiricalProvenance:
    """Verified provenance constants from the 17-year pre-registered empirical study."""

    study_id: str
    date_range: str
    oos_date_range: str
    instrument: str
    sample_n: int
    eval_days: int
    base_rate_pct: float
    cond_rate_pct: float
    oos_sample_n: int
    oos_eval_days: int
    oos_base_rate_pct: float
    oos_cond_rate_pct: float
    lift_low: float
    lift_high: float


VIX_TERM_TAIL_PROVENANCE = EmpiricalProvenance(
    study_id="events-v2-17y-preregistered",
    date_range="2011-01-03..2023-12-31",
    oos_date_range="2020-06-01..2023-12-31",
    instrument="QQQ",
    sample_n=925,
    eval_days=3270,
    base_rate_pct=2.73,
    cond_rate_pct=12.65,
    oos_sample_n=504,
    oos_eval_days=903,
    oos_base_rate_pct=3.77,
    oos_cond_rate_pct=12.10,
    lift_low=3.2,
    lift_high=4.6,
)

SYNC_STRESS_CAVEAT = "当前已出现同步压力（非前瞻降仓信号）"
VIX_TERM_INVERSION_SUMMARY = (
    f"次日尾部波动放大状态（实证次日 -2% 风险放大约 "
    f"{VIX_TERM_TAIL_PROVENANCE.lift_low:.1f}×–{VIX_TERM_TAIL_PROVENANCE.lift_high:.1f}×）"
)
VIX_TERM_INVERSION_PROVENANCE_NOTE = (
    f"{VIX_TERM_TAIL_PROVENANCE.instrument} {VIX_TERM_TAIL_PROVENANCE.date_range} "
    f"未污染样本 n={VIX_TERM_TAIL_PROVENANCE.sample_n}/{VIX_TERM_TAIL_PROVENANCE.eval_days}，"
    f"次日 ≤-2% 频率 {VIX_TERM_TAIL_PROVENANCE.base_rate_pct:.1f}% → "
    f"{VIX_TERM_TAIL_PROVENANCE.cond_rate_pct:.1f}%；"
    f"OOS Ex-COVID（{VIX_TERM_TAIL_PROVENANCE.oos_date_range}）"
    f"n={VIX_TERM_TAIL_PROVENANCE.oos_sample_n}/{VIX_TERM_TAIL_PROVENANCE.oos_eval_days}，"
    f"{VIX_TERM_TAIL_PROVENANCE.oos_base_rate_pct:.1f}% → "
    f"{VIX_TERM_TAIL_PROVENANCE.oos_cond_rate_pct:.1f}%"
)
VIX_TERM_INVERSION_READING_NOTE = (
    f"大于 1 为期限结构倒挂：{VIX_TERM_INVERSION_SUMMARY}"
    f"（{VIX_TERM_INVERSION_PROVENANCE_NOTE}；仅描述波动状态，不判断方向）"
)

State = Literal["normal", "alert", "high", "unknown"]
Rule = Callable[[list[float], int], State | None]
History = list[tuple[str, State]]

SEVERITY: dict[State, int] = {"normal": 0, "alert": 1, "high": 2}


def _bands(alert_from: float, high_above: float) -> Rule:
    def classify(values: list[float], i: int) -> State:
        v = values[i]
        return "normal" if v < alert_from else "alert" if v <= high_above else "high"

    return classify


vix = _bands(16, 25)
vix_ratio = _bands(0.9, 1.0)
move = _bands(100, 130)


def hy_oas(values: list[float], i: int) -> State:
    v = values[i]
    if v > 5:
        return "high"
    else:
        pass
    if v >= 3.5 or (i >= 20 and v - values[i - 20] > 0.5):
        return "alert"
    else:
        pass
    return "normal"


def spx_trend(values: list[float], i: int) -> State | None:
    if i < 199:
        return None
    else:
        pass
    last = values[i]
    ma50 = sum(values[i - 49 : i + 1]) / 50
    ma200 = sum(values[i - 199 : i + 1]) / 200
    if last < ma200:
        return "high"
    else:
        pass
    return "alert" if last < ma50 else "normal"


def hyg_ief(values: list[float], i: int) -> State | None:
    """Standard score of the HYG/IEF ratio against its last 100 observations."""
    if i < 99:
        return None
    else:
        pass
    window = values[i - 99 : i + 1]
    mean = sum(window) / 100
    sd = (sum((v - mean) ** 2 for v in window) / 100) ** 0.5
    z = (values[i] - mean) / sd if sd else 0.0
    return "normal" if z > -1 else "alert" if z >= -2 else "high"


def usdjpy(values: list[float], i: int) -> State | None:
    """One-week change; a sharp fall (yen surging) marks carry-trade unwinding."""
    if i < 5 or not values[i - 5]:
        return None
    else:
        pass
    week = (values[i] / values[i - 5] - 1) * 100
    return "normal" if week > -2 else "alert" if week >= -3 else "high"


def history(rule: Rule, series: Series) -> History:
    values = [v for _, v in series]
    return [(d, rule(values, i) or "unknown") for i, (d, _) in enumerate(series)]


def run(states: History) -> tuple[State, str | None]:
    """Last state and the first date of its unbroken run."""
    if not states or states[-1][1] == "unknown":
        return "unknown", None
    else:
        pass
    state, start = states[-1][1], len(states) - 1
    while start > 0 and states[start - 1][1] == state:
        start -= 1
    return state, states[start][0]


def current(rule: Rule, series: Series) -> tuple[State, str | None]:
    return run(history(rule, series))


def as_of(states: History, calendar: list[str]) -> list[State]:
    """State on each calendar date from the latest observation on or before it; FRED series lag
    the market by a day or two."""
    out: list[State] = []
    i, last = 0, "unknown"
    for day in calendar:
        while i < len(states) and states[i][0] <= day:
            last = states[i][1]
            i += 1
        out.append(last)
    return out


def channel_state(states: list[State]) -> State:
    """High if any reading is high; alert only when two or more readings are on alert, since a
    single alert (VIX at 16 or more) holds on about half of all days."""
    known = [s for s in states if s != "unknown"]
    if not known:
        return "unknown"
    else:
        pass
    if "high" in known:
        return "high"
    else:
        pass
    return "alert" if known.count("alert") >= 2 else "normal"


@dataclass(frozen=True)
class Conclusion:
    key: str
    name: str
    level: State
    note: str


UNKNOWN = Conclusion("unknown", "数据不足", "unknown", "至少一个渠道没有足够数据")


def conclude(trend: State, volatility: State, credit: State) -> Conclusion:
    if "unknown" in (trend, volatility, credit):
        return UNKNOWN
    else:
        pass
    t, v, c = (s != "normal" for s in (trend, volatility, credit))
    if c and t and v:
        return Conclusion(
            "risk_off", "多渠道同步承压", "high", f"三个渠道同时恶化；{SYNC_STRESS_CAVEAT}"
        )
    else:
        pass
    if c:
        return Conclusion(
            "credit_stress", "信用压力", "high", f"信用渠道异常；{SYNC_STRESS_CAVEAT}"
        )
    else:
        pass
    if t and v:
        return Conclusion("correction", "调整进行中", "alert", "价格和波动同时转差，信用尚未跟进")
    else:
        pass
    if t:
        return Conclusion("trend_weak", "趋势转弱", "alert", "价格走弱，波动和信用平稳")
    else:
        pass
    if v:
        return Conclusion("vol_shock", "情绪性波动", "alert", "波动先行，价格和信用尚未确认")
    else:
        pass
    return Conclusion("calm", "顺势", "normal", "三个渠道都平稳")


CHANNELS = ("trend", "volatility", "credit")


@dataclass(frozen=True)
class Day:
    date: str
    readings: dict[str, State]
    channels: dict[str, State]
    conclusion: Conclusion


@dataclass(frozen=True)
class Assessment:
    today: Day | None
    previous: Day | None
    since: str | None
    duration_days: int | None = None


@dataclass(frozen=True)
class EpisodeForwardStats:
    """Non-overlapping independent-episode forward stats relative to unconditional baseline."""

    horizon_days: int
    episodes: int
    median_return_pct: float | None
    unconditional_median_return_pct: float | None
    excess_median_return_pp: float | None
    median_drawdown_pct: float | None
    unconditional_median_drawdown_pct: float | None
    excess_median_drawdown_pp: float | None
    same_sign_rate_pct: float | None
    status: EpisodeStatus


def replay(
    histories: dict[str, History], members: dict[str, list[str]], calendar: list[str]
) -> list[Day]:
    """One concluded day per calendar date."""
    aligned = {key: as_of(h, calendar) for key, h in histories.items()}
    days: list[Day] = []
    for i, d in enumerate(calendar):
        readings = {key: states[i] for key, states in aligned.items()}
        channels = {ch: channel_state([readings[k] for k in members[ch]]) for ch in CHANNELS}
        days.append(Day(d, readings, channels, conclude(*(channels[ch] for ch in CHANNELS))))
    return days


def forward_stats(
    days: list[Day], prices: Series, horizon: int
) -> dict[str, tuple[int, float, float]]:
    """For each conclusion, (sample, median forward return, median drawdown from that close).

    Drawdown is the lowest later close divided by the signal close, minus one.
    """
    index = {d: i for i, (d, _) in enumerate(prices)}
    values = [v for _, v in prices]
    buckets: dict[str, list[tuple[float, float]]] = {}
    for day in days:
        key = day.conclusion.key
        if key == "unknown":
            continue
        else:
            pass
        i = index.get(day.date)
        if i is None or i + horizon >= len(values) or not values[i]:
            continue
        else:
            pass
        window = values[i : i + horizon + 1]
        ret = window[-1] / window[0] - 1
        dd = min(window) / window[0] - 1
        buckets.setdefault(key, []).append((ret, dd))
    out = {}
    for key, rows in buckets.items():
        returns = [r for r, _ in rows]
        drawdowns = [d for _, d in rows]
        out[key] = (len(rows), _median(returns), _median(drawdowns))
    return out


def _median(values: list[float]) -> float:
    s = sorted(values)
    mid = len(s) // 2
    if len(s) % 2:
        return s[mid]
    else:
        pass
    return (s[mid - 1] + s[mid]) / 2


def episode_forward_stats(
    days: list[Day], prices: Series, horizon: int
) -> dict[str, EpisodeForwardStats]:
    """Compute non-overlapping independent-episode stats and excess over unconditional baseline.

    Episodes for each conclusion key are spaced by at least `horizon` benchmark sessions so forward
    return windows never overlap. Tail dates without a complete `horizon`-session window are
    dropped (strict point-in-time anti-lookahead).
    """
    if horizon <= 0 or not days or not prices:
        return {}
    else:
        pass
    index = {d: i for i, (d, _) in enumerate(prices)}
    values = [v for _, v in prices]
    evaluated: list[tuple[int, str, float, float]] = []
    for day in days:
        key = day.conclusion.key
        if key == "unknown":
            continue
        else:
            pass
        i = index.get(day.date)
        if i is None or i + horizon >= len(values) or values[i] <= 0:
            continue
        else:
            pass
        window = values[i : i + horizon + 1]
        ret_pct = (window[-1] / window[0] - 1.0) * 100.0
        dd_pct = (min(window) / window[0] - 1.0) * 100.0
        evaluated.append((i, key, ret_pct, dd_pct))
    if not evaluated:
        return {}
    else:
        pass

    uncond_ret = _median([row[2] for row in evaluated])
    uncond_dd = _median([row[3] for row in evaluated])

    by_key: dict[str, list[tuple[int, float, float]]] = {}
    for price_idx, key, ret_pct, dd_pct in evaluated:
        by_key.setdefault(key, []).append((price_idx, ret_pct, dd_pct))

    out: dict[str, EpisodeForwardStats] = {}
    for key, rows in by_key.items():
        rows.sort(key=lambda item: item[0])
        ep_rows: list[tuple[float, float]] = []
        last_idx: int | None = None
        for price_idx, ret_pct, dd_pct in rows:
            if last_idx is None or price_idx - last_idx >= horizon:
                ep_rows.append((ret_pct, dd_pct))
                last_idx = price_idx
            else:
                pass
        n = len(ep_rows)
        if n == 0:
            continue
        else:
            pass
        med_ret = _median([r for r, _ in ep_rows])
        med_dd = _median([d for _, d in ep_rows])
        excess_ret = med_ret - uncond_ret
        excess_dd = med_dd - uncond_dd
        if excess_ret > 0.0:
            same_count = sum(1 for r, _ in ep_rows if (r - uncond_ret) > 0.0)
            same_sign_rate = same_count / n * 100.0
        elif excess_ret < 0.0:
            same_count = sum(1 for r, _ in ep_rows if (r - uncond_ret) < 0.0)
            same_sign_rate = same_count / n * 100.0
        else:
            same_sign_rate = 0.0

        if n < MIN_EPISODE_COUNT:
            status: EpisodeStatus = "insufficient_episodes"
        elif abs(excess_ret) >= MIN_NOTABLE_EXCESS_PP and same_sign_rate >= MIN_SAME_SIGN_RATE_PCT:
            status = "notable"
        else:
            status = "not_significant"

        out[key] = EpisodeForwardStats(
            horizon_days=horizon,
            episodes=n,
            median_return_pct=round(med_ret, 2),
            unconditional_median_return_pct=round(uncond_ret, 2),
            excess_median_return_pp=round(excess_ret, 2),
            median_drawdown_pct=round(med_dd, 2),
            unconditional_median_drawdown_pct=round(uncond_dd, 2),
            excess_median_drawdown_pp=round(excess_dd, 2),
            same_sign_rate_pct=round(same_sign_rate, 1),
            status=status,
        )
    return out


def assess(
    histories: dict[str, History], members: dict[str, list[str]], calendar: list[str]
) -> Assessment:
    """Replay every calendar date: reading states, channel states, the conclusion.
    `members` maps each of CHANNELS to its reading keys."""
    days = replay(histories, members, calendar)
    if not days:
        return Assessment(None, None, None, None)
    else:
        pass
    start = len(days) - 1
    while start > 0 and days[start - 1].conclusion == days[-1].conclusion:
        start -= 1
    if days[-1].conclusion == UNKNOWN:
        since: str | None = None
        duration_days: int | None = None
    else:
        since = days[start].date
        duration_days = len(days) - start
    return Assessment(days[-1], days[-2] if len(days) > 1 else None, since, duration_days)
