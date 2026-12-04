# CDIP — Cognitive Document Intelligence Platform

Plataforma de inteligencia documental: ingesta de PDF desde un asistente cognitivo, almacenamiento
permanente de originales, extracción (texto, tablas, OCR), indexación vectorial, búsqueda híbrida y
semántica, RAG con referencias verificables a documento y página, GraphRAG, arquitectura multiagente
con Agent Harness, Guardrails y AI Evals desde el diseño.

CDIP es **completamente independiente** de COP, CDR y ARIS (ver [PROTECTED_RESOURCES.md](PROTECTED_RESOURCES.md)).

## Estado actual — Fase 3: M00 Core + M01 Dashboard + M02 Asistente cognitivo + M03 Repositorio documental

| Módulo | Estado |
|---|---|
| M00 — Core | **Implementado, cerrado y congelado** ([CR-0000](docs/change-control/CR-0000-M00-BASELINE.md)) |
| M01 — Dashboard administrativo | **Implementado y cerrado** (`fac8696`); interfaz en español (CR-0003). `127.0.0.1:17001` — ver [docs/modules/M01_DASHBOARD.md](docs/modules/M01_DASHBOARD.md) |
| M02 — Asistente cognitivo (portal del usuario final) | **Implementado y cerrado** (CR-0004, 2026-12-04; alcance estructural, sin funciones operativas hasta M03–M16). `127.0.0.1:17002` — ver [docs/modules/M02_COGNITIVE_ASSISTANT.md](docs/modules/M02_COGNITIVE_ASSISTANT.md) |
| M03 — Repositorio documental | **Implementado y cerrado** (CR-0006, 2026-12-04). Sin puertos en el host; PostgreSQL propio; **escrituras bloqueadas hasta M14** — ver [docs/modules/M03_DOCUMENT_REPOSITORY.md](docs/modules/M03_DOCUMENT_REPOSITORY.md) |
| M14 — Seguridad e identidad | **Implementado** (CR-0007): autenticación, roles ADMINISTRADOR/USUARIO, sesiones y auditoría — ver [docs/modules/M14_SECURITY_IAM.md](docs/modules/M14_SECURITY_IAM.md) |
| M04 | Implementado (CR-0007, fase D): inteligencia documental (extracción, OCR, tablas, fragmentación). |
| M05 | Implementado (CR-0007, fase E): motor vectorial (bge-m3 local, pgvector, búsqueda híbrida). |
| M07 | Implementado (CR-0007, fase F): motor RAG local con citas verificables, streaming y guardrails. |

Arquitectura definitiva de **ocho módulos** (CR-0007, ADR-020): ver [MODULE_CATALOG.md](MODULE_CATALOG.md).

Idioma oficial de la interfaz: **español de España (es-ES)** (ADR-018).

No se deben introducir nuevos módulos independientes (CR-0007). Cualquier cambio en M00 requiere una Change Request aprobada
y regresión completa ([docs/change-control/CHANGE_CONTROL.md](docs/change-control/CHANGE_CONTROL.md)).

Activar el hook local de calidad: `git config core.hooksPath scripts/hooks`.

## Estructura

```
/opt/cdip
├── modules/
│   ├── m01_dashboard/            # M01: panel administrativo (FastAPI + React/TS compilado en Docker)
│   ├── m02_cognitive_assistant/  # M02: portal del usuario final (FastAPI + React/TS compilado en Docker)
│   └── m00_core/                 # M00 Core (congelado)
│       ├── module.yaml           # manifiesto (contrato core.module-manifest@1.0.0)
│       ├── backend/cdip_core/    # código Python del Core
│       ├── contracts/            # contratos JSON Schema versionados + ejemplos + lock
│       ├── config/               # catálogo de módulos y documentación de configuración
│       ├── frontend/             # tipos TS de la API del Core (M00 no tiene UI)
│       ├── tests/                # pruebas del módulo
│       ├── Dockerfile
│       └── requirements*.txt
├── tests/platform/               # pruebas transversales (arquitectura, recursos protegidos, regresión)
├── scripts/                      # validación, lock de contratos, verificación de recursos protegidos
├── docs/modules/M00_CORE.md
├── docker-compose.yml            # proyecto compose "cdip"
└── *.md                          # documentación de arquitectura, seguridad y reglas
```

