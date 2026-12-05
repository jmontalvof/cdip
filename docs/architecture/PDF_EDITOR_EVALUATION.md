# Evaluación de bibliotecas para el visor y el editor PDF (CR-0007, fase G)

Requisito (directiva §11): editar **sin reconstruir** el PDF, aplicando los cambios de forma selectiva sobre una copia,
conservando metadatos, XMP, fuentes, coordenadas, imágenes, vectores, capas, formularios, marcadores, enlaces y perfiles
de color, y validar el resultado antes de guardarlo.

## Candidatas

| Biblioteca | Licencia | Uso posible | Decisión |
|---|---|---|---|
| **PDF.js** (`pdfjs-dist` 6.5.438) | Apache-2.0 | Visor en el navegador: canvas, capa de texto seleccionable y conversión de coordenadas pantalla ↔ PDF | **Adoptada** (frontend). Se sirve desde el propio portal (worker, fuentes estándar, CMaps, ICC y decodificadores wasm en `/pdfjs/`), sin CDN. PDF.js 6 no evalúa código para las fuentes, así que la CSP no necesita `unsafe-eval`; solo `'wasm-unsafe-eval'` para WebAssembly. |
| **pikepdf** 10.18.3 sobre **QPDF** 12.4.2 | MPL-2.0 (pikepdf) / Apache-2.0 (QPDF) | Modificación a nivel de objetos: árbol de páginas, anotaciones, flujos de contenido añadidos, recursos, formularios (`add_pages_from`), cifrado y permisos | **Adoptada** (backend). Conserva todos los objetos que no se tocan. Se usa sin modificar el código fuente; la MPL-2.0 no impone obligaciones adicionales a CDIP. |
| **QPDF** (CLI) | Apache-2.0 | Comprobación estructural y reescritura | Se usa a través de pikepdf (`check_pdf_syntax`, guardado con `object_stream_mode=preserve`, `preserve_pdfa`). |
| **pypdfium2** 5.15.2 (PDFium 159) | Apache-2.0 / BSD-3-Clause | Renderizado determinista para la comparación visual y localización de texto (cajas de caracteres) | **Adoptada** (backend). PDFium no es seguro entre hilos: todo uso pasa por un único cerrojo. |
| **Pillow** 13.0.0 | MIT-CMU | Diferencias de píxeles y lectura de imágenes PNG/JPEG insertadas | **Adoptada** (backend). |
| **PyMuPDF** (MuPDF) | **AGPL-3.0** o licencia comercial | Edición de alto nivel y redacción | **Descartada**: la AGPL obligaría a publicar el código de CDIP al ofrecerlo como servicio en red, y no se usan licencias de pago. |
| pypdf | BSD-3-Clause | Manipulación de páginas | No necesaria: pikepdf/QPDF cubre lo mismo con mayor fidelidad estructural. |
| reportlab | BSD-3-Clause | Generación de PDF | Solo en las pruebas (PDF de laboratorio con fuentes, marcadores, enlaces y formularios). No forma parte de la imagen desplegada. |

## Cómo se garantiza la fidelidad

1. **Análisis** (`pdfedit.analyse`): firma digital, XFA, cifrado y permisos, campos de formulario, fuentes no incrustadas,
   conformidad PDF/A, PDF etiquetado y capas. Determina las operaciones compatibles:
   - un documento **firmado** o con **XFA** no se edita: se informa y se ofrece descargar o subir una versión editada
     fuera de la plataforma;
   - con **restricciones** del autor solo se ofrecen las operaciones permitidas (por ejemplo, solo anotaciones). Las
     restricciones nunca se eluden: el documento se abre con la contraseña de usuario vacía, como cualquier lector.
2. **Zonas**: cada operación declara las áreas de la página que puede alterar (rectángulos en el espacio del PDF) o un
   giro adicional. Las páginas nuevas (en blanco o combinadas) se marcan como tales.
3. **Aplicación selectiva** sobre una copia (`pdfedit.Draft`):
   - páginas (girar, eliminar, reordenar, insertar en blanco): solo cambian `/Rotate`, `/Kids`, `/Count` y `/Parent`,
     tras hacer explícitos los atributos heredables;
   - combinar: `add_pages_from` con los campos del formulario (renombrados si colisionan) y las capas;
   - texto e imágenes añadidos: un flujo de contenido nuevo al final, con el contenido original envuelto en `q … Q`
     (dos flujos mínimos nuevos). Los flujos originales no se reescriben;
   - resaltado, comentario y cuadro de texto: anotaciones con su propia apariencia (`/AP`). El contenido de la página no
     se toca;
   - **sustitución de texto**: solo si es viable con fidelidad: fuente simple (Type1/TrueType) no simbólica, con
     codificación WinAnsi o estándar, texto contenido en una sola cadena y, en fuentes incrustadas parcialmente, solo con
     glifos ya usados en la página. Se reescribe únicamente el operador afectado del flujo que lo contiene. En otro caso
     la operación se rechaza y se proponen alternativas (cuadro de texto o comentario);
   - dividir: documentos nuevos con las páginas, metadatos, XMP y perfiles de color del original.
4. **Validación** (`fidelity.validate`), obligatoria antes de guardar:
   - estructura (QPDF);
   - información del documento, XMP, versión PDF y cifrado;
   - marcadores, enlaces, anotaciones existentes, campos de formulario, capas, OutputIntents, adjuntos y fuentes;
   - cajas de página;
   - render de cada página del original y del borrador con PDFium a la misma escala (y con el giro aplicado al
     original), y recuento de píxeles distintos **fuera** de las zonas declaradas (diferencia máxima por canal > 16 = cambio).
     Cualquier cambio fuera de zona hace fallar la validación.
5. **Vista previa** en el portal (borrador y página original lado a lado), **confirmación** explícita y **guardado**
   como nueva versión en el repositorio con su descripción y el informe de validación (≤ 16 KB). El repositorio dispara
   la reextracción y la reindexación; la versión nueva solo pasa a ser la activa en búsquedas cuando termina de
   indexarse.

## Limitaciones conocidas

- QPDF reescribe la tabla de referencias cruzadas al guardar (no hace actualizaciones incrementales); por eso los
  documentos firmados no se editan.
- El texto añadido usa Helvetica estándar no incrustada (WinAnsi): caracteres fuera de Windows-1252 se rechazan, y en
  documentos PDF/A se avisa de que la conformidad puede verse afectada.
- El texto y las páginas añadidas no se incorporan a la estructura de accesibilidad de los PDF etiquetados (se avisa).
- Documentos de más de 300 páginas: la comparación visual cubre todas las páginas modificadas y una muestra uniforme del
  resto (el informe lo indica).
