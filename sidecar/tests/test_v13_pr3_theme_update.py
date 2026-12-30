"""Offline unit tests for PR 3 Sidecar updates:
1. Daily brief unified `macro_stress` + `P1/P2/P3` facts & prompt (zero legacy 0-8 / Octant).
2. Ring 1 `propose_theme_members_update` tool:
   - Schema registration & allowlist separation (`GET /api/themes` Ring 0,
     `PUT /api/themes/{sym}/members` & `POST /api/data/refresh/symbols` Ring 1 only).
   - Fail-closed when `/api/themes` fails.
   - Rejects official ETFs and client-side global `pure_play` conflicts.
   - Exact diff lines (`+ SYMBOL (role)`, `~ SYMBOL (old -> new)`, `- SYMBOL`) &
     `invalidate_scopes == ["sectors", "themes"]`.
   - Confirm execution calls `PUT /api/themes/{sym}/members` via `X-TB-Agent-Token`,
     chunks newly added tickers `<= 5` into `POST /api/data/refresh/symbols`, and stays
     non-fatal when symbol refresh returns an upstream error.
3. Hard invariants: `BARE_IF_LIMIT = 0` & zero `app.*` imports across `sidecar/`.
"""

from __future__ import annotations

import ast
import io
import json
import sys
import urllib.error
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
else:
    pass

from sidecar import (  # noqa: E402
    action_store,
    context_pack,
    deepseek_client,
    server,
    tb_client,
    tool_harness,
)


class _FakeHTTPResponse:
    def __init__(
        self,
        body: bytes | str | dict[str, Any] | list[Any],
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        if isinstance(body, (bytes, bytearray)):
            raw = bytes(body)
        elif isinstance(body, str):
            raw = body.encode("utf-8")
        else:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self._buf = io.BytesIO(raw)
        self.status = status
        self.headers = dict(headers or {})

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *_args: Any) -> bool:
        return False


def _sample_themes_payload() -> dict[str, Any]:
    return {
        "themes": [
            {
                "symbol": "SMH",
                "label": "半导体",
                "asset_class": "etf",
                "cluster": "ai_infra",
                "members": [],
            },
            {
                "symbol": "MEM",
                "label": "DRAM / 存储",
                "asset_class": "basket",
                "cluster": "ai_infra",
                "members": [
                    {"symbol": "MU", "role": "pure_play"},
                    {"symbol": "WDC", "role": "pure_play"},
                    {"symbol": "SKHY", "role": "supply_chain"},
                    {"symbol": "AMAT", "role": "ecosystem_giant"},
                ],
            },
            {
                "symbol": "OPTX",
                "label": "光通信",
                "asset_class": "basket",
                "cluster": "ai_infra",
                "members": [
                    {"symbol": "COHR", "role": "pure_play"},
                    {"symbol": "LITE", "role": "pure_play"},
                    {"symbol": "GLW", "role": "supply_chain"},
                    {"symbol": "AVGO", "role": "ecosystem_giant"},
                ],
            },
        ]
    }


# ---------------------------------------------------------------------------
# 1. Daily Brief Stress Score Scale Clarity
# ---------------------------------------------------------------------------


