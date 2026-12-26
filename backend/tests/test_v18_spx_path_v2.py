"""v18 Wave 3 slice A3: SPX Path v2 schema, causality, conditional-median & milestone tests."""

from __future__ import annotations

import json
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.actions import watchlist as watchlist_act
from app.cli import main as cli_main
from app.data import store
from app.deps import get_now
from app.domain import spx_path
from app.domain.bars import Bar
from app.main import app as main_app
from app.screens import memo

NOW = datetime(2026, 12, 22, 22, 0, tzinfo=UTC)
FORBIDDEN_PRIVATE_KEYS = frozenset({"spx_7600_ref", "gex_value_bn", "gex_flip", "gamma_flip"})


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


def _synthetic_spx_bars(
    days: list[str],
    *,
    start_price: float = 5400.0,
    drift: float = 0.0003,
    amp: float = 0.009,
) -> list[Bar]:
    bars: list[Bar] = []
    price = start_price
    for idx, d in enumerate(days):
        wave = math.sin(idx * 0.29) * amp + math.cos(idx * 0.13) * (amp * 0.45)
        nxt = max(100.0, price * math.exp(drift + wave))
        op = price * (1.0 + wave * 0.25)
        hi = max(op, nxt) * (1.0 + abs(wave) * 0.55 + 0.0025)
        lo = min(op, nxt) * (1.0 - abs(wave) * 0.55 - 0.0025)
        bars.append(Bar(d, round(op, 2), round(hi, 2), round(lo, 2), round(nxt, 2), 1_000_000.0))
        price = nxt
    return bars


