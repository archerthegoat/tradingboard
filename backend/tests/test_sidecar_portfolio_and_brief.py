"""Wave 1 Sidecar Portfolio Overlay, Structured Morning Brief & Bridge Scheduler Template Tests.

Hard invariants verified (`BARE_IF_LIMIT = 0`):
- Strictly percentage-only privacy wall: ZERO dollars, shares, cost basis, NLV, PnL, or account IDs.
- Synthetic symbols ONLY (`STOCK_A`, `STOCK_B`, `STOCK_C`, `STOCK_D`, `ETF_BROAD`).
- Fail-closed rejection of any forbidden private field with zero local path echo.
- Composite morning-brief cache key `(generation, holdings_as_of, latest_news_id)`.
- Deterministic fallback when DeepSeek is unconfigured or times out.
- Open-source launchd/systemd bridge templates free of hardcoded personal paths or secrets.
"""

from __future__ import annotations

import ast
import json
import plistlib
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
else:
    pass

from sidecar import context_pack, deepseek_client, holdings_overlay, server  # noqa: E402


class _FakeHTTPResponse:
    def __init__(self, payload: Any, *, status: int = 200) -> None:
        self.status = status
        self._raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.headers = {"Content-Type": "application/json"}

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


def _sample_radar_payload() -> dict[str, Any]:
    return {
        "schema_version": "tb.radar/1",
        "as_of": "2026-12-17",
        "combined_exposure_pct": 60.0,
        "daily_verdict": {
            "posture_code": "cautious",
            "posture_label": "谨慎防守",
            "headline": "信用利差小幅走阔，控制高贝塔敞口",
            "stress_score": 4,
            "n_risk_warnings": 1,
            "combined_exposure_pct": 60.0,
            "exposure_delta_pp": -10.0,
            "warning_banner": {
                "kind": "risk_warning",
                "title": "波动率期限结构趋平",
                "detail": "VIX/VIX3M 接近 0.95 阈值，需保持纪律。",
            },
        },
        "collateral_state": {
            "state_code": "state_2",
            "label_zh": "状态 2 · 抵押品偏紧",
            "summary_zh": "黄金与美债同步承压",
            "cashification_signals": ["TLT_DRAWDOWN"],
        },
        "vol_term_hysteresis": {
            "term_state": "flat",
            "throttle_active": True,
            "streak_label": "1/2",
        },
        "watchlist_overview": [
            {
                "symbol": "STOCK_A",
                "list_bucket": "portfolio",
                "ret_1d_pct": -4.6,
                "fired_trigger_count": 2,
                "active_trigger_count": 3,
                "has_pending_dossier": False,
            },
            {
                "symbol": "STOCK_B",
                "list_bucket": "portfolio",
                "ret_1d_pct": 1.2,
                "fired_trigger_count": 0,
                "active_trigger_count": 2,
                "has_pending_dossier": True,
            },
            {
                "symbol": "ETF_BROAD",
                "list_bucket": "portfolio",
                "ret_1d_pct": 0.4,
                "fired_trigger_count": 0,
                "active_trigger_count": 0,
                "has_pending_dossier": False,
            },
            {
                "symbol": "STOCK_C",
                "list_bucket": "plan",
                "ret_1d_pct": 0.8,
                "fired_trigger_count": 0,
                "active_trigger_count": 1,
                "has_pending_dossier": False,
            },
        ],
        "watchlist_alerts": [
            {
                "symbol": "STOCK_A",
                "list_bucket": "portfolio",
                "kind": "trigger_hit",
                "severity": "high",
                "title": "STOCK_A 触发下沿复核位",
                "detail": "回撤超过设定阈值",
            },
            {
                "symbol": "STOCK_WATCH",
                "list_bucket": "plan",
                "kind": "valuation_extreme_low",
                "severity": "medium",
                "title": "STOCK_WATCH 估值进入 5Y 低位",
                "detail": "PE 分位 12%",
            },
        ],
        "pending_dossier_reviews": [{"symbol": "STOCK_B"}],
    }


def _sample_valuation_payload() -> dict[str, Any]:
    return {
        "rows": [
            {"symbol": "STOCK_A", "sector": "Technology", "ret_1d_pct": -4.6},
            {"symbol": "STOCK_B", "sector": "Technology", "ret_1d_pct": 1.2},
            {"symbol": "STOCK_C", "sector": "Healthcare", "ret_1d_pct": 0.8},
            {
                "symbol": "ETF_BROAD",
                "sector_context": {"sector_etf_label": "Broad Market ETF"},
                "ret_1d_pct": 0.4,
            },
        ]
    }


