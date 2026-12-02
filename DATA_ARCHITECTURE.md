# Arquitectura de datos

## 1. Propiedad de datos

- Cada módulo es **propietario exclusivo** de sus datos y nadie más los lee ni los escribe directamente.
- Esquema PostgreSQL: `cdip_mNN` (o `cdip_mNN_*`). Bucket de objetos: `cdip-mNN` (o `cdip-mNN-*`).
- La propiedad se declara en `module.yaml` (`data.owns_schemas` y `data.owns_buckets`). El Core rechaza en el registro:
  - nombres sin el prefijo del propio módulo;
  - recursos ya reclamados por otro módulo.
- `archcheck` (ARCH004) rechaza en código `.py` y `.sql` cualquier referencia a `cdip_mNN` o `cdip-mNN-*` de otro módulo.
- El acceso a datos ajenos se hace **solo** por la API del propietario o por eventos (`core.event-envelope`).
- Credenciales de base de datos **por módulo**: un rol PostgreSQL con permisos solo sobre su esquema
  (defensa en profundidad además de la validación estática).

## 2. Persistencia de M00 (fase 0)

M00 **no tiene base de datos**. Registro, contratos e historial de ciclo de vida están en memoria y se reconstruyen:

- desde disco (`modules/*/module.yaml` y contratos) mediante discovery, y
- mediante auto-registro de módulos en ejecución.

Los contratos son ficheros versionados en Git y su integridad se garantiza con `contracts.lock.json`.

## 3. Modelo previsto (no implementado)

| Módulo | Datos | Almacenamiento previsto |
|---|---|---|
| M03 | PDF originales (inmutables, sha256), metadatos y versiones | Objeto `cdip-m03-originals` (SeaweedFS o volumen por contenido, DP-002) + `cdip_m03` |
| M04 | Texto por página, layout, tablas, resultado de OCR y spans | `cdip_m04` (+ `cdip-m04-artifacts`) |
| M05 | Chunks y embeddings (BGE-M3 denso y disperso) | `cdip_m05` con pgvector (HNSW) |
| M06 | Índice léxico (tsvector/BM25) y fusión híbrida | `cdip_m06` |
| M07 | Respuestas, citas y validaciones | `cdip_m07` |
| M08 | Entidades y relaciones | PostgreSQL + Apache AGE en `cdip_m08` (recomendado, DP-004 pendiente) |
| M09 | Agentes, herramientas, checkpoints y memoria | `cdip_m09` |
| M10 | Políticas, veredictos y aprobaciones HITL | `cdip_m10` (auditoría append-only) |
| M12 | Trazas y métricas | Backend OTel propio |
| M13 | Datasets y resultados de evaluación | `cdip_m13` |
| M14 | Identidades, roles y auditoría | `cdip_m14` |

### Trazabilidad de citas (requisito transversal)

`documento (sha256) → página → span de caracteres / bbox → chunk → embedding → respuesta`.
Cada eslabón conserva `document_id`, `document_sha256` y `page`, de modo que cualquier cita
(`guardrails.citation-reference`) se puede verificar contra el original almacenado por M03 y mostrar en M16.

## 4. Clasificación y retención

Clasificaciones: `public`, `internal`, `confidential` y `restricted`, presentes en los contratos.
Los datos `confidential` y `restricted` solo se procesan con modelos locales (regla de `harness.model-route`).
La memoria de agentes exige expiración (`harness.memory-record.expires_at`).
