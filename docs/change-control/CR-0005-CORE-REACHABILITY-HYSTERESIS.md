# CR-0005 — Histéresis en la detección de "núcleo no accesible" (M01 y M02)

| Campo | Valor |
|---|---|
| Estado | **Propuesta · no aprobada · en observación** (no implementada) |
| Módulos afectados | M01 (cerrado) y M02. M00 no cambia. |
| Origen | Observación de estabilidad del 2026-12-03 |
| Fecha | 2026-12-04 |

## Hallazgo

En la observación de 10 minutos en reposo del 2026-12-03, M01 registró **un único episodio**:
- 14:01:34: una consulta a M00 superó el timeout de 2 s (`CoreUnavailable: ReadTimeout`).
- M01 marcó el núcleo como no accesible con ese único fallo.
- M00 registró `running → degraded` y, 10 s después, la vuelta a `running`.

En ese momento, el host tenía una carga de 13 a 20 sobre 16 vCPU y los contenedores CDIP (0,5 CPU) estaban limitados por
cuota en el 15–16 % de los periodos. El evento se observó en directo. El registro de eventos de M01 es en memoria y se
perdió con el reinicio del VPS, así que no se conserva el fichero original.

## Verificación después del reinicio del VPS (2026-12-04)

- **Observación 1** (13:12–13:22 UTC, en reposo): 109 muestras sin anomalías y 0 `ReadTimeout` en M01 y en M02.
- **Regresión completa y pruebas de aislamiento:** 0 `ReadTimeout`. Las únicas transiciones fueron las provocadas a
  propósito.
- **Observación 2** (14:18–14:28 UTC, tras las correcciones CSS): 106 muestras sin anomalías y 0 `ReadTimeout` / 0
  `CoreUnavailable` en M01 y en M02. La cuota de CPU limitó el 19 % de los periodos en `cdip-core`, el 18,5 % en `cdip-m01`
  y el 16,6 % en `cdip-m02` (`obs2_throttling.txt`).
- **Limitación por cuota:** persiste entre el 15 % y el 19 % de los periodos incluso con la carga del host baja (1,5 a 2,7). Se
  debe al límite de 0,5 CPU con ráfagas de Python.
- **Condición de la medida:** las demás plataformas del host estaban paradas. **No se ha reproducido el escenario con
  carga.**

## Propuesta (si se aprueba)

1. **M01 y M02:** declarar el núcleo "no accesible" solo tras **2 fallos consecutivos** del sondeo en segundo plano
   (≈10–20 s).
   - Un fallo aislado se registra como aviso, no como caída.
   - Pruebas unitarias: un fallo aislado no cambia la readiness; dos fallos seguidos sí; la recuperación es inmediata.
2. **Alternativa o complemento (despliegue de M00, requiere CR propia):** subir `cdip-core` de 0,5 a 1 CPU.

## Recomendación

**No implementar todavía.**
- Repetir una observación de 30 minutos cuando las demás plataformas del host vuelvan a estar en marcha.
- Si reaparece algún `ReadTimeout` aislado, aprobar la opción 1.

El riesgo actual es bajo: un episodio de 10 s en `degraded` sin pérdida de servicio, porque el panel y el portal siguen
respondiendo.
