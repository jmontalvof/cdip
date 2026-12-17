# Arquitectura de CDIP

## 1. Principios

1. **Modularidad estricta.** Cada módulo (M00–M16) es una unidad desplegable independiente con su propio
   backend, API, contratos, datos, frontend, configuración, pruebas, documentación, healthchecks y métricas.
2. **Sin acoplamiento de código.** No existen imports entre módulos ni acceso a tablas o buckets ajenos.
   Esto se verifica de forma automática (`cdip_core.archcheck`, reglas ARCH001–ARCH006).
3. **Comunicación solo por contratos.** Se usan APIs HTTP y eventos autorizados cuyo payload se valida
   contra contratos JSON Schema versionados e inmutables.
4. **Aislamiento de fallos.** La caída de un módulo no tumba a los demás ni al Core. Todas las sondas
   tienen timeout, circuit breaker y contención de excepciones.
5. **Core mínimo.** M00 no contiene lógica funcional de M01–M16 y tiene prohibidas sus dependencias (ARCH005).
6. **Seguridad determinista y fail-closed.** Los controles críticos no dependen de un LLM. Sin proveedor de
   guardrails operativo, la ejecución de agentes queda denegada.
7. **Honestidad operativa.** Un módulo planificado nunca aparece como operativo: solo puede registrarse
   si el catálogo lo marca como `implemented`.

## 2. Vista de componentes (fase 2)

```
                    ┌────────────────────────────── cdip-net (bridge) ─────────────────────────────┐
 127.0.0.1:17000 ──▶│  cdip-core (M00)                                                              │
                    │   ├─ Module Registry      (admisión determinista, catálogo, namespaces)       │
                    │   ├─ Module Discovery     (modules/m??_*/module.yaml, cuarentena aislada)     │
                    │   ├─ Module Lifecycle     (máquina de estados explícita)                      │
                    │   ├─ Contract Registry    (JSON Schema 2020-12, semver, inmutable, $ref)      │
                    │   ├─ Health Aggregation   (concurrente, timeout, circuit breaker, anti-SSRF) │
                    │   ├─ Execution Correlation(UUIDv7, X-Correlation-ID, traceparent)            │
                    │   ├─ Integration Safety   (Harness/Guardrails: modo fail_closed)             │
                    │   └─ Architecture Check   (AST/estático, CLI y pruebas)                      │
                    │                                                                               │
                    │  cdip-m01 (M01 Dashboard) 127.0.0.1:17001                                     │
                    │   ├─ Backend FastAPI (solo GET) ──HTTP v1 + contratos──▶ cdip-core            │
                    │   ├─ Frontend React/TS (mismo origen, CSP estricta)                           │
                    │   └─ Auto-registro en M00 (secreto Docker) · sondeado por M00                 │
                    │                                                                               │
                    │  cdip-m02 (M02 Asistente cognitivo · portal del usuario) 127.0.0.1:17002      │
                    │   ├─ Backend FastAPI (solo GET) ──HTTP v1 + contratos──▶ cdip-core            │
                    │   ├─ Frontend React/TS es-ES (sin catálogo ni componentes internos)           │
                    │   └─ Disponibilidad real de 13 funciones (assistant.portal-status@1.0.0)      │
                    │  cdip-m03 (M03 Repositorio documental) · sin puertos en el host · cdip-net    │
                    │   ├─ API FastAPI (lecturas; escrituras 403 hasta M14) ──HTTP v1──▶ cdip-core   │
                    │   ├─ Validación PDF en subproceso limitado · SHA-256 al escribir/leer/periódico│
                    │   └─ cdip-m03-db (PostgreSQL 16, red interna cdip-m03-internal) + cdip-m03-blobs│
                    │  (M04–M16: no desplegados; «No implementado»)                                  │
                    └───────────────────────────────────────────────────────────────────────────────┘
```

### Flujo de registro de un módulo (futuro)

1. El módulo `cdip-mNN` arranca y llama a `POST /api/v1/modules/register` con su manifiesto y un bearer token,
   o bien el Core lo descubre en `modules/` montado en solo lectura.
2. El Core valida el manifiesto contra `core.module-manifest@1.0.0` y aplica las reglas de admisión:
   catálogo `implemented`, slug, nombre de servicio `cdip-*`, capacidades dentro del namespace reservado,
   esquemas y buckets con prefijo propio sin solapamiento, y contratos provistos registrados con owner correcto.
