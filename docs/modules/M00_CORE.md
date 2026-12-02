# M00 — Core

| Campo | Valor |
|---|---|
| ID / slug | `M00` / `core` |
| Versión | 0.1.0 |
| Criticidad | critical |
| Paquete | `cdip_core` (`modules/m00_core/backend/cdip_core`) |
| Servicio | `cdip-core` → `127.0.0.1:17000` |
| Datos propios | Ninguno (registro en memoria, ADR-005) |
| Contratos publicados | 23 (5 `core.*`, 10 `harness.*`, 8 `guardrails.*`) |

## Responsabilidades (y solo estas)

| Mecanismo | Fichero | Descripción |
|---|---|---|
| Configuración central mínima | `config.py` | `CoreSettings` desde `CDIP_CORE_*`; validación fail-closed; secretos en `SecretStr` |
| Identificación y correlación | `ids.py` | UUIDv7, `ExecutionContext`, saneamiento de `X-Correlation-ID`, `X-Parent-Execution-ID` y `traceparent` |
| Contract Registry | `contracts.py` | JSON Schema 2020-12, semver (`exact`, `^`, `~`), inmutabilidad por sha256, `$ref` entre contratos |
| Module Registry | `registry.py` | Reglas de admisión deterministas, issues de dependencias, historial |
| Module Lifecycle | `lifecycle.py` | Máquina de estados explícita |
| Module Discovery | `discovery.py` | Escaneo de `modules/m??_*/module.yaml` con cuarentena aislada |
| Health Aggregation | `health.py` | Sondas concurrentes con timeout, circuit breaker, validación de `core.health-report` y anti-SSRF |
| Aislamiento de fallos | `isolation.py` | `CircuitBreaker` (closed, open y half-open) |
| Integración Harness/Guardrails | `integration.py` | Estado de proveedores y modo `fail_closed` / `enforced` |
| Métricas | `metrics.py` | Exposición Prometheus sin dependencias |
| Validación de arquitectura | `archcheck.py` | Reglas ARCH001–ARCH006; CLI `python -m cdip_core.archcheck` |
| API HTTP | `app.py` | FastAPI y middleware de correlación |

## Ciclo de vida

```
discovered ─▶ registered ─▶ starting ─▶ running ⇄ degraded
                 │             │           │         │
                 ▼             ▼           ▼         ▼
              stopped ◀── stopping ◀───────┴─────────┘        failed ─▶ starting | stopped
```

- `running` no es alcanzable mientras el módulo tenga *issues* (contratos consumidos sin resolver).
- Transiciones automáticas por salud: `starting|degraded → running` si `ok`; `running|starting → degraded` si no.
- El Core gestiona su propio ciclo (`starting → running` al arrancar; `stopping → stopped` al parar).

## API

| Método y ruta | Auth | Descripción |
|---|---|---|
| `GET /health/live` | — | Liveness, siempre 200 si el proceso vive |
| `GET /health/ready` | — | Readiness (`core.health-report`): 200 o 503 |
| `GET /metrics` | — | Prometheus |
| `GET /api/v1/health/aggregate[?force=true]` | — | Salud agregada (caché de 2 s por defecto) |
| `GET /api/v1/catalog` | — | Catálogo M00–M16 y si están registrados |
| `GET /api/v1/modules`, `GET /api/v1/modules/{id}` | — | Registro, manifiesto e historial |
| `GET /api/v1/discovery` | — | Informe de descubrimiento y cuarentena |
| `POST /api/v1/modules/register` | Bearer | Auto-registro (`core.module-manifest`) |
| `POST /api/v1/modules/{id}/lifecycle` | Bearer | Transición (`core.lifecycle-command`) |
| `DELETE /api/v1/modules/{id}` | Bearer | Baja (no aplicable a M00) |
| `GET /api/v1/contracts`, `GET /api/v1/contracts/{name}/{version}` | — | Listado y esquema |
| `POST /api/v1/contracts/{name}/{version}/validate` | — | Validación de un payload; `{version}` admite `^1.0` |
| `POST /api/v1/contracts` | Bearer | Publicación de un contrato por un módulo registrado (no M00) |
| `GET /api/v1/integration/safety` | — | Modo de seguridad y proveedores |
| `GET /api/v1/config` | — | Configuración no sensible |

Sin token configurado, las rutas con *Bearer* responden **403** (escrituras deshabilitadas).

## Configuración (`CDIP_CORE_*`)

`ENVIRONMENT` (dev, test, prod), `BIND_HOST` (por defecto 127.0.0.1), `ALLOW_NON_LOOPBACK_BIND`, `PORT`,
`MODULES_DIR`, `CATALOG_FILE`, `CORE_DIR`, `PROBE_TIMEOUT_S` (2), `HEALTH_CACHE_TTL_S` (2),
`BREAKER_FAILURE_THRESHOLD` (3), `BREAKER_RESET_S` (30), `REGISTRATION_TOKEN` o `REGISTRATION_TOKEN_FILE`,
`PROBE_ALLOWED_HOSTS` (lista separada por comas; solo `cdip-*`, `localhost` o `127.0.0.1`), `LOG_LEVEL` y `MAX_MANIFEST_BYTES`.

## Healthchecks y métricas

- Docker `HEALTHCHECK` contra `/health/ready` (cada 15 s).
- Métricas: `cdip_core_ready`, `cdip_core_modules_registered`, `cdip_core_modules_quarantined`,
  `cdip_core_contracts_registered`, `cdip_core_module_state{module,state}`, `cdip_core_module_health{module,status}`,
  `cdip_core_http_requests_total{method,path,status}` y `cdip_core_http_request_seconds_sum{path}`.

## Pruebas

`modules/m00_core/tests/` (módulo) y `tests/platform/` (transversales). Ejecutar `scripts/validate.sh`.

## Limitaciones conocidas

Ver [SECURITY.md §3](../../SECURITY.md). Resumen: sin IAM, registro en memoria, límite de payload basado en
`Content-Length`, sin TLS interno y frontend sin compilar (no hay Node.js en el host).
