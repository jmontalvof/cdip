# CR-0000 — Cierre formal y baseline de M00 Core

| Campo | Valor |
|---|---|
| Estado | Aprobado |
| Módulo afectado | M00 |
| Solicitado por | Equipo de arquitectura CDIP |
| Aprobado por | Responsable del proyecto CDIP (autorización expresa de cierre de M00 y commit/push en `origin/develop`) |
| Fecha de aprobación | 2026-12-02 |

## Motivo

Cierre formal de la fase 0 (M00 — Core) y congelación de su estado validado.

## Cambio

Baseline inicial (sha256) de todos los ficheros protegidos de M00 en `m00_baseline.lock.json`.

## Condiciones de la aprobación (verificadas antes del commit)

1. Ejecución completa de las pruebas con el número exacto de superadas, fallidas y omitidas.
2. Verificación de los contratos de Harness y Guardrails, del aislamiento de fallos y de la modularidad estricta.
3. Recursos de COP, CDR, ARIS y otras plataformas sin modificar.
4. Auditoría de Git sin secretos, credenciales, claves privadas ni ficheros sensibles.
5. Evaluación de licencias permisivas documentada (`docs/architecture/TECHNOLOGY_EVALUATION.md`).
6. Decisiones pendientes registradas (`ARCHITECTURE.md` §6).

## Restricciones vigentes

- M00 queda congelado: cualquier cambio requiere una nueva CR aprobada y regresión completa.
- No se inicia M01 ni ningún otro módulo sin autorización expresa.
