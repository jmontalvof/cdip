# CDIP — Manual de usuario

Plataforma de inteligencia documental (Cognitive Document Intelligence Platform). Este manual explica cómo usar el
portal de usuario: cargar, consultar, leer, editar, comparar y versionar documentos PDF con la ayuda de un asistente
de inteligencia artificial que funciona íntegramente en el servidor de la organización.

## 1. Acceso

1. Abre un túnel SSH desde tu equipo (lo facilita el administrador):

   `ssh -N -L 17002:127.0.0.1:17002 <usuario>@<servidor>`

2. Abre en el navegador `http://localhost:17002`.
3. Inicia sesión con el usuario y la contraseña que te ha dado el administrador. La sesión caduca tras 2 horas sin
   actividad o 12 horas en total. Para salir, usa «Cerrar sesión» (arriba a la derecha).

Tus documentos y conversaciones son privados: nadie más puede verlos, ni siquiera otros usuarios del portal.

## 2. El menú lateral

| Entrada | Para qué sirve |
|---|---|
| Nueva conversación | Preguntar al asistente sobre tus documentos |
| Historial | Volver a una conversación anterior, renombrarla o eliminarla |
| Mis documentos | Ver todos tus documentos, su estado y sus acciones |
| Cargar PDF | Subir uno o varios PDF a la vez |
| Visor PDF | Leer un documento página a página |
| Editor PDF | Modificar un documento y guardarlo como nueva versión |
| Versiones | Historial de versiones, recuperar versiones antiguas y subir ediciones externas |
| Comparar documentos | Ver las diferencias entre dos documentos o dos versiones |
| Informes | Generar informes, resúmenes o listados de datos clave |
| Configuración | Tema visual, modo de respuesta y cambio de contraseña |

En pantallas pequeñas el menú se abre con el botón ☰. Puedes elegir el tema claro, oscuro o tecnológico.

## 3. Adjuntar archivos

1. Entra en «Adjuntar archivos».
2. Arrastra los archivos a la zona indicada o haz clic para elegirlos (puedes seleccionar varios).
3. Formatos: **PDF, Excel (XLSX y XLS), Word (DOCX), PowerPoint (PPTX), CSV, TXT, Markdown, JSON y XML**. No hay un
   límite fijo de tamaño; el administrador puede fijar cuotas y un máximo, que la pantalla muestra si existe.
4. La carga se envía por bloques. Puedes pulsar «Cancelar carga» y después «Reanudar»; si la red falla, continúa sola
   desde donde se quedó. No cierres la pestaña mientras se sube.
5. Cada archivo muestra su progreso real en tres etapas: «Subida», «Extracción de texto» e «Indexación para la
   búsqueda», hasta «Listo». Durante el procesamiento puedes «Cancelar procesamiento» y «Reintentar».
6. Los archivos se comprueban por su contenido: se rechazan los dañados, los renombrados, los libros con macros
   (XLSM/DOCM/PPTM) y los comprimidos sospechosos. Las macros y los objetos nunca se ejecutan.

Si el mismo archivo ya estaba guardado, no se duplica: se reutiliza el contenido existente.

### Preguntar cálculos sobre hojas de datos

Con un Excel, un CSV o una lista de registros JSON o XML puedes preguntar, por ejemplo, «¿Cuál es la suma del importe de
la región Norte en enero de 2026?», «media de unidades por región» o «¿cuántas filas hay?». El resultado se **calcula
sobre todos los datos** (no lo escribe el modelo) e indica la hoja, el rango y las celdas; las filas de «Total» no se
suman dos veces. Si la pregunta no deja clara la columna o el filtro, el asistente lo pregunta en lugar de suponerlo.
Al pulsar la cita, el visor muestra las filas citadas.

## 4. Preguntar al asistente

1. En «Nueva conversación», escribe tu pregunta y pulsa «Enviar» (o la tecla Intro).
2. Por defecto se consultan todos tus documentos. Con «Elegir documentos» puedes limitar la consulta a algunos: el
   asistente usa **solo** los documentos elegidos.
   - «Adjuntar archivos» sube archivos sin salir de la conversación: se guardan en «Mis documentos», se añaden a la
     selección y muestran su progreso. «Enviar» espera a que estén listos; tu pregunta no se pierde.
   - Si sales a otra pantalla y vuelves, la pregunta que estabas escribiendo y los documentos elegidos siguen ahí.
   - Al reabrir una conversación desde «Historial» se recuperan sus mensajes, sus citas y los documentos de la última
     pregunta.
3. Elige la tarea: preguntar, resumir, extraer datos, comparar o informe.
4. Elige el modo: «Preciso» (por defecto, más completo) o «Rápido».
5. La respuesta aparece mientras se genera, con formato (listas, negritas, tablas). Cada afirmación lleva una cita `[1]`, `[2]`… Debajo se listan las fuentes con
   documento, versión y página. **Al hacer clic en una cita se abre el visor en esa página con el fragmento resaltado.**
