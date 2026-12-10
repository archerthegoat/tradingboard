"""Architectural boundary & re-export identity tests for `app.domain.verify_core` (v3.3-p1a)."""

from __future__ import annotations

import ast
from pathlib import Path

from app.domain import events_validation as ev_val
from app.domain import verify_core

ALLOWED_STDLIB_IMPORTS = frozenset(
    {
        "__future__",
        "collections.abc",
        "dataclasses",
        "datetime",
        "hashlib",
        "json",
        "math",
        "random",
        "typing",
    }
)


def test_verify_core_imports_only_allowlisted_stdlib() -> None:
    """`verify_core` must remain an acyclic pure-Python root with zero I/O or `app.*` imports."""
    path = Path(verify_core.__file__).resolve()
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                msg = f"Relative import forbidden in verify_core: level={node.level}"
                raise AssertionError(msg)
            else:
                pass
            if node.module is not None:
                found.add(node.module)
            else:
                pass
        else:
            pass

    unexpected = found - ALLOWED_STDLIB_IMPORTS
    assert not unexpected, f"Unexpected imports in verify_core.py: {sorted(unexpected)}"


def test_events_validation_reexports_all_verify_core_symbols_identically() -> None:
    """Every symbol defined in `verify_core` is in `__all__` and re-exported identically."""
    path = Path(verify_core.__file__).resolve()
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    defined: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id != "__all__":
                    defined.add(target.id)
                else:
                    pass
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id != "__all__":
                defined.add(node.target.id)
            else:
                pass
        else:
            pass

    exported = set(verify_core.__all__)
    assert exported == defined, (
        f"verify_core.__all__ drift: missing={sorted(defined - exported)}, "
        f"extra={sorted(exported - defined)}"
    )
    for name in verify_core.__all__:
        assert hasattr(ev_val, name), f"events_validation missing re-export: {name}"
        assert getattr(ev_val, name) is getattr(verify_core, name), (
            f"events_validation.{name} is not identical to verify_core.{name}"
        )


def test_verify_core_usable_directly_without_events_validation() -> None:
    """Verify downstream strategy modules can consume `verify_core` directly."""
    spec_hash = verify_core.canonical_spec_hash({"strategy": "ETF_BROAD", "window": 200})
    assert len(spec_hash) == 64
    fp = verify_core.compute_data_fingerprint(
        ["2022-11-29", "2022-11-30", "2022-12-01"],
        [100.0, 101.0, 999.0],
    )
    seed_int, seed_hex = verify_core.derive_perm_seed(spec_hash, fp)
    assert isinstance(seed_int, int)
    assert len(seed_hex) == 16
    fdr = verify_core.evaluate_simes_bh_fdr(
        [verify_core.FdrTrialInput(spec_hash, "strat_fam", 0.01, True)]
    )
    assert fdr.specs[spec_hash].passed is True
