# CR-0008 — M02: adjuntar PDF sin salir de la conversación, progreso real por etapas y respuestas en Markdown seguro

| Campo | Valor |
|---|---|
| Estado | **Aprobado · aplicado** (2026-12-09) |
| Módulo afectado | M02 Asistente cognitivo (0.2.0 → 0.2.1). Ningún fichero protegido de M00; ningún otro módulo |
| Solicitado por | Responsable del proyecto CDIP (auditoría de M02 del 2026-12-09) |
| Aprobado por | Responsable del proyecto CDIP: instrucción «Audita M02 Cognitive Assistant y reproduce los problemas pendientes […] formaliza los cambios mediante CR» |
| Fecha de aprobación | 2026-12-09 |

## Motivo

La auditoría del 2026-12-09 reprodujo en un navegador real (Chromium/Playwright, contra la plataforma desplegada) estos problemas:

| Id | Problema reproducido | Evidencia de la reproducción |
|---|---|---|
| R1 | «Adjuntar PDF» sacaba al usuario del chat (iba a «Cargar PDF»). Al volver, la pregunta escrita y la selección de documentos se habían perdido. | Tras volver: `chat-input` = `""` |
| R2 | Al reabrir una conversación no se recuperaba la selección de documentos, aunque M07 la guarda en cada mensaje (`document_ids`). Las preguntas siguientes se hacían sobre todos los documentos. | Botón «📎 Elegir documentos» con `document_ids` guardados = 1 |
| R3 | Las respuestas mostraban el Markdown del modelo en crudo (`**Síntesis:**`, `- [1] …`): no había listas ni negritas. | `R4_has_raw_markers: true`, 0 elementos `<li>` |
| R4 | El progreso de procesamiento era un único porcentaje: no distinguía subida, extracción de texto e indexación. M04 (páginas) y M05 (fragmentos) ya publicaban ese avance real. | Sin detalle por etapa en el portal |

No se reprodujo ningún problema con «Nueva conversación» tras el primer mensaje: la vista se reinicia correctamente.

## Cambio

Solo en M02 (frontend y BFF):

1. **Adjuntar desde el chat.** El botón abre el selector de archivos dentro de la propia conversación.
   - La cola de carga se comparte con «Cargar PDF» (hook `useUploadQueue`): mismas comprobaciones en el navegador, progreso real de subida y máximo 2 cargas simultáneas.
   - El documento guardado se añade a la selección.
   - Mientras un documento seleccionado no está listo, el envío se bloquea con un aviso y la pregunta se conserva.
2. **Borrador por conversación** (pregunta, selección y tarea) en `sessionStorage` de la pestaña: sobrevive a cambiar de vista y a recargar.
3. **Recuperación de la selección** al reabrir una conversación, a partir de los `document_ids` de su última pregunta. Los documentos borrados se descartan.
4. **Progreso real por etapas** («Subida», «Extracción de texto: página x de y», «Indexación para la búsqueda: fragmento x de y»), en «Cargar PDF» y en el chat.
   - El BFF añade `done`/`total` a cada etapa de `GET /api/v2/documents/{id}/processing`, a partir de los trabajos de M04 (`pages_done`/`pages_total`) y M05 (`chunks_done`/`chunks_total`) de la versión actual.
   - Este endpoint es interno del portal y no es un contrato publicado.
5. **Markdown seguro** (`frontend/src/markdown.ts`), sin dependencias nuevas.
   - Admite: párrafos, encabezados, listas (también anidadas y numeradas), citas, código, separadores, tablas, negrita, cursiva y código en línea.
   - El texto se convierte en elementos React: nunca se interpreta HTML (no hay `innerHTML`). Los enlaces del modelo se reducen a su texto. Solo las citas `[n]` reales son enlaces, y abren el documento, la versión y la página.
   - Se aplica también a la respuesta mientras llega en streaming.
   - Se elimina `splitCitations` (sustituida, sin uso).

## Análisis de impacto

