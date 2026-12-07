"""Deterministic benchmarks, v4 mid-term swing quality momentum, Stage-2 trend, winsorization,
O(1) prefix-sum parity, split XL/theme ranking, and anti-lookahead tests."""

import math
from datetime import date, timedelta

import pytest

from app.domain.bars import Bar
from app.domain.momentum import (
    ATR_WARMUP_BARS,
    MOMENTUM_VERSION,
    VOL_FLOOR,
    ScanParams,
    SectorStrength,
    SymbolTags,
    _build_fast_series,
    _fast_downside_vol,
    _fast_log_slope_r2,
    _trend_state,
    adr20_pct,
    assign_tags,
    atr14_pct,
    build_universe,
    classify_strong_group,
    downside_volatility,
    log_slope_r2,
    resolve_aligned_as_of,
    scan,
    swing_quality_factor,
)


def _trading_days(count: int, start: date = date(2025, 1, 2)) -> list[str]:
    days: list[str] = []
    cur = start
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return days


def _flat_spy(days: list[str], start_close: float = 500.0, daily_step: float = 0.05) -> list[Bar]:
    return [
        Bar(
            day,
            start_close + i * daily_step,
            start_close + i * daily_step + 1.0,
            start_close + i * daily_step - 1.0,
            start_close + i * daily_step,
            50_000_000.0,
        )
        for i, day in enumerate(days)
    ]


def _trend_bars(
    days: list[str],
    *,
    start_price: float = 50.0,
    daily_growth: float = 0.0025,
    wiggle: float = 0.003,
    base_volume: float = 1_000_000.0,
    pullback_drop_pct: float = 0.0,
    pullback_volume: float = 700_000.0,
) -> list[Bar]:
    """Deterministic compounding price path with optional 4-day pullback at the end."""
    n = len(days)
    bars: list[Bar] = []
    price = start_price
    peak = start_price
    for i, day in enumerate(days):
        if pullback_drop_pct > 0 and i >= n - 4:
            step = i - (n - 4) + 1
            frac = (pullback_drop_pct / 100.0) * (step / 4.0)
            close = peak * (1.0 - frac)
            high = close + 0.3
            low = close - 0.3
            vol = pullback_volume
        else:
            sign = 1.0 if i % 2 == 0 else -1.0
            price = price * (1.0 + daily_growth + sign * wiggle)
            close = price
            high = close + 0.3
            low = close - 0.3
            vol = base_volume
            peak = high
        bars.append(Bar(day, close, high, low, close, vol))
    return bars


def _coverage(as_of: str, *, start_offset: int = 0, end_days: int = 21) -> tuple[str, str]:
    base = date.fromisoformat(as_of)
    return (
        (base + timedelta(days=start_offset)).isoformat(),
        (base + timedelta(days=end_days)).isoformat(),
    )


def test_classify_strong_group_enforces_non_downtrend_and_top_k_independently():
    xl_rows = [
        SectorStrength("XLK", "科技", "领先", "上升", 5.0, 12.0),
        SectorStrength("XLV", "医疗", "领先", "上升", 4.2, 8.0),
        SectorStrength("XLF", "金融", "改善", "震荡", 3.1, 4.0),
        SectorStrength("XLI", "工业", "领先", "上升", 2.5, 6.0),
        SectorStrength("XLRE", "地产", "改善", "下降", 9.5, 1.0),
        SectorStrength("XLE", "能源", "领先", "上升", -0.5, 2.0),
        SectorStrength("XLU", "公用事业", "转弱", "上升", 6.0, 9.0),
    ]
    theme_rows = [
        SectorStrength("SMH", "半导体", "领先", "上升", 8.0, 15.0),
        SectorStrength("OPTX", "光通信", None, "上升", 6.5, None),
        SectorStrength("AIDC", "NeoCloud", None, "震荡", 9.0, None),
        SectorStrength("IGV", "软件", "改善", "上升", 3.0, 5.0),
        SectorStrength("CIBR", "网安", "领先", "上升", 1.5, 3.0),
        SectorStrength("ITA", "航空国防", "改善", "下降", 7.0, 4.0),
    ]
    assert classify_strong_group(xl_rows, top_k=3, min_rel_1m=0.0) == ("XLK", "XLV", "XLF")
    assert classify_strong_group(theme_rows, top_k=3, min_rel_1m=0.0) == ("SMH", "OPTX", "IGV")


def test_assign_tags_separates_strong_xl_and_strong_themes():
    xl_holdings = {"XLK": [("NVDA", 20.0), ("ORCL", 5.0)], "XLC": [("META", 18.0)]}
    theme_holdings = {"SMH": [("NVDA", 21.0)], "IGV": [("ORCL", 9.0)]}
    baskets = {"AIDC": ("CRWV", "ORCL")}

    tags = assign_tags(
        symbols=["NVDA", "ORCL", "META", "CRWV", "UNLISTED"],
        xl_order=["XLK", "XLC"],
        theme_order=["SMH", "IGV", "AIDC"],
        xl_holdings=xl_holdings,
        theme_holdings=theme_holdings,
        basket_members=baskets,
        strong_xl={"XLK"},
        strong_themes={"AIDC"},
    )

    assert tags["NVDA"] == SymbolTags("XLK", ("SMH",), "XLK", (), True, False, True, ("XLK",))
    assert tags["ORCL"] == SymbolTags(
        "XLK", ("IGV", "AIDC"), "XLK", ("AIDC",), True, True, True, ("XLK", "AIDC")
    )
    assert tags["META"] == SymbolTags("XLC", (), None, (), False, False, False, ())
    assert tags["CRWV"] == SymbolTags(
        None, ("AIDC",), None, ("AIDC",), False, True, True, ("AIDC",)
    )
    assert tags["UNLISTED"] == SymbolTags(None, (), None, (), False, False, False, ())

    gics_tags = assign_tags(
        symbols=["MRNA", "BRK-B", "CRWV"],
        xl_order=["XLK", "XLV", "XLF"],
        theme_order=["XBI", "AIDC"],
        xl_holdings={},
        theme_holdings={"XBI": [("MRNA", 3.0)]},
        basket_members={"AIDC": ("CRWV",)},
        strong_xl={"XLV"},
        strong_themes={"XBI"},
        gics_sectors={"MRNA": "XLV", "BRK.B": "XLF", "CRWV": "XLK"},
    )
    assert gics_tags["MRNA"].primary_sector == "XLV"
    assert gics_tags["MRNA"].in_strong_xl is True
    assert gics_tags["BRK-B"].primary_sector == "XLF"
    assert gics_tags["CRWV"].primary_sector == "XLK"


