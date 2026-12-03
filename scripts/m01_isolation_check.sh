#!/usr/bin/env bash
# Fault-isolation check on the deployed stack (CDIP resources only, compose project "cdip"):
# stop cdip-core -> M01 must stay healthy and show M00 as ERROR (E2E phase "outage")
# start cdip-core -> M01 must recover and see M00 again.
set -euo pipefail
cd "$(dirname "$0")/.."
health() { docker inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null || echo absent; }
# Always restore cdip-core, even if a check fails.
trap 'docker compose -p cdip start cdip-core >/dev/null 2>&1 || true' EXIT
rc_e2e=0
echo "== stopping cdip-core (CDIP-owned)"
docker compose -p cdip stop cdip-core
sleep 3
echo "cdip-m01 health during outage: $(health cdip-m01)"
curl -fsS http://127.0.0.1:17001/health/live && echo
scripts/m01_e2e.sh outage || rc_e2e=$?
echo "== starting cdip-core"
docker compose -p cdip start cdip-core
for _ in $(seq 1 30); do [[ "$(health cdip-core)" == healthy ]] && break; sleep 2; done
echo "cdip-core: $(health cdip-core) | cdip-m01: $(health cdip-m01)"
for _ in $(seq 1 15); do
  reachable=$(curl -fsS http://127.0.0.1:17001/api/v1/overview | python3 -c 'import json,sys; print(json.load(sys.stdin)["core"]["reachable"])')
  [[ "$reachable" == True ]] && break; sleep 2
done
echo "M01 sees M00 again: $reachable"
[[ "$reachable" == True && $rc_e2e -eq 0 ]]
