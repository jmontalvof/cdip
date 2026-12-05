"""M02 end-to-end tests in a REAL browser (Playwright, Chromium) against the DEPLOYED platform (CR-0007, phase G).

Run only through scripts/m02_e2e.sh (ephemeral container on cdip-net). Phases (E2E_PHASE):
  portal — full user journey on the real chain M14 → M03 → M04 → M05 → M07 (+ local model) and the PDF editor
  outage — cdip-core deliberately stopped: the portal keeps working for signed-in users (fault isolation)
Only synthetic laboratory PDFs are used; the documents created are deleted at the end. No mocks.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect, sync_playwright

BASE = os.environ.get("E2E_BASE_URL", "http://cdip-m02:8000")
CORE = os.environ.get("E2E_CORE_URL", "http://cdip-core:8000")
PHASE = os.environ.get("E2E_PHASE", "portal")
OUT = Path(os.environ.get("E2E_OUT", "/out"))
SECRETS = Path("/run/secrets")

CHAT_MODEL = os.environ.get("E2E_CHAT_MODEL", "qwen2.5:7b")  # default "Preciso" mode: cites sources and extracts reliably
ORIGIN = re.match(r"https?://[^/]+", BASE).group(0)
TAG = secrets.token_hex(3)
EVIDENCE: dict = {"phase": PHASE, "tag": TAG, "steps": []}
INTERNAL = re.compile(r"\bM\d{2}\b|núcleo|módulo|catálogo|contrato de API|cdip-|Harness|Guardrails|\bIAM\b|pgvector|ollama|"
                      r"qwen|bge-m3|pikepdf|pdfium|asyncpg|Traceback", re.I)
ENGLISH = re.compile(r"\b(New conversation|History|My documents|Upload|Viewer|Versions|Compare|Reports|Settings|Send|Loading|"
                     r"Login|Password|Logout|Error)\b")
MENU = ["Nueva conversación", "Historial", "Mis documentos", "Cargar PDF", "Visor PDF", "Editor PDF", "Versiones",
        "Comparar documentos", "Informes", "Configuración"]


def pdf(pages: list[list[str]]) -> bytes:
    """Minimal valid PDF (Helvetica, WinAnsi), one text line per entry. Synthetic laboratory content."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    kids = []
    for lines in pages:
        ops = ["BT", "/F1 12 Tf", "72 770 Td", "16 TL"]
        for ln in lines:
            ops.append(f"({ln}) Tj T*")
        ops.append("ET")
        stream = "\n".join(ops).encode("cp1252")
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents {len(objs)} 0 R >>")
        kids.append(len(objs))
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>"
    out, offsets = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"), []
    for i, o in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + (o if isinstance(o, bytes) else o.encode("latin-1")) + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R /Info << /Title (Laboratorio {TAG}) >> >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


DOCS = {
    f"normativa-{TAG}.pdf": pdf([[f"Normativa de archivo {TAG}", "Los contratos firmados se conservan durante diez anos desde su firma."],
                                 ["Las facturas emitidas se conservan durante seis anos en el archivo central."],
                                 ["Los soportes en papel se destruyen con trituradora de corte cruzado."]]),
    f"procedimiento-{TAG}.pdf": pdf([[f"Procedimiento de compras {TAG}", "Toda compra superior a cinco mil euros requiere tres ofertas."],
                                     ["El plazo de pago a proveedores es de treinta dias."]]),
}


def step(name: str, **data) -> None:
    EVIDENCE["steps"].append({"step": name, "at": time.strftime("%H:%M:%S"), **data})


def shot(page: Page, name: str, full: bool = False) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / f"{PHASE}-{name}.png"), full_page=full)


def visible_text(page: Page) -> str:
    return page.locator("body").inner_text().replace("Cognitive Document Intelligence Platform", "")


# ------------------------------------------------------------------ fixtures
@pytest.fixture(scope="session")
def pw():
    with sync_playwright() as p:
        yield p