6. Si tus documentos no contienen la información, el asistente lo dice claramente en lugar de inventar.
7. Puedes detener una respuesta con «Detener».

El asistente solo usa el contenido de tus documentos. No obedece instrucciones escritas dentro de los documentos y no
revela información interna.

## 5. Leer documentos (Visor)

- En documentos que no son PDF cada «página» es una hoja, diapositiva, sección o bloque de líneas; las hojas se muestran
  como tabla con sus números de fila.
- Navega con ‹ y › o escribe el número de página; amplía o reduce con − y ＋ (PDF).
- El texto se puede seleccionar y copiar.
- Puedes elegir cualquier versión del documento; se avisa cuando no es la actual.
- Botones: Descargar, Editar, Versiones y Preguntar (abre el asistente con ese documento seleccionado).

## 6. Editar documentos (Editor PDF)

El editor trabaja sobre una **copia de trabajo**: el documento guardado no cambia hasta que confirmas. Nunca se
reconstruye el PDF: solo se modifica lo que pides, y se conservan fuentes, imágenes, marcadores, enlaces, formularios,
capas, metadatos y perfiles de color.

**Páginas** (columna izquierda): girar a la izquierda o a la derecha, subir o bajar (reordenar), insertar una página en
blanco y eliminar la página actual.

**Herramientas** (barra superior):

- **Seleccionar texto:** selecciona texto con el ratón para:
  - resaltarlo (con un comentario opcional);
  - sustituirlo por otro texto (solo si se puede hacer sin alterar el aspecto del documento; si no, el editor lo explica
    y te propone un cuadro de texto o un comentario);
  - pedir una propuesta a la IA («Proponer con IA»): verás el texto actual y el propuesto, y decides si lo aplicas,
    lo añades como comentario o lo descartas.
- **Añadir texto:** escribe el texto, elige tamaño y color y haz clic donde quieras colocarlo.
- **Comentario:** nota adhesiva que se fija con un clic.
- **Cuadro de texto:** arrastra para dibujar el recuadro.
- **Imagen:** elige un PNG o JPEG y arrastra para colocarlo.

**Combinar y dividir:** añade las páginas de otro de tus documentos (al final o después de la página actual), o divide
el documento en documentos nuevos indicando rangos («1-3, 4-6»).

**Deshacer:** revierte el último cambio. «Ver original» muestra la página original junto a la editada.

**Guardar:**

1. Pulsa «Validar fidelidad». La plataforma comprueba la estructura y los metadatos del PDF y compara visualmente
   cada página con el original: cualquier cambio fuera de las zonas que has editado hace fallar la validación.
2. Revisa la vista previa y el informe.
3. Escribe una descripción del cambio, marca «He revisado la vista previa y confirmo los cambios» y pulsa
   «Guardar como nueva versión».
4. La nueva versión se procesa e indexa de nuevo. Hasta que termina, las búsquedas y el asistente siguen usando la
   versión anterior; después solo usan la nueva.

Los documentos con **firma digital** o formularios dinámicos no se editan (la edición invalidaría la firma), y se
respetan las restricciones de edición que haya puesto el autor del PDF. En esos casos puedes descargarlo, editarlo con
otra aplicación y subirlo como nueva versión.

## 7. Versiones

Cada versión muestra número, fecha, autor, versión de origen, descripción del cambio, resultado de la validación, huella
SHA-256 y tamaño. Puedes ver, descargar, comparar con la anterior y **recuperar** una versión antigua (se crea una
nueva versión con su contenido; nada se borra). También puedes subir una versión editada fuera de la plataforma.

## 8. Comparar documentos

Elige el documento A y el B (y sus versiones). Verás el porcentaje de similitud y la lista de líneas añadidas,
eliminadas y modificadas, con enlaces a la página de cada documento. «Explicar las diferencias» pide al asistente un
análisis con citas.

## 9. Informes

Elige los documentos, el tipo (informe ejecutivo, resumen o datos clave) y, si quieres, un enfoque. El informe se genera
solo con el contenido de esos documentos e incluye las referencias. Puedes descargarlo en formato Markdown o abrirlo
como conversación.

## 10. Preguntas frecuentes

- **Una respuesta tarda.** El asistente funciona en el propio servidor sin servicios externos; el modo «Preciso» puede
  tardar entre 20 y 90 segundos. El modo «Rápido» responde antes.
- **El documento sigue «Procesando».** Los documentos escaneados necesitan OCR y tardan más. Si aparece «Error de
  procesamiento», avisa al administrador.
- **No puedo sustituir un texto.** El texto usa una fuente incrustada parcialmente o una codificación especial; usa un
  cuadro de texto o un comentario.
- **He olvidado mi contraseña.** El administrador puede restablecerla.
