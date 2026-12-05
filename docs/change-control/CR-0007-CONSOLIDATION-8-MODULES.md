# CR-0007 — Consolidación de CDIP en ocho módulos y activación de M04, M05, M07 y M14

| Campo | Valor |
|---|---|
| Estado | **Aprobado** · en aplicación por fases (2026-12-04) |
| Módulos afectados | M00 (catálogo, mapa de proveedores de seguridad y pruebas de fase), M01, M02 y M03 (adaptaciones), nuevos M04, M05, M07 y M14 |
| Aprobado por | Responsable del proyecto CDIP: «CDIP — FINAL IMPLEMENTATION DIRECTIVE» (2026-12-04). Autoriza los cambios en módulos cerrados «exclusivamente para esta consolidación, mediante un único Change Request documentado y con regresión obligatoria» |
| Fecha de aprobación | 2026-12-04 |

## Motivo

Se cancela la planificación de 17 módulos. El objetivo es una aplicación documental sencilla y funcional: cargar, leer,
consultar, editar, comparar, versionar y descargar PDF con IA local (Ollama), con funcionalidad real y sin
sobreingeniería.

## Arquitectura definitiva

| ID | Módulo | Absorbe |
|---|---|---|
| M00 | Núcleo | — |
| M01 | Panel administrativo | M12 (observabilidad) |
| M02 | Asistente cognitivo | M15 (informes) y M16 (visor y editor PDF) |
| M03 | Repositorio documental | — |
| M04 | Inteligencia documental | — |
| M05 | Motor vectorial | M06 (búsqueda semántica) |
| M07 | Motor RAG | M10 (salvaguardas), M11 (acceso a modelos) y M13 (evaluaciones en sus pruebas) |
| M14 | Seguridad e identidad | M10 (controles de acceso) |

Se retiran M08 (grafo de conocimiento) y M09 (entorno agéntico).

## Cambios en M00 (protegido)

1. **Catálogo:** 8 entradas. Se conservan los ID, slugs y namespaces originales. M04, M05, M07 y M14 pasan de `planned` a
   `implemented` en la fase en que cada uno queda implementado y validado.
2. **`integration.py`:** solo cambia el mapa de proveedores. La lógica fail-closed no cambia.
   - Antes: `harness→M09`, `guardrails→M10`, `llm→M11`, `evals→M13`, `observability→M12`, `iam→M14`.
   - Después: `guardrails→M07`, `llm→M07`, `iam→M14`.
   - Requisitos para el modo `enforced`: `guardrails` e `iam`.
3. **Pruebas de fase y de catálogo de M00** que fijaban 17 módulos o la lista de implementados.
4. **Contratos `harness.*` y `guardrails.*` de M00:** se conservan sin cambios. Los contratos publicados son inmutables y
   son evidencia histórica; quedan sin proveedor.

## Cambios en M01, M02 y M03 (cerrados)

- **M01:**
  - el tamaño del catálogo deja de estar fijado en 17;
  - contrato `dashboard.overview@2.0.0`, con un nodo por módulo del catálogo;
  - indicadores sin proveedores retirados;
  - nombres visibles de los 8 módulos.

  En la fase H se rediseña con un menú de 9 secciones, acceso de administrador (M14) y métricas reales.
- **M02:** en la fase B, sus proveedores apuntan solo a módulos existentes. En la fase G se convierte en el portal
  completo: autenticación, documentos, chat RAG, visor, editor, versiones, comparación e informes.
- **M03:** las escrituras se habilitan **solo** para identidades autenticadas y autorizadas por M14 (fase C). Se añade
  la trazabilidad de versiones (versión anterior, descripción del cambio y resultado de validación) con un contrato
  nuevo.

## Plan de pruebas

Cada fase se valida y se cierra con commit y push:

- pruebas unitarias e integración real;
- E2E en navegador;
- `scripts/validate.sh` completo;
- comparación de recursos protegidos.

El baseline de M00 se re-firma bajo esta CR en cada fase que toque ficheros protegidos.

## Vuelta atrás

Revertir los commits de la consolidación. Los volúmenes de datos `cdip-*` se conservan.

## Evidencias por fase

### Fase B — Consolidación (2026-12-04)

- **Catálogo:** 8 módulos. M00 con `PROVIDERS = {guardrails: M07, llm: M07, iam: M14}`.
- **Pruebas de fase de M00 adaptadas:**
  - `test_discovery`: los casos de cuarentena que usaban M08–M11 pasan a usar ID del catálogo, con los mismos motivos;
  - `test_registry`, `test_health`, `test_api` y `test_security_and_regression`.