def test_log_slope_r2_downside_vol_and_prefix_sum_exact_parity():
    # Pure exponential path: exact log slope = 0.002 * 252, R^2 = 1.0, downside_vol = 0.0 -> floor.
    pure = [100.0 * math.exp(0.002 * i) for i in range(70)]
    slope_ann, r2 = log_slope_r2(pure, window=63)
    assert slope_ann == pytest.approx(0.002 * 252.0, rel=1e-9)
    assert r2 == pytest.approx(1.0, abs=1e-9)
    assert downside_volatility(pure, window=63) == pytest.approx(0.0, abs=1e-12)
    assert swing_quality_factor(slope_ann, r2, 0.0) == pytest.approx(
        (slope_ann * r2) / math.sqrt(VOL_FLOOR), rel=1e-12
    )

    # Flat dead series -> None (never divide by zero); short series -> None.
    assert log_slope_r2([100.0] * 70, window=63) is None
    assert log_slope_r2([100.0 + i for i in range(20)], window=63) is None
    assert downside_volatility([100.0 + i for i in range(20)], window=63) is None

    # Shifted flat tail after price jump: fast prefix sum must ALSO return None (no fp noise).
    days = _trading_days(270)
    shifted_flat = [Bar(days[0], 10.0, 10.0, 10.0, 10.0, 1e6)] + [
        Bar(d, 100.0, 100.0, 100.0, 100.0, 1e6) for d in days[1:]
    ]
    fs_flat = _build_fast_series(shifted_flat)
    assert _fast_log_slope_r2(fs_flat, 269, 63) is None
    assert _fast_log_slope_r2(fs_flat, 269, 252) is None

    # Alternating up/down path: O(1) prefix sums must match direct computation to 1e-9.
    bars = _trend_bars(days, daily_growth=0.0025, wiggle=0.012)
    closes = [b.close for b in bars]
    fs = _build_fast_series(bars)
    for w in (63, 126, 252):
        assert _fast_log_slope_r2(fs, 269, w) == pytest.approx(log_slope_r2(closes, w), rel=1e-9)
    for w in (126, 252):
        assert _fast_downside_vol(fs, 269, w) == pytest.approx(
            downside_volatility(closes, w), rel=1e-9
        )


def test_stage2_trend_state_enforces_ma200_and_rising_ema50():
    # Full Stage-2 alignment -> 多头
    assert (
        _trend_state(close=120.0, ema20=115.0, ema50=110.0, ema50_20d_ago=105.0, ma200=100.0)
        == "多头"
    )
    # Flat EMA50 (>=) still passes Stage-2
    assert (
        _trend_state(close=120.0, ema20=115.0, ema50=110.0, ema50_20d_ago=110.0, ma200=100.0)
        == "多头"
    )
    # Bear-market bounce below MA200 -> 震荡 (NOT 多头)
    assert (
        _trend_state(close=120.0, ema20=115.0, ema50=110.0, ema50_20d_ago=105.0, ma200=125.0)
        == "震荡"
    )
    # Falling EMA50 slope -> 震荡 (NOT 多头)
    assert (
        _trend_state(close=120.0, ema20=115.0, ema50=110.0, ema50_20d_ago=112.0, ma200=100.0)
        == "震荡"
    )
    # Pullback below EMA20 but holding EMA50 -> 震荡
    assert (
        _trend_state(close=112.0, ema20=115.0, ema50=110.0, ema50_20d_ago=105.0, ma200=100.0)
        == "震荡"
    )
    # Below or equal to EMA50 -> 破位
    assert (
        _trend_state(close=110.0, ema20=115.0, ema50=110.0, ema50_20d_ago=105.0, ma200=100.0)
        == "破位"
    )
    assert (
        _trend_state(close=105.0, ema20=112.0, ema50=110.0, ema50_20d_ago=105.0, ma200=100.0)
        == "破位"
    )


