# CDIP — Informe técnico final

Cognitive Document Intelligence Platform. Aplicación documental para cargar, leer, consultar, editar, comparar,
versionar y descargar PDF con inteligencia artificial local. Directiva final de implementación (fases A–J) bajo
CR-0007.

## 1. Resumen

- **Ocho módulos independientes** (ADR-020): M00 Núcleo, M01 Panel administrativo, M02 Asistente cognitivo (portal y
  editor PDF), M03 Repositorio documental, M04 Inteligencia documental, M05 Motor vectorial, M07 Motor RAG y M14
  Seguridad e identidad. Cada uno con su contenedor, su paquete, sus contratos y sus datos.
- **IA íntegramente local:** `cdip-ollama` (Ollama 0.9.6) con `bge-m3` (embeddings, 1024 dimensiones),
  `qwen2.5:7b` («Preciso») y `qwen2.5:1.5b` («Rápido»), en una red interna sin salida a Internet. Ningún servicio externo
  de pago.
- **Seguridad:** identidad centralizada en M14 (sesiones opacas, scrypt, roles, identidades de servicio, auditoría
  inalterable), autorización fail-closed en cada módulo, cookies `HttpOnly`/`SameSite=Strict`, CSRF, CSP estricta,
  contenedores no root, solo lectura, sin capacidades y con límites de recursos; solo tres puertos y solo en loopback.
- **Edición PDF fiel:** cambios selectivos sobre una copia (pikepdf/QPDF), validación estructural, de propiedades y
  visual (pdfium) antes de guardar, confirmación explícita y nueva versión con informe de validación.
- **Versionado:** cada versión con SHA-256, fecha, autor, origen, descripción y validación; reprocesado e indexado
  automáticos; la versión nueva solo se sirve cuando su índice está completo y los índices antiguos se retiran.

## 2. Arquitectura

Ver el diagrama `CDIP_Arquitectura.png`. Reglas que la hacen cumplir (`scripts/validate.sh`, `cdip_core.archcheck`):

- ningún módulo importa código de otro (ARCH002/ARCH003) ni accede a sus esquemas o URL fuera de su configuración
  (ARCH004); comunicación solo por HTTP y contratos JSON Schema 2020-12 versionados e inmutables (`contracts.lock.json`);
- cada módulo se registra solo en M00, que comprueba los contratos que consume: con contratos sin resolver no puede pasar a
  `running`;
- sin `depends_on`: cualquier módulo arranca y sirve aunque los demás estén caídos (aislamiento de fallos probado);
- histéresis CR-0005: el núcleo se declara no accesible solo tras 2 fallos seguidos.

### 2.1 Flujo de un documento

1. El usuario sube el PDF en el portal (M02). M02 lo transmite en streaming a M03 con el token del usuario.
2. M03 valida el PDF (estructura, cifrado, tamaño, cuota), calcula el SHA-256, lo guarda por contenido y publica el
   evento de nueva versión.
3. M04 consume el evento, extrae texto por página con cajas de líneas, aplica OCR a las páginas escaneadas, detecta
   tablas e imágenes y genera fragmentos con página y caja.
4. M05 consume los eventos de M04, calcula embeddings con `bge-m3` (con caché por contenido), indexa en pgvector (HNSW)
   y en texto completo (español), y activa la versión cuando está completa, retirando los índices de las anteriores.
5. M07 responde con recuperación híbrida (RRF) sobre la versión activa, cita cada afirmación con documento, versión,
   página y caja, y abre la página citada en el visor del portal.

### 2.2 Decisiones (ADR)

| ADR | Decisión |
|---|---|
| ADR-019 | M03 con PostgreSQL propio y almacén por contenido |
| ADR-020 | Consolidación en 8 módulos con los ID originales |
| ADR-021 | `cdip-pg` compartido: una base, un esquema y un rol sin privilegios por módulo |
| ADR-022 | Identidad centralizada en M14 con introspección y caché de 15 s |
| ADR-023 | Runtime de inferencia local compartido `cdip-ollama` sin salida a Internet |
| ADR-024 | M02 como backend-for-frontend: el navegador solo habla con M02; llamadas a los módulos con el token del usuario; editor con pikepdf/QPDF + pypdfium2 (PyMuPDF descartado por AGPL) |
| ADR-025 | M01 obtiene métricas reales de los contratos `*.stats` de cada módulo con su identidad de servicio, del `/metrics` de cada módulo y del servidor (`/proc`, `statvfs`), nunca estimadas |

## 3. Módulos

| Módulo | Versión | Tecnología | Datos | Pruebas |
|---|---|---|---|---|
| M00 Núcleo | 0.1.0 (congelado, línea base CR-0007) | FastAPI | Registro en memoria | Unitarias, plataforma, línea base firmada |
| M01 Panel | 0.2.0 | FastAPI + React/Vite | — (eventos en memoria) | Backend 70, Vitest 36, E2E navegador 20 |
| M02 Asistente/portal | 0.2.0 | FastAPI + React/Vite + PDF.js 6.5 + pikepdf/pypdfium2 | Copias de trabajo en tmpfs | Backend 80, Vitest 19, E2E navegador 12 |
| M03 Repositorio | 0.1.0 | FastAPI + PostgreSQL 16 | `cdip-m03-db` + volumen de blobs | Unitarias, integración aislada, E2E |
| M04 Inteligencia | 0.1.0 | FastAPI + pdfplumber/pypdfium2 + Tesseract | `cdip_m04` en `cdip-pg` | Unitarias 34 (en imagen), integración real 9, E2E 8 |
| M05 Vectorial | 0.1.0 | FastAPI + pgvector 0.8 + bge-m3 | `cdip_m05` | Unitarias 17, integración 7 (modelo real), E2E 4 |
| M07 RAG | 0.1.0 | FastAPI + qwen2.5 | `cdip_m07` | Unitarias 31, integración 15 (4 con modelo real), E2E 9 |
| M14 Identidad | 0.1.0 | FastAPI + scrypt | `cdip_m14` | Unitarias 16, integración 7 |

