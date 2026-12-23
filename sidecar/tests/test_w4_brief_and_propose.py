"""Offline unit tests for Wave 4 Daily Brief `1D`-first facts/prompt & 0-LLM `/ai/actions/propose`.

Strictly synthetic tickers and fixtures only. Zero `app.*` imports, `BARE_IF_LIMIT = 0`.
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
import urllib.parse
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
else:
    pass

from sidecar import (  # noqa: E402
    deepseek_client,
    server,
    tb_client,
)


class _FakeHTTPResponse:
    def __init__(self, body: Any, *, status: int = 200) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self._buf = io.BytesIO(raw)
        self.status = status
        self.headers: dict[str, str] = {}

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *_args: Any) -> bool:
        return False


def _clean_env(monkeypatch: Any) -> None:
    for key in (
        "TB_HUMAN_TOKEN",
        "TB_WRITE_TOKEN",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "DEEPSEEK_API_KEY",
        "DEEPSEEK_KEY_FILE",
    ):
        monkeypatch.delenv(key, raising=False)


# ---------------------------------------------------------------------------
# 1. Daily Brief `1D`-first sector compaction, prompt & cache hash salt bump
# ---------------------------------------------------------------------------


def test_compact_daily_brief_sectors_ranks_1d_first_and_labels_background() -> None:
    sectors_raw = {
        "as_of": "2026-12-22",
        "groups": [
            {
                "key": "xl",
                "rows": [
                    {
                        "symbol": "SEC_A",
                        "label": "Alpha Sector",
                        "rel_1d": 2.45,
                        "rel_1w": -1.8,
                        "rel_1m": -4.2,
                        "large_net": 125_000_000.0,
                        "large_net_pct_dv": 3.4,
                        "large_net_5d": -90_000_000.0,
                        "rvol_1d": 1.62,
                        "quadrant": "improving",
                    },
                    {
                        "symbol": "SEC_B",
                        "label": "Beta Sector",
                        "rel_1d": -1.95,
                        "rel_1w": 4.1,
                        "rel_1m": 8.5,
                        "large_net": -88_000_000.0,
                        "large_net_pct_dv": None,
                        "rvol_1d": None,
                        "quadrant": "leading",
                    },
                    {
                        "symbol": "SEC_C",
                        "label": "Gamma Sector",
                        "rel_1d": 0.3,
                        "rel_1w": None,
                        "rel_1m": None,
                        "quadrant": None,
                    },
                    {
                        "symbol": "SEC_D",
                        "label": "Delta Sector",
                        "rel_1d": None,
                        "rel_1w": 9.9,
                        "rel_1m": 15.0,
                        "quadrant": "leading",
                    },
                ],
            }
        ],
    }

    out = server._compact_daily_brief_sectors(sectors_raw)
    assert out["ranking_basis"] == "rel_1d"
    assert out["rel_1d_available"] is True

    # Ranked strictly by `rel_1d`, ignoring SEC_D (missing rel_1d) and SEC_B's strong 1M!
    assert [row["symbol"] for row in out["leaders"]] == ["SEC_A", "SEC_C", "SEC_B"]
    assert [row["symbol"] for row in out["laggards"]] == ["SEC_B", "SEC_C", "SEC_A"]

    sec_a = out["leaders"][0]
    assert sec_a["rel_1d"] == 2.45
    assert sec_a["flow_1d_large_net"] == 125_000_000.0
    assert sec_a["flow_1d_pct_dv"] == 3.4
    assert sec_a["rvol_1d"] == 1.62
    assert sec_a["background_context"] == {
        "rel_1w": -1.8,
        "rel_1m": -4.2,
        "quadrant": "improving",
        "large_net_5d": -90_000_000.0,
    }

    # Missing fields stay None / omitted — never zero-filled.
    sec_c = out["leaders"][1]
    assert sec_c["rel_1d"] == 0.3
    assert sec_c["background_context"]["rel_1w"] is None
    assert sec_c["background_context"]["rel_1m"] is None
    assert "flow_1d_large_net" not in sec_c
    assert "rvol_1d" not in sec_c

    sec_b = out["laggards"][0]
    assert sec_b["rel_1d"] == -1.95
    assert "flow_1d_pct_dv" not in sec_b
    assert "rvol_1d" not in sec_b
    assert sec_a["group_key"] == "xl"
    assert "asset_class" not in sec_a
    assert "theme_leaders" not in out


def test_compact_daily_brief_sectors_preserves_themes_and_asset_class() -> None:
    sectors_raw = {
        "as_of": "2026-12-22",
        "groups": [
            {
                "key": "xl",
                "rows": [
                    {
                        "symbol": "XL_SYN",
                        "label": "Std Sector",
                        "asset_class": "etf",
                        "rel_1d": 1.1,
                        "rel_1w": 0.4,
                    }
                ],
            },
            {
                "key": "themes",
                "rows": [
                    {
                        "symbol": "THM_BASK",
                        "label": "Synth Basket",
                        "asset_class": "basket",
                        "rel_1d": 3.6,
                        "rel_1w": -0.5,
                        "rel_1m": -2.0,
                        "large_net": 50_000_000.0,
                    },
                    {
                        "symbol": "THM_ETF",
                        "label": "Synth Theme ETF",
                        "asset_class": "etf",
                        "rel_1d": -1.4,
                        "rel_1w": 2.2,
                    },
                    {
                        "symbol": "THM_NO1D",
                        "label": "Missing 1D Theme",
                        "asset_class": "basket",
                        "rel_1d": None,
                        "rel_1w": 9.0,
                    },
                ],
            },
            {
                "key": "styles",
                "rows": [
                    {
                        "symbol": "STY_SYN",
                        "label": "Style Factor",
                        "asset_class": "etf",
                        "rel_1d": 0.2,
                    }
                ],
            },
        ],
    }

    out = server._compact_daily_brief_sectors(sectors_raw)
    assert out["ranking_basis"] == "rel_1d"
    assert out["rel_1d_available"] is True
    assert out["theme_rel_1d_available"] is True
    assert [r["symbol"] for r in out["leaders"]] == ["THM_BASK", "XL_SYN", "STY_SYN"]
    assert [r["symbol"] for r in out["theme_leaders"]] == ["THM_BASK", "THM_ETF"]
    assert [r["symbol"] for r in out["theme_laggards"]] == ["THM_ETF", "THM_BASK"]
    assert out["theme_leaders"][0]["group_key"] == "themes"
    assert out["theme_leaders"][0]["asset_class"] == "basket"
    assert out["theme_leaders"][1]["asset_class"] == "etf"
    assert out["leaders"][1]["group_key"] == "xl"
    assert out["leaders"][2]["group_key"] == "styles"
    assert "background_theme_leaders" not in out

    # When all `themes` rows lack `rel_1d`, keep theme 1D lists empty and surface background only.
    missing_theme_1d = {
        "groups": [
            {
                "key": "xl",
                "rows": [{"symbol": "XL_SYN", "label": "Std", "asset_class": "etf", "rel_1d": 0.9}],
            },
            {
                "key": "themes",
                "rows": [
                    {
                        "symbol": "THM_A",
                        "label": "Theme A",
                        "asset_class": "basket",
                        "rel_1d": None,
                        "rel_1w": 4.5,
                    },
                    {
                        "symbol": "THM_B",
                        "label": "Theme B",
                        "asset_class": "etf",
                        "rel_1d": None,
                        "rel_1m": -3.1,
                    },
                ],
            },
        ]
    }
    out_bg = server._compact_daily_brief_sectors(missing_theme_1d)
    assert out_bg["ranking_basis"] == "rel_1d"
    assert out_bg["rel_1d_available"] is True
    assert out_bg["theme_rel_1d_available"] is False
    assert out_bg["theme_leaders"] == []
    assert out_bg["theme_laggards"] == []
    assert [r["symbol"] for r in out_bg["background_theme_leaders"]] == ["THM_A", "THM_B"]
    assert out_bg["background_theme_leaders"][0]["rel_1d"] is None
    assert out_bg["background_theme_leaders"][0]["group_key"] == "themes"
    assert out_bg["background_theme_leaders"][0]["asset_class"] == "basket"


def test_compact_daily_brief_sectors_missing_1d_never_masquerades_as_daily() -> None:
    only_bg = {
        "groups": [
            {
                "key": "xl",
                "rows": [
                    {"symbol": "SYN1", "label": "Syn One", "rel_1w": 3.2, "rel_1m": 6.4},
                    {"symbol": "SYN2", "label": "Syn Two", "rel_1w": -2.5, "rel_1m": -5.1},
                ],
            }
        ]
    }
    out = server._compact_daily_brief_sectors(only_bg)
    assert out["ranking_basis"] == "background_1w_1m_missing_1d"
    assert out["rel_1d_available"] is False
    assert out["leaders"] == []
    assert out["laggards"] == []
    assert [r["symbol"] for r in out["background_leaders"]] == ["SYN1", "SYN2"]
    assert out["background_leaders"][0]["rel_1d"] is None
    assert out["background_leaders"][0]["background_context"]["rel_1w"] == 3.2
    assert out["background_leaders"][0]["background_context"]["rel_1m"] == 6.4

    empty = server._compact_daily_brief_sectors({})
    assert empty == {
        "ranking_basis": "unavailable",
        "rel_1d_available": False,
        "leaders": [],
        "laggards": [],
    }


def test_daily_brief_prompt_and_hash_version_salt_invalidate_stale_cache(
    tmp_path: Path, monkeypatch: Any
) -> None:
    _clean_env(monkeypatch)
    prompt = server._DAILY_BRIEF_SYSTEM_PROMPT
    assert "1D" in prompt
    assert "rel_1d" in prompt
    assert "themes" in prompt
    assert "theme_leaders" in prompt
    assert "group_key" in prompt and "asset_class" in prompt
    assert "background_context" in prompt
    assert "1W" in prompt and "1M" in prompt
    assert "若 <具体可观测价位/指标/状态>，则 <对应判断失效>" in prompt

    radar_raw = {"as_of": "2026-12-22", "daily_verdict": {"posture_label": "中性"}}
    sectors_raw = {
        "as_of": "2026-12-22",
        "rows": [{"symbol": "SYN1", "label": "Syn", "rel_1d": 1.2, "rel_1w": -0.8}],
    }
    vol_raw = {"as_of": "2026-12-22", "vix1d": {"value": 13.0}}

    _as_of, facts, new_hash = server._build_daily_brief_facts(radar_raw, sectors_raw, vol_raw)
    legacy_canon = json.dumps(facts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    legacy_hash = hashlib.sha256(legacy_canon.encode("utf-8")).hexdigest()[:12]
    v1_canon = json.dumps(
        {"prompt_version": "w4_1d_first_v1", "facts": facts},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    v1_hash = hashlib.sha256(v1_canon.encode("utf-8")).hexdigest()[:12]
    assert new_hash != legacy_hash
    assert new_hash != v1_hash
    assert server._DAILY_BRIEF_PROMPT_VERSION == "w4_1d_themes_v2"

    # Seed disk cache with a pre-Wave-4 brief hash and verify POST /warm regenerates cleanly.
    cache_dir = tmp_path / "brief_cache"
    cache_dir.mkdir(parents=True)
    (cache_dir / "daily_brief.json").write_text(
        json.dumps(
            {
                "as_of": "2026-12-22",
                "tb_data_hash": legacy_hash,
                "citation": f"[tb_data_hash:{legacy_hash}]",
                "generated_at": "2026-12-22T00:00:00Z",
                "summary_md": f"stale pre-w4 brief [tb_data_hash:{legacy_hash}]",
            }
        ),
        encoding="utf-8",
    )

    ds_calls: list[dict[str, Any]] = []

    def _tb_opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        path = urllib.parse.urlsplit(req.full_url).path
        if path == "/api/screens/radar":
            return _FakeHTTPResponse(radar_raw)
        elif path == "/api/screens/sectors":
            return _FakeHTTPResponse(sectors_raw)
        elif path == "/api/screens/volatility":
            return _FakeHTTPResponse(vol_raw)
        else:
            return _FakeHTTPResponse({"ok": True})

    def _ds_opener(req: Any, timeout: float = 30.0) -> _FakeHTTPResponse:
        ds_calls.append(json.loads(req.data.decode("utf-8")))
        return _FakeHTTPResponse(
            {
                "model": "deepseek-chat",
                "choices": [
                    {
                        "message": {
                            "content": (
                                "**盘面定调**：中性。\n"
                                "**板块与波动异动**：SYN1 当日 1D +1.2%。\n"
                                "**今日关键证伪点**：若 VIX1D 上破 18，则维持防守失效。"
                            )
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"total_tokens": 90},
            }
        )

    rt = server.SidecarRuntime(
        tb_client=tb_client.TradingBoardClient(base_url="http://127.0.0.1:4200", opener=_tb_opener),
        ds_client=deepseek_client.DeepSeekClient(
            deepseek_client.DeepSeekConfig(
                api_base="https://api.deepseek.com",
                fast_model="deepseek-chat",
                deep_model="deepseek-reasoner",
                api_key="sk-synth-w4",
            ),
            opener=_ds_opener,
        ),
        cache_dir=cache_dir,
    )
    with TestClient(server.create_app(rt, enforce_isolation=True)) as tc:
        resp = tc.post("/ai/daily-brief/warm", json={})
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ready"
        assert body["cached"] is False
        assert body["tb_data_hash"] == new_hash
        assert body["tb_data_hash"] != legacy_hash
        assert len(ds_calls) == 1
        assert "rel_1d" in ds_calls[0]["messages"][0]["content"]
        assert "background_context" in ds_calls[0]["messages"][1]["content"]


# ---------------------------------------------------------------------------
# 2. 0-LLM `POST /ai/actions/propose`
# ---------------------------------------------------------------------------


def test_propose_endpoint_creates_pending_proposal_with_zero_writes_and_zero_llm(
    tmp_path: Path, monkeypatch: Any
) -> None:
    _clean_env(monkeypatch)
    core_requests: list[tuple[str, str]] = []
    llm_calls: list[Any] = []
    core_down = {"flag": False}

    def _tb_opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        method = req.get_method().upper()
        path = urllib.parse.urlsplit(req.full_url).path
        core_requests.append((method, path))
        if method != "GET":
            raise AssertionError(
                f"POST /ai/actions/propose MUST NOT write to Core: {method} {path}"
            )
        else:
            pass
        if core_down["flag"]:
            raise OSError("core offline")
        else:
            pass
        if path == "/api/screens/watchlist":
            return _FakeHTTPResponse(
                {
                    "lists": [
                        {"key": "portfolio", "rows": [{"symbol": "SYN_ETF"}]},
                        {"key": "plan", "rows": [{"symbol": "SYN_A"}]},
                    ]
                }
            )
        else:
            return _FakeHTTPResponse({"ok": True})

    def _ds_opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        llm_calls.append(req.full_url)
        raise AssertionError("POST /ai/actions/propose MUST NEVER invoke DeepSeek LLM")

    rt = server.SidecarRuntime(
        tb_client=tb_client.TradingBoardClient(base_url="http://127.0.0.1:4200", opener=_tb_opener),
        ds_client=deepseek_client.DeepSeekClient(
            deepseek_client.DeepSeekConfig(
                api_base="https://api.deepseek.com",
                fast_model="deepseek-chat",
                deep_model="deepseek-reasoner",
                api_key="sk-synth-w4",
            ),
            opener=_ds_opener,
        ),
        cache_dir=tmp_path / "propose_cache",
    )

    expected_keys = {
        "proposal_id",
        "confirm_nonce",
        "tool_name",
        "title",
        "summary",
        "diff_lines",
        "ledger_warning",
        "expires_at",
        "status",
    }
    with TestClient(server.create_app(rt, enforce_isolation=True)) as tc:
        # 1. Pure local Ring 1 proposal: trigger create (0 Core requests, 0 LLM calls).
        r_trig = tc.post(
            "/ai/actions/propose",
            json={
                "tool_name": "propose_watchlist_trigger",
                "args": {
                    "action": "create",
                    "symbol": "SYN_A",
                    "metric": "price",
                    "op": "le",
                    "value": 123.5,
                    "note": "watch level",
                },
            },
        )
        assert r_trig.status_code == 200
        p_trig = r_trig.json()
        assert set(p_trig.keys()) == expected_keys
        assert p_trig["status"] == "pending"
        assert p_trig["tool_name"] == "propose_watchlist_trigger"
        assert p_trig["proposal_id"].startswith("prop_")
        assert len(p_trig["confirm_nonce"]) >= 16
        stored = rt.get_action_store().get_proposal(p_trig["proposal_id"])
        assert stored is not None and stored.status == "pending"
        assert core_requests == []
        assert llm_calls == []

        # 2. Ring 1 proposal needing read-only Core diff (`propose_watchlist_sync`).
        r_sync = tc.post(
            "/ai/actions/propose",
            json={
                "tool_name": "propose_watchlist_sync",
                "args": {"plan": ["SYN_A", "SYN_B"], "prune": True},
            },
        )
        assert r_sync.status_code == 200
        p_sync = r_sync.json()
        assert set(p_sync.keys()) == expected_keys
        assert p_sync["status"] == "pending"
        assert core_requests == [("GET", "/api/screens/watchlist")]
        assert llm_calls == []

        # 3. Ring 1 catalyst note proposal (0 writes, 0 LLM).
        r_note = tc.post(
            "/ai/actions/propose",
            json={
                "tool_name": "propose_push_catalyst_note",
                "args": {
                    "scope": "macro",
                    "catalyst_type": "macro",
                    "sentiment": 0,
                    "importance": 2,
                    "title": "Synthetic CPI Print",
                    "summary": "Core inflation matched consensus expectations.",
                },
            },
        )
        assert r_note.status_code == 200
        assert r_note.json()["status"] == "pending"
        assert llm_calls == []

        # 4. Core offline during read-only diff fails closed with 502.
        core_down["flag"] = True
        r_offline = tc.post(
            "/ai/actions/propose",
            json={
                "tool_name": "propose_watchlist_sync",
                "args": {"plan": ["SYN_C"], "prune": True},
            },
        )
        assert r_offline.status_code == 502
        core_down["flag"] = False

        # 5. CSRF guard checks.
        assert (
            tc.post(
                "/ai/actions/propose",
                json={"tool_name": "propose_watchlist_trigger", "args": {}},
                headers={"Sec-Fetch-Site": "cross-site"},
            ).status_code
            == 403
        )
        assert (
            tc.post(
                "/ai/actions/propose",
                json={"tool_name": "propose_watchlist_trigger", "args": {}},
                headers={"Origin": "https://evil.example"},
            ).status_code
            == 403
        )
        assert (
            tc.post(
                "/ai/actions/propose",
                content="{}",
                headers={"Content-Type": "text/plain"},
            ).status_code
            == 415
        )

        # 6. Fail-closed rejection of Ring 0, Ring 2, and unknown tools.
        for bad_tool in (
            "tb_get_screen",
            "tb_run_math",
            "promote_strategy",
            "approve_oos",
            "exec_shell",
            "nonexistent_tool",
        ):
            r_bad = tc.post(
                "/ai/actions/propose",
                json={"tool_name": bad_tool, "args": {}},
            )
            assert r_bad.status_code == 403, (bad_tool, r_bad.status_code, r_bad.text)

        # 7. Invalid args / strict body validation -> 422.
        for bad_body in (
            {"tool_name": "   ", "args": {}},
            {"tool_name": "propose_watchlist_trigger", "args": {}, "extra": 1},
            {"tool_name": "propose_watchlist_trigger", "args": ["not-a-dict"]},
            {
                "tool_name": "propose_watchlist_trigger",
                "args": {
                    "action": "create",
                    "symbol": "SYN_A",
                    "metric": "invalid_metric",
                    "op": "le",
                    "value": 10,
                },
            },
            {
                "tool_name": "propose_watchlist_trigger",
                "args": {"action": "delete", "trigger_id": -5},
            },
            {
                "tool_name": "propose_save_monte_carlo",
                "args": {"strategy_id": 1, "method": "block_bootstrap", "n_paths": 999999},
            },
        ):
            r_inv = tc.post("/ai/actions/propose", json=bad_body)
            assert r_inv.status_code == 422, (bad_body, r_inv.status_code, r_inv.text)

        # Confirm ZERO writes and ZERO LLM calls occurred across the entire test.
        assert all(method == "GET" for method, _path in core_requests)
        assert llm_calls == []
