"""Wave D5b structural, purity, facade compatibility, and OpenAPI invariance gates.

Enforces permanent non-regression guarantees for the pure behavior-preserving split of:
1. `backend/app/domain/strategy_validation.py` -> `_sv_*.py` + facade
2. `backend/app/screens/strategies.py` -> `_strategies_*.py` + facade
3. `backend/app/screens/events.py` -> `_events_*.py` + facade
"""

from __future__ import annotations

import ast
import concurrent.futures
import hashlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from app.domain import strategy_validation as sv
from app.main import app as fastapi_app
from app.screens import _events_inputs
from app.screens import events as events_screen
from app.screens import strategies as strategies_screen

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
DOMAIN_DIR = BACKEND_DIR / "app" / "domain"
SCREENS_DIR = BACKEND_DIR / "app" / "screens"

MAX_MODULE_LINES = 1_500

SV_SUBMODULES: tuple[str, ...] = (
    "_sv_types",
    "_sv_stats",
    "_sv_benchmarks",
    "_sv_nulls",
    "_sv_robustness",
    "_sv_risk",
    "_sv_oos",
)
STRATEGIES_SUBMODULES: tuple[str, ...] = (
    "_strategies_models",
    "_strategies_bundle",
    "_strategies_hydration",
    "_strategies_tearsheet",
    "_strategies_v8",
    "_strategies_routes",
)
EVENTS_SUBMODULES: tuple[str, ...] = (
    "_events_models",
    "_events_inputs",
    "_events_eval",
    "_events_views",
    "_events_v8",
    "_events_routes",
)

FORBIDDEN_PURE_STDLIB_IMPORTS: frozenset[str] = frozenset(
    {
        "aiohttp",
        "csv",
        "fastapi",
        "ftplib",
        "glob",
        "http",
        "httpx",
        "httpx2",
        "importlib",
        "io",
        "numpy",
        "os",
        "pandas",
        "pathlib",
        "pickle",
        "pydantic",
        "qtmath",
        "requests",
        "scipy",
        "shelve",
        "shutil",
        "smtplib",
        "socket",
        "sqlite3",
        "ssl",
        "starlette",
        "subprocess",
        "tempfile",
        "urllib",
        "uvicorn",
    }
)


def _top_level_defined_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id != "__all__":
                    names.add(target.id)
                else:
                    pass
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id != "__all__":
                names.add(node.target.id)
            else:
                pass
        else:
            pass
    return names


def test_split_modules_and_facades_stay_within_line_budget() -> None:
    """Every decomposed module and facade must remain <= 1,500 lines."""
    sv_paths = [DOMAIN_DIR / "strategy_validation.py", *sorted(DOMAIN_DIR.glob("_sv_*.py"))]
    strat_paths = [SCREENS_DIR / "strategies.py", *sorted(SCREENS_DIR.glob("_strategies_*.py"))]
    ev_paths = [SCREENS_DIR / "events.py", *sorted(SCREENS_DIR.glob("_events_*.py"))]

    assert {p.stem for p in sv_paths if p.stem.startswith("_sv_")} == set(SV_SUBMODULES)
    assert {p.stem for p in strat_paths if p.stem.startswith("_strategies_")} == set(
        STRATEGIES_SUBMODULES
    )
    assert {p.stem for p in ev_paths if p.stem.startswith("_events_")} == set(EVENTS_SUBMODULES)

    oversized: list[str] = []
    for path in [*sv_paths, *strat_paths, *ev_paths]:
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        if line_count > MAX_MODULE_LINES:
            oversized.append(f"{path.relative_to(REPO_ROOT)}={line_count}")
        else:
            pass
    assert not oversized, f"Modules exceeded {MAX_MODULE_LINES} lines: {oversized}"


