"""Offline tests for Track 3C — Live News & Macro Calendar Aggregation Pipeline."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from app import db
from app.data import news_feeds, store
from app.screens import memo
from app.screens import news as news_screen
from app.screens import radar as radar_screen

NOW = datetime(2026, 12, 23, 14, 0, tzinfo=UTC)


def _rss_doc(items_xml: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel><title>Synthetic Feed</title>'
        f"{items_xml}"
        "</channel></rss>"
    ).encode()


# ---------------------------------------------------------------------------
# 1. XML Security Guards (XXE / DOCTYPE / ENTITY / Oversize)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        b'<?xml version="1.0"?><!DOCTYPE rss [<!ELEMENT rss ANY>]><rss><channel/></rss>',
        b'<?xml version="1.0"?><!doctype html><rss><channel/></rss>',
        b'<!ENTITY xxe SYSTEM "file:///etc/passwd"><rss/>',
        b'<!entity foo "bar"><rss/>',
        '<?xml version="1.0"?><!DOCTYPE rss><rss/>'.encode("utf-16"),
    ],
)
def test_parse_rss_xml_rejects_doctype_and_entity_before_parsing(payload: bytes) -> None:
    with pytest.raises(ValueError, match="DOCTYPE|ENTITY"):
        news_feeds.parse_rss_xml(
            payload,
            source_name="Federal Reserve",
            catalyst_type="policy",
            provenance="fact",
            now=NOW,
        )


def test_parse_rss_xml_rejects_oversize_payload() -> None:
    oversize = b"x" * (news_feeds.MAX_RSS_BYTES + 1)
    with pytest.raises(ValueError, match="上限"):
        news_feeds.parse_rss_xml(
            oversize,
            source_name="CNBC Economy",
            catalyst_type="macro",
            provenance="fact",
            now=NOW,
        )


# ---------------------------------------------------------------------------
# 2. RSS / Atom Parsing, Dates, Fallbacks, HTTPS Filtering, & Lint Isolation
# ---------------------------------------------------------------------------


def test_parse_rss_xml_handles_rfc2822_iso_links_fallbacks_and_single_dirty_item() -> None:
    bad_local_path = f"/{'Users'}/example/secret.md"
    xml_bytes = _rss_doc(
        f"""
        <item>
          <title>FOMC releases December policy statement</title>
          <description>
            &lt;p&gt;Benchmark rate held steady amid cooling inflation.&lt;/p&gt;
          </description>
          <link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261223a.htm</link>
          <pubDate>Wed, 23 Dec 2026 12:00:00 GMT</pubDate>
        </item>
        <item>
          <title>VIX volatility spikes on options hedging</title>
          <description></description>
          <link>http://insecure.example.com/vix</link>
          <pubDate>2026-12-22T15:30:00Z</pubDate>
        </item>
        <item>
          <title>Dirty item leaked {bad_local_path}</title>
          <description>当前持仓需要减仓</description>
          <link>https://example.com/dirty</link>
          <pubDate>2026-12-23T11:00:00Z</pubDate>
        </item>
        <item>
          <title>Stale macro release outside window</title>
          <description>Older than 72 hours.</description>
          <link>https://example.com/old</link>
          <pubDate>2026-12-18T00:00:00Z</pubDate>
        </item>
        """
    )
    items = news_feeds.parse_rss_xml(
        xml_bytes,
        source_name="Federal Reserve",
        catalyst_type="policy",
        provenance="fact",
        now=NOW,
    )
    assert len(items) == 2

    first, second = items
    assert first.title == "FOMC releases December policy statement"
    assert "<p>" not in first.summary
    assert first.pillar == "rates"
    assert first.importance == 3
    assert first.source_url == (
        "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261223a.htm"
    )
    assert first.published_at == "2026-12-23T12:00:00Z"
    assert "fomc" in first.tags
    assert first.provenance == "fact"

    # Empty description falls back to title; non-https link becomes None.
    assert second.title == "VIX volatility spikes on options hedging"
    assert second.summary == second.title
    assert second.source_url is None
    assert second.pillar == "vol"
    assert second.published_at == "2026-12-22T15:30:00Z"


def test_parse_rss_xml_supports_atom_entries() -> None:
    atom_bytes = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<feed xmlns="http://www.w3.org/2005/Atom">'
        b"<entry>"
        b"<title>Core PCE cools in line with forecasts</title>"
        b"<summary>Monthly index rose 0.2%.</summary>"
        b'<link rel="alternate" href="https://example.com/atom-pce"/>'
        b"<updated>2026-12-23T13:30:00Z</updated>"
        b"</entry>"
        b"</feed>"
    )
    items = news_feeds.parse_rss_xml(
        atom_bytes,
        source_name="CNBC Economy",
        catalyst_type="macro",
        provenance="fact",
        now=NOW,
    )
    assert len(items) == 1
    assert items[0].source_url == "https://example.com/atom-pce"
    assert "pce" in items[0].tags
    assert items[0].pillar == "rates"


# ---------------------------------------------------------------------------
# 3. Longbridge CLI Banner Scanning, Calendar, & Market News
# ---------------------------------------------------------------------------


def test_decode_cli_json_skips_banners_before_and_after() -> None:
    wrapped = (
        "New version 0.35.0 [update available] is ready!\n"
        '{"date": "2026-12-23", "list": []}\n'
        "Run `longbridge update` to upgrade.\n"
    )
    decoded = news_feeds._decode_cli_json(wrapped)
    assert decoded == {"date": "2026-12-23", "list": []}

    with pytest.raises(ValueError, match="有效 JSON"):
        news_feeds._decode_cli_json("only banner text 123 true")


def test_fetch_longbridge_macro_calendar_filters_us_tier1_window_and_formats_kv() -> None:
    ts_pce = int(datetime(2026, 12, 23, 13, 30, tzinfo=UTC).timestamp())
    ts_minor = int(datetime(2026, 12, 23, 15, 0, tzinfo=UTC).timestamp())
    ts_old = int((NOW - timedelta(hours=96)).timestamp())
    ts_far = int((NOW + timedelta(hours=96)).timestamp())

    payload = {
        "date": "2026-12-23",
        "list": [
            {
                "date": "2026-12-23",
                "infos": [
                    {
                        "market": "CN",
                        "content": "China LPR",
                        "date": "01:15",
                        "datetime": str(ts_pce),
                        "type": "macrodata",
                        "data_kv": [{"key": "Actual", "value": "3.1%", "type": "pct"}],
                    },
                    {
                        "market": "US",
                        "content": "Core PCE Price Index MoM",
                        "date": "13:30",
                        "datetime": str(ts_pce),
                        "type": "macrodata",
                        "data_kv": [
                            {"key": "Previous", "value": "0.3%", "type": "pct"},
                            {"key": "Estimate", "value": "0.2%", "type": "pct"},
                            {"key": "Actual", "value": "0.2%", "type": "pct"},
                        ],
                    },
                    {
                        "market": "US",
                        "content": "Consumer Sentiment Final",
                        "date": "15:00",
                        "datetime": str(ts_minor),
                        "type": "macrodata",
                        "data_kv": [{"key": "Estimate", "value": "74.0", "type": "num"}],
                    },
                    {
                        "market": "US",
                        "content": "CPI MoM (Fallback Date)",
                        "date": "13:30",
                        "datetime": "",
                        "type": "macrodata",
                        "data_kv": [],
                    },
                    {
                        "market": "US",
                        "content": "建议买入当前持仓",
                        "date": "14:00",
                        "datetime": str(ts_minor),
                        "type": "macrodata",
                        "data_kv": [],
                    },
                    {
                        "market": "US",
                        "content": "Old GDP Print",
                        "date": "13:30",
                        "datetime": str(ts_old),
                        "type": "macrodata",
                        "data_kv": [],
                    },
                    {
                        "market": "US",
                        "content": "Far Future Retail Sales",
                        "date": "13:30",
                        "datetime": str(ts_far),
                        "type": "macrodata",
                        "data_kv": [],
                    },
                ],
            }
        ],
    }
    raw_cli = f"New version 0.35.0 is available.\n{json.dumps(payload)}\n"
    items = news_feeds.fetch_longbridge_macro_calendar(NOW, run=lambda _args: raw_cli, limit=20)
    assert len(items) == 3

    by_title = {it.title: it for it in items}
    pce = by_title["核心 PCE 物价指数 环比"]
    assert pce.importance == 3
    assert pce.source_name == "Longbridge Calendar"
    assert pce.provenance == "fact"
    assert pce.scope == "macro"
    assert pce.symbol is None
    assert "calendar" in pce.tags and "pce" in pce.tags
    assert "前值 0.3%" in pce.summary
    assert "预期 0.2%" in pce.summary
    assert "公布值 0.2%" in pce.summary
    assert pce.dedup_hash == news_screen.compute_brief_dedup_hash(
        "macro", None, "2026-12-23T13:30:00Z", "Core PCE Price Index MoM"
    )
    assert pce.published_at == "2026-12-23T13:30:00Z"

    cpi = by_title["CPI 消费者物价指数 环比 (Fallback Date)"]
    assert cpi.importance == 3
    assert "calendar" in cpi.tags and "cpi" in cpi.tags
    assert cpi.published_at == "2026-12-23T13:30:00Z"

    minor = by_title["密歇根消费者信心 终值"]
    assert minor.importance == 2
    assert minor.tags == ["calendar"]


def test_fetch_longbridge_market_news_synthesizes_summary_and_filters_dirty_and_stale() -> None:
    rows = [
        {
            "id": "101",
            "title": "S&P 500 steady ahead of Treasury auction",
            "url": "https://longbridge.com/news/101",
            "published_at": "2026-12-23T12:15:00Z",
        },
        {
            "id": "102",
            "title": "Insecure link item",
            "url": "http://example.com/102",
            "published_at": "2026-12-23T11:00:00Z",
        },
        {
            "id": "103",
            "title": "当前持仓比例泄露",
            "url": "https://longbridge.com/news/103",
            "published_at": "2026-12-23T10:00:00Z",
        },
        {
            "id": "104",
            "title": "Expired headline",
            "url": "https://longbridge.com/news/104",
            "published_at": "2026-12-19T00:00:00Z",
        },
    ]
    seen_calls: list[list[str]] = []

    def _fake_run(args: list[str]) -> str:
        seen_calls.append(args)
        return f"New version 0.35.0 is available\n{json.dumps(rows)}\nDone"

    items = news_feeds.fetch_longbridge_market_news(NOW, symbols=("SPY",), run=_fake_run)
    assert seen_calls == [["news", "SPY.US", "--format", "json"]]
    assert len(items) == 2

    first, second = items
    assert first.source_name == "Longbridge News"
    assert first.provenance == "mixed"
    assert first.scope == "macro"
    assert first.symbol is None
    assert first.summary.startswith("SPY 关联市场快讯：")
    assert first.source_url == "https://longbridge.com/news/101"
    assert first.importance == 3  # Treasury auction matches Tier-1 macro

    assert second.title == "Insecure link item"
    assert second.source_url is None


# ---------------------------------------------------------------------------
# 4. Partial-Source Failure Isolation & Cross-Source Deduplication
# ---------------------------------------------------------------------------


def test_collect_live_news_briefs_isolates_failures_and_dedups() -> None:
    shared_title = "Federal Reserve updates liquidity guidance"
    rss_good = _rss_doc(
        f"""
        <item>
          <title>{shared_title}</title>
          <description>Official statement.</description>
          <link>https://www.federalreserve.gov/newsevents/pressreleases/1.htm</link>
          <pubDate>Wed, 23 Dec 2026 12:00:00 GMT</pubDate>
        </item>
        """
    )
    fed_url = news_feeds.RSS_FEEDS[0][2]
    cnbc_econ_url = news_feeds.RSS_FEEDS[1][2]
    cnbc_top_url = news_feeds.RSS_FEEDS[2][2]

    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == fed_url:
            return httpx.Response(200, content=rss_good)
        elif url == cnbc_econ_url:
            return httpx.Response(500, text="upstream down")
        elif url == cnbc_top_url:
            return httpx.Response(200, content=b"a" * (news_feeds.MAX_RSS_BYTES + 10))
        else:
            return httpx.Response(404)

    def _fake_lb(args: list[str]) -> str:
        if args[0] == "finance-calendar":
            raise RuntimeError("authentication failed")
        elif args[1] == "SPY.US":
            return json.dumps(
                [
                    {
                        "id": "dup-1",
                        "title": shared_title,
                        "url": "https://longbridge.com/news/dup-1",
                        "published_at": "2026-12-23T12:30:00Z",
                    },
                    {
                        "id": "uniq-2",
                        "title": "Treasury yields hold steady before close",
                        "url": "https://longbridge.com/news/uniq-2",
                        "published_at": "2026-12-23T13:00:00Z",
                    },
                ]
            )
        else:
            raise RuntimeError("rate limit")

    with httpx.Client(transport=httpx.MockTransport(_handler)) as http:
        briefs, errors = news_feeds.collect_live_news_briefs(NOW, rss_http=http, run_lb=_fake_lb)

    assert len(briefs) == 2
    assert {b.title for b in briefs} == {
        shared_title,
        "Treasury yields hold steady before close",
    }
    assert len(errors) == 4
    joined = "\n".join(errors)
    assert "LB_CALENDAR" in joined
    assert "LB_NEWS_QQQ" in joined
    assert "CNBC_ECON" in joined
    assert "CNBC_TOP" in joined


# ---------------------------------------------------------------------------
# 5. `ingest_validated_briefs` Idempotency & Freshness Source
# ---------------------------------------------------------------------------


def test_ingest_validated_briefs_is_idempotent_and_records_source(tmp_path: Path) -> None:
    db_file = tmp_path / "news_pipeline.sqlite"
    db.reset_init_cache()
    memo.clear()
    db.init_db(db_file)
    conn = db.connect(db_file)
    try:
        briefs = [
            news_screen.NewsBriefInput(
                scope="macro",
                pillar="rates",
                catalyst_type="macro",
                sentiment=0,
                importance=3,
                title="Core PCE Price Index MoM",
                summary="Previous: 0.3% · Estimate: 0.2%",
                tags=["calendar", "pce"],
                source_name="Longbridge Calendar",
                published_at="2026-12-23T13:30:00Z",
                provenance="fact",
            )
        ]
        r1 = news_screen.ingest_validated_briefs(conn, briefs, NOW, freshness_source="rss_lb")
        assert r1.inserted == 1
        assert r1.updated == 0

        r2 = news_screen.ingest_validated_briefs(conn, briefs, NOW, freshness_source="rss_lb")
        assert r2.inserted == 0
        assert r2.updated == 1

        fresh = store.list_freshness(conn)
        assert fresh["NEWS_BRIEFS"]["source"] == "rss_lb"
        assert fresh["NEWS_BRIEFS"]["dataset_group"] == "news"
    finally:
        conn.close()
        memo.clear()
        db.reset_init_cache()


# ---------------------------------------------------------------------------
# 6. Radar Macro Calendar +/-1 Day Dedup & Hash Dedup
# ---------------------------------------------------------------------------


def test_merge_macro_catalysts_with_calendar_dedups_within_plus_minus_one_day() -> None:
    def _make_item(
        item_id: int,
        title: str,
        day: str,
        tags: list[str],
    ) -> news_screen.NewsBriefItem:
        pub = f"{day}T13:30:00Z"
        return news_screen.NewsBriefItem(
            id=item_id,
            dedup_hash=news_screen.compute_brief_dedup_hash("macro", None, pub, title),
            scope="macro",
            symbol=None,
            pillar="rates",
            catalyst_type="macro",
            sentiment=0,
            importance=3,
            title=title,
            summary=title,
            tags=tags,
            source_name="Longbridge Calendar",
            source_url=None,
            published_at=pub,
            ingested_at="2026-12-23T14:00:00Z",
            expires_at="2026-12-30T14:00:00Z",
            provenance="fact",
        )

    # 2026-12-23 is an official PCE release date in macro_calendar.py.
    pce_prev_day = _make_item(1, "Core PCE Price Index", "2026-12-22", ["calendar", "pce"])
    pce_next_day = _make_item(2, "Core PCE Price Index", "2026-12-24", ["calendar", "pce"])
    pce_two_days = _make_item(3, "Core PCE Price Index", "2026-12-25", ["calendar", "pce"])

    assert radar_screen._external_briefs_cover_calendar_event(
        [pce_prev_day], event_code="PCE", release_date="2026-12-23"
    )
    assert radar_screen._external_briefs_cover_calendar_event(
        [pce_next_day], event_code="PCE", release_date="2026-12-23"
    )
    assert not radar_screen._external_briefs_cover_calendar_event(
        [pce_two_days], event_code="PCE", release_date="2026-12-23"
    )

    dup_pce = _make_item(4, "Core PCE Price Index", "2026-12-22", ["calendar", "pce"])
    merged = radar_screen._merge_macro_catalysts_with_calendar([pce_prev_day, dup_pce], NOW)
    # Duplicate external hash collapsed; static Macro Calendar PCE row suppressed via -1d match.
    assert [it.id for it in merged].count(1) == 1
    assert [it.id for it in merged].count(4) == 0
    assert not any(it.source_name == "Macro Calendar" and "pce" in it.tags for it in merged)
