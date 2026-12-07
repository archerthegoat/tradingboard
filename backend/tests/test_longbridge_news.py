"""Longbridge CLI environment, auth error remediation, and news/macro parsing."""

import pytest

from app.data import longbridge
from app.data.longbridge import parse_macro, parse_news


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


def test_news_keeps_the_chinese_title_and_macro_keeps_eight():
    articles = parse_news(
        """
        [
          {
            "id": "1",
            "title": "黄仁勋个人丑闻叠加内部调查 英伟达股价夜盘跳水",
            "url": "https://longbridge.cn/news/1",
            "published_at": "2026-11-09T06:34:02Z"
          },
          {"id": "2", "title": "  ", "published_at": "2026-11-09T06:00:00Z"}
        ]
        """,
        "NVDA",
    )
    assert len(articles) == 1
    assert articles[0].symbol == "NVDA"
    assert articles[0].title.startswith("黄仁勋")
    macro = parse_macro(
        """
        {"date": "2026-11-09", "list": [
          {"date": "2026-11-09", "infos": [
            {"content": "美国, 消费者物价指数(CPI)", "date": "20:30", "star": 3},
            {"content": "", "date": "08:30", "star": 3}
          ]}
        ]}
        """
    )
    assert [(item.date, item.clock, item.text) for item in macro] == [
        ("2026-11-09", "20:30", "美国, 消费者物价指数(CPI)")
    ]