def test_sv_submodules_are_pure_stdlib_domain_only_with_zero_bare_if() -> None:
    """All `_sv_*.py` submodules + facade remain strictly pure stdlib + sibling `app.domain.*`."""
    paths = [
        DOMAIN_DIR / "strategy_validation.py",
        *(DOMAIN_DIR / f"{m}.py" for m in SV_SUBMODULES),
    ]
    violations: list[str] = []

    for path in paths:
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(path))
        doc_ids: set[int] = set()
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                doc_ids.add(id(node.body[0].value))
            else:
                pass

        for node in ast.walk(tree):
            if isinstance(node, ast.If) and not node.orelse:
                violations.append(f"{path.name}:{node.lineno} bare if forbidden")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root in FORBIDDEN_PURE_STDLIB_IMPORTS:
                        violations.append(
                            f"{path.name}:{node.lineno} forbidden import {alias.name}"
                        )
                    elif root == "app" and not (
                        alias.name == "app.domain" or alias.name.startswith("app.domain.")
                    ):
                        violations.append(
                            f"{path.name}:{node.lineno} outer app import {alias.name}"
                        )
                    elif (
                        root != "app"
                        and root != "__future__"
                        and root not in sys.stdlib_module_names
                    ):
                        violations.append(f"{path.name}:{node.lineno} third-party {alias.name}")
                    else:
                        pass
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    violations.append(f"{path.name}:{node.lineno} relative import forbidden")
                else:
                    pass
                mod = node.module or ""
                root = mod.split(".")[0]
                if root in FORBIDDEN_PURE_STDLIB_IMPORTS:
                    violations.append(f"{path.name}:{node.lineno} forbidden from-import {mod}")
                elif root == "app" and not (mod == "app.domain" or mod.startswith("app.domain.")):
                    violations.append(f"{path.name}:{node.lineno} outer app from-import {mod}")
                elif (
                    root
                    and root != "app"
                    and root != "__future__"
                    and root not in sys.stdlib_module_names
                ):
                    violations.append(f"{path.name}:{node.lineno} third-party from-import {mod}")
                else:
                    pass
            elif isinstance(node, ast.Name) and "adjclose" in node.id.lower().replace("_", ""):
                violations.append(f"{path.name}:{node.lineno} forbidden adjclose name {node.id}")
            elif isinstance(node, ast.Attribute) and "adjclose" in node.attr.lower().replace(
                "_", ""
            ):
                violations.append(f"{path.name}:{node.lineno} forbidden adjclose attr {node.attr}")
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in doc_ids
                and "adjclose" in node.value.lower().replace("_", "")
            ):
                violations.append(
                    f"{path.name}:{node.lineno} forbidden adjclose literal {node.value!r}"
                )
            else:
                pass

    assert violations == [], f"Pure-stdlib AST violations: {violations}"


def test_facades_reexport_all_submodule_symbols_identically() -> None:
    """Every public and `_`-prefixed symbol defined in submodules is identically re-exported."""
    # 1. strategy_validation facade
    for mod_name in SV_SUBMODULES:
        sub_mod = __import__(f"app.domain.{mod_name}", fromlist=["*"])
        for sym in _top_level_defined_names(DOMAIN_DIR / f"{mod_name}.py"):
            assert hasattr(sv, sym), f"strategy_validation missing `{sym}` from `{mod_name}`"
            assert getattr(sv, sym) is getattr(sub_mod, sym), (
                f"strategy_validation.{sym} identity drift vs {mod_name}.{sym}"
            )
    for sym in sv.__all__:
        assert hasattr(sv, sym), f"strategy_validation.__all__ symbol `{sym}` missing"

    # 2. screens.strategies facade
    for mod_name in STRATEGIES_SUBMODULES:
        sub_mod = __import__(f"app.screens.{mod_name}", fromlist=["*"])
        for sym in _top_level_defined_names(SCREENS_DIR / f"{mod_name}.py"):
            assert hasattr(strategies_screen, sym), (
                f"screens.strategies missing `{sym}` from `{mod_name}`"
            )
            assert getattr(strategies_screen, sym) is getattr(sub_mod, sym), (
                f"screens.strategies.{sym} identity drift vs {mod_name}.{sym}"
            )

    # 3. screens.events facade (including universe re-exports used by callers/tests)
    for mod_name in EVENTS_SUBMODULES:
        sub_mod = __import__(f"app.screens.{mod_name}", fromlist=["*"])
        for sym in _top_level_defined_names(SCREENS_DIR / f"{mod_name}.py"):
            if sym == "_facade_attr":
                continue
            else:
                pass
            assert hasattr(events_screen, sym), f"screens.events missing `{sym}` from `{mod_name}`"
            assert getattr(events_screen, sym) is getattr(sub_mod, sym), (
                f"screens.events.{sym} identity drift vs {mod_name}.{sym}"
            )
    for uni_sym in ("EVENT_TARGET_SYMBOLS", "INDUSTRY_PROXY_MEMBERS", "INDUSTRY_PROXY_LABELS"):
        assert hasattr(events_screen, uni_sym), (
            f"screens.events missing universe export `{uni_sym}`"
        )


