"""In-memory fake of the M00 HTTP API v1 for M02 unit tests (no import of M00 or M01 code).

Shapes follow M00's documented public API. Platform tests (tests/platform/test_m02_integration.py) use the REAL M00.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

NAMES = ["Core", "Dashboard", "Cognitive Assistant", "Document Repository", "Document Intelligence", "Vector Engine",
         "Semantic Search", "Cognitive RAG", "Knowledge Graph", "Agent Harness", "Guardrails Engine", "LLM Gateway",
         "Agent Monitor & Observability", "AI Evals", "Security & IAM", "Reports", "PDF Viewer"]


class FakeCore:
    def __init__(self, m02_status: str = "implemented", token: str | None = None):
        self.up = True
        self.token = token
        self.catalog = [{"id": f"M{i:02d}", "name": n,
                         "status": m02_status if i == 2 else ("implemented" if i < 2 else "planned")}
                        for i, n in enumerate(NAMES)]
        self.registered: dict[str, dict[str, Any]] = {"M00": {"state": "running"}, "M01": {"state": "running"}}
        self.health: dict[str, str] = {}
        self.agents_allowed = False
        self.requests: list[httpx.Request] = []
        self.contracts: list[str] = []

    def run(self, *ids: str, health: str = "ok") -> None:
        """Pretend these modules are registered, running and with the given health."""
        for mid in ids:
            self.registered[mid] = {"state": "running"}
            self.health[mid] = health

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def _json(self, status: int, body: Any) -> httpx.Response:
        return httpx.Response(status, content=json.dumps(body).encode(), headers={"content-type": "application/json"})

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not self.up:
            raise httpx.ConnectError("connection refused", request=request)
        path = request.url.path
        if request.method == "POST":
            return self._post(request, path)
        if path == "/api/v1/modules":
            return self._json(200, {"modules": [{"id": k, "state": v["state"]} for k, v in sorted(self.registered.items())]})
        if path.startswith("/api/v1/modules/"):
            mid = path.rsplit("/", 1)[1]
            if mid not in self.registered:
                return self._json(404, {"detail": "not registered"})
            rec = self.registered[mid]
            return self._json(200, {"id": mid, "state": rec["state"], "history": [], "manifest": rec.get("manifest")})
        if path == "/api/v1/health/aggregate":
            mods = [{"module_id": k, "status": self.health.get(k, "ok"), "state": v["state"]}
                    for k, v in sorted(self.registered.items()) if k != "M00"]
            return self._json(200, {"status": "ok", "core": {"module_id": "M00", "status": "ok", "state": "running"},
                                    "modules": mods, "summary": {"registered": len(self.registered)}})
        if path == "/api/v1/integration/safety":
            return self._json(200, {"mode": "enforced" if self.agents_allowed else "fail_closed",
                                    "agent_execution_allowed": self.agents_allowed, "default_policy_decision": "deny",
                                    "retrieved_content_trust": "untrusted", "providers": {}})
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
            self.registered[body["id"]] = {"state": "registered", "manifest": body}
            return self._json(201, {"id": body["id"], "state": "registered"})
        if path == "/api/v1/contracts":
            if body["x-cdip-contract"]["owner"] not in self.registered:
                return self._json(403, {"detail": "owner not registered"})
            self.contracts.append(body["x-cdip-contract"]["name"])
            return self._json(201, {})
        if path.endswith("/lifecycle"):
            self.registered[path.split("/")[-2]]["state"] = body["target_state"]
            return self._json(200, {})
        return self._json(404, {"detail": "not found"})
