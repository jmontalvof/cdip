# M07 — Motor RAG

| Campo | Valor |
|---|---|
| ID / slug | `M07` / `cognitive-rag` (absorbe M10 guardrails, M11 acceso a modelos y M13 evaluación como pruebas) |
| Versión | 0.1.0 |
| Estado | Implementado (CR-0007, fase F) |
| Paquete | `cdip_rag` (`modules/m07_cognitive_rag/backend/cdip_rag`) |
| Servicio | `cdip-m07`, **sin puertos en el host**; redes `cdip-net`, `cdip-data-internal` y `cdip-ai-internal` |
| Datos | Base de datos y esquema `cdip_m07` en `cdip-pg`: conversaciones, mensajes con citas, eventos de guardrails y registro de consultas (sin texto) |
| Modelos | Locales en `cdip-ollama` (ADR-023): `qwen2.5:7b` «Preciso» (por defecto) y `qwen2.5:1.5b` «Rápido». Sin servicios externos |
| Contratos | `rag.conversation`, `rag.message`, `rag.stream-event`, `rag.diff` y `rag.stats`, todos `@1.0.0` |
| Proveedor en M00 | Espacios de seguridad `guardrails` y `llm` (con M14 en `running`, el modo de seguridad pasa a `enforced`) |

## Funciones

- **Tareas:** pregunta-respuesta, resumen, extracción, comparación e informe, sobre uno o varios documentos del usuario.
  Las preguntas recuperan con búsqueda híbrida de M05; resumen, informe y comparación (y la extracción cuando se eligen
  documentos concretos, desde la fase G) usan los fragmentos de la versión activa de cada documento, repartidos por todo
  el documento dentro de un presupuesto (y lo indican si el documento es extenso).
- **Citas verificables:** cada fuente se numera con documento, título, versión, página y caja. Solo se conservan las
  citas `[n]` que corresponden a fuentes realmente entregadas al modelo; las demás se eliminan. Cada cita incluye el
  enlace `/documentos/{id}?version=v&pagina=p` que abre la página en el visor del portal.
- **Sin invenciones:** si la recuperación no aporta evidencia (puntuación semántica baja y sin coincidencia textual), no se
  llama al modelo y se responde explícitamente que no hay información suficiente. El modelo está instruido para responder
  `SIN_EVIDENCIA` en ese caso, que se traduce al mismo mensaje. Una respuesta sin citas se marca con un aviso.
- **Streaming NDJSON:** `accepted → status → sources → token* → done`. El evento `done` lleva el mensaje definitivo ya
  filtrado. Se retiene el inicio de la respuesta para no emitir el marcador de «sin evidencia» y se corta la emisión
  si aparece el canario del prompt.
- **Guardrails deterministas:**
  - entrada: se rechazan las peticiones de revelar el prompt, de credenciales o de datos de otros usuarios y los intentos
    de anular instrucciones;
  - contexto: los documentos son datos; se neutralizan los marcadores de plantilla y rol y se señalan los pasajes con
    apariencia de instrucciones;
  - salida: se bloquea la fuga del canario del prompt y se retiran enlaces externos, imágenes markdown, tokens y
    contraseñas. Todos los eventos quedan registrados (sin texto).
- **Alcance del usuario de extremo a extremo:** M07 reenvía el token del usuario a M05, M04 y M03, que aplican su
  propio control de acceso. Las identidades de servicio no pueden conversar. Las conversaciones son privadas.
- **Comparación determinista** de dos versiones o documentos (`/compare/diff`) por líneas, con número de página en
  ambos lados, independiente del modelo.
- **Edición asistida** (`/assist/rewrite`): propuesta de reescritura que siempre requiere confirmación del usuario. No
  modifica ningún documento.
- **Recursos:** máximo de generaciones simultáneas (2 por defecto), hilos y contexto limitados, tiempo máximo por
  generación.

## Rendimiento medido (CPU de 8 hilos, sin GPU)

| Modelo | Prompt | Generación | Respuesta típica (contexto ~1 400 tokens) |
|---|---|---|---|
| qwen2.5:7b | ~22 tokens/s | ~4,5 tokens/s | 20–85 s |
| qwen2.5:1.5b | ~86 tokens/s | ~10 tokens/s | ~10–25 s |

## API v1 (identidad M14 obligatoria; fail-closed)

| Método y ruta | Acceso |
|---|---|
| `GET /api/v1/models` | Usuarios y servicios |
| `POST/GET /api/v1/conversations`, `GET/PATCH/DELETE /api/v1/conversations/{id}` | Usuario propietario |
| `POST /api/v1/conversations/{id}/messages` | Usuario propietario (streaming o `stream: false`) |
| `POST /api/v1/compare/diff` | Usuario (sobre sus documentos) |
| `POST /api/v1/assist/rewrite` | Usuario |
| `GET /api/v1/stats` | Servicios y administradores |

## Pruebas

- Unitarias (`tests`): 30. Configuración, API, guardrails (casos bloqueados y legítimos), prompts, clientes y contratos.
- Integración (`scripts/cdip_db_integration.sh m07_cognitive_rag /module/tests`): PostgreSQL real; flujo determinista
  con un transporte Ollama guionizado, y cuatro pruebas con el **modelo local real**:
  - respuesta con cita correcta;
  - resistencia a instrucciones inyectadas en un documento;
  - declaración de falta de evidencia;
  - reescritura.
- E2E operativa (`scripts/m07_e2e.sh`): cadena real M14 → M03 → M04 → M05 → M07 con el modelo local.
