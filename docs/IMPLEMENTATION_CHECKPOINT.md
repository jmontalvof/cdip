# CDIP — Punto de control de implementación

Documento de recuperación ante interrupciones. Se actualiza **después de cada fase validada** (directiva final, CR-0007).
Fuente de verdad del estado: `git log` en `develop`, este fichero y `docs/change-control/CR-0007-CONSOLIDATION-8-MODULES.md`.

**Última actualización:** 2026-12-09 — CR-0008 (M02 0.2.1: adjuntar en el chat, progreso por etapas, Markdown seguro). Fases A–J cerradas.

## 1. Cómo retomar

1. `git status`, `git log --oneline -5`, `git diff --stat`: comparar con la tabla de fases (§3).
2. `docker ps --format '{{.Names}} {{.Status}}' | grep cdip`: contenedores CDIP esperados en §2.
3. Ejecutar las pruebas del módulo en curso (`.venv/bin/python -m pytest modules/<módulo>/tests -q`).
4. Continuar por la primera tarea sin marcar de la fase en curso (§5). No repetir fases cerradas.

## 2. Estado de los módulos (arquitectura definitiva de 8 módulos, ADR-020)

| Módulo | Nombre | Estado | Contenedor(es) | Commit |
|---|---|---|---|---|
| M00 | Núcleo | Cerrado (congelado; baseline firmado CR-0007) | `cdip-core` | `21b12c3` |
| M01 | Panel administrativo | Implementado 0.2.0 (fase H): admin, métricas reales, usuarios, auditoría | `cdip-m01` | `17267ba` |
| M02 | Asistente cognitivo | Implementado 0.2.1 (fase G + CR-0008): portal, BFF, editor PDF con fidelidad, adjuntar en el chat | `cdip-m02` | CR-0008 |
| M03 | Repositorio documental | Cerrado (CR-0006) + escrituras autenticadas (CR-0007 C) | `cdip-m03`, `cdip-m03-db` | `60fe7c2` |
| M04 | Inteligencia documental | Implementado (fase D) | `cdip-m04` | `3df7473` |
| M05 | Motor vectorial | Implementado (fase E) | `cdip-m05` | `16f2178` |
| M07 | Motor RAG | Implementado (fase F); M00 en modo `enforced` | `cdip-m07` | fase F |
| M14 | Seguridad e identidad | Implementado (fase C) | `cdip-m14` | `60fe7c2` |
| infra | PostgreSQL + pgvector | Desplegado (ADR-021) | `cdip-pg` | `60fe7c2` |
| infra | Runtime local Ollama | Desplegado (ADR-023) | `cdip-ollama` | `16f2178` |

Módulos retirados (no reintroducir): M06→M05, M08/M09 eliminados, M10→M07+M14, M11→M07, M12→M01, M13→pruebas M07,
M15/M16→M02.

## 3. Fases de la directiva final

| Fase | Contenido | Estado |
|---|---|---|
| A | Cierre M03 | Hecho `86d2d7a` |
| B | Consolidación 8 módulos | Hecho `21b12c3` |
| C | M14 + desbloqueo de escrituras M03 | Hecho `60fe7c2` |
| D | M04 extracción, OCR, fragmentación | Hecho `3df7473` |
| E | M05 pgvector, bge-m3, búsqueda híbrida, reindexación | Hecho `16f2178` |
| F | M07 RAG con Ollama, citas, guardrails, streaming | Hecho `0e0072c` |
| G | M02 portal, visor y editor PDF con fidelidad | Hecho `9d0cbff` |
| H | M01 métricas reales | Hecho `17267ba` |
| I | Integración y despliegue | Hecho `eb655aa` |
| J | Pruebas completas, entregables en `reports/local/finished-cdip/` | Hecho `eb655aa` — FINISHED |

## 4. Decisiones arquitectónicas vigentes

- **ADR-020** catálogo de 8 módulos; proveedores: `guardrails`/`llm` → M07, `iam` → M14.
- **ADR-021** `cdip-pg` (pgvector 0.8 / PG16) en red interna `cdip-data-internal`; una BD, esquema y rol por módulo
  (`cdip_m04`, `cdip_m05`, `cdip_m07`, `cdip_m14`). M03 conserva `cdip-m03-db`.
