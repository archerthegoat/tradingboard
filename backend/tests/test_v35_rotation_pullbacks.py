"""Comprehensive v3.5 tests for `tb.rotation_pullbacks/1` (causality, gates, routing, CLI/API)."""

from __future__ import annotations

import ast
import json
import math
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.cli import main as cli_main
from app.cli import schemas as cli_schemas
from app.cli import snapshots as cli_snapshots
from app.cli.contracts import COMMAND_LIST, get_contract
from app.data import store
from app.db import connect, init_db
from app.domain import resilience
from app.domain import rotation_pullbacks as rp
from app.domain.bars import Bar
from app.domain.rrg import quadrant
from app.main import app
from app.screens import memo
from app.screens.rotation_pullbacks import read_rotation_pullbacks_screen
from tests.test_downstream_contract import _assert_valid_against_schema

REPO_ROOT = Path(__file__).resolve().parents[2]
DOMAIN_FILE = REPO_ROOT / "backend" / "app" / "domain" / "rotation_pullbacks.py"
NOW = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)


def _trading_days(count: int, end_day: str = "2026-12-18") -> list[str]:
    """Generate `count` ascending Mon..Fri ISO dates ending on `end_day`."""
    cur = date.fromisoformat(end_day)
    out: list[str] = []
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    out.reverse()
    return out


def _bars_from_closes(
    days: list[str],
    closes: list[float],
    *,
    volume: float = 1_000_000.0,
    spread_pct: float = 0.008,
    volumes: list[float] | None = None,
) -> list[Bar]:
    out: list[Bar] = []
    for idx, (day, close) in enumerate(zip(days, closes, strict=True)):
        vol = volumes[idx] if volumes is not None else volume
        out.append(
            Bar(
                date=day,
                open=round(close * 0.998, 4),
                high=round(close * (1.0 + spread_pct), 4),
                low=round(close * (1.0 - spread_pct), 4),
                close=round(close, 4),
                volume=vol,
            )
        )
    return out


def _exp_series(start: float, rate: float, n: int) -> list[float]:
    return [start * ((1.0 + rate) ** i) for i in range(n)]


def _make_leader_pullback_bars(days: list[str]) -> list[Bar]:
    """Steady uptrend pulling back ~-5.8% from H20 (~-1.6 ATR) onto EMA20 with drying volume."""
    n = len(days)
    # Stronger prior leg so 1M excess return stays solidly > 0 even after a healthy -5.8% cool-off.
    closes = _exp_series(100.0, 0.0055, n - 5)
    peak = closes[-1]
    pullback_path = [peak * f for f in (0.986, 0.974, 0.963, 0.954, 0.946)]
    closes.extend(pullback_path)
    vols = [2_000_000.0] * (n - 3) + [1_400_000.0, 1_300_000.0, 1_200_000.0]
    bars = _bars_from_closes(days, closes, volumes=vols, spread_pct=0.018)
    peak_idx = n - 6
    p = bars[peak_idx]
    bars[peak_idx] = Bar(p.date, p.open, round(peak * 1.005, 4), p.low, p.close, p.volume)
    return bars


def _make_mid_reclaim_bars(days: list[str]) -> list[Bar]:
    """Core midcap pulling back near SMA50, dipping under EMA20, then reclaiming on final bar."""
    n = len(days)
    # Strong uptrend so SMA50 rises and 1M relative stays positive after pullback.
    closes = _exp_series(80.0, 0.0052, n - 10)
    peak = closes[-1]
    tail = [
        peak * 0.992,
        peak * 0.980,
        peak * 0.970,
        peak * 0.960,
        peak * 0.952,
        peak * 0.946,
        peak * 0.942,
        peak * 0.938,
        peak * 0.935,
        peak * 0.958,  # reclaims EMA20 while staying ~-4.2%..-5% below H20
    ]
    closes.extend(tail)
    vols = [1_800_000.0] * (n - 3) + [1_200_000.0, 1_100_000.0, 1_050_000.0]
    bars = _bars_from_closes(days, closes, volumes=vols, spread_pct=0.016)
    closes_only = [b.close for b in bars]
    ema_vals = []
    alpha = 2.0 / 21.0
    for c in closes_only:
        ema_vals.append(c if not ema_vals else alpha * c + (1.0 - alpha) * ema_vals[-1])
    prev_b = bars[-2]
    last_b = bars[-1]
    assert prev_b.close < ema_vals[-2]
    reclaim_close = round(ema_vals[-1] * 1.003, 4)
    bars[-1] = Bar(
        last_b.date,
        round(ema_vals[-1] * 0.995, 4),
        round(reclaim_close * 1.005, 4),
        round(ema_vals[-1] * 0.992, 4),
        reclaim_close,
        last_b.volume,
    )
    h20 = max(b.high for b in bars[-20:])
    assert -12.0 <= (bars[-1].close / h20 - 1.0) * 100.0 <= -2.5
    return bars


