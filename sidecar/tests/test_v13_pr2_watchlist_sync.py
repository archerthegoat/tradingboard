"""v13 PR 2 Sidecar tests for `propose_watchlist_sync` ETF preservation & TV raw-text parsing."""

from __future__ import annotations

import ast
import json
import re
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
from sidecar import action_store, tb_client, tool_harness

REPO_ROOT = Path(__file__).resolve().parents[2]
SIDECAR_DIR = REPO_ROOT / "sidecar"


class _FakeHTTPResponse:
    def __init__(self, payload: Any, status: int = 200) -> None:
        self.status = status
        self._raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_propose_watchlist_sync_reads_watchlist_screen_and_preserves_etfs() -> None:
    requested_paths: list[str] = []

    def _opener(req: Any, timeout: float = 20.0) -> _FakeHTTPResponse:
        path = urllib.parse.urlsplit(req.full_url).path
        requested_paths.append(path)
        if path == "/api/screens/watchlist":
            return _FakeHTTPResponse(
                {
                    "lists": [
                        {
                            "key": "portfolio",
                            "title": "组合",
                            "rows": [
                                {"symbol": "NVDA", "kind": "stock"},
                                {"symbol": "SMH", "kind": "etf"},
                                {"symbol": "QQQ", "kind": "etf"},
                                {"symbol": "XLK", "kind": "etf"},
                            ],
                        },
                        {
                            "key": "plan",
                            "title": "计划",
                            "rows": [
                                {"symbol": "MSFT", "kind": "stock"},
                                {"symbol": "TLT", "kind": "etf"},
                            ],
                        },
                        {
                            "key": "watch",
                            "title": "旧观察池",
                            "rows": [
                                {"symbol": "LEGACY1", "kind": "stock"},
                            ],
                        },
                    ]
                }
            )
        elif path == "/api/screens/valuation":
            # Valuation screen omits ETFs; tool MUST NOT read it for watchlist sync!
            raise AssertionError(
                "propose_watchlist_sync must read /api/screens/watchlist, not valuation"
            )
        else:
            return _FakeHTTPResponse({"ok": True})

    client = tb_client.TradingBoardClient(
        base_url="http://127.0.0.1:4200",
        agent_token="agent-tok",
        opener=_opener,
    )
    store = action_store.ActionStore()

    # Updating only `plan` with `prune=True` MUST preserve ALL portfolio ETFs (SMH, QQQ, XLK)!
    prop = tool_harness._propose_ring1_tool(
        "propose_watchlist_sync",
        {"plan": ["MSFT", "TLT", "CRWD"], "prune": True},
        client=client,
        store=store,
    )
    assert "/api/screens/watchlist" in requested_paths
    assert "/api/screens/valuation" not in requested_paths
    body = prop.payload["body"]
    assert body["portfolio"] == ["NVDA", "SMH", "QQQ", "XLK"]
    assert body["plan"] == ["MSFT", "TLT", "CRWD"]
    assert body["prune"] is True
    assert body["prune_watch"] is False
    assert "+ 加入 plan: CRWD" in "\n".join(prop.diff_lines)
    assert "SMH" not in "\n".join(line for line in prop.diff_lines if line.startswith("- "))
    assert "QQQ" not in "\n".join(line for line in prop.diff_lines if line.startswith("- "))
    assert "XLK" not in "\n".join(line for line in prop.diff_lines if line.startswith("- "))