- **ADR-022** identidad por introspección en M14 (`POST /api/v1/auth/introspect`), tokens opacos (sha256), scrypt,
  token de servicio por módulo (`secrets/cdip_service_token_mXX`), caché 15 s, fail-closed (401 / 503
  `identity_unavailable`). Los servicios leen entre propietarios pero nunca escriben.
- **Pipeline por eventos (pull):** M04 consume `GET /api/v1/events` de M03 (`documents.lifecycle-event@1.1.0`);
  publica outbox `docintel.event@1.0.0`; M05 consumirá eventos de M04 y de M03 (borrado/restauración/purga).
- **ADR-023 Ollama:** infraestructura compartida `infra/cdip-ollama` (red interna `cdip-ai-internal`, sin salida,
  modelos en volumen de solo lectura: `bge-m3`, `qwen2.5:1.5b`, `qwen2.5:7b`). M05 (embeddings) y M07 (generación) lo usan
  directamente. bge-m3 en CPU: ~0,85 s por fragmento de 900 caracteres con 4 hilos.
- **Alcance de usuario de extremo a extremo:** M07 reenvía el token del usuario a M05/M04; `owner` solo lo respetan servicios.
- **Patrón de módulo:** autorregistro en M00, `/health/ready`, keep-alive cliente 2 s / servidor 75 s, imagen no root
  uid 10001, `read_only`, `cap_drop ALL`, límites CPU/memoria/PIDs, sin `depends_on`, sin puertos al host.
- **Control de cambios:** una única CR-0007; `scripts/m00_baseline.py update --cr CR-0007`,
  `scripts/contracts_lock.py update`, `scripts/validate.sh reports/local/snapshots/pre-m03-isolated`.

## 5. Fase D (M04) — cerrada

- [x] Backend `cdip_docintel` (config, db, migración 0001, worker de extracción, cliente M03, servicio, API, entrada)
- [x] `module.yaml`, 4 contratos `docintel.{job,chunk,event,stats}@1.0.0` con ejemplos válidos e inválidos
- [x] `requirements*.txt`, Dockerfile con Tesseract spa+eng, `compose.yaml`
- [x] Pruebas unitarias (24 pasan, 1 omitida en host: OCR solo en la imagen)
- [x] `contracts_lock.py update` (4 contratos bloqueados), include en `docker-compose.yml` raíz
- [x] `docs/modules/M04_DOCUMENT_INTELLIGENCE.md`
- [x] `tests_integration` con PostgreSQL real y OCR dentro de la imagen: `scripts/cdip_db_integration.sh m04_document_intelligence /module/tests`
  → 34/34 (9 integración + 25 unitarias, **0 omitidas**). La prueba OCR se omite solo en el host porque Tesseract existe
  únicamente en la imagen de M04; dentro de la imagen se ejecuta y pasa (resuelto). El runner instala `requirements-dev.txt`.
- [x] Catálogo M04 `implemented`, pruebas de plataforma, baseline re-firmado (+0 −0 ~4)
- [x] Despliegue `cdip-m04` (running en M00) y E2E real `scripts/m04_e2e.sh` 8/8; persistencia tras reinicio
- [x] Regresión: `validate.sh` 428 PASS 6/6; E2E M02 15/15, M03 5/5, M01 17/17 (flake temporal 1/3, fase H); evidencias en CR-0007

## 5b. Fase E (M05) — cerrada

- [x] `cdip-ollama` (ADR-023) desplegado; bge-m3 verificado
- [x] M05 backend, migración, 4 contratos `vectors.*` bloqueados, Dockerfile, compose, docs
- [x] Unitarias 17/17; integración (pgvector + bge-m3 reales) 24/24; E2E `scripts/m05_e2e.sh` 4/4
- [x] Baseline re-firmado; `validate.sh` 445 PASS 6/6; E2E M01 17/17, M02 15/15, M03 5/5, M04 8/8

## 5c. Fase F (M07) — cerrada

- [x] `cdip_rag`: tareas answer/summary/extract/compare/report, streaming NDJSON, citas verificables con `href`
  `/documentos/{id}?version=v&pagina=p`, «sin evidencia», guardrails, conversaciones, diff, reescritura con confirmación
- [x] Unitarias 30/30; integración 45/45 (incluye modelo real); E2E `scripts/m07_e2e.sh` 9/9; regresión completa verde

## 5d. Fase G (M02 portal + editor PDF) — CERRADA (evidencias en CR-0007)