## 4. Portal de usuario (M02)

Diez entradas de menú (Nueva conversación, Historial, Mis documentos, Cargar PDF, Visor PDF, Editor PDF, Versiones,
Comparar documentos, Informes, Configuración), temas claro/oscuro/tecnológico, diseño adaptable a móvil, todo en
español y sin nombres técnicos de módulos. El navegador nunca recibe tokens, URL internas ni nombres de modelos.

## 5. Editor PDF y fidelidad (§11)

| Paso | Implementación |
|---|---|
| 1. Analizar | Firma, XFA, cifrado y permisos, formularios, fuentes, PDF/A, etiquetado, capas, adjuntos |
| 2. Identificar zonas | Cada operación declara rectángulos en espacio PDF o el giro aplicado; páginas nuevas marcadas |
| 3. Aplicar | Sobre una copia: árbol de páginas, anotaciones con apariencia propia, flujos añadidos en `q…Q`, sustitución del operador de texto afectado solo si es viable |
| 4. Validar estructura | QPDF `check_pdf_syntax` |
| 5. Comparar metadatos | Info, XMP, versión, cifrado, marcadores, enlaces, anotaciones, campos, capas, OutputIntents, adjuntos, fuentes y cajas |
| 6–8. Render y diferencias | pdfium renderiza original y borrador; cualquier píxel con diferencia > 16 fuera de las zonas hace fallar la validación |
| 9. Vista previa | Borrador y página original lado a lado en el navegador (PDF.js) |
| 10. Confirmar | Casilla de confirmación obligatoria; sin validación superada no se puede guardar |
| 11. Guardar | Nueva versión en M03 con descripción e informe (≤ 16 KB); reproceso, reindexado y activación |

Avisos: firmas (edición bloqueada), formularios, fuentes no incrustadas, PDF/A, etiquetado; las restricciones del autor
se respetan y solo se ofrecen las operaciones compatibles. Licencias evaluadas: PDF.js (Apache-2.0), pikepdf (MPL-2.0),
QPDF (Apache-2.0), pypdfium2/PDFium (Apache-2.0/BSD-3), Pillow (MIT-CMU); PyMuPDF (AGPL-3.0) descartado.

## 6. Panel administrativo (M01)

Nueve entradas (Panel principal, Estado de servicios, Almacenamiento, Procesamiento PDF, Motor de IA, Usuarios y
permisos, Monitorización, Logs y auditoría, Configuración), solo para administradores, con 18 indicadores reales y
autorrefresco de 1 a 10 s.

## 7. Seguridad

- Autenticación y autorización en todas las escrituras; los servicios no pueden escribir documentos.
- Aislamiento entre usuarios en documentos, conversaciones, índices y sesiones de edición.
- Salvaguardas deterministas del asistente: rechazo de peticiones del prompt, de credenciales o de datos de otros
  usuarios; el contenido documental se trata como dato y se neutralizan marcadores; filtrado de salida (canario,
  enlaces, imágenes, secretos).
- Secretos en ficheros de Docker (`secrets/`, fuera de Git); ninguna variable de entorno contiene secretos.
- Puertos: solo `127.0.0.1:17000`, `17001` y `17002`. Acceso remoto por túnel SSH.

## 8. Despliegue y recursos (§16)

Proyecto Compose `cdip` con un fichero por módulo incluido desde `docker-compose.yml`. Límites totales: 16 CPU y unos
23,5 GiB (de ellos 8 CPU y 16 GiB para la inferencia local). Concurrencia acotada: 2 generaciones simultáneas, 2
trabajos de edición, colas de extracción e indexación. El resto de plataformas del servidor no se ha modificado: la
comprobación `protected_resources` confirma 86 contenedores, 40 redes y 70 volúmenes ajenos sin cambios.

## 9. Limitaciones conocidas

- QPDF reescribe la tabla de referencias al guardar; por eso los PDF firmados no se editan.
- El texto añadido usa Helvetica estándar (Windows-1252); otros alfabetos se rechazan con un mensaje.
- El modo «Rápido» cita con menos regularidad que «Preciso».
- Inferencia en CPU: respuestas de 10 a 90 s según el modo y la longitud.
- M00 está congelado y no publica memoria de proceso; el panel lo indica.

## CR-0009 — Multiformato y archivos masivos (2026-12-17)

- Diez formatos validados por contenido; sin límite fijo de tamaño (cuotas y recursos); cargas reanudables por bloques.
- M04 con extractores independientes; datos tabulares en Parquet y consulta determinista con cita de hoja, rango y celdas.
- Probado con un CSV de 521 MiB (6,52 millones de filas), un XLSX de 141 MiB y un PDF de 106 MiB, con sumas exactas.
- Detalle, limitaciones y evidencias: [CR-0009](../change-control/CR-0009-MULTIFORMAT-MASSIVE-FILES.md).
