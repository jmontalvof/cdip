# M01 — Dashboard administrativo

Audiencia: operadores y administradores. Está separado del futuro portal del usuario final (ADR-017,
[USER_PORTAL_SEPARATION.md](../architecture/USER_PORTAL_SEPARATION.md)).

| Campo | Valor |
|---|---|
| ID / slug | `M01` / `dashboard` |
| Versión | 0.3.0 (fase H + configuración del proveedor de LLM en «Motor de IA») |
| Criticidad | medium |
| Paquete backend | `cdip_dashboard` (`modules/m01_dashboard/backend/cdip_dashboard`) |
| Frontend | React 19 + TypeScript 6 + Vite 8 (`modules/m01_dashboard/frontend`), compilado y probado dentro de Docker |
| Servicio | `cdip-m01` → `127.0.0.1:17001` (solo loopback; acceso remoto por túnel SSH) |
| Datos propios | Ninguno (buffer de eventos en memoria) |
| Contratos publicados | `dashboard.overview@2.0.0`, `dashboard.event@1.0.0` |
| Contratos consumidos | `core.*` de M00, `documents.stats`, `docintel.stats`, `vectors.stats`, `rag.stats`, `iam.stats`, `iam.introspection`, `iam.user` e `iam.audit-event` (`@^1.0`) |

## Administración (fase H)

- **Acceso solo para administradores:** inicio de sesión con M14 (rol `ADMINISTRADOR`; un usuario normal recibe un
  rechazo y no se crea sesión). Cookie `HttpOnly` + `SameSite=Strict`; CSRF con `X-CDIP-Request` y `Origin`.
- **Menú:** Panel principal · Estado de servicios · Almacenamiento · Procesamiento PDF · Motor de IA · Usuarios y
  permisos · Monitorización · Logs y auditoría · Configuración.
- **Métricas reales** (`metrics.py`, cada 2 s en segundo plano; cada fuente es independiente):
  - estadísticas de M03 (almacenamiento, integridad), M04 (trabajos, páginas, OCR), M05 (índice, búsquedas), M07
    (modelos, consultas, latencias, salvaguardas) y M14 (sesiones, accesos denegados), leídas con la identidad de
    servicio de M01;
  - `/metrics` y sonda de disponibilidad de cada módulo registrado (memoria del proceso, tiempo en marcha, peticiones,
    latencia). M00 está congelado y no publica memoria: se muestra «no publicado»;
  - servidor: CPU, carga, memoria y tiempo encendido desde `/proc`, y disco con `statvfs` (solo lectura);
  - una fuente que no responde se muestra como «no responde»; nunca se estima un valor.
- **Usuarios y permisos:** alta, rol, activación, desbloqueo y restablecimiento de contraseña con el token del propio
  administrador (M14 autoriza y audita). Nunca se puede retirar al último administrador activo.
- **Motor de IA → Proveedor del modelo de lenguaje:** selección de proveedor (Ollama local predeterminado, OpenAI, Azure
  OpenAI, Anthropic, AWS Bedrock, Google Gemini o compatible con OpenAI), endpoint, credenciales (campos de contraseña;
  nunca se vuelven a mostrar), modelo preciso y rápido, temperatura, máximo de tokens y tiempo máximo; «Consultar modelos
  disponibles», «Probar conexión» (inferencia real con latencias), «Guardar y activar» (sin reiniciar; confirmación
  obligatoria para proveedores externos) y «Restaurar la configuración anterior», con historial. M01 solo hace de
  interfaz: los adaptadores, el cifrado y la persistencia están en M07 (`/api/v2/admin/ai/*` → M07 con el token del
  administrador).
- **Logs y auditoría:** registro inalterable de M14 y eventos de la plataforma.
- **Autorrefresco** configurable de 1 a 10 s, pausable; las actualizaciones no se solapan.
- **CR-0005 (histéresis):** el núcleo se declara no accesible tras 2 fallos consecutivos; un fallo aislado mantiene la
  última instantánea real y se registra como aviso en el log (aplicado también en M02).
