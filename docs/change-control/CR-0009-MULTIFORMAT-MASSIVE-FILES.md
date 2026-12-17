# CR-0009 — Inteligencia documental multiformato y archivos masivos

| Campo | Valor |
|---|---|
| Estado | **Aprobado · aplicado** (2026-12-17) |
| Módulos afectados | M03 0.2.0, M04 0.2.0, M05 0.2.0, M07 0.3.0, M02 0.3.0, M01 0.4.0. M00 y M14 sin cambios. Siguen siendo ocho módulos |
| Solicitado por | Responsable del proyecto CDIP («CDIP — CR-0009: Inteligencia documental multiformato y archivos masivos», 20 requisitos) |
| Aprobado por | Responsable del proyecto CDIP (misma instrucción: «Formaliza CR-0009 y los ADR necesarios») |
| ADR | ADR-027 (datos tabulares separados de la información semántica), ADR-028 (multiformato sin límite fijo, cargas reanudables) |

## Motivo

La plataforma solo admitía PDF, con un límite fijo de 100 MiB por archivo (máximo configurable 2 GiB), carga en una única
petición y extracción en memoria. Las hojas de cálculo grandes no podían consultarse con exactitud.

## Cambio

- **M03:** PDF, XLSX, XLS, DOCX, PPTX, CSV, TXT, MD, JSON y XML validados **por contenido** en un subproceso aislado
  (`filecheck.py`). Ajustes de almacenamiento en BD (sin límite fijo por archivo, cuotas global y por usuario, espacio
  libre mínimo, bloque, caducidad, formatos, límites de descompresión) editables solo por ADMINISTRADOR y auditados.
  Sesiones de carga reanudables por bloques (`uploads.py`). El contenido se sirve con su tipo real. Migración 0002.
- **M04:** extractores independientes (`extractors/`), salida NDJSON persistida por lotes; datos tabulares en Parquet
  (DuckDB) con la fila de origen; solo un perfil por hoja es contenido semántico; consulta determinista con cita de
  hoja, rango y celdas; lectura de filas citadas; cancelación; volumen propio `cdip-m04-data`. Migración 0002.
- **M05:** indexación por bloques de 256 fragmentos (memoria acotada), `locator`, cancelación. Migración 0002.
- **M07:** cálculos delegados en M04 mediante un planificador por reglas sobre los valores reales (el modelo de lenguaje
  no calcula; si la columna o el filtro son ambiguos, pregunta); citas con localizador; documentos grandes muestreados
  por bloques.
- **M02:** «Adjuntar archivos», carga reanudable con cancelación y reanudación, progreso por etapas con cancelar y
  reintentar, visor de formatos no PDF con las filas citadas; editor solo para PDF.
- **M01:** «Archivos y cargas» (en «Almacenamiento»).

## Contratos (nuevos; ninguno publicado se modifica)

`documents.document@1.2.0`, `documents.document-version@1.2.0`, `documents.stats@1.1.0`, `documents.upload-session@1.0.0`,
`documents.storage-settings@1.0.0`, `docintel.chunk@1.1.0`, `docintel.dataset@1.0.0`, `docintel.dataset-rows@1.0.0`,
`docintel.table-query@1.0.0`, `docintel.table-result@1.0.0`, `vectors.search-result@1.1.0`, `rag.message@1.1.0`,
`rag.conversation@1.1.0`, `rag.stream-event@1.1.0`. Los resultados de documentos PDF siguen cumpliendo las versiones 1.0.0.

## Cambios en pruebas existentes (por requisito, no para ocultar fallos)

- Límite fijo de 100 MiB (unitarias y aisladas de M03, compose): ahora 0 = sin límite fijo; se comprueba que un archivo
  mayor de 100 MiB se acepta y que el máximo, si el administrador lo fija, se aplica.
- La E2E de M02 rechazaba un `.txt`: ahora es un formato admitido; se rechaza un `.exe`.
- Textos «Cargar PDF» y «Visor PDF» → «Adjuntar archivos» y «Visor».
- Salida del extractor de M04: de un JSON único a NDJSON (cambia el ayudante de la prueba, no las comprobaciones).
- Listas de contratos, migraciones y volúmenes: se añaden los nuevos.

## Fallos encontrados durante la implementación y corregidos

