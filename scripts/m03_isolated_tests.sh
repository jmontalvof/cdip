#!/usr/bin/env bash
# M03 isolated test environment: validates WRITES with real PostgreSQL and real volumes WITHOUT enabling them in
# the operational deployment. Everything here is throw-away and named cdip-m03-test-*:
#   network  cdip-m03-test-net (internal: no Internet, no access to cdip-net / production)
#   database cdip-m03-test-db  (same image, init script and hardening as cdip-m03-db; own ephemeral volume)
#   app      cdip-m03-test-app (cdip-m03 image + tests_isolated/harness/serve_writable.py bind-mounted)
#   runner   cdip-m03-test     (cdip-m03 image + pytest)
# Phases: inproc (integration in-process) -> write (100 MiB streaming) -> restart app -> restart db ->
#         SIGKILL during upload -> database outage and recovery.
# Evidence: reports/local/m03-isolated/ (git-ignored). Usage: scripts/m03_isolated_tests.sh
set -euo pipefail
cd "$(dirname "$0")/.."
REPO="$PWD"
MOD="modules/m03_document_repository"
OUT="reports/local/m03-isolated"
SEC="reports/local/m03-isolated-secrets"
NET=cdip-m03-test-net
PG="postgres:16-alpine@sha256:f2f98726820d0342055351c6e9d36e705f5bfffb3dd53ff556325114b08afb6d"

cleanup() {
  docker logs cdip-m03-test-app > "$OUT/app.log" 2>&1 || true
  docker rm -f cdip-m03-test-app cdip-m03-test-db cdip-m03-test-runner >/dev/null 2>&1 || true
  docker volume rm cdip-m03-test-db-data cdip-m03-test-blobs >/dev/null 2>&1 || true
  docker network rm cdip-m03-test-net >/dev/null 2>&1 || true
  rm -rf "$SEC"  # ephemeral test-only passwords
}
trap 'cleanup; [ -n "${SAMPLER:-}" ] && kill "$SAMPLER" 2>/dev/null || true' EXIT
cleanup

rm -rf "$OUT" && mkdir -p "$OUT/state" && chmod 777 "$OUT" "$OUT/state"
mkdir -p "$SEC" && chmod 700 "$SEC"
for f in admin app; do (umask 022; python3 -c "import secrets;print(secrets.token_urlsafe(36))" > "$SEC/$f"); done

echo "== build images"
docker build -q -t cdip-m03:0.2.0 -f "$MOD/Dockerfile" . >/dev/null
docker build -q -t cdip-m03-test:0.2.0 "$MOD/tests_isolated" >/dev/null
docker network create --internal "$NET" >/dev/null

start_db() {
  docker run -d --name cdip-m03-test-db --hostname cdip-m03-test-db --network "$NET" --user 70:70 --read-only \
    --tmpfs /var/run/postgresql:uid=70,gid=70,mode=0775 --tmpfs /tmp:size=16m --cap-drop ALL \
    --security-opt no-new-privileges:true --memory 384m --cpus 0.5 --pids-limit 100 \
    -e POSTGRES_USER=cdip_m03_admin -e POSTGRES_DB=cdip_m03 -e POSTGRES_PASSWORD_FILE=/run/secrets/cdip_m03_db_admin_password \
    -e POSTGRES_INITDB_ARGS="--auth-host=scram-sha-256 --auth-local=trust --data-checksums" \
    -v "$REPO/$SEC/admin:/run/secrets/cdip_m03_db_admin_password:ro" -v "$REPO/$SEC/app:/run/secrets/cdip_m03_db_app_password:ro" \
    -v cdip-m03-test-db-data:/var/lib/postgresql/data -v "$REPO/$MOD/db/init:/docker-entrypoint-initdb.d:ro" \
    "$PG" postgres -c shared_buffers=64MB -c max_connections=40 >/dev/null
  wait_db
}
wait_db() {
  for _ in $(seq 1 90); do
    if docker exec cdip-m03-test-db pg_isready -q -h 127.0.0.1 -U cdip_m03_admin -d cdip_m03 2>/dev/null; then return 0; fi
    sleep 1
  done
  echo "database did not become ready"; docker logs cdip-m03-test-db | tail -20; return 1
}

runner() {  # runner <label> <test file> [extra docker args...]
  local label="$1" file="$2"; shift 2
  docker run --rm --name cdip-m03-test-runner --network "$NET" --memory 1g --cpus 1 --pids-limit 256 \
    --cap-drop ALL --security-opt no-new-privileges:true "$@" \
    -e PYTHONPATH="/srv/cdip/$MOD/backend:/module/tests" -e M03_CONTRACTS=/module/contracts \
    -e M03_TEST_DB_PASSWORD_FILE=/run/secrets/app -e M03_TEST_DB_ADMIN_PASSWORD_FILE=/run/secrets/admin \
    -v "$REPO/$SEC/app:/run/secrets/app:ro" -v "$REPO/$SEC/admin:/run/secrets/admin:ro" \
    -v "$REPO/$MOD/tests:/module/tests:ro" -v "$REPO/$MOD/contracts:/module/contracts:ro" \
    -v "$REPO/$MOD/tests_isolated:/iso:ro" -v "$REPO/$OUT:/out" -v "$REPO/$OUT/state:/state" \
    cdip-m03-test:0.2.0 python -m pytest -p no:cacheprovider -q -rA -s "/iso/$file" \
    --junitxml="/out/junit-$label.xml" 2>&1 | tee "$OUT/$label.log" | grep -E "passed|failed|error|MEASURES" || true
  grep -qE "^(=+ )?[0-9]+ passed" "$OUT/$label.log" && ! grep -qE "[0-9]+ (failed|error)" "$OUT/$label.log"
}

