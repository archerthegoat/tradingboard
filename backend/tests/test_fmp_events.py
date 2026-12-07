"""FMP news and calendar rows are reduced to a date and a title."""

from app.data.fmp import parse_calendar, parse_stock_news


def test_news_keeps_five_titled_rows_and_calendar_keeps_us_high_impact():
    news = parse_stock_news(
        [
            {"title": " 英伟达财报 ", "publishedDate": "2026-11-18 16:00:00"},
            {"title": "", "publishedDate": "2026-11-18"},
            {"publishedDate": "2026-11-18"},
            *({"title": f"n{i}", "publishedDate": "2026-11-01"} for i in range(6)),
        ]
    )
    assert news[0].title == "英伟达财报"
    assert len(news) == 5
    calendar = parse_calendar(
        [
            {"country": "US", "impact": "High", "date": "2026-11-12 08:30:00", "event": "CPI"},
            {"country": "US", "impact": "Low", "date": "2026-11-12", "event": "小数据"},
            {"country": "CN", "impact": "High", "date": "2026-11-12", "event": "中国"},
            {"country": "US", "impact": "High", "date": "2026-12-01", "event": "太远"},
        ],
        "2026-11-09",
        "2026-11-23",
    )
    assert [(item.date, item.title) for item in calendar] == [("2026-11-12", "CPI")]