| Fallo | Causa raíz | Corrección |
|---|---|---|
| Ajustes del administrador ignorados al reiniciar | Se cargaban después de abrir el servicio | Carga dentro de la conexión a la BD (`db.on_connect`) |
| XLS válido rechazado | Se buscaba «Book», que no aparece en «Workbook» en UTF-16 | Se buscan ambos nombres de flujo |
| XML con registros no formaba datos | La raíz vaciada se trataba como documento sin hijos | Contador de hijos |
| M05 cargaba todos los vectores en memoria | Indexación sin bloques | Bloques de 256 y activación al final |
| M03, M04 y M05 no actualizaban su registro en M00 | Solo se registraban si no existían | Se vuelven a registrar al cambiar de versión |
| La suma filtrada fallaba con 6,5 millones de filas | La consulta DuckDB no fijaba `temp_directory` (CWD de solo lectura) y agrupar acumulaba todas las filas de cada grupo | Directorio temporal propio y `min(_row, 5)` |
| Un filtro sobre una columna con miles de valores podía ignorarse (detectado al revisar) | El planificador omitía esas columnas | Filtra por «columna código» explícito o pregunta; nunca devuelve el total sin filtrar |
| Manifiesto de M03 corrupto (detectado por la puerta de calidad) | Reemplazo de texto demasiado amplio | Corregido; `validate.sh` en verde |

## Análisis de impacto y recuperación

- **Datos existentes:** las migraciones solo añaden columnas, tablas y valores permitidos. Recuentos de documentos,
  versiones, fragmentos y conversaciones idénticos antes y después. Copia previa con `pg_dump` en
  `reports/local/backups/`.
- **Recursos:** M03 1 CPU/768 MiB; M04 añade el volumen `cdip-m04-data`. Ningún puerto nuevo en el host.
- **Seguridad:** validación por contenido en subproceso con límites; macros, objetos y enlaces externos solo se
  detectan; XML sin DTD ni entidades; bombas ZIP rechazadas; SQL generado solo desde una especificación validada y con
  parámetros; ajustes restringidos a ADMINISTRADOR.
- **Reversión:** imágenes anteriores conservadas (M03/M04/M05 0.1.0, M07 0.2.0, M02 0.2.1, M01 0.3.0). Volver atrás con
  documentos no PDF ya guardados exige restaurar la copia de la base de datos.

## Limitaciones conocidas

- Una tabla por hoja (la primera fila no vacía como cabecera). Las fórmulas se leen por su valor almacenado.
- El planificador de cálculos admite suma, media, mínimo, máximo, recuento, distintos, filtros por valores y fechas y una
  agrupación; preguntas más complejas se piden aclarar.
- Un documento de **texto** muy grande se indexa entero y en CPU tarda horas (≈0,85 s por fragmento de 900 caracteres);
  el progreso es real y se puede cancelar. Los datos tabulares no tienen este coste porque solo se indexa su perfil.
- Un objeto JSON (no un array) de más de 64 MiB no se procesa.
- Los documentos no PDF se comparan por sus líneas extraídas; en hojas de cálculo eso es el perfil, no las celdas.

## Evidencias

| Prueba | Resultado |
|---|---|
| `scripts/validate.sh` | 6/6; 599 superadas, 1 omitida (OCR solo en la imagen) |
| M03 aisladas con PostgreSQL real | 17 integración + 8 cargas/administración + fases escritura, reinicios, SIGKILL y BD caída |
| M04 / M05 / M07 integración real | 48 / 25 / 88 |
| Frontends (Vitest) | M02 32, M01 37 |
| E2E en la plataforma desplegada | M01 24 (2 omitidas), M02 15 (1 omitida), M03 5 (1 omitida), M04 8, M05 4, M07 9 |
| `scripts/system_tests.sh` | 6 fases y endurecimiento, rc=0 |
| `scripts/formats_test.sh` (10 formatos en la plataforma, generados con sus librerías habituales) | 10/10 PASS |
| Archivos masivos (>500 MB, >100 MB) | PASS; ver «Archivos masivos» |

## Archivos masivos

`scripts/massive_files_test.sh` contra la plataforma desplegada, a través del BFF (cargas por bloques de 8 MiB):

| Archivo | Tamaño | Carga (+ verificación) | Procesamiento | Resultado comprobado |
|---|---|---|---|---|
| CSV, 6 520 000 filas | 521,2 MiB | 16,1 s + 1,5 s; **cortada a mitad y reanudada** desde el byte 276 824 064 | 173,8 s; 2 fragmentos (perfil) | Suma 163 027 758 968,35 (E2:E6520001, 15,0 s) y suma filtrada «región Norte» 40 757 796 284,58, ambas iguales a las calculadas al generar |
| XLSX, 800 000 filas | 141,3 MiB | 3,6 s + 1,3 s | 26,3 s (calamine) | Suma 3 596 987 568,6 (C2:C800001, 1,1 s) |
| PDF, 100 páginas con imagen | 106,5 MiB | 2,2 s + 1,7 s | 31,2 s; 100 fragmentos | Texto de la última página correcto |

Memoria máxima muestreada cada 3 s: M02 90 MiB, M03 102 MiB, M04 515 MiB (de 2 GiB), M05 60 MiB, M07 61 MiB; sin
reinicios ni OOM.
