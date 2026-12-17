# M03 — Repositorio documental

| Campo | Valor |
|---|---|
| ID / slug | `M03` / `document-repository` |
| Versión | 0.1.0 |
| Estado | Implementado y **cerrado** (CR-0006, 2026-12-04). **Escrituras bloqueadas hasta M14.** |
| Criticidad | high |
| Paquete | `cdip_documents` (`modules/m03_document_repository/backend/cdip_documents`) |
| Servicios | `cdip-m03` (API) y `cdip-m03-db` (PostgreSQL 16.16 Alpine, fijado por digest). **Sin puertos en el host** (D4). |
| Datos propios | Esquema `cdip_m03` en su propia instancia (D1) y volúmenes `cdip-m03-blobs` y `cdip-m03-db-data` (D2) |
| Contratos publicados | `documents.document`, `documents.document-version`, `documents.ingest-request`, `documents.lifecycle-event`, `documents.integrity-report` y `documents.stats`, todos `@1.0.0` |
| Contratos consumidos | `core.*@^1.0` |
| Decisiones | D1–D5 aprobadas el 2026-12-04; DP-001, DP-002 y DP-005; ADR-018 |

## Arquitectura

```
                     cdip-net (red compartida CDIP)
  M00 ◄── registro / contratos / sondeo ──┐
  M02, M04, M16 (futuros) ── HTTP v1 ──►  cdip-m03   (FastAPI, no root, read-only, sin depends_on, sin puertos)
                                             │  cdip-m03-internal (internal: true; solo M03)
                                             ▼
                                       cdip-m03-db  (esquema cdip_m03; rol de aplicación sin privilegios)
  Volúmenes: cdip-m03-blobs (contenido) · cdip-m03-db-data (metadatos)
```

- **Desacoplamiento:** M03 no importa código de otros módulos (ARCH002). Ningún otro módulo puede alcanzar su base de datos, que
  no es resoluble desde `cdip-net`.
- **Autorregistro en M00:**
  1. manifiesto mínimo, sin contratos ni eventos;
  2. publicación de los 6 contratos;
  3. manifiesto completo;
  4. paso a `starting`.

  M00 lo promueve a `running` cuando su readiness es `ok`.
- **Readiness `ok` solo si** la base de datos, el almacenamiento (incluido el espacio libre mínimo) y M00 están
  disponibles. Si falta alguno, es `degraded`. M00 nunca ve a M03 como sano sin base de datos.
- **Mantenimiento en segundo plano:**
  - reconexión a la base de datos;
  - reconciliación al arrancar y periódica;
  - verificación SHA-256 periódica con velocidad limitada;
  - purga por retención.

## Almacenamiento e integridad

| Aspecto | Diseño |
|---|---|
| Direccionamiento | `objects/<owner_key>/<ab>/<cd>/<sha256>`. `owner_key` es el SHA-256 truncado del propietario; ninguna ruta sale de datos del usuario. |
| Duplicados | Se detectan **por propietario**: el mismo contenido de dos usuarios se guarda dos veces y ninguno recibe señal del otro. |
| Escritura atómica | Streaming a `tmp/*.part` con hash en vuelo, `fsync`, `rename` atómico al destino, `fsync` del directorio y commit de los metadatos, todo bajo un bloqueo consultivo por contenido |
| Escritura incompleta | Cualquier fallo borra el temporal. Tras una caída del proceso, la reconciliación de arranque elimina los temporales y los ficheros sin metadatos **anteriores al arranque**, nunca cargas posteriores. |
| Consistencia | Ningún metadato apunta a un fichero no escrito por completo. `GET /api/v1/consistency` informa de las divergencias sin modificar nada. |
| Lectura | Se verifica el SHA-256 en streaming y el último bloque solo se entrega si el hash coincide. Un fichero corrupto **nunca se entrega completo**: se pone en cuarentena y se generan los eventos correspondientes. |
| Verificación periódica | Recalcula los hashes con velocidad limitada (20 MiB/s por defecto). Un contenido alterado o ausente pasa a cuarentena. |
| Reparación | Volver a subir el contenido original verificado restaura el fichero. `release` solo libera la cuarentena si el hash vuelve a coincidir. |
| Base de datos | Checksums de datos activados (`--data-checksums`), versiones inmutables (trigger), auditoría de solo inserción (triggers que bloquean `UPDATE`, `DELETE` y `TRUNCATE`), outbox transaccional y migraciones inmutables (verificadas por SHA-256) |

## Ciclo de vida

```
stored ──archive──► archived ──restore──► stored
stored | archived | quarantined ──delete──► deleted ──restore──► stored
deleted ──purge (sistema, tras la retención)──► purged   (lápida: título vacío, sin contenido)
stored | archived ──(fallo de integridad)──► quarantined ──release──► stored
```

- La retención legal (`legal_hold`) bloquea `delete` y `purge`.
- Cualquier transición no listada devuelve 409 y queda **auditada** en su propia transacción.
- La purga borra el contenido cuando ya no lo referencia ninguna versión.

## Seguridad

- **Escrituras bloqueadas en código** (`policy.INGESTION_ALLOWED = False`) hasta M14:
  - las 7 rutas de escritura devuelven 403 `ingestion_disabled` sin leer el cuerpo ni tocar la base de datos;
  - no existe ninguna variable de entorno que las habilite;
  - las escrituras solo se validan en el entorno aislado (`scripts/m03_isolated_tests.sh`).