- **Baseline re-firmado:** 380 pasan, +0 −0 ~7.
- **M01:**
  - contrato `dashboard.overview@2.0.0` (la v1 se conserva como historia);
  - indicadores sin proveedores retirados;
  - nombres «Motor RAG» y «Seguridad e identidad».

  Backend 60/60 y Vitest 31/31.
- **M02:** proveedores remapeados. 29/29.
- **Despliegue:** M00–M03 en `running`.
- **Resultados:**
  - E2E: M01 17/17, M02 15/15 y M03 5/5;
  - `validate.sh`: 385 pasan y 6/6 PASS.

### Fase C — M14 y desbloqueo seguro de M03 (2026-12-04)

- **M14** (`cdip_identity`):
  - pruebas unitarias 16/16;
  - integración con PostgreSQL real 7/7 (`scripts/cdip_db_integration.sh`);
  - catálogo `implemented` y en `running` en M00. Antes de activarlo, M00 rechazó su registro mientras estaba
    `planned`.
- **Defectos encontrados por las pruebas reales y corregidos:**
  - el bloqueo por intentos fallidos y la auditoría de los rechazos se perdían por el rollback;
  - FastAPI 0.165 arrastra `opentelemetry-api` sin fijar, y la 1.46.0 rompía todas las peticiones (fijada la 1.45.3 en
    todos los módulos);
  - la concurrencia de la validación de PDF en M03 no estaba limitada (ahora es configurable, 2 por defecto).
- **M03:**
  - escrituras solo de usuarios autenticados por M14 y fail-closed;
  - lectura de servicio para el procesamiento;
  - migración 0002 de trazabilidad;
  - contratos `document`, `document-version` y `lifecycle-event` en versión 1.1.0;
  - restauración de versiones.

  Pruebas: unitarias 57/57, entorno aislado completo (17 en proceso y 6 fases de servicio) y E2E operativa 5/5 con
  identidades reales.
- **Infraestructura:** `cdip-pg` (pgvector 0.8, PG16), con una base de datos y un rol por módulo (ADR-021).
- **Regresión:**
  - E2E: M01 17/17, M02 15/15 y M03 5/5;
  - aislamiento de M03: PASS;
  - `validate.sh`: 404 pasan y 6/6 PASS;
  - baseline re-firmado (+0 −0 ~5).

### Fase D — M04 Inteligencia documental (2026-12-04)

- **M04** (`cdip_docintel`): consumo de eventos de M03, cola de trabajos con progreso real por página, reintentos
  controlados, extracción en proceso hijo limitado (texto con coordenadas, tablas, imágenes, metadatos, XMP, fuentes,
  formularios, estructura), OCR Tesseract `spa+eng`, fragmentación por página y outbox `docintel.event@1.0.0`.
  Contratos `docintel.{job,chunk,event,stats}@1.0.0` bloqueados.
- **Pruebas:**
  - unitarias en el host: 24 pasan y 1 omitida (OCR: Tesseract solo existe en la imagen);
  - integración en la imagen con PostgreSQL y Tesseract reales
    (`scripts/cdip_db_integration.sh m04_document_intelligence /module/tests`): **34/34, 0 omitidas** (la prueba OCR
    omitida en el host se ejecuta y pasa aquí);
  - E2E operativa (`scripts/m04_e2e.sh`): 8/8 con identidades reales de M14 y subidas reales a M03. OCR con confianza
    96,3 % y texto exacto; nueva versión procesada de forma independiente; aislamiento entre usuarios; original
    inalterado (SHA-256); datos persistentes tras reiniciar `cdip-m04`.
- **Ajustes de plataforma:** catálogo M04 `implemented` (imagen de M00 reconstruida); pruebas de fase de M00 y de
  plataforma; `cdip_db_integration.sh` instala `requirements-dev.txt` del módulo. Baseline re-firmado (+0 −0 ~4).
- **Regresión:**
  - `validate.sh`: 428 pasan y 6/6 PASS; recursos ajenos sin cambios (86 contenedores, 40 redes, 70 volúmenes);
  - E2E: M02 15/15 y M03 5/5. M01 17/17 en 2 de 3 ejecuciones; en la primera falló
    `test_auto_refresh_interval_is_configurable_1_to_10s` (ventana temporal fija, sensible a carga). Se registra como
    inestabilidad conocida y se corrige en la reescritura de M01 (fase H).

### Fase E — M05 Motor vectorial y runtime local de inferencia (2026-12-04)

- **ADR-023:** `cdip-ollama` como infraestructura compartida (Ollama 0.9.6 fijado por digest, red interna
  `cdip-ai-internal` sin salida, modelos en volumen de solo lectura, 8 CPU / 16 GB). Evita el ciclo M05↔M07.
