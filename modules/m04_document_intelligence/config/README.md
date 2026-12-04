# Configuración de M04 — Inteligencia documental

| Variable | Por defecto | Descripción |
|---|---|---|
| `CDIP_M04_REPOSITORY_URL` | — | API de M03; M04 solo lee (eventos, metadatos y contenido verificado por SHA-256) |
| `CDIP_M04_IAM_URL` | — | Introspección de M14. Sin M14 todas las lecturas responden 503 (fail-closed) |
| `CDIP_M04_SERVICE_TOKEN_FILE` | — | Identidad de servicio de M04 (`secrets/cdip_service_token_m04`) |
| `CDIP_M04_JOB_CONCURRENCY` | `1` | Trabajos simultáneos (máximo 4) |
| `CDIP_M04_WORKER_MEMORY_MIB` / `_WORKER_TIMEOUT_S` | `1536` / `3600` | Límite de memoria (RLIMIT_AS) y tiempo del proceso de extracción |
| `CDIP_M04_MAX_ATTEMPTS` / `_RETRY_BACKOFF_S` | `3` / `20` | Reintentos automáticos de errores transitorios (espera lineal) |
| `CDIP_M04_MAX_PAGES` | `2000` | Páginas máximas por documento |
| `CDIP_M04_OCR_ENABLED` / `_OCR_LANG` / `_OCR_DPI` | `true` / `spa+eng` / `200` | OCR con Tesseract de las páginas sin texto |
| `CDIP_M04_MIN_TEXT_CHARS` | `25` | Por debajo de este número de caracteres la página se considera escaneada |
| `CDIP_M04_CHUNK_CHARS` / `_CHUNK_OVERLAP` | `900` / `150` | Tamaño y solapamiento de los fragmentos (nunca cruzan de página) |
| `CDIP_M04_DB_*` | `cdip-pg`, `cdip_m04`, `cdip_m04_app` | Base de datos propia en `cdip-pg` |
