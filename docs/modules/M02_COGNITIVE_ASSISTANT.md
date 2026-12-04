# M02 — Asistente cognitivo (portal del usuario final)

| Campo | Valor |
|---|---|
| ID / slug | `M02` / `cognitive-assistant` |
| Versión | 0.1.0 |
| Estado | **CERRADO** (2026-12-04) dentro de su alcance estructural: portal en es-ES, disponibilidad real, sin funciones operativas, cargas y agentes bloqueados. Cambios solo con CR. |
| Criticidad | high |
| Paquete backend | `cdip_assistant` (`modules/m02_cognitive_assistant/backend/cdip_assistant`) |
| Frontend | React 19 + TypeScript 6 + Vite 8 (`modules/m02_cognitive_assistant/frontend`), compilado y probado dentro de Docker |
| Servicio | `cdip-m02` → `127.0.0.1:17002` (solo loopback; acceso remoto por túnel SSH) |
| Idioma | Español de España (es-ES), sin selector de idioma (ADR-018) |
| Datos propios | Ninguno en esta fase |
| Contrato publicado | `assistant.portal-status@1.0.0` (owner M02) |
| Contratos consumidos | `core.health-report@^1.0`, `core.module-manifest@^1.0`, `core.lifecycle-command@^1.0`, `core.execution-context@^1.0` + API pública v1 de M00 |
| Decisiones | DP-014 opción A (el portal es el frontend de M02), ADR-017 (separación del Dashboard), ADR-018 (es-ES), CR-0004 |

## Propósito

Portal **independiente** para el usuario final, separado del Dashboard administrativo (M01). Reúne en una sola interfaz:

- nueva conversación e historial de conversaciones;
- consulta en lenguaje natural;
- adjuntar PDF, mis documentos y biblioteca documental;
- visor de documentos y progreso de procesamiento;
- buscar información, comparar documentos e investigar;
- referencias y fuentes;
- mis informes.

## Principios

1. **No simular nada.** Cada función muestra su disponibilidad **real**, calculada solo con datos de M00. Una función es
   `AVAILABLE` solo si se cumplen todas estas condiciones:
   - todos sus servicios proveedores están registrados, en ejecución y con salud correcta;
   - la seguridad lo permite: ejecución de agentes autorizada por M00 y cargas habilitadas (requiere M14);
   - M02 implementa la integración con los contratos de esos proveedores.

   En esta fase ninguna se cumple. **Las 13 funciones aparecen como "No disponible todavía"**: la consulta, adjuntar y
   enviar están deshabilitados, y no existe ningún formulario ni campo de fichero. No se muestran respuestas, documentos,
   conversaciones ni progresos ficticios.
2. **Sin detalles internos para el usuario.** El catálogo y los IDs de los proveedores (`config/features.yaml`) nunca salen
   del backend. El contrato `assistant.portal-status` solo admite `key`, `status`, `available` y un `reason` genérico, con
   `additionalProperties: false`. La interfaz no menciona módulos, el núcleo, contratos ni servicios internos. Los IDs de
   correlación que genera el servidor tienen prefijo neutro (`req-`).
3. **Desacoplamiento.** No importa código de M00 ni de M01 (ARCH002/ARCH003). Tiene su propio diccionario i18n, su
   propio cliente de M00 y su propio M00 simulado para pruebas. El navegador solo habla con M02.
4. **Aislamiento de fallos.** Sin `depends_on`. Si M00 cae, el portal sigue sirviéndose y todas las funciones pasan a
   `UNKNOWN` ("Sin comprobar"). Si M01 cae, M02 no se ve afectado, y viceversa.
5. **Solo lectura en esta fase.** Únicamente GET y HEAD; cualquier otro método devuelve 405. Harness y Guardrails siguen en
   `fail_closed`.

## API