API que el portal debe consumir (todas con el token del usuario, vía backend M02 = BFF):
- M14 `POST /api/v1/auth/login` (con token de servicio de M02), `/auth/logout`, `/users/me`, cambio de contraseña.
- M03 subida (`POST /api/v1/documents`, cabeceras `X-Content-SHA256`, `X-CDIP-Metadata` b64 JSON {title, original_filename}),
  nueva versión (`POST /documents/{id}/versions`, `X-CDIP-Version-Metadata` {original_filename, change_description}),
  listar, versiones, contenido, restaurar (`POST /documents/{id}/versions/{v}/restore`), borrar.
- M04 `GET /api/v1/jobs?document_id=` (progreso), páginas; M05 `GET /documents/{id}` (estado del índice).
- M07 conversaciones, mensajes (NDJSON), `/compare/diff`, `/assist/rewrite`, `/models`.
- Editor: operaciones reales con pikepdf/pypdf sobre una copia (rotar, borrar, reordenar, insertar páginas, unir, dividir,
  texto/imagen/anotación/resaltado/comentario como anotaciones o contenido añadido), validación §11 (estructura,
  metadatos, render antes/después con pypdfium2, diff visual fuera de zonas), vista previa, confirmación, guardar como
  nueva versión en M03. Evaluar licencias PDF.js (Apache-2.0), PyMuPDF (AGPL: descartar), pikepdf (MPL-2.0), QPDF (Apache-2.0).


### Progreso fase G (sin commit todavía; working tree)
- HECHO y probado en contenedor de desarrollo (pikepdf 10.18.3/QPDF 12.4.2, pypdfium2 5.15.2/pdfium 159, Pillow 13.0.0):
  - `backend/cdip_assistant/pdfedit.py`: análisis (firmas, XFA, cifrado/permisos, formularios, fuentes, PDF/A, etiquetado)
    y 11 operaciones sobre copia (rotate, delete, reorder, insert_blank, merge con `add_pages_from`, add_text, add_image,
    highlight, note, freetext, replace_text solo si es viable) + split (`extract_pages`). Cada operación declara zonas.
  - `fidelity.py`: validación §11 (QPDF `check_pdf_syntax`, Info, XMP, versión, cifrado, marcadores, enlaces, anotaciones,
    formularios, capas, OutputIntents, adjuntos, fuentes, cajas de página, render pdfium original/borrador y diff por
    canal máximo >16 fuera de zonas = fallo). Prototipo: 11/11 operaciones PASSED; sabotaje detectado (FAILED).
  - `config.py` ampliado (URLs módulos, `service_token` por `CDIP_M02_SERVICE_TOKEN_FILE`, cookie, límites editor).
  - `iam_client.py` (copia del patrón M07), `bff.py` (login M14 con token de servicio, cookie HttpOnly SameSite=Strict,
    CSRF `X-CDIP-Request: 1` + Origin, proxy con lista blanca alias neutros files/content/search/assistant → M03/M04/M05/M07,
    errores sin detalles internos, estado de procesamiento agregado), `editor.py` (sesiones en tmpfs, deshacer, validar,
    confirmar → nueva versión M03 con `validation`, dividir → documentos nuevos).
- HECHO (sin probar aún en imagen): `app.py` con /api/v2 (session, processing, editor, proxy) y CSP para PDF.js;
  availability (todas las funciones integradas, M14 proveedor de todas, UPLOADS_ALLOWED=True); requirements (+pikepdf,
  pypdfium2, pillow; dev +reportlab); compose (prod, URLs, secreto `cdip_service_token_m02`, 1.5 CPU/1280M, tmpfs 512m).
- Frontend en curso (`frontend/src`): pdfjs-dist 6.5.438 en package.json/lock; escritos types.ts, api.ts, logic.ts,
  pdf.ts, components/{Shell,Login,Common,Chat,Documents,Viewer,PdfPage}.tsx. Views.tsx eliminado.
  + Editor.tsx, Analysis.tsx (comparar, informes, configuración), App.tsx, es-ES.json (ui nuevo), styles.css, tests
  vitest (18/18), Dockerfile (copia pdfjs cmaps/standard_fonts/wasm/iccs a dist/pdfjs), CSP 'wasm-unsafe-eval'.
