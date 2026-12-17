"""M01 end-to-end tests (Playwright, Chromium) against the DEPLOYED containers.

Run only through scripts/m01_e2e.sh (ephemeral container on cdip-net). Phases (E2E_PHASE):
  planned    — M01 still 'planned' in M00's catalog (before CR-0001)
  registered — after CR-0001: M01 registered and healthy in M00
  outage     — cdip-core deliberately stopped: M01 must stay up and show M00 as ERROR
Every assertion about state compares the UI with the real API; nothing is hard-coded.
CR-0007 phase H: the panel requires an administrator session (M14); the runner signs in with the administrator.
"""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect, sync_playwright

BASE = os.environ.get("E2E_BASE_URL", "http://cdip-m01:8000")
PHASE = os.environ.get("E2E_PHASE", "planned")
OUT = Path(os.environ.get("E2E_OUT", "/out"))
ALLOWED_ORIGIN = re.match(r"https?://[^/]+", BASE).group(0)
ADMIN_PASSWORD_FILE = Path("/run/secrets/cdip_admin_initial_password")


def sign_in(pg: Page) -> None:
    pg.goto(BASE + "/#/")
    expect(pg.get_by_test_id("login")).to_be_visible(timeout=15000)
    pg.get_by_test_id("login-username").fill("admin")
    pg.get_by_test_id("login-password").fill(ADMIN_PASSWORD_FILE.read_text().strip())
    pg.get_by_test_id("login-submit").click()
    expect(pg.get_by_test_id("app")).to_be_visible(timeout=15000)


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def page(browser):
    ctx = browser.new_context(viewport={"width": 1680, "height": 1050}, device_scale_factor=1)
    pg = ctx.new_page()
    pg.errors, pg.foreign = [], []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: m.type == "error" and pg.errors.append(m.text))
    pg.on("request", lambda r: not r.url.startswith(ALLOWED_ORIGIN) and not r.url.startswith("data:") and pg.foreign.append(r.url))
    sign_in(pg)
    expect(pg.get_by_test_id("module-graph")).to_be_visible(timeout=15000)
    yield pg
    ctx.close()


def api(page: Page, path: str):
    return page.request.get(BASE + path).json()


def shot(page: Page, name: str, full: bool = True):
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / f"{PHASE}-{name}.png"), full_page=full)


# ---------------------------------------------------------------- shell
def test_brand_and_no_foreign_requests(page: Page):
    expect(page).to_have_title(re.compile("Cognitive Document Intelligence Platform"))
    expect(page.get_by_test_id("brand-name")).to_have_text("Cognitive Document Intelligence Platform")
    expect(page.get_by_test_id("brand-acronym")).to_have_text("CDIP")
    page.wait_for_timeout(1500)
    assert page.foreign == [], f"requests to non-CDIP origins: {page.foreign}"
    assert [e for e in page.errors if "Failed to load resource" not in e] == []
    headers = page.request.get(BASE + "/").headers
    assert "script-src 'self'" in headers["content-security-policy"]
    shot(page, "dashboard-tech")


def test_graph_has_one_node_per_catalog_module_matching_real_states(page: Page):
    page.wait_for_timeout(1200)
    ov = api(page, "/api/v1/overview")
    nodes = page.locator("[data-node]")
    expect(nodes).to_have_count(len(ov["modules"]))  # CR-0007: 8 modules
    assert len(ov["modules"]) == 8
    assert page.locator('[data-node="M00"]').count() == 1
    ui = {n.get_attribute("data-node"): n.get_attribute("data-status") for n in nodes.all()}
    assert ui == {m["id"]: m["visual_status"] for m in ov["modules"]}
    assert page.locator("[data-node] circle.node-circle").count() == 8


def test_indicators_never_invent_values(page: Page):
    ov = api(page, "/api/v1/overview")
    for ind in ov["indicators"]:
        card = page.get_by_test_id(f"indicator-{ind['key']}")
        expect(card).to_have_attribute("data-status", ind["status"])
        value = page.get_by_test_id(f"indicator-value-{ind['key']}")
        if ind["status"] == "AVAILABLE":
            expect(value).to_be_visible()
        else:
            expect(value).to_have_count(0)
            expect(card).to_contain_text(ES_INDICATOR[ind["status"]])  # CR-0003: Spanish label; data-status unchanged
    keys = {i["key"] for i in ov["indicators"]}
    assert {"documents_stored", "storage_used", "pages_processed", "chunks_indexed", "queries_total", "answer_latency",
            "guardrails", "active_sessions", "services_status", "host_memory", "host_disk", "host_load"} <= keys
    assert not keys & {"active_agents", "harness", "ai_evals", "platform_resources"}  # CR-0007: retired providers


