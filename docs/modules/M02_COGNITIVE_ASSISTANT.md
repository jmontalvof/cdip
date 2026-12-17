# M02 — Asistente cognitivo (portal del usuario final)

| Campo | Valor |
|---|---|
| ID / slug | `M02` / `cognitive-assistant` |
| Versión | 0.2.1 (CR-0008) |
| Estado | Implementado (CR-0007, fase G): portal funcional, backend-for-frontend y editor PDF |
| Criticidad | high |
| Paquete backend | `cdip_assistant` (`modules/m02_cognitive_assistant/backend/cdip_assistant`) |
| Frontend | React 19 + TypeScript 6 + Vite 8 + PDF.js 6.5.438 (`modules/m02_cognitive_assistant/frontend`), compilado y probado dentro de Docker |
| Servicio | `cdip-m02` → `127.0.0.1:17002` (solo loopback; acceso remoto por túnel SSH). Red `cdip-net` |
| Idioma | Español de España (es-ES), sin selector de idioma (ADR-018) |
| Datos propios | Ninguno persistente. Los documentos están en M03 y las conversaciones en M07. Las copias de trabajo del editor viven en tmpfs con caducidad |
| Contrato publicado | `assistant.portal-status@1.0.0` |
| Contratos consumidos | `core.*` de M00, `documents.document@^1.1`, `iam.introspection@^1.0`, `rag.conversation`, `rag.message`, `rag.stream-event` y `rag.diff` `@^1.0` |
| Decisiones | DP-014 opción A, ADR-017, ADR-018, CR-0004, CR-0007 (fase G), CR-0008 (adjuntar en el chat, progreso por etapas, Markdown seguro). Bibliotecas PDF: [PDF_EDITOR_EVALUATION.md](../architecture/PDF_EDITOR_EVALUATION.md) |

## Funciones (menú lateral)

| Menú | Qué hace |
|---|---|
| Nueva conversación | Asistente tipo chat con respuesta en streaming. Tareas: preguntar, resumir, extraer datos, comparar e informe. Modo «Preciso» o «Rápido». Ámbito: todos los documentos o los elegidos (el RAG consulta solo los elegidos). «Adjuntar PDF» sube el archivo sin salir de la conversación y lo añade a la selección; el envío espera a que esté listo y la pregunta se conserva. Borrador (pregunta, selección, tarea) por conversación en la pestaña; al reabrir una conversación se recupera la selección de su última pregunta. Respuestas en Markdown seguro (sin HTML). Cada cita `[n]` abre el visor en el documento, la versión y la página citados |
| Historial | Conversaciones del usuario: buscar, abrir, renombrar y eliminar |
| Mis documentos | Lista con versión, páginas, tamaño, fecha y estado de procesamiento en vivo (procesando, indexando, listo). Ver, editar, versiones, preguntar, descargar y eliminar |
| Cargar PDF | Arrastrar y soltar varios PDF a la vez (máximo 2 simultáneas), con progreso real por etapas: subida (bytes), extracción de texto (página x de y) e indexación (fragmento x de y), hasta «Listo» |
| Visor PDF | PDF.js: navegación, zoom, texto seleccionable, elección de versión, descarga y resaltado de la zona citada |
| Editor PDF | Edición real sobre una copia: girar, eliminar, reordenar e insertar páginas; combinar con otro documento; dividir en documentos nuevos; añadir texto e imágenes; resaltar; comentarios y cuadros de texto; sustituir texto cuando es viable; propuesta de la IA con vista previa. Validación de fidelidad, vista previa con el original al lado, confirmación y guardado como nueva versión |
| Versiones | Historial con número, fecha, autor, versión de origen, descripción del cambio, resultado de validación, SHA-256 y tamaño. Ver, descargar, comparar con la anterior, recuperar una versión (se crea una nueva) y subir una versión editada fuera de la plataforma |
| Comparar documentos | Diferencias deterministas por líneas entre dos documentos o versiones, con enlaces a la página de cada lado, y explicación opcional con IA |
| Informes | Informe ejecutivo, resumen o datos clave de los documentos elegidos, con citas; descarga en Markdown |
| Configuración | Cuenta, tema (claro, oscuro, tecnológico), modo de respuesta por defecto y cambio de contraseña |

