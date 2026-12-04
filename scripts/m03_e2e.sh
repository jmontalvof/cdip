#!/usr/bin/env bash
# Run M03 E2E tests against the deployed containers, from an ephemeral runner on cdip-net.
#   scripts/m03_e2e.sh <planned|registered|outage>
# Evidence and JUnit report: reports/local/m03-e2e/<phase>/ (git-ignored).
set -euo pipefail
cd "$(dirname "$0")/.."
phase="${1:?usage: $0 <planned|registered|outage>}"
[[ "$phase" =~ ^(planned|registered|outage)$ ]] || { echo "invalid phase"; exit 2; }
MOD=modules/m03_document_repository
out="reports/local/m03-e2e/$phase"
mkdir -p "$out" && chmod 777 "$out"
docker build -q -t cdip-m03-test:0.1.0 "$MOD/tests_isolated" >/dev/null
echo "host ports published by cdip-m03 / cdip-m03-db: '$(docker port cdip-m03 2>/dev/null)' / '$(docker port cdip-m03-db 2>/dev/null)'" | tee "$out/host-ports.txt"
[ -z "$(docker port cdip-m03 2>/dev/null)$(docker port cdip-m03-db 2>/dev/null)" ] || { echo "M03 must not publish host ports"; exit 1; }
docker run --rm --name "cdip-m03-e2e-$phase" --network cdip-net --cap-drop ALL --security-opt no-new-privileges:true \
  -e E2E_PHASE="$phase" -e E2E_OUT=/out -e M03_CONTRACTS=/module/contracts \
  -v "$PWD/$MOD/e2e:/e2e:ro" -v "$PWD/$MOD/contracts:/module/contracts:ro" -v "$PWD/$out:/out" \
  cdip-m03-test:0.1.0 python -m pytest -p no:cacheprovider -q -rA /e2e/test_m03_e2e.py --junitxml=/out/junit.xml