def test_themes_switch_and_persist(page: Page):
    colors = {}
    for theme in ("light", "dark", "tech"):
        page.get_by_test_id(f"theme-{theme}").click()
        expect(page.locator("html")).to_have_attribute("data-theme", theme)
        colors[theme] = page.evaluate("getComputedStyle(document.body).backgroundColor")
        if theme != "tech":
            shot(page, f"dashboard-{theme}")
    assert len(set(colors.values())) == 3, colors
    page.get_by_test_id("theme-dark").click()
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.get_by_test_id("theme-tech").click()


def test_sidebar_navigation_and_module_detail(page: Page):
    sidebar = page.get_by_test_id("sidebar")
    expect(sidebar.locator('[data-testid^="menu-"]')).to_have_count(9)  # phase H: administration menu
    page.get_by_test_id("menu-servicios").click()
    expect(page.locator('[data-testid^="nav-M"]')).to_have_count(8)  # CR-0007
    ov = api(page, "/api/v1/overview")
    # CR-0007: the first module not yet implemented (UNKNOWN when M00 is unreachable); none once all 8 are implemented
    target = next((m for m in ov["modules"] if m["visual_status"] in ("NOT_IMPLEMENTED", "UNKNOWN")), None)
    if target is not None:
        page.get_by_test_id(f"nav-{target['id']}").click()
        expect(page.get_by_test_id("module-detail")).to_have_attribute("data-module", target["id"])
        expected = {"NOT_IMPLEMENTED": "No implementado", "UNKNOWN": "Sin datos"}[target["visual_status"]]
        expect(page.get_by_test_id("detail-status")).to_have_text(expected)
        if target["visual_status"] == "NOT_IMPLEMENTED":
            expect(page.get_by_test_id("not-implemented-note")).to_be_visible()
    if ov["core"]["reachable"]:
        page.get_by_test_id("menu-servicios").click()
        page.get_by_test_id("nav-M00").click()
        expect(page.get_by_test_id("lifecycle-history").locator("li").first).to_be_visible()
        shot(page, "module-detail-M00")
    page.get_by_test_id("menu-dashboard").click()
    expect(page.get_by_test_id("module-graph")).to_be_visible()
    page.get_by_test_id("toggle-sidebar").click()
    expect(sidebar).to_have_attribute("data-open", "false")
    page.get_by_test_id("toggle-sidebar").click()
    expect(sidebar).to_have_attribute("data-open", "true")


def test_graph_zoom_pan_and_fullscreen(page: Page):
    svg = page.locator("svg.graph-svg")
    level = page.get_by_test_id("zoom-level")
    expect(level).to_have_text("100%")
    page.get_by_test_id("zoom-in").click()
    expect(level).to_have_text("120%")
    page.get_by_test_id("zoom-out").click()
    page.get_by_test_id("zoom-out").click()
    expect(level).to_have_text("83%")
    page.get_by_test_id("zoom-reset").click()
    expect(level).to_have_text("100%")
    box = svg.bounding_box()
    page.mouse.move(box["x"] + box["width"] * 0.3, box["y"] + box["height"] * 0.3)
    page.mouse.wheel(0, -300)
    expect(level).not_to_have_text("100%")
    page.get_by_test_id("zoom-reset").click()
    tx0 = float(svg.get_attribute("data-tx"))
    page.mouse.move(box["x"] + 40, box["y"] + 40)
    page.mouse.down()
    page.mouse.move(box["x"] + 160, box["y"] + 110, steps=8)
    page.mouse.up()
    assert float(svg.get_attribute("data-tx")) > tx0 + 20
    svg.focus()
    page.keyboard.press("0")
    expect(level).to_have_text("100%")
    page.keyboard.press("+")
    expect(level).to_have_text("120%")
    page.keyboard.press("0")
    page.get_by_test_id("fullscreen").click()
    expect(page.get_by_test_id("module-graph")).to_have_attribute("data-fullscreen", "true")
    page.wait_for_timeout(400)
    shot(page, "graph-fullscreen", full=False)
    page.get_by_test_id("fullscreen").click()
    expect(page.get_by_test_id("module-graph")).to_have_attribute("data-fullscreen", "false")