def test_zero_circular_imports_in_fresh_subprocesses_every_order() -> None:
    """Fresh Python interpreters import every submodule, facade, and cross-order pair cleanly."""
    import_scripts: list[str] = [
        *(f"import app.domain.{m}" for m in SV_SUBMODULES),
        "import app.domain.strategy_validation",
        *(f"import app.screens.{m}" for m in STRATEGIES_SUBMODULES),
        "import app.screens.strategies",
        *(f"import app.screens.{m}" for m in EVENTS_SUBMODULES),
        "import app.screens.events",
        # Cross-order checks (reversed & sibling interplay)
        "import app.domain._sv_oos; import app.domain.strategy_validation",
        "import app.domain.strategy_validation; import app.domain._sv_types",
        "import app.screens._strategies_routes; import app.screens.strategies",
        "import app.screens._strategies_v8; import app.screens.strategies",
        "import app.screens._events_routes; import app.screens.events",
        "import app.screens._events_v8; import app.screens.events",
        "import app.screens.events; import app.screens.strategies",
        "import app.screens.strategies; import app.screens.events",
    ]

    def _run_one(stmt: str) -> tuple[str, int, str]:
        proc = subprocess.run(
            [sys.executable, "-c", stmt],
            cwd=str(BACKEND_DIR),
            capture_output=True,
            text=True,
            check=False,
        )
        return stmt, proc.returncode, proc.stderr

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_run_one, import_scripts))

    failures = [(stmt, code, err) for stmt, code, err in results if code != 0]
    assert not failures, f"Circular or broken imports detected: {failures}"


def test_events_facade_monkeypatch_propagates_to_inputs_submodule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Monkeypatching `events_screen.INDUSTRY_PROXY_MEMBERS` propagates into `_events_inputs`."""
    conn = sqlite3.connect(":memory:")
    try:
        monkeypatch.setattr(events_screen, "INDUSTRY_PROXY_MEMBERS", {"SMH": ("SYN_A", "SYN_B")})
        assert _events_inputs._sector_fundamental_constituents(conn, "SMH") == ["SYN_A", "SYN_B"]
    finally:
        conn.close()


def test_openapi_json_byte_for_byte_and_sha256_unchanged() -> None:
    """Pure monolith split must produce zero bytes of OpenAPI contract drift."""
    disk_path = REPO_ROOT / "openapi.json"
    disk_text = disk_path.read_text(encoding="utf-8")
    live_text = json.dumps(fastapi_app.openapi(), indent=2, ensure_ascii=False) + "\n"
    disk_sha = hashlib.sha256(disk_text.encode("utf-8")).hexdigest()
    live_sha = hashlib.sha256(live_text.encode("utf-8")).hexdigest()
    assert live_sha == disk_sha, (
        f"openapi.json SHA-256 drifted after refactor: disk={disk_sha} live={live_sha}"
    )
    assert live_text == disk_text
