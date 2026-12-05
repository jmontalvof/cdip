# AGENTS.md — Reglas para agentes que trabajan en este repositorio

Este documento aplica a cualquier agente, humano o de IA (p. ej. asistentes de código), que modifique CDIP.
Sobre los agentes que **forman parte** de la plataforma, ver [AGENT_HARNESS.md](AGENT_HARNESS.md).

## Alcance y autorización

- Arquitectura definitiva de **ocho módulos** (CR-0007, ADR-020): M00, M01, M02, M03, M04, M05, M07 y M14. No introducir nuevos módulos independientes.
- Fase actual: implementación de la directiva final (fases B–J) bajo CR-0007. M03 cerrado (CR-0006). M00, M01 y M02 cerrados; CR-0005 en observación. M14 (fase C), M04 (fase D), M05 (fase E), M07 (fase F) y M02 0.2.0 (fase G: portal y editor PDF) implementados; las escrituras de M03 exigen identidad de M14. Retomar el trabajo desde `docs/IMPLEMENTATION_CHECKPOINT.md`.
- Idioma oficial de toda la interfaz: **español de España (es-ES)** (ADR-018), con i18n centralizada propia de cada frontend.
- Todo módulo nuevo debe usar `timeout_keep_alive` > 5 s en uvicorn y `keepalive_expiry` < 5 s en su cliente de M00
  (carrera de keep-alive documentada en `docs/modules/M01_DASHBOARD.md`).
- Rama de trabajo: `develop`. **No hacer commit ni push** sin presentar evidencias de validación y recibir autorización.
- No simular módulos como operativos. Un módulo no implementado debe aparecer como `planned` o `not_deployed`.

## M00 congelado

- M00 está **cerrado**. No modificar ningún fichero protegido sin una Change Request aprobada
  (`docs/change-control/`). `tests/platform/test_m00_baseline.py` y el hook `scripts/hooks/pre-commit` lo hacen cumplir.

## Protección de infraestructura (host compartido)

- Antes de cambiar nada: auditar Git, CPU, RAM, disco, contenedores, redes y puertos.
- **Prohibido** modificar, detener, reiniciar o eliminar recursos que no sean `cdip-*`
  (ARIS, CDR, COP, Langfuse, Jenkins, open-webui, k3s, etc.). Ver [PROTECTED_RESOURCES.md](PROTECTED_RESOURCES.md).
- **Prohibidos** los comandos Docker globales o destructivos: `docker system|volume|network|image prune`,
  `docker rm -f $(docker ps ...)`, `docker compose down -v` fuera del proyecto `cdip` y cualquier `kubectl` mutante.
  `tests/platform/test_protected_resources.py` lo verifica en todo el repositorio.
- Usar siempre `docker compose -p cdip ...` y nombres `cdip-*`.
- No leer secretos ni ficheros de otros proyectos (`/opt/aris*`, `/opt/cdr`, etc.).
- Verificar después de cada despliegue: `scripts/protected_resources_check.sh compare <snapshot>`.

## Reglas de código

- Prohibido importar código de otro módulo (ARCH002/ARCH003) y acceder a sus esquemas o buckets (ARCH004).
- Comunicación entre módulos solo por la API HTTP y eventos que cumplan los contratos publicados.
- Una versión de contrato publicada **nunca se edita**: se publica una nueva y se actualiza el lock con
  `scripts/contracts_lock.py update`, que rechaza modificaciones.
- El Core no puede depender de librerías funcionales (ARCH005).

## Evidencias

- No declarar ninguna prueba superada sin haberla ejecutado y sin mostrar la salida real.
- `scripts/validate.sh` es la puerta de calidad: arquitectura, lock de contratos, pytest, compose y recursos protegidos.
