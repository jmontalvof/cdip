"""Health aggregation and fault isolation (in-process probes and real HTTP probes)."""

import asyncio
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from cdip_core.health import HealthAggregator, HttpProbe
from cdip_core.isolation import BreakerState, CircuitBreaker
from cdip_core.lifecycle import ModuleState
from cdip_core.manifest import ModuleManifest

from conftest import manifest_dict

IDS = [("M03", "document-repository"), ("M04", "document-intelligence"), ("M05", "vector-engine")]


def _add_running(registry, module_id, slug, **kw):
    registry.register(ModuleManifest.model_validate(manifest_dict(module_id, slug, **kw)), "self-registration")
    registry.transition(module_id, ModuleState.STARTING, "test")


def _settings(settings_factory, tmp_path, **kw):
    return settings_factory(tmp_path, **kw)


def _run(coro):
    return asyncio.run(coro)


def test_all_ok(registry, settings_factory, tmp_path):
    for mid, slug in IDS:
        _add_running(registry, mid, slug)

    async def probe(record, ctx):
        return "ok", "fine"

    report = _run(HealthAggregator(registry, _settings(settings_factory, tmp_path), probe).aggregate())
    assert report["status"] == "ok"
    assert {m["module_id"]: m["status"] for m in report["modules"]} == {"M03": "ok", "M04": "ok", "M05": "ok"}
    assert all(registry.get(mid).state is ModuleState.RUNNING for mid, _ in IDS)


def test_exception_and_timeout_are_isolated(registry, settings_factory, tmp_path):
    for mid, slug in IDS:
        _add_running(registry, mid, slug)

    async def probe(record, ctx):
        if record.manifest.id == "M03":
            raise RuntimeError("secret internal detail")
        if record.manifest.id == "M04":
            await asyncio.sleep(10)
        return "ok", "fine"

    settings = _settings(settings_factory, tmp_path, probe_timeout_s=0.3)
    started = time.perf_counter()
    report = _run(HealthAggregator(registry, settings, probe).aggregate())
    elapsed = time.perf_counter() - started

    by_id = {m["module_id"]: m for m in report["modules"]}
    assert by_id["M03"]["status"] == "down" and by_id["M03"]["detail"] == "probe error: RuntimeError"
    assert "secret" not in json.dumps(report)
    assert by_id["M04"]["status"] == "down" and "timeout" in by_id["M04"]["detail"]
    assert by_id["M05"]["status"] == "ok"
    assert report["status"] == "degraded" and report["core"]["status"] == "ok"
    assert elapsed < 1.5, f"aggregation must be bounded by the probe timeout, took {elapsed:.2f}s"
    assert registry.get("M05").state is ModuleState.RUNNING


def test_many_hanging_modules_are_probed_concurrently(registry, settings_factory, tmp_path):
    for mid, slug in IDS:
        _add_running(registry, mid, slug)

    async def probe(record, ctx):
        await asyncio.sleep(10)

    started = time.perf_counter()
    _run(HealthAggregator(registry, _settings(settings_factory, tmp_path, probe_timeout_s=0.4), probe).aggregate())
    assert time.perf_counter() - started < 1.2


def test_circuit_breaker_stops_probing_and_recovers(registry, settings_factory, tmp_path):
    _add_running(registry, "M03", "document-repository")
    now = [0.0]
    calls = []
    healthy = [False]

    async def probe(record, ctx):
        calls.append(record.manifest.id)
        return ("ok", "") if healthy[0] else ("down", "")

    settings = _settings(settings_factory, tmp_path, breaker_failure_threshold=2, breaker_reset_s=30)
    agg = HealthAggregator(registry, settings, probe, clock=lambda: now[0])
    for _ in range(2):
        _run(agg.aggregate(force=True))
    assert agg.breaker("M03").state is BreakerState.OPEN
    report = _run(agg.aggregate(force=True))
    assert len(calls) == 2, "an open breaker must not call the probe"
    assert report["modules"][0]["detail"] == "circuit open: probing suspended"
    now[0] = 31.0
    healthy[0] = True
    report = _run(agg.aggregate(force=True))
    assert len(calls) == 3 and report["modules"][0]["status"] == "ok"
    assert agg.breaker("M03").state is BreakerState.CLOSED


def test_breaker_unit():
    now = [0.0]
    cb = CircuitBreaker(3, 10, clock=lambda: now[0])
    for _ in range(3):
        assert cb.allow()
        cb.record_failure()
    assert cb.state is BreakerState.OPEN and not cb.allow()
    now[0] = 10
    assert cb.state is BreakerState.HALF_OPEN
    assert cb.allow() and not cb.allow(), "half-open allows exactly one trial"
    cb.record_failure()
    assert cb.state is BreakerState.OPEN


def test_core_not_running_means_overall_down(registry, settings_factory, tmp_path):
    registry.transition("M00", ModuleState.STOPPING, "test")

    async def probe(record, ctx):
        return "ok", ""

    report = _run(HealthAggregator(registry, _settings(settings_factory, tmp_path), probe).aggregate())
    assert report["status"] == "down" and report["core"]["status"] == "down"