def test_v4_three_horizon_quality_ranking_hand_calc_and_ipo_admission():
    """Pinned cross-sectional v4 scoring across 4 full-history stocks + excluded short IPO."""
    days = _trading_days(280)
    spy = _flat_spy(days)
    as_of = days[-1]
    cov = _coverage(as_of, end_days=21)

    leader = _trend_bars(days, daily_growth=0.0050, wiggle=0.008)
    pullback = _trend_bars(
        days, daily_growth=0.0042, wiggle=0.008, pullback_drop_pct=3.0, pullback_volume=650_000.0
    )
    mid = _trend_bars(days, daily_growth=0.0020, wiggle=0.010)
    laggard = _trend_bars(days, daily_growth=0.0001, wiggle=0.012)
    # YOUNG IPO: 150 bars (< 253) -> excluded from main v4 leaderboard (no single-horizon boost).
    young = _trend_bars(days[-150:], daily_growth=0.0090, wiggle=0.004)

    tags = {
        "LEADER": SymbolTags("XLK", ("SMH",), "XLK", ("SMH",), True, True, True, ("XLK", "SMH")),
        "PULLBACK": SymbolTags("XLK", (), "XLK", (), True, False, True, ("XLK",)),
        "MID": SymbolTags(None, ("SMH",), None, ("SMH",), False, True, True, ("SMH",)),
        "LAGGARD": SymbolTags("XLU", (), None, (), False, False, False, ()),
        "YOUNG": SymbolTags("XLK", ("SMH",), "XLK", ("SMH",), True, True, True, ("XLK", "SMH")),
    }
    bars_map = {
        "LEADER": leader,
        "PULLBACK": pullback,
        "MID": mid,
        "LAGGARD": laggard,
        "YOUNG": young,
    }
    res = scan(
        symbols=["LAGGARD", "YOUNG", "MID", "PULLBACK", "LEADER"],
        bars_by_symbol=bars_map,
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["XLK"],
        strong_themes=["SMH"],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(sector_scope="all", only_pullback=False, top_n=100),
    )

    assert res.version == MOMENTUM_VERSION == "v4"
    assert res.as_of == as_of
    # YOUNG is excluded for < 253 bars despite extreme short-term drift.
    assert [c.symbol for c in res.candidates] == ["LEADER", "PULLBACK", "MID", "LAGGARD"]
    assert res.coverage.insufficient_history_count == 1
    assert res.coverage.evaluated_count == 4
    assert [c.rank for c in res.candidates] == [1, 2, 3, 4]
    by_sym = {c.symbol: c for c in res.candidates}
    assert (by_sym["LEADER"].sector_rank, by_sym["LEADER"].sector_total) == (1, 2)
    assert (by_sym["PULLBACK"].sector_rank, by_sym["PULLBACK"].sector_total) == (2, 2)
    assert by_sym["LEADER"].trend_state == "多头"
    assert by_sym["PULLBACK"].trend_state == "多头"
    assert by_sym["LEADER"].r2_126d is not None and by_sym["LEADER"].r2_126d > 0.9
    assert by_sym["LEADER"].downside_vol is not None and by_sym["LEADER"].downside_vol >= 0.0
    assert by_sym["LEADER"].ma200 > 0.0

    # Featured picks: only PULLBACK is ready in Top 10 -> picks exactly 1
    assert [c.symbol for c in res.featured_picks] == ["PULLBACK"]
    assert by_sym["PULLBACK"].is_featured is True and by_sym["PULLBACK"].featured_rank == 1
    assert (
        by_sym["PULLBACK"].featured_reason is not None
        and "R²=" in by_sym["PULLBACK"].featured_reason
    )
    assert by_sym["LEADER"].is_featured is False and by_sym["LEADER"].featured_rank is None
    assert res.coverage.featured_pick_count == 1
    assert res.streak_window_days == 20

    # Verify exact point-in-time rank_change_1d / rank_change_5d against direct historical scans
    prev_1d = scan(
        symbols=["LAGGARD", "YOUNG", "MID", "PULLBACK", "LEADER"],
        bars_by_symbol=bars_map,
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["XLK"],
        strong_themes=["SMH"],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=days[-2],
        params=ScanParams(sector_scope="all", only_pullback=False, top_n=100),
    )
    prev_5d = scan(
        symbols=["LAGGARD", "YOUNG", "MID", "PULLBACK", "LEADER"],
        bars_by_symbol=bars_map,
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["XLK"],
        strong_themes=["SMH"],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=days[-6],
        params=ScanParams(sector_scope="all", only_pullback=False, top_n=100),
    )
    r1_map = {c.symbol: c.rank for c in prev_1d.candidates}
    r5_map = {c.symbol: c.rank for c in prev_5d.candidates}
    for sym, c in by_sym.items():
        assert c.rank_change_1d == r1_map[sym] - c.rank
        assert c.rank_change_5d == r5_map[sym] - c.rank
        assert c.streak_days == 20 and c.days_in_top_20d == 20 and c.is_new_entry is False

    # Independent hand-calculation check of v4 horizon Z-scores, re-standardized Z, and score.
    def _hand_z(raw_map: dict[str, float]) -> dict[str, float]:
        vals = list(raw_map.values())
        mu = sum(vals) / len(vals)
        sd = math.sqrt(sum((v - mu) ** 2 for v in vals) / (len(vals) - 1))
        return {s: max(-3.0, min(3.0, (v - mu) / sd)) for s, v in raw_map.items()}

    elig_syms = ["LEADER", "PULLBACK", "MID", "LAGGARD"]
    closes_map = {s: [b.close for b in bars_map[s]] for s in elig_syms}
    dvol_map = {
        s: max(downside_volatility(cs, 126), downside_volatility(cs, 252), VOL_FLOOR)
        for s, cs in closes_map.items()
    }
    q63 = {
        s: swing_quality_factor(*log_slope_r2(cs, 63), dvol_map[s]) for s, cs in closes_map.items()
    }
    q126 = {
        s: swing_quality_factor(*log_slope_r2(cs, 126), dvol_map[s]) for s, cs in closes_map.items()
    }
    q252 = {
        s: swing_quality_factor(*log_slope_r2(cs, 252), dvol_map[s]) for s, cs in closes_map.items()
    }
    hz63, hz126, hz252 = _hand_z(q63), _hand_z(q126), _hand_z(q252)
    raw_comp = {s: 0.30 * hz63[s] + 0.40 * hz126[s] + 0.30 * hz252[s] for s in elig_syms}
    hz_comp = _hand_z(raw_comp)

    for sym, c in by_sym.items():
        assert c.z_63d == pytest.approx(round(hz63[sym], 3), abs=1e-6)
        assert c.z_126d == pytest.approx(round(hz126[sym], 3), abs=1e-6)
        assert c.z_252d == pytest.approx(round(hz252[sym], 3), abs=1e-6)
        exp_z = hz_comp[sym]
        exp_score = 1.0 + exp_z if exp_z >= 0 else 1.0 / (1.0 - exp_z)
        assert c.z_composite == pytest.approx(round(exp_z, 3), abs=1e-6)
        assert c.score == pytest.approx(round(exp_score, 3), abs=1e-6)
        assert -3.0 <= c.z_composite <= 3.0

    assert by_sym["LEADER"].momentum_rank_pct == 100.0
    assert by_sym["LAGGARD"].momentum_rank_pct == 0.0
    assert (
        by_sym["LEADER"].score
        > by_sym["PULLBACK"].score
        > by_sym["MID"].score
        > by_sym["LAGGARD"].score
    )
    assert by_sym["LEADER"].pullback_ready is False
    assert "pullback_out_of_range" in by_sym["LEADER"].pullback_reasons
    assert by_sym["PULLBACK"].pullback_ready is True
    assert by_sym["PULLBACK"].pullback_reasons == ()
    assert by_sym["PULLBACK"].earnings_status == "clear"
    assert res.coverage.pullback_ready_count == 1
    assert res.coverage.strong_xl_count == 2
    assert res.coverage.strong_theme_count == 2

    only_pb = scan(
        symbols=["LAGGARD", "YOUNG", "MID", "PULLBACK", "LEADER"],
        bars_by_symbol=bars_map,
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["XLK"],
        strong_themes=["SMH"],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(sector_scope="all", only_pullback=True),
    )
    assert [c.symbol for c in only_pb.candidates] == ["PULLBACK"]

    only_themes = scan(
        symbols=["LAGGARD", "YOUNG", "MID", "PULLBACK", "LEADER"],
        bars_by_symbol=bars_map,
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["XLK"],
        strong_themes=["SMH"],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(sector_scope="strong_themes", only_pullback=False),
    )
    assert [c.symbol for c in only_themes.candidates] == ["LEADER", "MID"]