def _make_overheated_bars(days: list[str]) -> list[Bar]:
    """Leader surging far above EMA20 (~+11%) and near H20 (~-0.8%)."""
    n = len(days)
    closes = _exp_series(100.0, 0.002, n - 12)
    base = closes[-1]
    surge = [base * (1.016**i) for i in range(1, 12)] + [base * (1.016**11) * 0.992]
    closes.extend(surge)
    bars = _bars_from_closes(days, closes, volume=2_000_000.0, spread_pct=0.005)
    h20 = max(b.high for b in bars[-20:])
    assert (bars[-1].close / h20 - 1.0) * 100.0 > -2.5
    return bars


def _make_broken_trend_bars(days: list[str]) -> list[Bar]:
    """Stock cleanly below falling SMA50."""
    n = len(days)
    closes = _exp_series(120.0, 0.001, n - 45)
    top = closes[-1]
    closes.extend([top * ((1.0 - 0.005) ** i) for i in range(1, 46)])
    return _bars_from_closes(days, closes, volume=2_000_000.0, spread_pct=0.01)


def _make_earnings_gap_bars(days: list[str]) -> list[Bar]:
    """Leader with a >=15% gap within the last 10 sessions."""
    bars = _make_leader_pullback_bars(days)
    idx = len(bars) - 7
    prev_c = bars[idx - 1].close
    gap_open = round(prev_c * 1.18, 4)
    old = bars[idx]
    bars[idx] = Bar(old.date, gap_open, round(gap_open * 1.01, 4), old.low, old.close, old.volume)
    return bars


def _make_deep_breakdown_bars(days: list[str]) -> list[Bar]:
    """Stock >15% below H20 yet still slightly above SMA50 so it hits `deep_breakdown`."""
    n = len(days)
    closes = _exp_series(100.0, 0.002, n - 18)
    base = closes[-1]
    # Spike +25% over 12 bars so SMA50 stays far below, then plunge -18% from H20 in 6 bars.
    closes.extend([base * (1.022**i) for i in range(1, 13)])
    spike_peak = closes[-1]
    closes.extend([spike_peak * f for f in (0.97, 0.94, 0.91, 0.88, 0.85, 0.82)])
    bars = _bars_from_closes(days, closes, volume=2_000_000.0, spread_pct=0.008)
    # Keep 1d move < 15% so event_gap doesn't fire first.
    return bars


def _make_strong_sector_bars(
    days: list[str], spy_bars: list[Bar], *, rate: float = 0.004
) -> list[Bar]:
    closes = [b.close * ((1.0 + rate) ** i) for i, b in enumerate(spy_bars)]
    return _bars_from_closes(days, closes, volume=5_000_000.0, spread_pct=0.006)