- Tests backend M02 en imagen de desarrollo: 75/75 (assistant 26 adaptados, editor_engine 22 con PDFs reales, bff 27).
- SIGUIENTE: module.yaml 0.2.0, build imagen, despliegue, E2E Playwright real (login, carga múltiple, chat con cita →
  visor, edición → validación → nueva versión → reindexado, descargas, comparar, informe, temas, responsive),
  E2E Playwright, `docs/architecture/PDF_EDITOR_EVALUATION.md`, docs M02, contratos/lock/baseline, regresión, commit.

## 5e. Fase H (M01 administración + métricas reales) — CERRADA (evidencias en CR-0007)

- Hecho (sin commit, tests backend M01 70/70 y M02 80/80 en .venv):
  - M01 backend: `config.py` (URLs módulos, `service_token` por fichero), `metrics.py` (stats M03/M04/M05/M07/M14 con
    token m01, /metrics vía registro M00, host /proc+statvfs, cgroup), `admin.py` (sesión solo ADMINISTRADOR, usuarios y
    auditoría con el token del admin, CSRF), `iam_client.py`, rutas /api/v2 en `app.py`, indicadores reales
    (`config/indicators.yaml`, fuente `stats`/`host`), histéresis CR-0005 en M01 (overview) y M02 (availability),
    re-registro en M00 al cambiar versión, module.yaml 0.2.0 (consume *.stats e iam.*), compose (prod, URLs, secreto m01).
  - Tests: `tests/test_m01_admin.py` nuevo; tests de plataforma M01/M02 adaptados (contratos no resueltos sin proveedores).
  - Frontend M01: `api.ts` (cliente `admin`) y `types.ts` ampliados.
- Hecho: frontend admin (`components/Admin.tsx`, App con login y menú de 9 entradas, i18n, CSS), Vitest 36/36,
  desplegado 0.2.0 (registrado en M00, running, 18 indicadores reales AVAILABLE). E2E M01 reescrita: 20/20 (incluye
  vistas admin, usuarios y auditoría, API cerrada sin sesión, autorrefresco con ventana de 6,2 s). Doc M01 actualizada.
- Siguiente: regresión completa (validate + E2E de todos + aislamiento M01/M02), evidencias CR-0007, commit fase H.

## 5f. Fases I y J — CERRADAS: FINISHED

- Preparado: `tests/system/test_system.py` + `scripts/system_tests.sh` (prepare → reinicio de todos los contenedores
  CDIP → verify, corrupt, security, caída/recuperación de cdip-ollama, endurecimiento); manuales y informe técnico en
  `docs/deliverables/`; `scripts/build_deliverables.sh` + `scripts/build_deliverables.py` (PDF, diagrama, inventario,
  evidencias, SHA256SUMS, ZIP en `reports/local/finished-cdip/`); ADR-024/025; README actualizado.
- HECHO: `scripts/system_tests.sh` rc=0 — prepare 28/28 (fidelidad independiente: metadatos, XMP, marcadores, formularios,
  enlaces, fuentes, 0 píxeles fuera de zona; v2 activa y solo v2 servida), verify tras reiniciar todo 6/6, corrupt 5/5,
  security 13/13, ollama_down 4/4, ollama_up 2/2, endurecimiento OK (solo 127.0.0.1:17000-17002; sin secretos en env).
- HECHO: integración real M14 7/7, M04 9/9, M05 7/7, M07 15/15, M03 aislado 17/17 + 6 fases, M04 unit en imagen 25/25;
  entregables en `reports/local/finished-cdip/` (`cdip-finished-20261205.zip`, PDFs, diagrama, inventario, evidencias,
  SHA256SUMS); informe final `docs/deliverables/INFORME_FINAL.md` (estado FINISHED).
- Para regenerar: `scripts/system_tests.sh` y `scripts/build_deliverables.sh`.

## 6. Requisitos pendientes por fase (resumen de la directiva)

- **E / M05:** pgvector, embeddings bge-m3 vía M07, búsqueda semántica/textual/híbrida, filtros documento/usuario/
  versión, reindexación automática, borrado de índices obsoletos, deduplicación, permisos siempre aplicados.
- **F / M07:** RAG en español con citas verificables (documento, versión, página), streaming, modelo configurable,
  respuesta explícita ante evidencia insuficiente, guardrails anti-inyección y anti-fuga (documentos = datos).
- **G / M02:** portal tipo chat con menú lateral (Nueva conversación, Historial, Mis documentos, Cargar PDF, Visor,
  Editor, Versiones, Comparar, Informes, Configuración), multicarga, citas que abren la página, temas claro/oscuro;
  editor PDF real con fidelidad §11 (edición selectiva sobre copia, validación en 11 pasos, avisos de firma/formularios),
  evaluación de licencias PDF.js/PyMuPDF/pikepdf/QPDF; versionado §12.
