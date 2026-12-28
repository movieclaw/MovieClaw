<p align="center">
  <img src="docs/images/banner.en.jpg" width="900" alt="MovieClaw: el servidor multimedia con IA de nueva generación">
</p>

<p align="center">
  Un solo servidor reemplaza todo tu stack multimedia.<br>
  Una aplicación web más aplicaciones nativas para teléfono, TV y Mac, con un agente de IA que de verdad resuelve las cosas.<br>
  Todo permanece en tu propio hardware. Gratis para uso personal y doméstico.
</p>

<p align="center">
  <a href="README.md">English</a> | <a href="README.zh-CN.md">简体中文</a> | <a href="README.de.md">Deutsch</a> | <b>Español</b>
</p>

<p align="center">
  <a href="#inicio-rápido">Inicio rápido</a> ·
  <a href="https://demo.movieclaw.io">Demo en vivo</a> ·
  <a href="https://movieclaw.io/en/download">Descargar</a> ·
  <a href="#mcplay-ios-beta">MCPlay para iOS · Beta pública</a> ·
  <a href="#solo-pídelo-movieclaw-se-encarga-del-resto">Agente de IA</a> ·
  <a href="#límites">Límites</a> ·
  <a href="#contrólalo-desde-cualquier-lugar">CLI</a> ·
  <a href="https://movieclaw.io/en/docs">Documentación</a> ·
  <a href="docs/design/">Documentos de diseño</a> ·
  <a href="#comunidad">Comunidad</a> ·
  <a href="https://github.com/movieclaw/movieclaw/issues">Comentarios</a>
</p>

<p align="center">
  <a href="https://github.com/movieclaw/movieclaw/releases"><img alt="Release" src="https://img.shields.io/github/v/release/movieclaw/movieclaw?label=release"></a>
  <a href="https://hub.docker.com/r/movieclaw/movieclaw"><img alt="Docker Pulls" src="https://img.shields.io/docker/pulls/movieclaw/movieclaw"></a>
  <a href="https://hub.docker.com/r/movieclaw/movieclaw/tags"><img alt="Versión de la imagen" src="https://img.shields.io/docker/v/movieclaw/movieclaw/latest?label=docker%20image"></a>
  <img alt="Último commit" src="https://img.shields.io/github/last-commit/movieclaw/movieclaw">
  <a href="LICENSE"><img alt="Licencia" src="https://img.shields.io/github/license/movieclaw/movieclaw"></a>
  <a href="https://t.me/movieclawio"><img alt="Telegram" src="https://img.shields.io/badge/Telegram-%40movieclawio-26A5E4?logo=telegram&logoColor=white"></a>
</p>

<a id="mcplay-ios-beta"></a>

<p align="center">
  <a href="https://testflight.apple.com/join/8rmdTjb5"><img alt="MCPlay para iOS · beta pública · Entrar en TestFlight" src="https://img.shields.io/badge/MCPlay_iOS_Beta_p%C3%BAblica-Entrar_en_TestFlight-black?style=for-the-badge&logo=apple&logoColor=white"></a>
</p>

<p align="center">
  <b>MCPlay para iPhone y iPad ya está en beta pública</b> y es gratis participar.<br>
  Abre el <a href="https://testflight.apple.com/join/8rmdTjb5">enlace público de TestFlight</a> en tu iPhone o iPad, pulsa «Aceptar» e instala la app: no hace falta código de invitación.<br>
  Después, introduce la dirección de tu servidor MovieClaw y empieza a ver.<br>
  <sub>Se instala a través de TestFlight. Requiere iOS 26 / iPadOS 26 o posterior. La versión para el App Store está en camino.</sub>
</p>

<p align="center">
  <img src="docs/images/subscriptions.jpg" width="900" alt="La página de suscripciones de la aplicación web de MovieClaw: títulos recién añadidos en el carrusel y «Just Added» debajo">
</p>

<p align="center">
  ¿Quieres echar un vistazo primero? Abre la <a href="https://demo.movieclaw.io">demo en vivo</a>: en la página para iniciar sesión tienes cuatro cuentas de demostración listas a un clic.
  Es de solo lectura y se restablece cada día. (La interfaz y los registros están actualmente en chino.)
</p>

> **Nota sobre la traducción:** La **interfaz web**, los **mensajes del servidor y notificaciones en segundo plano** y
> las **aplicaciones nativas** (iPhone, iPad, Mac, Apple TV, Android, Android TV, escritorio Windows, extensión del
> navegador y transcodificador remoto) están disponibles en español (en la web puedes cambiarlo en
> **Ajustes → Apariencia e idioma**; las aplicaciones nativas siguen el idioma del sistema de forma predeterminada).
> Actualmente solo el cliente de HarmonyOS, la CLI (`mclaw`) y los registros internos del servidor permanecen en chino.
>
> En caso de duda, prevalece el [README en inglés](README.md).

## Una sola instalación. No necesitas más.

Antes hacían falta seis o siete servicios, seis o siete configuraciones y bastante esfuerzo para que
todos se pusieran de acuerdo sobre la misma biblioteca. Ahora basta con MovieClaw:

| Tarea | El stack habitual | MovieClaw |
| --- | --- | --- |
| Reproducción, muro de pósteres, progreso de visualización | Jellyfin / Emby / Plex | Integrado |
| Discos Blu-ray / BDMV y 4K HDR en un iPhone | Un reproductor de terceros como Infuse | Aplicación nativa propia, e Infuse sigue pudiendo conectarse |
| Metadatos | Lo que traiga el servidor, más tinyMediaManager para los casos difíciles | Integrado, con TMDB y Douban como doble fuente |
| Suscripciones y descargas automáticas | Sonarr + Radarr | Integrado |
| Indexadores y trackers | Prowlarr / Jackett | Integrado |
| Subtítulos | Bazarr | Integrado, con conversión de PGS a SRT y traducción con IA cuando no existen |
| Peticiones y permisos para la familia | Overseerr / Jellyseerr | Gestión de miembros integrada |
| Controlar todo lo anterior con una sola frase | Nada ofrece esto | Agente de IA integrado, y también se pueden conectar agentes externos |
| Total | 6 contenedores, 6 configuraciones | 1 contenedor, 1 directorio `data` |

