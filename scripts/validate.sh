#!/usr/bin/env bash
# CDIP quality gate. Read-only with respect to Docker: it never starts/stops/removes anything.
#   scripts/validate.sh [protected-baseline-dir]
set -uo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
export PYTHONPATH=modules/m00_core/backend
[[ -x "$PY" ]] || { echo "missing .venv; see README"; exit 2; }
[[ -n "${1:-}" ]] && export CDIP_PROTECTED_BASELINE="$1"

declare -A results
run() { local name="$1"; shift; echo "== $name"; if "$@"; then results[$name]=PASS; else results[$name]=FAIL; fi; }

run architecture "$PY" -m cdip_core.archcheck .
run contracts-lock "$PY" scripts/contracts_lock.py check
run m00-baseline "$PY" scripts/m00_baseline.py check
run pytest "$PY" -m pytest
run compose-config docker compose -p cdip -f docker-compose.yml config --quiet
if [[ -n "${CDIP_PROTECTED_BASELINE:-}" ]]; then
  run protected-resources bash scripts/protected_resources_check.sh compare "$CDIP_PROTECTED_BASELINE"
fi

echo "== summary"
rc=0
for k in "${!results[@]}"; do echo "  $k: ${results[$k]}"; [[ "${results[$k]}" == PASS ]] || rc=1; done
exit $rc
