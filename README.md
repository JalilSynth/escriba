# Escriba

Copiloto local de reuniones para **Windows** (Microsoft Teams, Google Meet y Zoom) pensado para
quien está **buscando trabajo** (muchas entrevistas) y **toma clases**.

Escriba escucha el audio de tu reunión, lo **transcribe en tu computadora** y usa **Claude** para darte,
en tiempo real, contexto, respuestas sugeridas e ideas para participar. Al terminar te deja una minuta,
tus tareas y tarjetas de repaso.

## Qué hace

- **Transcripción en vivo y local** (faster-whisper): separa lo que dices tú ("Yo", micrófono) de lo que
  dicen los demás ("Ellos", audio del sistema).
- **Copiloto en tiempo real**: de qué se está hablando, términos que no conoces, preguntas que te
  hicieron con una respuesta sugerida (con tus historias STAR) y alertas como
  "te hicieron una pregunta directa".
- **Resumen de los últimos 2, 5 o 10 minutos** con un clic (por si te distrajiste).
- **Modo Dinámica**: para dinámicas grupales (por ejemplo en Teams) te sugiere cada ~25 segundos qué
  decir ahora, ideas para aportar, cómo resolver el caso y preguntas inteligentes, para que participes
  lo más posible.
- **Preparación automática** antes de cada reunión: lee tu calendario, tu perfil/CV y tu historial y te
  prepara preguntas probables con respuestas, preguntas para hacerles y un checklist técnico.
- **Clases al corriente**: notas por clase, tareas con fecha, tarjetas de repaso (repetición espaciada)
  y un plan de estudio por curso.
- **Detección automática**: cuando entras a una reunión de Teams/Meet/Zoom empieza a escuchar sola y
  al salir genera la minuta.
- **Ventana compacta siempre encima** para tenerla junto a la llamada.
- Historial con búsqueda de todo lo que se ha dicho en tus reuniones.

## Requisitos

