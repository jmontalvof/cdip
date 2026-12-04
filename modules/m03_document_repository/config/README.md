# Configuración de M03 — Repositorio documental

Variables de entorno con prefijo `CDIP_M03_` (validación fail-closed en `cdip_documents/config.py`).

| Variable | Por defecto | Descripción |
|---|---|---|
| `CDIP_M03_MAX_DOCUMENT_BYTES` | `104857600` (100 MiB) | Tamaño máximo por documento (D5) |
| `CDIP_M03_STORAGE_QUOTA_BYTES` | `21474836480` (20 GiB) | Cuota total del almacén (D5) |
| `CDIP_M03_RETENTION_DAYS` | `30` | Días entre `deleted` y la purga definitiva (D5) |
| `CDIP_M03_MIN_FREE_BYTES` | `10737418240` (10 GiB) | Espacio libre mínimo del volumen para aceptar escrituras |
| `CDIP_M03_PURGE_INTERVAL_S` | `3600` | Periodicidad de la purga (0 la desactiva) |
| `CDIP_M03_VERIFY_INTERVAL_S` | `86400` | Antigüedad máxima de la última verificación SHA-256 de cada contenido |
| `CDIP_M03_VERIFY_RATE_MIB_S` | `20` | Velocidad máxima de la verificación periódica (host compartido) |
| `CDIP_M03_RECONCILE_INTERVAL_S` / `_GRACE_S` | `900` / `300` | Reconciliación de ficheros temporales y huérfanos |
| `CDIP_M03_PDF_CHECK_TIMEOUT_S` / `_MEMORY_MIB` / `_CPU_S` | `20` / `192` / `15` | Límites del subproceso de validación de PDF |
| `CDIP_M03_PDF_CHECK_CONCURRENCY` | `2` | Validaciones de PDF simultáneas como máximo (las demás esperan turno) |
| `CDIP_M03_DB_*` | `cdip-m03-db`, `cdip_m03`, `cdip_m03_app` | Base de datos propia; contraseña desde `CDIP_M03_DB_PASSWORD_FILE` (secreto Docker) |

**No configurable:** las escrituras están bloqueadas en código (`policy.INGESTION_ALLOWED = False`) hasta M14.
Ninguna variable de entorno puede habilitarlas.