@pytest.fixture(scope="session")
def browser(pw):
    b = pw.chromium.launch()
    yield b
    b.close()


@pytest.fixture(scope="session", autouse=True)
def evidence():
    yield
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"m02-e2e-{PHASE}-evidence.json").write_text(json.dumps(EVIDENCE, indent=1, ensure_ascii=False))


@pytest.fixture(scope="session")
def users(pw) -> dict:
    """Two laboratory users created through the identity service with the administrator (real M14)."""
    api = pw.request.new_context()
    iam = api.get(f"{CORE}/api/v1/modules/M14").json()["manifest"]["runtime"]["base_url"].rstrip("/")
    svc = {"Authorization": f"Bearer {(SECRETS / 'cdip_service_token_m02').read_text().strip()}"}
    admin = api.post(f"{iam}/api/v1/auth/login", headers=svc, data={
        "username": "admin", "password": (SECRETS / "cdip_admin_initial_password").read_text().strip(), "client": "e2e-m02"}).json()["token"]
    ah = {"Authorization": f"Bearer {admin}"}
    existing = {u["username"]: u for u in api.get(f"{iam}/api/v1/users", headers=ah).json()["items"]}
    out = {}
    for name in ("e2e.portal.a", "e2e.portal.b"):
        pw_ = "Lab" + secrets.token_urlsafe(12) + "7"
        if name in existing:
            assert api.patch(f"{iam}/api/v1/users/{existing[name]['id']}", headers=ah, data={"password": pw_, "active": True}).ok
        else:
            assert api.post(f"{iam}/api/v1/users", headers=ah, data={"username": name, "display_name": f"Laboratorio {name[-1].upper()}",
                                                                     "role": "USUARIO", "password": pw_}).status == 201
        out[name] = pw_
    api.dispose()
    return out


def new_page(browser, viewport=(1600, 1000)) -> Page:
    ctx = browser.new_context(viewport={"width": viewport[0], "height": viewport[1]}, accept_downloads=True)
    pg = ctx.new_page()
    pg.errors, pg.foreign = [], []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("request", lambda r: not r.url.startswith((ORIGIN, "data:", "blob:")) and pg.foreign.append(r.url))
    return pg


def sign_in(page: Page, user: str, password: str) -> None:
    page.goto(BASE + "/")
    expect(page.get_by_test_id("login")).to_be_visible(timeout=15000)
    page.get_by_test_id("login-username").fill(user)
    page.get_by_test_id("login-password").fill(password)
    page.get_by_test_id("login-submit").click()
    expect(page.get_by_test_id("app")).to_be_visible(timeout=15000)


@pytest.fixture(scope="session")
def state() -> dict:
    return {}


@pytest.fixture(scope="module")
def page_a(browser, users):
    pg = new_page(browser)
    sign_in(pg, "e2e.portal.a", users["e2e.portal.a"])
    yield pg
    pg.context.close()


def wait_ready(page: Page, doc_id: str, version: int, timeout_s: int = 420) -> dict:
    deadline = time.time() + timeout_s
    last = {}
    while time.time() < deadline:
        r = page.request.get(f"{BASE}/api/v2/documents/{doc_id}/processing")
        last = r.json() if r.ok else {}
        if last.get("status") == "ready" and last.get("searchable_version") == version:
            return last
        assert last.get("status") != "error", last
        time.sleep(3)
    raise AssertionError(f"document {doc_id} v{version} not ready: {last}")


# ================================================================== phase: portal
pytestmark_portal = pytest.mark.skipif(PHASE != "portal", reason="portal phase only")


