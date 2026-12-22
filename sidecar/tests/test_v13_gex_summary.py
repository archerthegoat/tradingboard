"""Sidecar tests confirming SPX GEX/DIX summary surfaces only when available."""

from __future__ import annotations

from sidecar import server, tool_harness


def test_vol_event_risk_and_screen_metrics_surface_gex_when_available():
    vol_available = {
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
    }
    extracted = tool_harness._extract_vol_event_risk(vol_available)
    assert extracted["spx_gex"] == {
        "gex_bn": 5.07,
        "gex_regime": "positive_dampening",
        "gex_pct_1y": 72.4,
        "dix_pct": 43.1,
    }

    metrics, _sub, _extra = tool_harness._extract_screen_metrics(
        "volatility",
        vol_available,
        client=None,  # type: ignore[arg-type]
    )
    by_label = {m["label"]: m["value"] for m in metrics}
    assert by_label["SPX GEX"] == "+5.07B · 正Gamma压波"
    assert by_label["SPX DIX"] == "43.1%"

    _as_of, facts, _h = server._build_daily_brief_facts({}, {}, vol_available)
    assert facts["volatility"]["spx_gex"]["gex_bn"] == 5.07


def test_vol_event_risk_and_daily_brief_omit_gex_when_unavailable():
    vol_unavailable = {
        "as_of": "2026-11-05",
        "iv_curve": {
            "points": [{"key": "VIX", "value": 16.4}],
            "ratios": [{"key": "VIX_VIX3M", "ratio": 0.91}],
        },
        "gex": {
            "available": False,
            "value": None,
            "regime": "unavailable",
            "pct_1y": None,
            "dix_pct": None,
        },
    }
    extracted = tool_harness._extract_vol_event_risk(vol_unavailable)
    assert "spx_gex" not in extracted

    metrics, _sub, _extra = tool_harness._extract_screen_metrics(
        "volatility",
        vol_unavailable,
        client=None,  # type: ignore[arg-type]
    )
    assert all("GEX" not in m["label"] and "DIX" not in m["label"] for m in metrics)

    _as_of, facts, _h = server._build_daily_brief_facts({}, {}, vol_unavailable)
    assert "spx_gex" not in facts["volatility"]
