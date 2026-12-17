# M07 — Motor RAG

| Campo | Valor |
|---|---|
| ID / slug | `M07` / `cognitive-rag` (absorbe M10 guardrails, M11 acceso a modelos y M13 evaluación como pruebas) |
| Versión | 0.2.0 (proveedor de LLM configurable) |
| Estado | Implementado (CR-0007, fase F) |
| Paquete | `cdip_rag` (`modules/m07_cognitive_rag/backend/cdip_rag`) |
| Servicio | `cdip-m07`, **sin puertos en el host**; redes `cdip-net`, `cdip-data-internal` y `cdip-ai-internal` |
| Datos | Base de datos y esquema `cdip_m07` en `cdip-pg`: conversaciones, mensajes con citas, eventos de guardrails y registro de consultas (sin texto) |
| Modelos | Configurables desde M01 → Motor de IA (ADR-026). Predeterminado: Ollama local (`cdip-ollama`, ADR-023) con `qwen2.5:7b` «Preciso» y `qwen2.5:1.5b` «Rápido». Proveedores externos solo con confirmación explícita |
| Contratos | `rag.conversation`, `rag.message`, `rag.stream-event`, `rag.diff`, `rag.stats`, `rag.llm-config` y `rag.llm-test`, todos `@1.0.0` |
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

## Proveedor del modelo de lenguaje (independiente del proveedor)

- **Adaptadores** (`providers.py`, sin SDK): Ollama (local, predeterminado), OpenAI, Azure OpenAI (despliegues,
  `api-key`, `api-version`), Anthropic (Messages API), AWS Bedrock (Converse API firmada con SigV4 de la biblioteca
  estándar, verificada con el vector oficial de AWS), Google Gemini y cualquier endpoint compatible con OpenAI.
- **Configuración versionada** (`llmconfig.py`, tablas `llm_configs` y `llm_config_events`): proveedor, endpoint, modelo
  rápido y preciso, temperatura, máximo de tokens, tiempo máximo y parámetros (región, versión de API). Una sola versión
  activa; Ollama local es la configuración inicial.
- **Credenciales protegidas:** cifradas en reposo con Fernet; la clave sale del secreto de Docker `cdip_m07_llm_key`
  (fuera de Git y de la base de datos). La API nunca las devuelve: solo indica qué campos están configurados.
- **Probar conexión:** inferencia real con los dos modelos y medición de la latencia total y de la primera respuesta.
  Sin credenciales, el resultado es «pendiente de validación» y no se hace ninguna llamada (nada se simula).
- **Activación dinámica** sin reiniciar: se valida, se prueba de verdad y se sustituye el proveedor en memoria; las
  respuestas en curso terminan con el anterior. Si la prueba falla, **se mantiene la configuración anterior**. «Restaurar»
  reactiva la versión anterior tras volver a probarla. Persistente tras reinicios.
- **Proveedores externos:** HTTPS a hosts con IP pública (anti-SSRF: se bloquean IP literales, redes internas y
  metadatos) y **confirmación explícita** del administrador antes de enviar contenido documental fuera de la plataforma
  (queda registrado quién y cuándo).
- **Auditoría:** cada prueba, activación, fallo y restauración se registra en M07 y en la auditoría de M14, sin
  credenciales ni contenido.
- **Separado de los embeddings:** el modelo de embeddings (bge-m3) pertenece a M05 y no se toca; cambiar el LLM no
  reindexa. Los modelos de embeddings se excluyen de la lista de modelos de chat.
- **API** (solo administradores, desde M01): `GET /api/v1/llm/config`, `GET /api/v1/llm/history`,
  `POST /api/v1/llm/models`, `POST /api/v1/llm/test`, `POST /api/v1/llm/activate`, `POST /api/v1/llm/rollback`.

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

## CR-0009 — Multiformato y archivos masivos

**0.3.0.** Las preguntas de cálculo sobre datos tabulares se planifican con reglas (`tables.py`) y las calcula M04; el
modelo no interviene. Citas con localizador (`rag.message@1.1.0`). Documentos grandes muestreados por bloques.