def test_planned_modules_reported_as_not_deployed_never_ok(registry, settings_factory, tmp_path):
    async def probe(record, ctx):
        raise AssertionError("no module should be probed")

    report = _run(HealthAggregator(registry, _settings(settings_factory, tmp_path), probe).aggregate())
    assert report["modules"] == []
    assert [m["module_id"] for m in report["not_deployed"]] == ["M01", "M02", "M03", "M04", "M05", "M07", "M14"]  # CR-0007
    assert {m["status"] for m in report["not_deployed"]} == {"not_deployed"}


def test_registered_but_not_started_module_is_inactive(registry, settings_factory, tmp_path):
    registry.register(ModuleManifest.model_validate(manifest_dict()), "self-registration")

    async def probe(record, ctx):
        raise AssertionError("inactive modules are not probed")

    report = _run(HealthAggregator(registry, _settings(settings_factory, tmp_path), probe).aggregate())
    assert report["modules"][0]["status"] == "inactive" and report["status"] == "ok"


def test_cache_ttl(registry, settings_factory, tmp_path):
    _add_running(registry, "M03", "document-repository")
    calls = []

    async def probe(record, ctx):
        calls.append(1)
        return "ok", ""

    now = [0.0]
    agg = HealthAggregator(registry, _settings(settings_factory, tmp_path, health_cache_ttl_s=5), probe, clock=lambda: now[0])
    _run(agg.aggregate()); _run(agg.aggregate())
    assert len(calls) == 1
    now[0] = 6
    _run(agg.aggregate())
    assert len(calls) == 2


# ---------------------------------------------------------------- real HTTP probes
class _Handler(BaseHTTPRequestHandler):
    body: bytes = b""
    code: int = 200
    seen_headers: dict = {}

    def do_GET(self):  # noqa: N802
        type(self).seen_headers = dict(self.headers)
        self.send_response(self.code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):
        pass


@pytest.fixture
def http_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()


def _http_module(registry, port):
    data = manifest_dict()
    data["runtime"]["base_url"] = f"http://127.0.0.1:{port}"
    registry.register(ModuleManifest.model_validate(data), "self-registration")
    registry.transition("M03", ModuleState.STARTING, "test")
    return registry.get("M03")


@pytest.mark.parametrize("code,body,expected,detail", [
    (200, {"module_id": "M03", "status": "ok", "checked_at": "2026-12-02T21:00:00Z"}, "ok", "http 200"),
    (503, {"module_id": "M03", "status": "down", "checked_at": "2026-12-02T21:00:00Z"}, "down", "http 503"),
    (200, {"module_id": "M03", "status": "healthy"}, "degraded", "violates core.health-report"),
    (200, {"module_id": "M04", "status": "ok", "checked_at": "2026-12-02T21:00:00Z"}, "degraded", "module_id mismatch"),
    (500, {}, "down", "http 500"),
])
def test_http_probe_against_real_server(http_server, registry, contracts, settings_factory, tmp_path, code, body, expected, detail):
    _Handler.code, _Handler.body = code, json.dumps(body).encode()
    record = _http_module(registry, http_server.server_address[1])
    settings = _settings(settings_factory, tmp_path, probe_allowed_hosts=("127.0.0.1",))
    probe = HttpProbe(settings, contracts)
    result = _run(HealthAggregator(registry, settings, probe).check(record))
    assert result["status"] == expected and detail in result["detail"]


def test_http_probe_propagates_correlation(http_server, registry, contracts, settings_factory, tmp_path):
    from cdip_core.ids import context_from_headers

    _Handler.code = 200
    _Handler.body = json.dumps({"module_id": "M03", "status": "ok", "checked_at": "2026-12-02T21:00:00Z"}).encode()
    record = _http_module(registry, http_server.server_address[1])
    settings = _settings(settings_factory, tmp_path, probe_allowed_hosts=("127.0.0.1",))
    ctx = context_from_headers({"X-Correlation-ID": "corr-test-0001"}, "M00")
    _run(HealthAggregator(registry, settings, HttpProbe(settings, contracts)).check(record, ctx))
    assert _Handler.seen_headers.get("X-Correlation-ID") == "corr-test-0001"
    assert _Handler.seen_headers.get("X-Parent-Execution-ID") == ctx.execution_id


def test_http_probe_connection_refused_is_down(registry, contracts, settings_factory, tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # closed after the block: nothing listens there
    record = _http_module(registry, port)
    settings = _settings(settings_factory, tmp_path, probe_allowed_hosts=("127.0.0.1",))
    result = _run(HealthAggregator(registry, settings, HttpProbe(settings, contracts)).check(record))
    assert result["status"] == "down" and result["detail"].startswith("probe error: ")


def test_ssrf_guard_blocks_foreign_probe_targets(registry, contracts, settings_factory, tmp_path, http_server):
    _Handler.seen_headers = {}
    record = _http_module(registry, http_server.server_address[1])  # 127.0.0.1 but NOT allow-listed
    settings = _settings(settings_factory, tmp_path)
    result = _run(HealthAggregator(registry, settings, HttpProbe(settings, contracts)).check(record))
    assert result["status"] == "unknown" and "not the module's own CDIP service" in result["detail"]
    assert _Handler.seen_headers == {}, "no request may be sent to a non-allow-listed host"