3. Las dependencias de contrato sin resolver quedan como *issues* y bloquean el estado `running`.
4. El Core sondea `readiness_path`. La respuesta debe cumplir `core.health-report@1.0.0` y la URL solo puede
   apuntar al propio servicio `cdip-*` del módulo.

## 3. Estructura de un módulo

```
modules/mNN_<slug>/
  module.yaml          manifiesto (contrato core.module-manifest@1.0.0)
  backend/cdip_<pkg>/  código; paquete único con prefijo cdip_
  contracts/           JSON Schema que el módulo publica (+ examples/ + contracts.lock.json)
  config/              configuración propia
  frontend/            componentes UI propios (sin imports cruzados)
  tests/               pruebas propias
  Dockerfile           imagen propia
docs/modules/MNN_<SLUG>.md
```

## 4. Decisiones arquitectónicas (ADR)

| ID | Decisión | Motivo | Alternativas descartadas |
|---|---|---|---|
| ADR-001 | Monorepo con módulos aislados por directorio y validación estática | Facilita gobernanza y CI única sin acoplar código | Multi-repo: más coste de coordinación en fase inicial |
| ADR-002 | Contratos en **JSON Schema 2020-12**, no en código Python | Si los módulos no pueden importarse entre sí, el contrato debe ser neutral al lenguaje (Python y TS) | Modelos Pydantic compartidos: violaría la prohibición de imports |
| ADR-003 | Versiones de contrato **inmutables** (sha256 canónico + `contracts.lock.json`) | Evita roturas silenciosas entre módulos | Edición in-place con changelog |
| ADR-004 | Resolución semver `exact`, `^` y `~` | Los consumidores fijan la compatibilidad mayor | Rangos arbitrarios: más difíciles de auditar |
| ADR-005 | Registro del Core **en memoria**, reconstruido por discovery y auto-registro | Core mínimo y sin base de datos en fase 0 | PostgreSQL en el Core: dependencia prematura |
| ADR-006 | Namespaces de capacidad reservados por módulo en el catálogo | Impide que un módulo se declare proveedor de `guardrails.*` o `harness.*` | Confianza en el manifiesto |
| ADR-007 | Contratos de Harness/Guardrails definidos y custodiados por M00 (`intended_provider` M09/M10/M11/M12/M13) | Fijar la interfaz de seguridad antes que la implementación | Definirlos al implementar M09/M10 |
| ADR-008 | Modo `fail_closed` cuando M09, M10 o M14 no están `running` | Seguridad por defecto | Modo permisivo en desarrollo |
| ADR-009 | Sondas con timeout, ejecución concurrente, circuit breaker y allowlist de host | Aislamiento de fallos y prevención de SSRF | Sondas secuenciales |
| ADR-010 | Escrituras en la API del Core protegidas por bearer token desde fichero secreto; sin token, deshabilitadas | Fail-closed hasta que exista M14 (IAM) | Abrir escrituras en red interna |
| ADR-011 | UUIDv7 para `execution_id` y propagación de `X-Correlation-ID` y `traceparent` (W3C) | Orden temporal y compatibilidad con OpenTelemetry | UUIDv4 |
| ADR-012 | Métricas Prometheus en texto, sin dependencia | Core mínimo | prometheus_client |
| ADR-014 | M01 como BFF: el navegador solo habla con M01; M01 consume M00 por HTTP v1 | Sin CORS en M00, sin acoplamiento del frontend a M00, aislamiento de fallos | Navegador → M00 directo |
| ADR-015 | Grafo SVG propio en lugar de una librería de grafos | 17 nodos fijos; menos dependencias y superficie | Cytoscape.js, D3 |
| ADR-016 | Compose por módulo incluido desde el raíz (`include:`) | Despliegue independiente con un único proyecto `cdip` | Un fichero monolítico |
| ADR-017 | Separar el Dashboard administrativo (M01) del futuro portal del usuario final ([USER_PORTAL_SEPARATION.md](docs/architecture/USER_PORTAL_SEPARATION.md)) | Audiencias, datos y roles IAM distintos; el Dashboard nunca recibe contenido documental | Un único frontend para administradores y usuarios |
| ADR-018 | Idioma oficial de la interfaz: **español de España (es-ES)**, sin selector de idioma. i18n centralizada dentro de cada frontend (sin dependencias entre módulos). Se conservan en su forma original los identificadores, contenedores, rutas API, contratos, ficheros, estados técnicos y estructuras de datos. Nombre oficial: Cognitive Document Intelligence Platform (CDIP) | Decisión del responsable del proyecto (2026-12-03) | Interfaz multilingüe o en inglés |
| ADR-019 | M03 con **PostgreSQL propio** (`cdip-m03-db`, red interna) y **almacén por contenido en volumen propio** (`cdip-m03-blobs`); duplicados detectados solo por propietario; escrituras bloqueadas en código hasta M14 | D1–D5 aprobadas (2026-12-04): aislamiento de fallos, propiedad inequívoca de los datos, sin servicios adicionales | `cdip-postgres` compartido; SeaweedFS en la primera iteración; deduplicación global |
| ADR-020 | **Consolidación en ocho módulos** (M00, M01, M02, M03, M04, M05, M07 y M14), con los ID originales. Se retiran M06, M08, M09, M10, M11, M12, M13, M15 y M16, cuyas funciones absorben otros módulos (CR-0007) | Directiva final: aplicación documental sencilla y funcional, sin sobreingeniería agéntica | 17 módulos independientes |
| ADR-021 | **Instancia PostgreSQL compartida `cdip-pg`** (pgvector 0.8, PG16) para M04, M05, M07 y M14: una base de datos, un esquema y un rol sin privilegios por módulo, sin `CONNECT` cruzado, en la red interna `cdip-data-internal`. M03 conserva su instancia propia (ADR-019) | Simplicidad operativa y de recursos con aislamiento de datos por rol; un único servicio de base de datos que vigilar | Una instancia por módulo (más contenedores y memoria) |
| ADR-022 | **Identidad centralizada en M14 con introspección**: tokens opacos de sesión (solo su hash en la base de datos), scrypt para contraseñas, identidades de servicio por módulo (secretos de Docker) y caché de 15 s en los consumidores; fail-closed si M14 no responde | Revocación inmediata y sencilla, sin claves compartidas entre módulos ni dependencias criptográficas | JWT firmados (revocación compleja) o sesiones replicadas en cada módulo |
| ADR-023 | **Runtime de inferencia local compartido `cdip-ollama`** (infraestructura, no módulo, como `cdip-pg`): Ollama 0.9.6 fijado por digest, en la red interna `cdip-ai-internal` sin salida a Internet ni puertos en el host; modelos `bge-m3`, `qwen2.5:1.5b` y `qwen2.5:7b` precargados en un volumen montado en solo lectura. M05 lo usa para embeddings y M07 para generación | Evita el ciclo M05↔M07 (M07 depende de M05 para recuperar); un único proceso de modelos con límites de CPU y memoria; ningún servicio externo de pago | Ollama propiedad de M07 y embeddings vía su API (dependencia circular); un runtime por módulo (memoria duplicada) |
| ADR-024 | **M02 como backend-for-frontend del portal**: el navegador solo habla con M02; la sesión de M14 vive en una cookie `HttpOnly`/`SameSite=Strict` y M02 llama a M03/M04/M05/M07 con el token **del usuario** a través de una lista blanca de rutas. Editor PDF con **pikepdf/QPDF + pypdfium2** sobre una copia, con validación de fidelidad (estructura, propiedades y render fuera de zonas) antes de guardar como nueva versión | Cada módulo aplica su propia autorización; no se reconstruye el PDF; licencias compatibles | Navegador → módulos con CORS; PyMuPDF (AGPL-3.0) |
| ADR-025 | **M01 con métricas reales**: contratos `*.stats` de cada módulo leídos con la identidad de servicio de M01, `/metrics` de cada módulo vía el registro de M00 y datos del servidor desde `/proc` y `statvfs` (solo lectura); acceso al panel solo con rol `ADMINISTRADOR` | Sin estimaciones; cada fuente falla de forma aislada; sin acceso al socket de Docker | Agente de métricas externo (Prometheus/cAdvisor): más servicios y superficie |
| ADR-026 | **Generación independiente del proveedor**: adaptadores de LLM dentro de M07 (Ollama local predeterminado, OpenAI, Azure OpenAI, Anthropic, AWS Bedrock, Gemini y compatibles con OpenAI) con configuración versionada en `cdip_m07`, credenciales cifradas con una clave en secreto de Docker, prueba real antes de activar, cambio en caliente con vuelta atrás y confirmación obligatoria para proveedores externos; la interfaz administrativa está en M01. Los embeddings siguen en M05 | Cambiar de modelo o proveedor sin reiniciar ni reindexar, manteniendo la privacidad por defecto y sin nuevos módulos | Un módulo «gateway» de LLM (añade un noveno módulo); SDKs de cada proveedor (más dependencias) |
| ADR-027 | **Datos tabulares separados de la información semántica** (CR-0009): M04 convierte hojas XLSX/XLS, CSV y arrays JSON de registros en **Parquet** (DuckDB) con la fila de origen; solo se vectoriza un perfil por hoja (esquema, tipos, recuentos, rangos y una muestra), nunca todas las celdas. Los cálculos (suma, media, mínimo, máximo, recuento, distintos, filtros y agrupación) los ejecuta M04 con DuckDB sobre una especificación validada, y M07 cita hoja, rango, filas y celdas exactos. Lectura XLSX: calamine si cabe en memoria, openpyxl en streaming si no ([evaluación](docs/architecture/TABULAR_ENGINE_EVALUATION.md)) | Resultados exactos y reproducibles; millones de celdas sin saturar el índice vectorial ni la memoria | Vectorizar cada celda (inútil para cálculos y costoso); que el LLM calcule (no determinista); Polars/pyarrow (duplican DuckDB) |
| ADR-028 | **Archivos multiformato sin límite fijo de tamaño** (CR-0009): M03 acepta PDF, XLSX, XLS, DOCX, PPTX, CSV, TXT, MD, JSON y XML validados por contenido en un subproceso aislado (ZIP con ratio, entradas y cifrado controlados; XML sin DTD; macros y objetos detectados y nunca ejecutados). El tamaño solo lo limitan cuotas (global y por usuario), espacio libre mínimo y un máximo opcional, guardados en la base de datos de M03 y editables por ADMINISTRADOR desde M01. Cargas **reanudables por bloques** (sesiones con `Upload-Offset`) en streaming de extremo a extremo; M04 procesa en un subproceso con límites de memoria y CPU, salida por bloques, progreso real, cancelación y reintentos | Archivos de cientos de MB sin reintentar desde cero ni cargar el archivo en memoria | Límite fijo por archivo; tus/protocolo externo con dependencia; subir a otro almacén |
| ADR-013 | Puertos `127.0.0.1:17000-17099` y recursos `cdip-*` | Coexistencia segura con ARIS (19xxx), CDR (18xxx) y demás | Puertos públicos |

