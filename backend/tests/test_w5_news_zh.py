"""Comprehensive offline tests for Wave 5 Full-Chinese Macro News & Calendar Pipeline + M32.

Covers:
1. Migration #32 exact `sqlite_master` parity vs `schema_latest.sql`, live v31 -> v32 upgrade,
   and `news_briefs.lang` CHECK constraint.
2. Layer 1 pure deterministic dictionary (`macro_zh.py`): 44+ canonical entries (all pass
   `_lint_untrusted_text`), modifier preservation (`MoM/环比`, `YoY/同比`, `QoQ/季环比`,
   `Prelim/初值`, `Final/终值`, `Rev/修正值`, `SA/季调`, `(Feb)` -> `(2月)`), longest-first
   matching, `format_macro_kv_zh`, and `parse_macro_kv` (Chinese & legacy English).
3. Layer 2 incremental cached DeepSeek translation (`news_translate.py`) via `httpx.MockTransport`:
   - `DEEPSEEK_KEY_FILE` precedence over `DEEPSEEK_API_KEY` + unsafe base URL guard.
   - Skip cached `lang='zh'` hashes, skip Layer-1 dict-covered calendar items, skip CJK items.
   - Exact batching (`<= 25` items per HTTP request, `response_format=json_object`, temp 0.0).
   - Graceful fallback on missing key, timeout, HTTP 500, and malformed JSON.
   - Prompt-injection / privacy-lint / oversize / empty / duplicate-ID fallback preserving the
     validated English row (`lang='en'`, `translated_at=None`) without dropping the row.
4. Critical `dedup_hash` stability En -> Zh, DB conflict preservation (`zh` never overwritten by
   degraded `en`), `radar._external_briefs_cover_calendar_event` checking `title_en`, and
   `refresh_news_feeds` end-to-end integration + CJK auto-detect on `POST /api/news/briefs`.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import db
from app.actions.pipeline import datasets as pipeline_datasets
from app.data import news_feeds, news_translate
from app.deps import get_now
from app.domain import macro_zh
from app.screens import memo
from app.screens import news as news_screen
from app.screens import radar as radar_screen

NOW = datetime(2026, 12, 23, 14, 0, tzinfo=UTC)


def _rss_bytes(title: str, description: str, pub_date: str = "2026-12-23T12:00:00Z") -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel><title>Synthetic</title>'
        f"<item><title>{title}</title><description>{description}</description>"
        f"<link>https://example.com/item</link><pubDate>{pub_date}</pubDate></item>"
        "</channel></rss>"
    ).encode()


def _make_prepared(
    title: str,
    summary: str,
    *,
    published_at: str = "2026-12-23T12:00:00Z",
    lang: str = "en",
    dict_covered: bool = False,
    title_en: str | None = None,
    summary_en: str | None = None,
) -> news_screen.PreparedNewsBrief:
    dh = news_screen.compute_brief_dedup_hash("macro", None, published_at, title)
    brief = news_screen.NewsBriefInput(
        scope="macro",
        symbol=None,
        pillar="rates",
        catalyst_type="macro",
        sentiment=0,
        importance=2,
        title=title,
        summary=summary,
        tags=["rss"],
        source_name="CNBC Economy",
        source_url="https://example.com/article",
        published_at=published_at,
        dedup_hash=dh,
        provenance="fact",
    )
    return news_screen.PreparedNewsBrief(
        brief=brief,
        dedup_hash=dh,
        title_en=title_en,
        summary_en=summary_en,
        lang="zh" if lang == "zh" else "en",
        translated_at=None,
        dict_covered=dict_covered,
    )


def _deepseek_ok_response(items: list[dict[str, Any]]) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": "deepseek-chat",
            "choices": [
                {
                    "message": {
                        "content": json.dumps({"items": items}, ensure_ascii=False),
                    },
                    "finish_reason": "stop",
                }
            ],
        },
    )


# ---------------------------------------------------------------------------
# 1. Migration #32 Parity & Live v31 -> v32 Upgrade
# ---------------------------------------------------------------------------


def test_migration_32_parity_live_upgrade_and_lang_check() -> None:
    c_mig = sqlite3.connect(":memory:")
    c_snap = sqlite3.connect(":memory:")
    try:
        c_mig.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS, start=1):
            c_mig.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        c_snap.executescript(db.SCHEMA_LATEST.read_text(encoding="utf-8"))

        assert len(db.MIGRATIONS) == 33
        assert c_mig.execute("PRAGMA user_version").fetchone()[0] == 33
        assert c_snap.execute("PRAGMA user_version").fetchone()[0] == 33

        q = (
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        )
        assert c_mig.execute(q).fetchall() == c_snap.execute(q).fetchall()
    finally:
        c_mig.close()
        c_snap.close()

    c_up = sqlite3.connect(":memory:")
    c_up.row_factory = sqlite3.Row
    try:
        c_up.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS[:31], start=1):
            c_up.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 31

        dh_old = "f" * 64
        c_up.execute(
            "INSERT INTO news_briefs ("
            "dedup_hash, scope, symbol, pillar, catalyst_type, sentiment, importance, "
            "title, summary, tags_json, source_name, source_url, published_at, "
            "ingested_at, expires_at"
            ") VALUES (?, 'macro', NULL, 'rates', 'macro', 0, 3, "
            "'Old EN Title', 'Previous: 0.3% · Estimate: 0.2%', '[]', 'Legacy', NULL, "
            "'2026-12-20T12:00:00Z', '2026-12-20T12:05:00Z', '2027-03-20T12:05:00Z')",
            (dh_old,),
        )
        c_up.commit()

        db._ensure_schema(c_up, memory=True)
        db._ensure_schema(c_up, memory=True)
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 33
        assert c_up.execute("PRAGMA foreign_key_check").fetchall() == []

        row = c_up.execute(
            "SELECT title, title_en, summary_en, lang, translated_at "
            "FROM news_briefs WHERE dedup_hash = ?",
            (dh_old,),
        ).fetchone()
        assert row is not None
        assert (row["title"], row["title_en"], row["summary_en"], row["lang"]) == (
            "Old EN Title",
            None,
            None,
            "en",
        )
        assert row["translated_at"] is None

        # CHECK constraint rejects invalid lang values.
        with pytest.raises(sqlite3.IntegrityError):
            c_up.execute(
                "INSERT INTO news_briefs ("
                "dedup_hash, scope, symbol, pillar, catalyst_type, sentiment, importance, "
                "title, summary, tags_json, source_name, source_url, published_at, "
                "ingested_at, expires_at, lang"
                ") VALUES (?, 'macro', NULL, 'rates', 'macro', 0, 2, "
                "'Bad Lang', 'Bad Lang', '[]', 'Legacy', NULL, "
                "'2026-12-21T12:00:00Z', '2026-12-21T12:05:00Z', '2027-03-21T12:05:00Z', 'jp')",
                ("e" * 64,),
            )
    finally:
        c_up.close()


# ---------------------------------------------------------------------------
# 2. Layer 1 Deterministic Dictionary (`macro_zh.py`)
# ---------------------------------------------------------------------------


def test_macro_zh_covers_all_44_plus_entries_and_passes_privacy_lint() -> None:
    assert len(macro_zh.MACRO_ZH_ENTRIES) >= 44
    for en_label, expected_zh in macro_zh.MACRO_ZH_ENTRIES:
        localized, matched = macro_zh.localize_macro_title(en_label)
        assert matched is True, f"Unmatched entry: {en_label}"
        assert expected_zh in localized, f"{en_label} -> {localized} (expected {expected_zh})"
        # Every canonical Chinese output must pass untrusted-text privacy/prompt lint.
        news_screen._lint_untrusted_text("title", localized)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Core CPI MoM (Feb)", "核心 CPI 环比 (2月)"),
        ("United States, PCE Price Index YoY", "PCE 物价指数 同比"),
        ("GDP QoQ Prelim Q3", "美国 GDP 增速 Q3 季环比 初值"),
        ("Consumer Sentiment Final", "密歇根消费者信心 终值"),
        ("Nonfarm Payrolls Rev SA (Jan)", "非农就业人数 (NFP) 修正值 季调 (1月)"),
        ("Core Retail Sales m/m", "核心零售销售 环比"),
        ("Core Durable Goods Orders MoM", "核心耐用品订单 环比"),
        ("10-Year Note Auction", "10 年期美债拍卖"),
        ("Fed Chair Powell Speaks", "鲍威尔讲话"),
    ],
)
def test_macro_zh_longest_first_and_modifiers(raw: str, expected: str) -> None:
    localized, matched = macro_zh.localize_macro_title(raw)
    assert matched is True
    assert localized == expected


def test_macro_zh_kv_formatting_and_bilingual_parsing() -> None:
    raw_kv = [
        {"key": "Actual", "value": "0.2%", "type": "pct"},
        {"key": "Previous", "value": "<b>0.3%</b>", "type": "pct"},
        {"key": "Estimate", "value": "0.2%\u200b", "type": "pct"},
        {"key": "Ignored", "value": "999"},
    ]
    zh_kv = macro_zh.format_macro_kv_zh(raw_kv)
    assert zh_kv == "前值 0.3% · 预期 0.2% · 公布值 0.2%"
    assert macro_zh.parse_macro_kv(f"核心 PCE 物价指数 环比 — {zh_kv}") == ("0.3%", "0.2%", "0.2%")

    # Partial KV omits missing keys.
    partial_kv = macro_zh.format_macro_kv_zh([{"key": "Forecast", "value": "74.0"}])
    assert partial_kv == "预期 74.0"
    assert macro_zh.parse_macro_kv(partial_kv) == (None, "74.0", None)

    # Legacy English KV remains readable.
    assert macro_zh.parse_macro_kv("Previous: 2.4% · Estimate: 2.5% · Actual: 2.6%") == (
        "2.4%",
        "2.5%",
        "2.6%",
    )
    assert macro_zh.format_macro_kv_zh(None) == ""
    assert macro_zh.parse_macro_kv("No structured KV present") == (None, None, None)

    unmatched, hit = macro_zh.localize_macro_title("NFIB Small Business Optimism Index")
    assert hit is False
    assert unmatched == "NFIB Small Business Optimism Index"


# ---------------------------------------------------------------------------
# 3. Layer 2 Incremental Cached DeepSeek Translation (`news_translate.py`)
# ---------------------------------------------------------------------------


def test_translate_key_file_precedence_and_unsafe_base_guard(tmp_path: Path) -> None:
    key_file = tmp_path / "deepseek.key"
    key_file.write_text("# comment\n\nfile-secret-value\n", encoding="utf-8")
    cfg = news_translate.load_translation_config(
        {
            "DEEPSEEK_KEY_FILE": str(key_file),
            "DEEPSEEK_API_KEY": "env-secret-ignored",
            "DEEPSEEK_API_BASE": "https://api.deepseek.com/v1/",
            "DEEPSEEK_FAST_MODEL": "deepseek-chat",
        }
    )
    assert cfg.api_key == "file-secret-value"
    assert news_translate._completions_url(cfg.api_base) == (
        "https://api.deepseek.com/v1/chat/completions"
    )

    with pytest.raises(news_translate.TranslationConfigError):
        news_translate.load_translation_config({"DEEPSEEK_API_BASE": "http://remote.example.com"})

    loopback = news_translate.load_translation_config(
        {"DEEPSEEK_API_BASE": "http://127.0.0.1:8080", "DEEPSEEK_API_KEY": "tok"}
    )
    assert loopback.api_base == "http://127.0.0.1:8080"


def test_translate_skips_cached_dict_and_cjk_and_handles_lint_fallback() -> None:
    cached_item = _make_prepared("Already translated headline", "Cached English summary")
    dict_item = _make_prepared(
        "核心 CPI 环比",
        "核心 CPI 环比 — 前值 0.3%",
        lang="zh",
        dict_covered=True,
        title_en="Core CPI MoM",
        summary_en="Core CPI MoM — Previous: 0.3%",
    )
    cjk_item = _make_prepared("美联储维持利率不变", "官方声明摘要。")
    ok_item = _make_prepared(
        "Treasury yields ease ahead of Fed minutes",
        "Benchmark 10Y yields dropped 4bps in calm trading.",
        published_at="2026-12-23T12:10:00Z",
    )
    lint_item = _make_prepared(
        "Markets react to central bank liquidity note",
        "Funding spreads stayed narrow overnight.",
        published_at="2026-12-23T12:20:00Z",
    )
    bad_path = "/".join(("", "home", "example", "secret.txt"))
    path_item = _make_prepared(
        "Bank reserve report released early",
        "Overnight facility usage edged lower.",
        published_at="2026-12-23T12:30:00Z",
    )
    missing_id_item = _make_prepared(
        "Equity index futures edge higher",
        "Volume stayed subdued before the holiday.",
        published_at="2026-12-23T12:40:00Z",
    )
    oversize_item = _make_prepared(
        "Oil prices steady after inventory release",
        "Crude stockpiles declined modestly.",
        published_at="2026-12-23T12:50:00Z",
    )

    seen_payloads: list[dict[str, Any]] = []

    def _handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        seen_payloads.append(body)
        assert body["response_format"] == {"type": "json_object"}
        assert body["temperature"] == 0.0
        assert body["max_tokens"] == 2048
        sent = json.loads(body["messages"][1]["content"])
        assert [row["id"] for row in sent] == [0, 1, 2, 3, 4]
        return _deepseek_ok_response(
            [
                {
                    "id": 0,
                    "title": "<b>美债收益率</b>在美联储纪要公布前回落",
                    "summary": "10 年期基准收益率在平稳交投中下行 4bps。",
                },
                {
                    "id": 1,
                    "title": "市场回应央行流动性公告",
                    "summary": "建议买入并增加当前持仓比例。",  # Forbidden lint words!
                },
                {
                    "id": 2,
                    "title": f"银行准备金报告 {bad_path}",  # Local path lint hit!
                    "summary": "隔夜工具使用量小幅下降。",
                },
                # id 3 intentionally omitted -> fallback to EN
                {
                    "id": 4,
                    "title": "超" * 205,  # Exceeds MAX_TITLE_LEN=200 -> fallback to EN
                    "summary": "原油库存小幅下降。",
                },
            ]
        )

    env = {"DEEPSEEK_API_KEY": "synthetic-key", "DEEPSEEK_API_BASE": "https://api.deepseek.com"}
    with httpx.Client(transport=httpx.MockTransport(_handler)) as http:
        out, warnings = news_translate.translate_prepared_briefs(
            [
                cached_item,
                dict_item,
                cjk_item,
                ok_item,
                lint_item,
                path_item,
                missing_id_item,
                oversize_item,
            ],
            existing_translated_hashes={cached_item.dedup_hash},
            now=NOW,
            environ=env,
            http_client=http,
        )

    assert len(seen_payloads) == 1
    assert len(out) == 8  # No rows dropped!

    # Cached, dict-covered, and CJK rows untouched.
    assert out[0].brief.title == "Already translated headline"
    assert out[1].brief.title == "核心 CPI 环比"
    assert out[2].brief.title == "美联储维持利率不变"

    # Valid translation sanitized, preserves English originals, & preserves dedup_hash!
    assert out[3].lang == "zh"
    assert out[3].brief.title == "美债收益率 在美联储纪要公布前回落"
    assert "<" not in out[3].brief.title
    assert out[3].title_en == ok_item.brief.title
    assert out[3].summary_en == ok_item.brief.summary
    assert out[3].dedup_hash == ok_item.dedup_hash
    assert out[3].brief.dedup_hash == ok_item.dedup_hash
    assert out[3].translated_at == "2026-12-23T14:00:00Z"

    # Individual failures fall back to validated English without dropping rows.
    for idx, orig in ((4, lint_item), (5, path_item), (6, missing_id_item), (7, oversize_item)):
        assert out[idx].lang == "en"
        assert out[idx].translated_at is None
        assert out[idx].brief.title == orig.brief.title
        assert out[idx].dedup_hash == orig.dedup_hash

    assert any("TRANSLATE_FALLBACK: 4 条" in w for w in warnings)


def test_translate_batch_cap_25_and_error_fallbacks() -> None:
    many = [_make_prepared(f"Macro headline number {i}", f"Summary text {i}") for i in range(28)]
    batch_sizes: list[int] = []

    def _chunk_handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        sent = json.loads(body["messages"][1]["content"])
        batch_sizes.append(len(sent))
        return _deepseek_ok_response(
            [
                {"id": row["id"], "title": f"宏观快讯 {row['id']}", "summary": f"摘要 {row['id']}"}
                for row in sent
            ]
        )

    env = {"DEEPSEEK_API_KEY": "synthetic-key"}
    with httpx.Client(transport=httpx.MockTransport(_chunk_handler)) as http:
        out, warnings = news_translate.translate_prepared_briefs(
            many, now=NOW, environ=env, http_client=http
        )
    assert batch_sizes == [25, 3]
    assert warnings == []
    assert all(it.lang == "zh" for it in out)

    sample = [_make_prepared("Fed updates discount window terms", "Routine operational update.")]
    # Missing key -> skip with warning.
    out_nokey, w_nokey = news_translate.translate_prepared_briefs(sample, now=NOW, environ={})
    assert out_nokey[0].lang == "en" and out_nokey[0].brief.title == sample[0].brief.title
    assert any("TRANSLATE_SKIP" in w for w in w_nokey)

    # Timeout -> fail-open to English.
    def _timeout(_req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    with httpx.Client(transport=httpx.MockTransport(_timeout)) as http:
        out_to, w_to = news_translate.translate_prepared_briefs(
            sample, now=NOW, environ=env, http_client=http
        )
    assert out_to[0].lang == "en"
    assert any("TRANSLATE_TIMEOUT" in w for w in w_to)

    # HTTP 500 -> fail-open to English.
    with httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(500, text="boom"))
    ) as http:
        out_500, w_500 = news_translate.translate_prepared_briefs(
            sample, now=NOW, environ=env, http_client=http
        )
    assert out_500[0].lang == "en"
    assert any("TRANSLATE_ERR" in w for w in w_500)

    # Bad JSON -> fail-open to English.
    bad_json_resp = httpx.Response(
        200,
        json={"choices": [{"message": {"content": "not valid json"}}]},
    )
    with httpx.Client(transport=httpx.MockTransport(lambda _r: bad_json_resp)) as http:
        out_bad, w_bad = news_translate.translate_prepared_briefs(
            sample, now=NOW, environ=env, http_client=http
        )
    assert out_bad[0].lang == "en"
    assert any("TRANSLATE_ERR" in w for w in w_bad)


# ---------------------------------------------------------------------------
# 4. End-to-End Pipeline, Hash Stability, Conflict Guard, Radar & HTTP CJK
# ---------------------------------------------------------------------------


def test_refresh_news_feeds_dedup_hash_stability_and_conflict_preservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "w5_news_zh.sqlite"
    db.reset_init_cache()
    memo.clear()
    db.init_db(db_file)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "synthetic-key")
    monkeypatch.setenv("DEEPSEEK_API_BASE", "https://api.deepseek.com")

    rss_title = "Federal Reserve publishes Beige Book summary"
    rss_xml = _rss_bytes(rss_title, "Economic activity expanded modestly across districts.")
    fed_url = news_feeds.RSS_FEEDS[0][2]

    def _rss_handler(req: httpx.Request) -> httpx.Response:
        if str(req.url) == fed_url:
            return httpx.Response(200, content=rss_xml)
        else:
            return httpx.Response(200, content=b"<rss><channel></channel></rss>")

    ts_pce = int(datetime(2026, 12, 23, 13, 30, tzinfo=UTC).timestamp())
    cal_payload = {
        "date": "2026-12-23",
        "list": [
            {
                "date": "2026-12-23",
                "infos": [
                    {
                        "market": "US",
                        "content": "Core PCE Price Index MoM",
                        "date": "13:30",
                        "datetime": str(ts_pce),
                        "data_kv": [
                            {"key": "Previous", "value": "0.3%", "type": "pct"},
                            {"key": "Estimate", "value": "0.2%", "type": "pct"},
                            {"key": "Actual", "value": "0.2%", "type": "pct"},
                        ],
                    }
                ],
            }
        ],
    }

    def _fake_lb(args: list[str]) -> str:
        if args[0] == "finance-calendar":
            return json.dumps(cal_payload)
        else:
            return json.dumps([])

    llm_calls = 0

    def _llm_handler(req: httpx.Request) -> httpx.Response:
        nonlocal llm_calls
        llm_calls += 1
        sent = json.loads(json.loads(req.content.decode("utf-8"))["messages"][1]["content"])
        # Dict-covered Core PCE calendar row MUST skip DeepSeek completely!
        assert len(sent) == 1
        assert sent[0]["title"] == rss_title
        return _deepseek_ok_response(
            [
                {
                    "id": 0,
                    "title": "美联储发布褐皮书摘要",
                    "summary": "各辖区经济活动温和扩张。",
                }
            ]
        )

    conn = db.connect(db_file)
    try:
        with (
            httpx.Client(transport=httpx.MockTransport(_rss_handler)) as rss_http,
            httpx.Client(transport=httpx.MockTransport(_llm_handler)) as tr_http,
        ):
            r1 = pipeline_datasets.refresh_news_feeds(
                conn, NOW, rss_http=rss_http, run_lb=_fake_lb, translate_http=tr_http
            )
            assert r1[0].status == "updated"
            assert llm_calls == 1

            # Second ingest sees cached lang='zh' hash -> 0 extra LLM calls & preserves ZH rows!
            r2 = pipeline_datasets.refresh_news_feeds(
                conn, NOW, rss_http=rss_http, run_lb=_fake_lb, translate_http=tr_http
            )
            assert r2[0].status == "updated"
            assert llm_calls == 1

        # Verify persisted items via API screen reader.
        listing = news_screen.read_news_briefs(conn, NOW, hours=72, limit=20)
        assert listing.count == 2
        by_en = {it.title_en: it for it in listing.items}

        pce = by_en["Core PCE Price Index MoM"]
        assert pce.lang == "zh"
        assert pce.title == "核心 PCE 物价指数 环比"
        assert (pce.previous, pce.estimate, pce.actual) == ("0.3%", "0.2%", "0.2%")
        assert pce.dedup_hash == news_screen.compute_brief_dedup_hash(
            "macro", None, "2026-12-23T13:30:00Z", "Core PCE Price Index MoM"
        )

        beige = by_en[rss_title]
        assert beige.lang == "zh"
        assert beige.title == "美联储发布褐皮书摘要"
        assert beige.summary == "各辖区经济活动温和扩张。"
        assert beige.dedup_hash == news_screen.compute_brief_dedup_hash(
            "macro", None, "2026-12-23T12:00:00Z", rss_title
        )

        # Degraded EN re-ingest MUST NOT clobber cached ZH row.
        degraded_en = _make_prepared(rss_title, "Economic activity expanded modestly.")
        news_screen.ingest_pretranslated_briefs(conn, [degraded_en], NOW)
        after = news_screen.read_news_briefs(conn, NOW, hours=72, limit=20)
        beige_after = next(it for it in after.items if it.dedup_hash == beige.dedup_hash)
        assert beige_after.lang == "zh"
        assert beige_after.title == "美联储发布褐皮书摘要"

        # Radar dedup checks `title_en` even when localized `title`/`tags` omit ASCII code.
        custom_translated = news_screen.NewsBriefItem(
            id=99,
            dedup_hash="d" * 64,
            scope="macro",
            symbol=None,
            pillar="rates",
            catalyst_type="macro",
            sentiment=0,
            importance=3,
            title="美国核心通胀月率公布",
            title_en="Core PCE Price Index MoM",
            summary="数据符合预期。",
            tags=["calendar"],
            source_name="Longbridge Calendar",
            source_url=None,
            published_at="2026-12-23T13:30:00Z",
            ingested_at="2026-12-23T14:00:00Z",
            expires_at="2026-12-30T14:00:00Z",
            provenance="fact",
            lang="zh",
        )
        assert radar_screen._external_briefs_cover_calendar_event(
            [custom_translated], event_code="PCE", release_date="2026-12-23"
        )

        # POST /api/news/briefs stays wire-compatible (`extra='forbid'`) and auto-detects CJK.
        monkeypatch.setenv("TB_AGENT_TOKEN", "w5-agent-tok")
        mini = FastAPI()
        mini.include_router(news_screen.router)
        mini.dependency_overrides[get_now] = lambda: NOW
        with TestClient(mini) as tc:
            headers = {"X-TB-Agent-Token": "w5-agent-tok"}
            r_extra = tc.post(
                "/api/news/briefs",
                headers=headers,
                json={
                    "scope": "macro",
                    "catalyst_type": "macro",
                    "sentiment": 0,
                    "importance": 2,
                    "title": "Test",
                    "summary": "Summary",
                    "source_name": "GrokBot",
                    "published_at": "2026-12-23T10:00:00Z",
                    "lang": "zh",  # forbidden extra field on wire input!
                },
            )
            assert r_extra.status_code == 422

            r_cjk = tc.post(
                "/api/news/briefs",
                headers=headers,
                json={
                    "scope": "macro",
                    "catalyst_type": "policy",
                    "sentiment": 0,
                    "importance": 2,
                    "title": "纽约联储隔夜逆回购规模企稳",
                    "summary": "货币市场流动性维持充裕。",
                    "source_name": "GrokBot",
                    "published_at": "2026-12-23T10:00:00Z",
                },
            )
            assert r_cjk.status_code == 200
            fetched = tc.get("/api/news/briefs", params={"hours": 72}).json()["items"]
            cjk_row = next(it for it in fetched if it["title"] == "纽约联储隔夜逆回购规模企稳")
            assert cjk_row["lang"] == "zh"
    finally:
        conn.close()
        memo.clear()
        db.reset_init_cache()
