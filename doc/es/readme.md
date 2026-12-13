# Cloud Uploader

Sube cualquier archivo a la nube y comparte su enlace de descarga, todo desde el teclado. Los servidores anónimos no piden cuenta ni clave de API. Y si prefieres un enlace permanente, puedes usar tu propia cuenta de Dropbox.

## Uso

Todo comienza con un solo atajo: **NVDA+alt+o**. Se abre un menú con estas opciones:

- **Subir un archivo** — pega la ruta de un archivo, la ruta de una carpeta o un enlace de YouTube en el cuadro, o presiona Examinar para elegir un archivo; también puedes presionar Ctrl+V en el cuadro para pegar un archivo que copiaste en el Explorador; nada se llena automáticamente; un enlace de YouTube pegado descarga solo su audio directamente, y luego selecciona el servidor y el tiempo de expiración.
- **Grabar** — graba un clip nuevo (micrófono, audio de la computadora, o ambos) y luego selecciona servidor y expiración.
- **Grabación en segundo plano** — inicia una grabación sin abrir ninguna ventana (usa tu fuente y dispositivos predeterminados). Presiona NVDA+alt+o de nuevo para detenerla; se abrirá el cuadro de grabación habitual, donde podrás escuchar, editar y subir.
- **Historial** — consulta todo lo que has subido. Enter muestra las opciones: Copiar enlace, Abrir en el navegador, Quitar enlace del historial; Control+C copia el enlace directamente; la tecla Suprimir también quita un enlace. Quitar un enlace siempre pregunta primero: en los servidores normales pide confirmación, y el archivo seguirá en el servidor hasta que expire; en los enlaces de Dropbox pregunta si quieres borrar el archivo de Dropbox o solo quitar el enlace del historial. Solo las subidas a Dropbox se pueden eliminar del servidor: para esas, las opciones también tienen "Eliminar de Dropbox", que elimina el archivo de tu Dropbox y el enlace deja de funcionar. Los demás servidores no dejan que Cloud Uploader elimine tu archivo, así que se queda en su servidor hasta que venza o ellos lo eliminen. Los enlaces vencidos se quitan automáticamente de la lista.

Una vez abierto el menú, puedes ir directo a cualquier opción con su letra subrayada (S, G, P, H), igual que en cualquier otro menú de Windows. Escape lo cierra sin hacer nada.

Solo NVDA+alt+o viene asignado de forma predeterminada, para evitar conflictos con los comandos de NVDA o de otros complementos. Sin embargo, cada opción del menú también puede asignarse como atajo independiente desde el cuadro de diálogo de gestos de entrada de NVDA (NVDA+N → Preferencias → Gestos de entrada → Cloud Uploader), incluyendo "Grabar" por sí solo, para ir directo a grabar sin pasar por el menú.

También puedes ocultar "Grabar," "Grabación en segundo plano" o "Historial" del menú, de forma individual, desde Configuración — útil si ya le asignaste su propio atajo a alguno y no lo necesitas en el menú, o simplemente no lo usas. Si ocultas los tres, NVDA+alt+o deja de abrir el menú y te lleva directamente a elegir un archivo.

### Enlaces de YouTube

Cuando eliges "Subir un archivo", se abre un cuadro. Pega la ruta de un archivo, la ruta de una carpeta o un enlace de YouTube en él, o presiona Examinar para elegir un archivo. Si copiaste un archivo en el Explorador, presiona Ctrl+V en el cuadro para pegar su ruta; nada se llena automáticamente. Un enlace de YouTube pegado descarga solo el audio directamente, sin pasar nunca por el selector de archivos, y luego lo sube como cualquier otro archivo. El selector de archivos solo sirve para buscar un archivo. De forma predeterminada, convierte el audio a MP3 con ffmpeg primero; puedes desactivar eso en Configuración ("Convertir el audio de YouTube a MP3"), y entonces el audio se sube exactamente como se descargó, normalmente Opus en un archivo .webm, y no se necesita ffmpeg para nada. Los archivos descargados se guardan en Music/CloudUploader/downloads, separados de tus grabaciones de micrófono. La primera vez que lo hagas, te preguntará antes de descargar yt-dlp, una herramienta pequeña y gratuita que hace la descarga, desde GitHub; yt-dlp se mantiene separado del complemento para que pueda actualizarse solo cada vez que los cambios de YouTube lo dejen obsoleto. También puedes buscar actualizaciones de yt-dlp desde Configuración. Descargar de YouTube va en contra de los términos de servicio de YouTube, y algunos videos (por ejemplo, los restringidos por edad) no se pueden descargar. En Windows 7, el complemento usa una versión no oficial de yt-dlp para Windows 7, mantenida al día para Windows antiguos, y QuickJS, una herramienta pequeña adicional que se descarga de GitHub y se configura la primera vez que pegas un enlace de YouTube; juntas funcionan con el YouTube actual. Si no se puede descargar esa versión, usa yt-dlp 2024.09.27, la versión oficial más reciente que aún funciona en Windows 7, que es antigua y puede fallar con videos que sí descarga la versión más reciente de yt-dlp.

