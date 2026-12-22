# BankBot · Guía visual del panel web

Esta guía define cómo deben verse y comportarse la revisión bancaria y la administración de BankBot. En **Revisión**, tesorería compara un movimiento con sus partidas sin perder su posición en la lista. En **Administración**, el operador comprueba qué hizo el bot, qué quedó pendiente y cuándo volverá a ejecutarse.

**Estado actual.** BankBot ya ofrece el [acceso](src/bankbot/api/templates/login.html) en `/login` y la [bandeja de conciliación](src/bankbot/api/templates/review.html) en `/`. El panel `/admin` está previsto en la [fase 1 del roadmap](ROADMAP.md). Las especificaciones siguientes describen el diseño objetivo. El [README](README.md) recoge las funciones disponibles.

## Administración del bot

El resumen debe indicar si terminó el último ciclo y cuántos movimientos necesitan revisión. Muestra la hora de la última actualización y la zona horaria configurada. Si una consulta falla, conserva el último dato conocido con una advertencia. Reserva el cero para recuentos confirmados.

| Sección prevista | Qué debe poder comprobar o hacer el operador |
| --- | --- |
| Resumen | Ver el resultado del último ciclo, la próxima ejecución y los recuentos de propuestas y movimientos sin conciliar. Abrir la pestaña correspondiente de Revisión desde cada recuento. |
| Actividad | Consultar los cinco trabajos más recientes con tarea, estado, hora e intentos. Al abrir uno, mostrar el identificador, la duración y el resultado del ciclo asociado cuando corresponda. |
| Programaciones | Identificar la tarea, su frecuencia, la zona horaria, la última ejecución y la siguiente. Mostrar una vista previa de la próxima ejecución al editar el horario. |
| Servicios | Distinguir la disponibilidad de la API, el esquema SQL y la cola de la actividad del worker y del programador. Mostrar «Sin datos» cuando falte una señal verificable. |
| Accesos y conexiones | Gestionar usuarios, permisos, empresas, cuentas y claves según el alcance del usuario. Enmascarar cuentas y CCI. Identificar las claves por nombre y prefijo. |
| Extractos | Seleccionar el archivo y la cuenta, revisar el resultado de la importación y acceder a los movimientos que requieren atención. |

**Ejecutar ciclo** solicita un trabajo mediante `POST /api/v1/runs`. Si la respuesta trae `created: false`, abre el trabajo existente. Sigue el `job_id` en `GET /api/v1/jobs/{job_id}`. Un trabajo puede terminar correctamente y dejar un ciclo parcial. En ese caso, muestra «Ciclo parcial» y permite revisar las incidencias.

**Relación entre trabajo y ciclo.** Hoy `GET /api/v1/runs` lista los ciclos recientes y la consulta del trabajo no devuelve el `run_id`. Hasta que la API exponga esa relación, presenta ambos historiales por separado. Evita atribuir a un trabajo el ciclo más reciente solo por la hora.

En un VPS, el programador funciona de forma continua. En Azure Container Apps, un Job ejecuta `schedule tick` periódicamente. Para este último, muestra la hora y el resultado de la última ejecución. El intervalo entre ejecuciones es normal.

## Revisión bancaria

Conserva las cuatro pestañas de la bandeja y el filtro activo al abrir o cerrar el detalle.

| Pestaña | Información prioritaria | Acciones |
| --- | --- | --- |
| Propuestas | Movimiento, partidas sugeridas, regla, explicación y confianza | Confirmar o rechazar |
| Sin conciliar | Fecha, cuenta enmascarada, operación, glosa e importe | Clasificar o vincular partidas |
| Partidas abiertas | Tipo, documento, contraparte, vencimiento, moneda y saldo pendiente | Consultar la partida y su origen |
| Conciliados | Movimiento, partidas aplicadas y criterio de conciliación | Consultar el detalle o deshacer indicando el motivo |

En el detalle, presenta primero el importe del movimiento y después las asignaciones. Por ejemplo, para un abono de **PEN 1,180.00** aplicado a dos partidas de **PEN 800.00** y **PEN 380.00**, muestra **PEN 0.00** por asignar. Mantén visible el signo de los cargos y separa los totales por moneda. Distingue **Conciliar ahora**, que busca coincidencias, de **Ejecutar ciclo**, que también importa datos y puede generar informes.

## Lectura de la referencia

