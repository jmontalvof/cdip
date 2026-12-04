# CR-0004 — Activación de M02 (Asistente cognitivo, portal del usuario final)

| Campo | Valor |
|---|---|
| Estado | **Aprobado · implementado · CERRADO** (2026-12-04) |
| Módulo afectado | M00: catálogo (`modules/m00_core/config/module_catalog.yaml`) y 3 aserciones de fase |
| Solicitado por | Responsable del proyecto CDIP (DP-014 opción A aprobada el 2026-12-03; fase 2) |
| Aprobado por | Responsable del proyecto CDIP (aprobación expresa) |
| Fecha de aprobación | 2026-12-03 |

## Motivo

Con DP-014 opción A, el portal del usuario final es el frontend de M02. Para que M00 acepte el registro de M02 y este pueda
mostrarse como operativo, su estado en el catálogo debe pasar de `planned` a `implemented`. El catálogo pertenece a M00.

Además, crear `modules/m02_cognitive_assistant/` rompe una prueba protegida que fija qué directorios de módulos pueden existir.
Por eso, igual que con CR-0001 y CR-0002, se solicitan los dos cambios juntos.

## Cambio propuesto (único, aplicado tras superar la aceptación de M02)

```diff
# modules/m00_core/config/module_catalog.yaml
-  - {id: M02, slug: cognitive-assistant, name: Cognitive Assistant, status: planned, reserved_namespace: assistant}
+  - {id: M02, slug: cognitive-assistant, name: Cognitive Assistant, status: implemented, reserved_namespace: assistant}
```

Aserciones de fase (solo pruebas):

| Fichero | Antes | Después |
|---|---|---|
| `modules/m00_core/tests/test_discovery.py` | `["M00", "M01"]` | `["M00", "M01", "M02"]` |
| `modules/m00_core/tests/test_registry.py` | `["M00", "M01"]` | `["M00", "M01", "M02"]` |
| `tests/platform/test_security_and_regression.py` | `["m00_core", "m01_dashboard"]` | `["m00_core", "m01_dashboard", "m02_cognitive_assistant"]` |

**Sin cambios en la lógica de M00.** El nombre del catálogo (`Cognitive Assistant`) se conserva como identificador; el
nombre visible en español lo resuelve cada frontend (ADR-018).

## Alcance de M02 en esta fase (para conocimiento; no requiere CR)

- **Servicio:** `cdip-m02` en `127.0.0.1:17002`, solo loopback y túnel SSH. Patrón BFF: el navegador solo habla con M02.
- **Interfaz** en es-ES con los temas claro, oscuro y azul tecnológico. Secciones: nueva conversación, historial de
  conversaciones, mis documentos, adjuntar PDF, buscar información, comparar documentos, investigar, mis informes,
  biblioteca documental, visor de documentos, referencias y fuentes, progreso de procesamiento, y campo de consulta en
  lenguaje natural.
- **Sin simulación.** Cada función consulta a M00 si su servicio proveedor está operativo:

  | Función | Proveedor |
  |---|---|
  | Documentos | M03 |
  | Procesamiento | M04 |
  | Búsqueda | M06 |
  | Respuestas | M07 y M11 |
  | Informes | M15 |
  | Visor | M16 |

  Hoy ninguno está implementado, y las cargas y la ejecución de agentes siguen prohibidas hasta M14 (Harness y Guardrails en
  `fail_closed`). Por eso **todas las funciones se mostrarán como "no disponible todavía", con los controles deshabilitados**.
  No habrá respuestas, documentos, historiales ni progresos ficticios.
- **El usuario final no ve el catálogo técnico ni los componentes internos.** Los mensajes de disponibilidad no nombran
  módulos (M03…), servicios ni contratos.
- **Contratos propios:** `assistant.portal-status@1.0.0` (disponibilidad por función, sin detalles internos). Consume
  `core.*` igual que M01.

## Análisis de impacto

- **Contratos:** ninguno de M00 cambia. M02 publica contratos nuevos en su propio namespace `assistant.*`.
- **API pública de M00:** sin cambios; el snapshot OpenAPI no varía.
- **Seguridad:** M02 se registrará con el token del secreto de Docker existente. Sin cargas ni ejecución de agentes.
- **Otros módulos:** M01 mostrará M02 como `Operativo` cuando esté registrado; el resto sigue igual.
- **Recursos:** un contenedor nuevo, `cdip-m02` (≤0,5 CPU, ≤192 MiB, ≤64 PIDs).

## Plan de pruebas y regresión

