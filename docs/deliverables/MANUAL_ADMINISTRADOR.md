# CDIP — Manual de administración

Guía para administradores de la plataforma: acceso, panel de administración, usuarios, operación de los servicios,
copias, pruebas y resolución de problemas.

## 1. Arquitectura en una página

CDIP tiene **ocho módulos independientes** (CR-0007), cada uno en su propio contenedor, con su base de datos o esquema
propio y comunicación solo por API HTTP y contratos versionados:

| Módulo | Contenedor | Función |
|---|---|---|
| M00 Núcleo | `cdip-core` (127.0.0.1:17000) | Registro de módulos, contratos, salud agregada y modo de seguridad |
| M01 Panel administrativo | `cdip-m01` (127.0.0.1:17001) | Este panel: estado, métricas reales, usuarios y auditoría |
| M02 Asistente cognitivo | `cdip-m02` (127.0.0.1:17002) | Portal de usuario, backend-for-frontend y editor PDF |
| M03 Repositorio documental | `cdip-m03` + `cdip-m03-db` | Documentos, versiones, integridad SHA-256, retención |
| M04 Inteligencia documental | `cdip-m04` | Extracción de texto, OCR (Tesseract), tablas y fragmentación |
| M05 Motor vectorial | `cdip-m05` | Embeddings bge-m3, pgvector, búsqueda híbrida, activación de versiones |
| M07 Motor RAG | `cdip-m07` | Asistente con citas verificables, salvaguardas, streaming |
| M14 Seguridad e identidad | `cdip-m14` | Usuarios, sesiones, roles, identidades de servicio y auditoría |

Infraestructura compartida (no son módulos): `cdip-pg` (PostgreSQL 16 + pgvector) y `cdip-ollama` (modelos locales
`qwen2.5:7b`, `qwen2.5:1.5b` y `bge-m3`, en una red interna sin salida a Internet). Solo M00, M01 y M02 publican puertos,
y solo en `127.0.0.1`.

## 2. Acceso desde el Mac

```
ssh -N -L 17001:127.0.0.1:17001 -L 17002:127.0.0.1:17002 jorge@217.76.52.142
```

- Panel de administración: `http://localhost:17001` (solo usuarios con rol Administrador).
- Portal de usuario: `http://localhost:17002`.

El administrador inicial es `admin`; su contraseña está en el servidor en `/opt/cdip/secrets/cdip_admin_initial_password`
(fuera de Git). **Cámbiala tras el primer acceso** (Configuración → Cambiar contraseña).

## 3. Panel de administración

| Menú | Contenido (todo con datos reales) |
|---|---|
| Panel principal | Indicadores (documentos, almacenamiento, páginas, cola, fragmentos, búsquedas, consultas, tiempos de respuesta, salvaguardas, sesiones, accesos denegados, servicios, contratos, memoria, disco y carga del servidor), grafo de módulos y estado de seguridad |
| Estado de servicios | Estado de cada módulo, ciclo de vida, salud, latencia de disponibilidad, memoria, tiempo en marcha y peticiones; detalle e historial por módulo |
| Almacenamiento | Documentos por estado, versiones, objetos, espacio usado frente a cuota, integridad, tamaño máximo, retención y disco del servidor |
| Procesamiento PDF | Trabajos de extracción e indexación (en cola, en curso, completados, con error), páginas, OCR, tablas, imágenes y tiempos |
| Motor de IA | Modelos disponibles, consultas por tarea, latencias, respuestas sin evidencia, errores, salvaguardas activadas, embeddings y búsquedas |
| Usuarios y permisos | Alta, cambio de rol, activación y desactivación, desbloqueo y restablecimiento de contraseña |
| Monitorización | CPU, carga, memoria, disco y tiempo encendido del servidor; estado y recursos de cada servicio |
| Logs y auditoría | Registro inalterable de accesos y cambios de seguridad, y eventos de la plataforma |
| Configuración | Intervalo de actualización (1–10 s), tema, fuentes de métricas, enlace al portal y cambio de contraseña |

La pantalla se actualiza sola cada 1 a 10 segundos (configurable, con pausa). Si una fuente no responde, se indica
«no responde» y no se muestra ningún valor estimado.

## 3b. Cambiar el proveedor del modelo de lenguaje (Motor de IA)

1. Menú **Motor de IA** → «Proveedor del modelo de lenguaje». Arriba se indica la configuración activa.
2. Elige el proveedor. **Ollama (local)** es el predeterminado y no envía nada fuera del servidor.
3. Revisa el endpoint (se propone el oficial), escribe las credenciales (para Azure, la versión de API; para AWS Bedrock,
   la región, el ID de clave de acceso y la clave secreta). Las credenciales se guardan cifradas y no se vuelven a
   mostrar; para conservarlas, deja el campo vacío.
4. «Consultar modelos disponibles» (si el proveedor lo permite) y escribe el **modelo preciso** y el **modelo rápido**.
   Ajusta la temperatura, el máximo de tokens y el tiempo máximo.
5. «Probar conexión»: hace una inferencia real con los dos modelos y muestra la latencia. Sin credenciales verás
   «pendiente de validación».
6. «Guardar y activar». Si el proveedor es externo, marca antes la confirmación de que el contenido de los documentos se
   enviará fuera de la plataforma. La activación vuelve a probar la configuración; si falla, **se mantiene la anterior**.
   No hace falta reiniciar nada y los documentos no se reindexan (los embeddings no cambian).