def test_auto_refresh_interval_is_configurable_1_to_10s(page: Page):
    app = page.get_by_test_id("app")
    options = page.get_by_test_id("refresh-select").locator("option").all_inner_texts()
    assert options == [f"{s} s" for s in range(1, 11)]
    calls = []
    page.on("request", lambda r: "/api/v1/overview" in r.url and calls.append(time.monotonic()))
    page.get_by_test_id("refresh-select").select_option("1")
    expect(app).to_have_attribute("data-refresh", "1")
    calls.clear()
    page.wait_for_timeout(6200)  # phase H fix: a wider window absorbs one refresh skipped while the previous was in flight
    fast = len(calls)
    page.get_by_test_id("refresh-select").select_option("10")
    expect(app).to_have_attribute("data-refresh", "10")
    calls.clear()
    page.wait_for_timeout(5200)
    slow = len(calls)
    page.get_by_test_id("pause").click()
    expect(app).to_have_attribute("data-paused", "true")
    calls.clear()
    page.wait_for_timeout(2500)
    paused = len(calls)
    page.get_by_test_id("pause").click()
    page.get_by_test_id("refresh-select").select_option("5")
    assert 4 <= fast <= 8, f"1 s interval produced {fast} refreshes in 6.2 s"
    assert slow <= 1, f"10 s interval produced {slow} refreshes in 5.2 s"
    assert paused == 0
    page.reload()
    expect(page.get_by_test_id("refresh-select")).to_have_value("5")


def test_events_panel_and_module_table(page: Page):
    panel = page.get_by_test_id("events-panel")
    if panel.get_attribute("data-open") != "true":
        page.get_by_test_id("events-toggle").click()
    expect(panel).to_have_attribute("data-open", "true")
    expect(page.get_by_test_id("event").first).to_be_visible(timeout=10000)
    expect(page.get_by_test_id("events-module-table").locator("tbody tr")).to_have_count(8)  # CR-0007
    shot(page, "events-panel")
    page.get_by_test_id("events-toggle").click()
    expect(panel).to_have_attribute("data-open", "false")


def test_assistant_is_prepared_but_not_implemented(page: Page):
    page.get_by_test_id("assistant-open").click()
    drawer = page.get_by_test_id("assistant-drawer")
    m02 = next(m for m in api(page, "/api/v1/overview")["modules"] if m["id"] == "M02")
    expect(page.get_by_test_id("assistant-status")).to_have_attribute("data-status", m02["visual_status"])
    expect(page.get_by_test_id("assistant-status")).to_contain_text(ES_STATUS[m02["visual_status"]])
    link = page.get_by_test_id("assistant-portal-link")
    if m02["visual_status"] == "HEALTHY":  # CR-0003 part B: link only (no embedding, no proxy)
        expect(link).to_have_attribute("href", "http://localhost:17002")
        expect(link).to_have_attribute("target", "_blank")
        expect(link).to_have_attribute("rel", "noopener noreferrer")
    else:
        expect(link).to_have_count(0)
    assert drawer.locator("iframe").count() == 0
    assert drawer.locator("input, textarea, form, [type=file]").count() == 0
    shot(page, "assistant-drawer", full=False)
    page.get_by_test_id("assistant-close").click()
    expect(drawer).to_have_count(0)


