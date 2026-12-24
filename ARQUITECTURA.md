# Escriba — contrato de arquitectura (para todos los módulos)

App local en Python 3.11+ para **Windows** (también debe importar sin errores en Linux para pruebas:
imports específicos de Windows dentro de try/except o dentro de funciones).
Todo el texto de UI, prompts y comentarios en **español**. Paquete: `escriba/`.

## Objetivo del usuario
Busca trabajo y tiene muchas reuniones (Teams y Google Meet), además de clases. Quiere:
1. Que escuche el audio de la reunión todo el tiempo (audio del sistema = "ellos", micrófono = "yo").
2. Contexto en tiempo real: de qué se habla, términos, qué le preguntan y qué responder.
3. Botón/comando "resúmeme los últimos N minutos".
4. **Modo Dinámica** (p. ej. dinámica grupal en Teams mañana): sugerencias de participación constantes
   (cada ~30 s): qué decir ahora, ideas para aportar, cómo resolver el problema que se discute, preguntas
   inteligentes. Quiere ser lo más participativo posible.
5. Preparación antes de cada reunión (entrevistas): leer calendario, perfil/CV, historial.
6. Clases al corriente: notas por clase, tareas con fecha, tarjetas de repaso, estado por curso.
7. Aviso de consentimiento: la UI debe mostrar un recordatorio discreto de avisar a los participantes.

## Módulos ya escritos (NO modificar, solo usar)
- `escriba/config.py` → `settings` (ver campos ahí; `settings.data_dir`, `settings.modelo_claude`, ...)
- `escriba/storage.py` → SQLite. Funciones: crear_reunion, actualizar_reunion, terminar_reunion,
  obtener_reunion, listar_reuniones, reunion_en_curso, agregar_segmento, segmentos(reunion_id, desde_id),
  transcripcion_texto(reunion_id, ultimos_segundos=None), buscar(q), guardar_copiloto, ultimo_copiloto,
  upsert_curso, listar_cursos, agregar_tarea, listar_tareas, marcar_tarea, agregar_tarjeta,
  tarjetas_para_hoy, calificar_tarjeta, guardar_preparacion, preparacion_de_evento, listar_preparaciones, ahora.
- `escriba/eventos.py` → publicar(tipo, datos), suscribir(), desuscribir(q), aviso(texto, nivel). Ver tipos.

- `escriba/idiomas.py` → catálogo, `normalizar`, `preferido`/`guardar_preferido` (`datos/preferencias.json`) y
  `DetectorIdioma` (modo automático). `sesion.idioma` = elegido ("auto" o código); `reuniones.idioma` = vigente
  (elegido o detectado), y de ahí lo toma `brain._idioma_salida`. API: `GET /api/idiomas`, `POST /api/idioma` {idioma}.

## Contratos por módulo

### A. `escriba/audio/capture.py`, `escriba/transcribe.py`, `escriba/detect.py`, `escriba/sesion.py`
- `audio/capture.py`: `class CapturaAudio(on_chunk)`; `on_chunk(audio: np.ndarray float32 mono 16 kHz, hablante: "yo"|"ellos", t_inicio: float segundos desde inicio)`.
  `.iniciar()`, `.detener()`. Sistema por WASAPI loopback con `pyaudiowpatch` (dispositivo loopback del
  altavoz predeterminado); micrófono con `sounddevice`. Remuestrear a 16 kHz mono (numpy/scipy `resample_poly`).
  Cortar bloques de ~`settings.chunk_segundos` buscando un silencio (VAD por energía RMS) para no cortar palabras;
  descartar bloques casi silenciosos. `listar_dispositivos()` para diagnóstico.
- `transcribe.py`: `class Transcriptor` con faster-whisper (`settings.whisper_modelo`, dispositivo auto: cuda si
  está disponible con compute_type float16, si no cpu int8), `vad_filter=True`, `language` = idioma de la reunión (ver `idiomas.py`).
  `transcribir(audio) -> list[tuple[float,float,str]]`. `class MotorTranscripcion(reunion_id)`: hilo con cola;
  `encolar(audio, hablante, t_inicio)`; por cada texto guarda `storage.agregar_segmento` y
  `eventos.publicar("segmento", seg)`. Carga del modelo perezosa y compartida (singleton).
  `transcribir_archivo(ruta) -> reunion_id` para importar grabaciones (wav/mp3/m4a) como reunión.
- `detect.py`: `detectar_reunion() -> dict|None` ({"plataforma": "teams"|"meet"|"zoom", "titulo": str}).
  En Windows: títulos de ventanas (pywin32 / ctypes EnumWindows) — Teams nuevo ("| Microsoft Teams" con
  reunión/llamada; usar además si el proceso ms-teams tiene sesión de audio activa vía `pycaw` si es simple),
  Meet en navegador (título "Meet - xxx" o "Meet: xxx"), Zoom ("Zoom Meeting"/"Reunión de Zoom").
  `class Vigilante(on_inicio, on_fin)` hilo que sondea cada `settings.detectar_cada_segundos`, con histéresis
  (fin solo tras ~30 s sin detectar).
