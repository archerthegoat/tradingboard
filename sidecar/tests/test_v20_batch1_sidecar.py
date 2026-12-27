"""Offline unit tests for v2.0 Batch 1 Sidecar DSH, SSE keepalive & daily-brief fixes.

Strictly synthetic fixtures, zero `app.*` imports, `BARE_IF_LIMIT = 0`.
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
else:
    pass

from sidecar import (  # noqa: E402
    action_store,
    deepseek_client,
    server,
    tb_client,
    tool_harness,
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


def _make_tb_client(handler: Any = None) -> tb_client.TradingBoardClient:
    def _default_opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        if handler is not None:
            return handler(req, timeout)
        else:
            path = urllib.parse.urlsplit(req.full_url).path
            if path == "/api/status":
                return _FakeHTTPResponse({"generation": 9, "as_of": "2026-12-25"})
            else:
                return _FakeHTTPResponse({"ok": True, "path": path})

    return tb_client.TradingBoardClient(base_url="http://127.0.0.1:4200", opener=_default_opener)


# ---------------------------------------------------------------------------
# 1. DSH `deep` planner cap/directive, tool error digest, truncation & routes
# ---------------------------------------------------------------------------


def test_deep_planner_directive_and_512_cap_with_no_tools_suppressed() -> None:
    seen_chat: list[dict[str, Any]] = []
    seen_stream: list[dict[str, Any]] = []

    class _MockDS:
        config = deepseek_client.DeepSeekConfig(
            api_base="https://api.deepseek.com",
            fast_model="deepseek-chat",
            deep_model="deepseek-reasoner",
            api_key="sk-synth",
        )

        def is_configured(self) -> bool:
            return True

        def chat_complete(
            self,
            messages: list[dict[str, Any]],
            *,
            model: str | None = None,
            max_tokens: int = 8192,
            **_kwargs: Any,
        ) -> deepseek_client.DeepSeekResponse:
            seen_chat.append({"model": model, "max_tokens": max_tokens, "messages": messages})
            return deepseek_client.DeepSeekResponse(
                model=model or "deepseek-chat",
                content="NO_TOOLS",
                reasoning_content="",
                finish_reason="stop",
                usage={},
                tool_calls=(),
            )

        def stream_chat(
            self,
            messages: list[dict[str, Any]],
            *,
            model: str | None = None,
            max_tokens: int = 8192,
            **_kwargs: Any,
        ) -> Any:
            seen_stream.append({"model": model, "max_tokens": max_tokens, "messages": messages})
            yield {"type": "reasoning", "text": "思考中"}
            yield {"type": "delta", "text": "最终深度回答"}
            yield {"type": "done", "finish_reason": "stop", "usage": {}}

    events = list(
        tool_harness.stream_harness_chat(
            message="直接基于上下文总结",
            mode="deep",
            ui_context={"page": "radar"},
            client=_make_tb_client(),
            ds_client=_MockDS(),  # type: ignore[arg-type]
            store=action_store.ActionStore(),
        )
    )
    assert len(seen_chat) == 1
    assert seen_chat[0]["max_tokens"] == 512
    assert tool_harness.DEEP_TOOL_PLANNER_MAX_TOKENS == 512
    planner_sys = [m["content"] for m in seen_chat[0]["messages"] if m["role"] == "system"]
    assert any("NO_TOOLS" in txt and "工具规划阶段" in txt for txt in planner_sys)

    # Planner directive and `NO_TOOLS` token must never leak into reasoner messages or user deltas.
    assert len(seen_stream) == 1
    assert seen_stream[0]["model"] == "deepseek-reasoner"
    deep_sys = [m["content"] for m in seen_stream[0]["messages"] if m["role"] == "system"]
    assert all("工具规划阶段" not in txt for txt in deep_sys)
    deltas = "".join(data["text"] for ev, data in events if ev == "delta")
    assert "NO_TOOLS" not in deltas
    assert "最终深度回答" in deltas


def test_deep_mode_records_all_tool_errors_in_digest() -> None:
    seen_deep_user: list[str] = []
    round_box = {"n": 0}

    def _tb_handler(req: Any, _timeout: float) -> _FakeHTTPResponse:
        path = urllib.parse.urlsplit(req.full_url).path
        if path == "/api/status":
            return _FakeHTTPResponse({"generation": 9, "as_of": "2026-12-25"})
        elif path == "/api/screens/radar":
            return _FakeHTTPResponse({"as_of": "2026-12-25", "ok": True})
        elif path == "/api/screens/market":
            raise tb_client.TradingBoardClientError(
                "TB GET /api/screens/market -> HTTP 500",
                status_code=500,
                detail="synthetic backend boom",
            )
        else:
            return _FakeHTTPResponse({"ok": True})

    class _MockDS:
        config = deepseek_client.DeepSeekConfig(
            api_base="https://api.deepseek.com",
            fast_model="deepseek-chat",
            deep_model="deepseek-reasoner",
            api_key="sk-synth",
        )

        def is_configured(self) -> bool:
            return True

        def chat_complete(self, _messages: list[dict[str, Any]], **_kwargs: Any) -> Any:
            round_box["n"] += 1
            if round_box["n"] == 1:
                calls = [
                    # 1. Invalid JSON arguments
                    deepseek_client.ToolCall(
                        id="c_bad_json", name="tb_get_screen", arguments="{not-json"
                    ),
                    # 2. Execution exception (HTTP 500)
                    deepseek_client.ToolCall(
                        id="c_exec_err",
                        name="tb_get_screen",
                        arguments='{"screen":"market"}',
                    ),
                    # 3..13: fill remaining budget (total=12 incl. bad_json + exec_err) + 1 over
                    *[
                        deepseek_client.ToolCall(
                            id=f"c_ok_{i}",
                            name="tb_get_screen",
                            arguments='{"screen":"radar"}',
                        )
                        for i in range(11)
                    ],
                ]
                return deepseek_client.DeepSeekResponse(
                    model="deepseek-chat",
                    content="",
                    reasoning_content="",
                    finish_reason="tool_calls",
                    usage={},
                    tool_calls=tuple(calls),
                )
            else:
                return deepseek_client.DeepSeekResponse(
                    model="deepseek-chat",
                    content="NO_TOOLS",
                    reasoning_content="",
                    finish_reason="stop",
                    usage={},
                    tool_calls=(),
                )

        def stream_chat(self, messages: list[dict[str, Any]], **_kwargs: Any) -> Any:
            seen_deep_user.append(str(messages[-1]["content"]))
            yield {"type": "delta", "text": "已说明失败项"}
            yield {"type": "done", "finish_reason": "stop", "usage": {}}

    list(
        tool_harness.stream_harness_chat(
            message="测试错误摘要",
            mode="deep",
            client=_make_tb_client(_tb_handler),
            ds_client=_MockDS(),  # type: ignore[arg-type]
            store=action_store.ActionStore(),
        )
    )
    assert len(seen_deep_user) == 1
    marker = "## Verified Tool Outputs (Ring 0 & Ring 1 Proposals)\n"
    raw_digest = seen_deep_user[0].split(marker, 1)[1].split("\n\n请结合以上", 1)[0]
    digest = json.loads(raw_digest)
    errors = [item for item in digest if item.get("status") == "error"]
    assert len(errors) == 3
    err_texts = [str(e.get("error") or "") for e in errors]
    assert any("invalid JSON arguments" in t for t in err_texts)
    assert any("synthetic backend boom" in t for t in err_texts)
    assert any("Tool call budget reached" in t for t in err_texts)
    for err_item in errors:
        assert err_item["tool"] == "tb_get_screen"
        assert err_item["ring"] == 0


def test_digest_and_history_truncation_limits() -> None:
    # MAX_DIGEST_CHARS progressive truncation keeps largest `data` marked `_truncated=True`
    # while preserving metadata fields (`tool`/`ring`/`status`/`error`/`summary`).
    digest = [
        {
            "tool": "tb_get_screen",
            "ring": 0,
            "summary": "大载荷屏幕",
            "data": {"blob": "X" * 70_000},
        },
        {
            "tool": "tb_get_screen",
            "ring": 0,
            "summary": "小载荷屏幕",
            "data": {"small": 42},
        },
        {
            "tool": "tb_get_ticker_facts",
            "ring": 0,
            "status": "error",
            "error": "HTTP 404 not found",
        },
    ]
    compact_json = tool_harness._compact_digest_json(digest)
    assert len(compact_json) <= tool_harness.MAX_DIGEST_CHARS == 48_000
    parsed = json.loads(compact_json)
    assert parsed[0]["tool"] == "tb_get_screen"
    assert parsed[0]["ring"] == 0
    assert parsed[0]["summary"] == "大载荷屏幕"
    assert parsed[0]["data"]["_truncated"] is True
    assert parsed[1]["data"] == {"small": 42}
    assert parsed[2] == {
        "tool": "tb_get_ticker_facts",
        "ring": 0,
        "status": "error",
        "error": "HTTP 404 not found",
    }

    # MAX_HISTORY_TOTAL_CHARS keeps newest messages within 36,000 chars and
    # enforces alternating (user, assistant) turns starting with user and ending
    # with assistant so deepseek-reasoner never gets HTTP 400.
    history = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"M{i:02d}_" + "a" * 5000}
        for i in range(10)
    ]
    sanitized = tool_harness._sanitize_history(history)
    total_chars = sum(len(m["content"]) for m in sanitized)
    assert total_chars <= tool_harness.MAX_HISTORY_TOTAL_CHARS == 36_000
    assert sanitized[-1]["content"].startswith("M09_")
    assert sanitized[-1]["role"] == "assistant"
    assert sanitized[0]["content"].startswith("M04_")
    assert sanitized[0]["role"] == "user"
    assert len(sanitized) == 6
    assert [m["role"] for m in sanitized] == ["user", "assistant"] * 3

    # Consecutive same-role turns coalesce and trailing user turns are dropped.
    messy_history = [
        {"role": "assistant", "content": "orphan"},
        {"role": "user", "content": "u1"},
        {"role": "user", "content": "u2"},
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "dangling-user"},
    ]
    clean_messy = tool_harness._sanitize_history(messy_history)
    assert [m["role"] for m in clean_messy] == ["user", "assistant"]
    assert clean_messy[0]["content"] == "u1\n\nu2"
    assert clean_messy[1]["content"] == "a1"


def test_fast_mode_emits_double_newline_separator_after_preamble() -> None:
    call_idx = {"n": 0}

    class _MockDS:
        config = deepseek_client.DeepSeekConfig(
            api_base="https://api.deepseek.com",
            fast_model="deepseek-chat",
            deep_model="deepseek-reasoner",
            api_key="sk-synth",
        )

        def is_configured(self) -> bool:
            return True

        def stream_chat(self, _messages: list[dict[str, Any]], **_kwargs: Any) -> Any:
            call_idx["n"] += 1
            if call_idx["n"] == 1:
                yield {"type": "delta", "text": "先查询雷达数据。"}
                yield {
                    "type": "tool_calls",
                    "tool_calls": [
                        deepseek_client.ToolCall(
                            id="c1", name="tb_get_screen", arguments='{"screen":"radar"}'
                        )
                    ],
                }
                yield {"type": "done", "finish_reason": "tool_calls", "usage": {}}
            else:
                yield {"type": "delta", "text": "综合结论如下。"}
                yield {"type": "done", "finish_reason": "stop", "usage": {}}

    events = list(
        tool_harness.stream_harness_chat(
            message="看看雷达",
            mode="fast",
            client=_make_tb_client(),
            ds_client=_MockDS(),  # type: ignore[arg-type]
            store=action_store.ActionStore(),
        )
    )
    delta_chunks = [data["text"] for ev, data in events if ev == "delta"]
    assert delta_chunks[:3] == ["先查询雷达数据。", "\n\n", "综合结论如下。"]
    full_text = "".join(delta_chunks)
    assert "先查询雷达数据。\n\n综合结论如下。" in full_text


def test_valid_screens_and_tb_client_allow_three_new_routes() -> None:
    expected = {
        "production_signals": "/api/screens/production-signals",
        "spx_weekly_priors": "/api/screens/spx-weekly-priors",
        "factor_lab": "/api/screens/factor-lab",
    }
    for key, path in expected.items():
        assert tool_harness.VALID_SCREENS[key] == path

    tool_by_name = {t["function"]["name"]: t["function"] for t in tool_harness.OPENAI_TOOLS}
    screen_fn = tool_by_name["tb_get_screen"]
    enum_vals = screen_fn["parameters"]["properties"]["screen"]["enum"]
    for key in expected:
        assert key in enum_vals
        assert key in screen_fn["description"]

    requested: list[str] = []

    def _handler(req: Any, _timeout: float) -> _FakeHTTPResponse:
        path = urllib.parse.urlsplit(req.full_url).path
        requested.append(path)
        return _FakeHTTPResponse({"screen": path, "ok": True})

    cli = _make_tb_client(_handler)
    for key, path in expected.items():
        payload, _summary, _card = tool_harness._execute_ring0_tool(
            "tb_get_screen",
            {"screen": key},
            client=cli,
            inbox_reader=None,
            citation="[tb_data_hash:1234567890ab]",
        )
        assert payload["screen"] == path
    assert requested == list(expected.values())


def test_cancel_event_stops_fast_and_deep_streams_promptly() -> None:
    cancel_fast = threading.Event()
    chunks_emitted = {"n": 0}

    class _FastDS:
        config = deepseek_client.DeepSeekConfig(
            api_base="https://api.deepseek.com",
            fast_model="deepseek-chat",
            deep_model="deepseek-reasoner",
            api_key="sk-synth",
        )

        def is_configured(self) -> bool:
            return True

        def stream_chat(self, _messages: list[dict[str, Any]], **_kwargs: Any) -> Any:
            for i in range(5):
                chunks_emitted["n"] += 1
                yield {"type": "delta", "text": f"chunk_{i}"}
                if i == 0:
                    cancel_fast.set()
                else:
                    pass
            yield {"type": "done", "finish_reason": "stop", "usage": {}}

    fast_events = list(
        tool_harness.stream_harness_chat(
            message="取消测试",
            mode="fast",
            client=_make_tb_client(),
            ds_client=_FastDS(),  # type: ignore[arg-type]
            store=action_store.ActionStore(),
            cancel_event=cancel_fast,
        )
    )
    assert chunks_emitted["n"] == 2
    assert all(ev != "done" for ev, _ in fast_events)

    cancel_deep = threading.Event()
    deep_stream_called = {"flag": False}

    class _DeepDS:
        config = deepseek_client.DeepSeekConfig(
            api_base="https://api.deepseek.com",
            fast_model="deepseek-chat",
            deep_model="deepseek-reasoner",
            api_key="sk-synth",
        )

        def is_configured(self) -> bool:
            return True

        def chat_complete(self, _messages: list[dict[str, Any]], **_kwargs: Any) -> Any:
            cancel_deep.set()
            return deepseek_client.DeepSeekResponse(
                model="deepseek-chat",
                content="",
                reasoning_content="",
                finish_reason="tool_calls",
                usage={},
                tool_calls=(
                    deepseek_client.ToolCall(
                        id="c1", name="tb_get_screen", arguments='{"screen":"radar"}'
                    ),
                ),
            )

        def stream_chat(self, _messages: list[dict[str, Any]], **_kwargs: Any) -> Any:
            deep_stream_called["flag"] = True
            yield {"type": "delta", "text": "should not run"}

    deep_events = list(
        tool_harness.stream_harness_chat(
            message="取消深度模式",
            mode="deep",
            client=_make_tb_client(),
            ds_client=_DeepDS(),  # type: ignore[arg-type]
            store=action_store.ActionStore(),
            cancel_event=cancel_deep,
        )
    )
    assert deep_stream_called["flag"] is False
    assert all(ev not in ("tool_trace", "done") for ev, _ in deep_events)


# ---------------------------------------------------------------------------
# 2. `/ai/daily-brief` semantics, max_tokens=700, truncation & force cooldown
# ---------------------------------------------------------------------------


def test_daily_brief_defensive_sleeve_status_and_rel_1d_vs_spy_pct() -> None:
    _p1, _p2, p3_inactive_above = server._compact_production_signals(
        {
            "p3": {
                "status": "ok",
                "spy_above_200dma": True,
                "top_symbols": ["XLK"],
                "defensive_asset": None,
            }
        }
    )
    assert p3_inactive_above is not None
    assert p3_inactive_above["defensive_sleeve_status"] == "inactive_spy_above_200dma"
    assert "defensive_asset" not in p3_inactive_above

    _p1, _p2, p3_inactive_below = server._compact_production_signals(
        {
            "p3": {
                "status": "ok",
                "spy_above_200dma": False,
                "top_symbols": [],
                "defensive_asset": None,
            }
        }
    )
    assert p3_inactive_below is not None
    assert p3_inactive_below["defensive_sleeve_status"] == "inactive"
    assert "defensive_asset" not in p3_inactive_below

    _p1, _p2, p3_active = server._compact_production_signals(
        {
            "p3": {
                "status": "ok",
                "spy_above_200dma": False,
                "top_symbols": [],
                "defensive_asset": "SHY",
            }
        }
    )
    assert p3_active is not None
    assert p3_active["defensive_sleeve_status"] == "active"
    assert p3_active["defensive_asset"] == "SHY"

    _as_of, facts, _h = server._build_daily_brief_facts(
        {
            "as_of": "2026-12-25",
            "market_summary": {"anchors": [{"key": "SPX", "value": 7431.0, "change_1d": 0.71}]},
        },
        {
            "as_of": "2026-12-25",
            "groups": [{"key": "xl", "rows": [{"symbol": "XLK", "label": "科技", "rel_1d": 1.25}]}],
        },
        {"as_of": "2026-12-25"},
    )
    assert facts["sectors"]["spx_change_1d_pct"] == 0.71
    xlk = facts["sectors"]["xl_leaders"][0]
    assert xlk["rel_1d_vs_spy_pct"] == 1.25
    assert "rel_1d" not in xlk
    assert "rel_1d_vs_spy_pct" in server._DAILY_BRIEF_SYSTEM_PROMPT
    assert "严禁表述为绝对涨跌" in server._DAILY_BRIEF_SYSTEM_PROMPT
    assert "inactive_spy_above_200dma" in server._DAILY_BRIEF_SYSTEM_PROMPT


def test_daily_brief_max_tokens_700_length_uncached_and_force_cooldown(
    tmp_path: Path, monkeypatch: Any
) -> None:
    _clean_env(monkeypatch)
    fake_now = {"t": 100.0}
    monkeypatch.setattr(server.time, "monotonic", lambda: fake_now["t"])

    ds_calls: list[dict[str, Any]] = []
    ds_behavior = {"finish_reason": "stop", "label": "v1"}

    def _tb_opener(req: Any, timeout: float = 15.0) -> _FakeHTTPResponse:
        path = urllib.parse.urlsplit(req.full_url).path
        if path == "/api/screens/radar":
            return _FakeHTTPResponse(
                {
                    "as_of": "2026-12-25",
                    "daily_verdict": {"posture_label": "中性"},
                    "market_summary": {
                        "anchors": [{"key": "SPX", "value": 7431.0, "change_1d": 0.5}]
                    },
                    "p3": {"status": "ok", "spy_above_200dma": True, "defensive_asset": None},
                }
            )
        elif path == "/api/screens/sectors":
            return _FakeHTTPResponse(
                {
                    "as_of": "2026-12-25",
                    "groups": [
                        {"key": "xl", "rows": [{"symbol": "XLK", "label": "科技", "rel_1d": 0.8}]}
                    ],
                }
            )
        else:
            return _FakeHTTPResponse({"as_of": "2026-12-25"})

    def _ds_opener(req: Any, timeout: float = 30.0) -> _FakeHTTPResponse:
        body = json.loads(req.data.decode("utf-8"))
        ds_calls.append(body)
        return _FakeHTTPResponse(
            {
                "model": "deepseek-chat",
                "choices": [
                    {
                        "message": {"content": f"**盘面定调**：{ds_behavior['label']}。"},
                        "finish_reason": ds_behavior["finish_reason"],
                    }
                ],
                "usage": {"total_tokens": 120},
            }
        )

    cache_dir = tmp_path / "brief_b1"
    rt = server.SidecarRuntime(
        tb_client=tb_client.TradingBoardClient(base_url="http://127.0.0.1:4200", opener=_tb_opener),
        ds_client=deepseek_client.DeepSeekClient(
            deepseek_client.DeepSeekConfig(
                api_base="https://api.deepseek.com",
                fast_model="deepseek-chat",
                deep_model="deepseek-reasoner",
                api_key="sk-synth",
            ),
            opener=_ds_opener,
        ),
        cache_dir=cache_dir,
    )
    with TestClient(server.create_app(rt, enforce_isolation=True)) as tc:
        # 1. Truncated response (`finish_reason == "length"`) must NOT persist to disk cache.
        ds_behavior["finish_reason"] = "length"
        ds_behavior["label"] = "clipped"
        r_trunc = tc.post("/ai/daily-brief/warm", json={})
        assert r_trunc.status_code == 200
        d_trunc = r_trunc.json()
        assert d_trunc["status"] == "error"
        assert "finish_reason=length" in d_trunc["error"]
        assert ds_calls[0]["max_tokens"] == 700
        assert not (cache_dir / "daily_brief.json").exists()

        # 2. Clean response succeeds and populates cache.
        ds_behavior["finish_reason"] = "stop"
        ds_behavior["label"] = "first_good"
        r1 = tc.post("/ai/daily-brief/warm", json={})
        assert r1.status_code == 200
        assert r1.json()["status"] == "ready"
        assert r1.json()["cached"] is False
        assert "first_good" in r1.json()["summary_md"]
        assert len(ds_calls) == 2

        # 3. Default warm (`force=False`) hits cache.
        r_hit = tc.post("/ai/daily-brief/warm", json={})
        assert r_hit.json()["cached"] is True
        assert len(ds_calls) == 2

        # 4. First `force=true` bypasses cache and starts 15s cooldown.
        ds_behavior["label"] = "forced_v2"
        r_f1 = tc.post("/ai/daily-brief/warm?force=true", json={})
        assert r_f1.status_code == 200
        assert r_f1.json()["status"] == "ready"
        assert r_f1.json()["cached"] is False
        assert "forced_v2" in r_f1.json()["summary_md"]
        assert len(ds_calls) == 3

        # 5. Immediate spam click within 15s returns cached brief without burning quota.
        fake_now["t"] += 5.0
        ds_behavior["label"] = "should_not_run"
        r_cool = tc.post("/ai/daily-brief/warm?force=true", json={})
        assert r_cool.status_code == 200
        assert r_cool.json()["cached"] is True
        assert "forced_v2" in r_cool.json()["summary_md"]
        assert len(ds_calls) == 3

        # 6. Once >=15s elapses, `force=true` regenerates again (and preserves stale on error).
        fake_now["t"] += 11.0
        ds_behavior["finish_reason"] = "length"
        ds_behavior["label"] = "clipped_after_force"
        r_f_err = tc.post("/ai/daily-brief/warm?force=true", json={})
        assert r_f_err.status_code == 200
        assert r_f_err.json()["status"] == "error"
        assert r_f_err.json()["stale_brief"] is not None
        assert "forced_v2" in r_f_err.json()["stale_brief"]["summary_md"]
        assert len(ds_calls) == 4


# ---------------------------------------------------------------------------
# 3. `/ai/chat` SSE keepalive heartbeats & clean disconnect cancellation
# ---------------------------------------------------------------------------


def test_chat_sse_keepalive_and_clean_disconnect(tmp_path: Path, monkeypatch: Any) -> None:
    _clean_env(monkeypatch)
    monkeypatch.setattr(server, "_CHAT_SSE_KEEPALIVE_SECONDS", 0.05)

    class _SlowDS:
        config = deepseek_client.DeepSeekConfig(
            api_base="https://api.deepseek.com",
            fast_model="deepseek-chat",
            deep_model="deepseek-reasoner",
            api_key="sk-synth",
        )

        def is_configured(self) -> bool:
            return True

        def stream_chat(self, _messages: list[dict[str, Any]], **_kwargs: Any) -> Any:
            time.sleep(0.18)
            yield {"type": "delta", "text": "慢流完成"}
            yield {"type": "done", "finish_reason": "stop", "usage": {}}

    rt_slow = server.SidecarRuntime(
        tb_client=_make_tb_client(),
        ds_client=_SlowDS(),  # type: ignore[arg-type]
        cache_dir=tmp_path / "chat_keepalive",
    )
    with TestClient(server.create_app(rt_slow, enforce_isolation=True)) as tc:
        resp = tc.post("/ai/chat", json={"message": "测试心跳", "mode": "fast"})
        assert resp.status_code == 200
        assert ": keepalive\n\n" in resp.text
        assert "慢流完成" in resp.text
        assert "event: done" in resp.text

    # Verify disconnect sets `cancel_event` and exits promptly without hanging.
    captured_cancel: dict[str, threading.Event] = {}
    orig_stream = tool_harness.stream_harness_chat

    def _spy_stream(**kwargs: Any) -> Any:
        ev = kwargs.get("cancel_event")
        assert isinstance(ev, threading.Event)
        captured_cancel["ev"] = ev
        yield ("meta", {"as_of": "2026-12-25"})
        for _ in range(100):
            if ev.is_set():
                return
            else:
                time.sleep(0.02)

    monkeypatch.setattr(tool_harness, "stream_harness_chat", _spy_stream)
    disconnect_checks = {"n": 0}

    async def _fake_disconnected(_self: Any) -> bool:
        disconnect_checks["n"] += 1
        return disconnect_checks["n"] >= 1

    monkeypatch.setattr(server.Request, "is_disconnected", _fake_disconnected)

    async def _run_disconnect() -> str:
        app = server.create_app(rt_slow, enforce_isolation=True)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:4201") as ac:
            r = await ac.post("/ai/chat", json={"message": "断开测试", "mode": "fast"})
            assert r.status_code == 200
            return r.text

    try:
        body = asyncio.run(_run_disconnect())
    finally:
        monkeypatch.setattr(tool_harness, "stream_harness_chat", orig_stream)

    assert "event: meta" in body
    assert "event: done" not in body
    assert "ev" in captured_cancel
    assert captured_cancel["ev"].is_set()
