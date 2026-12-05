#!/usr/bin/env bash
# M02 E2E in a REAL browser (Playwright/Chromium) against the deployed platform, from an ephemeral runner on cdip-net.
#   scripts/m02_e2e.sh <portal|outage>
#     portal — full user journey: login, multi-upload, processing, viewer, chat with citations, PDF editor (edit →
#              fidelity validation → confirmation → new version → re-indexing), compare, restore, report, split,
#              themes, responsive layout and user isolation (CR-0007, phase G)
#     outage — run while cdip-core is stopped (scripts/m02_isolation_check.sh)
# The runner needs the M02 service token and the administrator password ONLY to create two laboratory users in M14
# (read-only mounts). Screenshots, evidence and JUnit report: reports/local/m02-e2e/<phase>/ (git-ignored).
set -euo pipefail
cd "$(dirname "$0")/.."
phase="${1:?usage: $0 <portal|outage>}"
[[ "$phase" =~ ^(portal|outage)$ ]] || { echo "invalid phase"; exit 2; }
out="reports/local/m02-e2e/$phase"
mkdir -p "$out" && chmod 777 "$out"
docker build -q -t cdip-m02-e2e:0.2.0 modules/m02_cognitive_assistant/e2e >/dev/null
docker run --rm --name "cdip-m02-e2e-$phase" --network cdip-net --shm-size=512m \
  -e E2E_PHASE="$phase" -e E2E_BASE_URL=http://cdip-m02:8000 -e E2E_CORE_URL=http://cdip-core:8000 -e E2E_OUT=/out \
  -v "$PWD/secrets/cdip_service_token_m02:/run/secrets/cdip_service_token_m02:ro" \
  -v "$PWD/secrets/cdip_admin_initial_password:/run/secrets/cdip_admin_initial_password:ro" \
  -v "$PWD/modules/m02_cognitive_assistant/e2e:/e2e:ro" -v "$PWD/$out:/out" \
  cdip-m02-e2e:0.2.0 python3 -m pytest -p no:cacheprovider -q -rA -x /e2e/test_m02_e2e.py --junitxml=/out/junit.xml