- `sesion.py`: orquestador único (singleton `sesion = GestorSesion()`):
  `iniciar(titulo, tipo="reunion", plataforma=None, curso_id=None, evento_uid=None) -> reunion_id`
  (crea reunión, arranca captura + transcripción + `brain.CopilotoLoop`), `detener(generar_minuta=True)`
  (para todo, `storage.terminar_reunion`, genera minuta con `brain.minuta_final` en hilo aparte),
  `estado() -> dict`, `modo` (property get/set: "normal"|"dinamica"|"entrevista"|"clase"; al cambiar publica estado),
  `activar_auto()` arranca el Vigilante que inicia/detiene sesiones solo (clasificando con
  `cursos.clasificar(titulo)` -> (tipo, curso_id) y buscando evento con `calendario.evento_actual()`; ambos
  pueden fallar o no existir: envolver en try). Publica "estado" en cada cambio.

### B. `escriba/brain.py` (Claude API, SDK oficial `anthropic`)
Usa `anthropic.Anthropic()` (credenciales por `ANTHROPIC_API_KEY` o `ant auth login`). Modelo principal
`settings.modelo_claude` (= "claude-opus-5-5"); copiloto en vivo con `settings.modelo_rapido` (= "claude-haiku-5-5").
Reglas del SDK actual: no usar `temperature`, no `budget_tokens`, no prefill; para JSON usar
`client.messages.parse(model=..., max_tokens=..., messages=..., output_format=ModeloPydantic)` → `response.parsed_output`.
`output_config={"effort": "low"|"medium"|"high"}` para controlar profundidad (copiloto: "low").
Revisar `response.stop_reason == "refusal"` antes de usar el contenido. Para textos largos usar
`client.messages.stream(...)` y `.get_final_message()`. Errores: capturar `anthropic.RateLimitError`,
`anthropic.APIStatusError`, `anthropic.APIConnectionError` y publicar `eventos.aviso(..., "error")` sin tumbar hilos.
Usar prompt caching en el system prompt (`cache_control: {"type": "ephemeral"}` en el bloque del perfil).
Contexto siempre disponible: `perfil.md` (settings.perfil_path, puede no existir) + preparación del evento si existe.
Funciones:
- `copiloto_en_vivo(reunion_id, modo) -> dict` con claves: `resumen` (2-3 frases), `tema_actual`,
  `preguntas_para_mi` [{pregunta, respuesta_sugerida}], `sugerencias_participacion` [{texto (frase lista para
  decir, 1-2 oraciones, natural), tipo ("aportar"|"preguntar"|"resolver"|"conectar"|"resumir"), por_que}],
  `ideas_clave` [str], `terminos` [{termino, explicacion}], `pendientes` [str], `alerta` (str|null, p. ej.
  "te hicieron una pregunta directa"). En modo "dinamica" priorizar 3-5 sugerencias de participación
  concretas, variadas y oportunas, incluida una propuesta de solución al problema/caso de la dinámica,
  y evitar repetir sugerencias recientes (pasar las anteriores en el prompt). En "entrevista" priorizar
  respuestas STAR con el perfil. En "clase" priorizar conceptos y dudas para preguntar.
  Ventana: últimos ~6 min de transcripción + resumen acumulado anterior.
- `class CopilotoLoop(reunion_id, get_modo)`: hilo; cada `settings.copiloto_cada_segundos` (en modo dinamica
  cada 25 s) si hay segmentos nuevos llama a `copiloto_en_vivo`, guarda `storage.guardar_copiloto` y
  `eventos.publicar("copiloto", {...,"reunion_id"})`. `forzar()` para pedir una actualización inmediata. `detener()`.
- `resumir_ultimos(reunion_id, minutos) -> str` markdown (bullets: qué se dijo, decisiones, qué me toca).
  Publica "resumen".
- `preguntar(pregunta, reunion_id=None) -> str` responde usando la reunión actual (si hay) + búsqueda en
  historial (`storage.buscar`) + perfil. Publica "respuesta".
- `minuta_final(reunion_id) -> str` markdown (resumen, decisiones, tareas, próximos pasos; si tipo=entrevista:
  evaluación de cómo me fue, preguntas que me hicieron y cómo mejorar respuestas, follow-up email sugerido;
  si tipo=clase: apuntes estructurados, conceptos, tareas con fecha y 5-10 tarjetas de repaso).
  Guarda `resumen_md` y `minuta_json` en la reunión, crea tareas (`agregar_tarea`, responsable "yo" las mías)
  y tarjetas (`agregar_tarjeta`) y escribe `settings.notas_dir/AAAA-MM-DD_titulo.md`. Publica "minuta".
- `preparar_evento(titulo, descripcion="", inicio=None, asistentes=None, evento_uid=None, extra="") -> str`
  markdown: objetivo, investigación sugerida de la empresa/puesto (con lo que haya en la descripción),
  preguntas probables con respuestas en base al perfil (STAR), preguntas para hacerles, puntos de historial
  relacionados, checklist técnico (audio, cámara, aviso de grabación). Guarda con `guardar_preparacion`. Publica "preparacion".
