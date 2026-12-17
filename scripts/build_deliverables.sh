#!/usr/bin/env bash
# Final deliverables (directive §17) -> reports/local/finished-cdip/ (git-ignored). Read-only on Docker.
#   scripts/build_deliverables.sh
# Collects the inventory (containers, images, M00 registry, models, libraries, Git) and the quality-gate summary, then
# renders PDFs, diagram, inventory, evidence, SHA256SUMS.txt and the ZIP in an ephemeral container. secrets/ is never read.
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=reports/local/finished-cdip-tmp
mkdir -p "$tmp" reports/local/finished-cdip && chmod 777 reports/local/finished-cdip "$tmp"
python3 - "$tmp" <<'PY'
import json, subprocess, sys, urllib.request
tmp = sys.argv[1]
def sh(*a): return subprocess.run(a, capture_output=True, text=True, check=True).stdout.strip()
names = sorted(n for n in sh("docker", "ps", "--filter", "name=^cdip-", "--format", "{{.Names}}").split() if "-e2e" not in n and "-test" not in n)
containers = []
for n in names:
    d = json.loads(sh("docker", "inspect", n))[0]
    hc = d["HostConfig"]
    ports = " ".join(f"{b['HostIp']}:{b['HostPort']}->{p}" for p, bs in (hc.get("PortBindings") or {}).items() for b in bs)
    containers.append({"name": n, "image": d["Config"]["Image"], "image_id": d["Image"], "status": d["State"].get("Health", {}).get("Status", d["State"]["Status"]),
                       "cpus": (hc.get("NanoCpus") or 0) / 1e9, "memory": f"{(hc.get('Memory') or 0) // 1048576} MiB", "ports": ports})
mods = json.load(urllib.request.urlopen("http://127.0.0.1:17000/api/v1/modules"))["modules"]
modules = []
for m in mods:
    r = json.load(urllib.request.urlopen(f"http://127.0.0.1:17000/api/v1/modules/{m['id']}"))
    modules.append({"id": m["id"], "version": (r.get("manifest") or {}).get("version", r.get("version")), "state": r["state"], "issues": r.get("issues", [])})
ov = json.load(urllib.request.urlopen("http://127.0.0.1:17001/api/v1/overview"))
libs = [("Python", "3.12.8", "PSF"), ("FastAPI", "0.165.0", "MIT"), ("PostgreSQL", "16", "PostgreSQL"), ("pgvector", "0.8.0", "PostgreSQL"),
        ("Ollama", "0.9.6", "MIT"), ("qwen2.5 7B / 1.5B", "—", "Apache-2.0"), ("bge-m3", "—", "MIT"), ("React", "19.3.1", "MIT"),
        ("Vite", "8.4.1", "MIT"), ("PDF.js (pdfjs-dist)", "6.5.438", "Apache-2.0"), ("pikepdf", "10.18.3", "MPL-2.0"), ("QPDF", "12.4.2", "Apache-2.0"),
        ("pypdfium2 / PDFium", "5.15.2", "Apache-2.0 / BSD-3-Clause"), ("Pillow", "13.0.0", "MIT-CMU"), ("Tesseract OCR", "5", "Apache-2.0"),
        ("openpyxl", "3.1.5", "MIT"), ("python-calamine", "0.10.0", "MIT"), ("DuckDB", "2.0.1", "MIT"), ("defusedxml", "0.7.1", "PSF"),
        ("Playwright (pruebas)", "1.65", "Apache-2.0"), ("reportlab (pruebas/informes)", "4.4.4", "BSD-3-Clause")]
inv = {"generated_at": sh("date", "-u", "+%Y-%m-%dT%H:%M:%SZ"), "git": {"branch": sh("git", "rev-parse", "--abbrev-ref", "HEAD"), "commit": sh("git", "rev-parse", "--short", "HEAD")},
       "containers": containers, "modules": modules, "libraries": libs,
       "models": ["qwen2.5:7b", "qwen2.5:1.5b", "bge-m3"], "indicators": {i["key"]: [i["status"], i["value"], i.get("unit")] for i in ov["indicators"]}}
open(f"{tmp}/inventory.json", "w").write(json.dumps(inv, indent=1, ensure_ascii=False))
PY
docker run --rm --name cdip-deliverables --network none --cap-drop ALL --security-opt no-new-privileges:true \
  -v "$PWD/docs:/repo/docs:ro" -v "$PWD/scripts/build_deliverables.py:/repo/build.py:ro" \
  -v "$PWD/reports/local:/repo/reports/local" -v /usr/share/fonts/truetype/dejavu:/usr/share/fonts/truetype/dejavu:ro \
  cdip-system-tests:0.1.0 python /repo/build.py /repo /repo/reports/local/finished-cdip
ls -la reports/local/finished-cdip