- **Contratos:** ninguno nuevo ni modificado. M02 sigue consumiendo `rag.*@^1.0` y `documents.document@^1.1`.
  - M07 ya filtra por `document_ids`, y M05 lo aplica en SQL (`c.document_id = ANY($2)`).
  - No cambia M03, M04, M05, M07 ni M14.
- **API pública:** solo campos nuevos y opcionales (`done`, `total`) en el estado de procesamiento interno del BFF.
- **Seguridad:**
  - Markdown sin HTML: probado con `<script>`, `<img onerror>` y `javascript:`.
  - Todas las llamadas siguen yendo por el BFF con cookie HttpOnly y CSRF.
  - El borrador solo vive en la pestaña (`sessionStorage`) y no contiene credenciales.
- **Otros módulos:** ninguno. Siguen siendo ocho módulos y no hay ninguno nuevo.
- **Recursos y despliegue:** imagen `cdip-m02:0.2.1`. M02 se vuelve a registrar en M00 al cambiar de versión. Sin migraciones ni datos nuevos.

## Plan de pruebas y regresión

- **Unitarias:** Vitest (Markdown, XSS y renderizado) y backend M02 (`done`/`total` del estado de procesamiento).
- **E2E real** (`scripts/m02_e2e.sh portal`), nueva prueba `test_05b`:
  - adjuntar en el chat conservando conversación, pregunta y selección;
  - envío bloqueado hasta que el documento esté listo;
  - el borrador sobrevive al cambio de vista;
  - el RAG usa solo el documento seleccionado: un documento no seleccionado lo contradice a propósito («treinta» frente a «sesenta días»);
  - citas con documento, versión y página;
  - Markdown seguro con el modelo real;
  - el historial persiste tras recargar sin borradores.
- **`test_03`** comprueba el progreso por etapas («página 3 de 3», «fragmento n de n»).
- **Regresión** de los ocho módulos: `validate.sh`, E2E de M01, M02, M03, M04, M05 y M07, y pruebas de sistema.

## Plan de vuelta atrás

`git revert` del commit y `docker compose -p cdip up -d --build cdip-m02`. La imagen anterior `cdip-m02:0.2.0` sigue disponible localmente. No hay datos que migrar.

## Evidencias (tras la implementación)

Todas ejecutadas el 2026-12-09 contra la plataforma desplegada con M02 0.2.1:

| Suite | Resultado |
|---|---|
| Backend M02 (`.venv`) | 77 passed |
| Vitest (dentro de la build Docker) | 29 passed (9 de Markdown, 2 de renderizado seguro/XSS) |
| `scripts/validate.sh` | RESULT: PASS · 6/6 controles · 561 passed, 1 skipped |
| E2E M02 (`portal`, Chromium real) | 13 passed, 1 skipped (fase `outage`), dos ejecuciones seguidas |
| E2E M01 / M03 / M04 / M05 / M07 | 23 (2 skipped) / 5 (1 skipped) / 8 / 4 / 9 passed |
| Integración real M07 (PostgreSQL + Ollama) | 20 passed |
| Pruebas de sistema (`scripts/system_tests.sh`) | 6/6 fases, rc=0 |
| Recursos ajenos (`protected_resources_check.sh compare`) | 86 contenedores, 40 redes y 70 volúmenes sin cambios |

Evidencia funcional de `test_05b`:
- adjuntar en el chat sin cambiar de ruta ni de conversación, con la pregunta conservada;
- envío bloqueado mientras el documento se procesaba (`waiting_gate_seen: true`, 41,9 s hasta «Listo»);
- respuesta acotada «El plazo de pago a proveedores es de sesenta días naturales [1].», con la cita a `pagos`, versión 1, página 1;
- ninguna cita al documento no seleccionado, que dice «treinta»;
- resumen del modelo real mostrado como lista;
- historial y selección recuperados tras recargar sin borradores.

Capturas: `reports/local/m02-e2e/portal/portal-05b-*.png`.

Las E2E reactivan las cuentas de laboratorio `e2e.portal.*` y `sys.lab.*`. Se han vuelto a desactivar con `admin` a través de M14, y sus sesiones dejan de ser válidas.
