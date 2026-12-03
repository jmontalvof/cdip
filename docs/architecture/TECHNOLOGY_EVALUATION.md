# Evaluación de alternativas con licencia permisiva

Fecha: 2026-12-02. Estado: **DP-001 a DP-004 aprobadas el 2026-12-03, condicionadas a validar compatibilidad y licencia exacta
al implementarlas**. Nada de lo descrito está instalado ni desplegado.
Criterio prioritario: licencias permisivas (MIT, BSD o Apache-2.0) compatibles con una futura explotación
empresarial y comercial de CDIP, incluida la distribución y la oferta como servicio (SaaS).

> Este documento es una evaluación técnica y no un dictamen jurídico. Antes de la explotación comercial
> debe validarlo el área legal, incluida la revisión de dependencias transitivas (SBOM).

## Evidencias

Las licencias se obtuvieron el 2026-12-02 de fuentes primarias: metadatos de PyPI (`license_expression` o clasificadores)
y la API de GitHub (`/repos/{owner}/{repo}/license`), además del texto `LICENSE` cuando la API devuelve `NOASSERTION`.

| Componente | Versión observada | Licencia exacta (fuente) |
|---|---|---|
| PyMuPDF (actual) | 2.2 | `AGPL-3.0` o licencia comercial de Artifex (PyPI y GitHub) |
| pypdf | 7.2.0 | `BSD-3-Clause` (PyPI) |
| pdfplumber | 0.11.11 | `MIT` (PyPI y GitHub) |
| pdfminer.six (dependencia de pdfplumber) | 20260107 | `MIT` (PyPI) |
| pypdfium2 (dependencia de pdfplumber) | 5.15.2 | `BSD-3-Clause, Apache-2.0` (incluye PDFium, BSD-3/Apache-2.0) (PyPI) |
| MinIO (actual) | — | `AGPL-3.0`; **repositorio archivado** ("no longer maintained"); edición comunitaria solo en código fuente (GitHub) |
| SeaweedFS | 4.56 (2026-11-30) | `Apache-2.0` (GitHub). Existe además una *Enterprise Edition* comercial aparte |
| Redis (actual) | 8.x | Redis ≥8: elección entre `RSALv2`, `SSPLv1` o `AGPL-3.0`; Redis ≤7.2: BSD-3 (texto LICENSE) |
| Valkey | 9.2.1 (2026-11-26) | `BSD-3-Clause` (GitHub) |
| Neo4j Community (actual) | — | `GPL-3.0` (GitHub); Enterprise con licencia comercial |
| Apache AGE | PG16 → v1.6.0; PG18 → v1.8.0-rc0 | `Apache-2.0` (GitHub) |

## 1. PDF: PyMuPDF → pypdf + pdfplumber

| | pypdf | pdfplumber |
|---|---|---|
| Licencia | BSD-3-Clause | MIT (deps: pdfminer.six MIT, pypdfium2 BSD-3/Apache-2.0, Pillow MIT-CMU, cryptography Apache-2.0/BSD) |
| Implementación | Python puro, sin binarios | Python (pdfminer) + binario PDFium (pypdfium2) para rasterizar |
| Puntos fuertes | Ligero y estable. Metadatos, páginas, contenido cifrado, división y unión, extracción básica de texto | Posición de cada carácter (bbox), palabras y líneas, **detección de tablas**, recortes por región. Muy adecuado para **citas verificables con página y bbox** |
| Inconvenientes | Extracción de texto menos precisa en layouts complejos; sin tablas ni bbox finos | Lento en documentos grandes (unas 0,1–1 s por página) y con mucha memoria en páginas densas; sin OCR |
| Recursos estimados | 30–80 MB por worker, CPU baja | 100–500 MB por worker en documentos grandes; CPU media o alta |
| Compatibilidad | Python 3.9+ | Python 3.10+; wheels manylinux |

**Uso propuesto (M03 y M04):** pypdf para validación, metadatos, recuento de páginas, integridad y división;
pdfplumber para texto con coordenadas, tablas y spans de cita; Tesseract (Apache-2.0) para OCR de páginas sin texto.
Para layouts muy complejos, Docling (MIT) también evita PyMuPDF (usa docling-parse y pypdfium2), con un coste alto de recursos.
Para el renderizado en M16 en servidor, pypdfium2; o PDF.js (Apache-2.0) en el navegador.

**Riesgo residual:** calidad de extracción inferior a PyMuPDF en algunos documentos. Mitigación: un corpus de evaluación
de extracción en M13 antes de fijar la elección.

## 2. Almacenamiento de objetos: MinIO → SeaweedFS

