"""FMP economic calendar rows are reduced to a date and a title (dead stock news parser removed)."""

from app.data import fmp
from app.data.fmp import parse_calendar


def test_calendar_keeps_us_high_impact_and_dead_stock_news_removed():
    assert not hasattr(fmp, "parse_stock_news")
    calendar = parse_calendar(
        [
            {"country": "US", "impact": "High", "date": "2026-11-12 08:30:00", "event": "CPI"},
            {"country": "USA", "impact": "High", "date": "2026-11-18 14:00:00", "event": "FOMC"},
            {"country": "US", "impact": "Low", "date": "2026-11-12", "event": "小数据"},
            {"country": "CN", "impact": "High", "date": "2026-11-12", "event": "中国"},
            {"country": "US", "impact": "High", "date": "2026-12-01", "event": "太远"},
        ],
        "2026-11-09",
        "2026-11-23",
    )
    assert [(item.date, item.title) for item in calendar] == [
        ("2026-11-12", "CPI"),
        ("2026-11-18", "FOMC"),
    ]
    assert parse_calendar("not-a-list", "2026-11-09", "2026-11-23") == []
