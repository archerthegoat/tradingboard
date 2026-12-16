"""AST purity, frozen v3.3 boundary, and no-global-RNG gates for v4 numerical domain modules.

Enforces the two-tier `backend/app/domain/` architecture established in PRD v4.0:
1. Frozen v3.3 ledger-coupled pure-Python modules remain 100% stdlib-only (zero numpy/scipy/pandas)
   so historical `event_trials` / `strategy_trials` SHA-256 hash chains stay byte-identical.
2. v4 numerical domain modules (`quant_math.py`, `regime_stability.py`, `monte_carlo.py`) may
   import PyPI `numpy`, `scipy`, and justified `pandas`, while strictly banning:
   - filesystem / network / DB / process / outer-layer imports and I/O builtins (`open`, `print`)
   - `adjclose` / `adj_close` identifiers or non-docstring string literals
   - global RNG calls or imports (`np.random.seed`, `np.random.rand`, `np.random.randn`,
     `np.random.normal`, `random.seed`, etc.); callers must use explicitly seeded local
     generators (`np.random.Generator(np.random.PCG64(seed))`, `np.random.default_rng(seed)`,
     or `random.Random(seed)`).
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import numpy as np
import pytest
import scipy
from packaging.version import Version

REPO_ROOT = Path(__file__).resolve().parents[2]
DOMAIN_DIR = REPO_ROOT / "backend" / "app" / "domain"

FROZEN_V33_PURE_STDLIB_MODULES: tuple[str, ...] = (
    "verify_core.py",
    "total_return.py",
    "events_validation.py",
    "strategy_spec.py",
    "strategy_primitives.py",
    "strategy_engine.py",
    "strategy_validation.py",
)

V4_NUMERICAL_DOMAIN_MODULES: tuple[str, ...] = (
    "quant_math.py",
    "regime_stability.py",
    "monte_carlo.py",
    "strategy_fast.py",
)

ALLOWED_V4_THIRD_PARTY_IMPORTS: frozenset[str] = frozenset({"numpy", "scipy", "pandas"})

FORBIDDEN_V4_IMPORTS: frozenset[str] = frozenset(
    {
        # Filesystem / OS / process / network / DB / serialization I/O
        "aiohttp",
        "csv",
        "ftplib",
        "glob",
        "http",
        "httpx",
        "httpx2",
        "importlib",
        "io",
        "os",
        "pathlib",
        "pickle",
        "requests",
        "shelve",
        "shutil",
        "smtplib",
        "socket",
        "sqlite3",
        "ssl",
        "subprocess",
        "tempfile",
        "urllib",
        # Outer web / schema layers
        "fastapi",
        "pydantic",
        "starlette",
        "uvicorn",
        # Non-PyPI educational wrapper explicitly excluded by PRD v4.0
        "qtmath",
    }
)

FORBIDDEN_V4_BUILTINS: frozenset[str] = frozenset(
    {"__import__", "eval", "exec", "input", "open", "print"}
)

FORBIDDEN_NUMPY_GLOBAL_RNG_FUNCS: frozenset[str] = frozenset(
    {
        "RandomState",
        "beta",
        "binomial",
        "bytes",
        "chisquare",
        "choice",
        "dirichlet",
        "exponential",
        "gamma",
        "geometric",
        "get_state",
        "laplace",
        "logistic",
        "lognormal",
        "multinomial",
        "multivariate_normal",
        "normal",
        "pareto",
        "permutation",
        "poisson",
        "rand",
        "randint",
        "randn",
        "random",
        "random_integers",
        "random_sample",
        "ranf",
        "sample",
        "seed",
        "set_state",
        "shuffle",
        "standard_normal",
        "standard_t",
        "uniform",
        "weibull",
    }
)

FORBIDDEN_STDLIB_GLOBAL_RNG_FUNCS: frozenset[str] = frozenset(
    {
        "betavariate",
        "binomialvariate",
        "choice",
        "choices",
        "expovariate",
        "gammavariate",
        "gauss",
        "getrandbits",
        "getstate",
        "lognormvariate",
        "normalvariate",
        "paretovariate",
        "randbytes",
        "randint",
        "random",
        "randrange",
        "sample",
        "seed",
        "setstate",
        "shuffle",
        "triangular",
        "uniform",
        "vonmisesvariate",
        "weibullvariate",
    }
)


def _collect_docstring_node_ids(tree: ast.AST) -> set[int]:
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
    return doc_ids


def check_v4_numerical_domain_ast(source: str, filename: str = "<memory>") -> list[str]:
    """Return a list of AST boundary/purity/global-RNG violations for a v4 numerical domain file."""
    tree = ast.parse(source, filename=filename)
    violations: list[str] = []

    numpy_aliases: set[str] = set()
    np_random_aliases: set[str] = set()
    stdlib_random_aliases: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mod = alias.name
                root = mod.split(".")[0]
                bound = alias.asname or root
                if root in FORBIDDEN_V4_IMPORTS:
                    violations.append(f"{filename}:{node.lineno} forbidden import `{mod}`")
                elif root == "app":
                    if mod != "app.domain" and not mod.startswith("app.domain."):
                        violations.append(
                            f"{filename}:{node.lineno} outer app import forbidden: `{mod}`"
                        )
                    else:
                        pass
                elif (
                    root not in ALLOWED_V4_THIRD_PARTY_IMPORTS
                    and root not in sys.stdlib_module_names
                    and root != "__future__"
                ):
                    violations.append(
                        f"{filename}:{node.lineno} unapproved third-party import `{mod}`"
                    )
                else:
                    pass

                if mod == "numpy":
                    numpy_aliases.add(bound)
                elif mod == "numpy.random":
                    if alias.asname:
                        np_random_aliases.add(alias.asname)
                    else:
                        numpy_aliases.add("numpy")
                elif mod == "random":
                    stdlib_random_aliases.add(bound)
                else:
                    pass

        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                violations.append(
                    f"{filename}:{node.lineno} relative import forbidden (level={node.level})"
                )
            else:
                pass
            mod = node.module or ""
            root = mod.split(".")[0]
            if root in FORBIDDEN_V4_IMPORTS:
                violations.append(f"{filename}:{node.lineno} forbidden import from `{mod}`")
            elif root == "app":
                if mod != "app.domain" and not mod.startswith("app.domain."):
                    violations.append(
                        f"{filename}:{node.lineno} outer app import forbidden: `{mod}`"
                    )
                else:
                    pass
            elif (
                root
                and root not in ALLOWED_V4_THIRD_PARTY_IMPORTS
                and root not in sys.stdlib_module_names
                and root != "__future__"
            ):
                violations.append(
                    f"{filename}:{node.lineno} unapproved third-party import from `{mod}`"
                )
            else:
                pass

            if mod == "numpy":
                for alias in node.names:
                    if alias.name == "random":
                        np_random_aliases.add(alias.asname or "random")
                    else:
                        pass
            elif mod == "numpy.random":
                for alias in node.names:
                    if alias.name == "*" or alias.name in FORBIDDEN_NUMPY_GLOBAL_RNG_FUNCS:
                        violations.append(
                            f"{filename}:{node.lineno} forbidden numpy global RNG import "
                            f"`from numpy.random import {alias.name}`"
                        )
                    else:
                        pass
            elif mod == "random":
                for alias in node.names:
                    if alias.name == "*" or alias.name in FORBIDDEN_STDLIB_GLOBAL_RNG_FUNCS:
                        violations.append(
                            f"{filename}:{node.lineno} forbidden stdlib global RNG import "
                            f"`from random import {alias.name}`"
                        )
                    else:
                        pass
            else:
                pass
        else:
            pass

    doc_ids = _collect_docstring_node_ids(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and not node.orelse:
            violations.append(f"{filename}:{node.lineno} bare if forbidden (BARE_IF_LIMIT=0)")
        else:
            pass

        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in FORBIDDEN_V4_BUILTINS:
                violations.append(
                    f"{filename}:{node.lineno} forbidden builtin call `{node.func.id}()`"
                )
            else:
                pass
        else:
            pass

        if isinstance(node, ast.Attribute):
            attr = node.attr
            # Detect `<np_alias>.random.<forbidden>`
            if (
                isinstance(node.value, ast.Attribute)
                and node.value.attr == "random"
                and isinstance(node.value.value, ast.Name)
                and node.value.value.id in numpy_aliases
                and attr in FORBIDDEN_NUMPY_GLOBAL_RNG_FUNCS
            ):
                violations.append(
                    f"{filename}:{node.lineno} forbidden numpy global RNG "
                    f"`{node.value.value.id}.random.{attr}`"
                )
            # Detect `<np_random_alias>.<forbidden>`
            elif (
                isinstance(node.value, ast.Name)
                and node.value.id in np_random_aliases
                and attr in FORBIDDEN_NUMPY_GLOBAL_RNG_FUNCS
            ):
                violations.append(
                    f"{filename}:{node.lineno} forbidden numpy global RNG `{node.value.id}.{attr}`"
                )
            # Detect `<stdlib_random_alias>.<forbidden>` (allows `random.Random(seed)`)
            elif (
                isinstance(node.value, ast.Name)
                and node.value.id in stdlib_random_aliases
                and attr in FORBIDDEN_STDLIB_GLOBAL_RNG_FUNCS
            ):
                violations.append(
                    f"{filename}:{node.lineno} forbidden stdlib global RNG `{node.value.id}.{attr}`"
                )
            else:
                pass

            if "adjclose" in attr.lower().replace("_", ""):
                violations.append(f"{filename}:{node.lineno} forbidden adjclose attribute `{attr}`")
            else:
                pass
        elif isinstance(node, ast.Name):
            if "adjclose" in node.id.lower().replace("_", ""):
                violations.append(f"{filename}:{node.lineno} forbidden adjclose name `{node.id}`")
            else:
                pass
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in doc_ids
        ):
            if "adjclose" in node.value.lower().replace("_", ""):
                violations.append(
                    f"{filename}:{node.lineno} forbidden adjclose literal `{node.value}`"
                )
            else:
                pass
        else:
            pass

    return violations


def test_ci_workflow_and_systemd_pin_single_threaded_blas() -> None:
    """Confirm CI workflow and systemd server template pin single-threaded BLAS env vars."""
    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    systemd_text = (REPO_ROOT / "ops" / "systemd" / "tradingboard-server.service.tmpl").read_text(
        encoding="utf-8"
    )
    for var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        assert f'{var}: "1"' in ci_text or f"{var}: 1" in ci_text, (
            f"Missing single-threaded BLAS pin `{var}` in .github/workflows/ci.yml"
        )
        assert f"Environment={var}=1" in systemd_text, (
            f"Missing single-threaded BLAS pin `{var}` in tradingboard-server.service.tmpl"
        )


def test_numpy_and_scipy_runtime_versions_meet_v4_spec() -> None:
    """Confirm PyPI numpy (>=2.2,<3) and scipy (>=1.15,<2) are installed and importable."""
    np_ver = Version(np.__version__)
    sp_ver = Version(scipy.__version__)
    assert Version("2.2") <= np_ver < Version("3.0"), f"Unexpected numpy version: {np_ver}"
    assert Version("1.15") <= sp_ver < Version("2.0"), f"Unexpected scipy version: {sp_ver}"


def test_frozen_v33_domain_modules_remain_pure_stdlib() -> None:
    """v3.3 ledger-coupled pure-Python domain modules must keep zero numpy/scipy/pandas imports."""
    forbidden = {
        "fastapi",
        "httpx",
        "numpy",
        "os",
        "pandas",
        "pathlib",
        "pydantic",
        "requests",
        "scipy",
        "sqlite3",
    }
    for fname in FROZEN_V33_PURE_STDLIB_MODULES:
        path = DOMAIN_DIR / fname
        assert path.exists(), f"Missing frozen v3.3 domain module: {path}"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=fname)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in forbidden, (
                        f"Frozen v3.3 module `{fname}` imported `{alias.name}`"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root not in forbidden, (
                    f"Frozen v3.3 module `{fname}` imported from `{node.module}`"
                )
            else:
                pass


def test_v4_numerical_domain_modules_on_disk_pass_purity_guard() -> None:
    """Scan any present v4 numerical domain modules on disk."""
    for fname in V4_NUMERICAL_DOMAIN_MODULES:
        path = DOMAIN_DIR / fname
        if path.exists():
            violations = check_v4_numerical_domain_ast(
                path.read_text(encoding="utf-8"), filename=fname
            )
            assert violations == [], f"v4 numerical purity violations in {fname}: {violations}"
        else:
            pass


def test_v4_ast_guard_allows_clean_numpy_scipy_pandas_and_local_rng() -> None:
    """Clean v4 numerical domain code with seeded local generators passes with zero violations."""
    clean_source = '''"""Example v4 numerical domain module (never uses adjclose)."""
from __future__ import annotations

import math
import random
import numpy as np
import pandas as pd
from scipy import linalg, optimize, stats
from app.domain import verify_core


def sample_paths(seed: int, n: int) -> float:
    if n <= 0:
        return 0.0
    else:
        rng = np.random.Generator(np.random.PCG64(seed))
        rng2 = np.random.default_rng(seed)
        local_py = random.Random(seed)
        arr = rng.normal(0.0, 1.0, size=n) + rng2.standard_t(5, size=n)
        s = pd.Series(arr)
        _ = (linalg.norm(arr), optimize.minimize, stats.t.sf, verify_core.FINAL_OOS_START)
        return float(s.mean()) + math.fsum([local_py.gauss(0.0, 1.0)])
'''
    assert check_v4_numerical_domain_ast(clean_source, "quant_math.py") == []


@pytest.mark.parametrize(
    ("bad_source", "expected_fragment"),
    [
        ("import numpy as np\nnp.random.seed(42)\n", "forbidden numpy global RNG"),
        ("import numpy as np\nx = np.random.rand(10)\n", "forbidden numpy global RNG"),
        ("import numpy as np\nx = np.random.randn(5)\n", "forbidden numpy global RNG"),
        ("import numpy as np\nx = np.random.normal(0, 1)\n", "forbidden numpy global RNG"),
        ("import numpy.random as nr\nnr.seed(7)\n", "forbidden numpy global RNG"),
        ("from numpy import random as nr\nx = nr.normal(0, 1)\n", "forbidden numpy global RNG"),
        ("from numpy.random import normal\nx = normal(0, 1)\n", "forbidden numpy global RNG"),
        ("import random\nrandom.seed(1)\n", "forbidden stdlib global RNG"),
        ("import random as rnd\nx = rnd.gauss(0, 1)\n", "forbidden stdlib global RNG"),
        ("from random import seed\nseed(1)\n", "forbidden stdlib global RNG"),
        ("import os\n", "forbidden import `os`"),
        ("import sqlite3\n", "forbidden import `sqlite3`"),
        ("import qtmath\n", "forbidden import `qtmath`"),
        ("from app.data import store\n", "outer app import forbidden"),
        ("x = open('data.csv')\n", "forbidden builtin call `open()`"),
        ("x = bar.adj_close\n", "forbidden adjclose attribute"),
        ("key = 'adjclose'\n", "forbidden adjclose literal"),
        ("if True:\n    x = 1\n", "bare if forbidden"),
    ],
)
def test_v4_ast_guard_catches_violations(bad_source: str, expected_fragment: str) -> None:
    """Negative self-tests proving global RNG, I/O, adjclose, qtmath, and bare-if are caught."""
    violations = check_v4_numerical_domain_ast(bad_source, "monte_carlo.py")
    assert any(expected_fragment in v for v in violations), (
        f"Expected `{expected_fragment}` in {violations}"
    )