### ffmpeg

ffmpeg es la herramienta gratuita que Cloud Uploader usa para codificar grabaciones a MP3 o FLAC y para convertir audio de YouTube a MP3. Si no está instalado, Cloud Uploader te ofrecerá descargarlo por ti (unos 120 MB, de gyan.dev) cuando lo necesites, o puedes descargarlo desde Configuración, donde también puedes ver qué versión está instalada, una vez que se haya revisado. Si dices que no a la descarga, el audio de YouTube se descarga igualmente en su formato original (normalmente Opus) y se sube así, aunque la casilla «Convertir el audio de YouTube a MP3» esté marcada.

### Grabación

Puedes capturar el micrófono, el audio de la computadora, o ambos a la vez, con vista previa, deshacer/rehacer, eliminación de silencios, reducción de ruido, normalización de volumen y, si grabas ambas fuentes, controles de volumen independientes para cada una. Antes de subirse, la grabación se codifica a MP3, WAV o FLAC (mediante ffmpeg), según tu configuración.

## Servidores de subida

Los archivos se suben de forma anónima al servidor que elijas:

| Servidor | Tipo de enlace | Retención |
|---|---|---|
| Litterbox (catbox.moe) | Descarga directa | de 1 hora a 3 días, tú decides |
| Gofile | Página de descarga | ~10 días |
| Catbox (catbox.moe) | Descarga directa | Permanente |
| Filebin | Página de descarga | ~6 días |
| Uguu | Descarga directa | ~48 horas |
| Buzzheavier | Página de descarga (no es enlace directo) | 15 días, +3 días por descarga, hasta 45 |
| x0.at | Descarga directa | de 3 a 100 días, según el tamaño |
| temp.sh | Página de descarga (no es enlace directo) | 3 días |
| tmpfile.link | Descarga directa | 7 días |
| Dropbox (tu propia cuenta) | Descarga directa | Permanente, hasta que lo elimines |

## Términos de servicio y uso aceptable

**Cada uno de estos servidores es un servicio gratuito e independiente, no algo administrado por este complemento.** Cada uno tiene sus propias reglas sobre el tamaño de archivo permitido, el contenido aceptado y qué ocurre si se incumplen esas reglas. Cloud Uploader no revisa el contenido que subes ni hace cumplir estas reglas en tu nombre — es tu responsabilidad respetar los términos de cada servidor. Un resumen, vigente en 2026:

- **Litterbox / Catbox** (catbox.moe): Catbox limita los archivos a 200 MB; Litterbox (temporal) permite hasta 1 GB. Ninguno de los dos acepta archivos `.exe`, `.scr`, `.cpl`, `.doc*` ni `.jar`, y ambos prohíben material de abuso sexual infantil, malware, episodios completos de series o anime pirateados, y contenido con violencia gráfica extrema. El uso comercial requiere aprobación previa. Incumplir sus reglas resulta en la eliminación del archivo y **el bloqueo de tu dirección IP**.
- **Gofile**: no publican un límite oficial de tamaño por archivo, pero las cuentas gratuitas tienen un límite de tráfico (históricamente, alrededor de 100 GB al mes) y una limitación en la cantidad de solicitudes — superar estos límites puede generar errores o un **bloqueo temporal de IP**. Los archivos gratuitos suelen conservarse unos 10 días si no se descargan; el contenido que incumpla sus términos puede eliminarse y la cuenta puede quedar restringida.
- **Filebin**: no tiene un límite fijo por archivo, pero sí un límite total de almacenamiento, y dejará de aceptar subidas cuando se alcance. Las direcciones IP se registran para el manejo de abusos y **pueden compartirse con las autoridades si las autoridades lo solicitan**; las IPs que suban contenido malicioso son bloqueadas.
- **Uguu**: tamaño máximo de 128 MiB en su instancia oficial, con una expiración automática breve (de algunas horas a unos días). El malware está explícitamente prohibido. Las solicitudes de retiro por derechos de autor se gestionan a través de abuse@pomf.se.
- **Buzzheavier**: sin límite fijo de tamaño, y mantiene el nombre original de tu archivo. Los archivos gratuitos empiezan en 15 días y cada descarga suma 3 (hasta 45). El enlace que te da Cloud Uploader abre una página de descarga, que tiene el enlace directo. **x0.at**: tamaño máximo de 1 GiB, enlace directo, mantiene el nombre de tu archivo (limpiado) y lo conserva de 3 a 100 días según su tamaño. Ambos son servicios gratuitos e independientes con sus propias reglas contra el abuso; incumplirlas puede provocar que borren tus archivos y **bloqueen tu IP**. En ninguno de los dos puedes elegir cuánto tiempo se conserva el archivo.
- **temp.sh**: tamaño máximo de 4 GB; los archivos expiran a los 3 días. El enlace que te da Cloud Uploader abre una página de descarga, no un enlace directo. temp.sh no publica términos de servicio ni reglas de contenido.
- **tmpfile.link**: tamaño máximo de 100 MB; las subidas anónimas se eliminan a los 7 días. Prohibido el contenido ilegal, el material con derechos de autor que no tengas derecho a compartir, el malware, la información personal de otras personas sin su consentimiento, el material de abuso sexual infantil o de explotación, y el contenido destinado a acosar, amenazar o dañar a otros. Términos completos: https://tmpfile.link/terms
- **Dropbox**: el único servidor que usa tu propia cuenta. La primera vez que lo elijas, se abrirá tu navegador para que inicies sesión en Dropbox y permitas el acceso; después, las subidas van directamente a la carpeta Apps/CloudUploader NVDA de tu Dropbox y recibes un enlace de descarga directa permanente. Cloud Uploader solo puede ver esa carpeta de la aplicación, nada más de tu Dropbox. Los archivos ocupan espacio de tu Dropbox y cualquiera que tenga el enlace puede descargar el archivo, así que elimínalo de Dropbox cuando ya no quieras compartirlo; puedes hacerlo desde el propio complemento, en el Historial o justo después de subirlo, con "Eliminar de Dropbox". Eso solo funciona con Dropbox: los demás servidores no dejan que Cloud Uploader elimine tu archivo, así que se queda en su servidor hasta que venza o ellos lo eliminen. Puedes desconectar Dropbox cuando quieras en Ajustes. Dropbox es completamente opcional: no necesitas una cuenta de Dropbox ni vincular nada para que Cloud Uploader funcione; los demás servidores no necesitan cuenta. No necesitas tener la app de Dropbox instalada ni abierta en tu computadora. CloudUploader se comunica directamente con Dropbox, y tus archivos quedan en la carpeta Apps/CloudUploader NVDA de tu cuenta. Una subida a Dropbox no es anónima: el archivo se guarda en tu propia cuenta de Dropbox. Los lugares de Dropbox pueden ser limitados: no necesariamente, pero en algún momento las cuentas nuevas podrían no poder vincularse hasta que haya más lugares disponibles. Los demás servidores no se ven afectados por esto.

