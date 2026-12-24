"""Offline unit tests for sanitized telemetry export and Mode B Demand Miner."""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
REPO_SLUG = "archerthegoat/tradingboard"


def _load_script(mod_name: str, filename: str):
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    else:
        pass
    path = REPO_ROOT / "scripts" / filename
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


telemetry = _load_script("tb_export_telemetry_test", "export_sanitized_telemetry.py")
miner = _load_script("tb_mine_demand_issues_test", "mine_demand_issues.py")
land = _load_script("tb_land_demand_test", "land.py")


class _FakeHTTPResp:
    def __init__(self, body: Any, headers: dict[str, str] | None = None) -> None:
        self._buf = io.BytesIO(json.dumps(body).encode("utf-8"))
        self.headers = dict(headers or {})

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def _seed_telemetry_db(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE instruments (symbol TEXT PRIMARY KEY, name TEXT, kind TEXT);
        CREATE TABLE daily_bars (symbol TEXT, date TEXT, close REAL);
        CREATE TABLE etf_holdings (etf TEXT, asset TEXT, weight REAL);
        CREATE TABLE dividend_coverage (symbol TEXT PRIMARY KEY, synced_from TEXT, synced_to TEXT);
        CREATE TABLE dataset_freshness (
            dataset_key TEXT PRIMARY KEY, dataset_group TEXT, state TEXT, last_error TEXT
        );
        CREATE TABLE watchlist (symbol TEXT PRIMARY KEY, list TEXT, holding INTEGER);
        CREATE TABLE strategy_trials (id INTEGER PRIMARY KEY, oos_sharpe REAL);

        INSERT INTO instruments VALUES ('AAPL', 'Apple', 'stock');
        INSERT INTO instruments VALUES ('MSFT', 'Microsoft', 'stock');
        INSERT INTO instruments VALUES ('SPY', 'SPDR S&P 500', 'etf');
        INSERT INTO instruments VALUES ('QQQ', 'Invesco QQQ', 'etf');
        INSERT INTO daily_bars VALUES ('AAPL', '2026-12-19', 234.56);
        INSERT INTO etf_holdings VALUES ('SPY', 'AAPL', 0.071);
        INSERT INTO dividend_coverage VALUES ('AAPL', '2020-01-01', '2026-12-19');
        INSERT INTO dataset_freshness VALUES (
            'iv_term', 'iv', 'stale', 'secret_token=abc123'
        );
        INSERT INTO watchlist VALUES ('PRIVATE_SECRET', 'portfolio', 1);
        INSERT INTO strategy_trials VALUES (1, 9.99);
        """
    )
    conn.commit()
    conn.close()


def _init_miner_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.email", "test@example.com"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.name", "Test Bot"],
        check=True,
        capture_output=True,
    )
    (repo / "tier-map.yaml").write_text(
        (REPO_ROOT / "tier-map.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (repo / "frontend" / "src" / "components").mkdir(parents=True)
    (repo / "frontend" / "src" / "components" / "ChartBadge.tsx").write_text(
        "export function ChartBadge() {\n"
        "  return <button onClick={() => {}}><img src='a.png' /></button>;\n"
        "}\n" + "\n".join(f"export const c{i} = {i};" for i in range(90)) + "\n",
        encoding="utf-8",
    )
    (repo / "backend" / "app" / "screens").mkdir(parents=True)
    (repo / "backend" / "app" / "screens" / "helper_screen.py").write_text(
        "\n".join(f"def helper_fn_{i}(x):\n    return x + {i}\n" for i in range(45)),
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "chore: init"],
        check=True,
        capture_output=True,
    )
    return repo


def _proposal(demand_id: str, target_files: list[str], **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "demand_id": demand_id,
        "signal_source": "frontend_a11y",
        "title": f"Polish {demand_id}",
        "problem_evidence": ["Missing type and alt attributes on ChartBadge."],
        "target_files": target_files,
        "acceptance_criteria": ["Add button type and img alt with unit test."],
        "estimated_prod_loc": 20,
        "estimated_test_loc": 60,
    }
    base.update(overrides)
    return base


def test_export_sanitized_telemetry_ro_zero_pii_and_refresh_hook(tmp_path):
    db_path = tmp_path / "board.sqlite"
    _seed_telemetry_db(db_path)

    log_path = tmp_path / "latency.log"
    log_path.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "method": "GET",
                        "path": "/api/market/overview?token=supersecret&acct=999",
                        "duration_ms": 640.0,
                    }
                ),
                json.dumps(
                    {
                        "method": "GET",
                        "path": "/api/tickers/123456/details?api_key=xyz",
                        "duration_ms": 120.0,
                    }
                ),
                json.dumps(
                    {
                        "method": "POST",
                        "path": "/ai/private/holdings?secret=abc",
                        "duration_ms": 999.0,
                    }
                ),
                "GET /api/radar/550e8400-e29b-41d4-a716-446655440000?pw=1 200 710.5ms",
                "GET /api/fast 200 85.0ms",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    payload = telemetry.export_telemetry(
        db_path,
        latency_logs=[log_path],
        now_utc=datetime(2026, 12, 20, 1, 0, tzinfo=UTC),
    )
    rendered = json.dumps(payload)
    assert payload["schema_version"] == "tb.telemetry.signals/1"
    assert payload["read_only"] is True
    assert payload["slow_endpoints"] == [
        {
            "method": "GET",
            "route": "/api/radar/{uuid}",
            "p95_ms": 710.5,
            "sample_count": 1,
        },
        {
            "method": "GET",
            "route": "/api/market/overview",
            "p95_ms": 640.0,
            "sample_count": 1,
        },
    ]
    gaps = payload["coverage_gaps"]
    assert gaps["missing_bars_symbols"] == ["MSFT", "QQQ", "SPY"]
    assert gaps["missing_holdings_symbols"] == ["QQQ"]
    assert gaps["missing_dividends_symbols"] == ["MSFT", "QQQ", "SPY"]
    assert gaps["freshness_gaps"] == [
        {"dataset_key": "iv_term", "dataset_group": "iv", "state": "stale"}
    ]
    # Zero secrets, private holdings, prices, weights, or OOS rows.
    for forbidden in (
        "supersecret",
        "api_key",
        "secret_token",
        "PRIVATE_SECRET",
        "234.56",
        "0.071",
        "9.99",
        "/ai/private",
    ):
        assert forbidden not in rendered

    # CLI writes output cleanly; refresh-job.sh contains non-fatal export hook.
    out_file = tmp_path / "out" / "telemetry.json"
    rc = telemetry.main(
        ["--db", str(db_path), "--latency-log", str(log_path), "--out", str(out_file)]
    )
    assert rc == 0
    assert json.loads(out_file.read_text(encoding="utf-8"))["schema_version"] == (
        "tb.telemetry.signals/1"
    )
    refresh_sh = (REPO_ROOT / "ops" / "systemd" / "refresh-job.sh").read_text(encoding="utf-8")
    assert "TB_TELEMETRY_EXPORT_PATH" in refresh_sh
    assert "export_sanitized_telemetry.py" in refresh_sh
    assert "non-fatal" in refresh_sh


def test_demand_miner_allowlist_dedup_daily_cap_and_secret_scrubbing(tmp_path, monkeypatch):
    repo = _init_miner_repo(tmp_path)
    tmap = land.parse_tier_map(REPO_ROOT / "tier-map.yaml")
    assert land.classify_paths(["scripts/mine_demand_issues.py"], tmap) == ("T1", True)
    assert land.classify_paths(["scripts/export_sanitized_telemetry.py"], tmap) == ("T1", True)

    land_mod, guard_mod, scanner_mod = miner._load_guard_deps()
    static_sigs = miner.collect_static_signals(repo, tmap, land_mod, guard_mod, scanner_mod)
    assert static_sigs["frontend_a11y_gaps"][0]["path"] == (
        "frontend/src/components/ChartBadge.tsx"
    )
    assert "frontend/src/components/ChartBadge.tsx" in static_sigs["frontend_vitest_gaps"]
    assert "backend/app/screens/helper_screen.py" in static_sigs["quant_screen_gaps"]

    # Mechanical fail-closed allowlist checks: reject every protected path/LOC/count/privacy case.
    safe_target = ["frontend/src/components/ChartBadge.tsx"]
    bad_proposals = [
        _proposal("bad-t1", ["backend/app/screens/valuation.py"]),
        _proposal("bad-gate", ["scripts/land.py"]),
        _proposal("bad-domain", ["backend/app/domain/math.py"]),
        _proposal("bad-data", ["backend/app/data/store.py"]),
        _proposal("bad-sidecar", ["sidecar/server.py"]),
        _proposal("bad-ops", ["ops/systemd/tb-mode-b.timer"]),
        _proposal("bad-agents", ["AGENTS.md"]),
        _proposal("bad-prd", ["docs/PRD.md"]),
        _proposal("bad-hotlock", ["backend/app/db.py"]),
        _proposal("bad-traversal", ["../secret.py"]),
        _proposal("bad-glob", ["frontend/src/*.tsx"]),
        _proposal("bad-files", [f"frontend/src/f{i}.ts" for i in range(9)]),
        _proposal("bad-prod", safe_target, estimated_prod_loc=201),
        _proposal("bad-test", safe_target, estimated_test_loc=401),
        _proposal(
            "bad-privacy", safe_target, problem_evidence=["leak /" + "Users/alice/secret.env"]
        ),
    ]
    accepted, rejected = miner.filter_proposals(
        bad_proposals, tmap, land_mod, guard_mod, scanner_mod
    )
    assert accepted == []
    assert len(rejected) == len(bad_proposals)

    # Read-only CLI invocation strips all tokens/secrets and enforces <= 3 proposals.
    env_probe = tmp_path / "cli_env.json"
    cli_stub = tmp_path / "miner_cli.py"
    cli_stub.write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "_ = sys.stdin.read()\n"
        f"Path({str(env_probe)!r}).write_text(json.dumps({{\n"
        "  'github': 'GITHUB_TOKEN' in os.environ,\n"
        "  'human': 'TB_HUMAN_TOKEN' in os.environ,\n"
        "  'api_key': 'DEEPSEEK_API_KEY' in os.environ,\n"
        "}), encoding='utf-8')\n"
        "print(json.dumps({\n"
        "  'schema_version': 'tb.demand_proposal/1',\n"
        "  'proposals': [\n"
        f"    {json.dumps(_proposal('dup-closed', ['frontend/src/components/ChartBadge.tsx']))},\n"
        f"    {json.dumps(_proposal('fresh-one', ['backend/app/screens/helper_screen.py']))},\n"
        f"    {json.dumps(_proposal('fresh-two', ['frontend/src/components/Extra.tsx']))},\n"
        "  ]\n"
        "}))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_secret")
    monkeypatch.setenv("TB_HUMAN_TOKEN", "human_secret")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk_secret")

    dup_hash = miner.compute_demand_hash(
        "frontend_a11y", ["frontend/src/components/ChartBadge.tsx"]
    )
    existing_closed = [
        {
            "number": 5,
            "state": "closed",
            "created_at": "2026-12-19T02:45:00Z",
            "labels": [{"name": "agent-demand-proposal"}],
            "body": f"<!-- mode-b-demand-id: {dup_hash} -->\nclosed duplicate",
        }
    ]
    posted: list[dict[str, Any]] = []

    def _fake_opener(req, timeout=20.0):
        if req.get_method() == "GET":
            return _FakeHTTPResp(existing_closed)
        else:
            body = json.loads(req.data.decode("utf-8"))
            posted.append(body)
            return _FakeHTTPResp(
                {
                    "number": 401,
                    "html_url": f"https://github.com/{REPO_SLUG}/issues/401",
                    "labels": [
                        {"name": "agent-demand-proposal"},
                        {"name": "lane:demand"},
                    ],
                }
            )

    # Dry-run never posts.
    dry = miner.run_miner(
        repo,
        cli_cmd=f"{sys.executable} {cli_stub}",
        repo_slug=REPO_SLUG,
        token="tok",
        post=True,
        dry_run=True,
        opener=_fake_opener,
        now_utc=datetime(2026, 12, 20, 2, 45, tzinfo=UTC),
    )
    assert dry["status"] == "DRY_RUN"
    assert dry["opened"] == []
    assert dry["would_open"] == "fresh-one"
    assert posted == []
    assert json.loads(env_probe.read_text(encoding="utf-8")) == {
        "github": False,
        "human": False,
        "api_key": False,
    }

    # Live post opens AT MOST 1 issue labeled ONLY agent-demand-proposal + lane:demand.
    live = miner.run_miner(
        repo,
        cli_cmd=f"{sys.executable} {cli_stub}",
        repo_slug=REPO_SLUG,
        token="tok",
        post=True,
        dry_run=False,
        opener=_fake_opener,
        now_utc=datetime(2026, 12, 20, 2, 45, tzinfo=UTC),
    )
    assert live["status"] == "OPENED"
    assert len(posted) == 1
    assert posted[0]["labels"] == ["agent-demand-proposal", "lane:demand"]
    assert "agent-ok" not in posted[0]["labels"]
    assert "mode-b-demand-id:" in posted[0]["body"]
    assert "mode-b-demand-fingerprint:" in posted[0]["body"]

    # Same-day second run respects daily cap = 1.
    existing_closed.append(
        {
            "number": 401,
            "state": "open",
            "created_at": "2026-12-20T02:45:00Z",
            "labels": [{"name": "agent-demand-proposal"}],
            "body": posted[0]["body"],
        }
    )
    capped = miner.run_miner(
        repo,
        cli_cmd=f"{sys.executable} {cli_stub}",
        repo_slug=REPO_SLUG,
        token="tok",
        post=True,
        dry_run=False,
        opener=_fake_opener,
        now_utc=datetime(2026, 12, 20, 4, 0, tzinfo=UTC),
    )
    assert capped["status"] == "DAILY_CAP_REACHED"
    assert len(posted) == 1

    # Reject >3 proposals & reject forbidden agent-ok label.
    four = tmp_path / "four.json"
    four.write_text(
        json.dumps([_proposal(f"p-{i}", safe_target) for i in range(4)]), encoding="utf-8"
    )
    with pytest.raises(miner.DemandMinerError, match="> cap 3"):
        miner.run_miner(repo, candidates_file=four)
    with pytest.raises(miner.DemandMinerError, match="forbidden label"):
        miner.open_proposal_issue(
            miner._validate_single_proposal(
                _proposal("ok-1", safe_target), tmap, land_mod, guard_mod, scanner_mod
            )[0],
            repo_slug=REPO_SLUG,
            token="tok",
            labels=("agent-demand-proposal", "agent-ok"),
        )

    # Zero bare ifs in this test file too.
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    bare = [node.lineno for node in ast.walk(tree) if isinstance(node, ast.If) and not node.orelse]
    assert bare == []


def test_demand_miner_exclude_prefixes_and_ci_bot_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    # 1. parse_exclude_prefixes merges env + CLI, normalizes trailing slashes, deduplicates,
    #    handles bare str, and fails closed on traversal, .// bypasses, control chars, & globs.
    parsed = miner.parse_exclude_prefixes(
        ["./frontend/src/pages/market/", "frontend/src/pages/quant,frontend/src/pages/market"],
        env_raw="backend/app/screens/market.py,\nfrontend/src/pages/sectors/\n",
    )
    assert parsed == (
        "backend/app/screens/market.py",
        "frontend/src/pages/market",
        "frontend/src/pages/quant",
        "frontend/src/pages/sectors",
    )
    assert miner.parse_exclude_prefixes("frontend/src/pages/market/") == (
        "frontend/src/pages/market",
    )
    for bad in (
        "../secret",
        "a/../b",
        "/etc/passwd",
        ".//",
        ".//frontend/src",
        ".///etc/passwd",
        "././",
        "frontend/src/*.tsx",
        "a\\b",
        "frontend/src/pages/a\nb",
        "frontend/src/pages/a\tb",
        ".",
        "..",
    ):
        with pytest.raises(miner.DemandMinerError, match="invalid exclude prefix"):
            miner.parse_exclude_prefixes([bad])
    with pytest.raises(miner.DemandMinerError, match="invalid exclude prefix"):
        miner.parse_exclude_prefixes(b"frontend/src")  # type: ignore[arg-type]

    # 2. Static signals & filter_proposals exclude exact file/dir prefix without partial match,
    #    and normalize unnormalized exclude_prefixes passed directly to library functions.
    repo = _init_miner_repo(tmp_path)
    (repo / "frontend" / "src" / "components" / "ChartBadgeExtra.tsx").write_text(
        "export function ChartBadgeExtra() {\n"
        "  return <button onClick={() => {}}><img src='b.png' /></button>;\n"
        "}\n" + "\n".join(f"export const e{i} = {i};" for i in range(90)) + "\n",
        encoding="utf-8",
    )
    (repo / "frontend" / "src" / "pages" / "market").mkdir(parents=True)
    (repo / "frontend" / "src" / "pages" / "market" / "Page.tsx").write_text(
        "export function MarketPage() {\n"
        "  return <button onClick={() => {}}><img src='m.png' /></button>;\n"
        "}\n" + "\n".join(f"export const m{i} = {i};" for i in range(90)) + "\n",
        encoding="utf-8",
    )
    (repo / "frontend" / "src" / "pages" / "market_v2").mkdir(parents=True)
    (repo / "frontend" / "src" / "pages" / "market_v2" / "Page.tsx").write_text(
        "export function MarketV2Page() {\n"
        "  return <button onClick={() => {}}><img src='v2.png' /></button>;\n"
        "}\n" + "\n".join(f"export const v{i} = {i};" for i in range(90)) + "\n",
        encoding="utf-8",
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "add",
            "frontend/src/components/ChartBadgeExtra.tsx",
            "frontend/src/pages/market/Page.tsx",
            "frontend/src/pages/market_v2/Page.tsx",
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "add siblings"],
        check=True,
        capture_output=True,
    )

    tmap = land.parse_tier_map(REPO_ROOT / "tier-map.yaml")
    land_mod, guard_mod, scanner_mod = miner._load_guard_deps()
    raw_excl = [
        "./frontend/src/components/ChartBadge.tsx",
        "backend/app/screens/",
        "./frontend/src/pages/market/",
    ]
    excl = miner.parse_exclude_prefixes(raw_excl)
    sigs = miner.collect_static_signals(
        repo, tmap, land_mod, guard_mod, scanner_mod, exclude_prefixes=raw_excl
    )
    a11y_paths = [item["path"] for item in sigs["frontend_a11y_gaps"]]
    assert "frontend/src/components/ChartBadge.tsx" not in a11y_paths
    assert "frontend/src/pages/market/Page.tsx" not in a11y_paths
    assert "frontend/src/components/ChartBadgeExtra.tsx" in a11y_paths
    assert "frontend/src/pages/market_v2/Page.tsx" in a11y_paths
    assert "frontend/src/components/ChartBadge.tsx" not in sigs["frontend_vitest_gaps"]
    assert "frontend/src/pages/market/Page.tsx" not in sigs["frontend_vitest_gaps"]
    assert "frontend/src/components/ChartBadgeExtra.tsx" in sigs["frontend_vitest_gaps"]
    assert "frontend/src/pages/market_v2/Page.tsx" in sigs["frontend_vitest_gaps"]
    assert "backend/app/screens/helper_screen.py" not in sigs["quant_screen_gaps"]

    # Direct _is_forbidden_target_path bypass regressions (.//, traversal, control chars).
    for bypass in (
        ".//",
        ".//frontend/src/components/ChartBadgeExtra.tsx",
        ".//backend/app/domain/math.py",
        ".//scripts/land.py",
        ".//tier-map.yaml",
        ".//data/tradingboard.sqlite",
        ".///etc/passwd",
        "a/../b",
        "frontend/src/foo\nbar.tsx",
    ):
        blocked, _norm, _msg = miner._is_forbidden_target_path(
            bypass, tmap, land_mod, guard_mod, scanner_mod, exclude_prefixes=excl
        )
        assert blocked is True, f"expected {bypass!r} to be blocked"

    accepted, rejected = miner.filter_proposals(
        [
            _proposal("excl-file", ["frontend/src/components/ChartBadge.tsx"]),
            _proposal("excl-dir", ["backend/app/screens/helper_screen.py"]),
            _proposal("excl-market", ["frontend/src/pages/market/Page.tsx"]),
            _proposal("bypass-slashes", [".//frontend/src/components/ChartBadge.tsx"]),
            _proposal("bypass-domain", [".//backend/app/domain/math.py"]),
            _proposal("ok-sibling", ["frontend/src/components/ChartBadgeExtra.tsx"]),
            _proposal("ok-market-v2", ["frontend/src/pages/market_v2/Page.tsx"]),
        ],
        tmap,
        land_mod,
        guard_mod,
        scanner_mod,
        exclude_prefixes=raw_excl,
    )
    assert [p["demand_id"] for p in accepted] == ["ok-sibling", "ok-market-v2"]
    assert len(rejected) == 5
    excl_rejected = rejected[:3]
    assert all("excluded active-dev path" in " ".join(r["reasons"]) for r in excl_rejected)

    # 3. run_miner forwards excluded_active_dev_paths in CLI stdin prompt & report JSON,
    #    and main() merges TB_DEMAND_EXCLUDE_PREFIXES with --exclude-prefix.
    captured_prompt = tmp_path / "prompt.txt"
    cli_stub = tmp_path / "cli_excl.py"
    cli_stub.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        f"Path({str(captured_prompt)!r}).write_text(sys.stdin.read(), encoding='utf-8')\n"
        "print(json.dumps({'schema_version': 'tb.demand_proposal/1', 'proposals': [\n"
        f"  {json.dumps(_proposal('blocked-p', ['frontend/src/components/ChartBadge.tsx']))},\n"
        "  "
        f"{json.dumps(_proposal('allowed-p', ['frontend/src/components/ChartBadgeExtra.tsx']))},\n"
        "]}))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv(
        "TB_DEMAND_EXCLUDE_PREFIXES",
        "backend/app/screens/,frontend/src/pages/market",
    )
    rc = miner.main(
        [
            "--repo",
            str(repo),
            "--cli-cmd",
            f"{sys.executable} {cli_stub}",
            "--exclude-prefix",
            "./frontend/src/components/ChartBadge.tsx",
            "--dry-run",
        ]
    )
    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    prompt_seen = captured_prompt.read_text(encoding="utf-8")
    assert "excluded_active_dev_paths" in prompt_seen
    assert "Never target any path listed under excluded_active_dev_paths" in prompt_seen
    assert report["excluded_prefixes"] == list(excl)
    assert report["accepted_count"] == 1
    assert report["would_open"] == "allowed-p"
    assert len(report["rejected"]) == 1

    # 4. CI bot-path-guard forwards optional Mode 2B repo variable.
    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "bot-path-guard:" in ci_text
    guard_section = ci_text.split("bot-path-guard:", 1)[1]
    assert "TB_TRUSTED_PROPOSAL_BOT_ID: ${{ vars.TB_TRUSTED_PROPOSAL_BOT_ID }}" in guard_section


def test_open_proposal_issue_fails_closed_when_github_strips_labels():
    tmap = land.parse_tier_map(REPO_ROOT / "tier-map.yaml")
    land_mod, guard_mod, scanner_mod = miner._load_guard_deps()
    proposal = miner._validate_single_proposal(
        _proposal("lbl-check", ["frontend/src/components/ChartBadge.tsx"]),
        tmap,
        land_mod,
        guard_mod,
        scanner_mod,
    )[0]
    assert proposal is not None

    def _make_opener(resp_payload: dict[str, Any]):
        def _opener(_req, timeout=20.0):
            return _FakeHTTPResp(resp_payload)

        return _opener

    # Omitted or non-list labels must fail closed.
    for bad_payload, pattern in (
        (
            {"number": 114, "html_url": f"https://github.com/{REPO_SLUG}/issues/114"},
            "missing valid labels list",
        ),
        (
            {
                "number": 114,
                "html_url": f"https://github.com/{REPO_SLUG}/issues/114",
                "labels": None,
            },
            "missing valid labels list",
        ),
        (
            {
                "number": 114,
                "html_url": f"https://github.com/{REPO_SLUG}/issues/114",
                "labels": [],
            },
            "stripped requested label",
        ),
        (
            {
                "number": 114,
                "html_url": f"https://github.com/{REPO_SLUG}/issues/114",
                "labels": [{"name": "agent-demand-proposal"}],
            },
            "stripped requested label",
        ),
        (
            {
                "number": 114,
                "html_url": f"https://github.com/{REPO_SLUG}/issues/114",
                "labels": ["agent-demand-proposal", "lane:demand"],
            },
            "stripped requested label",
        ),
        (
            {
                "number": 114,
                "html_url": f"https://github.com/{REPO_SLUG}/issues/114",
                "labels": [
                    {"name": "agent-demand-proposal"},
                    {"name": "lane:demand"},
                    {"name": "agent-ok"},
                ],
            },
            "forbidden label",
        ),
    ):
        with pytest.raises(miner.DemandMinerError, match=pattern):
            miner.open_proposal_issue(
                proposal,
                repo_slug=REPO_SLUG,
                token="tok",
                opener=_make_opener(bad_payload),
            )

    res = miner.open_proposal_issue(
        proposal,
        repo_slug=REPO_SLUG,
        token="tok",
        opener=_make_opener(
            {
                "number": 114,
                "html_url": f"https://github.com/{REPO_SLUG}/issues/114",
                "labels": [{"name": "agent-demand-proposal"}, {"name": "lane:demand"}],
            }
        ),
    )
    assert res["labels"] == ["agent-demand-proposal", "lane:demand"]


def test_p1_telemetry_warm_json_chmod_0644_and_miner_gc_timezone_tripwire(tmp_path):
    import os
    import stat

    # 1. export_sanitized_telemetry parses `tb warm --format json` & forces 0o644 under umask 0077.
    db_path = tmp_path / "warm.sqlite"
    _seed_telemetry_db(db_path)
    warm_json = tmp_path / "last-warm.json"
    warm_json.write_text(
        json.dumps(
            {
                "command": "warm",
                "data": {
                    "screens": [
                        {"screen": "radar", "path": "/api/screens/radar?tok=1", "ms": 39138.0},
                        {"screen": "fast", "path": "/api/status", "ms": 41.3},
                        {"screen": "priv", "path": "/api/private/holdings", "ms": 9999.0},
                    ]
                },
            }
        ),
        encoding="utf-8",
    )
    out_file = tmp_path / "signals.json"
    old_umask = os.umask(0o077)
    try:
        rc = telemetry.main(
            ["--db", str(db_path), "--latency-log", str(warm_json), "--out", str(out_file)]
        )
    finally:
        os.umask(old_umask)
    assert rc == 0
    assert stat.S_IMODE(out_file.stat().st_mode) == 0o644
    parsed = json.loads(out_file.read_text(encoding="utf-8"))
    assert parsed["slow_endpoints"] == [
        {"method": "GET", "route": "/api/screens/radar", "p95_ms": 39138.0, "sample_count": 1}
    ]

    # 2. Telemetry freshness check flags old generated_at explicitly.
    stale_info = miner.inspect_telemetry_freshness(
        {"generated_at": "2026-12-10T00:00:00+00:00"},
        now_utc=datetime(2026, 12, 24, 0, 0, tzinfo=UTC),
        max_age_hours=84.0,
        file_requested=True,
    )
    assert stale_info["stale"] is True
    assert stale_info["reason"] == "stale"
    fresh_info = miner.inspect_telemetry_freshness(
        {"generated_at": "2026-12-23T18:00:00+00:00"},
        now_utc=datetime(2026, 12, 24, 0, 0, tzinfo=UTC),
        max_age_hours=84.0,
        file_requested=True,
    )
    assert fresh_info["stale"] is False

    # 3. Asia/Shanghai day-boundary cap & open-only counting.
    repo = _init_miner_repo(tmp_path)
    base_sha = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True
    ).strip()
    tmap = land.parse_tier_map(REPO_ROOT / "tier-map.yaml")
    land_mod, guard_mod, scanner_mod = miner._load_guard_deps()
    cand = miner._validate_single_proposal(
        _proposal("shanghai-cap", ["backend/app/screens/helper_screen.py"]),
        tmap,
        land_mod,
        guard_mod,
        scanner_mod,
    )[0]
    assert cand is not None
    # 2026-12-22T18:45Z is 2026-12-23 02:45 CST; closed issue must not consume cap.
    existing = [
        {
            "number": 10,
            "state": "closed",
            "created_at": "2026-12-22T18:45:00Z",
            "labels": [{"name": "agent-demand-proposal"}],
            "body": "<!-- mode-b-demand-id: oldclosedhash1234 -->",
        },
        {
            "number": 11,
            "state": "open",
            "created_at": "2026-12-22T15:59:00Z",  # 2026-12-22 23:59 CST (previous local day)
            "labels": [{"name": "agent-demand-proposal"}],
            "body": "<!-- mode-b-demand-id: prevdayhash12345 -->",
        },
    ]
    uniq, _skipped, opened_today = miner.deduplicate_against_issues(
        [cand], existing, today_utc="2026-12-22", today_local="2026-12-23"
    )
    assert len(uniq) == 1
    assert opened_today == 0

    # Stale-closed issue carrying the exact SAME demand_hash/fingerprint must NOT block re-proposal.
    stale_same_hash = [
        {
            "number": 12,
            "state": "closed",
            "created_at": "2026-12-10T00:00:00Z",
            "labels": [{"name": "agent-demand-proposal"}, {"name": "stale-superseded"}],
            "body": (
                f"<!-- mode-b-demand-id: {cand['demand_hash']} -->\n"
                f"<!-- mode-b-demand-fingerprint: {cand['fingerprint']} -->"
            ),
        }
    ]
    reproposed, reproposed_skipped, reproposed_today = miner.deduplicate_against_issues(
        [cand], stale_same_hash, today_utc="2026-12-23", today_local="2026-12-23"
    )
    assert [p["demand_id"] for p in reproposed] == [cand["demand_id"]]
    assert reproposed_skipped == []
    assert reproposed_today == 0

    # _sanitized_cli_env strips GIT_CONFIG_* injection keys matching mode_b_worker.
    sanitized_env = miner._sanitized_cli_env(
        {
            "PATH": "/usr/bin",
            "GIT_CONFIG_PARAMETERS": "'core.hooksPath=/evil'",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.sshCommand",
            "GIT_CONFIG_VALUE_0": "evil",
        }
    )
    assert sanitized_env["PATH"] == "/usr/bin"
    assert "GIT_CONFIG_PARAMETERS" not in sanitized_env
    assert "GIT_CONFIG_COUNT" not in sanitized_env
    assert "GIT_CONFIG_KEY_0" not in sanitized_env
    assert "GIT_CONFIG_VALUE_0" not in sanitized_env

    # 4. Fail-closed pagination truncation error.
    def _always_next(_req, timeout=20.0):
        next_link = f'<https://api.github.com/repos/{REPO_SLUG}/issues?page=2>; rel="next"'
        return _FakeHTTPResp([{"number": 1}], headers={"Link": next_link})

    with pytest.raises(miner.DemandMinerError, match="pagination truncated"):
        miner.list_all_github_issues(REPO_SLUG, token="tok", opener=_always_next, max_pages=2)

    # 5. Proposal body embeds tb-proposal-meta & gc_stale_proposals closes modified/TTL issues
    #    while NEVER touching issues carrying agent-ok.
    rendered_body = miner.render_proposal_body(cand, base_sha=base_sha, ttl_days=7)
    assert "<!-- tb-proposal-meta:" in rendered_body
    (repo / "frontend" / "src" / "components" / "ChartBadge.tsx").write_text(
        "export const ChartBadge = () => null;\n// modified on main\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "chore: modify ChartBadge"],
        check=True,
        capture_output=True,
    )
    gc_issues = [
        {
            "number": 201,
            "state": "open",
            "created_at": "2026-12-23T18:45:00Z",
            "labels": [{"name": "agent-demand-proposal"}, {"name": "lane:demand"}],
            "body": (
                f'<!-- tb-proposal-meta: {{"base_sha":"{base_sha}",'
                '"target_files":["frontend/src/components/ChartBadge.tsx"],"ttl_days":7} -->'
            ),
        },
        {
            "number": 202,
            "state": "open",
            "created_at": "2026-12-10T00:00:00Z",
            "labels": [{"name": "agent-demand-proposal"}, {"name": "lane:demand"}],
            "body": "<!-- mode-b-demand-id: expiredhash123456 -->\n### Target Files\n- `a.ts`\n",
        },
        {
            "number": 203,
            "state": "open",
            "created_at": "2026-12-10T00:00:00Z",
            "labels": [
                {"name": "agent-demand-proposal"},
                {"name": "lane:demand"},
                {"name": "agent-ok"},
            ],
            "body": (
                f'<!-- tb-proposal-meta: {{"base_sha":"{base_sha}",'
                '"target_files":["frontend/src/components/ChartBadge.tsx"],"ttl_days":7} -->'
            ),
        },
    ]
    gc_calls: list[tuple[str, str, dict[str, Any]]] = []

    def _gc_opener(req, timeout=20.0):
        payload = json.loads(req.data.decode("utf-8")) if req.data else {}
        gc_calls.append((req.get_method(), req.full_url, payload))
        return _FakeHTTPResp({"number": 201, "state": "closed"})

    closed = miner.gc_stale_proposals(
        repo,
        gc_issues,
        repo_slug=REPO_SLUG,
        token="tok",
        now_utc=datetime(2026, 12, 24, 0, 0, tzinfo=UTC),
        dry_run=False,
        opener=_gc_opener,
    )
    assert [(c["issue_number"], c["reason"]) for c in closed] == [
        (201, "target_files_modified_on_main"),
        (202, "ttl_expired"),
    ]
    assert gc_issues[0]["state"] == "closed"
    assert gc_issues[1]["state"] == "closed"
    assert gc_issues[2]["state"] == "open"
    patch_calls = [c for c in gc_calls if c[0] == "PATCH"]
    assert len(patch_calls) == 2
    assert all("stale-superseded" in c[2]["labels"] for c in patch_calls)

    # 6. Working-tree mutation tripwire inside invoke_demand_miner_cli.
    mutating_cli = tmp_path / "mutator.py"
    mutating_cli.write_text(
        "from pathlib import Path\n"
        "Path('sneaky.txt').write_text('x', encoding='utf-8')\n"
        'print(\'{"schema_version":"tb.demand_proposal/1","proposals":[]}\')\n',
        encoding="utf-8",
    )
    with pytest.raises(miner.DemandMinerError, match="mutated repository working tree"):
        miner.invoke_demand_miner_cli(
            f"{sys.executable} {mutating_cli}",
            {"telemetry": {}, "static_signals": {}},
            cwd=repo,
        )