## 5. Dependencias

### 5.1 Instaladas en esta fase (solo M00)

| Paquete | Versión | Licencia | Uso |
|---|---|---|---|
| fastapi / starlette | 0.165.0 / 1.10.0 | MIT / BSD-3 | API HTTP |
| uvicorn | 0.55.0 | BSD-3 | Servidor ASGI |
| pydantic | 2.14.4 | MIT | Modelos y configuración |
| jsonschema (+referencing) | 4.26.0 | MIT | Contract Registry |
| httpx | 0.29.0 | BSD-3 | Sondas de salud |
| PyYAML | 6.0.4 | MIT | Manifiestos y catálogo |
| pytest (dev) | 8.4.2 | MIT | Pruebas |

Se instalaron en un venv local (`.venv`, ~62 MB) y en la imagen `cdip-core`. No se instaló nada en el sistema.

### 5.2 Stack propuesto para fases futuras: evaluación previa (NO instalado)

Evaluación detallada de alternativas permisivas, con licencias verificadas en fuentes primarias:
[docs/architecture/TECHNOLOGY_EVALUATION.md](docs/architecture/TECHNOLOGY_EVALUATION.md).

| Componente propuesto | Licencia | Alternativa recomendada | Licencia alternativa | Motivo |
|---|---|---|---|---|
| PostgreSQL 16 + pgvector | PostgreSQL License | — (se mantiene) | — | Permisivo. Instancia propia `cdip-postgres` |
| PyMuPDF | AGPL-3.0 / comercial | **pypdf + pdfplumber** | BSD-3-Clause / MIT | Evitar la AGPL en un producto comercial o SaaS |
| MinIO | AGPL-3.0, **repositorio archivado** | **SeaweedFS** | Apache-2.0 | Licencia y ausencia de mantenimiento comunitario |
| Redis ≥8 | RSALv2 / SSPLv1 / AGPL-3.0 | **Valkey** | BSD-3-Clause | Licencia permisiva, compatible con el protocolo |
| Neo4j Community | GPL-3.0 (Enterprise comercial) | **PostgreSQL + Apache AGE** | Apache-2.0 | Licencia y un servicio menos |
| Docling | MIT | — | — | Pesado: worker propio con límites |
| Tesseract | Apache-2.0 | — | — | OCR |
| Ollama | MIT (los modelos tienen licencia propia) | — | — | No reutilizar `cdr-inference` |
| BGE-M3 | MIT | — | — | Embeddings |
| LangGraph / LlamaIndex | MIT / MIT | — | — | Evaluar solapamiento (DP-007) |
| OpenTelemetry | Apache-2.0 | — | — | — |
| Langfuse | MIT (salvo `ee/`) | — | — | No usar la instancia `langfuse-*` ajena (DP-006) |
| Ragas / DeepEval | Apache-2.0 | — | — | Desactivar la telemetría de DeepEval |
| React / TypeScript | MIT / Apache-2.0 | — | — | Build multi-stage (no hay Node.js en el host) |