# ---------------------------------------------------------------- administration (CR-0007, phase H)
@pytest.mark.skipif(PHASE == "outage", reason="needs every source")
def test_admin_views_show_real_metrics(page: Page):
    metrics = page.request.get(BASE + "/api/v2/admin/metrics").json()
    for mid in ("M03", "M04", "M05", "M07", "M14"):
        assert metrics["stats"][mid]["status"] == "ok", mid
    page.get_by_test_id("menu-almacenamiento").click()
    expect(page.get_by_test_id("storage-repository")).to_have_attribute("data-status", "ok")
    docs = metrics["stats"]["M03"]["data"]["documents"]["stored"]
    expect(page.get_by_test_id("storage-documents")).to_contain_text(str(docs))
    expect(page.get_by_test_id("host-disk")).to_be_visible()
    shot(page, "admin-storage")
    page.get_by_test_id("menu-procesamiento").click()
    expect(page.get_by_test_id("processing-extraction")).to_have_attribute("data-status", "ok")
    shot(page, "admin-processing")
    page.get_by_test_id("menu-ia").click()
    expect(page.get_by_test_id("ai-models").locator("li")).to_have_count(len(metrics["stats"]["M07"]["data"]["models"]))
    shot(page, "admin-ai")
    page.get_by_test_id("menu-monitorizacion").click()
    view = page.get_by_test_id("view-monitorizacion")
    expect(page.get_by_test_id("host-memory")).to_contain_text("%")
    expect(page.locator('[data-testid="process-row"][data-status="ok"]')).to_have_count(len(metrics["processes"]), timeout=15000)
    first = view.get_attribute("data-generated")
    expect(view).not_to_have_attribute("data-generated", first or "", timeout=15000)  # values refresh by themselves
    shot(page, "admin-monitoring")
    page.get_by_test_id("menu-servicios").click()
    expect(page.locator('[data-testid="service-row"]')).to_have_count(8)
    shot(page, "admin-services")


@pytest.mark.skipif(PHASE == "outage", reason="identity needed")
def test_file_settings_are_saved_audited_and_restored(page: Page):
    """CR-0009: the administrator changes a storage setting from the panel; the repository applies it; then restored."""
    before = page.request.get(BASE + "/api/v2/admin/storage").json()
    assert before["max_file_bytes"] is None and len(before["formats"]) == 10
    page.get_by_test_id("menu-almacenamiento").click()
    expect(page.get_by_test_id("files-max_file_bytes")).to_have_value("")  # no fixed limit
    try:
        page.get_by_test_id("files-max_file_bytes").fill("2048")
        page.get_by_test_id("files-save").click()
        expect(page.get_by_test_id("file-settings-message")).to_contain_text("Ajustes guardados")
        saved = page.request.get(BASE + "/api/v2/admin/storage").json()
        assert saved["max_file_bytes"] == 2048 * 1024 * 1024 and saved["revision"] == before["revision"] + 1
        shot(page, "admin-files")
    finally:
        page.get_by_test_id("files-max_file_bytes").fill("")
        page.get_by_test_id("files-save").click()
        expect(page.get_by_test_id("file-settings-message")).to_contain_text("Ajustes guardados")
    after = page.request.get(BASE + "/api/v2/admin/storage").json()
    assert after["max_file_bytes"] is None and after["storage_quota_bytes"] == before["storage_quota_bytes"]


@pytest.mark.skipif(PHASE == "outage", reason="identity needed")
def test_admin_users_and_audit(page: Page):
    page.get_by_test_id("menu-usuarios").click()
    expect(page.locator('[data-testid="user-row"][data-username="admin"]')).to_be_visible(timeout=15000)
    name = "e2e.panel.user"
    row = page.locator(f'[data-testid="user-row"][data-username="{name}"]')
    if row.count() == 0:
        page.get_by_test_id("new-username").fill(name)
        page.get_by_test_id("new-name").fill("Laboratorio panel")
        page.get_by_test_id("new-password").fill("Panel" + str(int(time.time())) + "x")
        page.get_by_test_id("new-submit").click()
        expect(page.get_by_test_id("users-msg")).to_contain_text("Usuario creado")
    expect(row).to_be_visible()
    before = row.get_by_test_id("user-state").inner_text()
    row.get_by_test_id("user-toggle").click()
    expect(row.get_by_test_id("user-state")).not_to_have_text(before, timeout=10000)
    if row.get_by_test_id("user-state").inner_text() != "Desactivado":
        row.get_by_test_id("user-toggle").click()
        expect(row.get_by_test_id("user-state")).to_have_text("Desactivado")  # the lab user is left disabled
    shot(page, "admin-users")
    page.get_by_test_id("menu-auditoria").click()
    expect(page.locator('[data-testid="audit-row"][data-action="auth.login"]').first).to_be_visible(timeout=15000)
    expect(page.locator('[data-testid="audit-row"][data-action="user.updated"]').first).to_be_visible()
    shot(page, "admin-audit")


MENU_VIEWS = {"menu-dashboard": "module-graph", "menu-servicios": "view-servicios", "menu-almacenamiento": "view-almacenamiento",
              "menu-procesamiento": "view-procesamiento", "menu-ia": "view-ia", "menu-usuarios": "view-usuarios",
              "menu-monitorizacion": "view-monitorizacion", "menu-auditoria": "view-auditoria", "menu-configuracion": "view-configuracion"}