def test_smooth_trend_beats_single_day_jump_and_low_downside_beats_whipsaw():
    """Smooth R^2 trend beats flat-then-spike with same return; downside vol penalizes drops."""
    days = _trading_days(260)
    spy = _flat_spy(days)
    as_of = days[-1]

    # Same ~55% gain over 260d: SMOOTH climbs steadily; SPIKE stays flat then jumps at the end.
    smooth = _trend_bars(days, start_price=100.0, daily_growth=0.0017, wiggle=0.002)
    target_end = smooth[-1].close
    spike_closes = [100.0 * (1.0 + (0.004 if i % 2 == 0 else -0.004)) for i in range(255)]
    spike_closes += [100.0 + (target_end - 100.0) * (k / 5.0) for k in range(1, 6)]
    spike = [
        Bar(d, c, c + 0.2, c - 0.2, c, 1_000_000.0) for d, c in zip(days, spike_closes, strict=True)
    ]

    # Whipsaw stock: same drift as SMOOTH but large alternating +/-3.5% drops (high downside vol).
    whipsaw = _trend_bars(days, start_price=100.0, daily_growth=0.0023, wiggle=0.035)
    # Weak anchor so cross-section has 4 names
    weak = _trend_bars(days, start_price=100.0, daily_growth=-0.0005, wiggle=0.006)

    res = scan(
        ["SMOOTH", "SPIKE", "WHIPSAW", "WEAK"],
        {"SMOOTH": smooth, "SPIKE": spike, "WHIPSAW": whipsaw, "WEAK": weak},
        spy,
        {},
        [],
        [],
        {},
        None,
        as_of=as_of,
    )
    by = {c.symbol: c for c in res.candidates}
    assert by["SMOOTH"].r2_126d > 0.95
    assert by["SPIKE"].r2_126d < 0.35
    assert by["SMOOTH"].score > by["SPIKE"].score
    assert by["SMOOTH"].score > by["WHIPSAW"].score
    assert by["WHIPSAW"].downside_vol > by["SMOOTH"].downside_vol


def test_winsorization_prevents_single_extreme_outlier_from_crushing_normal_pool():
    """On 105 stocks, 1% winsorization clips an extreme rocket so normal Z-scores stay intact."""
    days = _trading_days(255)
    spy = _flat_spy(days)
    as_of = days[-1]

    bars_map: dict[str, list[Bar]] = {}
    syms: list[str] = []
    for i in range(104):
        sym = f"STK{i:03d}"
        syms.append(sym)
        drift = -0.001 + (0.004 * i / 103.0)
        bars_map[sym] = _trend_bars(days, start_price=50.0, daily_growth=drift, wiggle=0.005)
    # Add 1 extreme rocket (daily +2.5% compounding -> ~500x)
    syms.append("ROCKET")
    bars_map["ROCKET"] = _trend_bars(days, start_price=50.0, daily_growth=0.025, wiggle=0.003)

    res = scan(syms, bars_map, spy, {}, [], [], {}, None, as_of=as_of, params=ScanParams(top_n=0))
    by = {c.symbol: c for c in res.candidates}
    # Without 1% winsorization, STK103 (top normal stock) would get crushed to Z ~ 0.1.
    # With 1% winsorization, STK103 preserves strong positive separation (> 1.4).
    assert by["STK103"].z_126d is not None and by["STK103"].z_126d > 1.4
    assert by["STK000"].z_126d is not None and by["STK000"].z_126d < -1.4


def test_earnings_blackout_blocks_pullback_ready_and_coverage_never_fakes_clear():
    days = _trading_days(280)
    spy = _flat_spy(days)
    as_of = days[-1]
    pb = _trend_bars(
        days, daily_growth=0.0042, wiggle=0.008, pullback_drop_pct=3.0, pullback_volume=650_000.0
    )
    other = _trend_bars(days, daily_growth=0.0005, wiggle=0.005)
    tags = {"A": SymbolTags("XLK", (), "XLK", (), True, False, True, ("XLK",))}
    soon = (date.fromisoformat(as_of) + timedelta(days=5)).isoformat()

    blackout_res = scan(
        ["A", "B"],
        {"A": pb, "B": other},
        spy,
        tags,
        ["XLK"],
        [],
        {"A": [soon]},
        _coverage(as_of, end_days=21),
        as_of=as_of,
    )
    cand_a = next(c for c in blackout_res.candidates if c.symbol == "A")
    assert cand_a.earnings_status == "blackout"
    assert cand_a.pullback_ready is False
    assert "earnings_blackout" in cand_a.pullback_reasons

    hist_res = scan(
        ["A", "B"],
        {"A": pb, "B": other},
        spy,
        tags,
        ["XLK"],
        [],
        {},
        _coverage(as_of, start_offset=2, end_days=23),
        as_of=as_of,
    )
    cand_a_hist = next(c for c in hist_res.candidates if c.symbol == "A")
    assert cand_a_hist.earnings_status == "unknown"
    assert any("未完整覆盖回避窗口" in w for w in hist_res.warnings)


def test_point_in_time_truncation_prevents_lookahead():
    days = _trading_days(300)
    as_of = days[279]
    spy_pre = _flat_spy(days[:280])
    spy_full = spy_pre + [Bar(d, 900.0, 910.0, 890.0, 905.0, 90_000_000.0) for d in days[280:]]
    a_pre = _trend_bars(
        days[:280],
        daily_growth=0.0035,
        wiggle=0.002,
        pullback_drop_pct=4.0,
        pullback_volume=650_000.0,
    )
    a_full = a_pre + [Bar(d, 5.0, 6.0, 4.0, 4.5, 99_000_000.0) for d in days[280:]]
    b_pre = _trend_bars(days[:280], daily_growth=0.001, wiggle=0.004)
    b_full = b_pre + [Bar(d, 999.0, 1000.0, 990.0, 995.0, 99_000_000.0) for d in days[280:]]
    cov = _coverage(as_of, end_days=21)

    r1 = scan(["A", "B"], {"A": a_pre, "B": b_pre}, spy_pre, {}, [], [], {}, cov, as_of=as_of)
    r2 = scan(["A", "B"], {"A": a_full, "B": b_full}, spy_full, {}, [], [], {}, cov, as_of=as_of)
    assert r1 == r2
    assert len(r1.candidates) == 2