def test_daily_brief_unified_macro_stress_and_p1_p2_p3_compaction():
    compacted = server._compact_daily_brief_radar(
        {
            "as_of": "2026-12-18",
            "daily_verdict": {
                "posture_code": "balanced",
                "posture_label": "中性均衡",
                "headline": "中性均衡：宏观压力 1/4（常态均衡），P1 尾部系数 1.0×。",
                "stress_score": 2,
            },
            "macro_stress": {
                "state": "normal",
                "state_label": "常态均衡",
                "stressed_pillar_count": 1,
                "available_pillar_count": 4,
                "pillars": [
                    {
                        "key": "trend_breadth",
                        "title": "趋势与广度",
                        "state": "normal",
                        "state_label": "平稳",
                        "score": 32.0,
                    },
                    {
                        "key": "rates_carry",
                        "title": "利率与曲线",
                        "state": "stressed",
                        "state_label": "承压",
                        "score": 78.5,
                    },
                ],
            },
            "production_summary": {
                "p1": {"state": "normal", "state_label": "常态运行", "haircut": 1.0},
                "p2": [
                    {
                        "symbol": "SPX",
                        "votes_on": 3,
                        "votes_total": 3,
                        "rung": 1.0,
                        "target_exposure": 0.95,
                        "effective_exposure": 0.95,
                    }
                ],
                "p3": {
                    "status": "ok",
                    "spy_above_200dma": True,
                    "top_symbols": ["XLK", "XLI", "XLF"],
                    "defensive_asset": None,
                    "effective_equity_budget": 0.95,
                },
            },
            "market_summary": {
                "overall_state": "normal",
                "regime_label": "常态均衡",
                "octant_compass": {"composite_score": 37.6},
            },
        }
    )
    dv = compacted["daily_verdict"]
    assert "stress_score" not in dv
    assert "stress_score_scale" not in dv
    assert "octant_composite_score_0_100" not in dv
    assert "combined_exposure_pct" not in compacted
    assert compacted["macro_stress"]["state"] == "normal"
    assert compacted["macro_stress"]["stressed_pillar_count"] == 1
    assert compacted["macro_stress"]["available_pillar_count"] == 4
    assert len(compacted["macro_stress"]["pillars"]) == 2
    assert compacted["p1"] == {
        "state": "normal",
        "state_label": "常态运行",
        "haircut": None,
        "descriptive_only": True,
    }
    assert compacted["p2"][0]["symbol"] == "SPX"
    assert compacted["p3"]["top_symbols"] == ["XLK", "XLI", "XLF"]

    prompt = server._DAILY_BRIEF_SYSTEM_PROMPT
    assert "macro_stress" in prompt
    assert "p1.haircut" not in prompt
    assert "p3.defensive_sleeve_status" not in prompt
    assert "risk_signals" in prompt
    assert "宏观与资金因果主线" in prompt
    assert "波动结构与风险信号" in prompt
    assert "主线板块与主题持续性" in prompt
    assert "未来 72h 催化与观察锚点" in prompt
    assert "0-8" not in prompt
    assert "0-100" not in prompt
    assert "四柱压力计数" not in prompt
    assert "octant_composite_score_0_100" not in prompt
    assert "八象限" not in prompt

    # Works cleanly when optional sections are omitted.
    compacted_min = server._compact_daily_brief_radar({"daily_verdict": {"posture_label": "中性"}})
    assert compacted_min["macro_stress"] is None
    assert compacted_min["p1"] is None
    assert "stress_score" not in compacted_min["daily_verdict"]
    assert "stress_score_scale" not in compacted_min["daily_verdict"]


# ---------------------------------------------------------------------------
# 2. Ring 1 `propose_theme_members_update`: Allowlist, Diff, Fail-Closed, Confirm
# ---------------------------------------------------------------------------


def test_tb_client_themes_and_refresh_symbols_ring_separation():
    m0, p0, _ = tb_client.validate_and_normalize_core_request("GET", "/api/themes", ring=0)
    assert (m0, p0) == ("GET", "/api/themes")

    # Ring 0 MUST fail closed on Ring 1 endpoints!
    with pytest.raises(context_pack.SidecarIsolationError):
        tb_client.validate_and_normalize_core_request("PUT", "/api/themes/OPTX/members", ring=0)
    with pytest.raises(context_pack.SidecarIsolationError):
        tb_client.validate_and_normalize_core_request("POST", "/api/data/refresh/symbols", ring=0)

    # Ring 1 permits both endpoints cleanly.
    m1, p1, _ = tb_client.validate_and_normalize_core_request(
        "PUT", "/api/themes/OPTX/members", ring=1, json_body={"members": []}
    )
    assert (m1, p1) == ("PUT", "/api/themes/OPTX/members")
    m2, p2, _ = tb_client.validate_and_normalize_core_request(
        "POST", "/api/data/refresh/symbols", ring=1, json_body={"symbols": ["FN"]}
    )
    assert (m2, p2) == ("POST", "/api/data/refresh/symbols")


