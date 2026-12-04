#!/usr/bin/env bash
# Run M02 E2E tests in an ephemeral container (cdip-m02-e2e) attached to cdip-net.
#   scripts/m02_e2e.sh <planned|registered|outage>
# Screenshots and JUnit report: reports/local/m02-e2e/<phase>/ (git-ignored).
set -euo pipefail
cd "$(dirname "$0")/.."
phase="${1:?usage: $0 <planned|registered|outage>}"
[[ "$phase" =~ ^(planned|registered|outage)$ ]] || { echo "invalid phase"; exit 2; }
out="reports/local/m02-e2e/$phase"
mkdir -p "$out" && chmod 777 "$out"
docker build -q -t cdip-m02-e2e:0.1.0 modules/m02_cognitive_assistant/e2e >/dev/null
docker run --rm --name "cdip-m02-e2e-$phase" --network cdip-net --shm-size=512m \
  -e E2E_PHASE="$phase" -e E2E_BASE_URL=http://cdip-m02:8000 -e E2E_CORE_URL=http://cdip-core:8000 -e E2E_OUT=/out \
  -v "$PWD/modules/m02_cognitive_assistant/e2e:/e2e:ro" -v "$PWD/$out:/out" \
  cdip-m02-e2e:0.1.0 python3 -m pytest -p no:cacheprovider -q -rA /e2e/test_m02_e2e.py --junitxml=/out/junit.xml
