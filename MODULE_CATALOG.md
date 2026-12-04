# Catálogo de módulos CDIP

Fuente de verdad: [`modules/m00_core/config/module_catalog.yaml`](modules/m00_core/config/module_catalog.yaml).
El Core rechaza el registro de cualquier módulo cuyo estado en el catálogo no sea `implemented`.

Los nombres del catálogo son identificadores técnicos y no se traducen. Cada frontend muestra un nombre visible en
español (es-ES, ADR-018) resuelto por ID; por ejemplo, M00 «Núcleo», M01 «Panel administrativo» y M02 «Asistente cognitivo».

| ID | Módulo | Slug | Namespace reservado | Estado | Responsabilidad prevista |
|---|---|---|---|---|---|
| M00 | Core | `core` | `core.*` | **implemented** | Registro, descubrimiento, ciclo de vida, contratos, salud, correlación, validación de arquitectura |
| M01 | Dashboard | `dashboard` | `dashboard.*` | **implemented** (CR-0001) | Panel administrativo: estado de la plataforma (consume la API de M00; M12 en el futuro) |
| M02 | Cognitive Assistant | `cognitive-assistant` | `assistant.*` | **implemented** (CR-0004) | Portal del usuario final (DP-014 A): asistente conversacional, adjuntar uno o varios PDF, documentos, búsqueda, informes |
| M03 | Document Repository | `document-repository` | `documents.*` | **implemented** (CR-0006) | Almacenamiento permanente de originales, versionado e integridad (sha256); escrituras bloqueadas hasta M14 |
| M04 | Document Intelligence | `document-intelligence` | `docintel.*` | planned | Extracción de texto, tablas y layout, OCR |
| M05 | Vector Engine | `vector-engine` | `vectors.*` | planned | Embeddings (BGE-M3) e índice vectorial (pgvector) |
| M06 | Semantic Search | `semantic-search` | `search.*` | planned | Búsqueda textual, semántica e híbrida multidocumento |
| M07 | Cognitive RAG | `cognitive-rag` | `rag.*` | planned | Hybrid RAG con citas verificables a documento y página |
| M08 | Knowledge Graph | `knowledge-graph` | `graph.*` | planned | Extracción de entidades y relaciones, GraphRAG |
| M09 | Agent Harness | `agent-harness` | `harness.*` | planned | Registro y ciclo de vida de agentes, herramientas, contexto, memoria, estado, checkpoints, presupuestos |
| M10 | Guardrails Engine | `guardrails-engine` | `guardrails.*` | planned | Guardrails de entrada, ejecución y salida, DLP, prompt injection, validación de citas, HITL |
| M11 | LLM Gateway | `llm-gateway` | `llm.*` | planned | Model Router, acceso a modelos locales y remotos, cuotas |
| M12 | Agent Monitor & Observability | `agent-monitor` | `observability.*` | planned | Trazas, métricas y monitorización de agentes en tiempo real |
| M13 | AI Evals | `ai-evals` | `evals.*` | planned | Evaluación offline y online (Ragas, DeepEval), hooks de evaluación |
| M14 | Security & IAM | `security-iam` | `iam.*` | planned | Identidad, autenticación, autorización y auditoría |
| M15 | Reports | `reports` | `reports.*` | planned | Informes y exportaciones |
| M16 | PDF Viewer | `pdf-viewer` | `viewer.*` | planned | Visualización de PDF con resaltado de la cita en la página |

## Convenciones

- Directorio `modules/mNN_<slug_con_guiones_bajos>`, paquete Python `cdip_<nombre>` y servicio Docker `cdip-mNN`.
  El Core es la excepción y usa `cdip-core`.
- Esquema PostgreSQL `cdip_mNN[_*]` y bucket `cdip-mNN[-*]`, siempre exclusivos del módulo.
- Puerto host (si se publica): `127.0.0.1:170NN`.
- Documentación: `docs/modules/MNN_<SLUG>.md`.

## Activar un módulo (fases futuras)

1. Autorización expresa para la fase.
2. Crear el directorio con la estructura obligatoria (ARCH001) y su documentación.
3. Cambiar su estado a `implemented` en el catálogo (cambio revisado).
4. Publicar sus contratos (nueva versión, nunca edición) y actualizar el lock.
5. `scripts/validate.sh` en verde.