## Principios

1. **Nada simulado.** Todas las funciones usan los servicios reales. La disponibilidad pública
   (`/api/v1/portal`, contrato `assistant.portal-status@1.0.0`) sigue calculándose con datos de M00: una función solo es
   `AVAILABLE` si sus proveedores (entre ellos M14 en todas) están en ejecución y sanos, y la seguridad lo permite.
2. **Sin detalles internos para el usuario.** El navegador nunca ve IDs de módulo, nombres de servicio, URL internas,
   nombres de modelos ni tokens. Los alias del proxy son neutros (`files`, `content`, `search`, `assistant`). Los
   errores de los módulos se devuelven con su código y su mensaje en español, sin detalles internos.
3. **El usuario es quien actúa.** M02 inicia la sesión en M14 con su identidad de servicio, pero todas las llamadas a
   los módulos llevan el token **del usuario**: cada módulo aplica su propio control de acceso (documentos propios,
   roles). M02 nunca amplía los permisos del usuario.
4. **Desacoplamiento y aislamiento de fallos.** No importa código de otros módulos. Sin `depends_on`. Si M00 cae, el
   portal y las funciones del usuario siguen funcionando (la disponibilidad pública pasa a «Sin comprobar»). Si un módulo
   cae, solo fallan sus funciones, con un mensaje claro.

## Seguridad

- **Sesión:** token opaco de M14 en una cookie `HttpOnly`, `SameSite=Strict` y `Path=/` (con `Secure` si se publica por
  HTTPS: `CDIP_M02_COOKIE_SECURE=true`). El token no es accesible desde JavaScript.
- **CSRF:** toda petición que modifica datos exige la cabecera `X-CDIP-Request: 1` y, si el navegador envía `Origin`,
  que sea el mismo origen. CORS no está habilitado.
- **Proxy con lista blanca** de método y ruta por servicio. Endpoints de servicio, métricas y eventos no son accesibles.
  Cuerpos JSON de hasta 1 MiB; las subidas se transmiten en streaming hasta el repositorio, que aplica su límite.
- **CSP** sin orígenes externos: `script-src 'self' 'wasm-unsafe-eval'` (solo WebAssembly de PDF.js), `worker-src 'self'
  blob:`, `connect-src 'self'`, `form-action 'none'`, `frame-ancestors 'none'`.
- **Editor:** las sesiones de edición son privadas (otro usuario recibe 404), con un máximo de 3 por usuario y 8 en
  total, caducidad de 1 h, tamaño máximo de 50 MiB y 1000 páginas, y 2 trabajos simultáneos. Nunca se eluden firmas ni
  restricciones del autor.
- Contenedor no root, `read_only`, `cap_drop: ALL`, `no-new-privileges`; límites de 1,5 CPU, 1280 MiB (incluye el tmpfs
  de 512 MiB de las copias de trabajo) y 128 PIDs. Anti-SSRF: solo hosts `cdip-*` o loopback.

## API

| Método y ruta | Descripción |
|---|---|
| `GET /health/live`, `GET /health/ready`, `GET /metrics` | Operación (`cdip_m02_*`: peticiones, inicios de sesión, proxy, editor) |
| `GET /api/v1/portal`, `GET /api/v1/config` | Públicas y de solo lectura (cualquier otro método: 405) |
| `POST /api/v2/session/login`, `POST /api/v2/session/logout`, `GET /api/v2/session`, `POST /api/v2/session/password` | Sesión |
| `GET /api/v2/documents/{id}/processing` | Estado agregado: extracción (M04) e índice (M05) de la versión actual |
| `GET|POST|PATCH|DELETE /api/v2/{files,content,search,assistant}/…` | Proxy con lista blanca hacia M03, M04, M05 y M07 |
| `POST /api/v2/editor/sessions` y `GET /api/v2/editor/sessions[/{id}]` | Abrir (análisis incluido) y consultar copias de trabajo |
| `GET /api/v2/editor/sessions/{id}/draft.pdf` y `/original.pdf` | Borrador y original para la vista previa |
| `POST /api/v2/editor/sessions/{id}/operations`, `/undo`, `/validate`, `/commit`, `/split` y `DELETE …/{id}` | Edición, validación, confirmación (`confirm: true`), división y descarte |