@pytestmark_portal
def test_01_login_is_spanish_secure_and_rejects_bad_credentials(browser, users):
    pg = new_page(browser)
    pg.goto(BASE + "/")
    expect(pg.get_by_test_id("login")).to_be_visible(timeout=15000)
    text = visible_text(pg)
    assert "Iniciar sesión" in text and not INTERNAL.search(text) and not ENGLISH.search(text)
    pg.get_by_test_id("login-username").fill("e2e.portal.a")
    pg.get_by_test_id("login-password").fill("contraseña-incorrecta-1")
    pg.get_by_test_id("login-submit").click()
    expect(pg.get_by_test_id("login-error")).to_be_visible()
    assert pg.context.cookies() == []
    # the API refuses everything without a session
    assert pg.request.get(BASE + "/api/v2/files/documents").status == 401
    sign_in(pg, "e2e.portal.a", users["e2e.portal.a"])
    cookie = next(c for c in pg.context.cookies() if c["name"] == "cdip_session")
    assert cookie["httpOnly"] and cookie["sameSite"] == "Strict"
    assert pg.evaluate("document.cookie") == ""  # the token is not reachable from JavaScript
    # CSRF: state-changing requests without the portal header are refused
    assert pg.request.post(BASE + "/api/v2/assistant/conversations", data={"title": "x"}).status == 403
    shot(pg, "01-login-ok")
    step("login", cookie_http_only=cookie["httpOnly"], same_site=cookie["sameSite"])
    pg.context.close()


@pytestmark_portal
def test_02_menu_language_and_no_foreign_requests(page_a):
    page_a.goto(BASE + "/#/chat")
    nav = page_a.get_by_test_id("nav")
    for label in MENU:
        expect(nav).to_contain_text(label)
    text = visible_text(page_a)
    assert not INTERNAL.search(text), INTERNAL.search(text)
    assert not ENGLISH.search(text), ENGLISH.search(text)
    assert page_a.foreign == []
    shot(page_a, "02-chat-empty")


@pytestmark_portal
def test_03_multi_upload_with_progress_until_processed(page_a, state, tmp_path_factory):
    # start clean: remove what the laboratory user may have left from an interrupted run (only this user's data)
    for doc in page_a.request.get(BASE + "/api/v2/files/documents?limit=100").json()["items"]:
        page_a.request.delete(f"{BASE}/api/v2/files/documents/{doc['id']}", headers={"X-CDIP-Request": "1"})
    for c in page_a.request.get(BASE + "/api/v2/assistant/conversations").json()["items"]:
        page_a.request.delete(f"{BASE}/api/v2/assistant/conversations/{c['id']}", headers={"X-CDIP-Request": "1"})
    d = tmp_path_factory.mktemp("pdfs")
    files = []
    for name, data in DOCS.items():
        (d / name).write_bytes(data)
        files.append(str(d / name))
    (d / "no-es-pdf.txt").write_text("hola")
    page_a.goto(BASE + "/#/cargar")
    page_a.get_by_test_id("upload-input").set_input_files(files + [str(d / "no-es-pdf.txt")])
    expect(page_a.get_by_test_id("upload-error")).to_have_count(1)  # the text file is refused in the browser
    expect(page_a.locator('[data-testid="upload-item"][data-state="done"]')).to_have_count(2, timeout=60000)
    docs = page_a.request.get(BASE + "/api/v2/files/documents?limit=100").json()["items"]
    state["docs"] = {d_["current"]["original_filename"]: d_["id"] for d_ in docs if TAG in d_["current"]["original_filename"]}
    assert len(state["docs"]) == 2
    t0 = time.time()
    for doc in state["docs"].values():
        wait_ready(page_a, doc, 1)
    expect(page_a.locator('[data-testid="upload-item"] [data-testid="processing-status"][data-status="ready"]')).to_have_count(2, timeout=30000)
    shot(page_a, "03-upload-processed")
    step("upload", documents=len(state["docs"]), processing_s=round(time.time() - t0, 1))


