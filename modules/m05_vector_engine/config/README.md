# Configuración de M05 — Motor vectorial

| Variable | Por defecto | Descripción |
|---|---|---|
| `CDIP_M05_DOCINTEL_URL` | — | API de M04: eventos `docintel.*` y fragmentos (solo lectura) |
| `CDIP_M05_REPOSITORY_URL` | — | API de M03: eventos de ciclo de vida (borrado, restauración, purga) |
| `CDIP_M05_IAM_URL` / `_SERVICE_TOKEN_FILE` | — | Identidad (M14). Sin M14 todas las peticiones responden 503 (fail-closed) |
| `CDIP_M05_OLLAMA_URL` | — | Runtime local `cdip-ollama` (red interna sin salida a Internet) |
| `CDIP_M05_EMBED_MODEL` / `_EMBED_DIM` | `bge-m3` / `1024` | Modelo de embeddings; si cambia, se reindexa automáticamente |
| `CDIP_M05_EMBED_BATCH` / `_EMBED_THREADS` | `16` / `4` | Lote e hilos por petición de embeddings (CPU) |
| `CDIP_M05_MAX_ATTEMPTS` / `_RETRY_BACKOFF_S` | `4` / `20` | Reintentos de errores transitorios |
| `CDIP_M05_KEEP_OLD_VERSIONS` | `false` | Si es `false`, al activar una versión se eliminan los índices de las anteriores |
| `CDIP_M05_TEXT_SEARCH_CONFIG` | `spanish` | Configuración de búsqueda de texto completo de PostgreSQL |
| `CDIP_M05_RRF_K` | `60` | Constante de la fusión por rangos recíprocos (búsqueda híbrida) |
