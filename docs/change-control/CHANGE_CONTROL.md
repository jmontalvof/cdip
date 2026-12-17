# Control de cambios — módulos cerrados

## Estado

| Módulo | Estado | Baseline | Change Request de cierre |
|---|---|---|---|
| M00 — Core | **CERRADO / CONGELADO** | `m00_baseline.lock.json` (re-firmado bajo CR-0006) | [CR-0000](CR-0000-M00-BASELINE.md) |
| M01 — Dashboard administrativo | **CERRADO** (`fac8696`, CR-0003 cerrada el 2026-12-04); cambios solo con CR | Git | Cierre autorizado el 2026-12-03 |
| M02 — Asistente cognitivo | **CERRADO** (2026-12-04, alcance estructural: portal honesto sin funciones operativas); cambios solo con CR | Git | Cierre autorizado el 2026-12-04 |

## Registro de Change Requests

| CR | Alcance | Estado | Ficheros protegidos afectados |
|---|---|---|---|
| [CR-0000](CR-0000-M00-BASELINE.md) | Cierre y baseline de M00 | Aprobado · aplicado | 117 (alta) |
| [CR-0001](CR-0001-M01-CATALOG-STATUS.md) | M01 `planned` → `implemented` en el catálogo | Aprobado · aplicado | `module_catalog.yaml` |
| [CR-0002](CR-0002-M00-PHASE-TESTS.md) | 3 aserciones de fase en pruebas de M00 | Aprobado · aplicado (conjuntamente con CR-0001) | `test_discovery.py`, `test_registry.py`, `test_security_and_regression.py` |
| [CR-0003](CR-0003-M01-I18N-ES.md) | M01: interfaz en es-ES con i18n centralizada (solo presentación) y enlace al portal de M02 (parte B) | Aprobado · aplicado · **cerrado** (2026-12-04) | Ninguno de M00 (afecta a M01) |
| [CR-0004](CR-0004-M02-ACTIVATION.md) | Activación de M02: catálogo `planned` → `implemented` y 3 aserciones de fase | Aprobado · aplicado · **cerrado** (2026-12-04) | `module_catalog.yaml`, `test_discovery.py`, `test_registry.py`, `test_security_and_regression.py` |
| [CR-0005](CR-0005-CORE-REACHABILITY-HYSTERESIS.md) | Histéresis (2 fallos seguidos) antes de declarar M00 no accesible en M01 y M02 | **Propuesta · no aprobada · en observación** | Ninguno de M00 |
| [CR-0006](CR-0006-M03-ACTIVATION.md) | Activación de M03: catálogo `planned` → `implemented` y aserciones de fase | Aprobado · aplicado · **cerrado** (2026-12-04) | `module_catalog.yaml`, `test_discovery.py`, `test_registry.py`, `test_security_and_regression.py` |
| [CR-0007](CR-0007-CONSOLIDATION-8-MODULES.md) | Directiva final: consolidación en 8 módulos, fases B–J y motor de IA multiproveedor | Aprobado · aplicado | Catálogo y aserciones de fase (baseline re-firmado) |
| [CR-0008](CR-0008-M02-CHAT-ATTACH-PROGRESS-MARKDOWN.md) | M02 0.2.1: adjuntar PDF sin salir del chat, progreso real por etapas, recuperación de la selección y Markdown seguro | Aprobado · aplicado | Ninguno de M00 (solo M02) |
| [CR-0009](CR-0009-MULTIFORMAT-MASSIVE-FILES.md) | Multiformato (10 formatos), sin límite fijo de tamaño, cargas reanudables, datos tabulares con cálculo determinista y citas a celdas | Aprobado · aplicado | Ninguno de M00 (M01–M05 y M07) |

## Política

Ningún fichero protegido de M00 puede modificarse, añadirse ni eliminarse sin:

1. **Autorización expresa** del responsable del proyecto.
2. Una **Change Request** (`CR-NNNN-<titulo>.md`, basada en [CR_TEMPLATE.md](CR_TEMPLATE.md)) con estado
   `Aprobado`, el aprobador indicado y el análisis de impacto en contratos, API, seguridad y otros módulos.
3. **Pruebas de regresión completas en verde.** `scripts/m00_baseline.py update --cr CR-NNNN` ejecuta toda la suite
   y se niega a actualizar el baseline si falla una sola prueba.

## Ámbito protegido

Definido en `scripts/m00_baseline.py` (`PROTECTED_DIRS` y `PROTECTED_FILES`):

- todo `modules/m00_core/` (código, contratos, lock de contratos, catálogo, configuración, frontend, pruebas, Dockerfile y dependencias);
- `docs/modules/M00_CORE.md`;
- `scripts/contracts_lock.py` y `scripts/m00_baseline.py`;
- las pruebas de plataforma que garantizan las propiedades de M00 (arquitectura, recursos protegidos, seguridad y regresión, baseline)
  y el snapshot de la API pública.

## Controles automáticos (deterministas)

| Control | Qué detecta |
|---|---|
| `tests/platform/test_m00_baseline.py` | Cualquier fichero protegido añadido, eliminado o modificado respecto al baseline aprobado |
| `scripts/contracts_lock.py check` | Modificación de una versión de contrato publicada (inmutabilidad) |
| `tests/platform/snapshots/openapi_paths.json` | Cambios en la superficie de la API pública del Core |
| `cdip_core.archcheck` | Violaciones de modularidad (ARCH001–ARCH006) |
| `scripts/hooks/pre-commit` | Bloquea commits locales que rompan cualquiera de los anteriores |
| `.github/CODEOWNERS` | Exige revisión del propietario en PR que toquen M00 (efectivo con branch protection, DP-011) |

## Procedimiento para cambiar M00

1. Crear `docs/change-control/CR-NNNN-<titulo>.md` desde la plantilla, con estado `Propuesto`.
2. Obtener la aprobación expresa y registrar `Estado: Aprobado` y `Aprobado por`.
3. Implementar el cambio. Una versión de contrato publicada no se edita: se publica una nueva.
4. `scripts/m00_baseline.py update --cr CR-NNNN`, que ejecuta la regresión completa y re-firma el baseline.
5. `scripts/validate.sh` en verde. El commit referencia la CR.

## Lo que NO requiere CR

Añadir módulos nuevos (M01–M16) en sus propios directorios, una vez autorizados, siempre que no toquen ficheros protegidos.
Cambiar el estado de un módulo en `module_catalog.yaml` **sí** requiere CR, porque el catálogo pertenece a M00.