- **Validación real del PDF**, nunca por extensión, en un **subproceso** con:
  - `python -I`;
  - límites de memoria (192 MiB), CPU (15 s), ficheros abiertos y escritura de ficheros (`RLIMIT_FSIZE=0`);
  - timeout de 20 s.

  La cabecera `%PDF-` debe estar en el byte 0 y el fichero debe terminar en `%%EOF`, lo que rechaza los políglotas por
  prefijo y por sufijo. Después se analiza con pypdf. Se rechazan los ficheros vacíos, sin páginas, truncados o mal formados.
- **Contenido activo** (JavaScript, `OpenAction`, `AA`, `Launch`, ficheros incrustados, RichMedia y XFA): solo se detecta y se
  informa en `active_content`. **Nunca se ejecuta, renderiza ni extrae.**
- **Descarga:** como adjunto, con `Content-Security-Policy: sandbox` y `nosniff`.
- **Nombres de fichero:** saneados y solo para mostrarse. Ninguna ruta del disco procede de entradas del usuario, lo que
  impide el path traversal.
- **Base de datos:**
  - rol `cdip_m03_app` sin privilegios de superusuario, creación de bases de datos o roles, ni `BYPASSRLS`;
  - sin `CONNECT` a otras bases de datos;
  - autenticación SCRAM-SHA-256;
  - contraseñas en secretos de Docker (`secrets/`, fuera de Git).
- **Red:** M03 no envía documentos a ningún servicio externo. Su base de datos vive en una red interna y sin salida.
- **Contenedores:** no root, `read_only`, `cap_drop: ALL`, `no-new-privileges` y límites de CPU, memoria y PIDs.

## API v1

| Método y ruta | Descripción |
|---|---|
| `GET /health/live`, `/health/ready` y `/metrics` | Salud (contrato `core.health-report`) y métricas `cdip_m03_*` |
| `GET /api/v1/config` | Límites vigentes e `ingestion_allowed` |
| `GET /api/v1/documents` | Listado paginado por cursor (`limit`, `cursor`, `state`, `tag`) |
| `GET /api/v1/documents/{id}`, `/versions`, `/versions/{v}/content` e `/integrity` | Lecturas siempre limitadas al propietario: el documento de otro usuario responde 404, sin revelar que existe |
| `GET /api/v1/events?after=` | Eventos `documents.lifecycle-event` del outbox |
| `GET /api/v1/stats` y `/api/v1/consistency` | Totales sin identificadores y comprobación de consistencia |
| `POST /api/v1/documents` (PDF en el cuerpo; metadatos en `X-CDIP-Metadata` como base64url JSON; `X-Content-SHA256` opcional) | **403 hasta M14** |
| `POST /documents/{id}/versions`, `PATCH /documents/{id}`, `POST /documents/{id}/archive\|restore\|release` y `DELETE /documents/{id}` | **403 hasta M14** |

Los errores siguen el formato `{"error": {"code", "message" (es-ES), "correlation_id", "detail"?}}`.

## Configuración

Ver `modules/m03_document_repository/config/README.md`. Los valores aprobados son 100 MiB por documento, 20 GiB de cuota y
30 días de retención, todos configurables.

## Pruebas

| Nivel | Dónde | Qué cubre |
|---|---|---|
| Unitarias | `modules/m03_document_repository/tests/` | Bloqueo de escrituras, configuración, corpus PDF hostil, sandbox, almacenamiento, ciclo de vida y contratos |
| Integración en proceso | `tests_isolated/test_inprocess.py` (PostgreSQL y ficheros reales) | Ida y vuelta, duplicados por propietario, concurrencia, versiones, retención, corrupción, ficheros ausentes, caída entre fichero y commit, cuota, disco lleno real (tmpfs), privilegios mínimos e inmutabilidad |
| Servicio | `tests_isolated/test_service.py` contra el contenedor de pruebas | Streaming de 100 MiB, persistencia tras reiniciar la aplicación y la base de datos, `SIGKILL` durante una carga, y caída y recuperación de la base de datos |
| Plataforma | `tests/platform/test_m03_integration.py` y `test_compose_resolved.py` | Registro en el M00 real, contratos, rechazo mientras esté `planned`, aislamiento y Compose |
| E2E | `scripts/m03_e2e.sh` sobre el despliegue | Escrituras bloqueadas, base de datos inaccesible desde `cdip-net`, sin puertos, registro y visibilidad en M01 |
| Aislamiento | `scripts/m03_isolation_check.sh` | Caídas de M00, `cdip-m03-db` y `cdip-m03` |

## Limitaciones

- **Sin escrituras en el despliegue** hasta M14. Hoy el repositorio operativo está vacío por diseño.
- Hasta M14 el sujeto técnico es `operator:local`.
- Los eventos se consumen por *pull* (`/api/v1/events`); no hay broker (Valkey, DP-003, en M04).
- Antivirus fuera de alcance (ClamAV pendiente de decisión).
- Integrar M03 en el portal de M02 y en el indicador de M01 requiere CR propias.

## CR-0009 — Multiformato y archivos masivos

**0.2.0.** Formatos validados por contenido (`pdfcheck.py`, `filecheck.py`); ajustes de almacenamiento en BD
(`limits.py`, sin límite fijo por archivo); sesiones de carga reanudables (`uploads.py`: `POST/GET/PUT/DELETE
/api/v1/uploads`, `/complete`); `GET/PUT /api/v1/admin/storage-settings` (ADMINISTRADOR).
