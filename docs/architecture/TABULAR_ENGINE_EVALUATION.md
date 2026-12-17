# Evaluación de motores para Excel y datos tabulares masivos (CR-0009, ADR-027)

Fecha: 2026-12-17. Medido en este servidor (16 vCPU, 62 GB) dentro de un contenedor efímero `python:3.12.8-slim-bookworm`
(la misma base que la imagen de M04), con un libro real generado por openpyxl: hoja «Ventas», 300 000 filas × 10 columnas
(3 M de celdas), XLSX de 18,6 MB (143,6 MB de XML descomprimido) y el mismo contenido en CSV (19,4 MB).
Comprobación de exactitud: todas las bibliotecas devolvieron la suma esperada de `importe` (1 918 282 865,13).

| Opción (versión) | Operación | Tiempo | Memoria máxima (RSS) | Observaciones |
|---|---|---|---|---|
| openpyxl 3.1.5 `read_only` | recorrer la hoja | 66,4 s | **50 MB (constante)** | Streaming real con `iterparse`; ~45 000 celdas/s; puro Python; MIT |
| python-calamine 0.10.0 `to_python` | cargar la hoja | 5,6 s | 313 MB | Rust; carga la hoja entera: ≈1,8 × el XML descomprimido; MIT |
| python-calamine 0.10.0 `iter_rows` | recorrer la hoja | **4,0 s** | 262 MB | Igual de memoria (el iterador recorre un rango ya cargado); lee también XLS (BIFF) |
| Polars 2.2.0 `read_excel` | — | — | — | Requiere `fastexcel` (que es calamine): dependencia duplicada |
| Polars 2.2.0 `read_csv` | CSV completo | 0,8 s | 123 MB | En memoria; MIT; ~30 MB de binario |
| pyarrow 26.0.1 | CSV → Parquet | 0,5 s | 260 MB | En memoria; Apache-2.0; ~40 MB de binario |
| DuckDB 2.0.1 | CSV → Parquet con `memory_limit=512MB` | 0,9 s | 161 MB | Fuera de memoria (derrama a disco), límites de memoria e hilos; MIT |
| DuckDB 2.0.1 + Parquet | `fsum(importe) WHERE region='Norte'` | 0,3 s | 74 MB | SQL parametrizable, suma compensada (Kahan), lectura por columnas |

## Decisión

- **Lectura de XLSX:** calamine cuando el XML descomprimido de la hoja y las cadenas compartidas × 2 cabe en el presupuesto
  de memoria del extractor (es 15 veces más rápido); si no cabe, **openpyxl `read_only`** en streaming (memoria constante).
  La elección es automática y queda registrada en el trabajo (`engine`).
- **Lectura de XLS:** calamine (el formato BIFF está acotado a 65 536 filas × 256 columnas).
- **Almacenamiento estructurado:** **Parquet**, escrito por **DuckDB** a partir de un CSV normalizado en streaming, con la
  fila de origen de cada registro (`_row`), el texto mostrado de cada celda y su valor numérico.
- **Cálculo determinista:** **DuckDB** sobre Parquet con consultas parametrizadas generadas a partir de una especificación
  validada (nunca SQL libre), `memory_limit`, `threads` y tiempo máximo.
- **Descartados:** Polars (duplica DuckDB y necesita `fastexcel` para Excel) y pyarrow (en memoria; DuckDB ya escribe
  Parquet con límites de memoria). Ninguna biblioteca ejecuta macros: calamine y openpyxl solo leen valores
  (`data_only`), y `vbaProject.bin` se detecta y se ignora.
- **XML seguro:** `defusedxml` (DOCX, PPTX, XML y, a través de openpyxl, XLSX): sin DTD, entidades ni recursos externos.