@pytestmark_portal
def test_04_documents_list_viewer_and_download(page_a, state):
    norm = state["docs"][f"normativa-{TAG}.pdf"]
    page_a.goto(BASE + "/#/documentos")
    row = page_a.locator(f'[data-testid="doc-row"][data-doc-id="{norm}"]')
    expect(row).to_be_visible(timeout=15000)
    expect(row.get_by_test_id("processing-status")).to_have_attribute("data-status", "ready", timeout=30000)
    with page_a.expect_download() as dl:
        row.get_by_test_id("doc-download").click()
    assert Path(dl.value.path()).read_bytes() == DOCS[f"normativa-{TAG}.pdf"]  # byte-identical download
    row.get_by_test_id("doc-view").click()
    expect(page_a.get_by_test_id("pdf-page")).to_have_attribute("data-ready", "true", timeout=30000)
    expect(page_a.get_by_test_id("pdf-page-text")).to_contain_text("diez anos")
    page_a.get_by_test_id("viewer-next").click()
    expect(page_a.get_by_test_id("pdf-page-text")).to_contain_text("facturas")
    shot(page_a, "04-viewer")
    step("viewer_download", byte_identical=True)


@pytestmark_portal
def test_05_chat_answer_with_citation_that_opens_the_page(page_a, state):
    norm = state["docs"][f"normativa-{TAG}.pdf"]
    page_a.goto(BASE + f"/#/chat?docs={norm}")
    expect(page_a.get_by_test_id("chat-model").locator("option")).not_to_have_count(0, timeout=15000)
    page_a.get_by_test_id("chat-model").select_option(CHAT_MODEL)
    page_a.get_by_test_id("chat-input").fill("¿Durante cuánto tiempo se conservan las facturas emitidas?")
    t0 = time.time()
    page_a.get_by_test_id("chat-send").click()
    expect(page_a.get_by_test_id("message-streaming")).to_be_visible(timeout=15000)
    answer = page_a.get_by_test_id("message-assistant").last
    expect(answer).to_be_visible(timeout=600000)
    expect(answer.get_by_test_id("citation-source").first).to_be_visible()
    text = answer.inner_text()
    assert "seis" in text.lower() or "6" in text, text
    shot(page_a, "05-chat-answer")
    step("chat", seconds=round(time.time() - t0, 1), answer=text[:300])
    source = answer.get_by_test_id("citation-source").first
    href = source.get_attribute("href")
    assert href.startswith(f"#/visor/{norm}?")
    source.click()
    expect(page_a.get_by_test_id("view-visor")).to_have_attribute("data-doc-id", norm)
    expect(page_a.get_by_test_id("pdf-page")).to_have_attribute("data-ready", "true", timeout=30000)
    cited_page = int(re.search(r"[?&]p=(\d+)", href).group(1))
    expect(page_a.get_by_test_id("view-visor")).to_have_attribute("data-page", str(cited_page))
    expect(page_a.get_by_test_id("pdf-page-text")).to_contain_text("facturas")  # the cited page holds the evidence
    if "&b=" in href:
        expect(page_a.get_by_test_id("citation-highlight")).to_be_visible()
    shot(page_a, "05-citation-opens-viewer")
    # history lists the conversation
    page_a.goto(BASE + "/#/historial")
    expect(page_a.get_by_test_id("history-item").first).to_be_visible()