def _sample_news_payload(news_id: int = 101) -> dict[str, Any]:
    return {
        "briefs": [
            {
                "id": news_id,
                "scope": "ticker",
                "symbol": "STOCK_A",
                "catalyst_type": "earnings",
                "sentiment": -1,
                "importance": 4,
                "title": "STOCK_A 季报指引低于预期",
                "summary": "毛利率指引下修",
                "tags": ["earnings"],
                "source_name": "synthetic-wire",
                "published_at": "2026-12-17T12:00:00Z",
            },
            {
                "id": news_id - 1,
                "scope": "ticker",
                "symbol": "STOCK_C",
                "catalyst_type": "policy",
                "sentiment": 1,
                "importance": 3,
                "title": "STOCK_C 行业政策利好",
                "summary": "审批加速",
                "tags": ["policy"],
                "source_name": "synthetic-wire",
                "published_at": "2026-12-17T10:00:00Z",
            },
        ]
    }


def _write_valid_holdings(path: Path, *, as_of: str = "2026-12-17") -> None:
    payload = {
        "as_of": as_of,
        "cash_weight_pct": 20.0,
        "positions": [
            {"ticker": "ETF_BROAD", "asset_class": "etf", "weight_pct": 30.0},
            {"ticker": "STOCK_A", "asset_class": "equity", "weight_pct": 22.0},
            {"ticker": "STOCK_B", "asset_class": "equity", "weight_pct": 16.0},
            {"ticker": "STOCK_C", "asset_class": "equity", "weight_pct": 8.0},
            {"ticker": "STOCK_D", "asset_class": "equity", "weight_pct": 4.0},
        ],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_portfolio_summary_unconfigured_returns_inactive_schema(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(holdings_overlay.PRIVATE_HOLDINGS_ENV, raising=False)
    for key in ("TB_HUMAN_TOKEN", "TB_WRITE_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(key, raising=False)

    app = server.create_app(server.SidecarRuntime(holdings_file=None), enforce_isolation=True)
    with TestClient(app) as tc:
        resp = tc.get("/ai/portfolio/summary")
        assert resp.status_code == 200
        assert resp.json() == {
            "active": False,
            "as_of": None,
            "stale_days": None,
            "cash_weight_pct": None,
            "invested_weight_pct": None,
            "top3_weight_pct": None,
            "top5_weight_pct": None,
            "promoted_target_exposure_pct": None,
            "exposure_gap_pct": None,
            "positions": [],
            "sector_weights": [],
            "warnings": [],
        }
        health = tc.get("/ai/health")
        assert health.status_code == 200
        assert health.json()["holdings_overlay_active"] is False
        assert health.json()["holdings_as_of"] is None


def test_portfolio_summary_active_joins_core_and_enforces_percentage_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ("TB_HUMAN_TOKEN", "TB_WRITE_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(key, raising=False)

    holdings_file = tmp_path / "weights.json"
    _write_valid_holdings(holdings_file, as_of="2026-12-17")

    def _opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        url = req.full_url
        if url.endswith("/api/status"):
            return _FakeHTTPResponse({"generation": 12, "as_of": "2026-12-17"})
        elif url.endswith("/api/screens/radar"):
            return _FakeHTTPResponse(_sample_radar_payload())
        elif url.endswith("/api/screens/valuation"):
            return _FakeHTTPResponse(_sample_valuation_payload())
        elif "/api/news/briefs" in url:
            return _FakeHTTPResponse(_sample_news_payload(101))
        else:
            return _FakeHTTPResponse({"ok": True})

    tb_cli = context_pack.TradingBoardReadClient(base_url="http://127.0.0.1:4200", opener=_opener)
    rt = server.SidecarRuntime(tb_client=tb_cli, holdings_file=holdings_file)
    app = server.create_app(rt, enforce_isolation=True)

    with TestClient(app) as tc:
        resp = tc.get("/ai/portfolio/summary")
        assert resp.status_code == 200
        data = resp.json()

        assert data["active"] is True
        assert data["as_of"] == "2026-12-17"
        assert isinstance(data["stale_days"], int) and data["stale_days"] >= 0
        assert data["cash_weight_pct"] == 20.0
        assert data["invested_weight_pct"] == 80.0
        assert data["top3_weight_pct"] == 68.0
        assert data["top5_weight_pct"] == 80.0
        assert data["promoted_target_exposure_pct"] == 60.0
        assert data["exposure_gap_pct"] == 20.0

        positions = data["positions"]
        assert [p["ticker"] for p in positions] == [
            "STOCK_A",
            "STOCK_B",
            "STOCK_C",
            "ETF_BROAD",
            "STOCK_D",
        ]
        assert [p["severity"] for p in positions] == [
            "red",
            "yellow",
            "yellow",
            "green",
            "green",
        ]
        pos_a = positions[0]
        assert pos_a["weight_pct"] == 22.0
        assert pos_a["sector"] == "Technology"
        assert pos_a["bucket"] == "portfolio"
        assert pos_a["ret_1d_pct"] == -4.6
        assert pos_a["fired_trigger_count"] == 2
        assert pos_a["active_trigger_count"] == 3
        assert pos_a["has_pending_dossier"] is False
        assert pos_a["catalyst_count_72h"] == 1

        # Sector weights aggregated and sorted descending.
        assert data["sector_weights"] == [
            {"sector": "Technology", "weight_pct": 38.0, "count": 2},
            {"sector": "Broad Market ETF", "weight_pct": 30.0, "count": 1},
            {"sector": "Healthcare", "weight_pct": 8.0, "count": 1},
            {"sector": "Unclassified", "weight_pct": 4.0, "count": 1},
        ]

        # Strict percentage-only schema: zero forbidden keys anywhere in response.
        serialized = json.dumps(data, ensure_ascii=False).lower()
        for bad_token in (
            "market_value",
            "nlv",
            "cost_basis",
            "shares",
            "quantity",
            "account_id",
            "pnl",
            "usd",
        ):
            assert bad_token not in serialized

        # /ai/health exposes holdings_as_of.
        health = tc.get("/ai/health")
        assert health.status_code == 200
        assert health.json()["holdings_overlay_active"] is True
        assert health.json()["holdings_as_of"] == "2026-12-17"


@pytest.mark.parametrize(
    "bad_key",
    ["market_value_usd", "shares", "cost_basis", "nlv", "unrealized_pnl", "account_id"],
)
def test_portfolio_summary_rejects_forbidden_keys_fail_closed_no_path_leak(
    bad_key: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ("TB_HUMAN_TOKEN", "TB_WRITE_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(key, raising=False)

    secret_dir = tmp_path / "private_sentinel_vault"
    secret_dir.mkdir()
    bad_file = secret_dir / "leaked_holdings.json"
    bad_file.write_text(
        json.dumps(
            {
                "as_of": "2026-12-17",
                "cash_weight_pct": 10.0,
                "positions": [
                    {
                        "ticker": "STOCK_A",
                        "asset_class": "equity",
                        "weight_pct": 90.0,
                        bad_key: 12345,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    app = server.create_app(server.SidecarRuntime(holdings_file=bad_file), enforce_isolation=True)
    with TestClient(app) as tc:
        resp = tc.get("/ai/portfolio/summary")
        assert resp.status_code == 422
        assert str(tmp_path) not in resp.text
        assert "private_sentinel_vault" not in resp.text
        assert "leaked_holdings.json" not in resp.text


def test_morning_brief_deterministic_fallback_and_composite_cache_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in (
        "TB_HUMAN_TOKEN",
        "TB_WRITE_TOKEN",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "DEEPSEEK_API_KEY",
        "DEEPSEEK_KEY_FILE",
    ):
        monkeypatch.delenv(key, raising=False)

    holdings_file = tmp_path / "weights.json"
    _write_valid_holdings(holdings_file, as_of="2026-12-17")

    state = {"gen": 50, "news_id": 200, "radar_calls": 0}

    def _opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        url = req.full_url
        if url.endswith("/api/status"):
            return _FakeHTTPResponse({"generation": state["gen"], "as_of": "2026-12-17"})
        elif url.endswith("/api/screens/radar"):
            state["radar_calls"] += 1
            return _FakeHTTPResponse(_sample_radar_payload())
        elif url.endswith("/api/screens/valuation"):
            return _FakeHTTPResponse(_sample_valuation_payload())
        elif "/api/news/briefs" in url:
            return _FakeHTTPResponse(_sample_news_payload(state["news_id"]))
        else:
            return _FakeHTTPResponse({"ok": True})

    tb_cli = context_pack.TradingBoardReadClient(base_url="http://127.0.0.1:4200", opener=_opener)
    rt = server.SidecarRuntime(
        tb_client=tb_cli,
        holdings_file=holdings_file,
        cache_dir=tmp_path / "cache",
    )
    app = server.create_app(rt, enforce_isolation=True)

    with TestClient(app) as tc:
        # 1. DeepSeek unconfigured -> HTTP 200 deterministic_fallback with full structured payload.
        r1 = tc.get("/ai/morning-brief")
        assert r1.status_code == 200
        d1 = r1.json()
        for required_key in (
            "cached",
            "generation",
            "as_of",
            "tb_data_hash",
            "citation",
            "model",
            "generated_at",
            "brief_md",
            "holdings_overlay_active",
            "oos_accessed",
            "structured",
        ):
            assert required_key in d1
        assert d1["cached"] is False
        assert d1["model"] == "deterministic_fallback"
        assert d1["oos_accessed"] is False
        assert d1["holdings_overlay_active"] is True
        st = d1["structured"]
        assert st["source"] == "deterministic_fallback"
        assert isinstance(st["delta_points"], list) and len(st["delta_points"]) >= 2
        assert isinstance(st["impact_rows"], list) and len(st["impact_rows"]) >= 1
        assert st["impact_rows"][0]["ticker"] == "STOCK_A"
        assert st["impact_rows"][0]["severity"] == "red"
        assert isinstance(st["prior_verdict_check"], str) and st["prior_verdict_check"]
        assert isinstance(st["bear_case"], list) and len(st["bear_case"]) >= 1
        assert isinstance(st["suggested_actions"], list) and len(st["suggested_actions"]) >= 1
        calls_after_1 = state["radar_calls"]

        # 2. Same (generation, holdings_as_of, latest_news_id) -> cache hit!
        r2 = tc.get("/ai/morning-brief")
        assert r2.status_code == 200
        assert r2.json()["cached"] is True
        assert state["radar_calls"] == calls_after_1

        # 3. Holdings as_of changes -> auto-refreshes!
        _write_valid_holdings(holdings_file, as_of="2026-12-18")
        r3 = tc.get("/ai/morning-brief")
        assert r3.status_code == 200
        assert r3.json()["cached"] is False
        assert state["radar_calls"] == calls_after_1 + 1

        # 4. latest_news_id changes -> auto-refreshes!
        state["news_id"] = 201
        r4 = tc.get("/ai/morning-brief")
        assert r4.status_code == 200
        assert r4.json()["cached"] is False
        assert state["radar_calls"] == calls_after_1 + 2


def test_morning_brief_llm_structured_parse_and_timeout_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ("TB_HUMAN_TOKEN", "TB_WRITE_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(key, raising=False)

    holdings_file = tmp_path / "weights.json"
    _write_valid_holdings(holdings_file, as_of="2026-12-17")

    def _tb_opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        url = req.full_url
        if url.endswith("/api/status"):
            return _FakeHTTPResponse({"generation": 77, "as_of": "2026-12-17"})
        elif url.endswith("/api/screens/radar"):
            return _FakeHTTPResponse(_sample_radar_payload())
        elif "/api/news/briefs" in url:
            return _FakeHTTPResponse(_sample_news_payload(301))
        else:
            return _FakeHTTPResponse({"ok": True})

    llm_md_with_json = (
        "# 盘前晨报\n核心结论：维持防御姿态。[tb_data_hash:abc123456789]\n\n"
        "```json\n"
        + json.dumps(
            {
                "delta_points": ["姿态转为谨慎防守，目标暴露下调至 60%"],
                "impact_rows": [
                    {
                        "ticker": "STOCK_A",
                        "weight_pct": 22.0,
                        "severity": "red",
                        "summary": "触发下沿观察位叠加季报指引下修",
                        "catalyst_type": "earnings",
                    }
                ],
                "prior_verdict_check": "昨日中性偏多，今日因信用与波动率走平转为谨慎。",
                "bear_case": ["VIX 期限结构仍处于节流期"],
                "suggested_actions": [
                    {
                        "label": "复核 STOCK_A 档案",
                        "prompt": "请调取 STOCK_A 最新估值分位与触发器",
                        "tool_hint": "tb_get_quick_fact",
                    }
                ],
            },
            ensure_ascii=False,
        )
        + "\n```"
    )

    fail_mode = {"timeout": False}

    def _ds_opener(req: Any, timeout: float = 30.0) -> _FakeHTTPResponse:
        if fail_mode["timeout"]:
            raise TimeoutError("simulated DeepSeek timeout")
        else:
            return _FakeHTTPResponse(
                {
                    "model": "deepseek-chat",
                    "choices": [
                        {"message": {"content": llm_md_with_json}, "finish_reason": "stop"}
                    ],
                    "usage": {"total_tokens": 120},
                }
            )

    ds_cli = deepseek_client.DeepSeekClient(
        deepseek_client.DeepSeekConfig(
            api_base="https://api.deepseek.com",
            fast_model="deepseek-chat",
            deep_model="deepseek-reasoner",
            api_key="sk-synthetic-test",
        ),
        opener=_ds_opener,
    )
    tb_cli = context_pack.TradingBoardReadClient(
        base_url="http://127.0.0.1:4200", opener=_tb_opener
    )
    rt = server.SidecarRuntime(tb_client=tb_cli, ds_client=ds_cli, holdings_file=holdings_file)
    app = server.create_app(rt, enforce_isolation=True)

    with TestClient(app) as tc:
        # 1. LLM succeeds -> source == "llm" with parsed structured block.
        r_ok = tc.get("/ai/morning-brief")
        assert r_ok.status_code == 200
        d_ok = r_ok.json()
        assert d_ok["model"] == "deepseek-chat"
        assert d_ok["structured"]["source"] == "llm"
        assert d_ok["structured"]["delta_points"] == ["姿态转为谨慎防守，目标暴露下调至 60%"]
        assert d_ok["structured"]["impact_rows"][0]["ticker"] == "STOCK_A"
        assert "```json" not in d_ok["brief_md"]

        # 2. DeepSeek times out on refresh -> graceful deterministic_fallback HTTP 200!
        fail_mode["timeout"] = True
        r_fb = tc.get("/ai/morning-brief?refresh=1")
        assert r_fb.status_code == 200
        d_fb = r_fb.json()
        assert d_fb["model"] == "deterministic_fallback"
        assert d_fb["structured"]["source"] == "deterministic_fallback"
        assert len(d_fb["structured"]["delta_points"]) >= 1
        assert len(d_fb["structured"]["impact_rows"]) >= 1


def test_bridge_scheduler_templates_and_style_privacy_gates() -> None:
    launchd_path = REPO_ROOT / "ops" / "launchd" / "com.tradingboard.private-bridge.plist.tmpl"
    service_path = REPO_ROOT / "ops" / "systemd" / "tb-private-bridge.service.tmpl"
    timer_path = REPO_ROOT / "ops" / "systemd" / "tb-private-bridge.timer.tmpl"

    for tmpl_path in (launchd_path, service_path, timer_path):
        assert tmpl_path.is_file(), f"Missing template: {tmpl_path}"

    # Validate launchd plist XML structure & placeholders.
    plist_bytes = launchd_path.read_bytes()
    plist_obj = plistlib.loads(plist_bytes)
    assert plist_obj["Label"] == "com.tradingboard.private-bridge"
    cal = plist_obj["StartCalendarInterval"]
    assert isinstance(cal, list) and len(cal) == 10
    prog_cmd = " ".join(plist_obj["ProgramArguments"])
    assert "scripts/sync_private_bridge.py" in prog_cmd
    assert "__REPO__" in prog_cmd
    assert "__BRIDGE_ENV_FILE__" in prog_cmd

    service_text = service_path.read_text(encoding="utf-8")
    assert "scripts/sync_private_bridge.py" in service_text
    assert "__USER__" in service_text
    assert "__REPO__" in service_text
    assert "__STATE_DIR__" in service_text
    assert "__BRIDGE_ENV_FILE__" in service_text

    timer_text = timer_path.read_text(encoding="utf-8")
    assert "__PREMARKET_CALENDAR__" in timer_text
    assert "__POSTCLOSE_CALENDAR__" in timer_text
    assert "Unit=tb-private-bridge.service" in timer_text

    # Hard BARE_IF_LIMIT = 0 across all modified/added Python files.
    py_files = (
        REPO_ROOT / "sidecar" / "holdings_overlay.py",
        REPO_ROOT / "sidecar" / "context_pack.py",
        REPO_ROOT / "sidecar" / "server.py",
        REPO_ROOT / "backend" / "tests" / "test_sidecar_portfolio_and_brief.py",
    )
    for py_path in py_files:
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        bare_ifs = [
            node.lineno for node in ast.walk(tree) if isinstance(node, ast.If) and not node.orelse
        ]
        assert bare_ifs == [], f"Bare if found in {py_path} at lines {bare_ifs}"

    # Zero hardcoded personal home directories or secrets across templates & owned files.
    home_leak_re = re.compile(
        r"(?:^|[\s\"'=])(?:/[Uu]sers/|/[Hh]ome/)|BEGIN RSA " + r"PRIVATE KEY|sk-[A-Za-z0-9]{20,}"
    )
    for txt_path in (launchd_path, service_path, timer_path, *py_files):
        content = txt_path.read_text(encoding="utf-8")
        assert home_leak_re.search(content) is None, f"Forbidden path/secret leak in {txt_path}"

    # Stale days helper sanity check.
    ref_now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    assert holdings_overlay.compute_stale_days("2026-12-17", now=ref_now) == 3
    assert holdings_overlay.compute_stale_days("2026-12-22", now=ref_now) == 0
    assert holdings_overlay.compute_stale_days(None, now=ref_now) is None


def _legacy_watch_only_radar_payload() -> dict[str, Any]:
    return {
        "schema_version": "tb.radar/1",
        "as_of": "2026-12-17",
        "combined_exposure_pct": 55.0,
        "daily_verdict": {
            "posture_code": "neutral",
            "posture_label": "中性观察",
            "headline": "仅存在历史 watch 观察池记录",
            "stress_score": 2,
            "n_risk_warnings": 0,
            "combined_exposure_pct": 55.0,
            "exposure_delta_pp": 0.0,
        },
        "watchlist_overview": [
            {
                "symbol": "STOCK_LEGACY_WATCH",
                "list_bucket": "watch",
                "ret_1d_pct": -5.2,
                "fired_trigger_count": 2,
                "active_trigger_count": 3,
                "has_pending_dossier": True,
            },
            {
                "symbol": "STOCK_LEGACY_TWO",
                "bucket": "watch",
                "ret_1d_pct": -3.1,
                "fired_trigger_count": 1,
                "active_trigger_count": 1,
                "has_pending_dossier": False,
            },
        ],
        "watchlist_alerts": [
            {
                "symbol": "STOCK_LEGACY_WATCH",
                "list_bucket": "watch",
                "kind": "trigger_hit",
                "severity": "high",
                "title": "STOCK_LEGACY_WATCH 历史观察池异动",
                "detail": "不应出现在核心持仓与自选冲击表",
            },
            {
                "symbol": "STOCK_LEGACY_TWO",
                "bucket": "watch",
                "kind": "valuation_extreme_low",
                "severity": "medium",
                "title": "STOCK_LEGACY_TWO 历史观察池估值提醒",
                "detail": "不应出现在核心持仓与自选冲击表",
            },
        ],
    }


def test_morning_brief_excludes_legacy_watch_only_alerts_deterministic_and_llm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in (
        "TB_HUMAN_TOKEN",
        "TB_WRITE_TOKEN",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "DEEPSEEK_API_KEY",
        "DEEPSEEK_KEY_FILE",
        holdings_overlay.PRIVATE_HOLDINGS_ENV,
    ):
        monkeypatch.delenv(key, raising=False)

    def _tb_opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        url = req.full_url
        if url.endswith("/api/status"):
            return _FakeHTTPResponse({"generation": 88, "as_of": "2026-12-17"})
        elif url.endswith("/api/screens/radar"):
            return _FakeHTTPResponse(_legacy_watch_only_radar_payload())
        elif "/api/news/briefs" in url:
            return _FakeHTTPResponse({"briefs": []})
        else:
            return _FakeHTTPResponse({"ok": True})

    tb_cli = context_pack.TradingBoardReadClient(
        base_url="http://127.0.0.1:4200", opener=_tb_opener
    )

    # 1. Verify LLM prompt carries strict core-bucket constraint.
    pack = context_pack.build_context_pack(tb_cli, page="morning", holdings_file=None)
    msgs = context_pack.build_llm_messages(pack, mode="fast", morning_brief=True)
    assert "portfolio" in msgs[1]["content"] and "plan" in msgs[1]["content"]
    assert "watch" in msgs[1]["content"]

    # 2. Deterministic fallback (no holdings, no portfolio/plan) -> impact_rows == [] + sync notice.
    rt_det = server.SidecarRuntime(
        tb_client=tb_cli,
        holdings_file=None,
        cache_dir=tmp_path / "cache_det",
    )
    app_det = server.create_app(rt_det, enforce_isolation=True)
    with TestClient(app_det) as tc:
        r_det = tc.get("/ai/morning-brief")
        assert r_det.status_code == 200
        d_det = r_det.json()
        assert d_det["holdings_overlay_active"] is False
        assert d_det["structured"]["source"] == "deterministic_fallback"
        assert d_det["structured"]["impact_rows"] == []
        assert any(
            "尚未同步持仓权重或 Plan/Portfolio 观察池，冲击表待同步后自动聚焦核心标的" in pt
            for pt in d_det["structured"]["delta_points"]
        )
        assert "STOCK_LEGACY_WATCH" not in d_det["brief_md"]

    # 3. LLM hallucinating legacy watch tickers into impact_rows -> strictly stripped to [].
    llm_hallucinated_md = (
        "# 盘前晨报\n核心结论：中性观察。[tb_data_hash:abc123456789]\n\n"
        "```json\n"
        + json.dumps(
            {
                "delta_points": ["宏观维持中性观察"],
                "impact_rows": [
                    {
                        "ticker": "STOCK_LEGACY_WATCH",
                        "weight_pct": None,
                        "severity": "red",
                        "summary": "历史 watch 标的误入冲击表",
                        "catalyst_type": "trigger_hit",
                    },
                    {
                        "ticker": "STOCK_LEGACY_TWO",
                        "weight_pct": None,
                        "severity": "yellow",
                        "summary": "另一个历史 watch 标的",
                        "catalyst_type": "valuation_extreme_low",
                    },
                ],
                "prior_verdict_check": "维持中性。",
                "bear_case": ["留意波动率回升"],
                "suggested_actions": [],
            },
            ensure_ascii=False,
        )
        + "\n```"
    )

    def _ds_opener(req: Any, timeout: float = 30.0) -> _FakeHTTPResponse:
        return _FakeHTTPResponse(
            {
                "model": "deepseek-chat",
                "choices": [{"message": {"content": llm_hallucinated_md}, "finish_reason": "stop"}],
                "usage": {"total_tokens": 90},
            }
        )

    ds_cli = deepseek_client.DeepSeekClient(
        deepseek_client.DeepSeekConfig(
            api_base="https://api.deepseek.com",
            fast_model="deepseek-chat",
            deep_model="deepseek-reasoner",
            api_key="sk-synthetic-test",
        ),
        opener=_ds_opener,
    )
    rt_llm = server.SidecarRuntime(
        tb_client=tb_cli,
        ds_client=ds_cli,
        holdings_file=None,
        cache_dir=tmp_path / "cache_llm",
    )
    app_llm = server.create_app(rt_llm, enforce_isolation=True)
    with TestClient(app_llm) as tc:
        r_llm = tc.get("/ai/morning-brief")
        assert r_llm.status_code == 200
        d_llm = r_llm.json()
        assert d_llm["structured"]["source"] == "llm"
        assert d_llm["structured"]["impact_rows"] == []


def test_morning_brief_includes_holdings_portfolio_and_plan_while_dropping_legacy_watch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ("TB_HUMAN_TOKEN", "TB_WRITE_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(key, raising=False)

    holdings_file = tmp_path / "weights_core.json"
    holdings_file.write_text(
        json.dumps(
            {
                "as_of": "2026-12-17",
                "cash_weight_pct": 40.0,
                "positions": [
                    {"ticker": "STOCK_A", "asset_class": "equity", "weight_pct": 35.0},
                    {"ticker": "ETF_BROAD", "asset_class": "etf", "weight_pct": 25.0},
                ],
            }
        ),
        encoding="utf-8",
    )

    mixed_radar = {
        "schema_version": "tb.radar/1",
        "as_of": "2026-12-17",
        "combined_exposure_pct": 60.0,
        "daily_verdict": {
            "posture_code": "cautious",
            "posture_label": "谨慎防守",
            "headline": "核心标的分化，严守边界",
            "stress_score": 3,
            "n_risk_warnings": 1,
            "combined_exposure_pct": 60.0,
            "exposure_delta_pp": -5.0,
        },
        "watchlist_overview": [
            {
                "symbol": "STOCK_A",
                "list_bucket": "portfolio",
                "ret_1d_pct": -3.2,
                "fired_trigger_count": 1,
                "active_trigger_count": 2,
                "has_pending_dossier": False,
            },
            {
                "symbol": "STOCK_PORT_ONLY",
                "list_bucket": "portfolio",
                "ret_1d_pct": 1.1,
                "fired_trigger_count": 0,
                "active_trigger_count": 1,
                "has_pending_dossier": True,
            },
            {
                "symbol": "STOCK_LEGACY_WATCH",
                "list_bucket": "watch",
                "ret_1d_pct": -8.0,
                "fired_trigger_count": 3,
                "active_trigger_count": 3,
                "has_pending_dossier": True,
            },
        ],
        "watchlist_alerts": [
            {
                "symbol": "STOCK_A",
                "list_bucket": "portfolio",
                "kind": "trigger_hit",
                "severity": "high",
                "title": "STOCK_A 触发下沿观察位",
                "detail": "回撤触发复核",
            },
            {
                "symbol": "STOCK_PLAN",
                "bucket": "plan",
                "kind": "valuation_extreme_low",
                "severity": "medium",
                "title": "STOCK_PLAN 进入低估观察区间",
                "detail": "PE 分位 10%",
            },
            {
                "symbol": "STOCK_LEGACY_WATCH",
                "list_bucket": "watch",
                "kind": "trigger_hit",
                "severity": "high",
                "title": "STOCK_LEGACY_WATCH 历史观察池告警",
                "detail": "严禁混入核心冲击表",
            },
        ],
    }

    def _tb_opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        url = req.full_url
        if url.endswith("/api/status"):
            return _FakeHTTPResponse({"generation": 91, "as_of": "2026-12-17"})
        elif url.endswith("/api/screens/radar"):
            return _FakeHTTPResponse(mixed_radar)
        elif "/api/news/briefs" in url:
            return _FakeHTTPResponse(_sample_news_payload(401))
        else:
            return _FakeHTTPResponse({"ok": True})

    tb_cli = context_pack.TradingBoardReadClient(
        base_url="http://127.0.0.1:4200", opener=_tb_opener
    )
    pack = context_pack.build_context_pack(tb_cli, page="morning", holdings_file=holdings_file)
    portfolio_summary = holdings_overlay.build_portfolio_summary(
        pack.holdings_weights,
        radar_payload=pack.facts.get("radar"),
        news_payload=pack.news_items,
    )

    # 1. Deterministic brief keeps holdings (weights), portfolio & plan; drops legacy watch.
    det_md, det_st = context_pack.build_deterministic_morning_brief(
        pack,
        portfolio_summary=portfolio_summary,
    )
    det_by_ticker = {row["ticker"]: row for row in det_st["impact_rows"]}
    assert "STOCK_A" in det_by_ticker
    assert det_by_ticker["STOCK_A"]["weight_pct"] == 35.0
    assert "STOCK_A 触发下沿观察位" in det_by_ticker["STOCK_A"]["summary"]
    assert "ETF_BROAD" in det_by_ticker
    assert det_by_ticker["ETF_BROAD"]["weight_pct"] == 25.0
    assert "STOCK_PLAN" in det_by_ticker
    assert det_by_ticker["STOCK_PLAN"]["weight_pct"] is None
    assert "STOCK_PLAN 进入低估观察区间" in det_by_ticker["STOCK_PLAN"]["summary"]
    assert "STOCK_PORT_ONLY" in det_by_ticker
    assert "STOCK_LEGACY_WATCH" not in det_by_ticker
    assert "STOCK_LEGACY_WATCH" not in det_md
    assert not any("尚未同步持仓权重" in pt for pt in det_st["delta_points"])

    # 2. LLM output mixing core + legacy watch -> keeps core tickers, drops legacy watch!
    llm_mixed_md = (
        "# 盘前晨报\n核心结论：聚焦持仓与计划池。[tb_data_hash:abc123456789]\n\n"
        "```json\n"
        + json.dumps(
            {
                "delta_points": ["维持防御姿态"],
                "impact_rows": [
                    {
                        "ticker": "STOCK_A",
                        "weight_pct": 35.0,
                        "severity": "red",
                        "summary": "持仓触发下沿观察位",
                        "catalyst_type": "earnings",
                    },
                    {
                        "ticker": "STOCK_LEGACY_WATCH",
                        "weight_pct": None,
                        "severity": "red",
                        "summary": "历史 watch 标的应被过滤",
                        "catalyst_type": "trigger_hit",
                    },
                    {
                        "ticker": "STOCK_PLAN",
                        "weight_pct": None,
                        "severity": "yellow",
                        "summary": "计划池进入低估区间",
                        "catalyst_type": "valuation_extreme_low",
                    },
                ],
                "prior_verdict_check": "维持谨慎。",
                "bear_case": ["留意风险敞口"],
                "suggested_actions": [],
            },
            ensure_ascii=False,
        )
        + "\n```"
    )
    _, llm_st = context_pack.parse_llm_morning_brief(
        llm_mixed_md,
        fallback_structured=det_st,
    )
    llm_tickers = [row["ticker"] for row in llm_st["impact_rows"]]
    assert llm_tickers == ["STOCK_A", "STOCK_PLAN"]
    assert "STOCK_LEGACY_WATCH" not in llm_tickers