- **M05** (`cdip_vectors`): consumo de `docintel.event` (M04) y `documents.lifecycle-event` (M03), embeddings bge-m3
  con caché de deduplicación, pgvector HNSW, texto completo en español, búsqueda semántica, textual e híbrida (RRF),
  activación de versiones solo al terminar la indexación, eliminación de índices obsoletos, reindexación automática por
  cambio de modelo y manual, alcance del usuario aplicado siempre. Contratos `vectors.*@1.0.0` bloqueados.
- **Pruebas:**
  - unitarias 17/17;
  - integración con pgvector y bge-m3 reales: 24/24 (7 de integración y 17 unitarias). El script de integración
    admite `cdip-ai-internal` como red adicional opcional. Defecto encontrado y corregido: la búsqueda textual usaba
    semántica AND (`websearch_to_tsquery`) y no recuperaba consultas naturales; ahora es OR de lexemas con `ts_rank_cd`;
  - E2E operativa (`scripts/m05_e2e.sh`) 4/4 sobre la cadena real M14 → M03 → M04 → M05: indexada en 12,2 s; la
    búsqueda semántica encuentra una paráfrasis (puntuación 0,75, 292 ms); la v2 se reindexa en 7,5 s reutilizando el
    fragmento sin cambios; un documento borrado deja de servirse; aislamiento entre usuarios.
- **Ajustes de plataforma:** catálogo M05 `implemented`; pruebas de fase y de compose; E2E de M01 elige dinámicamente
  un módulo no implementado. Baseline re-firmado (+0 −0 ~4).
- **Regresión:** `validate.sh` 445 pasan y 6/6 PASS (recursos ajenos sin cambios); E2E M01 17/17, M02 15/15, M03 5/5 y
  M04 8/8.

### Fase F — M07 Motor RAG (2026-12-04)

- **M07** (`cdip_rag`):
  - pregunta-respuesta, resumen, extracción, comparación e informe sobre los documentos del usuario, con `qwen2.5:7b`
    (por defecto) o `qwen2.5:1.5b` locales;
  - streaming NDJSON y citas verificables (documento, versión, página y enlace al visor);
  - respuesta explícita cuando no hay evidencia;
  - guardrails deterministas de entrada, contexto y salida, con el documento tratado como dato;
  - conversaciones privadas, comparación determinista de versiones y reescritura asistida con confirmación.
  - Contratos `rag.*@1.0.0` bloqueados. M00 pasa a modo de seguridad `enforced` (guardrails M07 + iam M14 en `running`).
- **Pruebas:**
  - unitarias 30/30;
  - integración con PostgreSQL real: 45/45 (15 de integración y 30 unitarias). Incluye 4 con el modelo local real:
    respuesta citada correcta en 21 s, inyección en el documento ignorada, falta de evidencia declarada y reescritura;
  - E2E operativa (`scripts/m07_e2e.sh`) 9/9 sobre la cadena real M14 → M03 → M04 → M05 → M07 con `qwen2.5:7b`:
    - respuesta citada en 27 s (primer token a los 25 s), con el extracto citado comprobado literalmente en la página;
    - «sin evidencia» en 0,3 s;
    - inyección ignorada y petición del prompt bloqueada;
    - resumen con citas de varias páginas;
    - privacidad entre usuarios y diff entre versiones.
- **Ajustes de plataforma:**
  - catálogo con los 8 módulos `implemented`;
  - la prueba «módulo planned no se registra» pasa a «ID retirado (M06) no se registra»;
  - las E2E de M01 y M02 leen el modo de seguridad real de M00;
  - `OLLAMA_MAX_LOADED_MODELS=3`;
  - baseline re-firmado (+0 −0 ~4).
- **Regresión:**
  - `validate.sh`: 475 pasan y 6/6 PASS;
  - E2E: M01 17/17, M02 15/15, M03 5/5, M04 8/8 y M05 4/4.

### Fase G — M02 portal de usuario y editor PDF (2026-12-05)

- **M02 0.2.0:** backend-for-frontend con sesión de M14 (cookie `HttpOnly` + `SameSite=Strict`, CSRF `X-CDIP-Request`),
  proxy con lista blanca hacia M03/M04/M05/M07 con el token del usuario, estado de procesamiento agregado y editor PDF
  (pikepdf/QPDF + pypdfium2; PyMuPDF descartado por AGPL) con validación de fidelidad §11. Frontend React con PDF.js
  6.5.438 y las 10 entradas de menú. Ver `docs/modules/M02_COGNITIVE_ASSISTANT.md` y
  `docs/architecture/PDF_EDITOR_EVALUATION.md`.
- **M02:** se vuelve a registrar en M00 cuando cambia la versión de su manifiesto (antes M00 conservaba el 0.1.0).
  Todas las funciones del portal tienen a M14 como proveedor; `UPLOADS_ALLOWED=True` (solo usuarios autenticados).