@pytestmark_portal
def test_06_editor_edit_validate_confirm_new_version_and_reindex(page_a, state):
    norm = state["docs"][f"normativa-{TAG}.pdf"]
    page_a.goto(BASE + f"/#/editor/{norm}")
    view = page_a.get_by_test_id("view-editor")
    expect(view).not_to_have_attribute("data-session", "", timeout=60000)
    expect(page_a.get_by_test_id("editor-page-view")).to_have_attribute("data-ready", "true", timeout=30000)
    # 1) select a word on the text layer and replace it (real selection → PDF coordinates → selective rewrite)
    page_a.evaluate("""() => {
        const span = [...document.querySelectorAll('[data-testid="editor-page-view-text"] span')].find(s => s.textContent.includes('diez'));
        const node = span.firstChild, i = node.textContent.indexOf('diez');
        const r = document.createRange(); r.setStart(node, i); r.setEnd(node, i + 4);
        const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r);
        span.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
    }""")
    expect(page_a.get_by_test_id("selected-text")).to_have_text("diez")
    page_a.get_by_test_id("replace-input").fill("doce")
    page_a.get_by_test_id("op-replace").click()
    expect(page_a.get_by_test_id("editor-history").locator("li")).to_have_count(1, timeout=60000)
    # 2) a comment (annotation) placed with a click on page 1
    page_a.get_by_test_id("tool-note").click()
    page_a.get_by_test_id("tool-input").fill(f"Revisado en la prueba {TAG}")
    page_a.get_by_test_id("edit-overlay").click(position={"x": 420, "y": 200})
    expect(page_a.get_by_test_id("editor-history").locator("li")).to_have_count(2, timeout=60000)
    # 3) rotate page 3
    page_a.get_by_test_id("editor-page-chip").nth(2).click()
    page_a.get_by_test_id("op-rotate-right").click()
    expect(page_a.get_by_test_id("editor-history").locator("li")).to_have_count(3, timeout=60000)
    expect(view).to_have_attribute("data-busy", "false", timeout=60000)
    expect(view).to_have_attribute("data-rev", re.compile(r"^[4-9]|\d\d"))  # the draft was reloaded after every change
    expect(page_a.get_by_test_id("editor-page-view")).to_have_attribute("data-ready", "true", timeout=30000)
    expect(page_a.get_by_test_id("editor-page-view")).to_have_attribute("data-page", "3")
    expect(page_a.get_by_test_id("pdf-error")).to_have_count(0)
    expect(page_a.get_by_test_id("editor-page-view-text")).to_contain_text("trituradora")  # page 3, now rotated
    page_a.get_by_test_id("editor-show-original").check()
    expect(page_a.get_by_test_id("original-page")).to_have_attribute("data-ready", "true", timeout=30000)
    shot(page_a, "06-editor-changes", full=True)
    # validation (§11) and explicit confirmation
    page_a.get_by_test_id("op-validate").click()
    report = page_a.get_by_test_id("validation-report")
    expect(report).to_have_attribute("data-passed", "true", timeout=120000)
    shot(page_a, "06-editor-validation", full=True)
    expect(page_a.get_by_test_id("op-commit")).to_be_disabled()  # nothing is saved without confirmation
    page_a.get_by_test_id("commit-description").fill(f"Plazo corregido y comentario {TAG}")
    page_a.get_by_test_id("commit-confirm").check()
    page_a.get_by_test_id("op-commit").click()
    expect(page_a.get_by_test_id("view-versiones")).to_be_visible(timeout=120000)
    v2 = page_a.locator('[data-testid="version-row"][data-version="2"]')
    expect(v2.get_by_test_id("version-description")).to_contain_text("Plazo corregido")
    expect(v2.get_by_test_id("version-validation")).to_contain_text("Fidelidad validada")
    versions = page_a.request.get(f"{BASE}/api/v2/files/documents/{norm}/versions").json()["items"]
    v = next(x for x in versions if x["version"] == 2)
    assert v["parent_version"] == 1 and v["validation"]["passed"] is True and v["validation"]["source"] == "editor"
    assert v["sha256"] != next(x for x in versions if x["version"] == 1)["sha256"]
    t0 = time.time()
    wait_ready(page_a, norm, 2)  # re-extracted and re-indexed; v2 becomes the searchable version only now
    expect(page_a.get_by_test_id("searchable-version")).to_contain_text("2", timeout=30000)
    pages = page_a.request.get(f"{BASE}/api/v2/content/documents/{norm}/versions/2/pages?page=1").json()["items"]
    assert "doce anos" in pages[0]["text"] and "diez" not in pages[0]["text"]
    shot(page_a, "06-versions")
    step("editor", validation_checks=len(v["validation"]["checks"]), reindex_s=round(time.time() - t0, 1),
         visual=v["validation"]["visual"])