- La API v1 (estado agregado, sin datos personales) sigue siendo pública y de solo lectura en loopback.

- **Panel principal:** el grafo de módulos va primero y su altura descuenta el panel «Actividad y eventos», de modo que
  el panel abierto nunca lo tapa (prueba E2E `test_events_panel_never_covers_the_module_graph`).

## Principios

1. **Solo información real.** Todos los datos proceden de la API v1 y los contratos de M00, o del cgroup propio de `cdip-m01`.
   Los indicadores sin fuente autorizada tienen `value: null` y estado `NOT_IMPLEMENTED` (el módulo proveedor está planificado)
   o `UNAVAILABLE` (el proveedor está implementado pero no publica contrato de métricas).
   El contrato `dashboard.overview` lo impone: un indicador no disponible con valor numérico es inválido, igual que un módulo
   `planned` mostrado como saludable o un grafo que no tenga exactamente 17 nodos.
2. **Desacoplamiento.** No hay imports de `cdip_core` (ARCH002) ni acceso a datos de otros módulos. El navegador solo habla con
   el backend de M01 (mismo origen) y M01 habla con M00 por HTTP en `cdip-net`.
3. **Aislamiento de fallos.** Sin `depends_on`. Si M00 cae, M01 sigue sirviendo: M00 pasa a `ERROR`, los demás módulos a
   `UNKNOWN` (sin datos) y se registra el evento `core.unreachable`. Al volver M00, M01 se recupera y se registra de nuevo automáticamente.
4. **Solo lectura.** Únicamente existen endpoints GET; cualquier otro método devuelve 405. No hay carga documental ni ejecución de agentes.

## Estados visuales

| Estado | Color | Condición (datos de M00) |
|---|---|---|
| `HEALTHY` | verde | registrado, `running` y salud `ok` |
| `PROCESSING` | azul | `discovered`, `registered`, `starting`, `stopping` o salud `inactive` |
| `DEGRADED` | amarillo | `degraded` o `stopped`, salud `degraded`/`unknown`, o implementado pero no registrado |
| `ERROR` | rojo | `failed`, salud `down`, o M00 inaccesible (nodo M00) |
| `NOT_IMPLEMENTED` | gris | `planned` en el catálogo de M00 |
| `UNKNOWN` | gris discontinuo | M00 inaccesible: no se deduce ningún estado |

## API

| Método y ruta | Descripción |
|---|---|
| `GET /health/live` | Liveness |
| `GET /health/ready` | Readiness (`core.health-report`): `ok`, `degraded` si M00 no está accesible, `down` sin frontend |
| `GET /metrics` | Prometheus (`cdip_m01_*`) |
| `GET /api/v1/overview` | Snapshot `dashboard.overview@1.0.0` |
| `GET /api/v1/events?limit=` | Eventos `dashboard.event@1.0.0` |
| `GET /api/v1/modules/{id}` | Estado del módulo y registro e historial de M00 |
| `GET /api/v1/config` | Límites de refresco (1–10 s) y capacidades deshabilitadas |
| `GET /*` | Frontend estático (SPA) con CSP estricta |

## Registro en M00

M01 se auto-registra usando solo la API pública de M00 (sin cambios en M00):
registro mínimo → publicación de contratos `dashboard.*` → registro completo → `starting`.
M00 sondea `/health/ready` y lo promueve a `running`. El token es un secreto de Docker
(`secrets/cdip_registration_token`, fuera de Git, directorio en modo 700) compartido con `cdip-core`.

## Frontend

- Nombre completo **Cognitive Document Intelligence Platform** y acrónimo **CDIP**.
- Temas **Claro**, **Oscuro** y **Azul tecnológico** (persistidos en `localStorage`).
- Menú lateral plegable con los 17 módulos del catálogo y vista de detalle por módulo.
- Tarjetas de indicadores documentales, vectoriales, cognitivos, de seguridad, de servicios y de recursos.
- Grafo SVG propio con 17 nodos circulares y M00 en el centro (una sola vez): zoom con rueda, botones y teclado,
  desplazamiento por arrastre o flechas, y pantalla completa (Fullscreen API, con superposición CSS como alternativa).
