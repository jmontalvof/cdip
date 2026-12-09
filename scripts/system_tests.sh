#!/usr/bin/env bash
# CDIP system tests (directive §15) on the deployed platform. Acts ONLY on CDIP containers (compose project "cdip").
#   scripts/system_tests.sh
# Phases: prepare (upload → assistant → PDF editor → v2 → re-index → independent fidelity checks) · restart of every
# CDIP container → verify persistence · corrupt files · security · AI runtime outage and recovery · container hardening.
# Evidence: reports/local/system-tests/ (git-ignored).
set -uo pipefail
cd "$(dirname "$0")/.."
out="reports/local/system-tests"
mkdir -p "$out" && chmod 777 "$out"
rc=0
health() { docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$1" 2>/dev/null || echo absent; }
wait_all() {
  for _ in $(seq 1 90); do
    bad=$(docker ps -a --filter name=^cdip- --format '{{.Names}}' | grep -v -- '-e2e\|-test\|-it-' | while read -r c; do
      h=$(health "$c"); [[ "$h" == healthy || "$h" == running ]] || echo "$c=$h"; done)
    [[ -z "$bad" ]] && return 0; sleep 3
  done
  echo "not healthy: $bad"; return 1
}
printf 'FROM cdip-m02:0.2.1\nUSER root\nRUN pip install pytest==8.4.2 reportlab==4.4.4\nUSER 10001:10001\nWORKDIR /work\n' \
  | docker build -q -t cdip-system-tests:0.1.0 - >/dev/null
run() {
  echo "== phase $1"
  docker run --rm --name "cdip-system-tests-$1" --network cdip-net --cap-drop ALL --security-opt no-new-privileges:true \
    -e SYS_PHASE="$1" -e SYS_OUT=/out -e PYTHONDONTWRITEBYTECODE=1 \
    -v "$PWD/secrets/cdip_service_token_m02:/run/secrets/cdip_service_token_m02:ro" \
    -v "$PWD/secrets/cdip_admin_initial_password:/run/secrets/cdip_admin_initial_password:ro" \
    -v "$PWD/tests/system:/tests:ro" -v "$PWD/$out:/out" \
    cdip-system-tests:0.1.0 python -m pytest -p no:cacheprovider -q -rA /tests/test_system.py --junitxml="/out/junit-$1.xml" \
    2>&1 | grep -E "^(PASSED|FAILED|ERROR)|passed|failed|^E " | head -20
  return "${PIPESTATUS[0]}"
}
run prepare || rc=1
echo "== restarting every CDIP container (persistence)"
services=$(docker compose -p cdip config --services | tr '\n' ' ')
docker compose -p cdip restart $services >/dev/null 2>&1
wait_all || rc=1
run verify || rc=1
run corrupt || rc=1
run security || rc=1
echo "== stopping the local AI runtime (cdip-ollama)"
docker compose -p cdip stop cdip-ollama >/dev/null 2>&1
sleep 5
run ollama_down || rc=1
docker compose -p cdip start cdip-ollama >/dev/null 2>&1
wait_all || rc=1
sleep 20  # M07 probes the runtime every 15 s
run ollama_up || rc=1
echo "== container hardening and exposure"
{
  printf 'container\timage\tuser\tread_only\tcap_drop\tno_new_privileges\tmemory\tnano_cpus\thost_ports\n'
  for c in $(docker ps --filter name=^cdip- --format '{{.Names}}' | sort); do
    docker inspect -f "{{.Name}}	{{.Config.Image}}	{{.Config.User}}	{{.HostConfig.ReadonlyRootfs}}	{{.HostConfig.CapDrop}}	{{.HostConfig.SecurityOpt}}	{{.HostConfig.Memory}}	{{.HostConfig.NanoCpus}}	{{range \$p, \$b := .HostConfig.PortBindings}}{{range \$b}}{{.HostIp}}:{{.HostPort}}->{{\$p}} {{end}}{{end}}" "$c" | sed 's#^/##'
  done
} | tee "$out/hardening.tsv"
awk -F'\t' 'NR>1 && $9 != "" && $9 !~ /^(127\.0\.0\.1:170[0-9][0-9]->[0-9]+\/tcp ?)+$/ {print "EXPOSED: "$1" "$9; bad=1} END {exit bad}' "$out/hardening.tsv" || rc=1
awk -F'\t' 'NR>1 && $4 != "true" {print "NOT READ-ONLY: "$1} ' "$out/hardening.tsv"
for c in $(docker ps --filter name=^cdip- --format '{{.Names}}'); do
  docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$c" | grep -iE '(password|token|secret)=' | grep -v '_FILE=' && { echo "SECRET IN ENV: $c"; rc=1; }
done
echo "system tests rc=$rc"
exit $rc
