# Catálogo de módulos CDIP

Fuente de verdad: [`modules/m00_core/config/module_catalog.yaml`](modules/m00_core/config/module_catalog.yaml).
El Core rechaza el registro de cualquier módulo cuyo estado en el catálogo no sea `implemented`.

Los nombres del catálogo son identificadores técnicos y no se traducen. Cada frontend muestra un nombre visible en
español (es-ES, ADR-018) resuelto por ID; por ejemplo, M00 «Núcleo» o M07 «Motor RAG».

**CR-0007 (2026-12-04): arquitectura definitiva de ocho módulos.** Se conservan los ID originales por trazabilidad.

| ID | Módulo (catálogo) | Nombre visible | Slug | Namespace | Estado | Responsabilidad |
|---|---|---|---|---|---|---|
| M00 | Core | Núcleo | `core` | `core.*` | **implemented** | Registro, descubrimiento, ciclo de vida, contratos, salud, correlación y validación de arquitectura |
| M01 | Dashboard | Panel administrativo | `dashboard` | `dashboard.*` | **implemented** | Portal administrativo, métricas reales, monitorización, logs y auditoría (absorbe M12) |
| M02 | Cognitive Assistant | Asistente cognitivo | `cognitive-assistant` | `assistant.*` | **implemented** | Portal del usuario: chat, documentos, visor y editor PDF, versiones, comparación e informes (absorbe M15 y M16) |
| M03 | Document Repository | Repositorio documental | `document-repository` | `documents.*` | **implemented** | Originales inmutables, versionado, integridad SHA-256 y ciclo de vida |
| M04 | Document Intelligence | Inteligencia documental | `document-intelligence` | `docintel.*` | implemented | Extracción por página, OCR, tablas, imágenes, estructura y fragmentación |
| M05 | Vector Engine | Motor vectorial | `vector-engine` | `vectors.*` | implemented | Embeddings locales (bge-m3), pgvector y búsqueda semántica, textual e híbrida (absorbe M06) |
| M07 | Cognitive RAG | Motor RAG | `cognitive-rag` | `rag.*` | implemented | RAG con Ollama local, citas verificables, salvaguardas y acceso a modelos (absorbe M10, M11 y M13) |
| M14 | Security & IAM | Seguridad e identidad | `security-iam` | `iam.*` | **implemented** (CR-0007) | Autenticación, roles ADMINISTRADOR y USUARIO, sesiones, autorización y auditoría |

**Retirados:**
- M06 → M05;
- M08 (grafo de conocimiento) y M09 (entorno agéntico) se eliminan;
- M10 → M07 (salvaguardas) y M14 (controles de acceso);
- M11 → M07;
- M12 → M01;
- M13 → pruebas de M07;
- M15 y M16 → M02.

Los contratos `harness.*` y `guardrails.*` publicados por M00 se conservan como historia inmutable, sin proveedor.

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