7. «Restaurar la configuración anterior» vuelve a la versión previa (tras probarla). Todo queda en el historial y en la
   auditoría.

## 3c. Archivos y cargas (CR-0009)

En «Almacenamiento» → «Archivos y cargas»: máximo por archivo (vacío = sin límite fijo), cuota global y por usuario,
espacio libre mínimo, tamaño de bloque, caducidad de cargas sin terminar, cargas simultáneas, formatos admitidos y
límites de descompresión. Los cambios se aplican al momento, sobreviven a reinicios y quedan auditados.

Para archivos muy grandes revisa: la cuota (un borrado se conserva 30 días antes de purgarse), el espacio del volumen
`cdip-m04-data` (copia de trabajo y datos tabulares) y la memoria del extractor (`CDIP_M04_WORKER_MEMORY_MIB`).

## 4. Gestión de usuarios

- Roles: **Administrador** (panel y gestión) y **Usuario** (portal: sus documentos y conversaciones).
- Política de contraseñas: mínimo 10 caracteres, con letras y números.
- Cinco intentos fallidos bloquean la cuenta 15 minutos; desde el panel se puede desbloquear.
- Cambiar la contraseña, el rol o el estado de un usuario cierra todas sus sesiones.
- Nunca se puede retirar al último administrador activo.
- Todas estas acciones quedan en la auditoría con el administrador que las hizo.

## 5. Operación (en el servidor, carpeta `/opt/cdip`)

Usa siempre el proyecto `cdip` y nombres `cdip-*`. **No uses comandos globales de Docker** (`prune`, `rm -f $(docker ps …)`)
ni toques contenedores de otras plataformas del servidor.

```
docker compose -p cdip ps                         # estado
docker compose -p cdip up -d --build cdip-m02     # redesplegar un módulo
docker compose -p cdip restart cdip-m07           # reiniciar un módulo
docker compose -p cdip logs --tail 100 cdip-m04   # registros
scripts/validate.sh reports/local/snapshots/pre-m03-isolated   # puerta de calidad
```

Cada módulo arranca y sirve aunque otros estén caídos (no hay dependencias de arranque). Si M00 cae, los portales
siguen funcionando; si cae el motor de IA local, el asistente informa de que no está disponible y las búsquedas pasan a
modo textual; al volver, todo se recupera solo (también la indexación pendiente).

## 6. Recursos del servidor

Límites por contenedor (CPU / memoria):

| Contenedor | CPU | Memoria |
|---|---|---|
| `cdip-core` (M00) | 0,5 | 256 MiB |
| `cdip-m01` | 0,5 | 256 MiB |
| `cdip-m02` | 1,5 | 1280 MiB (incluye 512 MiB de copias de trabajo del editor) |
| `cdip-m03` / `cdip-m03-db` | 0,5 / 0,5 | 320 / 384 MiB |
| `cdip-m04` | 1 | 2 GiB (OCR) |
| `cdip-m05` | 1 | 512 MiB |
| `cdip-m07` | 1 | 512 MiB |
| `cdip-m14` | 0,5 | 256 MiB |
| `cdip-pg` | 1 | 1 GiB |
| `cdip-ollama` | 8 | 16 GiB |

Total: 16 CPU y unos 23,5 GiB como máximo. La generación de respuestas está limitada a 2 simultáneas, la extracción y
la indexación procesan los trabajos en cola, y el editor admite 2 trabajos simultáneos.

## 7. Datos, copias y retención

- Documentos: volumen de M03 (blobs por SHA-256) y base `cdip-m03-db`; el resto en `cdip-pg` (una base y un rol por
  módulo) y los modelos en `cdip-ollama-models`.
- Los documentos eliminados se conservan 30 días (retención) antes de purgarse.
- Para copias de seguridad, haz volcados de las bases (`pg_dump` dentro de `cdip-pg` y `cdip-m03-db`) y copia los
  volúmenes `cdip-*` con los contenedores parados. **No elimines volúmenes** sin autorización expresa.

## 8. Pruebas

| Script | Qué prueba |
|---|---|
| `scripts/validate.sh <snapshot>` | Arquitectura, contratos, línea base de M00, pruebas unitarias y de integración, compose y recursos ajenos |
| `scripts/m0X_e2e.sh` | E2E de cada módulo contra los contenedores desplegados (M01 y M02 con navegador real) |
| `scripts/system_tests.sh` | Pruebas de sistema: edición y fidelidad independiente, versionado y reindexado, persistencia tras reiniciar, archivos corruptos, seguridad, caída y recuperación del motor de IA, endurecimiento de contenedores |
| `scripts/m01_isolation_check.sh`, `scripts/m02_isolation_check.sh` | Aislamiento de fallos |

## 9. Resolución de problemas

| Síntoma | Qué hacer |
|---|---|
| Un módulo aparece «Degradado» o «Error» | Estado de servicios → detalle del módulo; `docker compose -p cdip logs cdip-mXX` |
| Documentos atascados en «Procesando» | Procesamiento PDF: trabajos con error; reintentar desde el portal o revisar los registros de `cdip-m04` |
| El asistente no responde | Motor de IA: comprobar modelos disponibles; `docker compose -p cdip ps cdip-ollama` |
| Muchos accesos denegados | Logs y auditoría: filtrar por `auth.login` y resultado `denied` |
| Disco o memoria altos | Monitorización y Almacenamiento; revisar retención y documentos eliminados |
