#!/usr/bin/env bash
# Run M01 E2E tests in an ephemeral container (cdip-m01-e2e) attached to cdip-net.
#   scripts/m01_e2e.sh <planned|registered|outage>
# CR-0007 phase H: the panel requires an administrator session; the administrator password is mounted read-only.
# Screenshots and JUnit report: reports/local/m01-e2e/<phase>/ (git-ignored).
set -euo pipefail
cd "$(dirname "$0")/.."
phase="${1:?usage: $0 <planned|registered|outage>}"
[[ "$phase" =~ ^(planned|registered|outage)$ ]] || { echo "invalid phase"; exit 2; }
out="reports/local/m01-e2e/$phase"
mkdir -p "$out" && chmod 777 "$out"
docker build -q -t cdip-m01-e2e:0.1.0 modules/m01_dashboard/e2e >/dev/null
docker run --rm --name "cdip-m01-e2e-$phase" --network cdip-net --shm-size=512m \
  -e E2E_PHASE="$phase" -e E2E_BASE_URL=http://cdip-m01:8000 -e E2E_OUT=/out \
  -v "$PWD/secrets/cdip_admin_initial_password:/run/secrets/cdip_admin_initial_password:ro" \
  -v "$PWD/modules/m01_dashboard/e2e:/e2e:ro" -v "$PWD/$out:/out" \
  cdip-m01-e2e:0.1.0 python3 -m pytest -p no:cacheprovider -q -rA /e2e/test_m01_e2e.py --junitxml=/out/junit.xml