def test_domain_module_is_pure_stdlib_only() -> None:
    tree = ast.parse(DOMAIN_FILE.read_text(encoding="utf-8"))
    allowed_stdlib = set(sys.stdlib_module_names)
    banned_third_party = {"numpy", "pandas", "scipy", "fastapi", "pydantic", "sqlite3", "httpx"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                assert root not in banned_third_party
                assert root in allowed_stdlib
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            root = mod.split(".", 1)[0]
            assert root not in banned_third_party
            if root == "app":
                assert mod.startswith("app.domain.")
            else:
                assert root in allowed_stdlib
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in {"open", "print", "eval", "exec", "__import__", "input"}
        else:
            pass


def test_memo_pins_rotation_pullbacks_prefix() -> None:
    assert "rotation-pullbacks:v1:" in memo._PINNED_CORE_PREFIXES


def test_midweek_causal_rrg_and_future_shock_invariance() -> None:
    # End on Friday 2026-12-18; cut on Wednesday 2026-12-16 (partial week).
    days = _trading_days(260, end_day="2026-12-18")
    wed = "2026-12-16"
    assert date.fromisoformat(wed).weekday() == 2
    assert wed in days

    spy_clean = _bars_from_closes(days, _exp_series(400.0, 0.0005, len(days)), volume=10_000_000.0)
    sec_clean = _make_strong_sector_bars(days, spy_clean, rate=0.0025)
    # Truncated to Wednesday vs full week with 10x Thu/Fri shock.
    spy_trunc = [b for b in spy_clean if b.date <= wed]
    sec_trunc = [b for b in sec_clean if b.date <= wed]

    spy_shock = [
        Bar(b.date, b.open * 10, b.high * 10, b.low * 10, b.close * 10, (b.volume or 0) * 10)
        if b.date > wed
        else b
        for b in spy_clean
    ]
    sec_shock = [
        Bar(b.date, b.open * 10, b.high * 10, b.low * 10, b.close * 10, (b.volume or 0) * 10)
        if b.date > wed
        else b
        for b in sec_clean
    ]

    pts_trunc = rp.causal_weekly_rrg(sec_trunc, spy_trunc, wed)
    pts_shock = rp.causal_weekly_rrg(sec_shock, spy_shock, wed)
    assert pts_trunc == pts_shock
    # Partial Monday-start week 2026-12-14 IS included causally!
    assert pts_trunc[-1].date == "2026-12-14"

    # Full Layer 1 + Layer 2 shock invariance.
    stk_clean = _make_leader_pullback_bars(days)
    stk_trunc = [b for b in stk_clean if b.date <= wed]
    stk_shock = [
        Bar(b.date, b.open * 10, b.high * 10, b.low * 10, b.close * 10, (b.volume or 0) * 10)
        if b.date > wed
        else b
        for b in stk_clean
    ]
    l1_trunc = rp.evaluate_layer1_sectors(
        [
            rp.SectorInput(
                symbol="IGV",
                label="软件",
                group="themes",
                bars=sec_trunc,
                is_custom_basket=False,
                bar_coverage_ratio=1.0,
                is_local_hype=False,
                hype_share_1w=0.12,
                breadth_ema20_pct=65.0,
                large_net_5d=100.0,
                flow_regime="sustained_inflow",
            )
        ],
        spy_trunc,
        wed,
    )
    l1_shock = rp.evaluate_layer1_sectors(
        [
            rp.SectorInput(
                symbol="IGV",
                label="软件",
                group="themes",
                bars=sec_shock,
                is_custom_basket=False,
                bar_coverage_ratio=1.0,
                is_local_hype=False,
                hype_share_1w=0.12,
                breadth_ema20_pct=65.0,
                large_net_5d=100.0,
                flow_regime="sustained_inflow",
            )
        ],
        spy_shock,
        wed,
    )
    assert l1_trunc == l1_shock

    mem_trunc = rp.SectorMembership("IGV", "themes", 10.0, True, sec_trunc)
    mem_shock = rp.SectorMembership("IGV", "themes", 10.0, True, sec_shock)
    l2_trunc = rp.scan_layer2_pullbacks(
        [
            rp.ConstituentInput(
                symbol="SYNTH_LEADER_PULLBACK",
                name="Synth Leader",
                us_listed=True,
                bars=stk_trunc,
                memberships=[mem_trunc],
                tier="leader",
                scale="L",
            )
        ],
        spy_trunc,
        wed,
    )
    l2_shock = rp.scan_layer2_pullbacks(
        [
            rp.ConstituentInput(
                symbol="SYNTH_LEADER_PULLBACK",
                name="Synth Leader",
                us_listed=True,
                bars=stk_shock,
                memberships=[mem_shock],
                tier="leader",
                scale="L",
            )
        ],
        spy_shock,
        wed,
    )
    assert l2_trunc == l2_shock


def test_layer1_anti_fake_strength_gates_and_buckets() -> None:
    days = _trading_days(260, end_day="2026-12-18")
    as_of = days[-1]
    spy_bars = _bars_from_closes(days, _exp_series(400.0, 0.0005, len(days)))
    strong_bars = _make_strong_sector_bars(days, spy_bars, rate=0.0025)
    # Build lagging -> improving curve: dip for 180 days, then recover sharply last 35 days.
    rec_closes = [
        b.close * (0.9985**i) if i < 225 else b.close * (0.9985**225) * (1.012 ** (i - 225))
        for i, b in enumerate(spy_bars)
    ]
    rec_bars = _bars_from_closes(days, rec_closes)
    pts_rec = rp.causal_weekly_rrg(rec_bars, spy_bars, as_of)
    assert pts_rec
    # Sanity check bucket classification helper directly on constructed curves.
    assert quadrant(pts_rec[-1]) in ("改善", "领先")

    res = rp.evaluate_layer1_sectors(
        [
            rp.SectorInput(
                symbol="LEAD_OK",
                label="持续领涨",
                group="themes",
                bars=strong_bars,
                is_custom_basket=False,
                bar_coverage_ratio=0.95,
                is_local_hype=False,
                hype_share_1w=0.10,
                breadth_ema20_pct=62.0,
                large_net_5d=50.0,
                large_net_pct_dv=0.8,
                flow_regime="sustained_inflow",
                ext50_pct_rank=90.0,
            ),
            rp.SectorInput(
                symbol="ETF_UNVERIFIED",
                label="ETF未核验放行",
                group="xl",
                bars=strong_bars,
                is_custom_basket=False,
                bar_coverage_ratio=0.90,
                is_local_hype=False,
                hype_share_1w=None,
                breadth_ema20_pct=55.0,
                large_net_5d=-10.0,
                flow_regime="distribution",
            ),
            rp.SectorInput(
                symbol="BASKET_UNVERIFIED",
                label="篮子未核验剔除",
                group="themes",
                bars=strong_bars,
                is_custom_basket=True,
                bar_coverage_ratio=0.90,
                is_local_hype=False,
                hype_share_1w=None,
                breadth_ema20_pct=70.0,
            ),
            rp.SectorInput(
                symbol="LOCAL_HYPE_BAD",
                label="局部情绪",
                group="themes",
                bars=strong_bars,
                is_custom_basket=True,
                bar_coverage_ratio=0.90,
                is_local_hype=True,
                hype_share_1w=0.20,
                breadth_ema20_pct=70.0,
            ),
            rp.SectorInput(
                symbol="HYPE_SHARE_BAD",
                label="高情绪贡献",
                group="themes",
                bars=strong_bars,
                is_custom_basket=True,
                bar_coverage_ratio=0.90,
                is_local_hype=False,
                hype_share_1w=0.35,
                breadth_ema20_pct=70.0,
            ),
            rp.SectorInput(
                symbol="LOW_COV_BAD",
                label="低覆盖",
                group="xl",
                bars=strong_bars,
                is_custom_basket=False,
                bar_coverage_ratio=0.69,
                is_local_hype=False,
                hype_share_1w=0.10,
                breadth_ema20_pct=70.0,
            ),
            rp.SectorInput(
                symbol="UNAVAIL_BAD",
                label="覆盖不可用",
                group="xl",
                bars=strong_bars,
                is_custom_basket=False,
                coverage_status="unavailable",
                bar_coverage_ratio=0.95,
                is_local_hype=False,
                hype_share_1w=0.10,
                breadth_ema20_pct=70.0,
            ),
            rp.SectorInput(
                symbol="WEAK_BREADTH_LEADER",
                label="领涨广度不足",
                group="xl",
                bars=strong_bars,
                is_custom_basket=False,
                bar_coverage_ratio=0.95,
                is_local_hype=False,
                hype_share_1w=0.10,
                breadth_ema20_pct=45.0,
            ),
            rp.SectorInput(
                symbol="STYLE_EXCL",
                label="风格组排除",
                group="styles",
                bars=strong_bars,
                is_custom_basket=False,
                bar_coverage_ratio=1.0,
                is_local_hype=False,
                hype_share_1w=0.05,
                breadth_ema20_pct=80.0,
            ),
        ],
        spy_bars,
        as_of,
    )

    target_syms = [t.symbol for t in res.target_sectors]
    assert target_syms == ["LEAD_OK", "ETF_UNVERIFIED"]
    lead = res.target_sectors[0]
    assert lead.rotation_bucket == "persistent_leader"
    assert lead.flow_confirmed is True
    assert lead.stretch_warning is True
    assert "stretch_warning" in lead.flags
    etf_u = res.target_sectors[1]
    assert etf_u.flow_confirmed is False
    assert "hype_unverified" in etf_u.flags

    reasons = {e.symbol: e.exclude_reason for e in res.excluded_sectors}
    assert reasons["BASKET_UNVERIFIED"] == "hype_unverified_basket"
    assert reasons["LOCAL_HYPE_BAD"] == "local_hype"
    assert reasons["HYPE_SHARE_BAD"] == "hype_share_high"
    assert reasons["LOW_COV_BAD"] == "coverage_insufficient"
    assert reasons["UNAVAIL_BAD"] == "coverage_unavailable"
    assert reasons["WEAK_BREADTH_LEADER"] == "breadth_weak"
    assert reasons["STYLE_EXCL"] == "group_excluded"


def test_is_flow_confirmed_requires_confirmed_regime_not_net_5d_alone() -> None:
    def _inp(regime: Any, net_5d: float | None) -> rp.SectorInput:
        return rp.SectorInput(
            symbol="SYNTH_SEC",
            label="Synth Sector",
            group="themes",
            bars=(),
            is_custom_basket=False,
            bar_coverage_ratio=1.0,
            is_local_hype=False,
            hype_share_1w=0.1,
            breadth_ema20_pct=60.0,
            large_net_5d=net_5d,
            flow_regime=regime,
        )

    assert rp._is_flow_confirmed(_inp("distribution", 500.0)) is False
    assert rp._is_flow_confirmed(_inp("sustained_outflow", 500.0)) is False
    assert rp._is_flow_confirmed(_inp("unavailable", 500.0)) is False
    assert rp._is_flow_confirmed(_inp("sustained_inflow", -10.0)) is True
    assert rp._is_flow_confirmed(_inp("short_bounce", None)) is True


def test_layer2_five_way_routing_and_cross_sector_dedup() -> None:
    days = _trading_days(220, end_day="2026-12-18")
    as_of = days[-1]
    spy_bars = _bars_from_closes(days, _exp_series(400.0, 0.0002, len(days)))
    sec_bars = _bars_from_closes(days, _exp_series(100.0, 0.0004, len(days)))

    mem_xlk = rp.SectorMembership("XLK", "xl", 25.0, True, sec_bars)
    mem_igv = rp.SectorMembership("IGV", "themes", 5.0, True, sec_bars)

    res_item = resilience.ConstituentResilience(
        symbol="SYNTH_LEADER_PULLBACK",
        as_of=as_of,
        phase="rebound",
        resilience_status="normal",
        d_i=-0.04,
        u_i=0.03,
        mdd_atr=-1.2,
        atr20_at_high=3.0,
        atr20_pct_at_high=0.02,
        d_atr=-0.85,
        s50=0.45,
        rr=1.35,
        ema20_state="reclaimed",
        reclaim_ema20_date=as_of,
        sma50_state="never_broke",
        reclaim_sma50_date=None,
        event_gap_flag=False,
        event_gap_reasons=(),
        open_missing_in_window=False,
    )

    constituents = [
        rp.ConstituentInput(
            symbol="SYNTH_LEADER_PULLBACK",
            name="Synth Leader Pullback",
            us_listed=True,
            bars=_make_leader_pullback_bars(days),
            memberships=[mem_xlk, mem_igv],
            tier="leader",
            scale="L",
            large_net_pct_dv=0.8,
            resilience=res_item,
        ),
        rp.ConstituentInput(
            symbol="SYNTH_LEADER_OVERHEATED",
            name="Synth Leader Overheated",
            us_listed=True,
            bars=_make_overheated_bars(days),
            memberships=[mem_igv],
            tier="leader",
            scale="L",
        ),
        rp.ConstituentInput(
            symbol="SYNTH_MID_RECLAIM",
            name="Synth Mid Reclaim",
            us_listed=True,
            bars=_make_mid_reclaim_bars(days),
            memberships=[mem_igv],
            tier="core_mid",
            scale="M",
            large_net_pct_dv=0.1,
        ),
        rp.ConstituentInput(
            symbol="SYNTH_SPEC_SPIKE",
            name="Synth Spec Spike",
            us_listed=True,
            bars=_make_overheated_bars(days),
            memberships=[mem_igv],
            tier="speculative",
            scale="S",
        ),
        rp.ConstituentInput(
            symbol="SYNTH_BROKEN_TREND",
            name="Synth Broken Trend",
            us_listed=True,
            bars=_make_broken_trend_bars(days),
            memberships=[mem_igv],
            tier="leader",
            scale="L",
        ),
        rp.ConstituentInput(
            symbol="SYNTH_EARNINGS_GAP",
            name="Synth Earnings Gap",
            us_listed=True,
            bars=_make_earnings_gap_bars(days),
            memberships=[mem_igv],
            tier="leader",
            scale="L",
        ),
        rp.ConstituentInput(
            symbol="SYNTH_DEEP_BREAKDOWN",
            name="Synth Deep Breakdown",
            us_listed=True,
            bars=_make_deep_breakdown_bars(days),
            memberships=[mem_igv],
            tier="core_mid",
            scale="M",
        ),
        rp.ConstituentInput(
            symbol="SYNTH_HEAVY_DIST",
            name="Synth Heavy Distribution",
            us_listed=True,
            bars=_make_leader_pullback_bars(days),
            memberships=[mem_igv],
            tier="leader",
            scale="L",
            large_net_pct_dv=-2.1,
        ),
        rp.ConstituentInput(
            symbol="SYNTH_SHORT_HIST",
            name="Synth Short History",
            us_listed=True,
            bars=_make_leader_pullback_bars(days[-100:]),
            memberships=[mem_igv],
            tier="core_mid",
            scale="M",
        ),
    ]

    result = rp.scan_layer2_pullbacks(constituents, spy_bars, as_of, include_overextended=True)
    cand_syms = [c.symbol for c in result.candidates]
    assert cand_syms[0] == "SYNTH_LEADER_PULLBACK"
    assert "SYNTH_MID_RECLAIM" in cand_syms
    assert "SYNTH_SHORT_HIST" in cand_syms
    assert "SYNTH_SPEC_SPIKE" not in cand_syms
    assert "SYNTH_LEADER_OVERHEATED" not in cand_syms

    # Cross-sector dedup: `themes` (`IGV`, weight 5) beats `xl` (`XLK`, weight 25).
    lp = result.candidates[0]
    assert lp.primary_sector == "IGV"
    assert lp.matched_sectors == ("IGV", "XLK")
    assert lp.d_atr == -0.85
    assert lp.rr == 1.35
    assert lp.resilience_status == "normal"
    assert lp.sma200_unavailable is False

    mid = next(c for c in result.candidates if c.symbol == "SYNTH_MID_RECLAIM")
    assert mid.stabilization_hint == "reclaimed_ema20"
    assert mid.volume_contraction == "dry_up"

    short_c = next(c for c in result.candidates if c.symbol == "SYNTH_SHORT_HIST")
    assert short_c.sma200_unavailable is True
    assert short_c.sma200_price is None

    assert [c.symbol for c in result.overextended_leaders] == ["SYNTH_LEADER_OVERHEATED"]
    assert result.overextended_leaders[0].ema20_price > 0
    assert [c.symbol for c in result.speculative_watchlist] == ["SYNTH_SPEC_SPIKE"]

    excl_reasons = {e.symbol: e.exclude_reason for e in result.excluded_candidates}
    assert excl_reasons["SYNTH_BROKEN_TREND"] == "trend_broken"
    assert excl_reasons["SYNTH_EARNINGS_GAP"] == "event_gap"
    assert excl_reasons["SYNTH_DEEP_BREAKDOWN"] == "deep_breakdown"
    assert excl_reasons["SYNTH_HEAVY_DIST"] == "heavy_distribution"

    # include_overextended=False drops overextended list.
    res_no_oe = rp.scan_layer2_pullbacks(constituents, spy_bars, as_of, include_overextended=False)
    assert res_no_oe.overextended_leaders == ()


def _seed_minimal_db(path: Path) -> None:
    init_db(path)
    conn = connect(path)
    days = _trading_days(220, end_day="2026-12-18")
    spy_bars = _bars_from_closes(days, _exp_series(400.0, 0.0005, len(days)), volume=10_000_000.0)
    spx_bars = _bars_from_closes(days, _exp_series(4000.0, 0.0005, len(days)), volume=10_000_000.0)
    igv_bars = _make_strong_sector_bars(days, spy_bars, rate=0.0025)
    store.upsert_instrument(conn, "SPY", "etf", "SPDR S&P 500")
    store.upsert_instrument(conn, "SPX", "index", "S&P 500")
    store.upsert_instrument(conn, "IGV", "etf", "Software ETF")
    store.upsert_bars(conn, "SPY", spy_bars, "synth", "2026-12-18T22:00:00Z")
    store.upsert_bars(conn, "SPX", spx_bars, "synth", "2026-12-18T22:00:00Z")
    store.upsert_bars(conn, "IGV", igv_bars, "synth", "2026-12-18T22:00:00Z")
    conn.commit()
    conn.close()


def test_http_api_isolation_openapi_and_cli_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db_file = tmp_path / "synth.sqlite"
    _seed_minimal_db(db_file)

    # 1. Locked 73-command golden catalog stays untouched; extended contract resolves cleanly.
    assert len(COMMAND_LIST) == 73
    contract = get_contract("snapshot rotation-pullbacks")
    assert contract.schema_version == "tb.rotation_pullbacks/1"
    assert contract.envelope_version == "1.1"
    assert contract.stability == "experimental"

    # 2. HTTP route privacy & validation guards.
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    client = TestClient(app)
    resp = client.get("/api/screens/rotation-pullbacks?groups=themes,xl&limit=10")
    assert resp.status_code == 200
    body = resp.json()
    assert body["advisory_only"] is True
    assert body["contains_personal_positions"] is False
    assert body["scanner_version"] == rp.SCANNER_VERSION

    assert client.get("/api/screens/rotation-pullbacks?groups=styles").status_code == 422
    assert client.get("/api/screens/rotation-pullbacks?groups=themes,styles").status_code == 422
    assert client.get("/api/screens/rotation-pullbacks?groups=unknown").status_code == 422
    for forbidden in (
        "positions",
        "holdings",
        "weights",
        "cash",
        "budget",
        "watchlist",
        "portfolio",
        "account",
    ):
        bad = client.get(f"/api/screens/rotation-pullbacks?{forbidden}=1")
        assert bad.status_code == 422, f"{forbidden} should be rejected with 422"

    # 3. OpenAPI only declares allowed public query params.
    openapi = app.openapi()
    op = openapi["paths"]["/api/screens/rotation-pullbacks"]["get"]
    param_names = {p["name"] for p in op["parameters"]}
    assert param_names == {"groups", "include_overextended", "limit", "as_of"}

    # 4. CLI JSON & MD (--db) + canonical strict schema validation.
    schema_doc = cli_schemas.build_command_schema("snapshot rotation-pullbacks")
    rc_schema = cli_main(["schema", "snapshot", "rotation-pullbacks", "--format", "json"], now=NOW)
    out_sch, err_sch = capsys.readouterr()
    assert (rc_schema, err_sch) == (0, "")
    assert json.loads(out_sch)["x-schema-version"] == "tb.rotation_pullbacks/1"

    rc = cli_main(
        [
            "snapshot",
            "rotation-pullbacks",
            "--groups",
            "themes,xl",
            "--limit",
            "10",
            "--format",
            "json",
            "--db",
            str(db_file),
        ],
        now=NOW,
    )
    out, err = capsys.readouterr()
    assert (rc, err) == (0, "")
    payload = json.loads(out)
    _assert_valid_against_schema(payload, schema_doc, strict_declared=True)
    assert payload["data"]["advisory_only"] is True
    assert payload["data"]["contains_personal_positions"] is False

    rc_md = cli_main(
        [
            "snapshot",
            "rotation-pullbacks",
            "--format",
            "md",
            "--db",
            str(db_file),
        ],
        now=NOW,
    )
    out_md, err_md = capsys.readouterr()
    assert (rc_md, err_md) == (0, "")
    assert "v3.5 板块轮动与个股健康小回调扫描" in out_md
    assert "包含个人持仓：否" in out_md

    # 5. CLI --api parity using TestClient-backed ApiClient.
    class _FakeApiClient:
        def get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            r = client.get(path, params=params)
            assert r.status_code == 200
            return r.json()

    monkeypatch.setattr(
        cli_snapshots,
        "build_read_api_client",
        lambda runtime, api_client=None: _FakeApiClient(),
    )
    rc_api = cli_main(
        [
            "snapshot",
            "rotation-pullbacks",
            "--groups",
            "themes,xl",
            "--limit",
            "10",
            "--format",
            "json",
            "--api",
            "http://127.0.0.1:4200",
        ],
        now=NOW,
    )
    out_api, err_api = capsys.readouterr()
    assert (rc_api, err_api) == (0, "")
    payload_api = json.loads(out_api)
    _assert_valid_against_schema(payload_api, schema_doc, strict_declared=True)
    assert payload_api["data"] == payload["data"]

    # 6. CLI direct-read future shock invariance (Wed cutoff: bars, flows, earnings).
    db_shock = tmp_path / "shock.sqlite"
    _seed_minimal_db(db_shock)
    c_shock = connect(db_shock)
    wed = "2026-12-16"
    c_shock.execute(
        "UPDATE daily_bars SET open=open*10, high=high*10, low=low*10, close=close*10, "
        "volume=volume*10 WHERE date > ?",
        (wed,),
    )
    c_shock.execute(
        "INSERT OR REPLACE INTO flow_snapshots "
        "(symbol, date, large_in, large_out, medium_in, medium_out, "
        "small_in, small_out, fetched_at) "
        "VALUES ('IGV', '2026-12-17', 999999999.0, 0.0, 0.0, 0.0, 0.0, 0.0, '2026-12-17T22:00:00Z')"
    )
    c_shock.execute(
        "INSERT OR REPLACE INTO earnings_calendar (symbol, report_date, fetched_at) "
        "VALUES ('IGV', '2026-12-18', '2026-12-18T22:00:00Z')"
    )
    c_shock.commit()
    db_trunc = tmp_path / "trunc.sqlite"
    _seed_minimal_db(db_trunc)
    c_trunc = connect(db_trunc)
    c_trunc.execute("DELETE FROM daily_bars WHERE date > ?", (wed,))
    c_trunc.commit()
    s_shock = read_rotation_pullbacks_screen(c_shock, NOW, as_of=wed)
    s_trunc = read_rotation_pullbacks_screen(c_trunc, NOW, as_of=wed)
    c_shock.close()
    c_trunc.close()
    assert s_shock.model_dump() == s_trunc.model_dump()


def test_db_no_float_neg_zero() -> None:
    assert rp._norm_round(-0.0001, 2) == 0.0
    assert math.copysign(1.0, rp._norm_round(-0.0001, 2) or 0.0) > 0


def test_layer1_improving_rotation_subtypes_and_breadth_gate() -> None:
    from app.domain.rrg import RrgPoint

    # Test deterministic classification for lagging_to_improving and improving_to_leading.
    pts_lag_to_imp = [
        RrgPoint("2026-11-16", 96.5, 99.0),  # 落后
        RrgPoint("2026-11-23", 96.8, 99.5),  # 落后
        RrgPoint("2026-11-30", 97.2, 100.1),  # 改善
        RrgPoint("2026-12-07", 97.8, 100.3),  # 改善, ratio rising
    ]
    assert rp._classify_rotation_bucket(pts_lag_to_imp, 0) == (
        "improving_rotation",
        "lagging_to_improving",
    )

    pts_imp_to_lead_week1 = [
        RrgPoint("2026-11-30", 99.2, 100.6),  # 改善
        RrgPoint("2026-12-07", 100.2, 100.8),  # 领先 week 1
    ]
    assert rp._classify_rotation_bucket(pts_imp_to_lead_week1, 1) == (
        "improving_rotation",
        "improving_to_leading",
    )

    pts_imp_near_lead = [
        RrgPoint("2026-11-30", 98.2, 100.2),  # 改善
        RrgPoint("2026-12-07", 98.7, 100.6),  # 改善 with ratio >= 98.5 & mom >= 100.5
    ]
    assert rp._classify_rotation_bucket(pts_imp_near_lead, 0) == (
        "improving_rotation",
        "improving_to_leading",
    )

    # Full evaluate_layer1_sectors breadth gate for improving_rotation (39.9 fail vs 42.0 pass).
    days = _trading_days(260, end_day="2026-12-18")
    as_of = days[-1]
    spy_bars = _bars_from_closes(days, _exp_series(400.0, 0.0005, len(days)))
    rec_closes = [
        b.close * (0.9985**i) if i < 225 else b.close * (0.9985**225) * (1.012 ** (i - 225))
        for i, b in enumerate(spy_bars)
    ]
    rec_bars = _bars_from_closes(days, rec_closes)
    pts_rec = rp.causal_weekly_rrg(rec_bars, spy_bars, as_of)
    # Build an exact lagging->improving series by monkeypatching causal_weekly_rrg? No, use a
    # mild recovery curve that lands in 改善 with ratio < 100 and momentum >= 100.5.
    orig_rrg = rp.causal_weekly_rrg
    try:
        rp.causal_weekly_rrg = lambda _s, _b, _a: pts_lag_to_imp
        res = rp.evaluate_layer1_sectors(
            [
                rp.SectorInput(
                    symbol="IMP_FAIL",
                    label="复苏广度不足",
                    group="themes",
                    bars=rec_bars,
                    is_custom_basket=False,
                    bar_coverage_ratio=0.95,
                    is_local_hype=False,
                    hype_share_1w=0.10,
                    breadth_ema20_pct=39.9,
                ),
                rp.SectorInput(
                    symbol="IMP_PASS",
                    label="复苏广度达标",
                    group="themes",
                    bars=rec_bars,
                    is_custom_basket=False,
                    bar_coverage_ratio=0.95,
                    is_local_hype=False,
                    hype_share_1w=0.10,
                    breadth_ema20_pct=42.0,
                ),
                rp.SectorInput(
                    symbol="IMP_TO_LEAD",
                    label="改善切入领先",
                    group="xl",
                    bars=rec_bars,
                    is_custom_basket=False,
                    bar_coverage_ratio=0.95,
                    is_local_hype=False,
                    hype_share_1w=0.10,
                    breadth_ema20_pct=45.0,
                ),
            ],
            spy_bars,
            as_of,
        )
    finally:
        rp.causal_weekly_rrg = orig_rrg

    assert pts_rec
    assert [t.symbol for t in res.target_sectors] == ["IMP_TO_LEAD", "IMP_PASS"]
    assert all(t.rotation_bucket == "improving_rotation" for t in res.target_sectors)
    assert all(t.rotation_subtype == "lagging_to_improving" for t in res.target_sectors)
    excl = {e.symbol: e.exclude_reason for e in res.excluded_sectors}
    assert excl["IMP_FAIL"] == "breadth_weak"


def test_layer2_stale_bars_resilience_gap_and_six_tuple_sort() -> None:
    days = _trading_days(220, end_day="2026-12-18")
    as_of = days[-1]
    spy_bars = _bars_from_closes(days, _exp_series(400.0, 0.0002, len(days)))
    sec_bars = _bars_from_closes(days, _exp_series(100.0, 0.0004, len(days)))
    mem_flow = rp.SectorMembership("IGV", "themes", 10.0, True, sec_bars)
    mem_no_flow = rp.SectorMembership("XLK", "xl", 10.0, False, sec_bars)

    res_gap = resilience.ConstituentResilience(
        symbol="SYNTH_RES_GAP",
        as_of=as_of,
        phase="drawdown",
        resilience_status="normal",
        d_i=-0.05,
        u_i=0.0,
        mdd_atr=-1.5,
        atr20_at_high=3.0,
        atr20_pct_at_high=0.02,
        d_atr=-1.2,
        s50=0.1,
        rr=None,
        ema20_state="below",
        reclaim_ema20_date=None,
        sma50_state="never_broke",
        reclaim_sma50_date=None,
        event_gap_flag=True,
        event_gap_reasons=("earnings_in_window",),
        open_missing_in_window=False,
    )

    lp_bars = _make_leader_pullback_bars(days)
    stale_bars = lp_bars[:-8]  # last bar > 7 calendar days before 2026-12-18

    # Construct elevated volume pullback variant for 6-tuple sort check.
    elev_bars = list(lp_bars)
    for idx in range(-3, 0):
        b = elev_bars[idx]
        elev_bars[idx] = Bar(b.date, b.open, b.high, b.low, b.close, 4_000_000.0)

    out = rp.scan_layer2_pullbacks(
        [
            rp.ConstituentInput(
                symbol="SYNTH_STALE",
                name="Stale",
                us_listed=True,
                bars=stale_bars,
                memberships=[mem_flow],
                tier="leader",
            ),
            rp.ConstituentInput(
                symbol="SYNTH_RES_GAP",
                name="Resilience Gap",
                us_listed=True,
                bars=lp_bars,
                memberships=[mem_flow],
                tier="leader",
                resilience=res_gap,
            ),
            # 6-tuple sort participants:
            # 1) flow_confirmed=True, leader, neutral flow, dry_up
            rp.ConstituentInput(
                symbol="SORT_1_LEAD_DRY",
                name="S1",
                us_listed=True,
                bars=lp_bars,
                memberships=[mem_flow],
                tier="leader",
                large_net_pct_dv=0.2,
            ),
            # 2) flow_confirmed=True, leader, neutral flow, elevated vol
            rp.ConstituentInput(
                symbol="SORT_2_LEAD_ELEV",
                name="S2",
                us_listed=True,
                bars=elev_bars,
                memberships=[mem_flow],
                tier="leader",
                large_net_pct_dv=0.2,
            ),
            # 3) flow_confirmed=True, leader, outflow_warning (-0.8%)
            rp.ConstituentInput(
                symbol="SORT_3_LEAD_OUT",
                name="S3",
                us_listed=True,
                bars=lp_bars,
                memberships=[mem_flow],
                tier="leader",
                large_net_pct_dv=-0.8,
            ),
            # 4) flow_confirmed=True, core_mid, neutral flow, dry_up
            rp.ConstituentInput(
                symbol="SORT_4_MID_DRY",
                name="S4",
                us_listed=True,
                bars=lp_bars,
                memberships=[mem_flow],
                tier="core_mid",
                large_net_pct_dv=0.2,
            ),
            # 5) flow_confirmed=False, leader, neutral flow, dry_up
            rp.ConstituentInput(
                symbol="SORT_5_NOFLOW_LEAD",
                name="S5",
                us_listed=True,
                bars=lp_bars,
                memberships=[mem_no_flow],
                tier="leader",
                large_net_pct_dv=0.2,
            ),
        ],
        spy_bars,
        as_of,
    )

    excl = {e.symbol: e.exclude_reason for e in out.excluded_candidates}
    assert excl["SYNTH_STALE"] == "stale_bars"
    assert excl["SYNTH_RES_GAP"] == "event_gap"
    assert [c.symbol for c in out.candidates] == [
        "SORT_1_LEAD_DRY",
        "SORT_2_LEAD_ELEV",
        "SORT_3_LEAD_OUT",
        "SORT_4_MID_DRY",
        "SORT_5_NOFLOW_LEAD",
    ]
