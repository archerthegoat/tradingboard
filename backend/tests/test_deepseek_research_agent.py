"""Unit tests for v19 `ops/research/deepseek_research_agent.py` prompts & AST delegation."""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

from app.domain import factor_screen as fs

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_agent() -> Any:
    path = REPO_ROOT / "ops" / "research" / "deepseek_research_agent.py"
    spec = importlib.util.spec_from_file_location("tb_test_ds_agent_v19", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["tb_test_ds_agent_v19"] = mod
    spec.loader.exec_module(mod)
    return mod


agent = _load_agent()


class _FakeResp:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._buf = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._buf

    def __enter__(self) -> _FakeResp:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_prompts_reflect_real_panel_start_dates_and_diversity_guidance():
    fp = agent._FACTOR_PROPOSE_SYSTEM_PROMPT
    assert '"xasset18_2004"' in fp
    assert "2007-04" in fp and "HYG" in fp
    assert "2003-01" in fp
    assert "2004-11" in fp
    assert "full-history panels:" not in fp.lower()

    gp = agent._GENERATOR_SYSTEM_PROMPT
    assert "risk_adjusted" in gp
    assert "drawdown" in gp
    assert "drawdown:EQUITY_SPX" in gp


def test_factor_propose_accepts_xasset18_2004_panel(tmp_path: Path):
    key_file = tmp_path / "ds.key"
    key_file.write_text("sk-fake-unit-key\n", encoding="utf-8")
    state_dir = tmp_path / "state"
    state_dir.mkdir()

    payload = {
        "factors": [
            {
                "name": "Cross Asset Trend 18",
                "expression": "ema(21) / ema(126) - 1",
                "family": "trend",
                "panel": "xasset18_2004",
                "economic_hypothesis": "2004-start cross-asset momentum",
                "strategy3_mapping": {"primitive": "ema_cross"},
            }
        ]
    }

    def _opener(_req: Any, timeout: float = 120.0) -> _FakeResp:
        return _FakeResp(
            {"choices": [{"message": {"content": json.dumps(payload)}}], "usage": {}}
        )

    res = agent.run_factor_propose_mode(
        state_dir=state_dir,
        utc_date="2026-12-26",
        target_count=5,
        environ={"DEEPSEEK_KEY_FILE": str(key_file)},
        opener=_opener,
    )
    assert res["accepted_count"] == 1
    assert res["factors"][0]["panel"] == "xasset18_2004"


def test_validate_factor_ast_delegates_to_backend_and_fallback_works(monkeypatch):
    called: list[str] = []
    real_parse = fs.parse_factor_expression

    def _spy_parse(expr: str, *, max_depth: int = 4, max_nodes: int = 12) -> Any:
        called.append(expr)
        return real_parse(expr, max_depth=max_depth, max_nodes=max_nodes)

    monkeypatch.setattr(fs, "parse_factor_expression", _spy_parse)
    ok, reason = agent._validate_factor_ast("cs_rank(rs(126, 'SPY'))")
    assert ok is True and reason == "ok"
    assert called == ["cs_rank(rs(126, 'SPY'))"]

    ok_bad, msg_bad = agent._validate_factor_ast("cs_rank(rs(63, 252))")
    assert ok_bad is False and "benchmark" in msg_bad.lower()

    # Minimal pure-stdlib fallback handles valid/invalid expressions when backend is unavailable.
    assert agent._validate_factor_ast_minimal_fallback("ema(21) / ema(126) - 1") == (True, "ok")
    assert agent._validate_factor_ast_minimal_fallback("rs(63, 252)")[0] is False
    assert agent._validate_factor_ast_minimal_fallback("__import__('os')")[0] is False
    assert agent._validate_factor_ast_minimal_fallback("roc(1)") == (True, "ok")

    # Verify BARE_IF_LIMIT = 0.
    for py_path in (
        REPO_ROOT / "ops" / "research" / "deepseek_research_agent.py",
        Path(__file__).resolve(),
    ):
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        bare_ifs = [
            node.lineno for node in ast.walk(tree) if isinstance(node, ast.If) and not node.orelse
        ]
        assert bare_ifs == [], f"Bare if found in {py_path} at lines {bare_ifs}"