def test_missing_volume_low_liquidity_duplicate_dates_and_invalid_params():
    days = _trading_days(260)
    spy = _flat_spy(days)
    good = _trend_bars(days, daily_growth=0.003)
    last = good[-1]
    no_vol = [*good[:-1], Bar(last.date, last.open, last.high, last.low, last.close, None)]
    illiquid = _trend_bars(days, base_volume=1_000.0)

    res = scan(
        ["GOOD", "NOVOL", "ILLIQ"],
        {"GOOD": good, "NOVOL": no_vol, "ILLIQ": illiquid},
        spy,
        {},
        [],
        [],
        {},
        None,
    )
    assert [c.symbol for c in res.candidates] == ["GOOD"]

    with pytest.raises(ValueError, match="duplicate bar date"):
        scan(["DUP"], {"DUP": [*good, good[-1]]}, spy, {}, [], [], {}, None)

    with pytest.raises(ValueError):
        scan([], {}, [], {}, [], [], {}, None, params=ScanParams(w_63=-0.1))
    with pytest.raises(ValueError):
        scan([], {}, [], {}, [], [], {}, None, params=ScanParams(w_63=0.0, w_126=0.0, w_252=0.0))
    with pytest.raises(ValueError):
        scan([], {}, [], {}, [], [], {}, None, params=ScanParams(strong_xl_top_k=0))
    with pytest.raises(ValueError):
        scan([], {}, [], {}, [], [], {}, None, params=ScanParams(top_n=-1))


def test_nan_inf_zero_and_negative_bars_never_poison_live_or_historical_ranks():
    """Early NaN/Inf/zero close or bad volume must not poison pref_dv, EMA, or historical parity."""
    days = _trading_days(280)
    spy = _flat_spy(days)
    as_of = days[-1]

    clean_a = _trend_bars(days, daily_growth=0.004, wiggle=0.006)
    clean_b = _trend_bars(days, daily_growth=0.001, wiggle=0.006)
    # 1. Early NaN close + illiquid tail -> must be excluded in BOTH live scan and historical day
    illiq_tail = _trend_bars(days[1:], daily_growth=0.006, wiggle=0.005, base_volume=100.0)
    illiq_nan = [Bar(days[0], math.nan, 50.0, 50.0, math.nan, 1_000_000.0), *illiq_tail]
    # 2. Early NaN close + liquid tail -> EMA becomes NaN, must NOT leak into Candidate
    corr_nan = [Bar(days[0], math.nan, 50.0, 50.0, math.nan, 1_000_000.0), *clean_a[1:]]
    # 3. Inf close at index 0 -> rejected consistently
    corr_inf = [Bar(days[0], math.inf, 50.0, 50.0, math.inf, 1_000_000.0), *clean_a[1:]]
    # 4. Zero / negative close inside 252-day window -> rejected consistently
    zero_close = [*clean_a[:-10], Bar(days[-10], 0.0, 1.0, 0.0, 0.0, 1_000_000.0), *clean_a[-9:]]
    neg_close = [*clean_a[:-10], Bar(days[-10], -5.0, 1.0, -5.0, -5.0, 1_000_000.0), *clean_a[-9:]]
    # 5. NaN / negative volume inside trailing 20 days (at -10 so active on as_of, -1d, and -5d)
    nan_vol = [
        *clean_a[:-10],
        Bar(
            days[-10],
            clean_a[-10].close,
            clean_a[-10].high,
            clean_a[-10].low,
            clean_a[-10].close,
            math.nan,
        ),
        *clean_a[-9:],
    ]
    neg_vol = [
        *clean_a[:-10],
        Bar(
            days[-10],
            clean_a[-10].close,
            clean_a[-10].high,
            clean_a[-10].low,
            clean_a[-10].close,
            -50.0,
        ),
        *clean_a[-9:],
    ]

    bars_map = {
        "CLEAN_A": clean_a,
        "CLEAN_B": clean_b,
        "ILLIQ_NAN": illiq_nan,
        "CORR_NAN": corr_nan,
        "CORR_INF": corr_inf,
        "ZERO_C": zero_close,
        "NEG_C": neg_close,
        "NAN_VOL": nan_vol,
        "NEG_VOL": neg_vol,
    }
    res = scan(list(bars_map), bars_map, spy, {}, [], [], {}, None, as_of=as_of)
    assert [c.symbol for c in res.candidates] == ["CLEAN_A", "CLEAN_B"]
    for c in res.candidates:
        assert math.isfinite(c.ema10) and math.isfinite(c.ema50) and math.isfinite(c.ma200)
        assert math.isfinite(c.score) and math.isfinite(c.ema_gap_pct)
        # Historical ranks must also have only CLEAN_A / CLEAN_B (so CLEAN_A stayed #1 -> delta 0)
        assert c.rank_change_1d == 0 and c.rank_change_5d == 0

    prev_1d = scan(list(bars_map), bars_map, spy, {}, [], [], {}, None, as_of=days[-2])
    assert [c.symbol for c in prev_1d.candidates] == ["CLEAN_A", "CLEAN_B"]


def test_build_universe_and_empty_benchmark():
    assert build_universe(["NVDA", "BRK-B", "NVDA"], {"AIDC": ("CRWV", "NVDA")}) == (
        "NVDA",
        "BRK-B",
        "CRWV",
    )
    res = scan(["NVDA"], {}, [], {}, [], [], {}, None)
    assert res.as_of is None and res.candidates == () and any("SPY" in w for w in res.warnings)