Antes de aplicar la CR: M02 en verde (unitarias, integración con el M00 real, E2E con Playwright en el contenedor existente).
Esto prueba que M00 **rechaza** M02 mientras esté `planned` (los fallos previstos son exactamente las 3 aserciones de fase).
Después: `scripts/m00_baseline.py update --cr CR-0004`, `validate.sh` en verde, regresión completa de M00 y M01, aislamiento
de fallos (caída de M00, de M01 y de M02) y comparación de recursos protegidos.

## Plan de vuelta atrás

Revertir la línea del catálogo y las 3 aserciones, re-firmar el baseline y detener `cdip-m02` (`docker compose -p cdip stop cdip-m02`).

## Adaptaciones de pruebas de M01 (no protegidas por el baseline de M00)

Activar M02 cambia hechos reales que dos pruebas de plataforma de M01 tenían fijados. Se adaptaron para **derivar lo esperado
del catálogo real**, sin relajar las aserciones:
- `tests/platform/test_m01_integration.py`: módulo planificado → `NOT_IMPLEMENTED`; implementado y no registrado → `DEGRADED`.
- `tests/platform/test_compose_resolved.py`: servicios `cdip-core`, `cdip-m01` y `cdip-m02`; puertos 17000, 17001 y 17002;
  M02 sin `depends_on` ni referencias a M01.
- E2E de M01 (`test_phase_registered`): planificado → `NOT_IMPLEMENTED`, implementado → `HEALTHY`.

## Evidencias (tras la implementación)

Fecha: 2026-12-03 (validación visual aprobada y cierre autorizado por el responsable el 2026-12-04).

1. **Aceptación de M02 antes de aplicar la CR (catálogo con M02 `planned`):**
   - Backend M02: 26/26. Frontend M02 (Docker): typecheck correcto, Vitest 11/11, build correcta.
     Integración con el M00 real: 3/3.
   - Desplegado `cdip-m02` en `127.0.0.1:17002`. M00 **rechazó** el registro ("M02 is 'planned' in the catalog and cannot
     register") y el portal siguió funcionando: E2E `planned` **9/9**.
   - Regresión completa: **323 pasan y 2 fallan, exactamente las previstas**:
     - `test_discovers_real_repository`: M00 pone en cuarentena el directorio de M02 por estar `planned`;
     - `test_catalog_has_17_modules_and_only_authorized_implemented`: directorio de módulo aún no autorizado.

     Validación de arquitectura: PASS (3 módulos).
2. **Aplicación:** 1 línea del catálogo y 3 aserciones de fase (5 líneas en 4 ficheros). Ninguna línea de lógica de M00.
   `scripts/m00_baseline.py update --cr CR-0004`: regresión 321 pasan y 1 omitida (la herramienta excluye
   `test_m00_baseline.py`), **+0 -0 ~4**; baseline de 117 ficheros firmado bajo CR-0004.
3. **Después:**
   - `cdip-core` reconstruido (mismo código, catálogo nuevo). M01 y M02 se registran solos: M00, M01 y M02 `running`.
   - `scripts/validate.sh`: **326 pasan, 0 fallan, 0 omitidas**; arquitectura, lock de contratos, baseline, pytest, Compose y
     recursos protegidos en PASS (86 contenedores, 40 redes y 70 volúmenes ajenos sin cambios).
   - E2E `registered`: M02 **9/9**, M01 **11/11**.
   - `scripts/m02_isolation_check.sh`:
     - M00 caído → M02 sano, E2E `outage` 9/9 y recuperación;
     - M01 caído → portal con HTTP 200;
     - M02 caído → M01 sano y muestra M02 en `ERROR`.
   - `scripts/m01_isolation_check.sh`: 11/11. Reinicios de contenedor: 0.


## Cierre (2026-12-04)

- **Validación visual** aprobada por el responsable; los ajustes solicitados (etiquetas del menú y adaptación a resoluciones)
  se aplicaron y verificaron antes del cierre.
- **Evidencias de cierre** (`reports/local/finished/`, fuera de Git):
  - 7 informes PDF;
  - `CDIP_Informes_M01_M02_2026-12-04.zip` con las evidencias en bruto;
  - `SHA256SUMS.txt`.
- **Regresión final:** `validate.sh` con 326 pasan y 6/6 PASS.
- **Restricciones que se mantienen:** cargas de documentos y ejecución de agentes bloqueadas; Harness y Guardrails en
  `fail_closed`; M00 congelado; CR-0005 en observación, sin implementar; sin aumento de CPU de `cdip-core`.