@pytest.mark.skipif(PHASE == "outage", reason="needs every source")
def test_every_menu_entry_shows_real_content(page: Page):
    for menu, view in MENU_VIEWS.items():
        page.get_by_test_id(menu).click()
        target = page.get_by_test_id(view)
        expect(target).to_be_visible(timeout=15000)
        expect(target).not_to_contain_text("Cargando", timeout=15000)
        assert len(target.inner_text().strip()) > 80, menu  # never an empty screen
        assert target.bounding_box()["height"] > 120, menu


def test_events_panel_never_covers_the_module_graph(page: Page):
    page.get_by_test_id("menu-dashboard").click()
    page.evaluate("document.querySelector('.content').scrollTop = 0")
    panel = page.get_by_test_id("events-panel")
    if panel.get_attribute("data-open") != "true":
        page.get_by_test_id("events-toggle").click()
    expect(panel).to_have_attribute("data-open", "true")
    page.wait_for_timeout(500)
    graph = page.locator("svg.graph-svg").bounding_box()
    events = panel.bounding_box()
    shot(page, "graph-with-events-open", full=False)
    assert graph["y"] + graph["height"] <= events["y"] + 1, (graph, events)  # the whole graph stays above the panel
    page.get_by_test_id("events-toggle").click()


@pytest.mark.skipif(PHASE == "outage", reason="AI engine needed")
def test_ai_engine_provider_configuration_real(page: Page):
    page.get_by_test_id("menu-ia").click()
    cfg = page.get_by_test_id("ai-config")
    expect(cfg).to_have_attribute("data-provider", "ollama", timeout=20000)  # local Ollama is the default
    expect(page.get_by_test_id("ai-provider")).to_have_value("ollama")
    # available models (chat models only: the embedding model of M05 is never offered)
    page.get_by_test_id("ai-list-models").click()
    expect(page.get_by_test_id("ai-models-msg")).to_contain_text("modelos disponibles", timeout=60000)
    assert "bge-m3" not in page.get_by_test_id("ai-models-msg").inner_text()
    # real connection test with latency
    page.get_by_test_id("ai-test").click()
    res = page.get_by_test_id("ai-test-result")
    expect(res).to_have_attribute("data-status", "ok", timeout=600000)
    expect(page.locator('[data-testid="ai-latency-row"][data-ok="true"]')).to_have_count(2)
    assert all(re.match(r"^\d+ ms$", x) for x in page.get_by_test_id("ai-latency-ms").all_inner_texts())
    shot(page, "ai-test-ok")
    # hot switch WITHOUT restart: both roles on the fast model, then restore the previous configuration
    before = page.request.get(BASE + "/api/v2/admin/ai/config").json()["active"]
    page.get_by_test_id("ai-precise").fill("qwen2.5:1.5b")
    page.get_by_test_id("ai-activate").click()
    expect(page.get_by_test_id("ai-msg")).to_contain_text("activada sin reiniciar", timeout=600000)
    expect(page.get_by_test_id("ai-active")).to_contain_text("preciso qwen2.5:1.5b")
    after = page.request.get(BASE + "/api/v2/admin/ai/config").json()["active"]
    assert after["id"] != before["id"] and after["precise_model"] == "qwen2.5:1.5b"
    started_rag = page.request.get(BASE + "/api/v2/admin/metrics").json()["processes"]["M07"]["uptime_s"]
    assert started_rag and started_rag > 30  # M07 was not restarted by the switch
    shot(page, "ai-activated")
    page.once("dialog", lambda d: d.accept())
    page.get_by_test_id("ai-rollback").click()
    expect(page.get_by_test_id("ai-msg")).to_contain_text("restaurada", timeout=600000)
    restored = page.request.get(BASE + "/api/v2/admin/ai/config").json()["active"]
    assert restored["id"] == before["id"] and restored["precise_model"] == before["precise_model"]
    hist = page.locator('[data-testid="ai-history-row"]')
    expect(hist.first).to_be_visible()
    assert page.locator('[data-testid="ai-history-row"][data-status="active"]').count() == 1
    # external provider without credentials: never simulated, explicit confirmation required
    page.get_by_test_id("ai-provider").select_option("openai")
    page.get_by_test_id("ai-precise").fill("gpt-4o")
    page.get_by_test_id("ai-fast").fill("gpt-4o-mini")
    page.get_by_test_id("ai-test").click()
    expect(page.get_by_test_id("ai-test-result")).to_have_attribute("data-status", "pending_validation", timeout=60000)
    expect(page.get_by_test_id("ai-test-result")).to_contain_text("pendiente de validación")
    expect(page.get_by_test_id("ai-external-warning")).to_be_visible()
    expect(page.get_by_test_id("ai-activate")).to_be_disabled()
    page.get_by_test_id("ai-confirm-external").check()
    page.get_by_test_id("ai-activate").click()
    expect(page.get_by_test_id("ai-msg")).to_contain_text("Se mantiene la configuración anterior", timeout=60000)
    assert page.request.get(BASE + "/api/v2/admin/ai/config").json()["active"]["provider"] == "ollama"
    shot(page, "ai-external-pending")
    audit = page.request.get(BASE + "/api/v2/admin/audit?limit=50").json()["items"]
    assert {"llm.config.activate", "llm.config.rollback", "llm.config.test"} <= {a["action"] for a in audit}


