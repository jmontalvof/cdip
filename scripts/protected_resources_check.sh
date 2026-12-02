#!/usr/bin/env bash
# Read-only verification that CDIP operations did not alter resources of other platforms.
#
#   protected_resources_check.sh snapshot <dir>   # record non-CDIP containers/networks/volumes
#   protected_resources_check.sh compare  <dir>   # compare current state with the snapshot
#
# Only READ-ONLY docker commands are used (ps, inspect, network ls, volume ls).
# Container identity = name + id + StartedAt + RestartCount, so any restart/recreate is detected.
set -euo pipefail

mode="${1:-}"; dir="${2:-}"
[[ "$mode" =~ ^(snapshot|compare)$ && -n "$dir" ]] || { echo "usage: $0 snapshot|compare <dir>"; exit 2; }

collect() {
  local out="$1"
  mkdir -p "$out"
  docker ps -a --format '{{.ID}} {{.Names}}' | awk '$2 !~ /^cdip-/ {print $1}' \
    | xargs -r docker inspect -f '{{.Name}} {{.Id}} {{.State.Status}} {{.State.StartedAt}} {{.RestartCount}}' \
    | sort > "$out/containers.txt"
  docker network ls --format '{{.ID}} {{.Name}}' | awk '$2 !~ /^cdip-/' | sort > "$out/networks.txt"
  docker volume ls -q | grep -v '^cdip-' | sort > "$out/volumes.txt" || true
}

if [[ "$mode" == "snapshot" ]]; then
  collect "$dir"
  wc -l "$dir"/*.txt
  exit 0
fi

now="$(mktemp -d)"
trap 'rm -rf "$now"' EXIT
collect "$now"
rc=0
for f in containers networks volumes; do
  if diff -u "$dir/$f.txt" "$now/$f.txt" > "$now/$f.diff"; then
    echo "PASS $f: $(wc -l < "$now/$f.txt") foreign item(s) unchanged"
  else
    echo "FAIL $f changed:"; cat "$now/$f.diff"; rc=1
  fi
done
exit $rc
