# M04 — Inteligencia documental

| Campo | Valor |
|---|---|
| ID / slug | `M04` / `document-intelligence` |
| Versión | 0.1.0 |
| Estado | Implementado (CR-0007, fase D) |
| Paquete | `cdip_docintel` (`modules/m04_document_intelligence/backend/cdip_docintel`) |
| Servicio | `cdip-m04`, **sin puertos en el host**; redes `cdip-net` y `cdip-data-internal` |
| Datos | Base de datos y esquema `cdip_m04` en `cdip-pg` (ADR-021). Los PDF originales nunca se copian de forma persistente: se descargan a un `tmpfs`, se verifican por SHA-256 y se borran al terminar |
| Contratos | `docintel.job`, `docintel.chunk`, `docintel.event` y `docintel.stats`, todos `@1.0.0`. Consume `documents.lifecycle-event@^1.1` e `iam.introspection@^1.0` |

## Funciones

- **Consumo de eventos de M03 (pull):** `document.stored` y `document.version_added` crean un trabajo por
  (documento, versión), idempotente; `document.purged` borra todos los datos derivados y publica
  `docintel.document-removed`. El desplazamiento se guarda en la misma transacción que el efecto.
- **Procesamiento asíncrono:** cola en PostgreSQL (`FOR UPDATE SKIP LOCKED`), concurrencia configurable (1 por defecto),
  progreso real por página (`pages_done`/`pages_total`, etapa en español), reintentos controlados de errores transitorios
  (espera lineal, `max_attempts`), errores permanentes con motivo en español, reintento manual por el propietario o un
  administrador, y reanudación tras reinicio de los trabajos interrumpidos.
- **Extracción en proceso hijo** (`extract_worker`) con `RLIMIT_AS`, `nice` y tiempo máximo. Por página: texto, líneas
  con coordenadas (puntos PDF, origen arriba a la izquierda), tablas celda a celda (pdfplumber), cajas de imágenes.
  Documento: diccionario Info, presencia de XMP, fuentes, campos de formulario, estructura (títulos por tamaño de fuente).
- **OCR automático:** las páginas con menos de `min_text_chars` caracteres se renderizan con PDFium y se reconocen con
  Tesseract 5 (`spa+eng`), con confianza media por página. Sin OCR, la página queda `empty`: nunca se inventa texto.
- **Fragmentación semántica:** por párrafos y frases, tamaño y solapamiento configurables; **un fragmento nunca cruza de
  página**, conserva su caja, su sección y su origen (`text`/`ocr`). Identificador estable
  `uuid5(documento:versión:página:ordinal)`.
- **Outbox `docintel.event@1.0.0`** para M05: `docintel.chunks-ready`, `docintel.processing-failed`,
  `docintel.document-removed`.
- **Inmutabilidad:** M04 solo hace GET a M03 con su identidad de servicio; el original no se modifica (verificado por
  SHA-256 antes y después en las pruebas).

## API v1 (todas requieren identidad M14; fail-closed)

| Método y ruta | Acceso |
|---|---|
| `GET /api/v1/jobs[?document_id=]` | Usuario: solo sus documentos. Servicio: todos |
| `POST /api/v1/jobs/{doc}/{v}/retry` | Propietario o administrador (servicios no) |
| `GET /api/v1/documents/{doc}/versions/{v}` y `/pages[?page=]`, `/chunks`, `/tables` | Propietario o servicio; a otros usuarios, 404 |
| `GET /api/v1/events?after=&limit=` | Solo servicios (M05) |
| `GET /api/v1/stats` | Servicios y administradores |
| `GET /health/live`, `/health/ready`, `/metrics` | Sin autenticación (sin datos de documentos) |

`/health/ready` comprueba base de datos, repositorio, identidad, OCR (Tesseract) y núcleo.

## Limitaciones conocidas

- Los PDF cifrados con contraseña de apertura no se procesan (motivo `encrypted`); no se intenta eludir la protección.
- La detección de títulos es heurística (tamaño de fuente ≥ 1,25 × mediana del cuerpo).
- OCR sin GPU: del orden de segundos por página a 200 ppp; un trabajo a la vez por defecto para no saturar el VPS.

## Pruebas

- Unitarias (`modules/m04_document_intelligence/tests`): configuración fail-closed, API sin base de datos, extractor sobre
  un corpus sintético (texto con XMP y fuentes incrustadas, tabla, imagen, formulario, escaneado, cifrado, corrupto,
  límite de memoria), fragmentación, descarga verificada y contratos.
- Integración (`scripts/cdip_db_integration.sh m04_document_intelligence /module/tests`): PostgreSQL real, proceso
  de extracción real y Tesseract real dentro de la imagen; incluye las unitarias (en el host la prueba de OCR se omite
  porque Tesseract solo existe en la imagen).
- E2E operativa (`scripts/m04_e2e.sh`): subida real a M03 con un usuario de M14 → procesamiento por `cdip-m04`.

## CR-0009 — Multiformato y archivos masivos

**0.2.0.** Extractores independientes en `extractors/`; datos tabulares en Parquet (`tabular.py`); consulta determinista
(`query.py`: `POST .../versions/{v}/query`), filas de un dataset, cancelación (`POST /api/v1/jobs/{d}/{v}/cancel`).
`page` es la unidad (página, hoja, diapositiva, sección o bloque). Volumen propio `cdip-m04-data`.
Evaluación: [TABULAR_ENGINE_EVALUATION.md](../architecture/TABULAR_ENGINE_EVALUATION.md).