## Editor PDF y fidelidad

Ver [PDF_EDITOR_EVALUATION.md](../architecture/PDF_EDITOR_EVALUATION.md). En resumen: análisis previo, operaciones
selectivas sobre una copia con zonas declaradas, validación estructural, de propiedades y visual (render del original
y del borrador con PDFium; cualquier píxel distinto fuera de las zonas hace fallar la validación), vista previa,
confirmación y guardado como nueva versión con descripción e informe de validación. El repositorio reprocesa la versión
y el índice la activa solo cuando termina; hasta entonces búsquedas y asistente usan la versión anterior.

## Registro en M00

Igual que M01, M02 se registra solo con la API pública de M00, sin cambios en M00:

1. registro mínimo;
2. publicación del contrato `assistant.portal-status`;
3. registro completo;
4. paso a `starting`.

M00 sondea `/health/ready` y lo promueve a `running`. El registro solo es posible con M02 en estado `implemented` en el
catálogo (CR-0004). La disponibilidad se refresca en segundo plano cada `CDIP_M02_CORE_POLL_INTERVAL_S` (10 s), así que
la readiness no depende del tráfico del usuario.

## Estabilidad (lecciones de M01 aplicadas)

- El cliente HTTP usa `keepalive_expiry=2 s` y el servidor `timeout_keep_alive=75 s`, para evitar la carrera de keep-alive.
- Los IDs de correlación se generan con `crypto.getRandomValues`, que funciona en contextos HTTP no seguros (túnel SSH).

## Pruebas

- **Backend** (`tests/`, 75): disponibilidad y contrato; configuración fail-closed; sesión y cookie; CSRF; lista blanca
  del proxy; token del usuario (nunca el de servicio); errores sin detalles internos; streaming NDJSON y subidas; motor
  de edición con PDF reales (cada operación supera la validación; los cambios fuera de zona, los de metadatos, las firmas
  y las restricciones se detectan o se respetan); flujo completo del editor y privacidad de sus sesiones.
- **Frontend** (Vitest, 19, dentro de la build Docker): rutas, enlaces de cita, formato, rangos de páginas, geometría de
  selección, menú de 10 entradas, español sin nombres internos.
- **E2E con navegador real** (`scripts/m02_e2e.sh portal`, 12): login y cookie segura, menú, carga múltiple hasta
  «Listo», visor y descarga idéntica byte a byte, chat con cita que abre la página, editor (selección real →
  sustitución, comentario, giro → validación → confirmación → versión 2 → reindexado), comparación y recuperación de
  versión, informe y descarga, división, temas y móvil, aislamiento entre usuarios y limpieza.
- **Aislamiento** (`scripts/m02_isolation_check.sh`): con M00 parado se ejecuta `scripts/m02_e2e.sh outage`.

## Acceso

```bash
ssh -N -L 17002:127.0.0.1:17002 <usuario>@<host-del-VPS>
```

Después, abrir `http://localhost:17002` e iniciar sesión con un usuario de la plataforma (alta por un administrador en
el Dashboard).

## Limitaciones

- Ver las limitaciones del editor en [PDF_EDITOR_EVALUATION.md](../architecture/PDF_EDITOR_EVALUATION.md).
- El modo «Rápido» del asistente responde antes pero cita con menos regularidad que el modo «Preciso» (por defecto).

## CR-0009 — Multiformato y archivos masivos

**0.3.0.** «Adjuntar archivos» (10 formatos) con carga reanudable por bloques a través del BFF (streaming), cancelación y
reanudación; progreso por etapas con cancelar y reintentar; visor de formatos no PDF con las filas citadas
(`docintel.dataset-rows`); citas con localizador; editor solo para PDF.
