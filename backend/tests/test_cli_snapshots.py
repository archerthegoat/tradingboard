"""Standard CLI snapshots (`tb snapshot market|sectors`) against temp databases, offline."""

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.cli import main
from app.data import longbridge, store
from app.db import connect
from app.domain.bars import Bar
from app.screens.market import market_screen
from app.universe import BASKET_MEMBERS
from tests.test_market_screen import NOW, dates

BACKEND = Path(__file__).resolve().parents[1]
ENVELOPE = {
    "schema_version",
    "envelope_version",
    "stability",
    "command",
    "as_of",
    "generated_at",
    "data",
    "warnings",
}
CASH_TEXT = "现金不低于"


@pytest.fixture
def db(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "cli.sqlite"
    connect(path).close()
    # Guard: nothing in these tests may fall back to the real database.
    monkeypatch.setenv("TRADINGBOARD_DB", str(tmp_path / "unused.sqlite"))
    return path


def seed(path: Path, symbol: str, values: list[float], volume: float | None = None) -> None:
    conn = connect(path)
    store.upsert_instrument(conn, symbol, "etf", None)
    bars = [Bar(d, v, v, v, v, volume) for d, v in zip(dates(len(values)), values, strict=True)]
    store.upsert_bars(conn, symbol, bars, "fmp", "t")
    conn.commit()
    conn.close()


def seed_series(path: Path, key: str, values: list[float], end: int | None = None) -> None:
    days = dates(end or len(values))[-len(values) :]
    conn = connect(path)
    store.upsert_series(conn, key, list(zip(days, values, strict=True)), "fred", "t")
    conn.commit()
    conn.close()


def seed_market(path: Path) -> None:
    """Same inputs as the market page's vol_shock case, where the old tier sets a cash floor."""
    seed(path, "SPX", [100.0 + i for i in range(260)])
    seed(path, "VIX", [15.0] * 259 + [30.0])
    seed_series(path, "VIX3M", [20.0] * 260)
    seed(path, "HYG", [80.0] * 260)
    seed(path, "IEF", [95.0] * 260)


def run(capsys, *args: str) -> tuple[int, str, str]:
    code = main(list(args), now=NOW)
    out, err = capsys.readouterr()
    return code, out, err


def payload(capsys, *args: str) -> dict:
    code, out, err = run(capsys, *args)
    assert (code, err) == (0, "")
    return json.loads(out)


def test_empty_database_market_is_a_valid_envelope_with_warnings(capsys, db):
    body = payload(capsys, "snapshot", "market", "--db", str(db))
    assert set(body) == ENVELOPE
    assert body["schema_version"] == "tb.market/1"
    assert body["envelope_version"] == "1.0"
    assert body["stability"] == "stable"
    assert body["command"] == "snapshot market"
    assert body["as_of"] is None
    assert body["generated_at"] == "2026-11-06T15:00:00+00:00"
    env = body["data"]["environment"]
    assert set(env) == {
        "conclusion",
        "conclusion_enum",
        "level",
        "level_enum",
        "stance",
        "stance_enum",
        "sentiment",
        "sentiment_enum",
        "appetite",
        "appetite_enum",
        "concentration",
        "concentration_enum",
    }
    assert (env["conclusion"], env["level"], env["stance"]) == ("数据不足", "unknown", None)
    assert env["conclusion_enum"] == {"code": "unknown", "label": "数据不足"}
    assert env["level_enum"] == {"code": "unknown", "label": "数据不足"}
    assert env["stance_enum"] is None
    assert any("SPX" in w for w in body["warnings"])
    assert any("风险结论数据不足" in w for w in body["warnings"])
    missing = next(w for w in body["warnings"] if w.startswith("缺少读数"))
    assert "标普500" in missing and "高收益债利差" in missing
    cards = [c for g in body["data"]["groups"] for c in g["cards"]]
    assert cards and all(c["value"] is None for c in cards if c["key"] != "XL_BREADTH")
    assert all("sparkline" not in c for c in cards)


def test_empty_database_sectors_is_a_valid_envelope_with_warnings(capsys, db):
    body = payload(capsys, "snapshot", "sectors", "--db", str(db))
    assert set(body) == ENVELOPE
    assert (body["command"], body["as_of"]) == ("snapshot sectors", None)
    data = body["data"]
    assert set(data) == {
        "rrg_version",
        "stretch_version",
        "stretch_min_obs",
        "evidence_status",
        "tier_version",
        "basket_version",
        "resilience_version",
        "tier_benchmark_status",
        "tier_benchmark_status_enum",
        "tier_benchmark_warning",
        "pullback_window",
        "weekly_rrg_as_of",
        "daily_rrg_as_of",
        "flows_connected",
        "summary",
        "groups",
        "trails",
    }
    assert data["weekly_rrg_as_of"] is None
    assert data["daily_rrg_as_of"] is None
    assert data["evidence_status"] == "descriptive_only"
    assert data["stretch_min_obs"] == 252
    assert [(g["key"], len(g["rows"])) for g in data["groups"]] == [
        ("xl", 11),
        ("themes", 18),
        ("styles", 7),
    ]
    assert data["trails"] == []
    assert data["flows_connected"] is False
    assert all("sparkline" not in c for c in data["summary"])
    assert any("SPY" in w for w in body["warnings"])
    assert any("资金流未连接" in w for w in body["warnings"])
    assert any(w.startswith("没有日线：") and "XLK" in w for w in body["warnings"])


def test_market_snapshot_is_objective_without_the_cash_floor(capsys, db):
    seed_market(db)
    conn = connect(db)
    screen_env = market_screen(conn).today.environment.model_dump()
    conn.close()
    assert "cash_floor" not in screen_env and "tiers_version" not in screen_env

    code, out, err = run(capsys, "snapshot", "market", "--db", str(db))
    assert (code, err) == (0, "")
    body = json.loads(out)
    assert set(body) == ENVELOPE
    assert body["as_of"] == dates(260)[-1]
    env = body["data"]["environment"]
    assert "cash_floor" not in env and "sentence" not in env and "tiers_version" not in env
    assert env == {
        "conclusion": "情绪性波动",
        "conclusion_enum": {"code": "vol_shock", "label": "情绪性波动"},
        "level": "alert",
        "level_enum": {"code": "alert", "label": "警戒"},
        "stance": "保持保守",
        "stance_enum": {"code": "defensive", "label": "保持保守"},
        "sentiment": "偏紧",
        "sentiment_enum": {"code": "tight", "label": "偏紧"},
        "appetite": "稳定",
        "appetite_enum": {"code": "steady", "label": "稳定"},
        "concentration": "数据不足",
        "concentration_enum": {"code": "unknown", "label": "数据不足"},
    }
    summary = body["data"]["summary"]
    assert summary["conclusion"]["key"] == "vol_shock"
    assert summary["conclusion"]["duration_days"] == 1
    assert summary["previous_conclusion"] == "顺势"
    assert {c["key"]: c["state"] for c in summary["channels"]} == {
        "trend": "normal",
        "volatility": "high",
        "credit": "normal",
    }
    assert {"sample_21", "median_return_21", "sample_63", "median_drawdown_63"} <= set(summary)
    assert {"episode_stats_21", "episode_stats_63"} <= set(summary)
    groups = {g["key"]: g for g in body["data"]["groups"]}
    assert list(groups) == [
        "equity",
        "sentiment",
        "concentration",
        "liquidity",
        "risk",
        "rates",
        "commodities",
    ]
    spx = groups["equity"]["cards"][0]
    assert (spx["key"], spx["value"], spx["as_of"]) == ("SPX", 359.0, dates(260)[-1])
    assert [s["symbol"] for s in body["data"]["sectors"]][:1] == ["XLK"]
    pos_rows = body["data"]["positioning"]["rows"]
    assert len(pos_rows) == 5
    assert [r["symbol"] for r in pos_rows] == ["ES", "NQ", "GC", "ZN", "DX"]
    assert CASH_TEXT not in out and "cash_floor" not in out
    assert not any("SPX 日线" in w for w in body["warnings"])
    assert any(w.startswith("缺少读数") and "纳斯达克100" in w for w in body["warnings"])

    code, md, err = run(capsys, "snapshot", "market", "--db", str(db), "--format", "md")
    assert (code, err) == (0, "")
    assert md.startswith(f"# 市场快照 · {dates(260)[-1]}")
    assert "情绪性波动" in md and "第 1 日" in md and "独立轮次" in md and "## 告警" in md
    assert "保持保守" not in md and "可以主动做" not in md
    assert CASH_TEXT not in md and "现金" not in md


def test_market_flags_a_stale_reading(capsys, db):
    seed(db, "SPX", [100.0 + i for i in range(30)])
    seed_series(db, "HY_OAS", [3.0] * 10, end=20)
    body = payload(capsys, "snapshot", "market", "--db", str(db))
    stale = next(w for w in body["warnings"] if w.startswith("读数滞后"))
    assert f"高收益债利差（截至 {dates(20)[-1]}）" in stale
    assert "标普500" not in stale


def test_sectors_snapshot_rows_trails_and_markdown(capsys, db):
    seed(db, "SPY", [100.0] * 30, volume=1000.0)
    seed(db, "XLK", [100.0] * 25 + [110.0] * 5, volume=1000.0)
    basket = "OPTX"
    for name in BASKET_MEMBERS[basket][:2]:
        seed(db, name, [50.0] * 30, volume=1000.0)
    conn = connect(db)
    store.upsert_flow(conn, "XLK", longbridge.Flow(dates(30)[-1], 300.0, 100.0, 0, 0, 0, 0), "t")
    conn.commit()
    conn.close()

    body = payload(capsys, "snapshot", "sectors", "--db", str(db))
    assert set(body) == ENVELOPE
    assert body["as_of"] == dates(30)[-1]
    data = body["data"]
    assert data["flows_connected"] is True
    xlk = data["groups"][0]["rows"][0]
    assert xlk["symbol"] == "XLK"
    assert xlk["rel_1w"] == pytest.approx(10.0)
    assert (xlk["large_net"], xlk["as_of"]) == (200.0, dates(30)[-1])
    assert data["groups"][0]["computed"] == 1
    assert [t["period"] for t in data["trails"] if t["symbol"] == "XLK"] == ["day"]
    assert not any("资金流未连接" in w for w in body["warnings"])
    assert any(w.startswith("区间收益历史不足：") and "XLK" in w for w in body["warnings"])

    conn = connect(db)
    assert store.get_bars(conn, basket) == []  # read-only: the basket closes are not stored
    conn.close()

    code, md, err = run(capsys, "snapshot", "sectors", "--db", str(db), "--format", "md")
    assert (code, err) == (0, "")
    assert md.startswith(f"# 板块快照 · {dates(30)[-1]}")
    assert "| 科技 | XLK | 0.00% | 10.00% |" in md
    assert "## 标准 11 板块（已计算 1 / 共 11）" in md and "- 长桥资金流：已连接" in md
    assert "伸展与波动分位卡" in md and "descriptive_only" in md
    assert "## 告警" in md and "- 区间收益历史不足：" in md


def test_database_from_environment_variable(capsys, tmp_path, monkeypatch):
    path = tmp_path / "env.sqlite"
    seed(path, "SPX", [100.0 + i for i in range(30)])
    monkeypatch.setenv("TRADINGBOARD_DB", str(path))
    body = payload(capsys, "snapshot", "market")
    assert body["as_of"] == dates(30)[-1]


def test_missing_database_fails_without_creating_one(capsys, tmp_path):
    path = tmp_path / "nope" / "missing.sqlite"
    code, out, err = run(capsys, "snapshot", "market", "--db", str(path))
    assert code == 20 and out == ""
    err_obj = json.loads(err)
    assert err_obj["schema_version"] == "tb.error/1"
    assert err_obj["error"]["code"] == "db_not_found"
    assert "数据库不存在" in err_obj["error"]["message"]
    assert not path.exists() and not path.parent.exists()

    code_md, out_md, err_md = run(capsys, "snapshot", "market", "--format", "md", "--db", str(path))
    assert code_md == 20 and out_md == ""
    assert err_md.startswith("tb: error:") and "数据库不存在" in err_md


def test_unreadable_database_fails_cleanly(capsys, tmp_path):
    path = tmp_path / "broken.sqlite"
    path.write_text("not a database")
    code, out, err = run(capsys, "snapshot", "sectors", "--db", str(path))
    assert code == 20 and out == ""
    err_obj = json.loads(err)
    assert err_obj["schema_version"] == "tb.error/1"
    assert err_obj["error"]["code"] == "db_unreadable"
    assert "无法读取数据库" in err_obj["error"]["message"]


@pytest.mark.parametrize(
    "args",
    [[], ["snapshot"], ["snapshot", "weather"], ["snapshot", "market", "--format", "xml"]],
)
def test_bad_arguments_exit_with_usage(capsys, db, args):
    code, out, err = run(capsys, *args)
    assert code == 2 and out == ""
    assert "usage:" in err


def test_help_exits_zero(capsys):
    code, out, _ = run(capsys, "snapshot", "market", "--help")
    assert code == 0 and "--format" in out and "--db" in out


def _cli(command: list[str], db: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "TRADINGBOARD_DB": str(db.with_name("unused.sqlite"))}
    return subprocess.run(
        command, cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120, check=False
    )


@pytest.mark.parametrize(
    "entry",
    [[sys.executable, "-m", "app.cli"], [str(Path(sys.executable).with_name("tb"))]],
    ids=["python-m", "tb"],
)
def test_entrypoints_run_as_processes(db, entry):
    assert Path(entry[0]).is_file(), "run `uv sync` so the tb script is installed"
    helped = _cli([*entry, "snapshot", "market", "--help"], db)
    assert helped.returncode == 0 and "--format" in helped.stdout
    done = _cli([*entry, "snapshot", "sectors", "--db", str(db)], db)
    assert done.returncode == 0, done.stderr
    body = json.loads(done.stdout)
    assert (body["command"], body["as_of"]) == ("snapshot sectors", None)
    generated = datetime.fromisoformat(body["generated_at"])
    assert generated.utcoffset() == timedelta(0)
    assert abs(datetime.now(UTC) - generated) < timedelta(minutes=5)
    failed = _cli([*entry, "snapshot", "market", "--db", str(db.with_name("missing.sqlite"))], db)
    assert failed.returncode == 20 and failed.stdout == ""
    assert json.loads(failed.stderr)["schema_version"] == "tb.error/1"
