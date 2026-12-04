"""M02 end-to-end tests (Playwright, Chromium) against the DEPLOYED end-user portal.

Run only through scripts/m02_e2e.sh (ephemeral container on cdip-net). Phases (E2E_PHASE):
  planned    — M02 deployed but still 'planned' in M00's catalog (before CR-0004): M00 rejects it
  registered — after CR-0004: M02 registered and running in M00
  outage     — cdip-core deliberately stopped: the portal must stay up and say availability cannot be checked
Every assertion about availability compares the UI with the real API; nothing is hard-coded.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect, sync_playwright

BASE = os.environ.get("E2E_BASE_URL", "http://cdip-m02:8000")
CORE = os.environ.get("E2E_CORE_URL", "http://cdip-core:8000")
PHASE = os.environ.get("E2E_PHASE", "registered")
OUT = Path(os.environ.get("E2E_OUT", "/out"))
ALLOWED_ORIGIN = re.match(r"https?://[^/]+", BASE).group(0)

KEYS = ["new_conversation", "conversation_history", "query", "attach_pdf", "my_documents", "document_library",
        "document_viewer", "processing_progress", "search", "compare_documents", "research", "references", "my_reports"]
PAGES = ["new_conversation", "conversation_history", "my_documents", "document_library", "document_viewer",
         "processing_progress", "search", "compare_documents", "research", "references", "my_reports"]
ES_STATUS = {"AVAILABLE": "Disponible", "NOT_AVAILABLE": "No disponible todavía", "UNKNOWN": "Sin comprobar"}
INTERNAL = re.compile(r"\bM\d{2}\b|núcleo|módulo|catálogo|contrato|cdip-|Harness|Guardrails|salvaguardas|\bIAM\b|registr", re.I)
ENGLISH = re.compile(r"\b(New|Conversation|History|Documents|Library|Viewer|Search|Compare|Research|Reports|Send|Attach|"
                     r"Upload|Loading|available|unavailable|NOT_AVAILABLE|UNKNOWN|service_pending|integration_pending|"
                     r"security_restricted|platform_unreachable)\b")


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def page(browser):
    ctx = browser.new_context(viewport={"width": 1600, "height": 1000}, device_scale_factor=1)
    pg = ctx.new_page()
    pg.errors, pg.foreign = [], []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: m.type == "error" and pg.errors.append(m.text))
    pg.on("request", lambda r: not r.url.startswith(ALLOWED_ORIGIN) and not r.url.startswith("data:") and pg.foreign.append(r.url))
    pg.goto(BASE + "/#/conversacion")
    expect(pg.get_by_test_id("app")).not_to_have_attribute("data-tick", "0", timeout=15000)
    yield pg
    ctx.close()


def portal(page: Page) -> dict:
    return page.request.get(BASE + "/api/v1/portal").json()


def shot(page: Page, name: str, full: bool = False):
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / f"{PHASE}-{name}.png"), full_page=full)


def visible_text(page: Page) -> str:
    return page.locator("body").inner_text().replace("Cognitive Document Intelligence Platform", "")


# ---------------------------------------------------------------- shell
def test_brand_language_and_no_foreign_requests(page: Page):
    expect(page).to_have_title("CDIP — Asistente cognitivo")
    expect(page.locator("html")).to_have_attribute("lang", "es-ES")
    expect(page.get_by_test_id("brand-name")).to_have_text("Cognitive Document Intelligence Platform")
    expect(page.get_by_test_id("brand-acronym")).to_have_text("CDIP")
    expect(page.get_by_test_id("portal-title")).to_have_text("Asistente cognitivo")
    expect(page.get_by_test_id("access-chip")).to_contain_text("Acceso restringido")
    assert page.foreign == []
    assert [e for e in page.errors if "Failed to load resource" not in e] == []
    shot(page, "conversation-tech")


def test_every_function_shows_its_real_availability(page: Page):
    api = {f["key"]: f for f in portal(page)["features"]}
    assert sorted(api) == sorted(KEYS)
    for key in PAGES:
        page.get_by_test_id(f"nav-{key}").click()
        expect(page.get_by_test_id(f"view-{key}")).to_be_visible()
        box = page.get_by_test_id(f"view-{key}").get_by_test_id(f"availability-{key}")
        expect(box).to_have_attribute("data-status", api[key]["status"])
        expect(box).to_contain_text(ES_STATUS[api[key]["status"]])
        expect(page.get_by_test_id(f"nav-{key}")).to_have_attribute("data-status", api[key]["status"])
    page.get_by_test_id("nav-search").click()
    shot(page, "section-search")


def test_nothing_is_simulated_and_no_input_surface(page: Page):
    api = {f["key"]: f for f in portal(page)["features"]}
    composer = page.get_by_test_id("composer")
    if not api["query"]["available"]:
        expect(page.get_by_test_id("query-input")).to_be_disabled()
        expect(page.get_by_test_id("send")).to_be_disabled()
    if not api["attach_pdf"]["available"]:
        expect(page.get_by_test_id("attach-pdf")).to_be_disabled()
    expect(composer).to_be_visible()
    assert page.locator("input, form, iframe, [type=file]").count() == 0
    expect(page.get_by_test_id("conversation-body")).to_contain_text("Todavía no puedes iniciar conversaciones")
    # A disabled control cannot be used: typing is impossible and no request leaves the page.
    sent = []
    page.on("request", lambda r: r.method != "GET" and sent.append(r.url))
    page.get_by_test_id("send").click(force=True)
    page.get_by_test_id("attach-pdf").click(force=True)
    assert sent == []
    assert page.get_by_test_id("query-input").input_value() == ""


def test_visible_text_is_spanish_and_hides_internal_components(page: Page):
    for key in PAGES:
        page.get_by_test_id(f"nav-{key}").click()
        expect(page.get_by_test_id(f"view-{key}")).to_be_visible()
        text = visible_text(page)
        assert ENGLISH.findall(text) == [], (key, ENGLISH.findall(text))
        assert INTERNAL.findall(text) == [], (key, INTERNAL.findall(text))
    for path in ("/api/v1/portal", "/api/v1/config"):
        body = page.request.get(BASE + path).text()
        assert not re.search(r"\bM\d{2}\b|cdip-core|module|catalog|provider", body), path


def test_themes_switch_and_persist(page: Page):
    for theme in ("light", "dark", "tech"):
        page.get_by_test_id(f"theme-{theme}").click()
        expect(page.locator("html")).to_have_attribute("data-theme", theme)
        shot(page, f"conversation-{theme}")
    page.get_by_test_id("theme-light").click()
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    page.get_by_test_id("theme-tech").click()


def test_navigation_collapses_and_routes_are_addressable(page: Page):
    page.get_by_test_id("toggle-nav").click()
    expect(page.get_by_test_id("nav")).to_have_attribute("data-open", "false")
    shot(page, "nav-collapsed")
    page.get_by_test_id("toggle-nav").click()
    expect(page.get_by_test_id("nav")).to_have_attribute("data-open", "true")
    page.goto(BASE + "/#/informes")
    expect(page.get_by_test_id("view-my_reports")).to_be_visible()
    page.goto(BASE + "/#/../../etc/passwd")
    expect(page.get_by_test_id("view-new_conversation")).to_be_visible()


def test_side_panel_references_and_progress(page: Page):
    api = {f["key"]: f for f in portal(page)["features"]}
    for key in ("references", "processing_progress"):
        card = page.get_by_test_id(f"side-{key}")
        expect(card).to_be_visible()
        expect(card.get_by_test_id(f"availability-{key}")).to_have_attribute("data-status", api[key]["status"])


def test_portal_refreshes_availability_periodically(page: Page):
    tick = int(page.get_by_test_id("app").get_attribute("data-tick"))
    expect(page.get_by_test_id("app")).not_to_have_attribute("data-tick", str(tick), timeout=25000)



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
    pg.goto(BASE + "/#/conversacion")
    expect(pg.get_by_test_id("app")).to_be_visible(timeout=15000)
    pg.wait_for_timeout(2000)
    result = pg.evaluate(LAYOUT_JS)
    if width in (1440, 1024, 390):
        pg.screenshot(path=str(OUT / f"{PHASE}-conversation-{width}x{height}.png"))
    ctx.close()
    assert result["hscroll"] is False, (width, height)
    assert result["clipped"] == [], (width, height, result["clipped"])
    assert result["offscreen"] == [], (width, height, result["offscreen"])

# ---------------------------------------------------------------- phase-specific real states
@pytest.mark.skipif(PHASE == "outage", reason="M00 reachable phases only")
def test_phase_reachable(page: Page):
    body = portal(page)
    assert body["availability_checked"] is True and body["summary"]["available"] == 0
    safety = page.request.get(CORE + "/api/v1/integration/safety").json()  # CR-0007: follows M00's real mode
    assert body["security"] == {"uploads_allowed": False, "agent_execution_allowed": safety["agent_execution_allowed"]}
    expect(page.get_by_test_id("availability-chip")).to_have_attribute("data-state", "checked")
    expect(page.get_by_test_id("availability-chip")).to_contain_text("0 de 13 funciones disponibles")
    record = page.request.get(CORE + "/api/v1/modules/M02")
    if PHASE == "registered":
        assert record.status == 200 and record.json()["state"] == "running"
    else:
        assert record.status == 404  # planned: M00 rejects the registration


@pytest.mark.skipif(PHASE != "outage", reason="phase outage only")
def test_phase_outage(page: Page):
    body = portal(page)
    assert body["availability_checked"] is False and {f["status"] for f in body["features"]} == {"UNKNOWN"}
    expect(page.get_by_test_id("availability-chip")).to_have_attribute("data-state", "unreachable")
    expect(page.get_by_test_id("availability-new_conversation")).to_contain_text("No se ha podido comprobar")
    expect(page.get_by_test_id("query-input")).to_be_disabled()
    shot(page, "portal-m00-outage")
