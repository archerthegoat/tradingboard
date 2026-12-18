"""Longbridge CLI environment, auth error remediation, and capital/symbol helpers."""

import pytest

from app.data import longbridge


def test_run_cli_defaults_longbridge_region_to_global_and_allows_override(monkeypatch):
    seen_env: list[dict[str, str] | None] = []

    class Ok:
        returncode = 0
        stdout = "{}"
        stderr = ""

    def fake_run(cmd, **kwargs):
        seen_env.append(kwargs.get("env"))
        return Ok()

    monkeypatch.setattr(longbridge.subprocess, "run", fake_run)
    monkeypatch.delenv("LONGBRIDGE_REGION", raising=False)
    longbridge.run_cli(["capital", "STKA.US", "--format", "json"])
    assert seen_env[-1] is not None
    assert seen_env[-1]["LONGBRIDGE_REGION"] == "global"

    monkeypatch.setenv("LONGBRIDGE_REGION", "")
    longbridge.run_cli(["capital", "STKA.US", "--format", "json"])
    assert seen_env[-1] is not None
    assert seen_env[-1]["LONGBRIDGE_REGION"] == "global"

    monkeypatch.setenv("LONGBRIDGE_REGION", "cn")
    longbridge.run_cli(["capital", "STKA.US", "--format", "json"])
    assert seen_env[-1] is not None
    assert seen_env[-1]["LONGBRIDGE_REGION"] == "cn"


def test_run_cli_auth_error_includes_global_auth_code_remediation(monkeypatch):
    class Expired:
        returncode = 1
        stderr = "Error: Authentication failed: Token refresh request failed"
        stdout = ""

    monkeypatch.setattr(longbridge.subprocess, "run", lambda *args, **kwargs: Expired())

    with pytest.raises(longbridge.AuthError) as exc_info:
        longbridge.run_cli(["kline", "history", "IPONW.US"])

    message = str(exc_info.value)
    assert "Authentication failed" in message
    assert "LONGBRIDGE_REGION=global longbridge auth login --auth-code" in message


def test_dead_news_parsers_removed_and_daily_symbol_preserved():
    assert not hasattr(longbridge, "fetch_news")
    assert not hasattr(longbridge, "fetch_macro")
    assert not hasattr(longbridge, "parse_news")
    assert not hasattr(longbridge, "parse_macro")
    assert longbridge.daily_symbol("NVDA") == "NVDA.US"
    assert longbridge.daily_symbol("BRK-B") == "BRK.B.US"
    assert longbridge.daily_symbol("SPX") == ".SPX.US"
    assert longbridge.daily_symbol("YCA.L") is None
