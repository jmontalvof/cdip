# Configuración de M07 — Motor RAG

| Variable | Por defecto | Descripción |
|---|---|---|
| `CDIP_M07_VECTORS_URL` / `_DOCINTEL_URL` / `_REPOSITORY_URL` | — | M05 (búsqueda), M04 (texto por página) y M03 (títulos). Siempre con el token del usuario final |
| `CDIP_M07_IAM_URL` / `_SERVICE_TOKEN_FILE` | — | Identidad (M14). Fail-closed |
| `CDIP_M07_OLLAMA_URL` | — | Runtime local `cdip-ollama` (sin salida a Internet) |
| `CDIP_M07_DEFAULT_MODEL` / `_ALLOWED_MODELS` | `qwen2.5:7b` / `qwen2.5:7b,qwen2.5:1.5b` | Modelo por defecto y modelos seleccionables por el usuario |
| `CDIP_M07_LLM_THREADS` / `_LLM_CTX` | `8` / `8192` | Hilos de CPU y contexto por generación |
| `CDIP_M07_MAX_CONCURRENT_GENERATIONS` | `2` | Generaciones simultáneas (el resto espera) |
| `CDIP_M07_MAX_ANSWER_TOKENS` / `_TEMPERATURE` | `700` / `0.1` | Longitud máxima y temperatura de las respuestas |
| `CDIP_M07_TOP_K` / `_CONTEXT_CHARS` | `6` / `6000` | Fragmentos recuperados y presupuesto de contexto |
| `CDIP_M07_MIN_SEMANTIC_SCORE` | `0.45` | Por debajo (y sin coincidencia textual) un fragmento no se considera evidencia |
| `CDIP_M07_HISTORY_TURNS` | `4` | Turnos previos de la conversación que se incluyen |
