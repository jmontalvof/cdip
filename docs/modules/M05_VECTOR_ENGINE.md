# M05 — Motor vectorial

| Campo | Valor |
|---|---|
| ID / slug | `M05` / `vector-engine` (absorbe la búsqueda semántica del antiguo M06) |
| Versión | 0.1.0 |
| Estado | Implementado (CR-0007, fase E) |
| Paquete | `cdip_vectors` (`modules/m05_vector_engine/backend/cdip_vectors`) |
| Servicio | `cdip-m05`, **sin puertos en el host**; redes `cdip-net`, `cdip-data-internal` y `cdip-ai-internal` |
| Datos | Base de datos y esquema `cdip_m05` en `cdip-pg` con pgvector 0.8 (índice HNSW coseno) y texto completo en español |
| Embeddings | `bge-m3` (1024 dimensiones) en el runtime local `cdip-ollama` (ADR-023); sin servicios externos |
| Contratos | `vectors.search-request`, `vectors.search-result`, `vectors.index-job` y `vectors.stats`, todos `@1.0.0`. Consume `docintel.event@^1.0`, `docintel.chunk@^1.0`, `documents.lifecycle-event@^1.1` e `iam.introspection@^1.0` |

## Funciones

- **Indexación por eventos (pull):** `docintel.chunks-ready` de M04 crea un trabajo por (documento, versión) que lee los
  fragmentos de M04, calcula los embeddings por lotes y los guarda junto con el `tsvector` en español. Progreso real
  (`chunks_done`/`chunks_total`), reintentos de errores transitorios y reanudación tras reinicio.
- **Deduplicación:** caché de embeddings por `sha256(modelo + texto normalizado)`. Una versión nueva solo calcula los
  fragmentos que han cambiado; los textos repetidos se calculan una vez.
- **Activación de versiones (§12):** la versión nueva se sirve solo cuando su indexación ha terminado; hasta entonces se
  sigue sirviendo la anterior. Al activarla se eliminan los índices de las versiones anteriores (configurable).
- **Ciclo de vida (M03):** documentos eliminados, en cuarentena o con fallo de integridad dejan de servirse; al
  restaurarlos vuelven; la purga borra todo su índice.
- **Reindexación automática** cuando cambia el modelo de embeddings, y manual por el propietario (un documento) o por un
  administrador (todo el índice).
- **Búsqueda** semántica (coseno, HNSW con `iterative_scan`), textual (OR de lexemas con stemming español, `ts_rank_cd`)
  o híbrida (fusión por rangos recíprocos). Filtros por documento y versión. Cada resultado lleva documento, versión,
  página, caja y sección: la base de las citas verificables de M07. Si el runtime de embeddings cae, la híbrida degrada
  a textual y lo indica (`degraded: true`).
- **Permisos:** un usuario solo busca en sus documentos; el campo `owner` solo lo respetan las identidades de servicio.
  M07 reenvía el token del usuario final, de modo que el alcance del usuario se aplica de extremo a extremo.

## API v1 (todas requieren identidad M14; fail-closed)

| Método y ruta | Acceso |
|---|---|
| `POST /api/v1/search` | Usuario (sus documentos) o servicio |
| `GET /api/v1/jobs[?document_id=]` | Usuario (los suyos) o servicio |
| `GET /api/v1/documents/{doc}` | Estado del índice: versión activa, última, versiones indexadas |
| `POST /api/v1/documents/{doc}/reindex` | Propietario o administrador |
| `POST /api/v1/reindex` | Administrador |
| `GET /api/v1/stats` | Servicios y administradores |

## Rendimiento medido (CPU, sin GPU)

bge-m3 con 4 hilos: unos 0,85 s por fragmento de 900 caracteres (lotes de 16). Una consulta híbrida típica tarda menos de
1 s con el modelo cargado.

## Pruebas

- Unitarias (`tests`): 17.
- Integración (`scripts/cdip_db_integration.sh m05_vector_engine /module/tests`): PostgreSQL + pgvector reales y
  bge-m3 real (el runner se conecta a `cdip-ai-internal`).
- E2E operativa (`scripts/m05_e2e.sh`): cadena real M14 → M03 → M04 → M05.

## CR-0009 — Multiformato y archivos masivos

**0.2.0.** Indexación por bloques de 256 fragmentos (M04 `/chunks?offset&limit`), activación al final, `locator` en los
resultados (`vectors.search-result@1.1.0`), cancelación (`POST /api/v1/jobs/{d}/{v}/cancel`).