Tenerlo todo en uno implica compromisos, y los explicamos con transparencia en [Límites](#límites).

## Aplicaciones nativas con una reproducción a la altura de Infuse

Mira tus contenidos directamente en el navegador o en las aplicaciones nativas para teléfono, TV y Mac.
iPhone, Apple TV y Mac comparten un motor de reproducción propio: FFmpeg desempaqueta, Apple reproduce.

<p align="center">
  <img src="docs/images/player.jpg" width="900" alt="Reproducción horizontal en iPhone: controles Liquid Glass, pistas de audio y subtítulos, AirPlay y velocidad de descarga en tiempo real">
  <br>
  <sub>Fotograma del tráiler público de «Avatar: Fire and Ash», mostrado únicamente para demostrar la reproducción. Todos los derechos pertenecen a sus respectivos titulares. Los titulares de derechos pueden escribir a service@movieclaw.io para solicitar su retirada.</sub>
</p>

- Dolby Vision y Dolby Atmos; 4K HDR y copias de disco Blu-ray / BDMV en reproducción directa.
- Decodificación por hardware primero, decodificación por software como respaldo y transcodificación solo como último recurso.
- El 4K por red móvil arranca en uno o dos segundos; cuando tu conexión no da abasto con la tasa de bits, te sugiere bajar un nivel de calidad.
- El progreso se sincroniza entre la aplicación web, las aplicaciones nativas e Infuse para seguir viendo justo donde lo dejaste.
- **Clips**: desliza en vertical por momentos destacados extraídos de tus propias películas y series.

**Descargar las aplicaciones**: las aplicaciones para iPhone, Android, Apple TV, Android TV y Mac están en la
[página de descargas](https://movieclaw.io/en/download), con versiones, requisitos del sistema y pasos de
instalación para cada una. **MCPlay para iPhone y iPad ya está disponible en beta pública**: abre el
[enlace público de TestFlight](https://testflight.apple.com/join/8rmdTjb5) en tu iPhone o iPad, acepta la invitación en TestFlight e instala la app. Es gratis, no necesita código de invitación y requiere iOS 26 / iPadOS 26 o posterior. La versión para el App Store está en preparación; esta página se actualizará cuando salga. ¿Prefieres no usar TestFlight? Descarga
`MovieClaw-iOS-unsigned.ipa` desde [Releases](https://github.com/movieclaw/movieclaw/releases) e instálala
mediante AltStore, SideStore o Sideloadly con tu propio Apple ID (las compilaciones instaladas
por esta vía no reciben notificaciones push). Los trackers y descargadores se configuran en la aplicación web.

¿Quieres recibir un correo cuando salga una nueva aplicación o se publique una nueva versión?
[Suscríbete a las novedades](https://movieclaw.io/en/download#updates) en el sitio web: inicia sesión, elige
una dirección de correo y cancela cuando quieras.

La aplicación web tiene estética Liquid Glass: la barra lateral, los campos de entrada y los botones flotantes
refractan la imagen de fondo que elijas, con un toque de aberración cromática en los bordes. Cambia el fondo en
**Ajustes → Apariencia e idioma** y se mantendrá igual en cada dispositivo conectado a la misma instancia.


El desarrollo del cliente para Windows está disponible en [`apps/desktop`](apps/desktop/README.md), basado en Tauri/WebView2 con mpv integrado. Consulta allí los requisitos de compilación, empaquetado y validación antes de distribuir una versión para Windows.

## Solo pídelo. MovieClaw se encarga del resto.

MovieClaw integra un agente de IA autónomo y de propósito general dentro de tu servidor multimedia.
Organizar tu biblioteca, generar subtítulos o atender esas peticiones puntuales tan particulares:
solo tienes que pedirlo.

- «¿Alguna idea para ver algo ligero con los niños esta noche?» Busca en tu biblioteca, elige tres títulos por duración y valoración, y te los muestra como tarjetas con póster.
- «Elephants Dream no tiene subtítulos en español. ¿Puedes hacerlos?» Busca subtítulos en otro idioma, los traduce respetando el tono de la película, sincroniza los tiempos y guarda un archivo SRT junto al vídeo.
- «Si algún día sale Charge en 4K, cámbiamela por esa versión.» Configura una regla de mejora de calidad. Cuando aparece una versión mejor, la descarga y la sustituye, enviando antes el archivo anterior a la papelera.
- «¿Quién ha visto más contenido esta semana?» Consulta el historial de reproducción de la semana y calcula el total por miembro de la familia.

También puedes hablarle desde WeChat, por texto o por voz; Telegram y Discord funcionan igual, y los grupos de
Feishu pueden conectarse como canal solo de notificaciones. Siempre te pide confirmación antes de eliminar nada,
y cada herramienta que invoca queda a la vista. Las reglas se detallan en [Límites](#límites).

El agente necesita un LLM conectado en **Ajustes → Proveedores de IA** (sirve cualquier endpoint compatible con
OpenAI). Si prefieres omitirlo, todo lo demás sigue funcionando. Puedes enseñarle «skills» en Markdown plano:
coloca un directorio con un `SKILL.md` dentro de `data/agent-skills/` (un campo `description` en el frontmatter,
instrucciones en el cuerpo y scripts opcionales) y el agente lo cargará por su cuenta cada vez que coincida con
una tarea en una sesión web. Los cambios surten efecto al instante, sin reiniciar. Si un skill tiene el mismo
nombre que uno integrado, lo reemplaza (y queda registrado en el log). Más detalles en
[`docs/design/agent-skills.md`](docs/design/agent-skills.md).

### Análisis rápido y preciso de nombres de versiones

Los nombres de las versiones no se adivinan con expresiones regulares. Un pequeño modelo NER, destilado a partir de
un modelo de lenguaje grande, analiza cada nombre en unos 3 ms en una CPU normal, separando resolución, fuente,
códec, subtítulos, pista de audio y grupo en campos independientes:

```text
三体.Three-Body.2023.S01E05.2160p.WEB-DL.H265.AAC.国语中字-OurTV
↓
Serie · Temporada 1, episodio 5 · 2160p · H.265 · WEB-DL · AAC
Subtítulos: chino    Audio: mandarín    Grupo: OurTV
```

Incluso abreviaturas como «国语中字» (audio en mandarín, subtítulos en chino), habituales únicamente en trackers
chinos, se separan limpiamente en sus respectivos campos de subtítulos y audio. Cuando no está seguro, no adivina:
los elementos ambiguos pasan a una cola de *identificación pendiente* con una explicación clara («3 coincidencias
igual de plausibles; no elijo por ti»), y una sola confirmación resuelve todo el grupo.

### Cualquier agente puede usar todas las funciones

<p align="center">
  <img src="docs/images/agent.en.jpg" width="900" alt="Arquitectura: tú usas las aplicaciones web e iOS, mientras agentes como ChatGPT, Claude y Cursor usan MCP o la CLI mclaw, todo a través de una API compartida para suscripciones, mejoras de calidad, descargas, organización, identificación, subtítulos, miembros y estadísticas">
</p>

Todas las funciones están disponibles mediante la CLI `mclaw` y MCP. Conecta ChatGPT, Claude, WorkBuddy, Cursor o
Claude Code y podrán crear suscripciones, ejecutar mejoras de calidad y organizar tu biblioteca: cualquier cosa que
puedas hacer en la aplicación web. El árbol de comandos se genera directamente a partir de la API del servidor, así
que cuando llega una función nueva al backend, todos los agentes pueden usarla al instante.

- **MCP bajo tus propias reglas**: crea un endpoint MCP y elige exactamente qué permisos tiene. Cada endpoint recibe su propio token, revocable en cualquier momento.
- **La CLI funciona en cualquier parte**: un único binario estático. Consulta [Contrólalo desde cualquier lugar](#contrólalo-desde-cualquier-lugar).
- **Tus propios modelos**: conecta OpenAI, cualquier proveedor compatible con OpenAI o tu propio vLLM.

### Un solo flujo, de la suscripción a la biblioteca

Crea una suscripción para una serie para seguir nuevos episodios y todo lo que viene después (buscar, descargar,
identificar, obtener metadatos, añadir a la biblioteca y enviar la notificación) se ejecuta solo. Se acabó mantener
ajustes sincronizados entre media docena de servicios.

- Mejoras de calidad: define como regla la calidad objetivo y MovieClaw irá sustituyendo las versiones por otras mejores a medida que aparezcan. Los archivos reemplazados pasan a una cola de papelera con eliminación diferida; y si prefieres conservar tanto el REMUX 1080p *como* la versión 4K, activa las versiones en paralelo.
- Comprobación de estado: simula en seco cada eslabón de la cadena (trackers, descargador, biblioteca) para detectar de un vistazo dónde se atascaría.
- ¿Acabas de entrar en un tracker privado y necesitas cuidar tu ratio? Activa la protección del sitio: las suscripciones evitarán ese tracker mientras que la búsqueda manual seguirá disponible, para que puedas hacer impulso de ratio antes de abrirlo a las descargas automáticas.

## Así debería sentirse una biblioteca multimedia personal

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/images/scene-1.jpg" alt="«Seguir viendo» en la aplicación web y la misma película en el iPhone lista para reanudarse en el minuto 10:44">
      <p><b>8:30, en el tren</b>: retoma en el teléfono la película de anoche. En el navegador, en las aplicaciones nativas o en reproductores como Infuse, tu progreso viaja contigo.</p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/images/scene-2.jpg" alt="La pantalla de suscripciones en el iPhone, con «Coffee Run» recién añadido">
      <p><b>18:20, de camino a casa</b>: ¿salió un nuevo episodio? No tienes que hacer nada. Una vez creada la suscripción, las nuevas versiones se descargan, se importan a tu biblioteca y recibes un aviso por WeChat o Telegram.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/images/scene-3.en.jpg" alt="La pantalla de actividad en el iPhone con cuatro dispositivos reproduciendo, y los permisos de cada miembro debajo">
      <p><b>20:30, en el salón</b>: cada uno ve lo suyo. Todos tienen su propia cuenta, los niños solo ven dibujos animados acordes a su edad y nadie estorba a nadie.</p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/images/scene-4.en.jpg" alt="Pidiéndole a MovieClaw en una aplicación de chat que elija unos dibujos animados y se suscriba (ilustración)">
      <p><b>23:10, en la cama</b>: pídelo por chat esta noche y míralo mañana. Encuentra el título y crea la suscripción; por la mañana ya está en tu muro de pósteres. <sub>(La ventana de chat es ilustrativa.)</sub></p>
    </td>
  </tr>
</table>

Las capturas proceden de la [demo en vivo](https://demo.movieclaw.io) pública y muestran películas abiertas
publicadas por la Blender Foundation y otros autores (CC BY).

## Los pequeños detalles, ya resueltos

### Biblioteca

- Abres la aplicación y te recibe un muro de pósteres. Sinopsis, valoraciones, reparto y fotogramas de cada episodio se guardan en local, así que puedes explorar toda la colección sin conexión.
- Nunca te obliga a renombrar nada: apúntalo a tus directorios actuales y trabajará con ellos tal como están. Dejar que MovieClaw se encargue de organizar tus archivos es opcional y viene desactivado por defecto.
- La obtención de metadatos es cuestión de gustos, por eso es configurable: idioma, ilustraciones, plantillas de nombres, archivos NFO y fotogramas de episodios, todo en **Ajustes → Metadatos y organización**. ¿No te convence el póster elegido automáticamente? Cámbialo y bloquéalo.
- Una biblioteca de tipo **«Otros»** aloja vídeos caseros y grabaciones: no identifica ni renombra nada, respeta cualquier archivo NFO adjunto y extrae las miniaturas del propio vídeo.
- Una biblioteca de tipo **«Fotos»** presenta tus imágenes en un mosaico agrupado por meses y ordenado según la fecha de captura EXIF. El muro carga únicamente miniaturas.

### Reproducción

- Añade la dirección del servidor en Infuse o VidHub y listo: ante reproductores de terceros, MovieClaw se comporta exactamente como un servidor Jellyfin y sincroniza de vuelta el progreso de visualización.
- También puedes reproducir directamente en el navegador. Reproducción directa siempre que sea posible; solo recurre a transcodificar los códecs que el navegador no soporta, avisándote antes del coste.
- ¿Tu servidor no tiene transcodificación por hardware? Delégasela a un Mac: el transcodificador remoto es una aplicación para la barra de menús en Apple Silicon que codifica mediante VideoToolbox.

### Familia y permisos

- Cada miembro tiene su propia cuenta, con controles individuales para decidir qué bibliotecas ve, si puede crear suscripciones y si puede descargar archivos directamente. El progreso para seguir viendo y los favoritos se mantienen por separado.

### Mantenimiento

- Las actualizaciones y reversiones son botones en la interfaz web. Las actualizaciones habituales descargan apenas unos pocos megabytes, una actualización fallida se revierte sola y tus datos nunca se tocan.
- Los mensajes de error están escritos para personas, pensando en quien despliega servicios pero no programa. (Los registros internos del servidor están actualmente en chino.)

### Plugins

- El núcleo se mantiene general; las configuraciones particulares viven como plugins. Canales de mensajería, descargadores, enlaces directos a almacenamiento en la nube y mucho más están en el repositorio
  [movieclaw-plugins](https://github.com/movieclaw/movieclaw-plugins). Instálalos desde **Ajustes → Plugins → Mercado de plugins**; también puedes seguir subiendo un archivo `.mcplugin` a mano.
- ¿Quieres crear uno? Empieza por `example/GUIDE.md` en ese repositorio o pídele al asistente de IA que lo escriba por ti.

## Límites

### Lo que no hace

- Las descargas siguen a cargo de qBittorrent o Transmission: MovieClaw no reemplaza tu descargador.
- La transcodificación por hardware existe en tu máquina o no existe; MovieClaw no puede inventarla. Transcodificar por software consume mucha CPU, y la interfaz te lo advierte claramente antes de activarlo.
- El acceso remoto corre por tu cuenta (Tailscale, WireGuard, un proxy inverso). MovieClaw nunca interviene en tu tráfico de red.
- No incluye contenido multimedia de ningún tipo, jamás. Las cuentas de los trackers son tuyas; las configuraciones de sitios incluidas solo te ahorran tiempo de configuración inicial.

### Lo que sigue siendo tuyo

- Tus nombres de archivo y tu estructura de carpetas no se tocan a menos que actives explícitamente la opción de organizar, y puedes devolver la biblioteca a Jellyfin o Emby en cualquier momento.
- Todo el estado en tiempo de ejecución vive en un único directorio `data/`. Haz copia de seguridad de esa carpeta, borra el contenedor y no habrás perdido nada.
- Sin telemetría, sin conexiones ocultas a casa, sin cuenta en la nube. Tu historial de visualización nunca sale de tu máquina.

### Límites de seguridad del asistente de IA

Una biblioteca multimedia, un organizador de archivos y un asistente capaz de ejecutar comandos en un mismo producto:
el riesgo es real. La comunidad de autoalojamiento ya acumula historias de terror sobre organizadores automáticos que
arrasaron colecciones enteras («se borró todo, no quedó ni un archivo original»). Por eso aquí las restricciones se
imponen en el código, no pidiéndolo por favor en un prompt:

- Las credenciales nunca llegan a bash. El asistente maneja el producto exclusivamente mediante herramientas específicas; ningún token aparece en el entorno de ningún subproceso `bash`.
- Las operaciones delicadas exigen confirmación explícita. Eliminar elementos multimedia va aún más allá: el asistente debe listar primero los elementos exactos con un comando de solo lectura, mostrártelos y recibir tu «sí» explícito en esa misma conversación. Un genérico «limpia esto un poco» no cuenta como consentimiento.
- Eliminar significa enviar a una papelera con borrado diferido, no un `rm` instantáneo. Las copias que siguen sembrando no se tocan.
- Cada llamada a una herramienta es visible en la conversación y auditable después: si algo sale mal, puedes ver exactamente qué paso lo provocó.

## Inicio rápido

¿Tienes alguno de estos equipos? Entonces ya puedes empezar:

- **Un NAS**: Synology, QNAP, Unraid y otros, usando sus aplicaciones de Docker integradas.
- **Un Mac mini**: rinde de maravilla en Apple Silicon y además sirve como transcodificador.
- **Un mini PC, un equipo antiguo o un servidor en la nube**: Linux o Windows, x86 o ARM, todos con la misma imagen.

Un único requisito: Docker (el Container Manager integrado en Synology sirve; otras marcas de NAS cuentan con sus
propios paquetes de Docker). La imagen oficial
[`movieclaw/movieclaw`](https://hub.docker.com/r/movieclaw/movieclaw) lo ejecuta todo en un solo contenedor: sin
base de datos aparte, sin Redis y con una clave de TMDB ya integrada para que no tengas que solicitar nada. Una sola
etiqueta cubre tanto x86_64 como ARM64.

**Paso 1**: Crea una carpeta nueva, añade dentro un archivo `docker-compose.yml` y pega lo siguiente:

```yaml
services:
  movieclaw:
    image: movieclaw/movieclaw:latest
    container_name: movieclaw
    init: true
    ports:
      # A la izquierda va el puerto del host: si está ocupado, cambia el lado izquierdo
      # (p. ej. "8096:3000") y deja el lado derecho en 3000
      - "3000:3000"
      # Descubrimiento automático en LAN: las apps de MovieClaw y los reproductores
      # Jellyfin lo usan para encontrar el servidor. Coméntalo si Jellyfin o Emby ya
      # se ejecutan en este host; el conflicto de puertos impediría iniciar el contenedor
      - "7359:7359/udp"
    volumes:
      - ./data:/app/data              # Datos de ejecución: basta con respaldar esta carpeta
                                      # (incluye el archivo oculto .secret_key; asegúrate de que
                                      # tu herramienta de copia no omita archivos que empiezan por punto)
      - /volume1/media:/media         # ← cámbialo a tu directorio multimedia
      - /volume1/downloads:/downloads # ← cámbialo al directorio de guardado de tu descargador
      # ¿Varios discos multimedia o carpetas de descarga? Añade una línea por cada uno, sin límite:
      # - /volume2/movies:/movies
    environment:
      - TZ=Europe/Madrid              # ← cámbialo a tu zona horaria (p. ej. America/Mexico_City)
      # Para transcodificación por hardware con NVIDIA, activa estas dos líneas junto con
      # `runtime: nvidia` más abajo:
      # - NVIDIA_VISIBLE_DEVICES=all
      # - NVIDIA_DRIVER_CAPABILITIES=all
    # ¿Quieres transcodificación por hardware con una iGPU Intel o AMD? Ejecuta primero
    # `ls /dev/dri` en el host para confirmar que existe (los equipos ARM y los hosts solo
    # con CPU no suelen tenerlo). Si activas las dos líneas siguientes sin que exista, el
    # contenedor se recreará y fallará al arrancar con «no such file or directory».
    # devices:
    #   - /dev/dri:/dev/dri
    # ¿Usas una GPU dedicada NVIDIA? **No** pasa por /dev/dri: no montes esa ruta si no
    # tienes iGPU (el contenedor no arrancará). Instala primero NVIDIA Container Toolkit
    # en el host y luego activa esta línea:
    # runtime: nvidia
    # Ante la duda, déjalas comentadas: el registro del primer arranque te dirá claramente
    # si la decodificación por hardware está disponible y qué falta.
    restart: unless-stopped
```

**Paso 2**: Apunta las entradas de `volumes` a rutas reales de tu máquina. Solo hay una regla que recordar:
**a la izquierda de los dos puntos** va un directorio de tu máquina; **a la derecha de los dos puntos** va lo que
MovieClaw ve dentro del contenedor, y esa ruta de la derecha es la que escribirás después en la interfaz web.
No olvides montar el directorio donde guarda los archivos tu descargador; de lo contrario, MovieClaw no verá las
descargas completadas ni podrá importarlas a tu biblioteca.

> **El directorio de la izquierda debe existir previamente en la máquina.** Docker no da error si la ruta está mal:
> crea en silencio una carpeta vacía, el contenedor arranca sin quejarse, los registros parecen limpios y tu
> biblioteca aparece vacía. Si usas Synology, presta atención al número de volumen y a las mayúsculas
> (`/volume1` frente a `/volume2`, `media` frente a `Media`). Comprueba la ruta con `ls` antes de pegarla o
> verifícala en el administrador de archivos.

**Paso 3**: Desde esa misma carpeta, ponlo en marcha (si usas la interfaz gráfica de un NAS: Container Manager →
**Proyecto → Crear**, apuntando a esa carpeta):

```bash
docker compose up -d
```

El primer arranque tarda unos diez segundos en una máquina rápida y uno o dos minutos en un NAS más modesto.
Mientras tanto, la página mostrará «conectando con el servicio…»; es normal. Sabrás que está listo cuando
`docker logs movieclaw` muestre `前端反代 已就绪` («proxy inverso del frontend listo»). Si en cambio el comando
falla con `failed to bind host port 0.0.0.0:3000/tcp: address already in use`, el puerto 3000 ya está ocupado;
consulta las [Preguntas frecuentes](#preguntas-frecuentes).

**Paso 4**: Abre `http://<ip-del-host>:3000`, completa el asistente de configuración inicial para crear la cuenta de
administrador y después:

1. **Añade una biblioteca**: **Biblioteca → Añadir biblioteca**. La ruta raíz es la ruta **dentro del contenedor**,
   es decir, el lado derecho de los dos puntos del Paso 2: `/media` en el ejemplo anterior, **no** `/volume1/media`.
   El escaneo comienza al instante; los archivos existentes se identifican para obtener metadatos, y cualquier caso
   ambiguo queda esperando tu confirmación en *identificación pendiente*.
   Si introduces una ruta equivocada, la página seguirá diciendo «escaneando», pero terminará con 0 archivos y el
   resultado indicará «la ruta raíz no existe, omitida». Esa línea significa que la ruta no es correcta.
2. **Conecta tu descargador**: **Ajustes → Descargadores**, para qBittorrent o Transmission. Si el descargador y
   MovieClaw ven rutas distintas, configura aquí la asignación de rutas.
3. **Conecta tus trackers**: **Ajustes → Trackers**; pega las cookies o claves de API, o deja que la extensión del
   navegador las sincronice automáticamente.
4. Opcional: entra en **Ajustes → Proveedores de IA** para conectar un LLM (y elige luego un modelo predeterminado
   en **Ajustes → Preferencias de IA**) y activar el asistente; en **Ajustes → Importación automática** puedes añadir
   reglas del tipo «directorio de origen → biblioteca de destino» para que las descargas de cualquier fuente también se
   añadan a la biblioteca.

> ¿Solo quieres probarlo con un único comando?
> `docker run -d --name movieclaw --init -p 3000:3000 -p 7359:7359/udp --restart unless-stopped -e TZ=Europe/Madrid -v "$(pwd)/data:/app/data" -v /volume1/media:/media -v /volume1/downloads:/downloads movieclaw/movieclaw:latest`
> Las reglas de montaje son exactamente las mismas que arriba. `-p 7359:7359/udp` es para el descubrimiento automático en LAN; quítalo si Jellyfin o Emby ya se ejecutan en este host.

### Las actualizaciones diarias no requieren descargar la imagen

A partir de ahí, las actualizaciones cotidianas se hacen desde **Ajustes → Actualizaciones y mantenimiento**:
MovieClaw descarga desde GitHub Releases un paquete de artefactos de apenas unos megabytes (con espejos
configurables), lo aplica sobre el volumen `data` y el cambio se conserva aunque recrees el contenedor. Si una
actualización da problemas, puedes revertirla en esa misma página; y si falla de verdad al arrancar, se revierte
automáticamente por sí sola.

Solo necesitarás ejecutar `docker compose pull && docker compose up -d` cuando las notas de la versión indiquen
expresamente que hay cambios en dependencias del sistema y hace falta una nueva imagen, algo poco habitual.
(Cómo funciona por dentro: [in-app-update.md](docs/design/in-app-update.md).)

## Usa tu propio reproductor

MovieClaw implementa la API de reproducción de Jellyfin, de modo que los reproductores de terceros se conectan
**como si fuera un servidor Jellyfin**: basta con añadir la dirección. A continuación se detalla la compatibilidad
por cliente; «verificado en dispositivo» significa que se ha probado conectando y reproduciendo en hardware real:

| Cliente | Estado | Notas |
| --- | --- | --- |
| Reproductor web | Integrado | Reproducción directa primero; solo transcodifica lo que el navegador no puede manejar y te informa del coste antes de empezar |
| Infuse / VidHub | **Verificado en dispositivo** | Se conecta como servidor Jellyfin: exploración, reproducción directa y sincronización del progreso sin cambiar nada en el reproductor |
| Fileball / SenPlayer | Misma API | Usa la misma vía compatible con Jellyfin, aunque no se ha verificado individualmente en dispositivo |
| Aplicaciones oficiales de Emby / Jellyfin | No aplicable | Se conectan a sus propios servidores; MovieClaw puede notificar a una instancia de Emby o Jellyfin para que actualice su biblioteca tras importar |
| Descubrimiento automático en LAN | Sí | Requiere mapear `7359/udp`. En red puente (bridge) el contenedor no conoce la IP LAN del host: abre MovieClaw una vez en el navegador usando su IP LAN (p. ej. `http://192.168.1.10:3000`) para que la recuerde, o configúrala en **Ajustes → Red → Acceso externo** |
| Transcodificación remota por hardware | macOS Apple Silicon | Aplicación en la barra de menús que codifica mediante VideoToolbox (basta con un Mac mini siempre encendido). El protocolo es abierto para que otras plataformas puedan implementarlo |

Más detalles en [jellyfin-compat.md](docs/design/jellyfin-compat.md),
[web-player.md](docs/design/web-player.md) y
[remote-transcode.md](docs/design/remote-transcode.md).

## Contrólalo desde cualquier lugar

`mclaw`, el cliente de línea de comandos de MovieClaw, es un único binario estático: sin Python, sin Node, sin
gestores de paquetes. Instálalo en cualquier máquina y podrás manejar tu biblioteca desde allí: buscar títulos,
crear suscripciones, supervisar tareas u organizar archivos.

**En el propio servidor no hay que instalar nada**, la imagen ya lo incluye:

```sh
docker exec -it movieclaw mclaw status   # nombre del contenedor según tu archivo compose
```

**En cualquier otro equipo, basta un comando.** El instalador detecta por sí solo el sistema operativo y la
arquitectura (x86 y ARM, tanto en Linux como en macOS), verifica las sumas de comprobación y lo instala en el PATH
predeterminado para que también lo encuentren cron, systemd y las aplicaciones iniciadas desde el Dock:

```sh
curl -fsSL https://raw.githubusercontent.com/movieclaw/movieclaw/main/scripts/install-cli.sh | sh
```

<details>
<summary><b>En Windows, usa este comando</b></summary>

PowerShell no puede redirigir la salida a `sh`, así que Windows cuenta con su propio comando de una línea que
instala exactamente lo mismo (compatible con amd64 y ARM64):

```powershell
irm https://raw.githubusercontent.com/movieclaw/movieclaw/main/scripts/install-cli.ps1 | iex
```

</details>

Después ejecuta `mclaw login` para vincular el dispositivo. Sin argumentos, primero busca servidores en la red
local; entre distintas subredes o por VPN, pásale tú mismo la dirección
(`mclaw login --server http://192.168.1.10:3000`). El comando mostrará un código de vinculación: compruébalo y
apruébalo en la interfaz web en **Ajustes → Dispositivos**. El token se entrega directamente al proceso sin
imprimirse en pantalla, de modo que nunca acaba en tu portapapeles ni en el historial de la shell.

En entornos donde nadie puede pulsar «Confirmar» en un navegador (tareas cron en un NAS, CI o contenedores sin
interfaz), usa **Crear token manualmente** en esa misma página de dispositivos e inyecta las dos líneas que te
proporciona — `MOVIECLAW_SERVER` y `MOVIECLAW_TOKEN` — como variables de entorno. Las credenciales nunca tocan el
disco.

### Pensado también para agentes

El árbol de comandos se genera a partir de la especificación OpenAPI del servidor: cuando se añade un endpoint al
backend, la CLI incorpora automáticamente el comando correspondiente, sin conjeturas. Fuera de una terminal
interactiva (tuberías, agentes), emite JSON por defecto para que no haya que analizar tablas pensadas para humanos,
y las operaciones destructivas exigen `--yes` de forma explícita. Cualquier asistente capaz de ejecutar una shell
puede controlar MovieClaw con ella; el propio asistente de IA integrado utiliza exactamente esta vía.

```sh
mclaw status                           # estado del servidor y de la sesión
mclaw search titles "Three-Body"       # buscar títulos
mclaw subscriptions list               # listar suscripciones
mclaw jobs list                        # listar tareas en segundo plano
mclaw library organize-files 1 --yes   # organizar nombres de archivo en la biblioteca 1 según la plantilla
mclaw subscriptions --help             # cada dominio incluye --help con todos sus comandos y opciones
```

Antes de entregar un token a un agente externo, lee los
[límites de seguridad del asistente](#límites): un token otorga los mismos permisos que la cuenta de quien lo
aprobó, y revocarlo requiere un solo clic en la página de dispositivos.

## Preguntas frecuentes

<details>
<summary><b>Olvidé la contraseña de administrador</b></summary>

Ejecuta un comando en la máquina donde se aloja MovieClaw. **No se toca nada más**: tus trackers, descargadores,
bibliotecas y suscripciones siguen intactos; únicamente cambia la contraseña:

```bash
# Despliegue con Docker (nombre del contenedor según tu archivo compose)
docker exec -it movieclaw python -m movieclaw_api.reset_password

# Despliegue desde código fuente: entra primero en la raíz del proyecto (la carpeta padre de data/)
python -m movieclaw_api.reset_password
```

Escribe dos veces la nueva contraseña cuando te la pida; no hace falta reiniciar. ¿También olvidaste el nombre de
usuario? Añade `--show` para verlo primero. Si además quieres cerrar sesión en el resto de dispositivos conectados,
ejecuta después `docker restart movieclaw`.

Por qué no existe un enlace de «olvidé mi contraseña» en la interfaz web: en un servicio autoalojado no hay ningún
tercero de confianza que pueda acreditar que la cuenta es tuya, y una recuperación real por correo obligaría a todo
el mundo a configurar antes un servidor SMTP. En su lugar, la propiedad se demuestra con una prueba más sólida:
**quien tiene acceso al directorio `data/` de esta máquina es el dueño del servidor.** Jellyfin, Vaultwarden y Gitea
siguen exactamente el mismo criterio.

Los **miembros** de la familia que olviden su contraseña no necesitan nada de esto: un administrador la
restablece con un clic en **Ajustes → Miembros**.
</details>

<details>
<summary><b>El puerto 3000 está ocupado por otro servicio</b></summary>

Cambia el lado **izquierdo** de los dos puntos en `ports` — p. ej., `"8096:3000"` — y entra en
`http://<ip-del-host>:8096`. El puerto interno del contenedor no cambia.

Únicamente con `--network host` el puerto del contenedor pasa a ser directamente el puerto del host, y solo en ese
caso cambias el puerto de escucha real: añade `-e MOVIECLAW_WEB_PORT=8096` o modifícalo tras la configuración
inicial en **Ajustes → Red** (se reinicia solo al guardar).

**El modo de red `host` esconde otra trampa**: el frontend interno (3001) y el backend (8000) del contenedor también
se vinculan directamente en el host. `MOVIECLAW_WEB_PORT` solo cambia el puerto público de nginx. Si el 3001 está
ocupado, define `MOVIECLAW_NEXT_PORT=13001` (u otro puerto libre) para mover el frontend interno; el backend sigue
necesitando que el puerto 8000 esté libre. Cuando uses `host`, elimina la sección `ports`, ya que los mapeos de
puertos se ignoran. Esta opción del puerto del frontend requiere una imagen de Docker reciente: descarga la imagen
actualizada y recrea el contenedor, porque una actualización desde la aplicación no puede reemplazar ni el
entrypoint ni la plantilla de nginx. Además, en modo `host` también escucha en UDP 7359 para el descubrimiento en
LAN, lo que entra en conflicto si ya tienes Jellyfin o Emby ejecutándose en el mismo equipo.

**En resumen: cambia el lado izquierdo de los dos puntos y evita `--network host`.** El descubrimiento automático en
LAN también funciona en red puente (basta con mapear `7359/udp`).
</details>

<details>
<summary><b>La obtención de metadatos falla continuamente; los registros dicen que no se puede conectar con TMDB</b></summary>

`无法连通 TMDB` («no se puede conectar con TMDB»), `ConnectTimeout`, `CircuitOpenError` o
`CERTIFICATE_VERIFY_FAILED` — tanto en los registros como en la prueba de conectividad de **Ajustes → Red** —
apuntan todos al mismo problema.

Si tu red no puede llegar directamente a `api.themoviedb.org`, configura un proxy o una dirección espejo en
**Ajustes → Red** y verifícalo con la prueba de conectividad integrada. Por defecto, el proxy cubre TMDB, la descarga
de ilustraciones y las actualizaciones desde GitHub, mientras que los trackers mantienen la conexión directa (suele
ser más rápido así).
</details>

<details>
<summary><b>¿Con qué usuario se ejecuta el contenedor? ¿Se admite PUID / PGID?</b></summary>

**Se ejecuta como `root`; todavía no se admite PUID / PGID.** La base de datos y los archivos de claves dentro de
`data/` pertenecen a `root:root`.

Los directorios multimedia montados **deben tener permisos de escritura**: tanto importar archivos a la biblioteca
como enviar a la papelera las versiones sustituidas en una mejora de calidad mueven archivos, y un montaje de solo
lectura impide que esas funciones operen. Si en tu NAS las carpetas pertenecen a otro usuario, `root` normalmente
podrá escribir igualmente; la fricción suele darse al revés: que a tu propia cuenta le falten permisos sobre las
carpetas que cree MovieClaw. Si eso te afecta, amplía los permisos del directorio en el host antes de montarlo.
</details>

<details>
<summary><b>Mi biblioteca está en una carpeta de red SMB / NFS</b></summary>

Desactiva la *supervisión de archivos en tiempo real* al crear la biblioteca. Los eventos del sistema de archivos a
través de unidades de red no son fiables; la conciliación periódica combinada con un escaneo manual funciona de
forma mucho más segura.
</details>

## Compilar desde el código fuente

Necesitarás una clave gratuita de la API de TMDB obtenida en
[themoviedb.org](https://www.themoviedb.org/settings/api); la imagen oficial ya lleva una integrada, así que solo
hace falta para compilaciones propias.

```bash
git clone https://github.com/movieclaw/movieclaw.git
cd movieclaw
TMDB_API_KEY=tu_clave ./scripts/build-image.sh
#   Aceleración con espejos para China continental:  CN_MIRROR=1 TMDB_API_KEY=... ./scripts/build-image.sh
#   Compilación cruzada para un NAS:                 PLATFORM=linux/amd64 TMDB_API_KEY=... ./scripts/build-image.sh
```

La clave también puede colocarse en un archivo `.env` en la raíz del repositorio. Ten en cuenta que `.env.example`
trae esa línea **comentada** (`# TMDB_API_KEY=`): quita el `#` o el script no la leerá. Si no hay ninguna clave, el
script aborta de inmediato en lugar de hacerte perder tiempo compilando.

Durante la compilación se accede a `deb.debian.org`, `repo.jellyfin.org`, `pypi.org`, `registry.npmjs.org` y GitHub.
En redes de China continental, añade `CN_MIRROR=1`. Detrás de un proxy corporativo que intercepte y vuelva a firmar
TLS, la compilación fallará con `curl ... exit code 60` o con `CERTIFICATE_VERIFY_FAILED` en pip: se trata de un
problema de confianza de certificados, no de un fallo del script.

Después cambia la línea `image:` de `docker-compose.yml` a `movieclaw:latest` y arranca. Como autocomprobación, el
proceso genera muestras de prueba en PGS y las convierte mediante OCR de vuelta a SRT, abortando ante cualquier
discrepancia. El entorno de ejecución de subtítulos y sus controles de calidad se describen en
[docker-subtitle-runtime.md](docs/design/docker-subtitle-runtime.md).

## Desarrollo local

**Primero libera los puertos 3000 y 8000.** Si en esa misma máquina tienes corriendo el contenedor Docker de
MovieClaw, detenlo antes con `docker compose down`: «empecé usando la imagen y ahora quiero tocar el código» es el
caso más habitual entre colaboradores, y la colisión de puertos está garantizada. Si un puerto está ocupado, el
script de desarrollo falla al instante y te indica cómo localizar el proceso responsable (requiere `lsof`).

```bash
./scripts/dev.sh          # iniciar backend y frontend juntos
./scripts/dev.sh api      # solo backend
./scripts/dev.sh web      # solo frontend
```

El script se ocupa por sí solo de la preparación inicial (entorno virtual, dependencias, `.env` y `pnpm install`).
Los registros llevan prefijos `[api]` y `[web]` en color, y `Ctrl-C` cierra todo limpiamente — incluidos los
procesos hijos — dejando libres los puertos. Ten en cuenta que para el entorno virtual elige la versión más reciente
de Python que encuentre (3.14 → 3.11), que puede no coincidir con aquella a la que apunta tu `python3`.

Si prefieres hacerlo a mano, necesitarás **dos terminales**, ya que tanto el backend como el frontend se ejecutan en
primer plano:

```bash
# Terminal 1: backend (Python 3.11+)
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
uvicorn movieclaw_api.main:app --factory --reload --reload-dir src
```

> Conserva `--reload-dir src`. Por defecto, uvicorn vigila todo el directorio de trabajo y los registros en tiempo
> de ejecución se escriben en `data/logs/`: cada línea escrita dispara la detección de recarga, la detección escribe
> otra línea en el registro y el bucle inunda el archivo hasta volverlo ilegible. `./scripts/dev.sh` ya fija esta
> opción por ti.

```bash
# Terminal 2: frontend (Node.js 20+)
pnpm install && pnpm web:dev
```

Tienes el panel web en `http://127.0.0.1:3000` y la documentación de la API en `http://127.0.0.1:8000/docs`. Con un
`.env` vacío arranca sin problemas; simplemente no estarán disponibles las funciones que dependen de TMDB.

> Cambiar el puerto del backend obliga a modificarlo en dos sitios. `APP_PORT` en `.env` mueve el backend, pero el
> destino del proxy del frontend apunta por defecto de forma fija a `http://127.0.0.1:8000`: **también debes**
> definir `MOVIECLAW_API_PROXY_TARGET` en `apps/web/.env.local` con el nuevo puerto. Si cambias solo uno de los dos,
> la página cargará pero todas las llamadas a la API volverán vacías. El puerto 3000 del frontend está fijado en el
> código y no es configurable. Además, por la vía manual un conflicto de puertos en uvicorn muestra únicamente
> `[Errno 98] Address already in use`, sin el aviso detallado de `dev.sh`.

Al ejecutar desde el código fuente, **el modelo NER encargado de analizar los nombres de torrents debe colocarse a
mano** (la imagen de Docker ya lo trae incluido): descarga `model.int8.onnx`, `tokenizer.json` y `labels.json` desde
[Releases](https://github.com/movieclaw/movieclaw/releases), guárdalos en `data/models/torrent-ner/` (ruta
configurable mediante `MOVIECLAW_NER_DIR`) y reinicia. Sin el modelo, la aplicación funciona con normalidad y solo
esa función permanece inactiva. La primera vez que se invoca la extracción, el registro avisa de que falta el modelo
y de que los campos de título, año, temporada y episodio quedarán vacíos. Sin embargo, ese aviso se emite **bajo
demanda**: no aparece al arrancar, por lo que un registro de inicio limpio no garantiza que el modelo esté instalado.

Un último límite conocido al ejecutar desde el código fuente: si el proceso muere sin posibilidad de limpieza
(`kill -9`, un corte de luz) justo mientras el asistente de IA ejecuta un comando, los subprocesos que haya lanzado
pueden quedarse activos (un apagado normal, los tiempos de espera agotados y el botón de detener del usuario
terminan todo el grupo de procesos, y en Docker reiniciar el contenedor también limpia cualquier resto). Tras una
caída brusca directamente sobre el sistema anfitrión, conviene echar un vistazo rápido con `ps`.

## Comunidad

Dudas de despliegue, consejos de configuración, ideas para nuevas funciones o simplemente ganas de enseñar tu
biblioteca: pásate a saludar:

<p align="center">
  <a href="https://t.me/movieclawio"><img src="https://img.shields.io/badge/Telegram-%40movieclawio-26A5E4?logo=telegram&logoColor=white&style=for-the-badge" alt="Grupo de Telegram"></a>
  <br><br>
  <b>Telegram</b><br>
  <a href="https://t.me/movieclawio">t.me/movieclawio</a>
  <br><br>
  Abierto a todo el mundo, sin necesidad de invitación.
</p>

## Documentación y soporte

Las principales decisiones de diseño detrás de cada módulo — y los compromisos que las moldearon — están en
[`docs/design/`](docs/design/), un archivo por tema: biblioteca, metadatos, suscripciones, mejoras de calidad,
compatibilidad con Jellyfin, actualizaciones integradas, la CLI… puedes explorarlos por nombre de archivo. El
razonamiento detrás de la estructura de este propio README está en
[readme-rewrite.md](docs/design/readme-rewrite.md).

Los plugins de terceros, junto con los metadatos de catálogo de cada uno (`store.json`), se encuentran en
[movieclaw-plugins](https://github.com/movieclaw/movieclaw-plugins). En `example/GUIDE.md` dentro de ese repositorio
se explica cómo escribir uno. El mercado de plugins integrado lee el catálogo firmado de ese repositorio; subir un
archivo `.mcplugin` manualmente también funciona.

Para preguntas, ideas o informes de errores, por favor
[abre un issue](https://github.com/movieclaw/movieclaw/issues).

## Licencia

Las versiones publicadas después de v0.27.0 se distribuyen bajo la [Licencia de MovieClaw](LICENSE): la
Apache License 2.0 con condiciones adicionales.

- **Gratis para uso no comercial**: autoalojamiento personal y doméstico, uso compartido con familiares y amigos,
  estudio e investigación.
- **El uso comercial requiere autorización por escrito**, lo que incluye ofrecerlo como SaaS o servicio alojado,
  venderlo o incluirlo preinstalado junto con hardware como dispositivos NAS, servicios de despliegue de pago y el
  uso por parte de empresas.

La versión v0.27.0 y las anteriores permanecen bajo la licencia MIT. Para licencias comerciales, escribe a
[service@movieclaw.io](mailto:service@movieclaw.io).

---

<sub>Esta es una traducción comunitaria del README en inglés. En caso de discrepancia, prevalece la [versión en inglés](README.md); para cuestiones de licencia, el único texto vinculante es el archivo [LICENSE](LICENSE).</sub>
