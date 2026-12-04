#!/usr/bin/env bash
# Fault-isolation check of M02 on the deployed stack (CDIP resources only, compose project "cdip"):
#   1. stop cdip-core -> M02 stays healthy; portal says availability cannot be checked (E2E phase "outage")
#   2. stop cdip-m01  -> M02 unaffected
#   3. stop cdip-m02  -> M01 unaffected and shows M02 as not operational
# Every stopped service is always restarted (trap), even if a check fails.
set -euo pipefail
cd "$(dirname "$0")/.."
health() { docker inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null || echo absent; }
wait_healthy() { for _ in $(seq 1 40); do [[ "$(health "$1")" == healthy ]] && return 0; sleep 2; done; return 1; }
trap 'docker compose -p cdip start cdip-core cdip-m01 cdip-m02 >/dev/null 2>&1 || true' EXIT
rc=0

echo "== 1. stopping cdip-core"
docker compose -p cdip stop cdip-core
sleep 3
echo "cdip-m02 during M00 outage: $(health cdip-m02) · live=$(curl -fsS http://127.0.0.1:17002/health/live)"
scripts/m02_e2e.sh outage || rc=1
docker compose -p cdip start cdip-core && wait_healthy cdip-core || rc=1
for _ in $(seq 1 20); do
  checked=$(curl -fsS http://127.0.0.1:17002/api/v1/portal | python3 -c 'import json,sys; print(json.load(sys.stdin)["availability_checked"])')
  [[ "$checked" == True ]] && break; sleep 2
done
echo "M02 sees M00 again: $checked"; [[ "$checked" == True ]] || rc=1

echo "== 2. stopping cdip-m01"
docker compose -p cdip stop cdip-m01
sleep 3
code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:17002/api/v1/portal)
echo "cdip-m02 with M01 down: $(health cdip-m02) · portal HTTP $code"; [[ "$code" == 200 && "$(health cdip-m02)" == healthy ]] || rc=1
docker compose -p cdip start cdip-m01 && wait_healthy cdip-m01 || rc=1

echo "== 3. stopping cdip-m02"
docker compose -p cdip stop cdip-m02
seen=""
for _ in $(seq 1 30); do
  seen=$(curl -fsS http://127.0.0.1:17001/api/v1/overview | python3 -c 'import json,sys; print(next(m["visual_status"] for m in json.load(sys.stdin)["modules"] if m["id"]=="M02"))')
  [[ "$seen" != HEALTHY ]] && break; sleep 2
done
echo "cdip-m01 with M02 down: $(health cdip-m01) · M01 shows M02 as $seen"
[[ "$(health cdip-m01)" == healthy && "$seen" != HEALTHY ]] || rc=1
docker compose -p cdip start cdip-m02 && wait_healthy cdip-m02 || rc=1
echo "final: cdip-core=$(health cdip-core) cdip-m01=$(health cdip-m01) cdip-m02=$(health cdip-m02)"
exit $rc