- **M07 (regresión):** la extracción sobre documentos elegidos usa los fragmentos de todo el documento (como el resumen):
  una instrucción genérica no es una consulta de búsqueda. Prueba unitaria nueva.
- **M02, M05 y M07:** `/metrics` publica `process_max_rss_bytes` (preparación de la fase H).
- **Pruebas:**
  - M02 backend 79/79 (disponibilidad, BFF, motor de edición con PDF reales y sabotaje detectado); Vitest 19/19.
  - E2E con navegador real `scripts/m02_e2e.sh portal`: 12/12 (login seguro, carga múltiple, visor y descarga idéntica,
    chat con cita que abre la página, editor → validación → confirmación → versión 2 → reindexado, comparar y recuperar,
    informe, dividir, temas y móvil, aislamiento entre usuarios, limpieza). `outage` (M00 parado): 1/1.
  - Fallos reales encontrados y corregidos con la E2E: carrera al recargar el borrador en PDF.js, `data-testid`
    duplicado, desbordamiento horizontal en móvil, extracción sin evidencia en M07.
- **Regresión:** `validate.sh` 526 passed, 6/6 PASS (recursos ajenos sin cambios: 86 contenedores, 40 redes, 70
  volúmenes); E2E M01 17/17, M03 5/5, M04 8/8, M05 4/4, M07 9/9, M02 12/12; aislamiento M02 (M00, M01 y M02 parados por
  turnos) correcto.

### Fase H — M01 panel de administración con métricas reales (2026-12-05)

- **M01 0.2.0:** acceso solo para administradores (sesión de M14, cookie `HttpOnly`/`SameSite=Strict`, CSRF), menú de 9
  entradas (Panel principal, Estado de servicios, Almacenamiento, Procesamiento PDF, Motor de IA, Usuarios y permisos,
  Monitorización, Logs y auditoría, Configuración), autorrefresco 1–10 s sin solapamientos.
- **Métricas reales (ADR-025):** contratos `documents/docintel/vectors/rag/iam.stats` leídos con la identidad de servicio
  de M01, `/metrics` y sonda de cada módulo vía el registro de M00, servidor desde `/proc` y `statvfs`. 18 indicadores
  `AVAILABLE` con valores reales; una fuente caída se muestra como no disponible, nunca estimada.
- **Usuarios y auditoría** con el token del administrador (M14 autoriza y audita).
- **CR-0005 aplicada** en M01 (overview) y M02 (disponibilidad): núcleo no accesible tras 2 fallos seguidos.
- **M01 y M02** se vuelven a registrar en M00 cuando cambia la versión de su manifiesto.
- **Prueba inestable de autorrefresco (fase D) resuelta:** ventana de 6,2 s; las recargas no se solapan.
- **Pruebas:** backend M01 70 (incluye `test_m01_admin.py`), Vitest 36; E2E M01 con navegador 20/20 (vistas admin con
  datos reales, alta/desactivación de usuario, auditoría, API cerrada sin sesión); aislamiento M01 (M00 parado) 18/18.
- **Regresión:** `validate.sh` 537 passed, 6/6 PASS (recursos ajenos sin cambios); E2E M03 5/5, M04 8/8, M05 4/4,
  M07 9/9, M02 12/12; aislamiento M02 correcto.

### Ampliación — Proveedor de LLM configurable desde M01 (2026-12-05)

- **M07 0.2.0** (ADR-026): adaptadores Ollama/OpenAI/Azure OpenAI/Anthropic/Bedrock (SigV4)/Gemini/compatibles con
  OpenAI; configuración versionada (migración `0002_llm_config`: `llm_configs`, `llm_config_events`); credenciales
  cifradas (Fernet, secreto `cdip_m07_llm_key`); prueba real con latencia; activación en caliente con vuelta atrás;
  confirmación obligatoria para proveedores externos; auditoría en M07 y M14; contratos `rag.llm-config@1.0.0` y
  `rag.llm-test@1.0.0`; se excluyen los modelos de embeddings de la lista; re-registro en M00 al cambiar de versión.
- **M01 0.3.0:** panel «Proveedor del modelo de lenguaje» en Motor de IA; proxy `/api/v2/admin/ai/*` con el token del
  administrador; el grafo de módulos ya no queda tapado por el panel de eventos.
- **Fallo encontrado por las pruebas y corregido:** la política anti-SSRF dejaba pasar IP literales en el endpoint
  (`PolicyError` heredaba de `ValueError` y se capturaba); solo las frenaba la resolución DNS.
- Los proveedores externos no se han validado con credenciales reales (no se han facilitado): sus adaptadores se
  prueban con el formato de cada API y quedan **pendientes de validación** con credenciales.
