"""Offline tests for CME FedWatch-style discrete 25bp Fed rate path probabilities."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db, deps
from app.data import store
from app.domain import fed_rate_path
from app.domain.bars import Bar
from app.main import app
from app.screens import memo

FIXED_NOW = datetime(2026, 12, 22, 21, 0, tzinfo=UTC)


def _bucket_map(
    buckets: tuple[fed_rate_path.RateStepProbability, ...],
) -> dict[int, fed_rate_path.RateStepProbability]:
    return {b.delta_bp: b for b in buckets}


def _weighted_expected_rate(buckets: tuple[fed_rate_path.RateStepProbability, ...]) -> float:
    return sum(b.midpoint * b.probability_pct / 100.0 for b in buckets)


@pytest.mark.parametrize(
    ("current_mid", "delta_bp", "expected_probs", "expected_modal", "expected_steps"),
    [
        (4.375, -75, {-75: 100.0}, -75, [-75, -50, -25, 0, 25, 50]),
        (4.375, -60, {-75: 40.0, -50: 60.0}, -50, [-75, -50, -25, 0, 25, 50]),
        (4.375, -50, {-50: 100.0}, -50, [-50, -25, 0, 25, 50]),
        (4.375, -25, {-25: 100.0}, -25, [-50, -25, 0, 25, 50]),
        (4.375, -10, {-25: 40.0, 0: 60.0}, 0, [-50, -25, 0, 25, 50]),
        (4.375, 0, {0: 100.0}, 0, [-50, -25, 0, 25, 50]),
        (4.375, 12.5, {0: 50.0, 25: 50.0}, 0, [-50, -25, 0, 25, 50]),
        (4.375, 14, {0: 44.0, 25: 56.0}, 25, [-50, -25, 0, 25, 50]),
        (4.375, 25, {25: 100.0}, 25, [-50, -25, 0, 25, 50]),
        (4.375, 38, {25: 48.0, 50: 52.0}, 50, [-50, -25, 0, 25, 50]),
        (4.375, 75, {75: 100.0}, 75, [-50, -25, 0, 25, 50, 75]),
    ],
)
def test_step_buckets_exact_sum_expected_rate_and_labels(
    current_mid: float,
    delta_bp: float,
    expected_probs: dict[int, float],
    expected_modal: int,
    expected_steps: list[int],
) -> None:
    implied = round(current_mid + delta_bp / 100.0, 4)
    buckets, modal = fed_rate_path._build_step_buckets(current_mid, implied)

    assert [b.delta_bp for b in buckets] == expected_steps
    assert modal == expected_modal
    assert sum(b.probability_pct for b in buckets) == 100.0
    assert abs(_weighted_expected_rate(buckets) - implied) < 0.005

    by_bp = _bucket_map(buckets)
    for step_bp, bucket in by_bp.items():
        assert bucket.probability_pct == expected_probs.get(step_bp, 0.0)
        assert bucket.target_lower == round(current_mid + step_bp / 100.0 - 0.125, 4)
        assert bucket.target_upper == round(current_mid + step_bp / 100.0 + 0.125, 4)
        assert bucket.midpoint == round(current_mid + step_bp / 100.0, 4)
        if step_bp == 0:
            assert bucket.label_zh == "维持 0bp"
        elif step_bp < 0:
            assert bucket.label_zh == f"降息 {step_bp}bp"
        else:
            assert bucket.label_zh == f"加息 +{step_bp}bp"


def test_step_buckets_dense_sweep_preserves_sum_and_expectation() -> None:
    current_mid = 4.125
    for tenth_bp in range(-1000, 1001, 7):
        implied = round(current_mid + tenth_bp / 1000.0, 4)
        buckets, _ = fed_rate_path._build_step_buckets(current_mid, implied)
        assert sum(b.probability_pct for b in buckets) == 100.0
        assert abs(_weighted_expected_rate(buckets) - implied) < 0.005
        assert [b.delta_bp for b in buckets] == sorted(b.delta_bp for b in buckets)


def test_zq_primary_distribution_uses_target_mid_and_keeps_legacy_effr_fields() -> None:
    # target_mid=4.375, EFFR=4.33; +1m=+14bp, +3m=0bp, +6m=+38bp, +12m=-75bp vs target_mid
    summary = fed_rate_path.build_fed_rate_path(
        as_of="2026-12-18",
        target_lower=4.25,
        target_upper=4.50,
        effr=4.33,
        sofr=4.31,
        iorb=4.40,
        ust_3m=("2026-12-18", 4.10),
        ust_6m=("2026-12-18", 3.90),
        ust_1y=("2026-12-18", 3.50),
        ust_2y=("2026-12-18", 3.63),
        futures_series={
            "FF_FUT_202701": [("2026-12-18", 4.515), ("2026-12-29", 1.00)],  # future obs ignored
            "FF_FUT_202703": [("2026-12-18", 4.375)],
            "FF_FUT_202706": [("2026-12-18", 4.755)],
            "FF_FUT_202712": [("2026-12-18", 3.625)],
        },
    )
    assert summary.pricing_source == "zq_futures"
    assert "ZQ" in summary.pricing_source_note_zh
    # Legacy ZQ/EFFR fields remain strictly unchanged.
    assert summary.baseline_source == "EFFR"
    assert summary.baseline_rate == 4.33
    assert summary.terminal_6m_rate == 4.755
    assert summary.terminal_12m_rate == 3.625
    assert summary.priced_cuts_12m_bp == 70.5

    by_h = {h.horizon_key: h for h in summary.horizon_distributions}
    assert list(by_h) == ["1m", "3m", "6m", "12m"]
    assert by_h["1m"].target_date == "2027-01"
    assert by_h["1m"].label_zh == "1个月 / 下次"
    assert by_h["1m"].delta_vs_current_bp == 14.0
    assert by_h["1m"].modal_step_bp == 25
    assert _bucket_map(by_h["1m"].buckets)[0].probability_pct == 44.0
    assert _bucket_map(by_h["1m"].buckets)[25].probability_pct == 56.0
    assert by_h["3m"].modal_step_bp == 0
    assert _bucket_map(by_h["3m"].buckets)[0].probability_pct == 100.0
    assert by_h["6m"].modal_step_bp == 50
    assert _bucket_map(by_h["6m"].buckets)[25].probability_pct == 48.0
    assert _bucket_map(by_h["6m"].buckets)[50].probability_pct == 52.0
    assert by_h["12m"].modal_step_bp == -75
    assert _bucket_map(by_h["12m"].buckets)[-75].probability_pct == 100.0
    for h in summary.horizon_distributions:
        assert sum(b.probability_pct for b in h.buckets) == 100.0
        assert abs(_weighted_expected_rate(h.buckets) - h.implied_rate) < 0.005


def test_ust_curve_fallback_and_pit_truncation() -> None:
    # Future UST 1Y observation must be excluded by as_of PIT guard.
    fallback = fed_rate_path.build_fed_rate_path(
        as_of="2026-12-18",
        target_lower=4.00,
        target_upper=4.25,
        effr=4.14,
        sofr=4.12,
        iorb=4.15,
        ust_3m=("2026-12-18", 4.265),  # +14bp vs 4.125 target_mid
        ust_6m=("2026-12-18", 4.505),  # +38bp vs 4.125 target_mid
        ust_1y=("2026-12-19", 2.00),  # future date -> filtered out
        ust_2y=("2026-12-18", 3.90),
        futures_series={},
    )
    assert fallback.pricing_source == "ust_curve_fallback"
    assert "美债短端收益率曲线" in fallback.pricing_source_note_zh
    assert fallback.terminal_6m_rate is None
    assert fallback.terminal_12m_rate is None
    assert fallback.priced_cuts_12m_bp is None
    assert [h.horizon_key for h in fallback.horizon_distributions] == ["3m", "6m"]
    assert fallback.horizon_distributions[0].target_date is None
    assert fallback.horizon_distributions[0].modal_step_bp == 25
    assert _bucket_map(fallback.horizon_distributions[0].buckets)[0].probability_pct == 44.0
    assert _bucket_map(fallback.horizon_distributions[0].buckets)[25].probability_pct == 56.0
    assert fallback.horizon_distributions[1].modal_step_bp == 50
    assert _bucket_map(fallback.horizon_distributions[1].buckets)[25].probability_pct == 48.0
    assert _bucket_map(fallback.horizon_distributions[1].buckets)[50].probability_pct == 52.0

    # When ZQ only has a +9m contract (no match for 1/3/6/12m), fall back cleanly to UST.
    no_zq_horizon = fed_rate_path.build_fed_rate_path(
        as_of="2026-12-18",
        target_lower=None,
        target_upper=None,
        effr=4.25,
        sofr=None,
        iorb=None,
        ust_3m=None,
        ust_6m=None,
        ust_1y=("2026-12-18", 4.00),
        ust_2y=None,
        futures_series={"FF_FUT_202709": [("2026-12-18", 4.10)]},
    )
    assert no_zq_horizon.pricing_source == "ust_curve_fallback"
    assert [h.horizon_key for h in no_zq_horizon.horizon_distributions] == ["12m"]
    assert no_zq_horizon.horizon_distributions[0].modal_step_bp == -25
    assert no_zq_horizon.priced_cuts_12m_bp == 25.0
    assert no_zq_horizon.priced_cuts_12m_steps == 1.0
    assert "美债短端估算" in no_zq_horizon.stance_label_zh

    # When both ZQ and UST are missing (or future-only), report unavailable cleanly.
    unavailable = fed_rate_path.build_fed_rate_path(
        as_of="2026-12-18",
        target_lower=4.00,
        target_upper=4.25,
        effr=4.14,
        sofr=None,
        iorb=None,
        ust_3m=("2026-12-20", 4.25),
        ust_6m=("2026-12-20", 4.00),
        ust_1y=("2026-12-20", 3.75),
        ust_2y=None,
        futures_series={"FF_FUT_202706": [("2026-12-20", 3.50)]},
    )
    assert unavailable.pricing_source == "unavailable"
    assert unavailable.horizon_distributions == ()
    assert "无法计算" in unavailable.pricing_source_note_zh


@pytest.fixture()
def market_prob_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "w5_fed_prob.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    db.reset_init_cache()
    memo.clear()
    conn = db.connect(db_file)
    try:
        store.ensure_instrument(conn, "SPX", "index", "S&P 500")
        store.ensure_instrument(conn, "US3M", "rate", "3M Treasury")
        store.upsert_bars(
            conn,
            "SPX",
            [Bar("2026-12-22", 6000.0, 6025.0, 5995.0, 6015.0, None)],
            "synthetic",
            "2026-12-22T21:00:00Z",
        )
        store.upsert_bars(
            conn,
            "US3M",
            [
                Bar("2026-12-22", 4.265, 4.265, 4.265, 4.265, None),
                Bar("2026-12-29", 2.00, 2.00, 2.00, 2.00, None),
            ],
            "synthetic",
            "2026-12-22T21:00:00Z",
        )
        store.upsert_series(conn, "FED_TARGET_LOWER", [("2026-12-22", 4.00)], "syn", "t")
        store.upsert_series(conn, "FED_TARGET_UPPER", [("2026-12-22", 4.25)], "syn", "t")
        store.upsert_series(conn, "FED_EFFR", [("2026-12-22", 4.14)], "syn", "t")
        store.upsert_series(
            conn,
            "UST_6M",
            [("2026-12-22", 4.375), ("2026-12-29", 1.50)],
            "syn",
            "t",
        )
        store.upsert_series(
            conn,
            "UST_1Y",
            [("2026-12-29", 1.25)],  # strictly future -> must be omitted
            "syn",
            "t",
        )
        conn.commit()
    finally:
        conn.close()

    app.dependency_overrides[deps.get_now] = lambda: FIXED_NOW
    client = TestClient(app)
    try:
        yield client, db_file
    finally:
        app.dependency_overrides.clear()
        memo.clear()
        db.reset_init_cache()


def test_market_screen_serializes_ust_fallback_then_zq_primary(
    market_prob_env: tuple[TestClient, Path],
) -> None:
    client, db_file = market_prob_env

    # 1) Without ZQ contracts, /api/screens/market emits ust_curve_fallback and drops future 1Y.
    resp_ust = client.get("/api/screens/market")
    assert resp_ust.status_code == 200
    frp_ust = resp_ust.json()["fed_rate_path"]
    assert frp_ust["pricing_source"] == "ust_curve_fallback"
    assert [h["horizon_key"] for h in frp_ust["horizon_distributions"]] == ["3m", "6m"]
    h3m = frp_ust["horizon_distributions"][0]
    assert h3m["modal_step_bp"] == 25
    assert sum(b["probability_pct"] for b in h3m["buckets"]) == 100.0
    assert (
        abs(
            sum(b["midpoint"] * b["probability_pct"] / 100.0 for b in h3m["buckets"])
            - h3m["implied_rate"]
        )
        < 0.005
    )

    # 2) Once ZQ futures land, /api/screens/market promotes pricing_source to zq_futures.
    conn = db.connect(db_file)
    try:
        store.upsert_series(
            conn,
            "FF_FUT_202701",
            [("2026-12-22", 4.125), ("2026-12-29", 6.00)],
            "syn",
            "t",
        )
        store.upsert_series(conn, "FF_FUT_202703", [("2026-12-22", 4.505)], "syn", "t")
        store.upsert_series(conn, "FF_FUT_202706", [("2026-12-22", 3.875)], "syn", "t")
        store.upsert_series(conn, "FF_FUT_202712", [("2026-12-22", 3.375)], "syn", "t")
        conn.commit()
    finally:
        conn.close()
    memo.clear()

    resp_zq = client.get("/api/screens/market")
    assert resp_zq.status_code == 200
    frp_zq = resp_zq.json()["fed_rate_path"]
    assert frp_zq["pricing_source"] == "zq_futures"
    assert [h["horizon_key"] for h in frp_zq["horizon_distributions"]] == [
        "1m",
        "3m",
        "6m",
        "12m",
    ]
    by_h = {h["horizon_key"]: h for h in frp_zq["horizon_distributions"]}
    assert by_h["1m"]["target_date"] == "2027-01"
    assert by_h["1m"]["modal_step_bp"] == 0
    assert by_h["3m"]["modal_step_bp"] == 50
    assert by_h["6m"]["modal_step_bp"] == -25
    assert by_h["12m"]["modal_step_bp"] == -75
    assert by_h["12m"]["buckets"][0]["delta_bp"] == -75
    assert by_h["12m"]["buckets"][0]["probability_pct"] == 100.0
    for h in frp_zq["horizon_distributions"]:
        assert sum(b["probability_pct"] for b in h["buckets"]) == 100.0
        assert (
            abs(
                sum(b["midpoint"] * b["probability_pct"] / 100.0 for b in h["buckets"])
                - h["implied_rate"]
            )
            < 0.005
        )