La referencia visual de 1050 × 698 px muestra una barra vertical de unos 52 px, una cabecera de 46 px y una ficha lateral que ocupa aproximadamente el 31 % del ancho. La tabla tiene filas de unos 31 px, una cabecera gris y separadores finos. El contraste más alto corresponde al importe del movimiento seleccionado. La selección combina un gris ligeramente más claro con una marca de verificación en un círculo de color.

Las medidas de la referencia son aproximadas. Para BankBot usa las dimensiones de las tablas siguientes. El texto y los controles dejan espacio para nombres de contrapartes, RUC, referencias bancarias e importes largos.

## Color

El diseño objetivo usa un tema oscuro fijo. Define las variables compartidas en `theme.css` al separar los estilos de [app.css](src/bankbot/api/static/app.css). Los campos de fecha y los menús nativos usan `color-scheme: dark`.

| Variable | Color | Uso |
| --- | --- | --- |
| `--bg` | `#0E0E0F` | Fondo de trabajo |
| `--panel` | `#131314` | Tablas, métricas y formularios laterales |
| `--field` | `#1B1B1D` | Entradas, selectores y botones secundarios |
| `--hover` | `#222224` | Fila o control bajo el puntero |
| `--selected` | `#29292C` | Movimiento o trabajo seleccionado |
| `--line` | `#262628` | Divisiones entre zonas y filas |
| `--edge` | `#343437` | Bordes de botones y menús |
| `--text` | `#F4F4F5` | Texto principal, cantidades e iconos activos |
| `--muted` | `#A4A4AA` | Fechas, etiquetas secundarias y cabeceras de tabla |
| `--accent` | `#C4B5FD` | Foco, enlaces y campos editados |
| `--blue` | `#66ABE0` | En curso e información |
| `--ok` | `#65C59C` | Conciliado o completado |
| `--warning` | `#E5A26B` | Pendiente, en cola o ciclo parcial |
| `--error` | `#F18B91` | Error, rechazo o fallo |

Usa un punto de 7 px junto al texto de cada estado. Mantén las cantidades en blanco cuando la moneda o el signo no indiquen el resultado de una operación. El botón principal usa un fondo blanco suave con texto oscuro. El degradado rosa, lavanda y celeste se reserva para la selección y el pequeño icono de archivo.

## Tipografía