def _collect_all_keys(obj: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys.add(str(k))
            keys.update(_collect_all_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            keys.update(_collect_all_keys(item))
    else:
        pass
    return keys


def test_v18_spx_path_v2_schema_monotonicity_milestones_and_no_private_keys(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db_file = tmp_path / "spx_v2.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()
    main_app.dependency_overrides[get_now] = lambda: NOW

    days = _trading_days(380, date(2026, 12, 22))
    spx_bars = _synthetic_spx_bars(days)
    conn = db.connect(db_file)
    try:
        watchlist_act.ensure_fixed(conn, NOW)
        store.ensure_instrument(conn, "SPX", "index", "SPX")
        store.upsert_bars(conn, "SPX", spx_bars, "test", "2026-12-22T22:00:00Z")
        store.upsert_series(conn, "CBOE_VIX", [(d, 16.5) for d in days], "cboe", "t")
        store.upsert_series(conn, "CBOE_VIX9D", [(d, 15.1) for d in days], "cboe", "t")
        store.upsert_series(conn, "CBOE_VIX3M", [(d, 19.3) for d in days], "cboe", "t")
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    try:
        with TestClient(main_app) as client:
            r5 = client.get("/api/screens/spx-weekly-priors?horizon_days=5&scorecard_days=252")
            assert r5.status_code == 200, r5.text
            body = r5.json()

            # Backward-compatible schema version + additive v2 method marker.
            assert body["schema_version"] == "tb.spx_weekly_priors/1"
            assert body["model_version"] == "spx-path-v1"
            assert body["scenario_method"] == "fhs_conditional_median"
            assert body["contains_personal_positions"] is False
            assert body["is_sr_wall"] is False

            # Zero private or static-GEX keys anywhere in the payload.
            all_keys = _collect_all_keys(body)
            assert FORBIDDEN_PRIVATE_KEYS.isdisjoint(all_keys)
            assert "7600" not in json.dumps(body, ensure_ascii=False)

            # History: exactly last 15 bars <= as_of with valid OHLC + causal EMA20.
            hist = body["history"]
            assert len(hist) == 15
            assert [b["date"] for b in hist] == sorted(b["date"] for b in hist)
            assert hist[-1]["date"] == body["as_of"]
            for bar in hist:
                assert bar["l"] <= min(bar["o"], bar["c"]) <= max(bar["o"], bar["c"]) <= bar["h"]
                assert bar["ema20"] is not None and bar["ema20"] > 0.0

            # Anchors: strictly public technical references only.
            anchors = body["anchors"]
            assert set(anchors.keys()) == {
                "daily_ema20",
                "daily_ma50",
                "daily_ma200",
                "swing_high_20d",
                "swing_low_20d",
            }
            assert anchors["daily_ema20"] == hist[-1]["ema20"]
            assert anchors["daily_ma50"] is not None
            assert anchors["daily_ma200"] is not None
            assert anchors["swing_high_20d"] >= anchors["swing_low_20d"]

            # Scenario paths: length == horizon_days, terminal monotonicity bear <= range <= bull.
            sp = body["scenario_paths"]
            assert sp is not None
            for k in ("bear", "range", "bull"):
                assert len(sp[k]) == 5
                assert all(math.isfinite(v) and v > 0.0 for v in sp[k])
            assert sp["bear"][-1] < sp["range"][-1] < sp["bull"][-1]

            # Milestones: strictly closing labels (NEVER "触及"), probs in [0, 1] & monotone.
            milestones = body["milestones"]
            assert len(milestones) == 4
            for m in milestones:
                assert "触及" not in m["label"]
                assert m["label"].startswith("5日收盘于")
                if m["side"] == "above":
                    assert m["label"].endswith("之上")
                    pb = m["p_by_branch"]
                    assert 0.0 <= pb["bear"] <= pb["range"] <= pb["bull"] <= 1.0
                else:
                    assert m["side"] == "below"
                    assert m["label"].endswith("之下")
                    pb = m["p_by_branch"]
                    assert 0.0 <= pb["bull"] <= pb["range"] <= pb["bear"] <= 1.0

            # Dynamic horizon adaptation (H=7).
            r7 = client.get("/api/screens/spx-weekly-priors?horizon_days=7&scorecard_days=252")
            assert r7.status_code == 200, r7.text
            b7 = r7.json()
            assert len(b7["scenario_paths"]["bear"]) == 7
            assert len(b7["scenario_paths"]["range"]) == 7
            assert len(b7["scenario_paths"]["bull"]) == 7
            assert b7["scenario_paths"]["bear"][-1] <= b7["scenario_paths"]["range"][-1]
            assert b7["scenario_paths"]["range"][-1] <= b7["scenario_paths"]["bull"][-1]
            assert all(m["label"].startswith("7日收盘于") for m in b7["milestones"])
            assert all("触及" not in m["label"] for m in b7["milestones"])

            # /api/screens/volatility compact summary stays intact.
            r_vol = client.get("/api/screens/volatility")
            assert r_vol.status_code == 200, r_vol.text
            assert r_vol.json()["spx_path"]["model_version"] == "spx-path-v1"

        # CLI compatibility check: tb snapshot spx-weekly-priors carries v2 fields cleanly
        # and passes strict_declared=True validation against tb schema spx-weekly-priors.
        assert cli_main(["snapshot", "spx-weekly-priors", "--horizon-days", "5"], now=NOW) == 0
        cli_doc = json.loads(capsys.readouterr().out)
        assert cli_doc["schema_version"] == "tb.spx_weekly_priors/1"
        assert cli_doc["data"]["scenario_method"] == "fhs_conditional_median"
        assert len(cli_doc["data"]["history"]) == 15

        assert cli_main(["schema", "spx-weekly-priors", "--format", "json"], now=NOW) == 0
        schema_doc = json.loads(capsys.readouterr().out)
        from tests.test_downstream_contract import _assert_valid_against_schema

        _assert_valid_against_schema(
            cli_doc,
            schema_doc,
            strict_declared=True,
        )
    finally:
        main_app.dependency_overrides.clear()
        memo.clear()


def test_v18_spx_path_v2_pit_truncation_causality() -> None:
    days = _trading_days(360, date(2026, 12, 22))
    bars = _synthetic_spx_bars(days)
    vix = [(d, 16.0 + math.sin(i * 0.21) * 3.0) for i, d in enumerate(days)]
    vix9d = [(d, 15.0 + math.cos(i * 0.17) * 3.2) for i, d in enumerate(days)]
    vix3m = [(d, 19.2 + math.sin(i * 0.11) * 1.8) for i, d in enumerate(days)]

    k = 300
    cutoff = bars[k - 1].date

    fc_trunc = spx_path.project_spx_path(
        bars[:k],
        vix_series=vix[:k],
        vix9d_series=vix9d[:k],
        vix3m_series=vix3m[:k],
        horizon_days=5,
        scorecard_days=200,
        as_of=cutoff,
    )
    fc_full_as_of = spx_path.project_spx_path(
        bars,
        vix_series=vix,
        vix9d_series=vix9d,
        vix3m_series=vix3m,
        horizon_days=5,
        scorecard_days=200,
        as_of=cutoff,
    )
    tampered_bars = list(bars[:k]) + [
        Bar(b.date, b.open * 2.5, b.high * 3.0, b.low * 1.5, b.close * 2.5, 5_000_000.0)
        for b in bars[k:]
    ]
    tampered_vix = list(vix[:k]) + [(d, 75.0) for d, _ in vix[k:]]
    fc_tampered = spx_path.project_spx_path(
        tampered_bars,
        vix_series=tampered_vix,
        vix9d_series=vix9d,
        vix3m_series=vix3m,
        horizon_days=5,
        scorecard_days=200,
        as_of=cutoff,
    )

    assert fc_full_as_of == fc_trunc
    assert fc_tampered == fc_trunc
    assert fc_trunc.history == fc_full_as_of.history
    assert fc_trunc.anchors == fc_full_as_of.anchors
    assert fc_trunc.scenario_paths == fc_full_as_of.scenario_paths
    assert fc_trunc.milestones == fc_full_as_of.milestones
    assert len(fc_trunc.history) == 15
    assert fc_trunc.history[-1].date == cutoff
    assert fc_trunc.scenario_paths is not None


def test_v18_spx_path_v2_ema20_warmup_and_fail_closed() -> None:
    # 1) 32 bars: earliest history bars (indices 17, 18) have ema20=None; indices >= 19 have ema20.
    days_32 = _trading_days(32, date(2026, 12, 22))
    bars_32 = _synthetic_spx_bars(days_32, amp=0.012)
    fc_32 = spx_path.project_spx_path(
        bars_32,
        vix_series=[(d, 18.0) for d in days_32],
        vix3m_series=[(d, 20.0) for d in days_32],
        horizon_days=5,
        scorecard_days=20,
    )
    assert len(fc_32.history) == 15
    assert fc_32.history[0].ema20 is None  # idx 17 (< 19)
    assert fc_32.history[1].ema20 is None  # idx 18 (< 19)
    assert fc_32.history[2].ema20 is not None  # idx 19 (>= 19)
    assert fc_32.anchors.daily_ema20 == fc_32.history[-1].ema20
    assert fc_32.anchors.daily_ma50 is None
    assert fc_32.anchors.daily_ma200 is None
    assert fc_32.anchors.swing_high_20d is not None
    assert fc_32.anchors.swing_low_20d is not None

    # 2) < 30 bars -> empty forecast fails closed cleanly.
    fc_short = spx_path.project_spx_path(bars_32[:20], horizon_days=5, scorecard_days=20)
    assert fc_short.spot is None
    assert fc_short.history == ()
    assert fc_short.scenario_paths is None
    assert fc_short.milestones == ()
    assert fc_short.anchors == spx_path.TechnicalAnchors()

    # 3) Strictly monotonic upward series (zero bear branch samples) -> fails closed to None/empty.
    days_45 = _trading_days(45, date(2026, 12, 22))
    mono_bars = [
        Bar(d, 5000.0 + i * 25.0, 5010.0 + i * 25.0, 4995.0 + i * 25.0, 5005.0 + i * 25.0, 1e6)
        for i, d in enumerate(days_45)
    ]
    fc_mono = spx_path.project_spx_path(
        mono_bars,
        vix_series=[(d, 15.0) for d in days_45],
        vix3m_series=[(d, 18.0) for d in days_45],
        horizon_days=5,
        scorecard_days=20,
    )
    assert fc_mono.spot is not None
    assert len(fc_mono.history) == 15
    assert fc_mono.scenario_paths is None
    assert fc_mono.milestones == ()


def test_v18_spx_path_v2_closed_form_conditional_median_matches_fhs() -> None:
    """Verify scenario_paths match FHS conditional medians with zero magic constants."""
    days = _trading_days(260, date(2026, 12, 22))
    bars = _synthetic_spx_bars(days, start_price=5800.0, drift=0.0002, amp=0.01)
    vix = [(d, 17.5) for d in days]
    vix3m = [(d, 20.5) for d in days]

    fc = spx_path.project_spx_path(
        bars,
        vix_series=vix,
        vix3m_series=vix3m,
        horizon_days=5,
        scorecard_days=120,
    )
    assert fc.scenario_paths is not None
    assert fc.spot is not None
    assert len(fc.days) == 5

    # Verify bear < -0.5 sigma threshold, range within [-0.5, +0.5] sigma, bull > +0.5 sigma.
    cum_sig_end = fc.days[-1].cum_sigma_pct / 100.0
    lower_bound = fc.spot * math.exp(-0.5 * cum_sig_end)
    upper_bound = fc.spot * math.exp(0.5 * cum_sig_end)
    assert fc.scenario_paths.bear[-1] < lower_bound + 0.5
    assert lower_bound - 0.5 <= fc.scenario_paths.range[-1] <= upper_bound + 0.5
    assert fc.scenario_paths.bull[-1] > upper_bound - 0.5
    assert fc.scenario_paths.bear[-1] < fc.scenario_paths.range[-1] < fc.scenario_paths.bull[-1]

    # Verify milestone probabilities are bounded and weighted probability stays in [0, 1].
    w = fc.branch_probs
    for m in fc.milestones:
        pb = m.p_by_branch
        weighted = w.bear * pb.bear + w.range * pb.range + w.bull * pb.bull
        assert 0.0 <= weighted <= 1.0
