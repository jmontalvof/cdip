# Reglas de desarrollo

## Obligatorias (verificadas automáticamente)

| Regla | Verificación |
|---|---|
| Estructura de módulo completa (`module.yaml`, `backend/`, `contracts/`, `config/`, `frontend/`, `tests/`, doc) | ARCH001 |
| Sin imports Python entre módulos, incluidos `importlib.import_module` y `__import__` | ARCH002 |
| Sin imports frontend entre módulos | ARCH003 |
| Sin referencias a esquemas o buckets de otro módulo | ARCH004 |
| El Core no depende de librerías funcionales | ARCH005 |
| Paquetes únicos con prefijo `cdip_` | ARCH006 |
| Contratos inmutables | `scripts/contracts_lock.py check` |
| Superficie de API pública estable | snapshot OpenAPI (`tests/platform/snapshots/openapi_paths.json`) |
| Recursos `cdip-*`, puertos `127.0.0.1:17000-17099`, sin comandos destructivos globales | `test_protected_resources.py` |
| Sin secretos en el repositorio | `test_no_secrets_in_repository` |
| M00 congelado: sin cambios sin CR aprobada | `scripts/m00_baseline.py check`, `test_m00_baseline.py` |
| Dependencias con licencia permisiva (MIT, BSD, Apache-2.0, PostgreSQL); copyleft solo con decisión aprobada | Revisión en la CR o fase; ver `docs/architecture/TECHNOLOGY_EVALUATION.md` |

Ejecutar todo con:

```bash
scripts/validate.sh
```

## Contratos

- Formato: JSON Schema 2020-12 con `$id = cdip://contracts/<name>/<version>` y metadatos `x-cdip-contract`
  (`name`, `version`, `owner`, `status`, `intended_provider`).
- Nombre `<namespace>.<entidad>`; versión semver. Las referencias de consumo usan `name@^MAJOR.MINOR`.
- Cada contrato tiene al menos un ejemplo válido y uno inválido en `contracts/examples/<name>/`.
- **Nunca editar una versión publicada.** Cambios compatibles → nueva minor; incompatibles → nueva major,
  manteniendo la anterior mientras haya consumidores.
- Tras añadir una versión: `scripts/contracts_lock.py update`.

## Código

- Python 3.12, tipado, sin estado global mutable salvo en el composition root (`create_app`).
- Errores hacia el exterior genéricos y con `correlation_id`; el detalle va solo al log.
- Toda llamada saliente: timeout explícito, propagación de `X-Correlation-ID` y `traceparent`, y sin seguir redirecciones por defecto.
- Logs JSON estructurados sin contenido documental ni PII.
- Dependencias fijadas en `requirements.txt` del módulo, con licencia evaluada antes de instalar.

## Git

- Rama de trabajo `develop`. PR hacia `main`.
- **Sin commit ni push sin evidencias de validación y autorización expresa.**
- No versionar `.env`, `.venv`, secretos ni artefactos locales.

## Docker

- Siempre `docker compose -p cdip ...`. Nombres `cdip-*`.
- Contenedores sin root, `read_only`, `cap_drop: [ALL]`, `no-new-privileges` y límites de CPU, memoria y PIDs.
- Prohibidos los comandos `prune` globales y las operaciones sobre recursos ajenos (ver [AGENTS.md](AGENTS.md)).