Usa [Inter variable](https://fontsource.org/fonts/inter) en su subconjunto latino y cifras monoespaciadas en el detalle. Al incorporar la fuente, distribuye el archivo WOFF2 y la licencia SIL OFL 1.1 junto con los recursos estáticos de BankBot. Usa `system-ui` y `sans-serif` como alternativas locales. Aplica `font-variant-numeric: tabular-nums` a los importes de las tablas.

| Elemento | Tamaño | Peso | Tratamiento |
| --- | ---: | ---: | --- |
| Título de vista | 19 px | 560 | Espaciado de letras de −0,55 px |
| Título de panel lateral | 17 px | 560 | Separador inferior de 1 px |
| Sección | 14 px | 560 | Mayúscula inicial |
| Cuerpo y tabla | 12,5–13 px | 400–460 | Interlineado de 1,5 |
| Etiqueta y estado | 12 px | 450–500 | Texto breve y legible |
| Importe y cifras principales | 25 px | 650–700 | `--mono`, moneda visible y dos decimales para importes |

## Distribución y formas

| Componente | Implementación |
| --- | --- |
| Navegación | Barra de 90 px con etiquetas visibles, iconos SVG de 18 px y trazo de 1,65. La vista activa se identifica con fondo gris, icono lavanda y `aria-current`. El usuario y la salida quedan al pie. |
| Cabecera | Altura mínima de 56 px. Búsqueda a la izquierda y acciones de la vista a la derecha. |
| Área central | Márgenes de `clamp(18px, 2vw, 32px)`. Separación de 14 a 18 px entre bloques del resumen. Líneas de 1 px delimitan la información. |
| Tabla de revisión | Radio exterior de 11 px y filas de 40 px. Glosa o contraparte a la izquierda, importes a la derecha y estado con punto y texto. |
| Detalle | Ancho de `clamp(324px, 31vw, 470px)`. Fecha, cuenta, operación, glosa, importe, partidas y extracto de origen. Agrupa los campos desplegables y muestra las incidencias y el historial junto al identificador seleccionado. |
| Controles | Radio de 7 px, altura mínima de 34 px y separación de 6–10 px. El foco de teclado se distingue con un contorno lavanda. |
| Formularios de administración | Panel lateral derecho de hasta 440 px con fondo atenuado. La carga usa una zona de borde discontinuo. Las acciones se agrupan al final. |

## Interacción y adaptación

- En Administración, `Ctrl K` o `⌘ K` enfoca la búsqueda de secciones. Las flechas recorren los resultados, Intro abre uno y Escape cierra la lista. Al cerrar un formulario lateral, devuelve el foco al control que lo abrió.
- En Revisión, la búsqueda filtra la pestaña activa. La fila elegida muestra una marca, un fondo diferenciado y un botón con `aria-pressed`. Al volver de la vista previa del extracto conserva la selección y el desplazamiento.
- Mientras se actualizan los datos, indica «Actualizando…» sin mover las filas. Cuando aún no se haya importado un extracto, ofrece **Cargar extracto**. Si un filtro deja la lista vacía, ofrece **Limpiar filtros**. Si no hay propuestas pendientes, indica que la bandeja está al día.
- Muestra las acciones según los permisos efectivos y valida cada operación en el servidor. Al fallar un formulario, conserva los datos editables y sitúa el mensaje junto al campo correspondiente. Evita mostrar credenciales, cadenas de conexión o respuestas técnicas sin depurar.

| Ancho disponible | Adaptación |
| --- | --- |
| Desde 1180 px | Ajusta el gráfico, las filas y el espaciado del resumen a la altura disponible. |
| Hasta 960 px | Los indicadores pasan debajo de la actividad y el detalle del movimiento debajo de la tabla. |
| Hasta 900 px | Cada fila administrativa muestra etiquetas visibles y las acciones al final. |
| Hasta 760 px | La navegación pasa arriba con etiquetas y controles principales de al menos 40 px de alto. |
| Hasta 650 px | Resumen en una columna y navegación en tres columnas. |
| Hasta 580 px | La bandeja presenta la contraparte y el importe sobre la referencia y el estado. |

En pantallas de menos de 950 px de alto, los grupos de campos empiezan cerrados. Mantén visibles las acciones al desplegar un grupo y permite desplazar los datos dentro de la ficha.

## Dónde hacer cambios

Los enlaces de esta tabla apuntan a archivos que ya existen en BankBot.

| Archivo actual | Responsabilidad |
| --- | --- |
| [app.py](src/bankbot/api/app.py) | Rutas web y API, autenticación de peticiones y cabeceras de seguridad |
| [login.html](src/bankbot/api/templates/login.html) y [login.js](src/bankbot/api/static/login.js) | Inicio de sesión y mensajes de error |
| [review.html](src/bankbot/api/templates/review.html) y [review.js](src/bankbot/api/static/review.js) | Pestañas, tablas, acciones de conciliación e informe mensual |
| [app.css](src/bankbot/api/static/app.css) | Estilos actuales de acceso y revisión |
| [jobs.py](src/bankbot/application/jobs.py) y [scheduler.py](src/bankbot/application/scheduler.py) | Estados de los trabajos y comportamiento del programador |

Al implementar `/admin`, comparte la navegación mediante `templates/_shell.html` y los estilos comunes mediante `static/theme.css`. Reserva `templates/admin.html`, `static/admin.css` y `static/admin.js` para el panel. Estas rutas propuestas son relativas a `src/bankbot/api/`.

## Comprobación visual

Para revisar una modificación, comprueba estas ventanas en píxeles CSS.

| Formato | Resoluciones |
| --- | --- |
| 16:9 | 1280×720, 1366×768, 1600×900, 1920×1080, 2560×1440 |
| 16:10 | 1280×800, 1440×900, 1680×1050, 1920×1200, 2560×1600 |
| Otros anchos | 1050 px de referencia y móviles de 390 y 320 px |

Con cinco trabajos recientes, comprueba que el resumen y Servicios caben en las ventanas panorámicas al 100 % de zoom. Redimensiona con una sección desplegada y verifica que puedes acceder a todos los campos y acciones de la ficha. Comprueba el foco con teclado, un nombre de contraparte largo, una búsqueda vacía, un error de formulario y la vista previa de un extracto ficticio. Mantén los estilos y las fuentes en el mismo origen para respetar la política de seguridad del panel.
