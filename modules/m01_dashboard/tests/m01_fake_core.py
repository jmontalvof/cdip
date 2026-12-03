"""In-memory fake of the M00 HTTP API v1 for M01 unit tests (no import of M00 code).

Shapes follow M00's documented public API (docs/modules/M00_CORE.md, frozen OpenAPI snapshot).
Platform tests (tests/platform/test_m01_integration.py) exercise the REAL M00.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

NAMES = ["Core", "Dashboard", "Cognitive Assistant", "Document Repository", "Document Intelligence", "Vector Engine",
         "Semantic Search", "Cognitive RAG", "Knowledge Graph", "Agent Harness", "Guardrails Engine", "LLM Gateway",
         "Agent Monitor & Observability", "AI Evals", "Security & IAM", "Reports", "PDF Viewer"]


class FakeCore:
    def __init__(self, m01_status: str = "implemented", token: str | None = None):
        self.up = True
        self.token = token
        self.catalog = [{"id": f"M{i:02d}", "slug": n.lower().replace(" ", "-"), "name": n,
                         "status": "implemented" if i == 0 else ("planned" if i > 1 else m01_status),
                         "reserved_namespace": f"ns{i}"} for i, n in enumerate(NAMES)]
        self.registered: dict[str, dict[str, Any]] = {
            "M00": {"id": "M00", "state": "running", "history": [
                {"at": "2026-12-02T21:00:00Z", "from": "discovered", "to": "registered", "reason": "registered via discovery"}]}}
        self.contracts: list[dict[str, Any]] = [{"name": f"core.c{i}", "version": "1.0.0"} for i in range(23)]
        self.requests: list[httpx.Request] = []
        self.health: dict[str, str] = {}

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def _json(self, status: int, body: Any) -> httpx.Response:
        return httpx.Response(status, content=json.dumps(body).encode(), headers={"content-type": "application/json"})

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not self.up:
            raise httpx.ConnectError("connection refused", request=request)
        path, method = request.url.path, request.method
        if method == "POST":
            return self._post(request, path)
        if path == "/api/v1/catalog":
            return self._json(200, {"catalog_version": 1, "modules": [
                {**e, "registered": e["id"] in self.registered} for e in self.catalog]})
        if path == "/api/v1/modules":
            return self._json(200, {"modules": [{"id": k, "state": v["state"]} for k, v in sorted(self.registered.items())]})
        if path.startswith("/api/v1/modules/"):
            mid = path.rsplit("/", 1)[1]
            if mid not in self.registered:
                return self._json(404, {"detail": "not registered"})
            r = self.registered[mid]
            return self._json(200, {"id": mid, "state": r["state"], "version": "0.1.0", "criticality": "medium",
                                    "capabilities": [], "issues": [], "history": r["history"],
                                    "registered_at": "2026-12-02T21:00:00Z", "updated_at": "2026-12-02T21:00:00Z",
                                    "health": None})
        if path == "/api/v1/health/aggregate":
            mods = [{"module_id": k, "status": self.health.get(k, "ok"), "detail": "probe", "state": v["state"]}
                    for k, v in sorted(self.registered.items()) if k != "M00"]
            not_dep = [e for e in self.catalog if e["id"] not in self.registered]
            overall = "ok" if all(m["status"] == "ok" for m in mods) else "degraded"
            return self._json(200, {"status": overall, "core": {"module_id": "M00", "status": "ok", "state": "running"},
                                    "modules": mods, "not_deployed": [],
                                    "summary": {"registered": len(self.registered), "probed": len(mods),
                                                "not_deployed": len(not_dep), "by_status": {}}})
        if path == "/api/v1/integration/safety":
            prov = {ns: {"module_id": m, "registered": False, "state": "not_deployed", "available": False}
                    for ns, m in {"harness": "M09", "guardrails": "M10", "llm": "M11", "evals": "M13",
                                  "observability": "M12", "iam": "M14"}.items()}
            return self._json(200, {"mode": "fail_closed", "agent_execution_allowed": False,
                                    "default_policy_decision": "deny", "retrieved_content_trust": "untrusted",
                                    "critical_controls": "deterministic", "providers": prov, "contracts": []})
        if path == "/api/v1/contracts":
            return self._json(200, {"contracts": self.contracts})
        return self._json(404, {"detail": "not found"})

    def _post(self, request: httpx.Request, path: str) -> httpx.Response:
        if self.token is None:
            return self._json(403, {"detail": "write operations are disabled"})
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return self._json(401, {"detail": "invalid token"})
        body = json.loads(request.content or b"null")
        if path == "/api/v1/modules/register":
            entry = next((e for e in self.catalog if e["id"] == body["id"]), None)
            if entry is None or entry["status"] != "implemented":
                return self._json(409, {"detail": f"{body['id']} is 'planned' in the catalog and cannot register"})
            prev = self.registered.get(body["id"], {"history": []})
            self.registered[body["id"]] = {"id": body["id"], "state": "registered", "manifest": body,
                                           "history": prev["history"] + [{"at": "2026-12-02T22:00:00Z", "from": "discovered",
                                                                          "to": "registered", "reason": "self-registration"}]}
            return self._json(201, {"id": body["id"], "state": "registered"})
        if path == "/api/v1/contracts":
            owner = body["x-cdip-contract"]["owner"]
            if owner not in self.registered:
                return self._json(403, {"detail": "owner not registered"})
            self.contracts.append({"name": body["x-cdip-contract"]["name"], "version": "1.0.0"})
            return self._json(201, {"name": body["x-cdip-contract"]["name"]})
        if path.endswith("/lifecycle"):
            mid = path.split("/")[-2]
            self.registered[mid]["state"] = body["target_state"]
            return self._json(200, {"id": mid, "state": body["target_state"]})
        return self._json(404, {"detail": "not found"})