| | SeaweedFS |
|---|---|
| Licencia | Apache-2.0 (la Enterprise Edition es un producto separado y no es necesaria) |
| Puntos fuertes | Binario Go único (`weed server -s3`: master + volume + filer + gateway S3); muy eficiente con muchos ficheros; API S3 compatible con clientes estándar (boto3 Apache-2.0, aws-sdk) |
| Inconvenientes | Compatibilidad S3 parcial en funciones avanzadas: **Object Lock/WORM, versionado y políticas IAM deben verificarse** para el requisito de "almacenamiento permanente"; operación de varios componentes en modo distribuido; documentación menos homogénea |
| Recursos estimados | 100–300 MB de RAM en reposo en nodo único; disco = datos + replicación |
| Compatibilidad | Contenedor oficial; S3 v4 signatures |

**Por qué no MinIO:** además de AGPL-3.0, el repositorio comunitario está archivado y sin mantenimiento, así que no recibiría parches de seguridad.

**Alternativa sin dependencias** para la fase inicial de M03: almacenamiento direccionado por contenido (sha256) en un volumen
`cdip-m03-originals` detrás de la API de M03, con migración posterior a S3 sin cambiar el contrato.

**Diseño:** M03 debe aislar el backend tras una interfaz interna de almacenamiento, de modo que el proveedor sea sustituible.

## 3. Caché y colas: Redis → Valkey

| | Valkey |
|---|---|
| Licencia | BSD-3-Clause (proyecto de la Linux Foundation, fork de Redis 7.2.4) |
| Puntos fuertes | Compatible con el protocolo RESP y los comandos de Redis 7.2; clientes existentes (redis-py MIT) válidos; desarrollo activo (9.x) |
| Inconvenientes | Las funciones de Redis ≥7.4 o 8 (p. ej. módulos de Redis Stack, nuevas estructuras) no están garantizadas; ecosistema de módulos más pequeño |
| Recursos estimados | Unos 10 MB en reposo + datos; con `maxmemory` explícito (p. ej. 128–256 MB) |
| Compatibilidad | Imagen oficial `valkey/valkey`; drop-in para usos de caché, colas, locks y pub/sub |

**Uso propuesto:** colas de ingesta, locks y caché efímera. **Ningún dato de negocio persistente** en Valkey.

## 4. Grafo: Neo4j → PostgreSQL + Apache AGE

| | PostgreSQL + Apache AGE |
|---|---|
| Licencia | PostgreSQL License + Apache-2.0 |
| Puntos fuertes | **Sin servicio adicional**: reutiliza la instancia PostgreSQL de CDIP (`cdip-postgres`); transacciones conjuntas con pgvector y los metadatos; openCypher y SQL en la misma consulta; una sola estrategia de backups, roles y monitorización; esquema por módulo (`cdip_m08`) |
| Inconvenientes | Subconjunto de openCypher; rendimiento inferior a Neo4j en recorridos profundos o muy ramificados; **sin librería de algoritmos de grafo** (equivalente a GDS); hay que implementarlos en aplicación (p. ej. networkx, BSD-3; evitar igraph, GPL-2.0); no hay imagen oficial pgvector + AGE, así que hace falta **construir una imagen propia** y fijar versiones (PG16 ↔ AGE 1.6.0) |
| Recursos estimados | 0 servicios extra; +100–500 MB de `shared_buffers` y caché según tamaño del grafo |
| Compatibilidad | AGE publica ramas por versión mayor de PostgreSQL (PG11–PG19); pgvector compatible con PG16/17 |

**Neo4j Community (GPL-3.0):** usado como servidor independiente sin modificar, no obliga por sí mismo a licenciar CDIP bajo GPL.
Sin embargo, la edición Community carece de RBAC, clustering y backup en caliente, y las funciones empresariales requieren licencia comercial.
**Desaconsejado** como opción por defecto.

**Riesgo residual:** rendimiento de GraphRAG en grafos grandes. Mitigación: benchmark en M08 con un corpus real antes de cerrar la decisión.

## 5. Impacto en el consumo de recursos

| Escenario | Servicios | RAM estimada |
|---|---|---|
| Stack original (PostgreSQL + pgvector, MinIO, Redis, Neo4j) | 4 | 2,5–7 GB |
| Stack permisivo (PostgreSQL + pgvector + AGE, SeaweedFS, Valkey) | 3 | 0,8–3 GB |

No incluye modelos (Ollama, BGE-M3 y Docling, que siguen siendo el componente dominante: 6–20 GB).

## 6. Recomendación

| Decisión | Recomendación | Estado |
|---|---|---|
| DP-001 PDF | pypdf + pdfplumber (+ Tesseract; Docling opcional) | Aprobada (condicionada) |
| DP-002 Objetos | SeaweedFS (o almacenamiento por contenido en volumen propio en la primera iteración de M03) | Aprobada (condicionada) |
| DP-003 Caché y colas | Valkey | Aprobada (condicionada) |
| DP-004 Grafo | PostgreSQL + Apache AGE | Aprobada (condicionada; benchmark en M08) |
