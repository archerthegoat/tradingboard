"""Wave 3 backend acceptance tests:
1. `strategy-proto-v1.4` additive protocol:
   - `STRATEGY_PROTOCOL_VERSION` stays `v1.2`, `v1.0..v1.3` remain 100% frozen.
   - Long-history Dev tier allows `untradeable_index` strictly in Dev (`FINAL_OOS_START` + promote
     remain `tradeable_etf`-only; `synthetic_tr` stays forbidden in `promote_check`).
   - `crisis_consistency` replaces LOCO strictly for `v1.4` + `objective == "drawdown"`.
   - `inconclusive_underpowered` emitted strictly under `v1.4` when `min_trl > n_dev`.
   - Factor-screen gap closed: `POST /api/math/factor-screen` logs idempotently into
     `screening_audit` (`kind='strategy', stage='factor_screen'`) and ONLY `v1.4` counts those rows
     in `n_trials_lineage` / DSR deflation (`v1.2`/`v1.3` untouched).
2. Pure 3-pillar engine (`pillars_production.py`):
   - P1 3-day entry / 2-day exit hysteresis, haircut `1.0 / 0.5 / 0.0`, stats & episodes.
   - P2 TSMOM(21/63/252) exact flip prices, EWMA vol-target, P1 haircut, `affects_sizing=False`.
   - P3 SPDR-11 weekly Top-3 inverse-vol, exit buffer=5, SPY>200DMA defensive rotation
     (`IEF`/`SHY`), ATR20 stop ref, per-SPDR live overlay statuses.
   - Strict zero-lookahead future tampering check & fail-closed on insufficient bars.
3. HTTP API wiring:
   - `GET /api/screens/production-signals` (`tb.production_signals/1`, zero personal data).
   - `/api/screens/radar` `verdict_slot.chips` =
     `[state, spx, macro_stress, p1_haircut, vol_term, opex, fed_12m]`.
   - `/api/screens/sectors` additive `p3_overlay` (while `tb.sectors/1` CLI remains untouched).
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.actions import watchlist as watchlist_act
from app.data import store
from app.deps import get_now
from app.domain import pillars_production as pp
from app.domain import spx_path, verify_core
from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import total_return as tr
from app.domain.bars import Bar
from app.main import app as main_app
from app.screens import memo

NOW = datetime(2026, 12, 22, 22, 0, tzinfo=UTC)


def _trading_days(count: int, end_day: date) -> list[str]:
    days: list[str] = []
    cur = end_day
    while len(days) < count:
        if spx_path.session_type_for_date(cur) is not None:
            days.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    days.reverse()
    return days


def _make_bars(
    days: list[str],
    closes: list[float],
    *,
    spread_pct: float = 0.008,
) -> list[Bar]:
    bars: list[Bar] = []
    for d, c in zip(days, closes, strict=True):
        op = c * 0.999
        hi = c * (1.0 + spread_pct)
        lo = c * (1.0 - spread_pct)
        bars.append(Bar(d, round(op, 4), round(hi, 4), round(lo, 4), round(c, 4), 1_000_000.0))
    return bars


def _synthetic_prices(
    days: list[str],
    *,
    start: float = 100.0,
    drift: float = 0.0004,
    amp: float = 0.007,
    phase: float = 0.0,
) -> list[float]:
    px = start
    out: list[float] = []
    for i in range(len(days)):
        ret = drift + math.sin(i * 0.19 + phase) * amp
        px = max(5.0, px * math.exp(ret))
        out.append(px)
    return out


def _drawdown_spec(symbol: str = "SPY", name: str = "DD Test") -> sp.StrategySpec:
    return sp.parse_strategy_spec(
        {
            "schema_version": "strategy/1",
            "name": name,
            "description": "Simple SMA timing for protocol v1.4 unit test",
            "category": "trend_following",
            "objective_enum": "drawdown",
            "return_basis": "price_return_only",
            "universe": {"symbols": [symbol]},
            "regime": {
                "mode": "signal",
                "exposure_ladder": [0.0, 1.0],
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": symbol,
                    "window": 40,
                },
            },
            "selection": {},
            "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "none"},
            "execution": {
                "fill_convention": "next_open",
                "cash_yield": "none",
                "commission_bps": 1.0,
                "spread_bps": 1.0,
                "slippage_bps": 1.0,
            },
        }
    )


def _bundle_with_crises(
    symbol: str = "SPY",
    *,
    data_tier: tr.DataTier = "tradeable_etf",
    start_year: int = 2006,
    end_year: int = 2023,
    mild_drift: float = 0.0005,
) -> eng.MarketDataBundle:
    cur = date(start_year, 1, 3)
    end_d = date(end_year, 12, 29)
    days: list[str] = []
    while cur <= end_d:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)

    px = 100.0
    closes: list[float] = []
    for i, d in enumerate(days):
        if "2007-10-09" <= d <= "2009-03-09":
            ret = -0.0032
        elif "2011-04-29" <= d <= "2011-10-03":
            ret = -0.0028
        elif "2018-09-20" <= d <= "2018-12-24":
            ret = -0.0035
        elif "2020-02-19" <= d <= "2020-04-30":
            ret = -0.0055
        elif "2022-01-03" <= d <= "2022-10-12":
            ret = -0.0020
        else:
            ret = mild_drift + math.sin(i * 0.21) * 0.004
        px = max(10.0, px * math.exp(ret))
        closes.append(px)

    bars = tuple(_make_bars(days, closes, spread_pct=0.004))
    return eng.MarketDataBundle(
        bars_by_symbol={symbol: bars},
        dividends_by_symbol={},
        coverage_by_symbol={},
        us3m_fixings=(),
        event_timelines={},
        event_metadata={},
        symbol_data_tiers={symbol: data_tier},
    )


# ---------------------------------------------------------------------------
# 1. strategy-proto-v1.4 Tests
# ---------------------------------------------------------------------------


def test_v14_constants_keep_v12_default_frozen() -> None:
    assert sp.STRATEGY_PROTOCOL_VERSION == "strategy-proto-v1.2"
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_4 == "strategy-proto-v1.4"
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_5 == "strategy-proto-v1.5"
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_4 not in sp.ACTIVE_WRITE_PROTOCOL_VERSIONS
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_5 in sp.ACTIVE_WRITE_PROTOCOL_VERSIONS
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_4 in sp.SUPPORTED_STRATEGY_PROTOCOL_VERSIONS
    assert sp.STRATEGY_PROTOCOL_VERSION_V1_5 in sp.SUPPORTED_STRATEGY_PROTOCOL_VERSIONS
    assert sp.effective_embargo_sessions_for_protocol(
        _drawdown_spec(), sp.STRATEGY_PROTOCOL_VERSION_V1_4
    ) == sp.effective_embargo_sessions(_drawdown_spec())


def test_v14_crisis_consistency_and_long_history_tier_and_v12_unchanged() -> None:
    spec_idx = _drawdown_spec(symbol="SPX", name="Index DD v14")
    bundle_idx = _bundle_with_crises(symbol="SPX", data_tier="untradeable_index")

    # v1.2 remains frozen: uses LOCO, omits crisis_consistency, ignores factor_screen_trials.
    rep_v12 = sv.validate_strategy(
        spec_idx,
        bundle_idx,
        mode="descriptive",
        n_trials_lineage=3,
        factor_screen_trials=7,
    )
    assert rep_v12.protocol_version == "strategy-proto-v1.2"
    assert rep_v12.crisis_consistency is None
    assert rep_v12.dev_long_history_index_tier is False
    assert rep_v12.dsr.n_trials_lineage == 3
    d_v12 = rep_v12.to_dict()
    assert "crisis_consistency" not in d_v12
    assert "dev_long_history_index_tier" not in d_v12

    # v1.4 enables untradeable_index Dev tier, crisis_consistency, and DSR factor-screen trials.
    rep_v14 = sv.validate_strategy(
        spec_idx,
        bundle_idx,
        mode="descriptive",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_4,
        n_trials_lineage=3,
        factor_screen_trials=7,
    )
    assert rep_v14.protocol_version == "strategy-proto-v1.4"
    assert rep_v14.dev_long_history_index_tier is True
    assert rep_v14.crisis_consistency is not None
    assert rep_v14.crisis_consistency.covered_crises >= 4
    assert rep_v14.crisis_consistency.win_fraction is not None
    assert rep_v14.dsr.n_trials_lineage == 10
    assert rep_v14.dsr.dsr is not None
    if rep_v12.dsr.dsr is not None:
        assert rep_v14.dsr.dsr <= rep_v12.dsr.dsr
    else:
        pass
    d_v14 = rep_v14.to_dict()
    assert "crisis_consistency" in d_v14
    assert d_v14["dev_long_history_index_tier"] is True

    # synthetic_tr remains strictly forbidden in promote_check even under v1.4.
    bundle_syn = _bundle_with_crises(symbol="SPX", data_tier="synthetic_tr")
    with pytest.raises(ValueError, match="synthetic_tr_forbidden"):
        sv.validate_strategy(
            spec_idx,
            bundle_syn,
            mode="promote_check",
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_4,
            fdr_pass=False,
        )

    # risk_adjusted under v1.4 keeps standard LOCO untouched (crisis_consistency is None).
    spec_ra = sp.parse_strategy_spec(
        {
            **sp.semantic_spec_dict(_drawdown_spec("SPY", "RA v14")),
            "name": "RA v14",
            "description": "Risk-adjusted SMA test",
            "category": "trend_following",
            "objective_enum": "risk_adjusted",
        }
    )
    rep_ra = sv.validate_strategy(
        spec_ra,
        _bundle_with_crises("SPY", data_tier="tradeable_etf"),
        mode="descriptive",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_4,
    )
    assert rep_ra.crisis_consistency is None
    assert len(rep_ra.loco.crises) == len(verify_core.CRISIS_WINDOWS)


def test_v14_inconclusive_underpowered_verdict(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.domain._sv_oos as sv_oos

    spec = _drawdown_spec("SPY", "LowFreq Test")
    bundle = _bundle_with_crises("SPY", start_year=2006, end_year=2023)

    # Force a realistic positive-Sharpe underpowered MinTRL (> n_dev) deterministically.
    def _fake_min_trl(*_args, **_kwargs):
        from app.domain._sv_types import DevMinTrlResult

        return DevMinTrlResult(
            min_trl_sessions=99999.0,
            min_trl_years=396.8,
            min_trl_iid_sessions=50000.0,
            observed_sessions=3000,
            passed=False,
            alpha=0.05,
            sr_benchmark_ann=0.0,
            sr_ann_raw=0.45,
            sr_ann_hac=0.35,
            eta=2.0,
            skewness=-0.2,
            kurtosis=4.0,
            reason="track_record_shorter_than_min_trl",
        )

    def _fake_nulls(*_args, **_kwargs):
        return (), 0.25

    def _fake_plateau(*_args, **_kwargs):
        from app.domain._sv_types import StrategyPlateauResult

        return StrategyPlateauResult(
            status="pass",
            base_stat=1.0,
            min_retention_ratio=0.8,
            variants=(),
            median_retention=0.8,
            pass_fraction_40=1.0,
            worst_retention=0.8,
        )

    monkeypatch.setattr(sv_oos, "compute_dev_min_trl", _fake_min_trl)
    monkeypatch.setattr(sv_oos, "run_matched_nulls", _fake_nulls)
    monkeypatch.setattr(sv_oos, "evaluate_strategy_plateau", _fake_plateau)
    monkeypatch.setattr(
        sv_oos,
        "evaluate_crisis_consistency",
        lambda *_a, **_kw: sv.StrategyCrisisConsistencyResult(
            windows=(),
            covered_crises=4,
            crises_lower_ulcer=4,
            win_fraction=1.0,
            calm_sessions=2000,
            calm_cagr_giveup_pp=0.1,
            passed=True,
            reason=None,
        ),
    )

    rep_v14 = sv.validate_strategy(
        spec,
        bundle,
        mode="explore",
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_4,
    )
    if (
        rep_v14.breakeven_pass
        and rep_v14.drawdown_constraints_pass
        and (rep_v14.stat_obs_stage_b or 0.0) > 0.0
    ):
        assert rep_v14.verdict == "inconclusive_underpowered"
        assert rep_v14.dev_pass is None
        assert rep_v14.promotion_blocked_reason == "min_trl_exceeds_dev_sample"
    else:
        assert rep_v14.verdict == "fail_dev"

    # Under v1.2, inconclusive_underpowered is never emitted.
    rep_v12 = sv.validate_strategy(spec, bundle, mode="explore")
    assert rep_v12.verdict != "inconclusive_underpowered"


def test_factor_screen_audit_logging_and_v14_lineage_deflation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "fs_audit.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()

    days = _trading_days(320, date(2022, 11, 25))
    conn = db.connect(db_file)
    try:
        for idx, sym in enumerate(("SPY", "QQQ", "IWM", "TLT", "GLD")):
            store.ensure_instrument(conn, sym, "etf", sym)
            px = _synthetic_prices(days, start=100.0 + idx * 10.0, phase=idx * 0.7)
            store.upsert_bars(conn, sym, _make_bars(days, px), "test", "2022-11-26T00:00:00Z")
        conn.commit()
    finally:
        conn.close()

    with TestClient(main_app) as client:
        r1 = client.post(
            "/api/math/factor-screen",
            json={"expression": "cs_rank(roc(21))", "symbols": ["SPY", "QQQ", "IWM", "TLT", "GLD"]},
        )
        assert r1.status_code == 200, r1.text
        # Duplicate identical run is idempotent.
        r1_dup = client.post(
            "/api/math/factor-screen",
            json={"expression": "cs_rank(roc(21))", "symbols": ["SPY", "QQQ", "IWM", "TLT", "GLD"]},
        )
        assert r1_dup.status_code == 200, r1_dup.text
        # Distinct expression inserts a 2nd row.
        r2 = client.post(
            "/api/math/factor-screen",
            json={"expression": "cs_rank(roc(63))", "symbols": ["SPY", "QQQ", "IWM", "TLT", "GLD"]},
        )
        assert r2.status_code == 200, r2.text

    conn = db.connect(db_file, readonly=True)
    try:
        assert store.count_screening_audit(conn, kind="strategy", stage="factor_screen") == 2
        spec = _drawdown_spec("SPY", "Lineage Test")
        spec_json = json.dumps(
            {**sp.semantic_spec_dict(spec), "name": spec.name, "description": spec.description},
            sort_keys=True,
        )
        fam_v12 = "strategy:drawdown:EQUITY_SPX"
        fam_v14 = "strategy:v14:drawdown:US_EQUITY_BROAD"
        lin_v12 = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=spec_json,
            hypothesis_family=fam_v12,
            spec_hash=spec.spec_hash(),
            is_new_first_for_hash=True,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        )
        lin_v13 = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=spec_json,
            hypothesis_family=fam_v12,
            spec_hash=spec.spec_hash(),
            is_new_first_for_hash=True,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_3,
        )
        lin_v15 = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=spec_json,
            hypothesis_family=fam_v14,
            spec_hash=spec.spec_hash(),
            is_new_first_for_hash=True,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
        )
        assert lin_v12["n_trials_lineage"] == 1
        assert "factor_screen_trials" not in lin_v12
        assert lin_v13["n_trials_lineage"] == 1
        assert lin_v15["factor_screen_trials"] == 2
        assert lin_v15["n_trials_lineage"] == 3
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 2. Pure 3-Pillar Production Engine Unit Tests
# ---------------------------------------------------------------------------


def test_p1_3day_entry_2day_exit_hysteresis_and_haircut() -> None:
    days = _trading_days(280, date(2026, 12, 22))
    spx = [(d, 5000.0 + i * 2.0) for i, d in enumerate(days)]
    vix = [(d, 14.0 + (i % 4) * 0.4) for i, d in enumerate(days)]
    vix3m = [(d, 19.0) for d in days]
    baa = [(d, 1.8 + (i % 3) * 0.05) for i, d in enumerate(days)]
    sofr = [(d, -1.0 + (i % 2) * 0.2) for i, d in enumerate(days)]
    real10y = [(d, 1.5) for d in days]
    us10y = [(d, 4.2) for d in days]
    us2y = [(d, 3.9) for d in days]

    # Inject 3-day shock at [-6..-4], then calm days at [-3..-1].
    for idx in range(-6, -3):
        spx[idx] = (days[idx], 4100.0)
        vix[idx] = (days[idx], 42.0)
        vix3m[idx] = (days[idx], 28.0)
        baa[idx] = (days[idx], 4.8)
        sofr[idx] = (days[idx], 18.0)

    def _run(end_slice: int | None):
        sl = slice(None, end_slice)
        return pp.compute_p1_tail_overlay(
            spx=spx[sl],
            vix=vix[sl],
            vix3m=vix3m[sl],
            baa10y=baa[sl],
            sofr_iorb_5d_bp=sofr[sl],
            real10y=real10y[sl],
            us10y=us10y[sl],
            us2y=us2y[sl],
        )

    day1 = _run(-5)
    assert day1.state == "caution" and day1.haircut == 0.5 and day1.enter_streak == 1
    day2 = _run(-4)
    assert day2.state == "caution" and day2.haircut == 0.5 and day2.enter_streak == 2
    day3 = _run(-3)
    assert day3.state == "red" and day3.haircut == 0.0 and day3.enter_streak == 3
    calm1 = _run(-2)
    assert calm1.state == "red" and calm1.haircut == 0.0 and calm1.hysteresis_active is True
    calm2 = _run(None)
    assert calm2.state == "normal" and calm2.haircut == 1.0 and calm2.hysteresis_active is False
    assert calm2.live_only_modifiers == ("VIX/VIX3M", "SOFR-IORB")
    assert calm2.long_history_credit_leg == "BAA10Y"

    # Insufficient bars fails closed cleanly.
    empty = pp.compute_p1_tail_overlay(spx=[])
    assert empty.state == "unknown" and empty.haircut is None


def test_p2_cta_exact_flip_prices_and_zero_lookahead() -> None:
    days = _trading_days(320, date(2026, 12, 22))
    spx_px = [4000.0 + i * 3.0 for i in range(len(days))]
    qqq_px = [350.0 + i * 0.4 for i in range(len(days))]
    spx_bars = _make_bars(days, spx_px)
    qqq_bars = _make_bars(days, qqq_px)
    ann = (
        pp.P2Annotation(
            key="washout_1",
            kind="event_washout",
            title="Washout Context",
            detail="Descriptive only",
            as_of=days[280],
            active=True,
            affects_sizing=False,
        ),
    )

    base = pp.compute_p2_index_cta(
        spx_bars=spx_bars[:281],
        qqq_bars=qqq_bars[:281],
        p1_haircut=0.5,
        annotations=ann,
        as_of=days[280],
    )
    tampered_spx = spx_bars[:281] + _make_bars(days[281:], [100.0] * (len(days) - 281))
    after = pp.compute_p2_index_cta(
        spx_bars=tampered_spx,
        qqq_bars=qqq_bars,
        p1_haircut=0.5,
        annotations=ann,
        as_of=days[280],
    )
    assert after == base
    spx_cta = base.items[0]
    assert spx_cta.status == "ok"
    assert spx_cta.votes_on == 3
    assert spx_cta.rung == 1.0
    assert spx_cta.effective_exposure == pytest.approx(spx_cta.target_exposure * 0.5, abs=1e-4)
    # Exact flip prices match 21/63/252-day-ago closes.
    for v in spx_cta.votes:
        expected_px = round(spx_px[280 - v.lookback_days], 2)
        assert v.flip_price == pytest.approx(expected_px, abs=0.01)
        assert v.active is True
        assert "跌破" in v.action_hint_zh
    assert base.annotations[0].affects_sizing is False


def test_p3_spdr11_top3_inv_vol_spy_filter_and_overlay_states() -> None:
    days = _trading_days(340, date(2026, 12, 22))
    spy_up = [400.0 * (1.0008**i) for i in range(len(days))]
    spdr_bars: dict[str, list[Bar]] = {}
    for idx, sym in enumerate(pp.SPDR_11):
        drift = 0.0020 - idx * 0.0003
        px = _synthetic_prices(
            days, start=50.0 + idx * 5.0, drift=drift, amp=0.003, phase=idx * 0.4
        )
        spdr_bars[sym] = _make_bars(days, px)
    ief_bars = _make_bars(days, [100.0 * (1.0005**i) for i in range(len(days))])
    shy_bars = _make_bars(days, [80.0 * (1.0001**i) for i in range(len(days))])

    res_up = pp.compute_p3_sector_rotation(
        spdr_bars=spdr_bars,
        spy_bars=_make_bars(days, spy_up),
        ief_bars=ief_bars,
        shy_bars=shy_bars,
        effective_equity_budget=0.6,
    )
    assert res_up.status == "ok"
    assert res_up.spy_above_200dma is True
    assert len(res_up.top_symbols) == 3
    assert set(res_up.allocated_weights.keys()) == set(res_up.top_symbols)
    assert sum(res_up.allocated_weights.values()) == pytest.approx(0.6, abs=1e-4)
    assert res_up.cash_weight == pytest.approx(0.4, abs=1e-4)
    assert all(it.atr20_stop_ref is not None for it in res_up.items)

    # Flip SPY below 200DMA -> rotates into IEF (since ret63(IEF) > ret63(SHY))!
    spy_dn = [500.0 * (0.999**i) for i in range(len(days))]
    res_dn = pp.compute_p3_sector_rotation(
        spdr_bars=spdr_bars,
        spy_bars=_make_bars(days, spy_dn),
        ief_bars=ief_bars,
        shy_bars=shy_bars,
        effective_equity_budget=0.4,
    )
    assert res_dn.status == "ok"
    assert res_dn.spy_above_200dma is False
    assert res_dn.defensive_asset == "IEF"
    assert res_dn.allocated_weights == {}
    assert res_dn.defensive_weight == pytest.approx(0.4, abs=1e-4)
    assert any(it.status == "blocked_by_trend" for it in res_dn.items)


# ---------------------------------------------------------------------------
# 3. HTTP Integration: /production-signals, /radar verdict_slot, /sectors p3_overlay
# ---------------------------------------------------------------------------


def test_http_production_signals_radar_and_sectors_overlay(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "wave3_http.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()
    main_app.dependency_overrides[get_now] = lambda: NOW

    days = _trading_days(340, date(2026, 12, 22))
    conn = db.connect(db_file)
    try:
        watchlist_act.ensure_fixed(conn, NOW)
        spx_px = [4200.0 + i * 3.0 for i in range(len(days))]
        store.ensure_instrument(conn, "SPX", "index", "SPX")
        store.upsert_bars(conn, "SPX", _make_bars(days, spx_px), "test", "2026-12-22T22:00:00Z")
        store.ensure_instrument(conn, "SPY", "etf", "SPY")
        store.upsert_bars(
            conn,
            "SPY",
            _make_bars(days, [p / 10.0 for p in spx_px]),
            "test",
            "2026-12-22T22:00:00Z",
        )
        store.ensure_instrument(conn, "QQQ", "etf", "QQQ")
        store.upsert_bars(
            conn,
            "QQQ",
            _make_bars(days, [350.0 + i * 0.5 for i in range(len(days))]),
            "test",
            "2026-12-22T22:00:00Z",
        )
        for idx, sym in enumerate(pp.SPDR_11):
            store.ensure_instrument(conn, sym, "etf", sym)
            px = _synthetic_prices(
                days, start=60.0 + idx * 4.0, drift=0.0018 - idx * 0.00025, amp=0.003
            )
            store.upsert_bars(conn, sym, _make_bars(days, px), "test", "2026-12-22T22:00:00Z")
        for sym, start_p in (("IEF", 95.0), ("SHY", 82.0)):
            store.ensure_instrument(conn, sym, "etf", sym)
            store.upsert_bars(
                conn,
                sym,
                _make_bars(days, [start_p + i * 0.02 for i in range(len(days))]),
                "test",
                "2026-12-22T22:00:00Z",
            )
        store.upsert_series(
            conn, "CBOE_VIX", [(d, 15.0 + (i % 3) * 0.3) for i, d in enumerate(days)], "cboe", "t"
        )
        store.upsert_series(conn, "CBOE_VIX3M", [(d, 19.0) for d in days], "cboe", "t")
        store.upsert_series(conn, "HY_OAS", [(d, 3.0) for d in days], "fred", "t")
        store.upsert_series(conn, "BAA10Y", [(d, 1.9) for d in days], "fred", "t")
        store.upsert_series(conn, "US2Y", [(d, 3.8) for d in days], "fred", "t")
        store.upsert_series(conn, "REAL10Y", [(d, 1.7) for d in days], "fred", "t")
        store.ensure_instrument(conn, "US10Y", "rate", "US10Y")
        store.upsert_bars(
            conn,
            "US10Y",
            _make_bars(days, [4.1] * len(days), spread_pct=0.0),
            "test",
            "2026-12-22T22:00:00Z",
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    try:
        with TestClient(main_app) as client:
            r_ps = client.get("/api/screens/production-signals")
            assert r_ps.status_code == 200, r_ps.text
            ps = r_ps.json()
            assert ps["schema_version"] == "tb.production_signals/1"
            assert ps["pillars_version"] == "v1"
            assert ps["contains_personal_positions"] is False
            assert ps["p1_tail_overlay"]["state"] in ("normal", "caution", "red")
            assert ps["p1_tail_overlay"]["evidence_status"] == "unvalidated_baseline"
            assert ps["p1_tail_overlay"]["evidence_label_zh"] == "未过账本验真基线"
            assert ps["p2_index_cta"]["evidence_status"] == "unvalidated_baseline"
            assert ps["p2_index_cta"]["evidence_label_zh"] == "未过账本验真基线"
            assert ps["p3_sector_rotation"]["evidence_status"] == "unvalidated_dev_negative_shadow"
            assert ps["p3_sector_rotation"]["evidence_label_zh"] == "影子 Dev 负超额 · 未验真基线"
            assert len(ps["p2_index_cta"]["items"]) == 2
            assert ps["p3_sector_rotation"]["status"] == "ok"
            assert len(ps["p3_sector_rotation"]["top_symbols"]) == 3
            assert ps["composition"]["primary_symbol"] == "SPX"
            assert isinstance(ps["alert_log"], list)

            r_rad = client.get("/api/screens/radar")
            assert r_rad.status_code == 200, r_rad.text
            chips = r_rad.json()["verdict_slot"]["chips"]
            assert [c["key"] for c in chips] == [
                "state",
                "spx",
                "macro_stress",
                "p1_haircut",
                "vol_term",
                "opex",
                "fed_12m",
            ]
            assert all(c["tone"] == "neutral" for c in chips[1:])

            r_sec = client.get("/api/screens/sectors")
            assert r_sec.status_code == 200, r_sec.text
            overlay = r_sec.json()["p3_overlay"]
            assert set(overlay.keys()) == set(pp.SPDR_11)
            assert any(v["status"] in ("held", "entering") for v in overlay.values())
    finally:
        main_app.dependency_overrides.clear()
        memo.clear()


def test_migration_33_parity_v32_upgrade_and_v14_persistence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A. Exact structural parity between v0..v33 incremental migrations and fresh schema_latest.sql.
    c_mig = sqlite3.connect(":memory:")
    c_snap = sqlite3.connect(":memory:")
    try:
        c_mig.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS, start=1):
            c_mig.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        c_snap.executescript(db.SCHEMA_LATEST.read_text(encoding="utf-8"))

        assert len(db.MIGRATIONS) == 36
        assert c_mig.execute("PRAGMA user_version").fetchone()[0] == 36
        assert c_snap.execute("PRAGMA user_version").fetchone()[0] == 36

        q = (
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        )
        assert c_mig.execute(q).fetchall() == c_snap.execute(q).fetchall()
    finally:
        c_mig.close()
        c_snap.close()

    # B. Live v32 -> v33 upgrade preserving existing row, sqlite_sequence & hash chain,
    # then persisting v1.4 trial + inconclusive_underpowered verdict row!
    c_up = sqlite3.connect(":memory:")
    c_up.row_factory = sqlite3.Row
    try:
        c_up.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS[:32], start=1):
            c_up.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 32

        spec = _drawdown_spec("SPY", "Mig33 Spec")
        spec_json = json.dumps(
            {**sp.semantic_spec_dict(spec), "name": spec.name, "description": spec.description},
            sort_keys=True,
        )
        sh = spec.spec_hash()
        fam_v12 = "strategy:drawdown:EQUITY_SPX"
        fam_v14 = "strategy:v14:drawdown:US_EQUITY_BROAD"

        def _fields(
            proto: str,
            created_at: str,
            lin: dict[str, object],
            *,
            fam: str = fam_v12,
            mode: str = "explore",
            verdict: str = "pass_dev",
            fdr_m: int | None = None,
            fdr_thr: float | None = None,
            fdr_pass: int | None = None,
            oos_pass: int | None = None,
            oos_peek_count: int = 0,
            is_first: int = 1,
        ) -> dict[str, object]:
            eng_ver = sp.engine_version_for_spec(spec)
            rep_meta = {
                "engine_version": eng_ver,
                "protocol_version": proto,
                "spec_hash": sh,
                "hypothesis_family": fam,
                "objective_enum": spec.objective_enum,
                "mode": mode,
                "data_fingerprint": "f" * 64,
                "data_tier": "tradeable_etf",
                "survivorship_unverified": False,
                "dev_start": "2010-01-04",
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "n_sessions_dev": 3000,
                "embargo_sessions": int(lin["embargo_sessions"]),
                "stat_obs_stage_a": 1.1,
                "p_family": 0.01,
                "verdict": verdict,
                "dev_pass": True,
                "fdr_pass": (fdr_pass == 1) if fdr_pass is not None else None,
                "oos_pass": (oos_pass == 1) if oos_pass is not None else None,
                "oos_peek_count": oos_peek_count,
            }
            return {
                "created_at": created_at,
                "engine_version": eng_ver,
                "protocol_version": proto,
                "spec_hash": sh,
                "spec_json": spec_json,
                "hypothesis_family": fam,
                "objective_enum": spec.objective_enum,
                "mode": mode,
                "actor": "human",
                "actor_id": "tester",
                "strategy_id": None,
                "data_fingerprint": "f" * 64,
                "data_tier": "tradeable_etf",
                "survivorship_unverified": 0,
                "dev_start": "2010-01-04",
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": "2025-12-31" if mode == "promote_check" else None,
                "n_sessions_dev": 3000,
                "n_sessions_oos": 500 if mode == "promote_check" else 0,
                "stat_obs": 1.1,
                "p_value": 0.01,
                "n_perm": 1000,
                "perm_seed": "42",
                "is_first_for_hash": is_first,
                "fdr_m": fdr_m,
                "fdr_threshold": fdr_thr,
                "fdr_pass": fdr_pass,
                "dev_pass": 1,
                "oos_pass": oos_pass,
                "oos_peek_count": oos_peek_count,
                "verdict": verdict,
                "evidence_grade": None,
                "lineage_json": verify_core.canonical_json(lin),
                "python_version": "3.12",
                "report_json": verify_core.canonical_json(rep_meta),
            }

        lin_v12 = store.compute_strategy_lineage_snapshot(
            c_up,
            spec_json=spec_json,
            hypothesis_family=fam_v12,
            spec_hash=sh,
            is_new_first_for_hash=True,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        )
        store.insert_strategy_trial(
            c_up,
            fields=_fields(
                "strategy-proto-v1.2", "2026-12-01T00:00:00+00:00", lin_v12, fam=fam_v12
            ),
        )
        c_up.commit()
        pre_rows = [tuple(r) for r in c_up.execute("SELECT * FROM strategy_trials ORDER BY id ASC")]
        pre_seq = c_up.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'strategy_trials'"
        ).fetchone()[0]

        db._ensure_schema(c_up, memory=True)
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 36
        assert c_up.execute("PRAGMA foreign_key_check").fetchall() == []
        post_rows = [
            tuple(r) for r in c_up.execute("SELECT * FROM strategy_trials ORDER BY id ASC")
        ]
        post_seq = c_up.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'strategy_trials'"
        ).fetchone()[0]
        assert post_rows == pre_rows
        assert post_seq == pre_seq == 1

        lin_v15 = store.compute_strategy_lineage_snapshot(
            c_up,
            spec_json=spec_json,
            hypothesis_family=fam_v14,
            spec_hash=sh,
            is_new_first_for_hash=True,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
        )
        store.insert_strategy_trial(
            c_up,
            fields=_fields(
                "strategy-proto-v1.5", "2026-12-02T00:00:00+00:00", lin_v15, fam=fam_v14
            ),
        )
        lin_v15_inc = store.compute_strategy_lineage_snapshot(
            c_up,
            spec_json=spec_json,
            hypothesis_family=fam_v14,
            spec_hash=sh,
            is_new_first_for_hash=False,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_5,
        )
        store.insert_strategy_trial(
            c_up,
            fields=_fields(
                "strategy-proto-v1.5",
                "2026-12-03T00:00:00+00:00",
                lin_v15_inc,
                fam=fam_v14,
                mode="promote_check",
                verdict="inconclusive_underpowered",
                fdr_m=1,
                fdr_thr=0.1,
                fdr_pass=1,
                oos_pass=0,
                oos_peek_count=1,
                is_first=0,
            ),
        )
        c_up.commit()
        ok_chain, chain_errs = store.verify_strategy_trial_chain(c_up)
        assert ok_chain is True and chain_errs == []
    finally:
        c_up.close()

    # C. POST /api/strategies/trials executes & persists protocol_version="strategy-proto-v1.5".
    db_file = tmp_path / "v14_trial_api.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.setenv("TB_AGENT_TOKEN", "test-agent-token")
    main_app.dependency_overrides[get_now] = lambda: NOW
    memo.clear()

    days = _trading_days(260, date(2022, 11, 25))
    conn = db.connect(db_file)
    try:
        store.ensure_instrument(conn, "SPY", "etf", "SPY")
        px = _synthetic_prices(days, start=300.0, drift=0.0005, amp=0.006)
        store.upsert_bars(conn, "SPY", _make_bars(days, px), "test", "2022-11-26T00:00:00Z")
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    try:
        with TestClient(main_app) as client:
            spec = _drawdown_spec("SPY", "API v15 Trial")
            payload = {
                "spec": {
                    **sp.semantic_spec_dict(spec),
                    "name": spec.name,
                    "description": spec.description,
                },
                "mode": "explore",
                "protocol_version": "strategy-proto-v1.5",
            }
            resp = client.post(
                "/api/strategies/trials",
                json=payload,
                headers={"X-TB-Agent-Token": "test-agent-token"},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["trial"]["protocol_version"] == "strategy-proto-v1.5"
            assert body["trial"]["report"]["protocol_version"] == "strategy-proto-v1.5"
            assert body["trial"]["lineage"]["factor_screen_trials"] == 0
    finally:
        main_app.dependency_overrides.clear()
        memo.clear()


def test_v14_list_hydration_fdr_and_promote_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "v14_parity.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.setenv("TB_AGENT_TOKEN", "test-agent-token")
    monkeypatch.setenv("TB_HUMAN_TOKEN", "test-human-token")
    main_app.dependency_overrides[get_now] = lambda: NOW
    memo.clear()

    days = _trading_days(400, date(2025, 12, 31))
    conn = db.connect(db_file)
    try:
        for sym, start_px in (("SPY", 300.0), ("TLT", 100.0)):
            store.ensure_instrument(conn, sym, "etf", sym)
            px = _synthetic_prices(days, start=start_px, drift=0.0005, amp=0.006)
            store.upsert_bars(conn, sym, _make_bars(days, px), "test", "2026-01-01T00:00:00Z")
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    def _spec_with_window(sym: str, name: str, win: int) -> sp.StrategySpec:
        return sp.parse_strategy_spec(
            {
                "schema_version": "strategy/1",
                "name": name,
                "description": f"Parity test {name}",
                "category": "trend_following",
                "objective_enum": "drawdown",
                "return_basis": "price_return_only",
                "universe": {"symbols": [sym]},
                "regime": {
                    "mode": "signal",
                    "exposure_ladder": [0.0, 1.0],
                    "signal": {
                        "type": "primitive",
                        "kind": "close_above_sma",
                        "symbol": sym,
                        "window": win,
                    },
                },
                "selection": {},
                "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
                "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
                "stops": {"mode": "none"},
                "execution": {
                    "fill_convention": "next_open",
                    "cash_yield": "none",
                    "commission_bps": 1.0,
                    "spread_bps": 1.0,
                    "slippage_bps": 1.0,
                },
            }
        )

    def _insert_trial(
        c: sqlite3.Connection,
        spec: sp.StrategySpec,
        *,
        strategy_id: int,
        proto: str,
        fam: str,
        created_at: str,
        mode: str,
        verdict: str,
        is_first: int,
        fdr_m: int | None = None,
        fdr_thr: float | None = None,
        fdr_pass: int | None = None,
        oos_pass: int | None = None,
        oos_peek_count: int = 0,
        evidence_grade: str | None = None,
    ) -> int:
        spec_json = json.dumps(
            {**sp.semantic_spec_dict(spec), "name": spec.name, "description": spec.description},
            sort_keys=True,
        )
        sh = spec.spec_hash()
        eng_ver = sp.engine_version_for_spec(spec)
        lin = store.compute_strategy_lineage_snapshot(
            c,
            spec_json=spec_json,
            hypothesis_family=fam,
            spec_hash=sh,
            is_new_first_for_hash=(is_first == 1),
            protocol_version=proto,
            oos_scored_start=("2023-01-03" if oos_pass == 1 else None),
        )
        eff_peeks = oos_peek_count if mode == "promote_check" else int(lin["lineage_peeks_before"])
        rep_meta: dict[str, object] = {
            "engine_version": eng_ver,
            "protocol_version": proto,
            "spec_hash": sh,
            "hypothesis_family": fam,
            "objective_enum": spec.objective_enum,
            "mode": mode,
            "data_fingerprint": "a" * 64,
            "data_tier": "tradeable_etf",
            "survivorship_unverified": False,
            "dev_start": "2010-01-04",
            "dev_end": "2022-11-30",
            "oos_start": verify_core.FINAL_OOS_START,
            "n_sessions_dev": 3000,
            "embargo_sessions": int(lin["embargo_sessions"]),
            "stat_obs_stage_a": 1.1,
            "p_family": 0.01,
            "verdict": verdict,
            "dev_pass": True,
            "fdr_pass": (fdr_pass == 1) if fdr_pass is not None else None,
            "oos_pass": (oos_pass == 1) if oos_pass is not None else None,
            "oos_peek_count": eff_peeks,
        }
        if oos_pass == 1:
            rep_meta["evidence_grade"] = evidence_grade
            rep_meta["oos"] = {
                "status": "pass",
                "oos_scored_start": "2023-01-03",
                "oos_end": "2025-12-31",
                "n_sessions": 500,
            }
        else:
            pass
        row = store.insert_strategy_trial(
            c,
            fields={
                "created_at": created_at,
                "engine_version": eng_ver,
                "protocol_version": proto,
                "spec_hash": sh,
                "spec_json": spec_json,
                "hypothesis_family": fam,
                "objective_enum": spec.objective_enum,
                "mode": mode,
                "actor": "human",
                "actor_id": "tester",
                "strategy_id": strategy_id,
                "data_fingerprint": "a" * 64,
                "data_tier": "tradeable_etf",
                "survivorship_unverified": 0,
                "dev_start": "2010-01-04",
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": "2025-12-31" if mode == "promote_check" else None,
                "n_sessions_dev": 3000,
                "n_sessions_oos": 500 if mode == "promote_check" else 0,
                "stat_obs": 1.1,
                "p_value": 0.01,
                "n_perm": 1000,
                "perm_seed": "42",
                "is_first_for_hash": is_first,
                "fdr_m": fdr_m,
                "fdr_threshold": fdr_thr,
                "fdr_pass": fdr_pass,
                "dev_pass": 1,
                "oos_pass": oos_pass,
                "oos_peek_count": eff_peeks,
                "verdict": verdict,
                "evidence_grade": evidence_grade,
                "lineage_json": verify_core.canonical_json(lin),
                "python_version": "3.12",
                "report_json": verify_core.canonical_json(rep_meta),
            },
        )
        return int(row["id"])

    agent_hdr = {"X-TB-Agent-Token": "test-agent-token"}
    human_hdr = {"X-TB-Human-Token": "test-human-token"}
    try:
        with TestClient(main_app) as client:
            s_spy_v14 = _spec_with_window("SPY", "SPY v14", 40)
            s_spy_v12 = _spec_with_window("SPY", "SPY v12", 50)
            s_spy_only = _spec_with_window("SPY", "SPY v14 Only", 60)
            s_tlt_a = _spec_with_window("TLT", "TLT v14 A", 40)
            s_tlt_b = _spec_with_window("TLT", "TLT v14 B", 50)

            ids: dict[str, int] = {}
            for key, spec in (
                ("spy_v14", s_spy_v14),
                ("spy_v12", s_spy_v12),
                ("spy_only", s_spy_only),
                ("tlt_a", s_tlt_a),
                ("tlt_b", s_tlt_b),
            ):
                r = client.post(
                    "/api/strategies",
                    json={
                        "key": key,
                        "spec": {
                            **sp.semantic_spec_dict(spec),
                            "name": spec.name,
                            "description": spec.description,
                        },
                    },
                    headers=agent_hdr,
                )
                assert r.status_code in (200, 201), r.text
                ids[key] = int(r.json()["id"])

            fam_spy_v12 = "strategy:drawdown:EQUITY_SPX"
            fam_spy_v14 = "strategy:v14:drawdown:US_EQUITY_BROAD"
            fam_tlt_v14 = "strategy:v14:drawdown:US_RATES"
            conn = db.connect(db_file)
            try:
                # spy_v14 has older v1.2 explore + newer v1.5 explore + v1.5 promotable.
                _insert_trial(
                    conn,
                    s_spy_v14,
                    strategy_id=ids["spy_v14"],
                    proto="strategy-proto-v1.2",
                    fam=fam_spy_v12,
                    created_at="2026-12-01T00:00:00+00:00",
                    mode="explore",
                    verdict="pass_dev",
                    is_first=1,
                )
                _insert_trial(
                    conn,
                    s_spy_v14,
                    strategy_id=ids["spy_v14"],
                    proto="strategy-proto-v1.5",
                    fam=fam_spy_v14,
                    created_at="2026-12-02T00:00:00+00:00",
                    mode="explore",
                    verdict="pass_dev",
                    is_first=1,
                )
                spy_v14_prom_id = _insert_trial(
                    conn,
                    s_spy_v14,
                    strategy_id=ids["spy_v14"],
                    proto="strategy-proto-v1.5",
                    fam=fam_spy_v14,
                    created_at="2026-12-03T00:00:00+00:00",
                    mode="promote_check",
                    verdict="promotable",
                    is_first=0,
                    fdr_m=1,
                    fdr_thr=0.1,
                    fdr_pass=1,
                    oos_pass=1,
                    oos_peek_count=1,
                    evidence_grade="dev_significant_oos_consistent",
                )
                # spy_v12 is an unpromoted v1.2 promotable peer in the same asset bucket.
                _insert_trial(
                    conn,
                    s_spy_v12,
                    strategy_id=ids["spy_v12"],
                    proto="strategy-proto-v1.2",
                    fam=fam_spy_v12,
                    created_at="2026-12-04T00:00:00+00:00",
                    mode="explore",
                    verdict="pass_dev",
                    is_first=1,
                )
                _insert_trial(
                    conn,
                    s_spy_v12,
                    strategy_id=ids["spy_v12"],
                    proto="strategy-proto-v1.2",
                    fam=fam_spy_v12,
                    created_at="2026-12-05T00:00:00+00:00",
                    mode="promote_check",
                    verdict="promotable",
                    is_first=0,
                    fdr_m=1,
                    fdr_thr=0.1,
                    fdr_pass=1,
                    oos_pass=1,
                    oos_peek_count=2,
                    evidence_grade="dev_significant_oos_consistent",
                )
                # spy_only has ONLY a v1.5 explore trial (zero v1.2 rows).
                _insert_trial(
                    conn,
                    s_spy_only,
                    strategy_id=ids["spy_only"],
                    proto="strategy-proto-v1.5",
                    fam=fam_spy_v14,
                    created_at="2026-12-06T00:00:00+00:00",
                    mode="explore",
                    verdict="pass_dev",
                    is_first=1,
                )
                # tlt_a is the single v1.5 promotable in fam_tlt_v14; tlt_b is v1.5 explore only.
                _insert_trial(
                    conn,
                    s_tlt_a,
                    strategy_id=ids["tlt_a"],
                    proto="strategy-proto-v1.5",
                    fam=fam_tlt_v14,
                    created_at="2026-12-07T00:00:00+00:00",
                    mode="explore",
                    verdict="pass_dev",
                    is_first=1,
                )
                _insert_trial(
                    conn,
                    s_tlt_a,
                    strategy_id=ids["tlt_a"],
                    proto="strategy-proto-v1.5",
                    fam=fam_tlt_v14,
                    created_at="2026-12-08T00:00:00+00:00",
                    mode="promote_check",
                    verdict="promotable",
                    is_first=0,
                    fdr_m=2,
                    fdr_thr=0.1,
                    fdr_pass=1,
                    oos_pass=1,
                    oos_peek_count=1,
                    evidence_grade="dev_significant_oos_consistent",
                )
                _insert_trial(
                    conn,
                    s_tlt_b,
                    strategy_id=ids["tlt_b"],
                    proto="strategy-proto-v1.5",
                    fam=fam_tlt_v14,
                    created_at="2026-12-09T00:00:00+00:00",
                    mode="explore",
                    verdict="pass_dev",
                    is_first=1,
                )
                store.bump_generation(conn)
                conn.commit()
                ok_chain, errs = store.verify_strategy_trial_chain(conn)
                assert ok_chain is True, errs
            finally:
                conn.close()
            memo.clear()

            # 1. GET /api/strategies vs GET /api/strategies/{id} parity for v1.5 & v1.5-only.
            r_list = client.get("/api/strategies")
            assert r_list.status_code == 200, r_list.text
            by_key = {item["key"]: item for item in r_list.json()["items"]}
            assert by_key["spy_v14"]["latest_trial"]["protocol_version"] == "strategy-proto-v1.5"
            assert by_key["spy_v14"]["promotable_trial_id"] == spy_v14_prom_id
            assert by_key["spy_v14"]["live_fdr_passed"] is not None
            assert by_key["spy_v14"]["live_fdr_q"] is not None
            assert by_key["spy_only"]["live_fdr_passed"] is not None
            assert by_key["spy_only"]["live_fdr_q"] is not None

            r_detail = client.get(f"/api/strategies/{ids['spy_v14']}")
            assert r_detail.status_code == 200, r_detail.text
            detail = r_detail.json()
            assert detail["latest_trial"]["protocol_version"] == "strategy-proto-v1.5"
            assert detail["promotable_trial_id"] == spy_v14_prom_id
            assert detail["live_fdr_passed"] == by_key["spy_v14"]["live_fdr_passed"]
            assert detail["live_fdr_q"] == by_key["spy_v14"]["live_fdr_q"]

            # 2. GET /api/strategies/trials?protocol_version=strategy-proto-v1.5 returns v1.5 FDR.
            r_tr = client.get("/api/strategies/trials?protocol_version=strategy-proto-v1.5")
            assert r_tr.status_code == 200, r_tr.text
            tr_body = r_tr.json()
            assert tr_body["protocol_version"] == "strategy-proto-v1.5"
            assert tr_body["fdr_m_families"] >= 1
            assert len(tr_body["families"]) >= 1

            # 3. Promote spy_v14 succeeds (200) despite unpromoted v1.2 peer spy_v12;
            # promoting spy_only (v1.4 explore only) is 409-blocked in same family;
            # promoting tlt_a (v1.4 promotable) succeeds (200) and then tlt_b is 409-blocked.
            r_prom_ok = client.post(
                f"/api/strategies/{ids['spy_v14']}/promote",
                headers=human_hdr,
            )
            assert r_prom_ok.status_code == 200, r_prom_ok.text
            assert r_prom_ok.json()["status"] == "promoted"

            r_prom_spy_peer = client.post(
                f"/api/strategies/{ids['spy_only']}/promote",
                headers=human_hdr,
            )
            assert r_prom_spy_peer.status_code == 409, r_prom_spy_peer.text

            r_prom_tlt_ok = client.post(
                f"/api/strategies/{ids['tlt_a']}/promote",
                headers=human_hdr,
            )
            assert r_prom_tlt_ok.status_code == 200, r_prom_tlt_ok.text
            assert r_prom_tlt_ok.json()["status"] == "promoted"

            r_prom_tlt_blk = client.post(
                f"/api/strategies/{ids['tlt_b']}/promote",
                headers=human_hdr,
            )
            assert r_prom_tlt_blk.status_code == 409, r_prom_tlt_blk.text
    finally:
        main_app.dependency_overrides.clear()
        memo.clear()


def test_v19_canonical_family_min_trl_backtest_audit_and_opex_anchor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.screens import radar as radar_screen

    # 1. v1.4 canonical family collapses ETF swaps while preserving v1.0..v1.3 untouched.
    s_spy = _drawdown_spec("SPY", "SPY DD")
    s_qqq = _drawdown_spec("QQQ", "QQQ DD")
    s_iwm = _drawdown_spec("IWM", "IWM DD")
    s_tlt = _drawdown_spec("TLT", "TLT DD")
    s_ief = _drawdown_spec("IEF", "IEF DD")
    s_xlk = _drawdown_spec("XLK", "XLK DD")
    s_smh = _drawdown_spec("SMH", "SMH DD")
    s_gld = _drawdown_spec("GLD", "GLD DD")
    s_efa = _drawdown_spec("EFA", "EFA DD")
    s_hyg = _drawdown_spec("HYG", "HYG DD")
    s_aapl = _drawdown_spec("AAPL", "AAPL DD")

    # Legacy v1.2 keeps distinct roots.
    assert sv.derive_strategy_hypothesis_family(s_spy, {}) == "strategy:drawdown:EQUITY_SPX"
    assert sv.derive_strategy_hypothesis_family(s_qqq, {}) == "strategy:drawdown:QQQ"
    assert (
        sv.derive_strategy_hypothesis_family(
            s_spy, {}, protocol_version=sp.STRATEGY_PROTOCOL_VERSION_V1_3
        )
        == "strategy:drawdown:EQUITY_SPX"
    )

    # v1.4 collapses ETF swaps into canonical coarse asset buckets (independent of category).
    v14 = sp.STRATEGY_PROTOCOL_VERSION_V1_4
    s_spy_custom = sp.parse_strategy_spec(
        {
            **sp.semantic_spec_dict(s_spy),
            "name": "SPY Custom Label",
            "description": "Same semantic spec with different free-label category",
            "category": "custom",
        }
    )
    assert (
        sv.derive_strategy_hypothesis_family(s_spy, {}, protocol_version=v14)
        == sv.derive_strategy_hypothesis_family(s_spy_custom, {}, protocol_version=v14)
        == sv.derive_strategy_hypothesis_family(s_qqq, {}, protocol_version=v14)
        == sv.derive_strategy_hypothesis_family(s_iwm, {}, protocol_version=v14)
        == "strategy:v14:drawdown:US_EQUITY_BROAD"
    )
    assert (
        sv.derive_strategy_hypothesis_family(s_tlt, {}, protocol_version=v14)
        == sv.derive_strategy_hypothesis_family(s_ief, {}, protocol_version=v14)
        == "strategy:v14:drawdown:US_RATES"
    )
    assert (
        sv.derive_strategy_hypothesis_family(s_xlk, {}, protocol_version=v14)
        == sv.derive_strategy_hypothesis_family(s_smh, {}, protocol_version=v14)
        == "strategy:v14:drawdown:US_SECTORS"
    )
    assert (
        sv.derive_strategy_hypothesis_family(s_gld, {}, protocol_version=v14)
        == "strategy:v14:drawdown:COMMODITIES"
    )
    assert (
        sv.derive_strategy_hypothesis_family(s_efa, {}, protocol_version=v14)
        == "strategy:v14:drawdown:INTL_EQUITY"
    )
    assert (
        sv.derive_strategy_hypothesis_family(s_hyg, {}, protocol_version=v14)
        == "strategy:v14:drawdown:CREDIT"
    )
    assert (
        sv.derive_strategy_hypothesis_family(s_aapl, {}, protocol_version=v14)
        == "strategy:v14:drawdown:AAPL"
    )

    # 2. v1.4 drawdown dev_min_trl uses active excess d_b_dev, v1.2 keeps r_b_dev - c_on.
    import app.domain._sv_oos as sv_oos

    captured_series: list[list[float]] = []

    def _spy_min_trl(series, **_kwargs):
        captured_series.append([float(x) for x in series])
        from app.domain._sv_types import DevMinTrlResult

        return DevMinTrlResult(
            min_trl_sessions=500.0,
            min_trl_years=2.0,
            min_trl_iid_sessions=400.0,
            observed_sessions=len(series),
            passed=True,
            alpha=0.05,
            sr_benchmark_ann=0.0,
            sr_ann_raw=0.5,
            sr_ann_hac=0.5,
            eta=1.0,
            skewness=0.0,
            kurtosis=3.0,
            reason=None,
        )

    orig_min_trl = sv_oos.compute_dev_min_trl
    monkeypatch.setattr(sv_oos, "compute_dev_min_trl", _spy_min_trl)
    bundle = _bundle_with_crises("SPY", start_year=2006, end_year=2023)
    try:
        rep_v12 = sv.validate_strategy(s_spy, bundle, mode="descriptive")
        rep_v14 = sv.validate_strategy(s_spy, bundle, mode="descriptive", protocol_version=v14)
    finally:
        monkeypatch.setattr(sv_oos, "compute_dev_min_trl", orig_min_trl)
    assert len(captured_series) == 2
    assert captured_series[0] != captured_series[1]
    assert rep_v12.hypothesis_family == "strategy:drawdown:EQUITY_SPX"
    assert rep_v14.hypothesis_family == "strategy:v14:drawdown:US_EQUITY_BROAD"

    # 3. radar._format_opex_chip anchors to parsed as_of FIRST, falls back to now.date().
    now_dt = datetime(2026, 12, 20, 15, 0, tzinfo=UTC)
    assert radar_screen._format_opex_chip(now_dt, "2026-12-18") == "当日"
    assert radar_screen._format_opex_chip(now_dt, "2026-12-17") == "D-1"
    # Unparseable or None as_of falls back to now.date() (2026-12-20 -> Jan 15, 2027).
    fallback_chip = radar_screen._format_opex_chip(now_dt, None)
    assert fallback_chip == radar_screen._format_opex_chip(now_dt, "not-a-date")
    assert fallback_chip.startswith("D-")
    assert radar_screen._format_opex_chip(None, None) == "—"

    # 4. POST /api/strategies/backtest idempotently audits to screening_audit and is RO-safe.
    db_file = tmp_path / "bt_audit.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()
    days = _trading_days(260, date(2022, 11, 25))
    conn = db.connect(db_file)
    try:
        store.ensure_instrument(conn, "SPY", "etf", "SPY")
        px = _synthetic_prices(days, start=300.0, drift=0.0005, amp=0.006)
        store.upsert_bars(conn, "SPY", _make_bars(days, px), "test", "2022-11-26T00:00:00Z")
        conn.commit()
    finally:
        conn.close()

    with TestClient(main_app) as client:
        spec_payload = {
            "spec": {
                **sp.semantic_spec_dict(s_spy),
                "name": s_spy.name,
                "description": s_spy.description,
            }
        }
        r_bt1 = client.post("/api/strategies/backtest", json=spec_payload)
        r_bt2 = client.post("/api/strategies/backtest", json=spec_payload)
        assert r_bt1.status_code == 200, r_bt1.text
        assert r_bt2.status_code == 200, r_bt2.text

        from app.deps import get_conn

        ro_conn = db.connect(db_file, readonly=True)
        try:
            assert (
                store.count_screening_audit(ro_conn, kind="strategy", stage="stateless_backtest")
                == 1
            )
            main_app.dependency_overrides[get_conn] = lambda: ro_conn
            r_bt_ro = client.post("/api/strategies/backtest", json=spec_payload)
            assert r_bt_ro.status_code == 200, r_bt_ro.text
        finally:
            main_app.dependency_overrides.pop(get_conn, None)
            ro_conn.close()
    memo.clear()

    # 5. `tb strategies qualify --help` exposes optional --protocol-version flag cleanly.
    import argparse

    from app.cli import qualify as qualify_cli

    root_p = argparse.ArgumentParser()
    sub_p = root_p.add_subparsers()
    qualify_cli.add_strategies_qualify_subcommand(sub_p, lambda _p: None)
    parsed_default = root_p.parse_args(["qualify", "--spec", "x.json"])
    assert parsed_default.protocol_version is None
    parsed_v15 = root_p.parse_args(
        ["qualify", "--spec", "x.json", "--protocol-version", "strategy-proto-v1.5"]
    )
    assert parsed_v15.protocol_version == "strategy-proto-v1.5"
    qual_sub = sub_p.choices["qualify"]
    assert "--protocol-version" in qual_sub.format_help()