- **H / M01:** menú de administración y métricas reales, autorrefresco 1–10 s, histéresis CR-0005.
- **I/J:** despliegue integrado, pruebas §15 (incl. E2E en navegador real), entregables §17, informe §19.

## 7. Cierre definitivo (2026-12-05)

- Cuentas de laboratorio `sys.lab.a`, `sys.lab.b`, `e2e.portal.a` y `e2e.portal.b` desactivadas por `admin` vía M14
  (`user.updated` auditado); 0 sesiones vivas; su inicio de sesión devuelve 401. Auditoría conservada (no se borra nada).
  Siguen activas otras cuentas de laboratorio de E2E anteriores (`e2e.docintel.*`, `e2e.rag.*`, `e2e.repositorio`,
  `e2e.vectores.*`); `e2e.panel.user` está desactivada. Nota: volver a ejecutar las E2E reactiva sus cuentas.
- `admin` operativo en ambos portales (login 200, cookie HttpOnly). 8 módulos `running`/`ok`, 11 contenedores sanos,
  modo de seguridad `enforced`, 13/13 funciones del portal y 18/18 indicadores reales.
- Recursos ajenos sin cambios (86 contenedores, 40 redes, 70 volúmenes). ZIP y SHA256SUMS verificados (134/134).
- Estado: FINISHED. CDIP queda arrancado para la validación funcional del usuario.

## 8. Configuración dinámica del motor de IA (CR-0007, LLM multiproveedor) — CERRADA

- Hecho y DESPLEGADO (sin commit): M07 0.2.0 (`providers.py`, `llmconfig.py`, migración 0002 aplicada, API
  `/api/v1/llm/{config,history,models,test,activate,rollback}` solo ADMINISTRADOR, contratos rag.llm-config/llm-test,
  secreto `cdip_m07_llm_key`, re-registro por versión, filtro de modelos de embeddings); M01 0.3.0 (proxy
  `/api/v2/admin/ai/*` con token del admin, panel «Proveedor del modelo de lenguaje» en Motor de IA, arreglo del panel
  de eventos que tapaba el grafo). Unitarias M07 54, integración real M07 20/20 (5 nuevas), M01 71.
- Verificado en vivo: prueba real Ollama (latencias), externos sin credenciales = pendiente de validación.
- E2E M01 23/23 (menú completo sin pantallas vacías, Motor de IA real con cambio en caliente y restauración, externo
  pendiente de validación, grafo visible con eventos abiertos). Docs M07/M01/manual/ADR-026/CR-0007 actualizadas.
- Regresión: validate 6/6 (561 passed); integración real M07 20/20; E2E M01 23/23, M02 12/12, M03 5/5, M04 8/8, M05 4/4,
  M07 9/9; sistema 6/6 fases; recursos ajenos sin cambios. Activo al cierre: Ollama local (configuración 1).
- Pendiente de validación: proveedores externos con credenciales reales (no facilitadas).
- Embeddings (M05) NO cambian: el cambio de LLM no reindexa.

## 9. CR-0008 — Auditoría de M02 (adjuntar en el chat, progreso, Markdown, historial)

- Reproducido en navegador real (2026-12-09):
  - R1: «Adjuntar PDF» salía del chat y perdía la pregunta;
  - R2: al reabrir una conversación no se recuperaba la selección de documentos;
  - R3: Markdown en crudo;
  - R4: progreso sin etapas.
  «Nueva conversación» funcionaba (no reproducido).
- Hecho y DESPLEGADO (M02 0.2.1, re-registrado en M00):
  - `useUploadQueue` compartido entre la carga y el chat;
  - `ProcessingSteps` (subida, página x de y, fragmento x de y), con `done`/`total` en el BFF;
  - borrador por conversación en `sessionStorage`;
  - recuperación de la selección desde `document_ids`;
  - envío bloqueado hasta que la selección esté lista;
  - `markdown.ts` (sin HTML, sin dependencias);
  - `splitCitations` eliminado.