- Panel lateral de estado de módulos, servicios, seguridad y recursos.
- Panel inferior desplegable con actividad, eventos y tabla de estado de módulos.
- Actualización automática configurable de 1 a 10 s, con pausa.
- Acceso al asistente cognitivo (M02) con su estado real. Si M02 está `Operativo`, muestra un **enlace** al portal del usuario
  final (`CDIP_M01_ASSISTANT_PORTAL_URL`, por defecto `http://localhost:17002`, solo orígenes loopback): sin incrustar ni
  hacer de proxy (ADR-017, CR-0003 parte B). Sin campos de entrada.

## Idioma (ADR-018, CR-0003)

- Toda la interfaz está en **español de España (es-ES)**, sin selector de idioma.
- Diccionario único del módulo: `modules/m01_dashboard/i18n/es-ES.json`. Lo leen el frontend (`src/i18n/index.ts`: `t()`,
  `label()`, `moduleName()`, formatos `Intl` es-ES) y el backend (`cdip_dashboard/i18n_es.py`: mensajes de eventos y
  detalles). No lo comparte ningún otro módulo.
- Los nombres de los módulos se traducen **por ID** sin cambiar el catálogo de M00 (por ejemplo, M00 «Núcleo» y M10 «Motor
  de salvaguardas»).
- Los valores técnicos (`FAIL_CLOSED`, `running`, `NOT_IMPLEMENTED`…) se conservan en la API, los contratos y los atributos
  `data-*` y `title`, y se muestran traducidos. Un valor desconocido se muestra tal cual; nunca se oculta.
- Los textos de M00 en inglés (motivos de ciclo de vida, detalles de salud) se traducen con una tabla de frases conocidas.
  Una frase desconocida se muestra entre comillas («…»).

## Seguridad

Bind en loopback (`127.0.0.1:17001`), contenedor no root, `read_only`, `cap_drop: ALL`, `no-new-privileges`, límites de
0,5 CPU, 192 MiB y 64 PIDs. Cabeceras: CSP sin scripts inline ni orígenes externos, `X-Frame-Options: DENY`, `nosniff` y
`no-referrer`. Anti-SSRF: `core_url` y `public_base_url` solo admiten hosts `cdip-*` o loopback. Sin dependencias de CDN,
fuentes externas ni analítica.

## Dependencias

| Capa | Paquetes (licencia) |
|---|---|
| Runtime frontend (en el bundle) | react, react-dom, scheduler (MIT) |
| Build y test frontend (solo en la etapa Docker) | vite, @vitejs/plugin-react, vitest (MIT); typescript (Apache-2.0); lightningcss (MPL-2.0, dependencia de compilación de Vite, no se distribuye) |
| Backend | fastapi, starlette, uvicorn, httpx, pydantic, PyYAML (MIT/BSD) |
| Pruebas E2E | Imagen oficial `mcr.microsoft.com/playwright/python:v1.65.3-noble` (Apache-2.0), solo en contenedor efímero |

## Pruebas

- `modules/m01_dashboard/tests/` — backend (pytest).
- `modules/m01_dashboard/frontend/src/*.test.ts(x)` — frontend (Vitest, dentro de la build Docker).
- `tests/platform/test_m01_integration.py` — integración con M00 real.
- `tests/platform/test_compose_resolved.py` — seguridad del Compose resuelto.
- `modules/m01_dashboard/e2e/` — E2E con Playwright contra los contenedores desplegados.

## Limitaciones

- Los recursos de la plataforma (CPU, RAM y disco de todos los contenedores) requieren M12; hoy solo se muestran los de `cdip-m01`.
- Los eventos viven en memoria (se pierden al reiniciar `cdip-m01`).
- Con M00 caído, los nodos pasan a `UNKNOWN`, pero las tarjetas cuyo proveedor está `planned` mantienen `NOT_IMPLEMENTED`
  a partir del último catálogo real recibido (el catálogo solo cambia mediante una CR). Nunca se muestran valores.