@pytestmark_portal
def test_07_compare_versions_and_restore(page_a, state):
    norm = state["docs"][f"normativa-{TAG}.pdf"]
    page_a.goto(BASE + f"/#/versiones/{norm}")
    page_a.locator('[data-testid="version-row"][data-version="2"]').get_by_test_id("version-compare").click()
    expect(page_a.get_by_test_id("view-comparar")).to_be_visible()
    page_a.get_by_test_id("compare-run").click()
    result = page_a.get_by_test_id("compare-result")
    expect(result).to_be_visible(timeout=60000)
    expect(result).to_have_attribute("data-identical", "false")
    expect(result.get_by_test_id("diff-change").first).to_contain_text("doce")
    shot(page_a, "07-compare")
    # recover version 1 as a new version (3); nothing is overwritten
    page_a.goto(BASE + f"/#/versiones/{norm}")
    page_a.once("dialog", lambda d: d.accept())
    page_a.locator('[data-testid="version-row"][data-version="1"]').get_by_test_id("version-restore").click()
    expect(page_a.locator('[data-testid="version-row"][data-version="3"]')).to_be_visible(timeout=30000)
    versions = page_a.request.get(f"{BASE}/api/v2/files/documents/{norm}/versions").json()["items"]
    v1, v3 = (next(x for x in versions if x["version"] == n) for n in (1, 3))
    assert v3["sha256"] == v1["sha256"] and len(versions) == 3
    wait_ready(page_a, norm, 3)
    step("compare_restore", versions=len(versions))


@pytestmark_portal
def test_08_report_generation_and_download(page_a, state):
    proc = state["docs"][f"procedimiento-{TAG}.pdf"]
    page_a.goto(BASE + "/#/configuracion")
    page_a.get_by_test_id("settings-model").select_option(CHAT_MODEL)
    page_a.goto(BASE + "/#/informes")
    page_a.locator(f'[data-testid="report-docs"] [data-doc-id="{proc}"]').click()
    page_a.get_by_test_id("report-kind").select_option("data")
    page_a.get_by_test_id("report-generate").click()
    result = page_a.get_by_test_id("report-result")
    expect(result).to_have_attribute("data-done", "true", timeout=600000)
    expect(page_a.get_by_test_id("report-error")).to_have_count(0)
    text = result.inner_text()
    assert re.search(r"cinco mil|5\.?000|treinta|30", text), text
    with page_a.expect_download() as dl:
        page_a.get_by_test_id("report-download").click()
    md = Path(dl.value.path()).read_text()
    assert md.startswith("# Informe:") and len(md) > 50
    shot(page_a, "08-report")
    step("report", chars=len(md))


@pytestmark_portal
def test_09_split_creates_new_documents(page_a, state):
    proc = state["docs"][f"procedimiento-{TAG}.pdf"]
    page_a.goto(BASE + f"/#/editor/{proc}")
    expect(page_a.get_by_test_id("view-editor")).to_have_attribute("data-pages", "2", timeout=60000)
    page_a.get_by_test_id("split-ranges").fill("1, 2")
    page_a.get_by_test_id("op-split").click()
    expect(page_a.get_by_test_id("editor-info")).to_contain_text("2 documentos", timeout=120000)
    page_a.get_by_test_id("op-discard").click()
    docs = page_a.request.get(BASE + "/api/v2/files/documents?limit=100").json()["items"]
    parts = [d for d in docs if d["title"].startswith(f"Procedimiento-{TAG}") or (TAG in d["title"] and "págs." in d["title"])]
    state["extra"] = [d["id"] for d in docs if "págs." in d["title"] and TAG in (d["current"] or {}).get("original_filename", "")]
    assert len(state["extra"]) == 2, [d["title"] for d in docs]
    del parts
    step("split", documents=len(state["extra"]))


