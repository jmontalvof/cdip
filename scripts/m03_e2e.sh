#!/usr/bin/env bash
# Run M03 E2E tests against the deployed containers, from an ephemeral runner on cdip-net.
#   scripts/m03_e2e.sh <registered|outage>   (CR-0007: real identities from M14)
# Evidence and JUnit report: reports/local/m03-e2e/<phase>/ (git-ignored).
set -euo pipefail
cd "$(dirname "$0")/.."
phase="${1:?usage: $0 <registered|outage>}"
[[ "$phase" =~ ^(registered|outage)$ ]] || { echo "invalid phase"; exit 2; }
MOD=modules/m03_document_repository
out="reports/local/m03-e2e/$phase"
mkdir -p "$out" && chmod 777 "$out"
docker build -q -t cdip-m03-test:0.1.0 "$MOD/tests_isolated" >/dev/null
echo "host ports published by cdip-m03 / cdip-m03-db: '$(docker port cdip-m03 2>/dev/null)' / '$(docker port cdip-m03-db 2>/dev/null)'" | tee "$out/host-ports.txt"
[ -z "$(docker port cdip-m03 2>/dev/null)$(docker port cdip-m03-db 2>/dev/null)" ] || { echo "M03 must not publish host ports"; exit 1; }
docker run --rm --name "cdip-m03-e2e-$phase" --network cdip-net --cap-drop ALL --security-opt no-new-privileges:true \
  -e E2E_PHASE="$phase" -e E2E_IAM_URL=http://cdip-m14:8000 -e E2E_OUT=/out -e M03_CONTRACTS=/module/contracts -e PYTHONPATH=/module/tests \
  -v "$PWD/secrets/cdip_service_token_m02:/run/secrets/cdip_service_token_m02:ro" \
  -v "$PWD/secrets/cdip_service_token_m04:/run/secrets/cdip_service_token_m04:ro" \
  -v "$PWD/secrets/cdip_admin_initial_password:/run/secrets/cdip_admin_initial_password:ro" \
  -v "$PWD/$MOD/e2e:/e2e:ro" -v "$PWD/$MOD/contracts:/module/contracts:ro" -v "$PWD/$MOD/tests:/module/tests:ro" -v "$PWD/$out:/out" \
  cdip-m03-test:0.1.0 python -m pytest -p no:cacheprovider -q -rA /e2e/test_m03_e2e.py --junitxml=/out/junit.xml
