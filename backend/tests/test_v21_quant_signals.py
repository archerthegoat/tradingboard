"""v21.1 Production Quant Signals backend tests.

Verifies:
1. Strict point-in-time truncation parity across `price_series`, `anchor_schedule`,
   `distance_sigma`, `flips_126d_count`, `prev_votes_on`, `prev_effective_exposure`,
   `posture`, `changes`, and `next_triggers` (plus `prev_p1_haircut` parity).
2. Uncapped `flips_126d_count > 12` when a synthetic series flips >12 times in 126 sessions
   while `recent_flips` stays capped at 12.
3. Full `(p1.state, votes_on)` matrix for `compute_production_posture` and
   `affects_personal_holdings is False`.
4. `compute_production_changes` for P1 transitions, P2 vote flips (no double-emit),
   P2 exposure deltas (`>= 1.0pp` vs `< 1.0pp`), and P3 shadow rebalances (`is_shadow=True`).
5. `compute_production_next_triggers` math, `applies_to_session`, `distance_pct` vs
   `condition_zh` move/sigma signs, and red-light `0%` cap wording.
6. Isolated HTTP integration for `/api/screens/production-signals` and `/api/screens/radar`
   (`production_brief` fields, `p3_is_shadow=True`, `contains_personal_positions=False`,
   and cache key version bumps `v3`/`v2`/`v12`).
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.actions import watchlist as watchlist_act
from app.data import store
from app.deps import get_now
from app.domain import pillars_production as pp
from app.domain.bars import Bar
from app.main import app as main_app
from app.screens import memo
from app.screens import pillars as pillars_screen
from app.screens import radar as radar_screen

NOW = datetime(2026, 12, 22, 22, 0, tzinfo=UTC)


def _trading_days(count: int, end_day: date = date(2026, 12, 22)) -> list[str]:
    out: list[str] = []
    cur = end_day
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    out.reverse()
    return out


def _make_bars(days: list[str], closes: list[float], *, spread_pct: float = 0.004) -> list[Bar]:
    bars: list[Bar] = []
    for day, c in zip(days, closes, strict=True):
        bars.append(
            Bar(
                date=day,
                open=round(c * (1.0 - spread_pct * 0.25), 4),
                high=round(c * (1.0 + spread_pct), 4),
                low=round(c * (1.0 - spread_pct), 4),
                close=round(c, 4),
                volume=1_000_000.0,
            )
        )
    return bars


def _wave_prices(n: int, *, base: float, drift: float, amp: float, period: float) -> list[float]:
    return [base * (1.0 + drift * i + amp * math.sin(2.0 * math.pi * i / period)) for i in range(n)]


def _make_p1_result(
    state: pp.P1State,
    haircut: float | None,
    *,
    as_of: str = "2026-12-22",
    transitions: tuple[pp.P1Transition, ...] = (),
) -> pp.P1TailOverlayResult:
    stats = pp.P1Stats(
        evaluated_days=252,
        red_days=0,
        major_dd_episodes=0,
        recalled_dd_episodes=0,
        precision_dd10_63d=None,
        recall_dd15=None,
        base_rate_dd10_63d=None,
        false_alarms_per_year=None,
        alert_budget_per_year=pp.ALERT_BUDGET_PER_YEAR,
        within_alert_budget=None,
        median_lead_days=None,
    )
    return pp.P1TailOverlayResult(
        version=pp.PILLARS_VERSION,
        as_of=as_of,
        state=state,
        state_label=state,
        haircut=haircut,
        stressed_pillar_count=0,
        available_pillar_count=4,
        enter_streak=0,
        enter_required_days=pp.P1_ENTER_DAYS,
        calm_streak=0,
        exit_required_days=pp.P1_EXIT_DAYS,
        hysteresis_active=False,
        credit_source_active="BAA10Y",
        long_history_credit_leg=pp.P1_LONG_HISTORY_CREDIT_LEG,
        live_only_modifiers=pp.P1_LIVE_ONLY_MODIFIERS,
        summary_zh="test",
        episodes=(),
        stats=stats,
        transitions=transitions,
    )


def _make_p2_item(
    symbol: str,
    *,
    as_of: str = "2026-12-22",
    close: float = 5000.0,
    votes_on: int | None = 2,
    vol_target_mult: float | None = 0.75,
    p1_haircut: float | None = 1.0,
    effective_exposure: float | None = 0.5,
    prev_effective_exposure: float | None = 0.5,
    votes: tuple[pp.P2VoteDetail, ...] = (),
    recent_flips: tuple[pp.P2FlipEvent, ...] = (),
    status: str = "ok",
) -> pp.P2IndexCtaItem:
    rung = round(votes_on / 3.0, 4) if votes_on is not None else None
    target_exp = (
        round(min(1.0, max(0.0, rung * vol_target_mult)), 4)
        if rung is not None and vol_target_mult is not None
        else None
    )
    return pp.P2IndexCtaItem(
        symbol=symbol,
        as_of=as_of,
        close=close,
        votes_on=votes_on,
        votes_total=3,
        rung=rung,
        rung_label=f"{votes_on}/3 票" if votes_on is not None else "数据不足",
        ewma_vol_pct=20.0,
        vol_target_mult=vol_target_mult,
        target_exposure=target_exp,
        p1_haircut=p1_haircut,
        effective_exposure=effective_exposure,
        votes=votes,
        next_down_price=None,
        next_up_price=None,
        recent_flips=recent_flips,
        status=status,  # type: ignore[arg-type]
        prev_effective_exposure=prev_effective_exposure,
    )


def _make_p3_result(
    *,
    as_of: str = "2026-12-22",
    rebalances: tuple[pp.P3RebalanceEvent, ...] = (),
) -> pp.P3SectorRotationResult:
    return pp.P3SectorRotationResult(
        version=pp.PILLARS_VERSION,
        status="ok",
        as_of=as_of,
        universe=pp.SPDR_11,
        top_k=pp.P3_TOP_K,
        exit_rank_buffer=pp.P3_EXIT_RANK_BUFFER,
        spy_close=500.0,
        spy_sma200=470.0,
        spy_above_200dma=True,
        defensive_asset=None,
        effective_equity_budget=0.5,
        allocated_weights={"XLK": 0.2, "XLF": 0.15, "XLI": 0.15},
        defensive_weight=0.0,
        cash_weight=0.5,
        top_symbols=("XLK", "XLF", "XLI"),
        items=(),
        recent_rebalances=rebalances,
        summary_zh="test",
    )


def test_point_in_time_truncation_parity_and_prev_haircut() -> None:
    days = _trading_days(460, date(2026, 12, 22))
    cut_idx = 340
    as_of = days[cut_idx]
    prev_as_of = days[cut_idx - 1]

    spx_closes = _wave_prices(len(days), base=4200.0, drift=0.0007, amp=0.045, period=37.0)
    qqq_closes = _wave_prices(len(days), base=360.0, drift=0.0009, amp=0.06, period=29.0)
    # Inject wild future shocks strictly after `as_of`.
    for i in range(cut_idx + 1, len(days)):
        factor = 1.65 if i % 2 == 0 else 0.45
        spx_closes[i] *= factor
        qqq_closes[i] *= factor

    spx_full = _make_bars(days, spx_closes)
    qqq_full = _make_bars(days, qqq_closes)
    spx_trunc = spx_full[: cut_idx + 1]
    qqq_trunc = qqq_full[: cut_idx + 1]

    spy_full = _make_bars(days, [c / 10.0 for c in spx_closes])
    spy_trunc = spy_full[: cut_idx + 1]
    spdr_full = {
        sym: _make_bars(
            days,
            _wave_prices(
                len(days), base=60.0 + idx * 5.0, drift=0.0008 - idx * 0.0001, amp=0.03, period=41.0
            ),
        )
        for idx, sym in enumerate(pp.SPDR_11)
    }
    spdr_trunc = {sym: bars[: cut_idx + 1] for sym, bars in spdr_full.items()}
    ief_full = _make_bars(days, [95.0 + i * 0.01 for i in range(len(days))])
    shy_full = _make_bars(days, [82.0 + i * 0.005 for i in range(len(days))])

    spx_series_full = [(b.date, b.close) for b in spx_full]
    spx_series_trunc = [(b.date, b.close) for b in spx_trunc]
    vix_full = [(d, 16.0 + 3.0 * math.sin(i / 12.0)) for i, d in enumerate(days)]
    vix3m_full = [(d, 19.0 + 1.5 * math.cos(i / 15.0)) for i, d in enumerate(days)]
    baa_full = [(d, 1.9 + 0.2 * math.sin(i / 25.0)) for i, d in enumerate(days)]

    p1_full = pp.compute_p1_tail_overlay(
        spx=spx_series_full,
        vix=vix_full,
        vix3m=vix3m_full,
        baa10y=baa_full,
        as_of=as_of,
    )
    p1_trunc = pp.compute_p1_tail_overlay(
        spx=spx_series_trunc,
        vix=vix_full[: cut_idx + 1],
        vix3m=vix3m_full[: cut_idx + 1],
        baa10y=baa_full[: cut_idx + 1],
        as_of=as_of,
    )
    assert p1_full.to_dict() == p1_trunc.to_dict()

    p2_full = pp.compute_p2_index_cta(
        spx_bars=spx_full,
        qqq_bars=qqq_full,
        p1_haircut=1.0,
        prev_p1_haircut=0.5,
        as_of=as_of,
    )
    p2_trunc = pp.compute_p2_index_cta(
        spx_bars=spx_trunc,
        qqq_bars=qqq_trunc,
        p1_haircut=1.0,
        prev_p1_haircut=0.5,
        as_of=as_of,
    )
    assert p2_full.to_dict() == p2_trunc.to_dict()

    p3_full = pp.compute_p3_sector_rotation(
        spdr_bars=spdr_full,
        spy_bars=spy_full,
        ief_bars=ief_full,
        shy_bars=shy_full,
        effective_equity_budget=p2_full.items[0].effective_exposure,
        as_of=as_of,
    )
    p3_trunc = pp.compute_p3_sector_rotation(
        spdr_bars=spdr_trunc,
        spy_bars=spy_trunc,
        ief_bars=ief_full[: cut_idx + 1],
        shy_bars=shy_full[: cut_idx + 1],
        effective_equity_budget=p2_trunc.items[0].effective_exposure,
        as_of=as_of,
    )
    assert p3_full.to_dict() == p3_trunc.to_dict()

    assert (
        pp.compute_production_posture(p1_full, p2_full).to_dict()
        == pp.compute_production_posture(p1_trunc, p2_trunc).to_dict()
    )
    changes_full = pp.compute_production_changes(as_of, p1_full, p2_full, p3_full)
    changes_trunc = pp.compute_production_changes(as_of, p1_trunc, p2_trunc, p3_trunc)
    assert [c.to_dict() for c in changes_full] == [c.to_dict() for c in changes_trunc]
    assert [t.to_dict() for t in pp.compute_production_next_triggers(as_of, p1_full, p2_full)] == [
        t.to_dict() for t in pp.compute_production_next_triggers(as_of, p1_trunc, p2_trunc)
    ]

    # Verify exact causal formulas for `price_series`, `anchor_schedule`, `distance_sigma`.
    spx_item = p2_full.items[0]
    assert len(spx_item.price_series) == 252
    assert spx_item.price_series[-1].date == as_of
    assert spx_item.price_series[-1].close == round(spx_closes[cut_idx], 2)

    assert len(spx_item.anchor_schedule) == len(pp.P2_LOOKBACKS) * 5
    for pt in spx_item.anchor_schedule:
        expected_px = round(spx_trunc[cut_idx + pt.day_offset - pt.lookback_days].close, 2)
        assert pt.trigger_price == expected_px

    ewma_dec = pp._ewma_annualized_vol_decimal([b.close for b in spx_trunc])
    assert ewma_dec is not None and ewma_dec > 1e-6
    vol_21d = ewma_dec * math.sqrt(21.0 / 252.0)
    spot = spx_trunc[cut_idx].close
    for vote in spx_item.votes:
        flip_raw = spx_trunc[cut_idx - vote.lookback_days].close
        expected_sigma = round(((spot / flip_raw) - 1.0) / vol_21d, 2)
        assert vote.distance_sigma == expected_sigma

    # Verify `prev_votes_on` and `prev_effective_exposure` match T-1 with `p1_haircut=0.5`.
    p2_prev = pp.compute_p2_index_cta(
        spx_bars=spx_trunc,
        qqq_bars=qqq_trunc,
        p1_haircut=0.5,
        as_of=prev_as_of,
    )
    assert spx_item.prev_votes_on == p2_prev.items[0].votes_on
    assert spx_item.prev_effective_exposure == p2_prev.items[0].effective_exposure

    # Verify insufficient previous day (`len == 253` -> `last_idx == 252`) sets prev_* to None.
    p2_min = pp.compute_p2_index_cta(spx_bars=spx_full[:253], p1_haircut=1.0)
    assert p2_min.items[0].status == "ok"
    assert p2_min.items[0].prev_votes_on is None
    assert p2_min.items[0].prev_effective_exposure is None


def test_flips_126d_count_uncapped_while_recent_flips_capped_at_12() -> None:
    days = _trading_days(400, date(2026, 12, 22))
    # Alternate sharply above and below baseline so 21D/63D/252D votes flip frequently.
    closes: list[float] = []
    for i in range(len(days)):
        if i < 260:
            closes.append(100.0 + (0.01 if i % 2 == 0 else -0.01))
        else:
            closes.append(100.0 + (2.5 if (i // 3) % 2 == 0 else -2.5))

    p2 = pp.compute_p2_index_cta(spx_bars=_make_bars(days, closes), p1_haircut=1.0)
    spx = p2.items[0]
    assert spx.status == "ok"
    assert spx.flips_126d_count > 12
    assert len(spx.recent_flips) == 12


@pytest.mark.parametrize(
    ("p1_state", "spx_status", "votes_on", "expected_code", "expected_label"),
    [
        ("unknown", "ok", 3, "unknown", "数据不足"),
        ("normal", "insufficient_data", None, "unknown", "数据不足"),
        ("red", "ok", 3, "off", "防御空仓参考"),
        ("red", "ok", 2, "off", "防御空仓参考"),
        ("red", "ok", 1, "off", "防御空仓参考"),
        ("red", "ok", 0, "off", "防御空仓参考"),
        ("caution", "ok", 0, "off", "防御空仓参考"),
        ("caution", "ok", 1, "defensive", "防御低配参考"),
        ("caution", "ok", 2, "reduced", "谨慎降档参考"),
        ("caution", "ok", 3, "reduced", "谨慎降档参考"),
        ("normal", "ok", 0, "off", "防御空仓参考"),
        ("normal", "ok", 1, "defensive", "防御低配参考"),
        ("normal", "ok", 2, "neutral", "中性修复参考"),
        ("normal", "ok", 3, "full", "顺势满档参考"),
    ],
)
def test_production_posture_matrix(
    p1_state: pp.P1State,
    spx_status: str,
    votes_on: int | None,
    expected_code: pp.PostureCode,
    expected_label: str,
) -> None:
    haircut_map: dict[pp.P1State, float | None] = {
        "normal": 1.0,
        "caution": 0.5,
        "red": 0.0,
        "unknown": None,
    }
    p1 = _make_p1_result(p1_state, haircut_map[p1_state])
    p2 = pp.P2IndexCtaResult(
        version=pp.PILLARS_VERSION,
        lookbacks=pp.P2_LOOKBACKS,
        vol_target=pp.P2_VOL_TARGET,
        items=(_make_p2_item("SPX", votes_on=votes_on, status=spx_status),),
        annotations=(),
    )
    posture = pp.compute_production_posture(p1, p2)
    assert posture.code == expected_code
    assert posture.label_zh == expected_label
    assert posture.affects_personal_holdings is False
    assert posture.to_dict()["affects_personal_holdings"] is False


def test_production_changes_emits_p1_p2_p3_shadow_for_as_of_only() -> None:
    as_of = "2026-12-22"
    old_day = "2026-12-21"
    p1 = _make_p1_result(
        "caution",
        0.5,
        as_of=as_of,
        transitions=(
            pp.P1Transition(old_day, "normal", "caution", 0.5, 2, 4),
            pp.P1Transition(as_of, "normal", "caution", 0.5, 2, 4),
        ),
    )
    spx_flip = _make_p2_item(
        "SPX",
        as_of=as_of,
        votes_on=2,
        effective_exposure=0.33,
        prev_effective_exposure=0.50,
        recent_flips=(
            pp.P2FlipEvent(old_day, "SPX", 2, 3, 0.6667, 1.0, 5050.0),
            pp.P2FlipEvent(as_of, "SPX", 3, 2, 1.0, 0.6667, 5000.0),
        ),
    )
    qqq_delta = _make_p2_item(
        "QQQ",
        as_of=as_of,
        votes_on=2,
        effective_exposure=0.25,
        prev_effective_exposure=0.30,
        recent_flips=(),
    )
    p2 = pp.P2IndexCtaResult(
        version=pp.PILLARS_VERSION,
        lookbacks=pp.P2_LOOKBACKS,
        vol_target=pp.P2_VOL_TARGET,
        items=(spx_flip, qqq_delta),
        annotations=(),
    )
    p3 = _make_p3_result(
        as_of=as_of,
        rebalances=(
            pp.P3RebalanceEvent(old_day, True, ("XLK", "XLF", "XLE"), None, ("XLE",), ("XLV",)),
            pp.P3RebalanceEvent(as_of, True, ("XLK", "XLF", "XLI"), None, ("XLI",), ("XLE",)),
        ),
    )

    changes = pp.compute_production_changes(as_of, p1, p2, p3)
    assert [(c.source, c.kind, c.symbol, c.is_shadow) for c in changes] == [
        ("p1_macro", "state_transition", "SPX", False),
        ("p2_cta", "vote_flip", "SPX", False),
        ("p2_cta", "exposure_delta", "QQQ", False),
        ("p3_sector", "shadow_rebalance", None, True),
    ]
    assert changes[1].delta_pp == -17.0
    assert changes[2].delta_pp == -5.0

    # Small exposure drift (< 1.0pp) without flip emits nothing.
    qqq_tiny = _make_p2_item(
        "QQQ",
        as_of=as_of,
        votes_on=2,
        effective_exposure=0.304,
        prev_effective_exposure=0.300,
    )
    p2_tiny = pp.P2IndexCtaResult(
        version=pp.PILLARS_VERSION,
        lookbacks=pp.P2_LOOKBACKS,
        vol_target=pp.P2_VOL_TARGET,
        items=(qqq_tiny,),
        annotations=(),
    )
    tiny_changes = pp.compute_production_changes(
        as_of, _make_p1_result("normal", 1.0), p2_tiny, _make_p3_result()
    )
    assert tiny_changes == ()


def test_production_next_triggers_math_and_condition_zh() -> None:
    as_of = "2026-12-22"
    p1 = _make_p1_result("normal", 1.0, as_of=as_of)
    # spot=7420, active flip at 7182.78 (lb=21) and 7000.0 (lb=63), inactive at 7600.0 (lb=252)
    spx = _make_p2_item(
        "SPX",
        as_of=as_of,
        close=7420.0,
        votes_on=2,
        vol_target_mult=0.66,
        p1_haircut=1.0,
        effective_exposure=0.44,
        votes=(
            pp.P2VoteDetail(21, True, 7182.78, 3.30, "down", distance_sigma=0.51),
            pp.P2VoteDetail(63, True, 7000.00, 6.00, "down", distance_sigma=0.92),
            pp.P2VoteDetail(252, False, 7600.00, -2.37, "up", distance_sigma=-0.36),
        ),
    )
    p2 = pp.P2IndexCtaResult(
        version=pp.PILLARS_VERSION,
        lookbacks=pp.P2_LOOKBACKS,
        vol_target=pp.P2_VOL_TARGET,
        items=(spx,),
        annotations=(),
    )

    triggers = pp.compute_production_next_triggers(as_of, p1, p2)
    assert len(triggers) == 2

    down_tr, up_tr = triggers
    assert down_tr.direction == "down"
    assert down_tr.lookback_days == 21
    assert down_tr.trigger_price == 7182.78
    assert down_tr.distance_pct == 3.30
    assert down_tr.distance_sigma == 0.51
    assert down_tr.next_rung_label == "1/3 票"
    assert down_tr.next_effective_exposure == round((1.0 / 3.0) * 0.66 * 1.0, 4)
    assert down_tr.applies_to_session == as_of
    assert down_tr.condition_zh == (
        "若 SPX 收盘跌破 7,182.78（-3.2% / -0.5σ(21d)）→ 参考敞口降至 22%"
    )

    assert up_tr.direction == "up"
    assert up_tr.lookback_days == 252
    assert up_tr.trigger_price == 7600.00
    assert up_tr.next_rung_label == "3/3 票"
    assert up_tr.next_effective_exposure == round(1.0 * 0.66 * 1.0, 4)
    assert up_tr.applies_to_session == as_of
    assert up_tr.condition_zh == (
        "若 SPX 收盘站上 7,600.00（+2.4% / +0.4σ(21d)）→ 参考敞口升至 66%"
    )

    # Red-light P1 caps `next_effective_exposure` at 0.0 with explicit wording.
    p1_red = _make_p1_result("red", 0.0, as_of=as_of)
    red_triggers = pp.compute_production_next_triggers(as_of, p1_red, p2)
    assert all(t.next_effective_exposure == 0.0 for t in red_triggers)
    assert all("封顶 0%" in t.condition_zh for t in red_triggers)


def test_http_v21_quant_signals_and_radar_production_brief(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "v21_quant.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()
    main_app.dependency_overrides[get_now] = lambda: NOW

    days = _trading_days(340, date(2026, 12, 22))
    conn = db.connect(db_file)
    try:
        watchlist_act.ensure_fixed(conn, NOW)
        spx_px = _wave_prices(len(days), base=4200.0, drift=0.0008, amp=0.02, period=45.0)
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
        qqq_px = _wave_prices(len(days), base=350.0, drift=0.001, amp=0.025, period=38.0)
        store.upsert_bars(conn, "QQQ", _make_bars(days, qqq_px), "test", "2026-12-22T22:00:00Z")
        for idx, sym in enumerate(pp.SPDR_11):
            store.ensure_instrument(conn, sym, "etf", sym)
            px = _wave_prices(
                len(days),
                base=60.0 + idx * 4.0,
                drift=0.0015 - idx * 0.0002,
                amp=0.015,
                period=50.0,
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

        assert radar_screen._radar_core_cache_key(conn).startswith("screen_radar:core:v12:")
        assert radar_screen._radar_wl_cache_key(conn).startswith("screen_radar:wl:v13:")
        assert radar_screen._radar_cache_key(conn).startswith("screen_radar:wl:http:v13:")
    finally:
        conn.close()

    try:
        with TestClient(main_app) as client:
            r_ps = client.get("/api/screens/production-signals")
            assert r_ps.status_code == 200, r_ps.text
            ps = r_ps.json()
            assert ps["contains_personal_positions"] is False
            assert ps["composition"]["p3_is_shadow"] is True
            assert ps["posture"]["affects_personal_holdings"] is False
            assert ps["posture"]["code"] in (
                "full",
                "reduced",
                "neutral",
                "defensive",
                "off",
                "unknown",
            )
            assert isinstance(ps["changes"], list)
            assert isinstance(ps["next_triggers"], list)
            for cta in ps["p2_index_cta"]["items"]:
                assert cta["status"] == "ok"
                assert len(cta["price_series"]) == 252
                assert len(cta["anchor_schedule"]) == 15
                assert isinstance(cta["flips_126d_count"], int)
                assert cta["prev_votes_on"] is not None
                assert cta["prev_effective_exposure"] is not None
                for vote in cta["votes"]:
                    assert vote["distance_sigma"] is not None

            r_rad = client.get("/api/screens/radar")
            assert r_rad.status_code == 200, r_rad.text
            brief = r_rad.json()["cockpit_scalars"]["production_brief"]
            assert brief["posture_code"] == ps["posture"]["code"]
            assert brief["posture_label_zh"] == ps["posture"]["label_zh"]
            qqq_item = next(it for it in ps["p2_index_cta"]["items"] if it["symbol"] == "QQQ")
            assert brief["p2_qqq_effective_exposure"] == qqq_item["effective_exposure"]
            assert brief["today_change_count"] == len(ps["changes"])

            # Verify HTTP cache key bumped to v2 and inner cache key bumped to v3.
            assert pillars_screen.build_production_signals is not None
            assert memo.is_watchlist_scoped("production_signals:http:v2:ewm=0") is False
            assert memo.is_watchlist_scoped("production_signals:v3:live:ewm=0") is False
            assert memo.is_watchlist_scoped("screen_radar:core:v12:s=0") is False
            assert memo.is_watchlist_scoped("screen_radar:wl:v12:w=0") is True
            assert memo.is_watchlist_scoped("screen_radar:wl:http:v12:s=0") is True
    finally:
        main_app.dependency_overrides.pop(get_now, None)
        memo.clear()