Estimación con todo el stack desplegado (alternativas permisivas): 8–25 GB de RAM y 15–40 GB de disco, dominados por los modelos.
El host tiene 62 GiB de RAM (~52 GiB disponibles) y 387 GB libres, pero también una carga media alta (load 8–13 sobre 16 CPU)
por las plataformas existentes. **Desplegar de forma incremental, con límites explícitos de CPU y memoria por contenedor.**

## 6. Decisiones

Estado por decisión. Ninguna tecnología se instala hasta que la necesite el módulo autorizado.

**DP-001 a DP-004: APROBADAS (2026-12-03) como decisiones arquitectónicas**, condicionadas a validar la compatibilidad
y la licencia exacta de la versión concreta al implementar el módulo que las use (M03, M04, M08). Licencias verificadas
en `docs/architecture/TECHNOLOGY_EVALUATION.md`. No se instaló ninguna en la fase M01 (no las necesita).

| ID | Decisión | Recomendación | Bloquea |
|---|---|---|---|
| DP-001 | Librerías PDF | **Aprobada (condicionada)**: pypdf + pdfplumber + Tesseract (Docling opcional) | M03, M04, M16 |
| DP-002 | Almacenamiento de objetos | **Aprobada (condicionada)**: SeaweedFS o almacenamiento por contenido en volumen propio en la primera iteración | M03 |
| DP-003 | Caché y colas | **Aprobada (condicionada)**: Valkey | M04 (ingesta asíncrona) |
| DP-004 | Grafo | **Aprobada (condicionada)**: PostgreSQL + Apache AGE (sujeto a benchmark) | M08 |
| DP-005 | Imagen PostgreSQL | Imagen propia `cdip-postgres` (PG16 + pgvector + AGE 1.6.0) con versiones fijadas | M03–M08 |
| DP-006 | Observabilidad LLM | Langfuse propio (~3–4 GB) o solo OpenTelemetry con backend ligero; no reutilizar la instancia ajena | M12 |
| DP-007 | Orquestación | LangGraph en M09; LlamaIndex solo donde aporte (ingesta y recuperación), evitando solapamiento | M07, M09 |
| DP-008 | IAM | Proveedor de identidad propio de CDIP (no reutilizar el Keycloak de k3s sin autorización) | M14, exposición fuera de loopback |
| DP-009 | TLS interno | mTLS entre módulos o red aislada + proxy | Exposición en producción |
| DP-010 | Modelos LLM y licencias de pesos | Lista aprobada de modelos con licencia compatible con uso comercial | M11 |
| DP-012 | Métricas de recursos de la plataforma | Fuente autorizada vía M12 (OTel/cAdvisor propio); M01 no accede a `docker.sock` | M01 (indicador de recursos de la plataforma), M12 |
| DP-013 | Herramienta de baseline con varias CR por re-firma | Permitir firmar varias CR interdependientes en un solo paso (requiere CR sobre M00) | Gobierno del cambio |
| DP-014 | Ubicación del portal del usuario final | **Aprobada (2026-12-03): opción A**, el portal es el frontend de M02 (BFF del usuario final) | M02 |
| DP-011 | Protección de rama en GitHub | Activar branch protection en `main` y `develop` (requiere permisos de administrador) | Gobierno del cambio |