## Uso rápido

```bash
# Entorno local aislado (no usa pip del sistema)
python3 -m venv .venv
.venv/bin/pip install -r modules/m00_core/requirements-dev.txt

# Validación completa: arquitectura + lock de contratos + pruebas + compose
scripts/validate.sh

# Secreto local de registro (una vez; fuera de Git)
(umask 077; mkdir -p secrets) && python3 -c "import secrets;print(secrets.token_urlsafe(48))" > secrets/cdip_registration_token && chmod 644 secrets/cdip_registration_token

# Despliegue (cdip-core 127.0.0.1:17000, cdip-m01 127.0.0.1:17001, cdip-m02 127.0.0.1:17002)
docker compose -p cdip up -d --build
curl -s http://127.0.0.1:17000/health/ready
curl -s http://127.0.0.1:17001/health/ready
curl -s http://127.0.0.1:17002/health/ready

# Acceso al dashboard desde otro equipo (solo por túnel SSH; CDIP no se expone públicamente)
ssh -N -L 17001:127.0.0.1:17001 -L 17002:127.0.0.1:17002 <usuario>@<host>
#   panel administrativo: http://localhost:17001 · portal del usuario final: http://localhost:17002

# E2E (contenedor efímero con Playwright) y aislamiento de fallos
scripts/m01_e2e.sh registered
scripts/m01_isolation_check.sh
scripts/m02_e2e.sh registered
scripts/m02_isolation_check.sh      # caída de M00, de M01 y de M02
scripts/m03_e2e.sh registered       # M03 desplegado: escrituras bloqueadas, BD inaccesible desde cdip-net
scripts/m03_isolation_check.sh      # caída de M00, de cdip-m03-db y de cdip-m03
scripts/m03_isolated_tests.sh       # entorno aislado cdip-m03-test-*: escrituras, 100 MiB, kill, BD caída
```

## Documentación

| Documento | Contenido |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Arquitectura, decisiones (ADR) y dependencias propuestas |
| [MODULE_CATALOG.md](MODULE_CATALOG.md) | Catálogo M00–M16, responsabilidades y namespaces |
| [AGENTS.md](AGENTS.md) | Reglas para agentes (humanos o IA) que trabajen en el repositorio |
| [AGENT_HARNESS.md](AGENT_HARNESS.md) | Contratos del Agent Harness |
| [GUARDRAILS.md](GUARDRAILS.md) | Contratos y principios de Guardrails |
| [SECURITY.md](SECURITY.md) | Modelo de seguridad |
| [DATA_ARCHITECTURE.md](DATA_ARCHITECTURE.md) | Propiedad de datos y persistencia |
| [DEVELOPMENT_RULES.md](DEVELOPMENT_RULES.md) | Reglas de desarrollo obligatorias |
| [PROTECTED_RESOURCES.md](PROTECTED_RESOURCES.md) | Inventario de recursos ajenos protegidos |
| [docs/modules/M00_CORE.md](docs/modules/M00_CORE.md) | Documentación técnica de M00 |
| [docs/modules/M01_DASHBOARD.md](docs/modules/M01_DASHBOARD.md) | Documentación técnica de M01 |
| [docs/modules/M02_COGNITIVE_ASSISTANT.md](docs/modules/M02_COGNITIVE_ASSISTANT.md) | Documentación técnica de M02 |
| [docs/modules/M03_DOCUMENT_REPOSITORY.md](docs/modules/M03_DOCUMENT_REPOSITORY.md) | Documentación técnica de M03 |
| [docs/architecture/USER_PORTAL_SEPARATION.md](docs/architecture/USER_PORTAL_SEPARATION.md) | Separación portal del usuario / panel administrativo |
| [docs/architecture/TECHNOLOGY_EVALUATION.md](docs/architecture/TECHNOLOGY_EVALUATION.md) | Evaluación de licencias y alternativas permisivas |
| [docs/change-control/CHANGE_CONTROL.md](docs/change-control/CHANGE_CONTROL.md) | Control de cambios y congelación de M00 |
