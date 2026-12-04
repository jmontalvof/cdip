#!/usr/bin/env bash
# M04 operational E2E against the deployed containers, from an ephemeral runner on cdip-net (CR-0007, phase D).
#   scripts/m04_e2e.sh
# Evidence and JUnit report: reports/local/m04-e2e/ (git-ignored).
set -euo pipefail
cd "$(dirname "$0")/.."
MOD=modules/m04_document_intelligence
out="reports/local/m04-e2e"
mkdir -p "$out" && chmod 777 "$out"
echo "host ports published by cdip-m04: '$(docker port cdip-m04 2>/dev/null)'" | tee "$out/host-ports.txt"
[ -z "$(docker port cdip-m04 2>/dev/null)" ] || { echo "M04 must not publish host ports"; exit 1; }
DEV=$(sed -e 's/#.*//' -e '/^\s*-r/d' "$MOD/requirements-dev.txt" | xargs)
printf 'FROM cdip-m04:0.1.0\nUSER root\nRUN pip install %s\nUSER 10001:10001\nWORKDIR /work\n' "$DEV" \
  | docker build -q -t cdip-m04-test:0.1.0 - >/dev/null
docker run --rm --name cdip-m04-e2e --network cdip-net --cap-drop ALL --security-opt no-new-privileges:true \
  -e E2E_OUT=/out -e M04_CONTRACTS=/module/contracts -e PYTHONPATH=/module/tests \
  -v "$PWD/secrets/cdip_service_token_m02:/run/secrets/cdip_service_token_m02:ro" \
  -v "$PWD/secrets/cdip_service_token_m05:/run/secrets/cdip_service_token_m05:ro" \
  -v "$PWD/secrets/cdip_admin_initial_password:/run/secrets/cdip_admin_initial_password:ro" \
  -v "$PWD/$MOD/e2e:/e2e:ro" -v "$PWD/$MOD/contracts:/module/contracts:ro" -v "$PWD/$MOD/tests:/module/tests:ro" -v "$PWD/$out:/out" \
  cdip-m04-test:0.1.0 python -m pytest -p no:cacheprovider -q -rA /e2e/test_m04_e2e.py --junitxml=/out/junit.xml
