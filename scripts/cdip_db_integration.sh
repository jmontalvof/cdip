#!/usr/bin/env bash
# Integration tests of a module against a REAL ephemeral PostgreSQL 16 + pgvector (same image and init script as
# cdip-pg). Everything is throw-away and named cdip-it-*; the operational cdip-pg is never touched.
#   scripts/cdip_db_integration.sh <module_dir_name> [pytest args...]   e.g. m14_security_iam
# Evidence: reports/local/it/<module>/ (git-ignored).
set -euo pipefail
cd "$(dirname "$0")/.."
REPO="$PWD"
MOD="${1:?usage: $0 <module_dir_name>}"; shift || true
[[ "$MOD" =~ ^m[0-9]{2}_[a-z_]+$ && -d "modules/$MOD/tests_integration" ]] || { echo "unknown module or no tests_integration"; exit 2; }
NUM="${MOD:0:3}"
OUT="reports/local/it/$MOD"; SEC="reports/local/it-secrets-$MOD"
PG="pgvector/pgvector:0.8.0-pg16@sha256:a132765ec351c65111b5b675928a3a0515a466a40f97277329db8b8209ad8bc9"
cleanup() {
  docker rm -f "cdip-it-pg-$NUM" "cdip-it-runner-$NUM" >/dev/null 2>&1 || true
  docker network rm cdip-it-net-"$NUM" >/dev/null 2>&1 || true
  rm -rf "$SEC"
}
trap cleanup EXIT
cleanup
rm -rf "$OUT" && mkdir -p "$OUT" && chmod 777 "$OUT"
mkdir -p "$SEC" && chmod 700 "$SEC"
for f in cdip_pg_admin_password cdip_m04_db_password cdip_m05_db_password cdip_m07_db_password cdip_m14_db_password; do
  (umask 022; python3 -c "import secrets;print(secrets.token_urlsafe(30))" > "$SEC/$f")
done
docker network create --internal "cdip-it-net-$NUM" >/dev/null
MOUNTS=(); for f in "$SEC"/*; do MOUNTS+=(-v "$REPO/$f:/run/secrets/$(basename "$f"):ro"); done
docker run -d --name "cdip-it-pg-$NUM" --hostname cdip-it-pg --network "cdip-it-net-$NUM" --user 999:999 --read-only \
  --tmpfs /var/run/postgresql:uid=999,gid=999,mode=0775 --tmpfs /tmp:size=64m --tmpfs /var/lib/postgresql/data:uid=999,gid=999 \
  --shm-size 128m --cap-drop ALL --security-opt no-new-privileges:true --memory 768m --cpus 1 \
  -e POSTGRES_USER=cdip_pg_admin -e POSTGRES_DB=postgres -e POSTGRES_PASSWORD_FILE=/run/secrets/cdip_pg_admin_password \
  -e POSTGRES_INITDB_ARGS="--auth-host=scram-sha-256 --auth-local=trust --data-checksums" \
  "${MOUNTS[@]}" -v "$REPO/infra/cdip-pg/init:/docker-entrypoint-initdb.d:ro" "$PG" >/dev/null
for _ in $(seq 1 90); do
  docker logs "cdip-it-pg-$NUM" 2>&1 | grep -q "init process complete" && docker exec "cdip-it-pg-$NUM" pg_isready -q -h 127.0.0.1 && break
  sleep 1
done
IMG="cdip-it-${NUM}:local"  # never retag a deployed image
docker build -q -t "$IMG" -f "modules/$MOD/Dockerfile" . >/dev/null
# test-only packages: the module's requirements-dev.txt (without -r lines/comments), else pytest + jsonschema
DEV="pytest==8.4.2 jsonschema==4.26.0"
[[ -f "modules/$MOD/requirements-dev.txt" ]] && DEV=$(sed -e 's/#.*//' -e '/^\s*-r/d' "modules/$MOD/requirements-dev.txt" | xargs)
printf 'FROM %s\nUSER root\nRUN pip install %s\nUSER 10001:10001\nWORKDIR /work\n' "$IMG" "$DEV" \
  | docker build -q -t "cdip-it-runner-${NUM}:0.1.0" - >/dev/null
PKGPATH=$(docker run --rm --entrypoint sh "$IMG" -c 'echo $PYTHONPATH')
# Optional: modules that need the shared local inference runtime (ADR-023) list it in tests_integration/extra_network
# (only cdip-ai-internal is accepted). The runner is created, attached, then started.
EXTRA=""; [[ -f "modules/$MOD/tests_integration/extra_network" ]] && EXTRA=$(tr -d '[:space:]' < "modules/$MOD/tests_integration/extra_network")
[[ -z "$EXTRA" || "$EXTRA" == "cdip-ai-internal" ]] || { echo "extra network not allowed: $EXTRA"; exit 2; }
docker create --rm --name "cdip-it-runner-$NUM" --network "cdip-it-net-$NUM" --memory 2g --cpus 2 --cap-drop ALL \
  --security-opt no-new-privileges:true --tmpfs /tmp:size=512m \
  -e PYTHONPATH="$PKGPATH:/module/tests" -e IT_DB_HOST=cdip-it-pg -e IT_SECRETS=/run/secrets -e IT_MODULE_DIR=/module \
  -e IT_OLLAMA_URL="${EXTRA:+http://cdip-ollama:11434}" \
  "${MOUNTS[@]}" -v "$REPO/modules/$MOD:/module:ro" -v "$REPO/$OUT:/out" \
  "cdip-it-runner-${NUM}:0.1.0" python -m pytest -p no:cacheprovider -q -rA /module/tests_integration \
  --junitxml=/out/junit.xml "$@" >/dev/null
[[ -n "$EXTRA" ]] && docker network connect "$EXTRA" "cdip-it-runner-$NUM"
docker start -a "cdip-it-runner-$NUM" 2>&1 | tee "$OUT/pytest.log" | tail -25
# only pytest's summary line decides: job ids in application logs may look like «7683 failed»
summary=$(grep -E "[0-9]+ passed|[0-9]+ (failed|errors?) in " "$OUT/pytest.log" | tail -1)
echo "$summary" | grep -qE "[0-9]+ passed" && ! echo "$summary" | grep -qE "[0-9]+ (failed|errors?)"