- Windows 10 u 11.
- **Python 3.12 o 3.11** de [python.org](https://www.python.org/downloads/windows/)
  (marca **"Add python.exe to PATH"** al instalar). 3.13+ puede funcionar, pero algunos paquetes de
  audio tardan en estar disponibles.
- Audífonos (muy recomendado: evita que tu micrófono capte la voz de los demás y se duplique).
- Una cuenta de **Claude Console** (para la API de Claude). Ver [Credenciales de Claude](#credenciales-de-claude).
- Opcional: tarjeta **NVIDIA** para transcribir más rápido y con modelos más precisos.

## Instalación paso a paso

1. Descarga o clona esta carpeta, por ejemplo en `C:\Users\TuUsuario\escriba`.
2. Haz doble clic en **`instalar.bat`**. Este script:
   - busca Python (`py -3.12`, `py -3.11` o `python`),
   - crea un entorno virtual `.venv` e instala `requirements.txt`,
   - pregunta si quieres la ventana compacta (pywebview) y, si tienes NVIDIA, las librerías de CUDA,
   - copia `config.example.yaml → config.yaml`, `.env.example → .env`,
     `perfil\perfil.example.md → perfil\perfil.md` y `perfil\cursos.example.yaml → perfil\cursos.yaml`
     (solo si no existen),
   - te ofrece iniciar sesión con `ant auth login` o abrir `.env` para pegar tu API key,
   - y corre `python -m escriba diagnostico`.
3. Llena **`perfil\perfil.md`** (CV, puesto que buscas, logros, 5 historias STAR, pretensión salarial...).
   Es lo que más mejora las sugerencias.
4. Pon tus clases y horarios en **`perfil\cursos.yaml`**.
5. Agrega tus calendarios en **`config.yaml`** (ver abajo).
6. Haz doble clic en **`iniciar.bat`**. Se abre el panel en `http://127.0.0.1:8765`.

Si algo falla, abre una terminal en la carpeta y ejecuta:

```bat
.venv\Scripts\python.exe -m escriba diagnostico
```

Verás una lista con ✔/✘: versión de Python, paquetes, ffmpeg, GPU/CUDA, credenciales de Claude,
dispositivos de audio (loopback y micrófono), calendarios y si existe tu `perfil.md`.

## Credenciales de Claude

**Opción 0: usar tu plan de Claude (Pro/Max), sin pagar API**

Si tienes [Claude Code](https://claude.com/claude-code) instalado y con sesión iniciada (`claude` y luego
`/login` con tu cuenta de claude.ai), Escriba lo usa en modo headless (`claude -p`) cuando no hay
`ANTHROPIC_API_KEY`. Se controla con `backend_claude` en `config.yaml` (`auto`, `api` o `claude_code`).

- Sin costo extra, pero **cuenta contra los límites de uso de tu plan** (ventanas de 5 horas). El modo
  Dinámica hace ~70 llamadas en 30 min: con Opus puede gastar buena parte del límite de Pro; con Max sobra.
- Cada llamada arranca un proceso: suma ~3-8 s de latencia frente a la API.
- No hay caché de prompts ni control fino de tokens; si llegas al límite verás un aviso en el panel.

**Opción 1 (recomendada): iniciar sesión con `ant`**

1. Crea una cuenta en [Claude Console](https://console.anthropic.com) (es distinta de claude.ai) y
   agrega saldo o un método de pago en *Billing*.
2. Instala el CLI `ant`: descarga el `.zip` para Windows desde
   [github.com/anthropics/anthropic-cli/releases](https://github.com/anthropics/anthropic-cli/releases),
   descomprímelo y pon `ant.exe` en una carpeta que esté en tu PATH (o en la carpeta de Escriba).
3. En una terminal: `ant auth login`. Se abre el navegador para iniciar sesión. Listo: Escriba usa ese
   inicio de sesión automáticamente (puedes revisarlo con `ant auth status`).

**Opción 2: API key**

1. En [console.anthropic.com](https://console.anthropic.com) → *Settings → API keys* → *Create key*.
2. Abre `.env` y escribe: `ANTHROPIC_API_KEY=sk-ant-...`

> Si `ANTHROPIC_API_KEY` está definida (aunque sea vacía) tiene prioridad sobre `ant auth login`.
> Si usas la opción 1, deja esa línea comentada.

## Conectar tus calendarios

Escriba lee tus calendarios con una **URL secreta iCal (.ics)**, sin pedir permisos de tu cuenta. Pégalas
en `config.yaml`:

```yaml
calendarios_ics:
  - "https://calendar.google.com/calendar/ical/...../private-...../basic.ics"
  - "https://outlook.office365.com/owa/calendar/...../reachcalendar.ics"
```

**Google Calendar (Google Meet)**

1. Abre [calendar.google.com](https://calendar.google.com) en la computadora.
2. Engrane ⚙ → **Configuración**.
3. En la izquierda, en *Configuración de mis calendarios*, elige tu calendario.
4. Baja a **Integrar el calendario** y copia la **"Dirección secreta en formato iCal"**.

**Outlook / Microsoft 365 (reuniones de Teams)**

1. Abre Outlook en la web ([outlook.office.com](https://outlook.office.com) o outlook.live.com).
2. ⚙ **Configuración → Calendario → Calendarios compartidos**.
3. En **Publicar un calendario** elige tu calendario y **"Puede ver todos los detalles"**
   (así viene el enlace de Teams y la descripción), y pulsa **Publicar**.
4. Copia el **enlace ICS**.

> Estas URL son **secretas**: quien las tenga puede ver tu agenda. No las compartas. Si se filtran,
> en Google usa "Restablecer" y en Outlook "Dejar de publicar". En cuentas de empresa o escuela el
> administrador puede tener deshabilitada esta opción.

Con calendarios configurados, Escriba:
- prepara cada evento **60 minutos antes** (`preparar_minutos_antes`) y te avisa en el panel,
- detecta el enlace de Teams/Meet/Zoom del evento,
- asocia la reunión detectada con su evento (y su preparación).

Revisa qué ve con `python -m escriba proximos`.

## Cómo usarlo en una reunión

1. Abre `iniciar.bat` antes de la reunión (puede quedarse abierto todo el día).
2. **Avisa a los participantes** que estás transcribiendo (ver [Consentimiento](#privacidad-y-consentimiento)).
3. Entra a la llamada en Teams o Meet como siempre. Escriba la detecta y empieza a escuchar
   (indicador de grabación en el panel). También puedes iniciar/detener manualmente desde el panel.
4. En la pestaña **En vivo** verás la transcripción (Yo / Ellos) y a la derecha:
   alerta, historial de sugerencias (con botón copiar), resumen, tema actual y términos.
5. Al colgar, Escriba genera la **minuta** (resumen, decisiones, tareas y próximos pasos). En entrevistas
   incluye una evaluación de cómo te fue, cómo mejorar tus respuestas y un correo de seguimiento sugerido.

Atajos en el panel: **S** = sugerir ya, **R** = resumir los últimos 5 minutos.

Antes de una entrevista también puedes pedir la preparación a mano, en la pestaña **Prepararme** o:

```bat
.venv\Scripts\python.exe -m escriba prep "Entrevista Acme - Analista de datos" --descripcion "Pegar aquí la vacante"
```

### Idioma de la reunión

El selector **Idioma** del panel fija el idioma de la transcripción y de todo lo que escribe Claude sobre la
reunión (sugerencias, respuestas, resúmenes y minuta). Hay 99 idiomas; los más usados aparecen primero.

- **Automático**: Escriba detecta el idioma y lo sigue si la reunión cambia. Muestra el que va detectando.
- **Un idioma fijo**: más fiable si ya sabes en qué idioma será, sobre todo con frases cortas o mal audio.

Puedes cambiarlo a media reunión: aplica a lo que se transcriba desde ese momento. Escriba recuerda tu última
elección en `datos/preferencias.json`; mientras no elijas nada, usa `idioma` de `config.yaml`. En consola:
`grabar --idioma en` e `importar --idioma de`. En «Pregúntale a Escriba» te responde en el idioma en que preguntes.

### Historial de sugerencias

Ninguna sugerencia se borra durante la reunión: las nuevas entran arriba y bajas con scroll para ver las
anteriores. Cada una lleva número (#1, #2, …) y hora; el número más alto es el más reciente. Las preguntas que te
hicieron, con su respuesta sugerida, van en la misma lista como **Te preguntaron**.

Si estás leyendo una anterior cuando llegan otras, la lista no se mueve: aparece el botón **N nuevas ↑** para
volver arriba. El historial y los números se conservan si recargas el panel, y la ventana compacta muestra los mismos.

### Modo Dinámica (dinámicas grupales)

En una dinámica grupal (assessment, caso en equipo, Teams con varios candidatos) cambia el selector de
modo a **Dinámica**. El copiloto se actualiza cada ~25 segundos y prioriza:

- **frases listas para decir ahora** (aportar, preguntar, resolver, conectar ideas de otros, resumir),
- una **propuesta de solución** al problema o caso que se discute,
- preguntas inteligentes y formas de retomar lo que dijo otra persona,
- sin repetir sugerencias recientes.

Consejos: usa audífonos, ten la ventana compacta junto a Teams, y adapta las frases a tus palabras; si
llevas un rato sin hablar, la sugerencia de tipo "resumir" o "conectar" es una forma fácil de entrar.

Otros modos: **Entrevista** (respuestas STAR con tu perfil), **Clase** (conceptos y dudas para preguntar)
y **Normal**.

### Resumen de los últimos minutos

Botones **Resumir últimos 2 / 5 / 10 min** (o tecla **R**): qué se dijo, decisiones y qué te toca a ti.
También puedes escribir en **"Pregúntale a Escriba"**, por ejemplo: *"¿qué número dijo el reclutador
sobre el sueldo?"* o *"¿qué tarea dejó la maestra?"*. Busca en la reunión actual y en tu historial.

### Ventana compacta siempre encima

Con Escriba corriendo, haz doble clic en **`overlay.bat`** (o `python -m escriba overlay`): abre una
ventana angosta siempre encima con la alerta, las sugerencias y los botones. Necesita `pywebview`
(`instalar.bat` lo ofrece). Sin pywebview, abre `http://127.0.0.1:8765/?compacto=1` en una ventana
pequeña del navegador.

### Clases y repaso

- Define tus cursos en `perfil\cursos.yaml` (nombre, palabras clave y horario). Una reunión es "clase"
  si su título contiene el nombre del curso o una palabra clave, o si empieza dentro del horario
  (±15 min). Si el título dice "entrevista", "interview", "RH", "screening"... se trata como entrevista
  aunque mencione una palabra clave (p. ej. "Entrevista técnica Python").
- Al terminar una clase, la minuta incluye apuntes estructurados, conceptos, **tareas con fecha** y
  **5-10 tarjetas de repaso**.
- En la pestaña **Clases**: estado por curso, tareas pendientes/vencidas, tarjetas para hoy (califícalas
  y Escriba programa el siguiente repaso) y el plan de estudio de la semana. En consola:
  `python -m escriba clases`.

## Comandos

Desde la carpeta del proyecto (`.venv\Scripts\python.exe -m escriba <comando>`):

| Comando | Qué hace |
|---|---|
| `iniciar` (por defecto) | Panel web + detección automática + preparación automática. `--no-navegador`, `--sin-auto` |
| `grabar --titulo "..." [--tipo entrevista] [--modo dinamica]` | Sesión manual en consola; Ctrl+C termina y genera la minuta |
| `prep "<título>" [--descripcion "..."]` | Prepara una reunión/entrevista |
| `clases` | Plan de estudio |
| `buscar <texto>` | Busca en todas las transcripciones |
| `preguntar <texto>` | Pregunta sobre tus reuniones |
| `importar <archivo> [--titulo] [--tipo]` | Transcribe una grabación (wav/mp3/m4a/mp4) y genera su minuta |
| `proximos [--horas 48]` | Próximos eventos de tus calendarios |
| `dispositivos` | Lista micrófonos y salidas de audio (loopback) |
| `diagnostico` | Revisa que todo esté listo |
| `overlay` | Ventana compacta siempre encima |

## GPU NVIDIA (opcional)

faster-whisper usa la GPU si encuentra **cuBLAS y cuDNN 9 para CUDA 12**. La forma más fácil:

```bat
.venv\Scripts\python.exe -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10"
```

`iniciar.bat` y Escriba agregan esas librerías al PATH automáticamente. Necesitas un driver de NVIDIA
reciente. Con GPU puedes usar `whisper_modelo: medium` o `large-v3` en `config.yaml`.

Si no tienes GPU (o falla), Escriba usa la **CPU** (int8). En CPU usa `whisper_modelo: small` (o `base`
si tu equipo es lento).

## Privacidad y consentimiento

- **El audio nunca sale de tu computadora**: se transcribe localmente con faster-whisper y no se guarda
  la grabación, solo el texto.
- **Solo texto va a Claude** (API de Anthropic): fragmentos de la transcripción, tu `perfil.md`, la
  preparación del evento y búsquedas en tu historial, para generar sugerencias, resúmenes y minutas.
- Todo se guarda en tu equipo: `datos\escriba.db` (transcripciones, tareas, tarjetas) y `datos\notas\`
  (minutas en Markdown). Para borrar todo, borra la carpeta `datos`.
- El panel solo escucha en `127.0.0.1` (no es accesible desde otras computadoras).
- `config.yaml`, `.env`, `perfil\perfil.md`, `perfil\cursos.yaml` y `datos\` están en `.gitignore`.

**Consentimiento**: transcribir una conversación implica tratar la voz y los datos de otras personas.
En México (Ley Federal de Protección de Datos Personales en Posesión de los Particulares) y en muchos
otros países, lo correcto es **avisar a los participantes antes de grabar o transcribir**, y algunas
empresas o escuelas lo prohíben en sus políticas. Escriba no avisa a nadie por ti; el panel te muestra un
recordatorio. Una frase sencilla:

> "Antes de empezar: estoy usando una herramienta que transcribe la llamada para tomar notas.
> ¿Hay algún inconveniente?"

Si alguien no está de acuerdo, detén la sesión. Esto no es asesoría legal.

## Costos aproximados

La transcripción es gratis (local). Claude se cobra por uso en tu cuenta de Claude Console. Valores
aproximados en USD, una reunión de 1 hora:

| Uso | Modelo | Aprox. |
|---|---|---|
| Copiloto en vivo, modo normal (cada ~45 s) | Claude Haiku 5.5 | ~$0.05 – 0.10 |
| Copiloto en modo Dinámica (cada ~25 s) | Claude Haiku 5.5 | ~$0.10 – 0.20 |
| Minuta final | Claude Opus 5.5 | ~$0.10 – 0.30 |
| Preparación de una entrevista | Claude Opus 5.5 | ~$0.05 – 0.20 |

En total, una entrevista de una hora con preparación y minuta suele quedar por debajo de **$1 USD**.
Depende del largo de tu perfil y de la reunión; revisa tu consumo real en Claude Console → *Usage*, y
pon un límite de gasto en *Billing* si quieres. Para gastar menos: sube `copiloto_cada_segundos` o usa
`modelo_claude: claude-sonnet-5-5`.

## Solución de problemas

| Problema | Solución |
|---|---|
| No aparece nada de "Ellos" | Escriba captura la **salida predeterminada** de Windows. Revisa que Teams/Meet suene por ese dispositivo (Configuración de sonido). Corre `python -m escriba dispositivos`. |
| Tu voz aparece duplicada como "Ellos" o viceversa | Usa audífonos. Con bocinas el micrófono capta la llamada. |
| Audífonos Bluetooth suenan mal al iniciar la llamada | Es el modo "manos libres" de Bluetooth; usa el micrófono de la laptop o audífonos con cable. |
| Error `cublas64_12.dll` / `cudnn` no encontrado | Instala las librerías de la sección GPU o pon `whisper_dispositivo: cpu`. |
| La transcripción va atrasada | Usa un modelo más chico (`small`, `base`) o GPU. |
| Error 401 / "authentication" | `ant auth login` de nuevo, o revisa `ANTHROPIC_API_KEY` en `.env` (sin espacios ni comillas extra). |
| Error 429 / "rate limit" o saldo | Revisa tu saldo y límites en Claude Console. El copiloto se recupera solo. |
| No detecta la reunión | Inicia la sesión manualmente desde el panel. En Meet, la pestaña debe tener el título "Meet - ...". |
| El calendario no carga | Copia de nuevo la URL secreta completa; en Outlook publica con "todos los detalles". Corre `diagnostico`. |
| "Ya hay un Escriba abierto" o no ves los cambios | Responde `s` para cerrar el anterior; cerrar la pestaña del navegador no lo cierra. |
| "El puerto 8765 está en uso" | Cambia `puerto` en `config.yaml` o cierra la otra ventana de Escriba. |
| Falla la instalación de PyAudioWPatch / faster-whisper | Usa Python 3.11 o 3.12 de python.org y vuelve a correr `instalar.bat`. |
| Ver el error completo | `set ESCRIBA_DEBUG=1` antes del comando (o ponlo en `.env`). |
| Al cerrar se perdió la minuta | Cierra con **Ctrl+C** en la ventana de Escriba (no con la X): así detiene la sesión y genera la minuta. |