def test_featured_picks_prefer_strong_xl_and_detect_new_entry_and_broken_trend():
    days = _trading_days(280)
    spy = _flat_spy(days)
    as_of = days[-1]
    cov = _coverage(as_of, end_days=21)

    pb_non_xl_top = _trend_bars(
        days, daily_growth=0.0052, wiggle=0.008, pullback_drop_pct=3.0, pullback_volume=650_000.0
    )
    pb_strong_xl = _trend_bars(
        days, daily_growth=0.0044, wiggle=0.008, pullback_drop_pct=3.0, pullback_volume=650_000.0
    )
    pb_non_xl_low = _trend_bars(
        days, daily_growth=0.0038, wiggle=0.008, pullback_drop_pct=3.0, pullback_volume=650_000.0
    )
    broken_base = _trend_bars(days[:270], daily_growth=0.0040, wiggle=0.008)
    last_close = broken_base[-1].close
    broken_tail = [
        Bar(
            d,
            last_close * (1 - 0.025 * (i + 1)),
            last_close * (1 - 0.025 * (i + 1)) + 0.2,
            last_close * (1 - 0.025 * (i + 1)) - 0.2,
            last_close * (1 - 0.025 * (i + 1)),
            1_000_000.0,
        )
        for i, d in enumerate(days[270:])
    ]
    broken = broken_base + broken_tail
    # Fresh top-2 entrant: tracks just below PB_XL until the final bar, then jumps past it.
    surge_base = _trend_bars(days[:-1], daily_growth=0.00435, wiggle=0.008)
    surge_c = surge_base[-1].close * 1.10
    surge = [
        *surge_base,
        Bar(days[-1], surge_c, surge_c + 0.2, surge_c - 0.2, surge_c, 1_000_000.0),
    ]

    tags = {
        "PB_TOP": SymbolTags("XLF", (), None, (), False, False, False, ()),
        "PB_XL": SymbolTags("XLK", (), "XLK", (), True, False, True, ("XLK",)),
        "PB_LOW": SymbolTags("XLF", (), None, (), False, False, False, ()),
        "BROKEN": SymbolTags("XLV", (), None, (), False, False, False, ()),
        "SURGE": SymbolTags("XLK", (), "XLK", (), True, False, True, ("XLK",)),
    }
    res = scan(
        symbols=list(tags),
        bars_by_symbol={
            "PB_TOP": pb_non_xl_top,
            "PB_XL": pb_strong_xl,
            "PB_LOW": pb_non_xl_low,
            "BROKEN": broken,
            "SURGE": surge,
        },
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["XLK"],
        strong_themes=[],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(streak_top_n=2, pick_top_pool=10, pick_count=2),
    )
    by_sym = {c.symbol: c for c in res.candidates}
    assert by_sym["BROKEN"].trend_state == "破位"
    assert res.coverage.broken_count == 1
    assert [c.symbol for c in res.featured_picks] == ["PB_XL", "PB_TOP"]
    assert by_sym["PB_XL"].featured_rank == 1 and by_sym["PB_TOP"].featured_rank == 2
    assert by_sym["PB_LOW"].is_featured is False
    assert by_sym["SURGE"].rank <= 2
    assert by_sym["SURGE"].streak_days == 1 and by_sym["SURGE"].is_new_entry is True
    assert by_sym["SURGE"].rank_change_1d is not None and by_sym["SURGE"].rank_change_1d > 0


def test_alignment_guardrail_falls_back_on_partial_latest_and_respects_explicit_as_of():
    """Default scan falls back to latest >=80% aligned session; explicit as_of never shifts."""
    days = _trading_days(280)
    spy = _flat_spy(days)
    syms = [f"S{i:02d}" for i in range(10)]
    bars_map: dict[str, list[Bar]] = {}
    # S00 aligned through days[-1]; S01..S08 aligned through days[-2] (9/10 = 90% on days[-2]);
    # S09 missing entirely.
    bars_map["S00"] = _trend_bars(days, daily_growth=0.0040, wiggle=0.005)
    for i in range(1, 9):
        bars_map[f"S{i:02d}"] = _trend_bars(
            days[:-1], daily_growth=0.001 + i * 0.0003, wiggle=0.005
        )
    bars_map["S09"] = []

    res = scan(syms, bars_map, spy, {}, [], [], {}, None, as_of=None)
    assert res.as_of == days[-2]
    assert len(res.candidates) == 9
    assert res.coverage.evaluated_count == 9
    assert any(
        days[-1] in w
        and days[-2] in w
        and "1/10" in w
        and "9/10" in w
        and "make refresh-spx SOURCE=longbridge" in w
        for w in res.warnings
    )

    # Explicit as_of=days[-1] MUST stay on days[-1] and emit a low-coverage warning.
    explicit = scan(syms, bars_map, spy, {}, [], [], {}, None, as_of=days[-1])
    assert explicit.as_of == days[-1]
    assert [c.symbol for c in explicit.candidates] == ["S00"]
    assert any(
        days[-1] in w and "1/10" in w and "低于 80%" in w and "已自动回退" not in w
        for w in explicit.warnings
    )

    # When no recent day reaches 80% (only 2/10 aligned everywhere), stay on latest + warn.
    sparse_map = {
        "S00": bars_map["S00"],
        "S01": _trend_bars(days, daily_growth=0.002, wiggle=0.005),
    }
    sparse = scan(syms, sparse_map, spy, {}, [], [], {}, None, as_of=None)
    assert sparse.as_of == days[-1]
    assert len(sparse.candidates) == 2
    assert any("2/10" in w and "低于 80%" in w and "已自动回退" not in w for w in sparse.warnings)

    # Corrupted NaN/non-positive close on days[-1] must NOT count as aligned.
    bad_latest = {
        **bars_map,
        "S01": [
            *bars_map["S01"],
            Bar(days[-1], math.nan, 100.0, 99.0, math.nan, 1_000_000.0),
        ],
        "S02": [
            *bars_map["S02"],
            Bar(days[-1], 0.0, 1.0, 0.0, 0.0, 1_000_000.0),
        ],
    }
    resolved = resolve_aligned_as_of(syms, bad_latest, spy, as_of=None)
    assert resolved.fell_back is True and resolved.as_of == days[-2]
    assert (
        resolved.aligned_count == 9 and resolved.warning is not None and "1/10" in resolved.warning
    )

    with pytest.raises(ValueError, match="min_coverage"):
        resolve_aligned_as_of(syms, bars_map, spy, min_coverage=0.0)
    with pytest.raises(ValueError, match="lookback_days"):
        resolve_aligned_as_of(syms, bars_map, spy, lookback_days=0)
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        resolve_aligned_as_of(syms, bars_map, spy, as_of="2026-1-1")


def _range_bars(
    days: list[str],
    *,
    start_price: float = 100.0,
    daily_growth: float = 0.0025,
    wiggle: float = 0.004,
    range_pct: float = 4.0,
    base_volume: float = 1_000_000.0,
) -> list[Bar]:
    """Synthetic bars where each day has exact `(high / low - 1) * 100 == range_pct`."""
    bars: list[Bar] = []
    price = start_price
    ratio = 1.0 + range_pct / 100.0
    half_factor = math.sqrt(ratio)
    for i, day in enumerate(days):
        sign = 1.0 if i % 2 == 0 else -1.0
        price = price * (1.0 + daily_growth + sign * wiggle)
        low = price / half_factor
        high = low * ratio
        bars.append(Bar(day, price, high, low, price, base_volume))
    return bars