def test_admin_api_is_closed_without_session(browser):
    ctx = browser.new_context()
    r = ctx.request
    assert r.get(BASE + "/api/v2/admin/metrics").status == 401
    assert r.get(BASE + "/api/v2/admin/users").status == 401
    assert r.post(BASE + "/api/v2/admin/users", data={"username": "x"}).status == 403  # CSRF before anything else
    assert r.post(BASE + "/api/v2/session/login", data={"username": "admin", "password": "mala-clave-1"},
                  headers={"X-CDIP-Request": "1"}).status == 401
    ctx.close()


# ---------------------------------------------------------------- CR-0007: visible text in Spanish (es-ES)
ES_STATUS = {"HEALTHY": "Operativo", "PROCESSING": "En procesamiento", "DEGRADED": "Degradado", "ERROR": "Error",
             "NOT_IMPLEMENTED": "No implementado", "UNKNOWN": "Sin datos"}
ES_INDICATOR = {"NOT_IMPLEMENTED": "No implementado", "UNAVAILABLE": "No disponible"}
ENGLISH = re.compile(r"\b(Core|Dashboard|Assistant|Repository|Engine|Harness|Guardrails|Gateway|Observability|Evals|"
                     r"Viewer|Reports|HEALTHY|NOT_IMPLEMENTED|UNAVAILABLE|FAIL_CLOSED|running|starting|registered|"
                     r"planned|implemented|healthy|deny|untrusted|health ok|registered via)\b")


def visible_english(page: Page) -> list[str]:
    text = page.locator("body").inner_text().replace("Cognitive Document Intelligence Platform", "")
    return sorted({m.group(0) for m in ENGLISH.finditer(text)})


def test_visible_text_is_spanish_with_real_data(page: Page):
    expect(page.locator("html")).to_have_attribute("lang", "es-ES")
    page.get_by_test_id("events-toggle").click()
    expect(page.get_by_test_id("events-panel")).to_have_attribute("data-open", "true")
    assert visible_english(page) == []
    if api(page, "/api/v1/overview")["core"]["reachable"]:
        for mid in ("M00", "M01"):
            page.get_by_test_id("menu-servicios").click()
            page.get_by_test_id(f"nav-{mid}").click()
            expect(page.get_by_test_id("module-detail")).to_have_attribute("data-module", mid)
            expect(page.get_by_test_id("lifecycle-history").locator("li").first).to_be_visible(timeout=10000)
            assert visible_english(page) == [], mid
            shot(page, f"detail-{mid}-es")
    page.get_by_test_id("menu-dashboard").click()
    page.get_by_test_id("events-toggle").click()



# ---------------------------------------------------------------- responsive layout (no clipped or off-screen text)
LAYOUT_JS = """() => {
  const de = document.documentElement, out = {hscroll: de.scrollWidth > de.clientWidth + 1, clipped: [], offscreen: []};
  for (const el of document.querySelectorAll('body *')) {
    const cs = getComputedStyle(el), r = el.getBoundingClientRect();
    if (cs.display === 'none' || cs.visibility === 'hidden' || !r.width || !r.height || el.closest('.sr-only')) continue;
    if (![...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
    if (el.tagName !== 'TEXTAREA' && cs.overflowX !== 'visible' && el.scrollWidth > el.clientWidth + 1) out.clipped.push(el.textContent.trim());
    if (r.right > de.clientWidth + 1) out.offscreen.push(el.textContent.trim());
  }
  return out; }"""