- RAG acotado: M07 reenvía `document_ids` y M05 filtra en SQL. La E2E lo demuestra con un documento contradictorio no seleccionado.
- Pruebas: backend M02 77, Vitest 29, E2E M02 13/13 (nueva `test_05b`; `test_03` con etapas).
- Regresión: validate 6/6 (561 passed); integración M07 20/20; E2E M01 23, M02 13, M03 5, M04 8, M05 4, M07 9;
  sistema 6/6 fases; recursos ajenos sin cambios.
- Estado: CERRADA. Cuentas de laboratorio desactivadas de nuevo. ZIP consolidado regenerado en `reports/local/finished-cdip/`.
- Nota: las E2E reactivan `e2e.portal.a`/`e2e.portal.b`; se desactivan de nuevo al terminar (cierre §7).

## 10. CR-0009 — Inteligencia documental multiformato y archivos masivos (CERRADA)

Base: commit `b12e4d4`. Cada fase se marca al validarse; si hay interrupción, continuar por la primera sin marcar.

### Auditoría (2026-12-17) — hallazgos que obligan a cambiar
- M03: solo PDF (`media_type` CHECK en BD, contrato `document-version@1.1.0` const, `pdfcheck.py`), límite fijo
  `max_document_bytes` 100 MiB (máx. 2 GiB en config), subida en una sola petición (sin reanudación); ya escribe en
  streaming a disco con SHA-256 incremental.
- M04: `extract_worker` solo PDF, resultado entero en un JSON en memoria, `max_pages` 2000 fijo, directorio de trabajo
  tmpfs de 384 MiB (un archivo de 500 MB no cabe), sin cancelación.
- M05: `chunks.source` CHECK ('text','ocr'), sin localizador más allá de la página; contrato search-result@1.0.0 estricto.
- M07: citas solo documento/versión/página; sin cálculo determinista sobre tablas.
- M02: «Cargar PDF», `accept` PDF, BFF solo hace streaming de `application/pdf`, sin PUT, visor solo PDF.
- M01: muestra el tamaño máximo, no lo configura.
- Contratos implicados (todos `additionalProperties: false`) → versiones nuevas, nunca se editan las publicadas.

### Diseño (resumen; detalle en CR-0009)
- Formatos: PDF, XLSX, XLS, DOCX, CSV, PPTX, TXT, MD, JSON, XML, detectados por contenido + extensión en un
  subproceso aislado (M03); macros/objetos detectados y nunca ejecutados; ZIP con control de ratio, entradas y cifrado;
  XML sin DTD/entidades.
- Tamaño sin límite fijo: ajustes de almacenamiento en BD de M03 (máx. por archivo opcional, cuota global y por usuario,
  espacio libre mínimo, bloque, caducidad, formatos), editables por ADMINISTRADOR desde M01.
- Carga reanudable por bloques (sesiones de carga en M03, `Upload-Offset`), streaming extremo a extremo vía BFF.
- M04: extractores independientes `cdip_docintel/extractors/*`; salida NDJSON persistida por bloques; datos tabulares a
  Parquet (DuckDB) con nº de fila de origen; solo perfiles/esquemas/muestras se vectorizan; consulta determinista
  (suma, media, mín., máx., recuento, distintos, filtros, agrupación) con cita hoja/rango/filas/celdas; cancelación.
- M05: `locator` y nuevos orígenes; M07: planificador (reglas + LLM validado) → cálculo en M04 → respuesta con cita exacta.

### Fases
- [x] P1 Evaluación de bibliotecas Excel (benchmark real) + CR-0009/ADR-027/ADR-028 en borrador
- [x] P2 M03 formatos, ajustes dinámicos, sesiones de carga reanudables, contratos 1.2.0
  - hecho: `formats.py`, `filecheck.py` (aislado), `limits.py`, migración 0002, `config.py` (0 = sin límite fijo)
  - hecho: `service.py` (ajustes en BD, `room`/cuotas, `resolve_format`, `validate_file`, `finish_ingest`, media_type real)
  - hecho: `uploads.py` (sesiones reanudables: bloques atómicos, lease, reserva de cuota, expiración)
  - hecho: `app.py` (rutas /uploads, /admin/storage-settings ADMINISTRADOR, /config dinámico, contenido con su tipo), `errors.py`
  - hecho: pruebas unitarias M03 67/67 (nuevo `test_m03_multiformat.py`; prueba del límite fijo actualizada por requisito)
  - hecho: contratos document@1.2.0, document-version@1.2.0, stats@1.1.0, upload-session@1.0.0, storage-settings@1.0.0 bloqueados; M03 0.2.0; unitarias 68/68
  - hecho: compose (cdip-m03:0.2.0, 1 CPU/768M), `scripts/m03_isolated_tests.sh` con fase `uploads` (`test_uploads.py`)
  - corregido: los ajustes guardados se cargaban tras abrir el servicio (ahora en `db.on_connect`)
  - evidencia: unitarias 68/68; aisladas con PostgreSQL real 17 + 8 + fases write/restart/SIGKILL/BD caída, rc=0
  - pendiente en P7: desplegar y ejecutar `scripts/m03_e2e.sh` (aún no desplegado)
