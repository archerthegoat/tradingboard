"""Unit tests for v18 macro_zh KV regex fix and macro_calendar Tier-1/2 allowlist."""

from __future__ import annotations

import pytest

from app.domain import macro_calendar, macro_zh


class TestMacroZhKvRegex:
    def test_space_separated_kv_does_not_eat_next_key(self) -> None:
        text = "前值 3.1% 预期 3.2% 公布值 3.0%"
        assert macro_zh.parse_macro_kv(text) == ("3.1%", "3.2%", "3.0%")

    def test_chinese_comma_thousands_and_unit_suffix(self) -> None:
        text = "前值 1,234K，预期 1,200K，公布值 1,250K"
        assert macro_zh.parse_macro_kv(text) == ("1,234K", "1,200K", "1,250K")

    def test_double_dash_placeholder(self) -> None:
        text = "前值 11.97，预期 --，公布值 81.32"
        assert macro_zh.parse_macro_kv(text) == ("11.97", "--", "81.32")

    def test_em_dash_placeholder_and_middle_dot_delimiter(self) -> None:
        assert macro_zh.parse_macro_kv("前值 2.4% · 预期 — · 公布值 2.6%") == ("2.4%", "—", "2.6%")

    def test_negative_and_english_labels(self) -> None:
        assert macro_zh.parse_macro_kv("Previous: -0.3% Estimate: 0.1% Actual: -0.1%") == (
            "-0.3%",
            "0.1%",
            "-0.1%",
        )

    def test_no_duplication_with_ascii_comma(self) -> None:
        assert macro_zh.parse_macro_kv("前值 4.25%, 预期 4.25%, 公布值 4.00%") == (
            "4.25%",
            "4.25%",
            "4.00%",
        )

    def test_no_space_between_value_and_next_key(self) -> None:
        assert macro_zh.parse_macro_kv("前值 3.1%预期 3.2%公布值 3.0%") == ("3.1%", "3.2%", "3.0%")

    def test_missing_or_non_numeric_value_returns_none(self) -> None:
        assert macro_zh.parse_macro_kv("No structured KV present") == (None, None, None)
        assert macro_zh.parse_macro_kv("") == (None, None, None)
        assert macro_zh.parse_macro_kv("前值 1.50，预期 待定，公布值 1.60") == (
            "1.50",
            None,
            "1.60",
        )


class TestMacroCalendarAllowlist:
    @pytest.mark.parametrize(
        "title",
        [
            "美联储 FOMC 利率决议",
            "Fed Rate Decision",
            "Fed Funds Rate Target",
            "鲍威尔发表讲话",
            "Powell Press Conference",
            "美国 CPI 消费者物价指数公布",
            "Core CPI MoM",
            "美国非农就业报告 (NFP) 公布",
            "Nonfarm Payrolls (Feb)",
            "Unemployment Rate",
            "美国失业率",
            "美国核心 PCE 物价指数公布",
            "GDP QoQ Final",
            "ISM Manufacturing PMI",
            "Retail Sales MoM",
            "Initial Jobless Claims",
            "当周初请失业金人数",
            "JOLTS Job Openings",
            "美国 PPI 生产者物价指数",
            "UMich Consumer Sentiment Preliminary",
            "Michigan Consumer Sentiment",
            "密歇根大学消费者信心指数",
            "Housing Starts",
            "Building Permits",
            "Existing Home Sales",
            "New Home Sales",
            "Durable Goods Orders",
            "核心耐用品订单 环比",
        ],
    )
    def test_allows_tier1_and_tier2_events(self, title: str) -> None:
        assert macro_calendar.is_tier1_or_tier2_macro_catalyst(title, tags=("calendar",)) is True

    @pytest.mark.parametrize(
        "title",
        [
            "4周期国库券配售比例%",
            "5年期TIPS投标倍数",
            "竞争性投标接受总额",
            "8-Week Bill Auction High Yield",
            "10-Year Note Bid-to-Cover Ratio",
            "MBA Mortgage Applications",
            "API Crude Oil Stock Change",
            "Baker Hughes Rig Count",
            "",
        ],
    )
    def test_rejects_low_signal_auction_minutiae_and_non_allowlisted_titles(
        self,
        title: str,
    ) -> None:
        assert macro_calendar.is_tier1_or_tier2_macro_catalyst(title, tags=("calendar",)) is False
        assert macro_calendar.is_tier1_or_tier2_macro_catalyst(title) is False

    def test_calendar_source_and_tag_detection(self) -> None:
        assert macro_calendar.is_macro_calendar_brief(("calendar",)) is True
        assert macro_calendar.is_macro_calendar_brief((), "长桥宏观日程") is True
        assert macro_calendar.is_macro_calendar_brief((), "Longbridge Calendar") is True
        assert macro_calendar.is_macro_calendar_brief((), "美东宏观日程") is True
        assert macro_calendar.is_macro_calendar_brief(("macro",), "Reuters") is False
        assert macro_calendar.is_macro_calendar_brief((), None) is False

    def test_canonical_event_code_tag_accepted_but_generic_calendar_tag_rejected(self) -> None:
        assert (
            macro_calendar.is_tier1_or_tier2_macro_catalyst("Scheduled Release", tags=("FOMC",))
            is True
        )
        assert (
            macro_calendar.is_tier1_or_tier2_macro_catalyst(
                "4周期国库券配售比例%",
                tags=("calendar", "rates"),
            )
            is False
        )