def test_adr20_pct_hand_calc_split_invariance_and_invalid_bars():
    days = _trading_days(25)
    # Insufficient bars (< 20) -> None.
    assert adr20_pct(_range_bars(days[:19], range_pct=4.0)) is None

    # Exact hand calculation: alternating 2% and 6% (H/L - 1) over trailing 20 bars -> 4.0%.
    mixed: list[Bar] = [Bar(days[i], 100.0, 100.0, 100.0, 100.0, 1e6) for i in range(5)]
    for idx, day in enumerate(days[5:]):
        r = 1.02 if idx % 2 == 0 else 1.06
        mixed.append(Bar(day, 100.0, 100.0 * r, 100.0, 101.0, 1e6))
    val = adr20_pct(mixed)
    assert val == pytest.approx(4.0, abs=1e-12)

    # Split invariance: scaling all OHLC by 4.0 or 0.25 leaves ADR20% invariant.
    for scale in (4.0, 0.25):
        scaled = [
            Bar(b.date, b.open * scale, b.high * scale, b.low * scale, b.close * scale, b.volume)
            for b in mixed
        ]
        assert adr20_pct(scaled) == pytest.approx(val, rel=1e-12)

    # Flat bars (high == low) -> exact 0.0.
    flat = [Bar(d, 50.0, 50.0, 50.0, 50.0, 1e6) for d in days[:20]]
    assert adr20_pct(flat) == 0.0

    # Bad bar BEFORE trailing 20 does not affect ADR20%.
    early_bad = [Bar(days[0], 100.0, 90.0, 110.0, 100.0, 1e6), *mixed[1:]]
    assert adr20_pct(early_bad) == pytest.approx(val, abs=1e-12)

    # Bad bar INSIDE trailing 20 (inverted H<L, low<=0, NaN, Inf) -> None.
    for bad in (
        Bar(days[-1], 100.0, 99.0, 101.0, 100.0, 1e6),
        Bar(days[-1], 100.0, 101.0, 0.0, 100.0, 1e6),
        Bar(days[-1], 100.0, 101.0, -1.0, 100.0, 1e6),
        Bar(days[-1], 100.0, math.nan, 99.0, 100.0, 1e6),
        Bar(days[-1], 100.0, math.inf, 99.0, 100.0, 1e6),
    ):
        assert adr20_pct([*mixed[:-1], bad]) is None

    with pytest.raises(ValueError):
        adr20_pct(mixed, window=0)


def test_atr14_pct_hand_calc_split_invariance_warmup_and_invalid_bars():
    days = _trading_days(300)
    # Insufficient bars (< 15) -> None.
    assert atr14_pct(_range_bars(days[:14], range_pct=3.0)) is None

    # Exact 15-bar SMA seed hand calculation including an overnight gap TR.
    bars_15 = [Bar(days[0], 100.0, 101.0, 99.0, 100.0, 1e6)]
    for i in range(1, 14):
        bars_15.append(Bar(days[i], 100.0, 102.0, 98.0, 100.0, 1e6))  # TR = 4.0
    # Final bar gaps up from prev_close=100 to [105, 108], close=106 -> TR = max(3, 8, 5) = 8.0.
    bars_15.append(Bar(days[14], 105.0, 108.0, 105.0, 106.0, 1e6))
    expected_atr_15 = (13 * 4.0 + 8.0) / 14.0
    expected_pct_15 = (expected_atr_15 / 106.0) * 100.0
    assert atr14_pct(bars_15) == pytest.approx(expected_pct_15, rel=1e-12)

    # Exact 16-bar first Wilder smoothing step: TR_15 = max(4, |110-106|, |106-106|) = 4.0.
    bars_16 = [*bars_15, Bar(days[15], 107.0, 110.0, 106.0, 108.0, 1e6)]
    expected_atr_16 = (expected_atr_15 * 13.0 + 4.0) / 14.0
    assert atr14_pct(bars_16) == pytest.approx((expected_atr_16 / 108.0) * 100.0, rel=1e-12)

    # Split invariance on full 300-bar series.
    full = _range_bars(days, start_price=80.0, daily_growth=0.002, wiggle=0.006, range_pct=4.5)
    base_atr = atr14_pct(full)
    assert base_atr is not None and base_atr > 0.0
    for scale in (3.0, 0.5):
        scaled = [
            Bar(b.date, b.open * scale, b.high * scale, b.low * scale, b.close * scale, b.volume)
            for b in full
        ]
        assert atr14_pct(scaled) == pytest.approx(base_atr, rel=1e-12)

    # Bounded warmup window (141 bars): 253 bars and 300 bars give bit-for-bit identical atr14_pct.
    assert atr14_pct(full[-253:]) == base_atr
    assert atr14_pct(full[-ATR_WARMUP_BARS:]) == base_atr

    # Corrupted bar at index 0 (older than 141 bars) leaves atr14_pct bit-for-bit unchanged.
    old_bad = [Bar(days[0], 100.0, math.nan, -1.0, math.nan, 1e6), *full[1:]]
    assert atr14_pct(old_bad) == base_atr

    # Corrupted bar INSIDE trailing 141 bars -> None.
    for offset in (1, ATR_WARMUP_BARS):
        idx = len(full) - offset
        for bad_bar in (
            Bar(full[idx].date, 100.0, 99.0, 101.0, 100.0, 1e6),
            Bar(full[idx].date, 100.0, 101.0, 0.0, 100.0, 1e6),
            Bar(full[idx].date, 100.0, 101.0, 99.0, 0.0, 1e6),
            Bar(full[idx].date, 100.0, math.nan, 99.0, 100.0, 1e6),
        ):
            corrupted = [*full[:idx], bad_bar, *full[idx + 1 :]]
            assert atr14_pct(corrupted) is None


