#!/usr/bin/env bash
# M03 fault isolation on the deployed platform. Only CDIP-owned containers are stopped/started (never removed).
#   1. cdip-core down    -> M03 keeps serving (E2E phase outage), re-registers when M00 returns
#   2. cdip-m03-db down  -> M03 live, ready degraded (database down), 503 on reads; M00/M01/M02 unaffected; recovery
#   3. cdip-m03 down     -> M00, M01, M02 unaffected; M01 shows M03 as ERROR; re-registration on return
# A trap restarts anything this script stopped, whatever happens.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=reports/local/m03-isolation
mkdir -p "$OUT"
exec > >(tee "$OUT/isolation.log") 2>&1  # same shell: the restore trap sees STOPPED
STOPPED=()
restore() { for c in "${STOPPED[@]:-}"; do [ -n "$c" ] && docker start "$c" >/dev/null 2>&1 || true; done; }
trap restore EXIT

health() { docker inspect -f '{{.State.Health.Status}}' "$1"; }
m00_state() { curl -s -m 5 "http://127.0.0.1:17000/api/v1/modules/$1" | python3 -c "import sys,json;print(json.load(sys.stdin).get('state','absent'))" 2>/dev/null || echo absent; }
m03_ready() { docker exec cdip-m03 python -c "import json,urllib.request;print(json.dumps(json.load(urllib.request.urlopen('http://127.0.0.1:8000/health/ready',timeout=5))))"; }
m03_get() { docker exec cdip-m03 python -c "import urllib.request,urllib.error
tok=open('/run/secrets/cdip_service_token_m03').read().strip()  # M03's own service identity (CR-0007)
req=urllib.request.Request('http://127.0.0.1:8000$1',headers={'Authorization':'Bearer '+tok})
try: print(urllib.request.urlopen(req,timeout=10).status)
except urllib.error.HTTPError as e: print(e.code)"; }
m01_visual() { curl -s -m 5 http://127.0.0.1:17001/api/v1/overview | python3 -c "import sys,json;print([m['visual_status'] for m in json.load(sys.stdin)['modules'] if m['id']=='$1'][0])"; }
wait_until() { local what="$1"; shift; for _ in $(seq 1 120); do if "$@" >/dev/null 2>&1; then return 0; fi; sleep 1; done; echo "TIMEOUT: $what"; return 1; }
is_running() { [ "$(curl -s -m 3 'http://127.0.0.1:17000/api/v1/health/aggregate?force=true' >/dev/null; m00_state "$1")" = running ]; }
ready_ok() { m03_ready | python3 -c "import sys,json;sys.exit(0 if json.load(sys.stdin)['status']=='ok' else 1)"; }

echo "== 1. stopping cdip-core (CDIP-owned)"
docker stop cdip-core >/dev/null; STOPPED+=(cdip-core)
scripts/m03_e2e.sh outage | tail -3
echo "cdip-m03 health during M00 outage: $(health cdip-m03) · cdip-m03-db: $(health cdip-m03-db)"
docker start cdip-core >/dev/null; STOPPED=()
wait_until "M03 re-registered and running in M00" is_running M03
echo "after M00 returns: M03 state in M00 = $(m00_state M03)"

echo "== 2. stopping cdip-m03-db (CDIP-owned)"
docker stop cdip-m03-db >/dev/null; STOPPED+=(cdip-m03-db)
sleep 8
echo "cdip-m03 live container health: $(health cdip-m03)"
echo "cdip-m03 ready: $(m03_ready)"
echo "GET /api/v1/documents with DB down -> HTTP $(m03_get /api/v1/documents)"
curl -s -m 5 'http://127.0.0.1:17000/api/v1/health/aggregate?force=true' >/dev/null
echo "M00 sees M03 as: $(m00_state M03) · M01=$(health cdip-m01) · M02=$(health cdip-m02) · core=$(health cdip-core)"
[ "$(health cdip-m01)" = healthy ] && [ "$(health cdip-m02)" = healthy ] && [ "$(health cdip-core)" = healthy ]
docker start cdip-m03-db >/dev/null; STOPPED=()
wait_until "M03 database recovered" ready_ok
wait_until "M03 running again in M00" is_running M03
echo "after DB returns: ready=$(m03_ready | python3 -c 'import sys,json;print(json.load(sys.stdin)["status"])') · GET documents -> HTTP $(m03_get /api/v1/documents) · M00 state=$(m00_state M03)"

echo "== 3. stopping cdip-m03 (CDIP-owned)"
docker stop cdip-m03 >/dev/null; STOPPED+=(cdip-m03)
curl -s -m 5 'http://127.0.0.1:17000/api/v1/health/aggregate?force=true' >/dev/null
sleep 12
echo "with M03 down: core=$(health cdip-core) M01=$(health cdip-m01) M02=$(health cdip-m02) db=$(health cdip-m03-db) · M01 shows M03 as $(m01_visual M03)"
[ "$(health cdip-m01)" = healthy ] && [ "$(health cdip-m02)" = healthy ] && [ "$(health cdip-core)" = healthy ]
[ "$(m01_visual M03)" = ERROR ]
docker start cdip-m03 >/dev/null; STOPPED=()
wait_until "M03 running after restart" is_running M03
echo "final: $(for c in cdip-core cdip-m01 cdip-m02 cdip-m03 cdip-m03-db; do printf '%s=%s ' $c "$(health $c)"; done)"
echo "M00 states: M00=$(m00_state M00) M01=$(m00_state M01) M02=$(m00_state M02) M03=$(m00_state M03)"
echo "restarts: $(for c in cdip-core cdip-m01 cdip-m02 cdip-m03 cdip-m03-db; do printf '%s=%s ' $c "$(docker inspect -f '{{.RestartCount}}' $c)"; done)"
echo "RESULT: PASS"
