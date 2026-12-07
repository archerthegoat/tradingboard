"""Style gates. A bare if fails; else: pass is enough. The cap only moves down."""

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
BARE_IF_LIMIT = 0


def test_bare_if_count_does_not_grow():
    count = 0
    for path in APP.rglob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.If) and not node.orelse:
                count += 1
            else:
                pass
    assert count <= BARE_IF_LIMIT
