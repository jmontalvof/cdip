# CR-0001 — Estado de M01 en el catálogo: planned → implemented

| Campo | Valor |
|---|---|
| Estado | Aprobado |
| Módulo afectado | M00 (catálogo `modules/m00_core/config/module_catalog.yaml`) |
| Solicitado por | Equipo de arquitectura CDIP (fase M01) |
| Aprobado por | Responsable del proyecto CDIP (aprobación expresa, limitada a este cambio, tras superar las pruebas de aceptación de M01) |
| Fecha de aprobación | 2026-12-03 |

## Motivo

M01 — Dashboard está implementado. Mientras figure como `planned`, M00 rechaza su registro (comportamiento correcto),
y M01 no puede aparecer como operativo.

## Cambio (único)

```diff
-  - {id: M01, slug: dashboard, name: Dashboard, status: planned, reserved_namespace: dashboard}
+  - {id: M01, slug: dashboard, name: Dashboard, status: implemented, reserved_namespace: dashboard}
```

**Sin cambios en la lógica de M00.** No se modifica ningún otro fichero protegido por esta CR.

## Precondición cumplida

Pruebas de aceptación de M01 superadas antes de aplicar el cambio:
backend (50), integración con M00 real (3), Compose resuelto (6), E2E fase `planned` (10/10) y E2E fase `outage` (10/10).

## Aplicación conjunta con CR-0002

CR-0002 (pruebas de M00 que codifican el estado de la fase 0) es inseparable de esta CR: con el catálogo actualizado,
esas aserciones fallan, y con ellas actualizadas sin el catálogo, también. `scripts/m00_baseline.py update` exige
la regresión completa en verde y registra una única CR por re-firma. Por eso el baseline se re-firma **una vez, bajo
CR-0001, tras aplicar ambas CR**. El historial del lock lista los 4 ficheros. El catálogo pertenece a CR-0001 y los 3
ficheros de prueba a CR-0002.

## Despliegue

Reconstrucción de la imagen `cdip-core:0.1.0` desde los ficheros de M00 (código idéntico, catálogo actualizado) y
recreación del contenedor `cdip-core`.