def test_propose_watchlist_sync_raw_tv_text_parsing_and_prune_watch() -> None:
    def _opener(req: Any, timeout: float = 20.0) -> _FakeHTTPResponse:
        path = urllib.parse.urlsplit(req.full_url).path
        if path == "/api/screens/watchlist":
            return _FakeHTTPResponse(
                {
                    "lists": [
                        {
                            "key": "portfolio",
                            "title": "组合",
                            "rows": [{"symbol": "SPY", "kind": "etf"}],
                        },
                        {
                            "key": "plan",
                            "title": "计划",
                            "rows": [{"symbol": "AMD", "kind": "stock"}],
                        },
                        {
                            "key": "watch",
                            "title": "旧观察池",
                            "rows": [
                                {"symbol": "OLD1", "kind": "stock"},
                                {"symbol": "OLD2", "kind": "stock"},
                            ],
                        },
                    ]
                }
            )
        else:
            return _FakeHTTPResponse({"ok": True})

    client = tb_client.TradingBoardClient(
        base_url="http://127.0.0.1:4200",
        agent_token="agent-tok",
        opener=_opener,
    )
    store = action_store.ActionStore()

    raw_portfolio_csv = (
        "\ufeffSymbol,Description\n"
        "AMEX:SPY,S&P 500 ETF\n"
        "NASDAQ:NVDA,Nvidia\n"
        "HKEX:0700,Tencent\n"
        "BINANCE:BTCUSDT,Bitcoin\n"
        "NYSEARCA:SMH,Semis ETF\n"
    )
    raw_plan_txt = "###CORE\nNASDAQ:NVDA,NASDAQ:AVGO,CBOE:VIX,TSE:7203\n###BONDS\nNASDAQ:TLT\n"
    prop = tool_harness._propose_ring1_tool(
        "propose_watchlist_sync",
        {
            "raw_portfolio_text": raw_portfolio_csv,
            "raw_plan_text": raw_plan_txt,
            "plan": ["MSFT"],
            "prune": False,
            "prune_watch": True,
        },
        client=client,
        store=store,
    )
    body = prop.payload["body"]
    # Non-US exchanges dropped, BOM & headers stripped, portfolio > plan deduplicated.
    assert body["portfolio"] == ["SPY", "NVDA", "SMH"]
    assert body["plan"] == ["MSFT", "AVGO", "TLT"]
    assert body["prune"] is False
    assert body["prune_watch"] is True
    joined_diff = "\n".join(prop.diff_lines)
    assert "prune_watch=true" in joined_diff
    assert "OLD1" in joined_diff and "OLD2" in joined_diff

    # Tool schema exposes prune_watch, raw_plan_text, raw_portfolio_text cleanly.
    sync_tool = next(
        t for t in tool_harness.OPENAI_TOOLS if t["function"]["name"] == "propose_watchlist_sync"
    )
    props = sync_tool["function"]["parameters"]["properties"]
    assert props["prune_watch"] == {"type": "boolean"}
    assert props["raw_plan_text"] == {"type": "string"}
    assert props["raw_portfolio_text"] == {"type": "string"}


def test_propose_watchlist_sync_fails_closed_on_core_error_and_scopes_prune_buckets() -> None:
    def _fail_opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        raise OSError("core temporarily unreachable")

    failing_client = tb_client.TradingBoardClient(
        base_url="http://127.0.0.1:4200",
        agent_token="test-agent-token",
        opener=_fail_opener,
    )
    store = action_store.ActionStore()
    with pytest.raises(Exception, match="unreachable|GET"):
        tool_harness._propose_ring1_tool(
            "propose_watchlist_sync",
            {"plan": ["NVDA"], "prune": True},
            client=failing_client,
            store=store,
        )

    def _ok_opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        if req.full_url.endswith("/api/screens/watchlist"):
            return _FakeHTTPResponse(
                {
                    "lists": [
                        {"key": "portfolio", "rows": [{"symbol": "SPY"}]},
                        {"key": "plan", "rows": [{"symbol": "AMD"}, {"symbol": "INTC"}]},
                        {"key": "watch", "rows": [{"symbol": "OLD1"}]},
                    ]
                }
            )
        else:
            return _FakeHTTPResponse({}, status=404)

    ok_client = tb_client.TradingBoardClient(
        base_url="http://127.0.0.1:4200",
        agent_token="test-agent-token",
        opener=_ok_opener,
    )
    prop = tool_harness._propose_ring1_tool(
        "propose_watchlist_sync",
        {"plan": ["AMD"], "prune": True, "prune_watch": True},
        client=ok_client,
        store=store,
    )
    assert prop.payload["body"]["portfolio"] == ["SPY"]
    assert prop.payload["body"]["prune_buckets"] == ["plan", "watch"]
    assert "INTC" in "\n".join(prop.diff_lines)
    assert "SPY" not in "\n".join(prop.diff_lines)


def test_sidecar_zero_app_imports_bare_if_zero_and_privacy_hygiene() -> None:
    home_leak_re = re.compile(r"(?:^|[\s\"'=])(?:/[Uu]sers/|/[Hh]ome/)")
    py_files = sorted(SIDECAR_DIR.rglob("*.py"))
    assert py_files
    for py_path in py_files:
        text = py_path.read_text(encoding="utf-8")
        tree = ast.parse(text)
        bare_ifs = [
            node.lineno for node in ast.walk(tree) if isinstance(node, ast.If) and not node.orelse
        ]
        assert bare_ifs == [], f"Bare if found in {py_path}: lines {bare_ifs}"
        assert home_leak_re.search(text) is None, f"Forbidden home path literal in {py_path}"

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name != "app" and not alias.name.startswith("app."), (
                        f"Forbidden app.* import in {py_path}: {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                assert node.module != "app" and not node.module.startswith("app."), (
                    f"Forbidden app.* import in {py_path}: {node.module}"
                )
            else:
                pass