- La E2E de la fase `planned` se ejecutó antes de CR-0001 y no es reproducible después (el catálogo ya no está en `planned`).
- Las lecturas no requieren autenticación (pendiente de M14): exposición exclusiva por loopback y túnel SSH.

## Incidencia investigada: transiciones `running → degraded → running`

**Síntoma.** El historial de M00 registró 8 ciclos `running → degraded → running` de M01 (de 2 a 10 s cada uno),
dos tandas (2026-12-02 23:40–23:43 y 2026-12-03 08:17–08:22), sin reinicios de contenedor y solo con un navegador abierto.

**Causa.** Una carrera de keep-alive HTTP, no inestabilidad de los módulos. uvicorn cierra las conexiones inactivas a los
5 s (`timeout_keep_alive`) y httpx las mantiene en su pool también 5 s (`keepalive_expiry`). Una petición que reutiliza un
socket que el servidor está cerrando falla con `ReadError` o `RemoteProtocolError`.

- **M01 → M00:** cada episodio `health degraded` coincide con un evento `core.unreachable` de M01 con esas excepciones.
  M01 marca entonces `core` como no accesible en `/health/ready` y M00 lo registra como `degraded`.
- **M00 → M01:** los episodios `health down` no tienen evento en M01. El sondeo de M00 sufre la misma carrera contra el
  servidor de M01.

**Reproducción aislada** (uvicorn 0.55.0 y httpx 0.29.0, 40 peticiones con pausas de 4,9 a 5,1 s):

| Configuración | Errores |
|---|---|
| Valores por defecto (5 s en servidor y 5 s en cliente) | 1 `ReadError` y 1 `RemoteProtocolError` |
| Servidor con keep-alive de 75 s | 0 |
| Cliente con `keepalive_expiry` de 2 s | 0 |

**Corrección (solo en M01, sin cambios en M00).**
- `CoreClient` usa `keepalive_expiry=2 s`, por debajo del keep-alive de M00.
- El servidor de M01 usa `timeout_keep_alive=75 s`, por encima de la expiración del cliente de sondeo de M00.

La prueba `test_keepalive_invariants_prevent_stale_connection_race` fija ambas invariantes frente a los valores por
defecto de las librerías instaladas.

**Segundo defecto, detectado al verificar la corrección.** Tras la prueba de aislamiento, M01 quedó en `degraded` más de
un minuto después de volver M00. `/health/ready` leía la bandera de accesibilidad de M00, que solo actualizaban las peticiones
a `/api/v1/overview`. Sin un navegador abierto se quedaba congelado el valor de la caída. Corrección: una tarea en segundo
plano reconstruye el overview cada `CDIP_M01_CORE_POLL_INTERVAL_S` (10 s por defecto; 0 la desactiva). La readiness y el
registro de eventos siguen a M00 sin depender del tráfico del usuario. La prueba
`test_readiness_follows_core_without_browser_traffic` lo cubre sin hacer ninguna petición al overview.
Coste: 5 peticiones de lectura a M00 más una de historial por módulo registrado (hoy 7) cada 10 s.

**Riesgo residual.** El sondeo de M00 hacia otros módulos futuros sufrirá la misma carrera si esos módulos usan el
keep-alive por defecto. Mitigación sin tocar M00: cada módulo debe configurar `timeout_keep_alive` > 5 s (regla para
M02–M16). La corrección en origen (el cliente de M00) requeriría una CR.


## CR-0009 — Multiformato y archivos masivos

**0.4.0.** «Almacenamiento» incluye «Archivos y cargas»: lee y guarda los ajustes de M03 con el token del administrador
(`GET/PUT /api/v2/admin/storage` → `documents.storage-settings@1.0.0`). M03 autoriza y audita.