def test_propose_theme_members_update_fail_closed_validation_and_confirm_chunked(monkeypatch):
    for bad_env in ("TB_HUMAN_TOKEN", "TB_WRITE_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(bad_env, raising=False)

    assert "propose_theme_members_update" in tool_harness.RING1_TOOL_NAMES
    assert len(tool_harness.RING1_TOOL_NAMES) == 7
    tool_names = {t["function"]["name"] for t in tool_harness.OPENAI_TOOLS}
    assert "propose_theme_members_update" in tool_names

    # A. Fail-closed when Core `/api/themes` is unreachable.
    def _down_opener(_req: Any, timeout: float = 20.0) -> _FakeHTTPResponse:
        raise OSError("core offline")

    down_client = tb_client.TradingBoardClient(
        base_url="http://127.0.0.1:4200", agent_token="tok-agent", opener=_down_opener
    )
    store = action_store.ActionStore()
    with pytest.raises(tb_client.TradingBoardClientError):
        tool_harness._propose_ring1_tool(
            "propose_theme_members_update",
            {"theme_symbol": "OPTX", "add_members": [{"symbol": "FN", "role": "pure_play"}]},
            client=down_client,
            store=store,
        )

    # B. Live mock Core verifying ETF rejection, pure_play 409 guard, diff, and confirm chunking.
    calls: list[tuple[str, str, dict[str, Any] | None, str | None]] = []
    fail_refresh = {"on": False}

    def _opener(req: Any, timeout: float = 20.0) -> _FakeHTTPResponse:
        path = urllib.parse.urlsplit(req.full_url).path
        body = json.loads(req.data.decode("utf-8")) if req.data else None
        tok = req.headers.get("X-tb-agent-token") or req.headers.get("X-TB-Agent-Token")
        calls.append((req.get_method(), path, body, tok))
        if req.get_method() == "GET" and path == "/api/themes":
            return _FakeHTTPResponse(_sample_themes_payload())
        elif req.get_method() == "PUT" and path == "/api/themes/OPTX/members":
            assert body is not None
            return _FakeHTTPResponse(
                {
                    "symbol": "OPTX",
                    "members": body["members"],
                    "added_symbols": [
                        m["symbol"]
                        for m in body["members"]
                        if m["symbol"] not in {"COHR", "LITE", "GLW", "AVGO"}
                    ],
                    "removed_symbols": ["GLW"],
                    "generation": 42,
                }
            )
        elif req.get_method() == "POST" and path == "/api/data/refresh/symbols":
            if fail_refresh["on"]:
                raise urllib.error.HTTPError(
                    req.full_url, 502, "Bad Gateway", {}, io.BytesIO(b'{"detail":"upstream"}')
                )
            else:
                assert body is not None
                assert 1 <= len(body["symbols"]) <= 5
                return _FakeHTTPResponse({"results": [{"symbol": s} for s in body["symbols"]]})
        else:
            raise AssertionError(f"Unexpected request: {req.get_method()} {path}")

    core_cli = tb_client.TradingBoardClient(
        base_url="http://127.0.0.1:4200", agent_token="agent-secret-13", opener=_opener
    )

    # Reject official ETF.
    with pytest.raises(ValueError, match="official ETF"):
        tool_harness._propose_ring1_tool(
            "propose_theme_members_update",
            {"theme_symbol": "SMH", "add_members": [{"symbol": "FN", "role": "pure_play"}]},
            client=core_cli,
            store=store,
        )

    # Client-side global pure_play uniqueness blocks `MU` (already pure_play in `MEM`).
    with pytest.raises(ValueError, match="pure_play 全局互斥冲突"):
        tool_harness._propose_ring1_tool(
            "propose_theme_members_update",
            {"theme_symbol": "OPTX", "add_members": [{"symbol": "MU", "role": "pure_play"}]},
            client=core_cli,
            store=store,
        )

    # Valid proposal: add 7 new tickers (to verify <=5 chunking: 5 + 2!), change LITE role, rm GLW.
    new_seven = ["FN", "CIEN", "CRDO", "ALAB", "APH", "MRVL", "CSCO"]
    prop = tool_harness._propose_ring1_tool(
        "propose_theme_members_update",
        {
            "theme_symbol": "OPTX",
            "add_members": [
                *[
                    {"symbol": s, "role": "pure_play" if i < 4 else "supply_chain"}
                    for i, s in enumerate(new_seven[:6])
                ],
                {"symbol": "CSCO", "role": "ecosystem_giant"},
                {"symbol": "LITE", "role": "supply_chain"},
            ],
            "remove_members": ["GLW"],
            "note": "扩充光通信供应链观察",
        },
        client=core_cli,
        store=store,
    )
    assert prop.invalidate_scopes == ["sectors", "themes"]
    assert "+ FN (pure_play)" in prop.diff_lines
    assert "+ CSCO (ecosystem_giant)" in prop.diff_lines
    assert "~ LITE (pure_play -> supply_chain)" in prop.diff_lines
    assert "- GLW" in prop.diff_lines

    # Execute via FastAPI confirm endpoint (verifies CSRF + nonce + Ring 1 PUT + chunked refresh).
    rt = server.SidecarRuntime(
        tb_client=core_cli,
        ds_client=deepseek_client.DeepSeekClient(
            deepseek_client.DeepSeekConfig(
                api_base="https://api.deepseek.com",
                fast_model="deepseek-chat",
                deep_model="deepseek-reasoner",
                api_key=None,
            )
        ),
        proposals=store,
    )
    calls.clear()
    with TestClient(server.create_app(rt, enforce_isolation=True)) as tc:
        r_conf = tc.post(
            f"/ai/actions/{prop.proposal_id}/confirm",
            json={"confirm_nonce": prop.confirm_nonce},
        )
        assert r_conf.status_code == 200
        out = r_conf.json()
        assert out["ok"] is True
        assert out["new_generation"] == 42
        assert out["invalidate_scopes"] == ["sectors", "themes"]
        assert out["result"]["symbol_refresh"]["warnings"] == []
        assert len(out["result"]["symbol_refresh"]["chunks"]) == 2

    put_calls = [c for c in calls if c[0] == "PUT" and c[1] == "/api/themes/OPTX/members"]
    ref_calls = [c for c in calls if c[0] == "POST" and c[1] == "/api/data/refresh/symbols"]
    assert len(put_calls) == 1
    assert put_calls[0][3] == "agent-secret-13"
    assert len(ref_calls) == 2
    assert len(ref_calls[0][2]["symbols"]) == 5
    assert len(ref_calls[1][2]["symbols"]) == 2

    # Non-fatal symbol refresh: even on HTTP 502 from refresh/symbols, confirm succeeds!
    fail_refresh["on"] = True
    prop2 = tool_harness._propose_ring1_tool(
        "propose_theme_members_update",
        {
            "theme_symbol": "OPTX",
            "add_members": [{"symbol": "FN", "role": "pure_play"}],
            "remove_members": ["GLW"],
        },
        client=core_cli,
        store=store,
    )
    with TestClient(server.create_app(rt, enforce_isolation=True)) as tc:
        r_conf2 = tc.post(
            f"/ai/actions/{prop2.proposal_id}/confirm",
            json={"confirm_nonce": prop2.confirm_nonce},
        )
        assert r_conf2.status_code == 200
        out2 = r_conf2.json()
        assert out2["ok"] is True
        assert out2["new_generation"] == 42
        assert len(out2["result"]["symbol_refresh"]["warnings"]) == 1


# ---------------------------------------------------------------------------
# 3. Hard Invariants: `BARE_IF_LIMIT = 0` & ZERO `app.*` Imports in `sidecar/`
# ---------------------------------------------------------------------------


def test_pr3_sidecar_bare_if_zero_and_zero_app_imports():
    sidecar_dir = REPO_ROOT / "sidecar"
    for py_path in sorted(sidecar_dir.rglob("*.py")):
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        bare_ifs = [
            node.lineno for node in ast.walk(tree) if isinstance(node, ast.If) and not node.orelse
        ]
        assert bare_ifs == [], f"Bare if found in {py_path} at lines {bare_ifs}"
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name != "app" and not alias.name.startswith("app.")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert mod != "app" and not mod.startswith("app.")
            else:
                pass