@pytestmark_portal
def test_10_themes_persist_and_layout_is_responsive(browser, users):
    pg = new_page(browser)
    sign_in(pg, "e2e.portal.a", users["e2e.portal.a"])
    pg.get_by_test_id("theme-dark").click()
    assert pg.evaluate("document.documentElement.dataset.theme") == "dark"
    pg.reload()
    expect(pg.get_by_test_id("app")).to_be_visible(timeout=15000)
    assert pg.evaluate("document.documentElement.dataset.theme") == "dark"
    shot(pg, "10-dark")
    pg.get_by_test_id("theme-light").click()
    pg.context.close()
    mobile = new_page(browser, (390, 844))
    sign_in(mobile, "e2e.portal.a", users["e2e.portal.a"])
    expect(mobile.get_by_test_id("nav")).to_have_attribute("data-open", "false")
    mobile.get_by_test_id("toggle-nav").click()
    expect(mobile.get_by_test_id("nav")).to_have_attribute("data-open", "true")
    shot(mobile, "10-mobile-menu")
    mobile.get_by_test_id("nav-documentos").click()
    expect(mobile.get_by_test_id("view-documentos")).to_be_visible()
    shot(mobile, "10-mobile-documents")
    overflow = mobile.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 1, overflow
    mobile.goto(BASE + "/#/configuracion")
    expect(mobile.get_by_test_id("settings-theme-dark")).to_be_visible()  # theme still reachable on small screens
    mobile.context.close()


@pytestmark_portal
def test_11_users_are_isolated(browser, users, state):
    norm = state["docs"][f"normativa-{TAG}.pdf"]
    pg = new_page(browser)
    sign_in(pg, "e2e.portal.b", users["e2e.portal.b"])
    listed = pg.request.get(BASE + "/api/v2/files/documents?limit=100").json()["items"]
    assert norm not in {d["id"] for d in listed}
    assert pg.request.get(f"{BASE}/api/v2/files/documents/{norm}/versions/1/content").status == 404
    assert pg.request.post(f"{BASE}/api/v2/editor/sessions", data={"document_id": norm}, headers={"X-CDIP-Request": "1"}).status == 404
    conv = pg.request.get(BASE + "/api/v2/assistant/conversations").json()["items"]
    assert all(TAG not in c["title"] for c in conv)
    pg.goto(BASE + f"/#/visor/{norm}")
    expect(pg.locator(".notice-error").first).to_be_visible(timeout=15000)
    shot(pg, "11-isolation")
    pg.get_by_test_id("logout").click()
    expect(pg.get_by_test_id("login")).to_be_visible()
    assert pg.request.get(BASE + "/api/v2/session").status == 401
    pg.context.close()
    step("isolation", ok=True)


@pytestmark_portal
def test_12_no_errors_and_cleanup(page_a, state):
    assert page_a.foreign == [], page_a.foreign
    serious = [e for e in page_a.errors if "RenderingCancelled" not in e and "AbortError" not in e]
    assert serious == [], serious
    for doc in list(state.get("docs", {}).values()) + state.get("extra", []):
        assert page_a.request.delete(f"{BASE}/api/v2/files/documents/{doc}", headers={"X-CDIP-Request": "1"}).ok
    for c in page_a.request.get(BASE + "/api/v2/assistant/conversations").json()["items"]:
        page_a.request.delete(f"{BASE}/api/v2/assistant/conversations/{c['id']}", headers={"X-CDIP-Request": "1"})
    step("cleanup", deleted=len(state.get("docs", {})) + len(state.get("extra", [])))


# ================================================================== phase: outage (cdip-core stopped)
@pytest.mark.skipif(PHASE != "outage", reason="outage phase only")
def test_portal_keeps_working_without_the_core(browser):
    # The core (and therefore the module registry) is down: sign in with the administrator through the portal itself.
    pg = new_page(browser)
    sign_in(pg, "admin", (SECRETS / "cdip_admin_initial_password").read_text().strip())
    body = pg.request.get(BASE + "/api/v1/portal").json()
    assert body["availability_checked"] is False and {f["status"] for f in body["features"]} == {"UNKNOWN"}
    pg.goto(BASE + "/#/documentos")
    expect(pg.get_by_test_id("view-documentos")).to_be_visible()
    expect(pg.get_by_test_id("docs-table")).to_be_visible(timeout=15000)
    assert pg.request.get(BASE + "/api/v2/files/documents").ok  # user functions do not depend on the core
    shot(pg, "outage-documents")
    pg.context.close()