| Método y ruta | Descripción |
|---|---|
| `GET /health/live` | Liveness |
| `GET /health/ready` | Readiness (`core.health-report`): `ok`, `degraded` si M00 no está accesible, `down` sin frontend |
| `GET /metrics` | Prometheus (`cdip_m02_*`), solo para operadores |
| `GET /api/v1/portal` | `assistant.portal-status@1.0.0`: disponibilidad real de las 13 funciones |
| `GET /api/v1/config` | Nombre de la plataforma, idioma y versión |
| `GET /*` | Frontend estático (SPA) con CSP estricta (`form-action 'none'`) |

## Motivos de no disponibilidad (texto que ve el usuario)

| `reason` | Texto |
|---|---|
| `service_pending` | Esta función se activará cuando el servicio que la proporciona esté en funcionamiento. |
| `security_restricted` | Esta función está desactivada por la política de seguridad vigente. |
| `integration_pending` | Esta función está en preparación. |
| `platform_unreachable` | No se ha podido comprobar la disponibilidad en este momento. Inténtalo de nuevo en unos instantes. |

## Registro en M00

Igual que M01, M02 se registra solo con la API pública de M00, sin cambios en M00:

1. registro mínimo;
2. publicación del contrato `assistant.portal-status`;
3. registro completo;
4. paso a `starting`.

M00 sondea `/health/ready` y lo promueve a `running`. El registro solo es posible con M02 en estado `implemented` en el
catálogo (CR-0004). La disponibilidad se refresca en segundo plano cada `CDIP_M02_CORE_POLL_INTERVAL_S` (10 s), así que
la readiness no depende del tráfico del usuario.

## Estabilidad (lecciones de M01 aplicadas)

- El cliente HTTP usa `keepalive_expiry=2 s` y el servidor `timeout_keep_alive=75 s`, para evitar la carrera de keep-alive.
- Los IDs de correlación se generan con `crypto.getRandomValues`, que funciona en contextos HTTP no seguros (túnel SSH).

## Seguridad

- Bind en loopback (`127.0.0.1:17002`).
- Contenedor no root, `read_only`, `cap_drop: ALL`, `no-new-privileges`; límites de 0,5 CPU, 192 MiB y 64 PIDs.
- Cabeceras CSP sin orígenes externos, `X-Frame-Options: DENY`, `nosniff` y `no-referrer`.
- Anti-SSRF: solo hosts `cdip-*` o loopback.
- Cargas documentales deshabilitadas por código (`UPLOADS_ALLOWED = False`) hasta M14.

## Acceso

```bash
ssh -N -L 17002:127.0.0.1:17002 <usuario>@<host-del-VPS>
```

Después, abrir `http://localhost:17002`. El Dashboard (M01) enlaza al portal cuando M02 está operativo (CR-0003, parte B).

## Pruebas

- `modules/m02_cognitive_assistant/tests/`: backend (pytest).
- `modules/m02_cognitive_assistant/frontend/src/*.test.ts(x)`: frontend (Vitest, dentro de la build Docker).
- `tests/platform/test_m02_integration.py`: integración con el M00 real.
- `modules/m02_cognitive_assistant/e2e/`: E2E con Playwright contra los contenedores desplegados.

## Adaptación a resoluciones (validación visual del 2026-12-04)

- **Menú lateral:** la etiqueta ocupa una línea completa y el estado («No disponible todavía») aparece debajo. Antes, la
  píldora de estado comprimía las etiquetas a dos líneas y, a 1024 px, sobresalía del menú.
- **Hasta 1100 px:** el panel de referencias y progreso pasa debajo de la conversación y se desplaza toda la página. Antes
  se superponía al contenido.
- **Hasta 760 px:** una sola columna; el menú se muestra encima del contenido y se pliega con ☰.
- **Prueba E2E:** `test_layout_adapts_without_clipped_text` comprueba 6 resoluciones, de 1920×1080 a 390×844, sin
  desplazamiento horizontal, sin texto recortado y sin texto fuera de pantalla.

## Limitaciones

- Todas las funciones dependen de módulos todavía no implementados (M03–M16). El portal es honesto, pero aún no es
  funcional.
- Sin autenticación (pendiente de M14). Exposición exclusiva por loopback y túnel SSH.
