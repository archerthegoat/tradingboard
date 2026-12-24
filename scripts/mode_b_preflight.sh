#!/usr/bin/env bash
# Versioned diff-aware Mode B preflight gate (`scripts/mode_b_preflight.sh`).
# Replaces the unversioned host-only `tb-mode-b-preflight` script.
# Full authoritative test matrix is also enforced by GitHub Actions CI.
set -euo pipefail

BASE_REF="${TB_BASE_REF:-origin/main}"
VITEST_TIMEOUT_MS="${TB_VITEST_TIMEOUT_MS:-30000}"
CHANGED="$(git diff --name-only "${BASE_REF}...HEAD")"
if [[ -z "${CHANGED}" ]]; then
  echo "mode_b_preflight.sh: ERROR: empty diff vs ${BASE_REF}" >&2
  exit 1
fi

echo "=== mode_b_preflight: changed files ==="
printf "%s\n" "${CHANGED}"

# 1. Fast repository hygiene & style gates
make --no-print-directory check-workflows
(cd backend && uv run --no-sync ruff check . && uv run --no-sync ruff format --check .)
(cd backend && uv run --no-sync pytest tests/test_style.py -q)

HAS_FRONTEND=0
HAS_BACKEND_APP=0
HAS_PY_SCOPE=0
PY_TEST_FILES=()

while IFS= read -r rel; do
  [[ -z "${rel}" ]] && continue
  case "${rel}" in
    frontend/*)
      HAS_FRONTEND=1
      ;;
    backend/tests/test_*.py)
      HAS_PY_SCOPE=1
      PY_TEST_FILES+=("${rel#backend/}")
      ;;
    backend/app/*|backend/scripts/*)
      HAS_BACKEND_APP=1
      HAS_PY_SCOPE=1
      stem="$(basename "${rel}" .py)"
      if [[ -f "backend/tests/test_${stem}.py" ]]; then
        PY_TEST_FILES+=("tests/test_${stem}.py")
      fi
      ;;
    ops/*|scripts/*)
      HAS_PY_SCOPE=1
      ;;
  esac
done <<< "${CHANGED}"

# 2. Full frontend gate (single-worker Vitest with bounded timeout for 2-vCPU stability)
if [[ "${HAS_FRONTEND}" -eq 1 ]]; then
  echo "=== mode_b_preflight: frontend typecheck / vitest (--maxWorkers=1 --testTimeout=${VITEST_TIMEOUT_MS}) / build ==="
  (cd frontend && npm run --silent typecheck && npx vitest run --maxWorkers=1 --testTimeout="${VITEST_TIMEOUT_MS}" && npm run --silent build)
fi

# 3. Targeted Python/API gates
if [[ "${HAS_PY_SCOPE}" -eq 1 ]]; then
  if [[ "${#PY_TEST_FILES[@]}" -gt 0 ]]; then
    mapfile -t DEDUP_TESTS < <(printf "%s\n" "${PY_TEST_FILES[@]}" | sort -u)
    echo "=== mode_b_preflight: targeted pytest (${DEDUP_TESTS[*]}) ==="
    (cd backend && uv run --no-sync pytest "${DEDUP_TESTS[@]}" -q)
  fi
  if [[ "${HAS_BACKEND_APP}" -eq 1 ]]; then
    echo "=== mode_b_preflight: make check-api ==="
    make --no-print-directory check-api
  fi
fi

echo "=== mode_b_preflight: PASS ==="