def test_swing_preset_filtering_v4_zero_drift_and_point_in_time_adr_atr():
    """Synthetic pool (STOCK_SWING, STOCK_LEAD, SECTOR_A): verify v4 zero-drift, post-ranking
    min_adr20_pct filtering, high-ATR swing preset isolation, and strict point-in-time safety."""
    days = _trading_days(290)
    as_of = days[279]
    spy_pre = _flat_spy(days[:280])
    cov = _coverage(as_of, end_days=21)

    # STOCK_LEAD: highest v4 score, high liquidity ($90M+), strong SECTOR_A, low ADR (~1.8%).
    stock_lead = _range_bars(
        days[:280],
        start_price=90.0,
        daily_growth=0.0045,
        wiggle=0.003,
        range_pct=1.8,
        base_volume=1_200_000.0,
    )
    # STOCK_SWING: strong trend, high liquidity ($90M+), strong theme THEME_A, high ADR (~5.0%).
    stock_swing = _range_bars(
        days[:280],
        start_price=80.0,
        daily_growth=0.0038,
        wiggle=0.006,
        range_pct=5.0,
        base_volume=1_200_000.0,
    )
    # STOCK_WEAK_SEC: high ADR (~5.2%) & high liquidity, but NOT in strong sector/theme.
    stock_weak_sec = _range_bars(
        days[:280],
        start_price=80.0,
        daily_growth=0.0030,
        wiggle=0.006,
        range_pct=5.2,
        base_volume=1_200_000.0,
    )
    # STOCK_ILLIQ: high ADR (~5.5%) & strong SECTOR_A, but ADV ~$25M (< $50M swing preset).
    stock_illiq = _range_bars(
        days[:280],
        start_price=50.0,
        daily_growth=0.0032,
        wiggle=0.006,
        range_pct=5.5,
        base_volume=350_000.0,
    )
    # STOCK_BAD_ADR: valid closes/highs for v4, but corrupted low=0 on last bar -> adr20_pct=None.
    bad_base = _range_bars(
        days[:280],
        start_price=80.0,
        daily_growth=0.0020,
        wiggle=0.005,
        range_pct=4.2,
        base_volume=1_200_000.0,
    )
    last_bad = bad_base[-1]
    stock_bad_adr = [
        *bad_base[:-1],
        Bar(last_bad.date, last_bad.open, last_bad.high, 0.0, last_bad.close, last_bad.volume),
    ]

    syms = ["STOCK_LEAD", "STOCK_SWING", "STOCK_WEAK_SEC", "STOCK_ILLIQ", "STOCK_BAD_ADR"]
    bars_map = {
        "STOCK_LEAD": stock_lead,
        "STOCK_SWING": stock_swing,
        "STOCK_WEAK_SEC": stock_weak_sec,
        "STOCK_ILLIQ": stock_illiq,
        "STOCK_BAD_ADR": stock_bad_adr,
    }
    tags = {
        "STOCK_LEAD": SymbolTags("SECTOR_A", (), "SECTOR_A", (), True, False, True, ("SECTOR_A",)),
        "STOCK_SWING": SymbolTags(
            "SECTOR_B", ("THEME_A",), None, ("THEME_A",), False, True, True, ("THEME_A",)
        ),
        "STOCK_WEAK_SEC": SymbolTags("SECTOR_B", (), None, (), False, False, False, ()),
        "STOCK_ILLIQ": SymbolTags("SECTOR_A", (), "SECTOR_A", (), True, False, True, ("SECTOR_A",)),
        "STOCK_BAD_ADR": SymbolTags(
            "SECTOR_A", (), "SECTOR_A", (), True, False, True, ("SECTOR_A",)
        ),
    }

    # 1. Default min_adr20_pct=0.0: ALL 5 stocks remain, including STOCK_BAD_ADR (adr/atr=None).
    default_res = scan(
        syms,
        bars_map,
        spy_pre,
        tags,
        strong_xl=["SECTOR_A"],
        strong_themes=["THEME_A"],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(sector_scope="all", min_adr20_pct=0.0, top_n=100),
    )
    assert [c.symbol for c in default_res.candidates] == [
        "STOCK_LEAD",
        "STOCK_SWING",
        "STOCK_ILLIQ",
        "STOCK_WEAK_SEC",
        "STOCK_BAD_ADR",
    ]
    by_default = {c.symbol: c for c in default_res.candidates}
    assert by_default["STOCK_LEAD"].adr20_pct == pytest.approx(1.8, abs=1e-9)
    assert by_default["STOCK_SWING"].adr20_pct == pytest.approx(5.0, abs=1e-9)
    assert by_default["STOCK_SWING"].atr14_pct is not None
    assert by_default["STOCK_SWING"].atr14_pct > 3.5
    assert by_default["STOCK_BAD_ADR"].adr20_pct is None
    assert by_default["STOCK_BAD_ADR"].atr14_pct is None

    # 2. Post-ranking min_adr20_pct=3.5: excludes low-ADR & None-ADR, keeps exact v4 rank & score!
    adr_only = scan(
        syms,
        bars_map,
        spy_pre,
        tags,
        strong_xl=["SECTOR_A"],
        strong_themes=["THEME_A"],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(sector_scope="all", min_adr20_pct=3.5, top_n=100),
    )
    assert [c.symbol for c in adr_only.candidates] == [
        "STOCK_SWING",
        "STOCK_ILLIQ",
        "STOCK_WEAK_SEC",
    ]
    for cand in adr_only.candidates:
        assert cand == by_default[cand.symbol]

    # 3. High-ATR swing preset: strong_any + ADV >= $50M + ADR20% >= 3.5 -> isolates STOCK_SWING.
    swing_res = scan(
        syms,
        bars_map,
        spy_pre,
        tags,
        strong_xl=["SECTOR_A"],
        strong_themes=["THEME_A"],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(
            sector_scope="strong_any",
            min_avg_dollar_volume=50_000_000.0,
            min_adr20_pct=3.5,
            top_n=100,
        ),
    )
    assert [c.symbol for c in swing_res.candidates] == ["STOCK_SWING"]
    assert swing_res.candidates[0].adr20_pct == pytest.approx(5.0, abs=1e-9)
    assert swing_res.candidates[0].in_strong_sector is True

    # 4. Point-in-time truncation: extreme future bars after as_of must not alter adr/atr/results.
    future_days = days[280:]
    spy_full = spy_pre + [Bar(d, 900.0, 999.0, 800.0, 950.0, 9e7) for d in future_days]
    bars_full = {
        sym: bars + [Bar(d, 50.0, 200.0, 10.0, 120.0, 9e7) for d in future_days]
        for sym, bars in bars_map.items()
    }
    after = scan(
        syms,
        bars_full,
        spy_full,
        tags,
        strong_xl=["SECTOR_A"],
        strong_themes=["THEME_A"],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(sector_scope="all", min_adr20_pct=0.0, top_n=100),
    )
    assert after == default_res

    # 5. Parameter range validation for min_adr20_pct.
    for bad_adr in (-0.01, 50.01, math.nan, math.inf, -math.inf):
        with pytest.raises(ValueError):
            scan([], {}, [], {}, [], [], {}, None, params=ScanParams(min_adr20_pct=bad_adr))