- [x] P3 M04 extractores, datasets Parquet, consulta determinista, cancelación, contratos 1.1.0
  - hecho: `extractors/` (pdf, docx, pptx, spreadsheet, csvfile, text, jsonfile, xmlfile; salida NDJSON), `tabular.py` (Parquet tipado),
    `query.py` (consulta determinista), `extract_worker.py` (despachador). Probados a mano con ficheros reales.
  - `.venv`: openpyxl 3.1.5, python-calamine 0.10.0, duckdb 2.0.1, defusedxml 0.7.1
  - hecho: migración 0002, `service.py` (persistencia por lotes, datasets, cancelación), `app.py` (cancel/datasets/query), `config.py`,
    contratos chunk@1.1.0, dataset/table-query/table-result@1.0.0 bloqueados, Dockerfile y compose (`cdip-m04:0.2.0`, volumen `cdip-m04-data`)
  - evidencia: unitarias M04 34 superadas, 1 omitida (OCR); `cdip_db_integration.sh` usa etiqueta propia `cdip-it-*:local`
  - evidencia: integración con PostgreSQL real y OCR dentro de la imagen 46/46; pendiente en P7: desplegar y `scripts/m04_e2e.sh`
- [x] P4 M05 locator/orígenes (migración 0002, contrato 1.1.0)
  - indexación por bloques de 256 (M04 `/chunks?offset&limit`), cancelación, M05 0.2.0; unitarias 17/17; integración real 25/25 (M04 46/46)
- [x] P5 M07 citas con localizador y cálculo determinista (contratos 1.1.0)
  - `cdip_rag/tables.py` (planificador por reglas sobre valores reales, sin cálculo en el LLM), muestreo por bloques, contratos 1.1.0, M07 0.3.0
  - evidencia: unitarias 66/66; integración real (PostgreSQL + modelo) 87/87
- [x] P6 M02 «Adjuntar archivos», carga reanudable, visor no PDF; M01 ajustes de archivos
  - hecho: M02 0.3.0 (BFF uploads/datasets/cancel con streaming, `uploadFile` reanudable, visor no PDF, i18n), M04 `dataset-rows@1.0.0`
  - evidencia: backend M02 78, Vitest 32 (tsc limpio), M04 35+1 omitida
  - hecho: M01 0.4.0 «Archivos y cargas» (`/api/v2/admin/storage`, `FileSettings.tsx`); backend M01 69, Vitest 37
- [x] P7: validación, despliegue, E2E y masivas.
  - desplegado M03 0.2.0, M04 0.2.0, M05 0.2.0, M07 0.3.0, M02 0.3.0, M01 0.4.0 (copia de BD en reports/local/backups; datos intactos)
  - corregido: M03/M04/M05 no se volvían a registrar en M00 al cambiar de versión
  - E2E: M01 23 (2 omitidas), M02 15 (1 omitida; nuevas 11b/11c), M03 5 (1 omitida), M04 8, M05 4, M07 9
  - masivas PASS: CSV 521 MiB (reanudada), XLSX 141 MiB, PDF 106 MiB; sumas exactas; sin OOM (reports/local/massive/)
  - corregido tras la 1.ª ejecución: derrame de DuckDB en consultas y filtro ignorado en columnas de alta cardinalidad
  - regresión final: validate 6/6 (599, 1 omitida); integración M04 48, M05 25, M07 88; M03 aisladas rc=0; E2E M01 24, M02 15, M03 5,
    M04 8, M05 4, M07 9; sistema 6/6; cuentas e2e.portal.*, sys.lab.* y e2e.masivo desactivadas
- [x] P8 Documentación, ZIP `cdip-finished-20261217.zip` (153/153), commit y push — CR-0009 CERRADA
  - comprobación final: `scripts/formats_test.sh` 10/10 formatos en la plataforma desplegada (incluido XLS real)
