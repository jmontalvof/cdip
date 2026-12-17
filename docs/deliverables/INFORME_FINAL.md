# Informe final (§19) — Estado: FINISHED

Directiva final de implementación de CDIP completada (fases A–J, CR-0007) en la rama `develop` de
`github.com/jmontalvof/cdip`. Arquitectura definitiva de **ocho módulos independientes**, desplegada en el VPS con el
proyecto Compose `cdip`, sin modificar ninguna otra plataforma del servidor.

## 1. Acceso

Desde el Mac, abre un túnel SSH (deja la terminal abierta):

```
ssh -N -L 17001:127.0.0.1:17001 -L 17002:127.0.0.1:17002 jorge@217.76.52.142
```

| Portal | URL (con el túnel abierto) | Quién |
|---|---|---|
| Portal de usuario (asistente, documentos, visor, editor PDF, versiones, comparación, informes) | `http://localhost:17002` | Usuarios y administradores |
| Panel de administración (estado, métricas reales, usuarios, auditoría) | `http://localhost:17001` | Solo administradores |

Usuario inicial: `admin`; contraseña en el servidor en `/opt/cdip/secrets/cdip_admin_initial_password`. Cámbiala al
entrar (Configuración) y crea los usuarios desde «Usuarios y permisos».

Descarga de los entregables:

```
scp jorge@217.76.52.142:/opt/cdip/reports/local/finished-cdip/cdip-finished-20261205.zip ~/Downloads/
```

## 2. Fases

| Fase | Resultado | Commit |
|---|---|---|
| A — Cierre de M03 | Hecho | `86d2d7a` |
| B — Consolidación en 8 módulos | Hecho | `21b12c3` |
| C — M14 Seguridad e identidad | Hecho | `60fe7c2` |
| D — M04 Inteligencia documental | Hecho | `3df7473` |
| E — M05 Motor vectorial | Hecho | `16f2178` |
| F — M07 Motor RAG | Hecho | `0e0072c` |
| G — M02 Portal, visor y editor PDF | Hecho | `9d0cbff` |
| H — M01 Administración con métricas reales | Hecho | `17267ba` |
| I — Integración y despliegue | Hecho: 11 contenedores `cdip-*` sanos, 8 módulos `running` en M00 sin incidencias | `eb655aa` |
| J — Pruebas completas y entregables | Hecho: todas las suites en verde, entregables y ZIP | `eb655aa` |

## 3. Criterios de aceptación (§18)

| Criterio | Verificación | Estado |
|---|---|---|
| Exactamente 8 módulos independientes | Catálogo de M00, `archcheck` (sin imports cruzados ni acceso a datos ajenos) | Cumplido |
| Cargar varios PDF con progreso | E2E M02 (carga múltiple, progreso de subida y de procesamiento) | Cumplido |
| Leer y consultar con IA local y citas que abren la página | E2E M02 + sistema (respuesta con cita → visor en la página citada) | Cumplido |
| Editar con operaciones reales sobre el PDF | Unitarias con PDF reales + E2E (selección real → sustitución, comentario, giro) | Cumplido |
| Fidelidad §11 (metadatos, XMP, fuentes, marcadores, enlaces, formularios, píxeles) | Validación del editor + verificación independiente de la versión guardada (28/28) | Cumplido |
| Firmas y restricciones respetadas | Unitarias (documento firmado no editable; restricciones del autor aplicadas) | Cumplido |
| Versionado §12 (SHA-256, fecha, usuario, origen, descripción, validación) | Sistema `version_record`, E2E Versiones | Cumplido |
| Reprocesar, reindexar y activar al completar; no servir contenido obsoleto | Sistema: solo se sirve la v2 y nunca texto de la v1 | Cumplido |
| Comparar, recuperar versiones, descargar, subir ediciones externas | E2E M02 (comparar, recuperar v1 como v3, descarga idéntica byte a byte) | Cumplido |
| Portal tipo chat con menú de 10 entradas, temas y diseño adaptable, sin nombres técnicos | E2E M02 y Vitest | Cumplido |
| Panel admin con 9 entradas, métricas reales, autorrefresco 1–10 s | E2E M01 (20/20) | Cumplido |
| Seguridad: autenticación, autorización, aislamiento, CSRF, sin servicios externos | Sistema `security` 13/13, E2E de aislamiento | Cumplido |
| Persistencia tras reinicio, archivos corruptos, caída y recuperación de la IA | Sistema `verify` 6/6, `corrupt` 5/5, `ollama_down` 4/4, `ollama_up` 2/2 | Cumplido |
| Recursos limitados en el VPS, concurrencia acotada | Inventario y endurecimiento (límites en todos los contenedores) | Cumplido |
| Otras plataformas intactas | `protected_resources`: 86 contenedores, 40 redes y 70 volúmenes ajenos sin cambios | Cumplido |
| Documentación y entregables en español | Este ZIP | Cumplido |

## 4. Pruebas (resumen)

Ver `CDIP_Informe_Pruebas.pdf`. `validate.sh` 6/6 PASS (537 pruebas); integración real con PostgreSQL, Tesseract y
modelos locales en M03, M04, M05, M07 y M14; E2E de todos los módulos (M01 y M02 con navegador Chromium real);
pruebas de sistema §15 en 6 fases. Sin resultados simulados.

## 5. Contenido del ZIP

`CDIP_Informe_Tecnico.pdf` (este informe, arquitectura, inventario y evaluación PDF), `CDIP_Informe_Pruebas.pdf`,
`CDIP_Manual_Usuario.pdf`, `CDIP_Manual_Administrador.pdf`, `CDIP_Arquitectura.png/.svg`,
`inventario_servicios_versiones.md/.json`, fuentes Markdown, `evidencias/` (JUnit, evidencias JSON, capturas del
navegador, endurecimiento de contenedores) y `SHA256SUMS.txt`. No contiene secretos ni documentos sensibles (solo PDF
de laboratorio sintéticos).

## 6. Limitaciones y recomendaciones

- Los PDF firmados no se editan (QPDF no hace actualizaciones incrementales): se descargan y se suben como nueva versión.
- Inferencia en CPU: el modo «Preciso» tarda de 20 a 90 s; «Rápido» responde antes pero cita con menos regularidad.
- M00 está congelado y no publica memoria de proceso (el panel lo indica).
- Recomendado: cambiar la contraseña del administrador, programar copias de las bases y volúmenes `cdip-*`, y publicar
  los portales por HTTPS si se abre el acceso más allá del túnel SSH (`CDIP_M0X_COOKIE_SECURE=true`).

## Actualización CR-0009 (2026-12-17)

La plataforma admite PDF, XLSX, XLS, DOCX, PPTX, CSV, TXT, MD, JSON y XML sin límite fijo de tamaño, con cargas
reanudables y cálculos deterministas sobre datos tabulares. Ver
[CR-0009](../change-control/CR-0009-MULTIFORMAT-MASSIVE-FILES.md).