**En resumen:** sube únicamente contenido razonable, legal y de un tamaño adecuado, y no dependas de ninguno de estos servidores para nada sensible, permanente o de gran volumen. Si un servidor bloquea tu IP por incumplir sus términos, ese bloqueo lo aplica el propio servidor — Cloud Uploader no tiene forma de apelarlo ni de evitarlo en tu nombre.

La primera vez que inicies NVDA después de instalar este complemento, aparecerá un resumen de este aviso en un cuadro de diálogo. Deberás marcar "He leído y entiendo lo anterior" antes de que el botón Aceptar esté disponible. Elegir Rechazar, o cerrar el cuadro con Escape, no registra la aceptación, por lo que el aviso volverá a aparecer la próxima vez que inicies NVDA. Una vez aceptado, no volverá a mostrarse, salvo que el contenido de este aviso cambie de manera significativa en una versión futura; las actualizaciones habituales (nuevas funciones, corrección de errores) no lo hacen reaparecer.

## Configuración

Disponible en NVDA+control+g → Cloud Uploader: servidor predeterminado, copia automática del enlace al subir, tamaño del historial, descargas de YouTube (la versión de yt-dlp, que se revisa cuando hace falta, con un botón para buscar actualizaciones; una casilla para convertir el audio de YouTube a MP3; una casilla para conservar el audio de YouTube descargado después de subirlo (activada por defecto: si la desactivas, el archivo se elimina cuando la subida termina bien, o si cancelas o cierras antes de subirlo); en Windows 7 también la versión de QuickJS, que se revisa cuando hace falta, con un botón para configurarla), opciones de grabación (formato, calidad, dispositivo, canales, inicio automático de grabación, ruta de ffmpeg, con un botón para descargar ffmpeg), qué elementos aparecen en el menú de NVDA+alt+o, y un botón "Ver registro de depuración" que muestra las entradas de registro propias de Cloud Uploader — útil para solucionar problemas o reportar un error, sin tener que buscar en todo el registro de NVDA.

## Notas

- Solo puede realizarse una subida a la vez.
- Subir archivos, consultar el historial y grabar en segundo plano permanecen deshabilitados hasta que aceptes el aviso de términos de servicio mencionado arriba. Si lo cierras sin aceptar, reinicia NVDA para que vuelva a aparecer.
- Todos los atajos pueden reasignarse desde el cuadro de diálogo de gestos de entrada de NVDA (NVDA+N → Preferencias → Gestos de entrada → Cloud Uploader).

## Apoyo

Si Cloud Uploader te ha sido útil, encontrarás un botón de "Donar para apoyar el desarrollo"
en Configuración, o puedes visitar directamente
[ko-fi.com/naday](https://ko-fi.com/naday).

## Contacto

Preguntas, reportes de errores o sugerencias de funciones: dianarl0206@gmail.com
