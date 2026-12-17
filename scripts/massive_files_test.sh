#!/usr/bin/env bash
# CR-0009 massive files (>500 MB CSV, >100 MB XLSX and PDF) against the DEPLOYED platform, from an ephemeral runner on
# cdip-net, sampling the memory of the CDIP containers from the host. Sizes: CSV_MB, XLSX_ROWS, PDF_PAGES.
# Needs about 3 GB of free disk while it runs. Evidence: reports/local/massive/ (git-ignored).
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="reports/local/massive"
mkdir -p "$OUT" && chmod 777 "$OUT"
free=$(df --output=avail -B1G / | tail -1 | tr -d ' ')
(( free >= 30 )) || { echo "not enough free disk (${free} GB)"; exit 1; }
: > "$OUT/memory.txt"
( while true; do docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' cdip-m02 cdip-m03 cdip-m04 cdip-m05 cdip-m07 >> "$OUT/memory.txt" 2>/dev/null || true; sleep 3; done ) &
SAMPLER=$!
trap 'kill "$SAMPLER" 2>/dev/null || true' EXIT
set +e  # the memory summary below must be written even when the test fails
docker run --rm --name cdip-massive-test --network cdip-net --memory 1g --cpus 2 --pids-limit 128 --cap-drop ALL \
  --security-opt no-new-privileges:true -e CSV_MB="${CSV_MB:-520}" -e XLSX_ROWS="${XLSX_ROWS:-700000}" -e PDF_PAGES="${PDF_PAGES:-100}" \
  -v "$PWD/secrets/cdip_service_token_m02:/run/secrets/cdip_service_token_m02:ro" \
  -v "$PWD/secrets/cdip_admin_initial_password:/run/secrets/cdip_admin_initial_password:ro" \
  -v "$PWD/tests/system:/t:ro" -v "$PWD/$OUT:/out" python:3.12.8-slim-bookworm python -u /t/massive_files.py 2>&1 | tee "$OUT/run.log"
rc=${PIPESTATUS[0]}
python3 - "$OUT/memory.txt" <<'PY' | tee "$OUT/memory-peak.txt"
import re, sys
unit = {"KiB": 1/1024, "MiB": 1, "GiB": 1024}
peak = {}
for line in open(sys.argv[1]):
    m = re.match(r"(\S+) ([\d.]+)(KiB|MiB|GiB)", line)
    if m:
        peak[m[1]] = max(peak.get(m[1], 0), float(m[2]) * unit[m[3]])
print("peak container memory (MiB):", {k: round(v) for k, v in sorted(peak.items())})
PY
docker inspect -f '{{.Name}} restarts={{.RestartCount}} oom={{.State.OOMKilled}}' cdip-m02 cdip-m03 cdip-m04 cdip-m05 cdip-m07 | tee "$OUT/containers.txt"
exit "$rc"
