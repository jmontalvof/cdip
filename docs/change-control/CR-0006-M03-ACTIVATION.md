# CR-0006 — Activación de M03 (Repositorio documental)

| Campo | Valor |
|---|---|
| Estado | **Aprobado · aplicado · CERRADO** (2026-12-04; cierre autorizado por la directiva final de implementación) |
| Módulo afectado | M00: catálogo (`modules/m00_core/config/module_catalog.yaml`) y 3 aserciones de fase |
| Solicitado por | Responsable del proyecto CDIP (propuesta técnica de M03 y decisiones D1–D5 aprobadas el 2026-12-04) |
| Aprobado por | Responsable del proyecto CDIP: «Apruebo el alcance de CR-0006 exclusivamente para la activación de M03 en el catálogo de M00 y las correspondientes aserciones de fase, sin modificar la lógica funcional del núcleo» |
| Fecha de aprobación | 2026-12-04 |

## Motivo

M00 solo acepta el registro de un módulo marcado como `implemented` en su catálogo. Además, una prueba protegida fija qué
directorios de módulos pueden existir. Para que M03 se registre y pueda verse como operativo, hacen falta los dos cambios.
Se sigue el mismo procedimiento que CR-0001, CR-0002 y CR-0004.

## Cambio (único)

```diff
# modules/m00_core/config/module_catalog.yaml
-  - {id: M03, slug: document-repository, name: Document Repository, status: planned, reserved_namespace: documents}
+  - {id: M03, slug: document-repository, name: Document Repository, status: implemented, reserved_namespace: documents}
```

Aserciones de fase (solo pruebas):

| Fichero | Antes | Después |
|---|---|---|
| `modules/m00_core/tests/test_discovery.py` | `["M00", "M01", "M02"]` | `["M00", "M01", "M02", "M03"]` |
| `modules/m00_core/tests/test_registry.py` | `["M00", "M01", "M02"]` | `["M00", "M01", "M02", "M03"]` |
| `tests/platform/test_security_and_regression.py` | implementados `["M00", "M01", "M02"]`; directorios `[m00, m01, m02]` | `[…, "M03"]`; `[…, "m03_document_repository"]` |

**Aserción de fase adicional detectada al aplicar la CR** (mismo fichero `test_registry.py`, dentro del alcance aprobado de
«aserciones de fase»): `test_planned_module_cannot_register_with_real_catalog` usaba M03 como ejemplo de módulo
`planned`. Ahora usa M04, que sigue planificado. La prueba conserva exactamente su propósito: un módulo `planned` no puede
registrarse con el catálogo real.

**Sin cambios en la lógica de M00** ni en sus contratos, API, configuración o recursos (no se aumenta la CPU de
`cdip-core`). El nombre del catálogo (`Document Repository`) se conserva; el nombre visible en español lo resuelve cada
frontend (ADR-018).

## Fuera del alcance de esta CR

- **M01 y M02 no se modifican.** M01 mostrará M03 con su estado real, porque deriva los estados del catálogo y del
  registro de M00. La integración del portal (M02) y del indicador «Documentos almacenados» (M01) requerirá CR propias.
- M04 y siguientes siguen planificados.

## Plan de pruebas

1. **Antes de aplicar** (M03 `planned`):
   - M03 completo en verde: unitarias, entorno aislado con PostgreSQL real y E2E.
   - Despliegue de `cdip-m03` y `cdip-m03-db`.
   - M00 debe **rechazar** el registro de M03.
   - Regresión con exactamente los fallos previstos por las aserciones de fase.
2. **Aplicación:** 1 línea del catálogo y 3 aserciones de fase; `scripts/m00_baseline.py update --cr CR-0006`.
3. **Después:**
   - M03 se registra solo y pasa a `running`;
   - `validate.sh` en verde;
   - E2E de M01, M02 y M03;
   - aislamiento de fallos (M00, `cdip-m03-db` y `cdip-m03`);
   - recursos protegidos sin cambios.

## Vuelta atrás

1. Revertir la línea del catálogo y las 3 aserciones.
2. Re-firmar el baseline.
3. Detener M03 con `docker compose -p cdip stop cdip-m03 cdip-m03-db`. Los volúmenes `cdip-m03-*` se conservan.

## Evidencias (2026-12-04, sin commit)

1. **Antes de aplicar** (M03 `planned`):
   - Entorno aislado completo en verde.
   - `cdip-m03` y `cdip-m03-db` desplegados. M00 **rechazó** el registro («M03 is 'planned' in the catalog and cannot
     register») y la E2E `planned` dio 5/5.
   - Regresión: los fallos de fase previstos (`test_discovers_real_repository` y
     `test_catalog_has_17_modules_and_only_authorized_implemented`). Las puertas de calidad detectaron además 3 defectos
     del código nuevo de M03 (referencias a hosts de otros módulos en la E2E, un `docker network rm` sin nombre literal y
     un patrón de secreto en el script de inicialización). Se corrigieron antes de aplicar la CR.
2. **Aplicación:** catálogo y aserciones de fase (4 ficheros, 7 líneas, 0 líneas de lógica). La primera ejecución de
   `m00_baseline.py update --cr CR-0006` se detuvo por la aserción adicional descrita arriba; tras corregirla:
   **380 pasan**, baseline firmado (+0 −0 ~4).
3. **Después:**
   - `cdip-core` reconstruido (mismo código, catálogo nuevo; 0,5 CPU y 256 MiB sin cambios). M03 se registró solo:
     M00, M01, M02 y M03 en `running`.
   - E2E `registered` de M03 5/5. M01 muestra M03 «Operativo» y el portal de M02 no cambia.
   - `scripts/m03_isolation_check.sh`: PASS con 0 reinicios.
   - E2E y aislamiento de M01 (17/17) y M02 (15/15).
   - `validate.sh`: **385 pasan**, 6/6 PASS y recursos ajenos sin cambios.
   - Estabilidad de 10 minutos: 0 anomalías.
