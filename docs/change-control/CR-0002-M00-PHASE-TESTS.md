# CR-0002 — Actualización de tres aserciones de fase en las pruebas de M00

| Campo | Valor |
|---|---|
| Estado | Aprobado |
| Módulo afectado | M00 (solo pruebas) |
| Solicitado por | Equipo de arquitectura CDIP (fase M01) |
| Aprobado por | Responsable del proyecto CDIP (aprobación expresa de una CR limitada a estas tres pruebas) |
| Fecha de aprobación | 2026-12-03 |

## Motivo

Tres pruebas congeladas de M00 codificaban hechos de la fase 0 (solo existe `m00_core` y solo M00 está implementado).
Con M01 autorizado, fallan aunque la lógica de M00 no cambie. Evidencia previa a la CR: la suite completa daba
`2 failed, 287 passed` sin tocar M00, y la tercera prueba fallaría al aplicar CR-0001.

## Cambios (solo aserciones; siguen siendo estrictas)

| Prueba | Antes | Después |
|---|---|---|
| `modules/m00_core/tests/test_discovery.py::test_discovers_real_repository` | registrados `["M00"]` | registrados `["M00", "M01"]`, sin cuarentena |
| `modules/m00_core/tests/test_registry.py::test_real_catalog_lists_m00_to_m16_with_only_core_implemented` → `..._with_authorized_implemented` | implementados `["M00"]` | implementados `["M00", "M01"]` |
| `tests/platform/test_security_and_regression.py::test_catalog_has_17_modules_and_only_core_implemented` → `..._only_authorized_implemented` | directorios `["m00_core"]`; implementados `["M00"]` | directorios `["m00_core", "m01_dashboard"]`; implementados `["M00", "M01"]` |

Cualquier otro módulo o cambio de estado sigue haciendo fallar estas pruebas.
**No se modifica ninguna lógica de M00.** Aplicada conjuntamente con CR-0001 (ver CR-0001 §"Aplicación conjunta").
