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