- `plan_de_estudio() -> str` markdown: por curso, clases recientes, tareas pendientes/vencidas, tarjetas para
  hoy y qué estudiar esta semana.

### C. `escriba/server.py` + `escriba/web/index.html` (+ `web/app.js`, `web/styles.css`)
FastAPI + uvicorn. `crear_app() -> FastAPI` y `servir()` (uvicorn en settings.host:puerto).
- `GET /` sirve la SPA. `WS /ws`: al conectar envía `estado` actual y luego reenvía todos los eventos del bus
  (hilo/async bridge con `eventos.suscribir()`; usar `asyncio.to_thread(q.get, timeout=...)` o loop con sleep).
- `GET /api/estado`, `POST /api/sesion/iniciar` {titulo,tipo,curso_id?}, `POST /api/sesion/detener`,
  `POST /api/modo` {modo}, `POST /api/copiloto/ahora`, `POST /api/resumir` {minutos}, `POST /api/preguntar` {pregunta},
  `GET /api/reuniones`, `GET /api/reuniones/{id}` (con segmentos, minuta y copiloto_historial), `GET /api/buscar?q=`,
  `GET/POST /api/tareas`, `POST /api/tareas/{id}/hecha`, `GET /api/tarjetas/hoy`, `POST /api/tarjetas/{id}/calificar` {calidad},
  `GET /api/cursos`, `GET /api/plan`, `GET /api/preparaciones`, `POST /api/preparar` {titulo, descripcion, extra},
  `GET /api/calendario/proximos`.
  Las llamadas a Claude bloquean: correrlas con `asyncio.to_thread` o en BackgroundTasks y devolver el resultado.
- UI (vanilla JS, sin build, tema oscuro, legible, español): pestañas **En vivo** | **Prepararme** | **Clases** |
  **Historial**. En vivo: transcripción con burbujas Yo/Ellos y autoscroll; panel derecho grande con
  alerta, historial numerado de sugerencias y respuestas a preguntas (lo nuevo arriba, nada se borra),
  resumen y tema, términos; botones "Resumir últimos 2/5/10 min", "Sugerir ya", selector de modo
  (Normal/Dinámica/Entrevista/Clase), caja "Pregúntale a Escriba", iniciar/detener manual, indicador de
  grabación y aviso de consentimiento. Atajos de teclado (S = sugerir ya, R = resumir 5 min).
  Modo compacto `/?compacto=1` pensado para ventana pequeña siempre encima (solo alerta + sugerencias +
  botones), y `overlay.py` que abre esa vista con `pywebview` `on_top=True` (import opcional).

### D. `escriba/__main__.py`/`escriba/cli.py`, `escriba/calendario.py`, `escriba/cursos.py`, archivos de proyecto
- `cli.py` (argparse, `python -m escriba <comando>`): `iniciar` (por defecto: servidor + auto-detección +
  programador de preparación + abre navegador), `grabar --titulo --tipo` (sesión manual), `prep "<título>"
  [--descripcion]`, `clases` (imprime plan_de_estudio), `buscar <texto>`, `preguntar <texto>`,
  `importar <archivo_audio> --titulo --tipo`, `dispositivos` (lista audio), `diagnostico` (verifica python,
  ffmpeg, GPU/CUDA, credenciales Claude, dispositivos, calendarios).
- `calendario.py`: lee `settings.calendarios_ics` (URLs secretas iCal de Google Calendar y Outlook/Teams) con
  `requests` + `icalendar` + `recurring_ical_events`; caché 5 min. `proximos(horas=48) -> list[dict]`
  ({uid,titulo,inicio,fin,descripcion,ubicacion,asistentes,enlace,plataforma}), `evento_actual(margen_min=10)`.
  Detectar enlace Teams/Meet en descripción/ubicación. `class ProgramadorPreparacion` hilo: cada 5 min, para
  eventos que empiezan en < `settings.preparar_minutos_antes` sin preparación, llama `brain.preparar_evento`
  y `eventos.aviso`.
- `cursos.py`: `sincronizar()` carga `perfil/cursos.yaml` a la BD; `clasificar(titulo, inicio=None) -> (tipo, curso_id)`
  (coincide palabras clave/horario => "clase"; palabras como entrevista/interview/reclutamiento/RH/HR/
  "technical"/"screening" => "entrevista"; si no "reunion").
- Archivos: `requirements.txt`, `config.example.yaml`, `perfil/perfil.example.md` (plantilla CV/objetivos
  laborales/historias STAR), `perfil/cursos.example.yaml`, `instalar.bat` (crea venv, pip install, copia
  ejemplos), `iniciar.bat`, `.gitignore` (venv, datos/, .env, config.yaml, perfil/perfil.md, perfil/cursos.yaml),
  `.env.example`, `README.md` (español: qué hace, instalación paso a paso en Windows, cómo obtener URL iCal secreta
  de Google Calendar y Outlook, cómo usar en Teams/Meet, modo Dinámica, privacidad y consentimiento, costos aprox.).