app_ready() {
  for _ in $(seq 1 120); do
    if docker exec cdip-m03-test-app python -c "import json,sys,urllib.request; sys.exit(0 if json.load(urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3))['status']=='ok' else 1)" 2>/dev/null; then return 0; fi
    sleep 1
  done
  echo "test app not ready"; docker logs cdip-m03-test-app | tail -20; return 1
}

echo "== phase inproc: integration with real PostgreSQL + real file systems (incl. 48 MiB tmpfs for ENOSPC)"
start_db
docker volume create cdip-m03-test-blobs >/dev/null
docker run --rm --user 0 -v cdip-m03-test-blobs:/b --entrypoint sh cdip-m03:0.2.0 -c 'chown 10001:10001 /b'
runner inproc test_inprocess.py -v cdip-m03-test-blobs:/blobs --tmpfs /fullfs:size=48m,uid=10001,gid=10001
echo "== phase uploads: resumable uploads, quotas, expiry, multiformat and admin settings (CR-0009)"
runner uploads test_uploads.py -v cdip-m03-test-blobs:/blobs

echo "== fresh database and volume for the service phases"
docker rm -f cdip-m03-test-db >/dev/null
docker volume rm cdip-m03-test-db-data cdip-m03-test-blobs >/dev/null
docker volume create cdip-m03-test-blobs >/dev/null
docker run --rm --user 0 -v cdip-m03-test-blobs:/b --entrypoint sh cdip-m03:0.2.0 -c 'chown 10001:10001 /b'
start_db
docker run -d --name cdip-m03-test-app --hostname cdip-m03-test-app --network "$NET" --user 10001:10001 --read-only \
  --tmpfs /tmp:size=16m --cap-drop ALL --security-opt no-new-privileges:true --memory 320m --cpus 0.5 --pids-limit 64 \
  -e CDIP_M03_ENVIRONMENT=test -e CDIP_M03_BIND_HOST=0.0.0.0 -e CDIP_M03_ALLOW_NON_LOOPBACK_BIND=true \
  -e CDIP_M03_DB_HOST=cdip-m03-test-db -e CDIP_M03_DB_PASSWORD_FILE=/run/secrets/cdip_m03_db_app_password \
  -e CDIP_M03_CORE_POLL_INTERVAL_S=0 -e CDIP_M03_DB_RETRY_INTERVAL_S=2 -e CDIP_M03_RECONCILE_GRACE_S=300 \
  -v "$REPO/$SEC/app:/run/secrets/cdip_m03_db_app_password:ro" -v cdip-m03-test-blobs:/var/lib/cdip-m03/blobs \
  -v "$REPO/$MOD/tests_isolated/harness:/harness:ro" cdip-m03:0.2.0 python /harness/serve_writable.py >/dev/null
app_ready
SVC=(-e M03_BASE=http://cdip-m03-test-app:8000 -v cdip-m03-test-blobs:/blobs:ro)

echo "== phase write: 100 MiB streaming upload/download (memory sampled every second)"
( while true; do docker stats --no-stream --format '{{.MemUsage}}' cdip-m03-test-app >> "$OUT/app_memory_samples.txt" 2>/dev/null; sleep 1; done ) &
SAMPLER=$!
runner write test_service.py -e M03_PHASE=write "${SVC[@]}"
kill "$SAMPLER"; SAMPLER=""

echo "== phase restart: container restart -> persistence"
docker restart cdip-m03-test-app >/dev/null && app_ready
runner after_restart_app test_service.py -e M03_PHASE=after_restart "${SVC[@]}"
echo "== phase restart: database restart -> persistence"
docker restart cdip-m03-test-db >/dev/null && wait_db && app_ready
runner after_restart_db test_service.py -e M03_PHASE=after_restart "${SVC[@]}"

echo "== phase interrupt: SIGKILL of the app during a 100 MiB upload"
rm -f "$OUT/state/uploading"
( runner interrupt_start test_service.py -e M03_PHASE=interrupt_start "${SVC[@]}" > "$OUT/interrupt_start.status" 2>&1; echo "rc=$?" >> "$OUT/interrupt_start.status" ) &
RUNNER=$!
for _ in $(seq 1 120); do [ -f "$OUT/state/uploading" ] && break; sleep 0.5; done
sleep 4
docker exec cdip-m03-test-app sh -c 'ls /var/lib/cdip-m03/blobs/tmp' > "$OUT/tmp_files_before_kill.txt" 2>&1 || true
docker kill -s KILL cdip-m03-test-app >/dev/null
echo "killed at $(date -u +%FT%TZ)" >> "$OUT/tmp_files_before_kill.txt"
wait "$RUNNER" || true
docker start cdip-m03-test-app >/dev/null && app_ready
runner interrupt_verify test_service.py -e M03_PHASE=interrupt_verify "${SVC[@]}"

echo "== phase database outage"
docker stop cdip-m03-test-db >/dev/null
runner db_down test_service.py -e M03_PHASE=db_down "${SVC[@]}"
docker start cdip-m03-test-db >/dev/null && wait_db
runner db_up test_service.py -e M03_PHASE=db_up "${SVC[@]}"

docker logs cdip-m03-test-app > "$OUT/app.log" 2>&1 || true
docker inspect -f 'restarts={{.RestartCount}} oom_killed={{.State.OOMKilled}}' cdip-m03-test-app > "$OUT/app_state.txt"
cp "$OUT/state/state.json" "$OUT/measures.json"
echo "== RESULT: all isolated phases passed"
