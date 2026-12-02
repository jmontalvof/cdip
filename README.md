# CDIP — Cognitive Document Intelligence Platform

Plataforma de inteligencia documental: ingesta de PDF desde un asistente cognitivo, almacenamiento
permanente de originales, extracción (texto, tablas, OCR), indexación vectorial, búsqueda híbrida y
semántica, RAG con referencias verificables a documento y página, GraphRAG, arquitectura multiagente
con Agent Harness, Guardrails y AI Evals desde el diseño.

CDIP es **completamente independiente** de COP, CDR y ARIS (ver [PROTECTED_RESOURCES.md](PROTECTED_RESOURCES.md)).

## Estado actual — Fase 0: solo M00 Core

| Módulo | Estado |
|---|---|
| M00 — Core | **Implementado, cerrado y congelado** ([CR-0000](docs/change-control/CR-0000-M00-BASELINE.md)) |
| M01 – M16 | **Planificados**, no implementados. El Core los informa como `not_deployed`. |

No se debe continuar con M01 sin autorización expresa. Cualquier cambio en M00 requiere una Change Request aprobada
y regresión completa ([docs/change-control/CHANGE_CONTROL.md](docs/change-control/CHANGE_CONTROL.md)).

Activar el hook local de calidad: `git config core.hooksPath scripts/hooks`.

## Estructura

```
/opt/cdip
├── modules/
│   └── m00_core/                 # único módulo existente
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

# Despliegue (solo cdip-core, puerto 127.0.0.1:17000)
docker compose -p cdip up -d --build
curl -s http://127.0.0.1:17000/health/ready
curl -s http://127.0.0.1:17000/api/v1/health/aggregate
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
| [docs/architecture/TECHNOLOGY_EVALUATION.md](docs/architecture/TECHNOLOGY_EVALUATION.md) | Evaluación de licencias y alternativas permisivas |
| [docs/change-control/CHANGE_CONTROL.md](docs/change-control/CHANGE_CONTROL.md) | Control de cambios y congelación de M00 |
