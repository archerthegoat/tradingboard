"""Sidecar tests for compact `expected_ranges` summary (SPX/SPY/QQQ only)."""

from __future__ import annotations

from sidecar import server, tool_harness


def _sample_vol_payload() -> dict[str, object]:
    return {
        "as_of": "2026-11-05",
        "iv_curve": {
            "points": [{"key": "VIX", "value": 16.4}],
            "ratios": [{"key": "VIX_VIX3M", "ratio": 0.91}],
        },
        "vix1d": {"value": 12.1},
        "vvix": {"value": 91.5, "pct_1y": 48.0},
        "weekly_implied_move_pct": {"spx_1w_pct": 2.27, "ndx_1w_pct": 2.95},
        "gex": {
            "available": True,
            "value": 5.07,
            "regime": "positive_dampening",
            "pct_1y": 72.4,
            "dix_pct": 43.1,
        },
        "expected_ranges": {
            "basis": "gex_calibrated_statistical_dispersion_not_sr_wall",
            "min_regime_obs": 60,
            "disclaimer": "统计学波动标尺，非支撑阻力墙或方向预测；QQQ 沿用 SPX 净 Gamma 体制代理",
            "symbols": [
                {
                    "symbol": "SPX",
                    "label": "标普500指数",
                    "as_of": "2026-11-05",
                    "close": 5800.0,
                    "iv_key": "VIX",
                    "gex_regime": "positive_dampening",
                    "gex_proxy": None,
                    "horizons": [
                        {
                            "horizon_days": 1,
                            "calibrated": True,
                            "regime_obs_count": 120,
                            "raw_sigma_pct": 1.03,
                            "raw_1sigma": {"low": 5740.0, "high": 5860.0, "width_pct": 2.07},
                            "gex_band_68": {"low": 5755.0, "high": 5845.0, "width_pct": 1.55},
                            "event_1d_iv_key": "VIX1D",
                            "event_1d_sigma_pct": 0.76,
                        },
                        {
                            "horizon_days": 5,
                            "calibrated": False,
                            "regime_obs_count": 40,
                            "raw_sigma_pct": 2.27,
                            "raw_1sigma": {"low": 5668.0, "high": 5932.0, "width_pct": 4.55},
                            "gex_band_68": None,
                        },
                    ],
                    "prior_1d_check": {
                        "prior_as_of": "2026-11-04",
                        "band_source": "gex_band_68",
                        "status": "in_band",
                        "realized_z": 0.34,
                        "intraday_breach": "none",
                    },
                },
                {
                    "symbol": "QQQ",
                    "label": "纳指100 ETF",
                    "as_of": "2026-11-05",
                    "close": 500.0,
                    "iv_key": "VXN",
                    "gex_regime": "positive_dampening",
                    "gex_proxy": "SM_SPX_GEX",
                    "horizons": [
                        {
                            "horizon_days": 1,
                            "calibrated": False,
                            "regime_obs_count": 20,
                            "raw_sigma_pct": 1.38,
                            "raw_1sigma": {"low": 493.1, "high": 506.9, "width_pct": 2.76},
                            "gex_band_68": None,
                        }
                    ],
                    "prior_1d_check": None,
                },
                {
                    "symbol": "IWM",
                    "label": "罗素2000 ETF",
                    "as_of": "2026-11-05",
                    "close": 220.0,
                    "iv_key": "VIX",
                    "gex_regime": "positive_dampening",
                    "horizons": [
                        {
                            "horizon_days": 1,
                            "calibrated": False,
                            "regime_obs_count": 10,
                            "raw_sigma_pct": 1.2,
                            "raw_1sigma": {"low": 217.0, "high": 223.0, "width_pct": 2.7},
                        }
                    ],
                },
            ],
        },
    }


def test_expected_ranges_summary_surfaces_compactly_without_iwm():
    payload = _sample_vol_payload()
    extracted = tool_harness._extract_vol_event_risk(payload)
    er = extracted["expected_ranges"]
    assert set(er["symbols"].keys()) == {"SPX", "QQQ"}
    assert "IWM" not in er["symbols"]

    spx = er["symbols"]["SPX"]
    assert spx["horizons"]["1d"]["band_source"] == "gex_band_68"
    assert spx["horizons"]["1d"]["low"] == 5755.0
    assert spx["horizons"]["1d"]["high"] == 5845.0
    assert spx["horizons"]["1d"]["event_1d_iv_key"] == "VIX1D"
    assert spx["horizons"]["5d"]["band_source"] == "raw_1sigma"
    assert spx["prior_1d_check"]["status"] == "in_band"
    assert er["symbols"]["QQQ"]["gex_proxy"] == "SM_SPX_GEX"

    metrics, _sub, extra = tool_harness._extract_screen_metrics(
        "volatility",
        payload,
        client=None,  # type: ignore[arg-type]
    )
    by_label = {m["label"]: m["value"] for m in metrics}
    assert by_label["SPX 1D区间"] == "5755.00–5845.00 (校准)"
    assert by_label["QQQ 1D区间"] == "493.10–506.90 (纯IV)"
    assert by_label["SPX 昨日检验"] == "落在带内 (+0.34σ)"
    assert "expected_ranges" in extra

    _as_of, facts, _h = server._build_daily_brief_facts({}, {}, payload)
    assert "expected_ranges" in facts["volatility"]
    assert "IWM" not in facts["volatility"]["expected_ranges"]["symbols"]


def test_expected_ranges_summary_omitted_when_absent():
    vol_absent = {
        "as_of": "2026-11-05",
        "iv_curve": {"points": [{"key": "VIX", "value": 16.4}], "ratios": []},
        "expected_ranges": None,
    }
    extracted = tool_harness._extract_vol_event_risk(vol_absent)
    assert "expected_ranges" not in extracted

    metrics, _sub, extra = tool_harness._extract_screen_metrics(
        "volatility",
        vol_absent,
        client=None,  # type: ignore[arg-type]
    )
    assert all("1D区间" not in m["label"] and "昨日检验" not in m["label"] for m in metrics)
    assert "expected_ranges" not in extra