VIEWPORTS = [(1920, 1080), (1440, 900), (1280, 800), (1024, 768), (768, 1024), (390, 844)]


@pytest.mark.parametrize("width,height", VIEWPORTS)
def test_layout_adapts_without_clipped_text(browser, width, height):
    ctx = browser.new_context(viewport={"width": width, "height": height})
    pg = ctx.new_page()
    sign_in(pg)
    pg.wait_for_timeout(2000)
    result = pg.evaluate(LAYOUT_JS)
    if width in (1440, 1024, 390):
        pg.screenshot(path=str(OUT / f"{PHASE}-dashboard-{width}x{height}.png"))
    ctx.close()
    assert result["hscroll"] is False, (width, height)
    assert result["clipped"] == [], (width, height, result["clipped"])
    assert result["offscreen"] == [], (width, height, result["offscreen"])

# ---------------------------------------------------------------- phase-specific real states
@pytest.mark.skipif(PHASE != "planned", reason="phase planned only")
def test_phase_planned(page: Page):
    ov = api(page, "/api/v1/overview")
    assert ov["core"]["reachable"] and ov["registration"]["status"] == "rejected"
    expect(page.locator('[data-node="M00"]')).to_have_attribute("data-status", "HEALTHY")
    expect(page.locator('[data-node="M01"]')).to_have_attribute("data-status", "NOT_IMPLEMENTED")
    expect(page.get_by_test_id("safety-mode")).to_have_text("Bloqueo preventivo")
    expect(page.get_by_test_id("safety-mode")).to_have_attribute("data-value", "fail_closed")


@pytest.mark.skipif(PHASE != "registered", reason="phase registered only")
def test_phase_registered(page: Page):
    ov = api(page, "/api/v1/overview")
    assert ov["registration"]["status"] == "registered"
    expect(page.locator('[data-node="M00"]')).to_have_attribute("data-status", "HEALTHY")
    expect(page.locator('[data-node="M01"]')).to_have_attribute("data-status", "HEALTHY", timeout=20000)
    # Derived from the real catalog (CR-0004 activated M02): planned -> NOT_IMPLEMENTED, implemented -> HEALTHY.
    for m in ov["modules"][2:]:
        expected = "NOT_IMPLEMENTED" if m["catalog_status"] == "planned" else "HEALTHY"
        expect(page.locator(f'[data-node="{m["id"]}"]')).to_have_attribute("data-status", expected, timeout=20000)
    # CR-0007: the mode follows M00's real safety status ("enforced" once M07 and M14 are running)
    mode = ov["safety"]["mode"]
    expect(page.get_by_test_id("safety-mode")).to_have_text({"fail_closed": "Bloqueo preventivo", "enforced": "Controles aplicados"}[mode])
    expect(page.get_by_test_id("safety-mode")).to_have_attribute("data-value", mode)
    expect(page.get_by_test_id("registration-status")).to_have_text("Registrado")
    expect(page.get_by_test_id("registration-status")).to_have_attribute("data-value", "registered")
    shot(page, "dashboard-registered")


@pytest.mark.skipif(PHASE != "outage", reason="phase outage only")
def test_phase_outage(page: Page):
    deadline = time.time() + 40  # CR-0005: unreachable only after 2 consecutive failures
    while api(page, "/api/v1/overview")["core"]["reachable"] and time.time() < deadline:
        time.sleep(2)
    assert api(page, "/api/v1/overview")["core"]["reachable"] is False
    expect(page.locator('[data-node="M00"]')).to_have_attribute("data-status", "ERROR", timeout=15000)
    for mid in ("M01", "M02", "M03", "M04", "M05", "M07", "M14"):
        expect(page.locator(f'[data-node="{mid}"]')).to_have_attribute("data-status", "UNKNOWN")
    expect(page.get_by_test_id("core-link")).to_contain_text("Núcleo no disponible")
    for key in ("guardrails", "services_status"):
        expect(page.get_by_test_id(f"indicator-{key}")).to_have_attribute("data-status", "UNAVAILABLE")
    assert page.request.get(BASE + "/health/live").status == 200
    shot(page, "dashboard-m00-outage")
