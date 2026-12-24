# contexto.md · Escriba

Archivo de contexto vivo del proyecto (léelo al retomar el trabajo en un chat nuevo).

## Qué es
Copiloto local para reuniones de Teams y Google Meet (Windows):
- Captura el audio del sistema (lo que dicen "ellos", WASAPI loopback) y el micrófono ("yo").
- Transcribe en local con faster-whisper (GPU NVIDIA si hay, si no CPU).
- Claude analiza el texto en vivo: tema, preguntas que te hacen con respuesta sugerida, sugerencias de
  participación listas para decir, términos, pendientes y alertas.
- Botones: resumir últimos 2/5/10 min, "Sugerir ya", "Resolver problema" (acertijos de lógica y decisiones en grupo).
- Modos: Normal, **Dinámica** (sugerencias cada ~25 s, coordinación de equipo), Entrevista (STAR con tu perfil), Clase.
- Al terminar: minuta, tareas, tarjetas de repaso y nota en `datos/notas/`.
- Preparación automática antes de eventos del calendario (URLs iCal secretas).
- Seguimiento de clases: plan de estudio, tareas, repaso espaciado.

## Estructura
- `escriba/config.py`, `storage.py` (SQLite + FTS5), `eventos.py` (bus pub/sub)
- `escriba/audio/capture.py`, `transcribe.py`, `detect.py`, `sesion.py` (orquestador)
- `escriba/idiomas.py` (catálogo de idiomas, preferencia guardada y detección automática)
- `escriba/brain.py` (todas las llamadas a Claude y los prompts)
- `escriba/server.py` + `escriba/web/` (panel en http://127.0.0.1:8765), `overlay.py` (ventana siempre encima)
- `escriba/cli.py`, `calendario.py`, `cursos.py`
- `ARQUITECTURA.md`: contrato entre módulos. `README.md`: instalación y uso.

## Idioma
- Selector en el panel: Automático o uno de 99 idiomas. Vale para la transcripción y para sugerencias, respuestas,
  resúmenes y minuta. La interfaz sigue en español.
- La elección se guarda en `datos/preferencias.json` y manda sobre `idioma` de config.yaml. El idioma vigente de cada
  reunión queda en `reuniones.idioma` (NULL en reuniones anteriores: Claude usa el que predomine en la transcripción).
- Automático: un bloque dudoso se transcribe en el idioma dominante; solo una detección clara lo cambia.

## Historial de sugerencias
- Lista única con sugerencias y «Te preguntaron», lo nuevo arriba, sin límite. Se numera por reunión desde #1; dentro
  de cada tanda la primera (la mejor para decir ya) lleva el número más alto.
- Sale de la tabla `copiloto` (`storage.historial_copiloto`); el panel (`agregarAlHistorial` en app.js) numera por
  orden, así que recargar o abrir la ventana compacta da los mismos números. No repite textos idénticos.

## Modelos
- Copiloto en vivo: `claude-haiku-5-5` en modo Normal/Clase; `claude-opus-5-5` (effort low) en Dinámica y Entrevista.
- Minutas, preparación, resolver problema, preguntas: `claude-opus-5-5`.

## Backend de Claude
`backend_claude` en config.yaml: `auto` (API si hay ANTHROPIC_API_KEY; si no, plan Pro/Max vía `claude -p`),
`api` o `claude_code`. El backend de Claude Code (brain._claude_code) pide JSON por prompt y lo valida con Pydantic.

## Datos privados (no van al repo)
`perfil/perfil.md`, `perfil/cursos.yaml`, `config.yaml`, `.env`, `datos/`.

## Reglas del dueño
- Mantener este contexto.md al día.
- Commits a nombre de JalilSynth; no agregar a Claude como contributor ni coautor.
- No inventar logros ni métricas en respuestas sugeridas.

## Pruebas
`python -m unittest discover tests` (idioma e historial; sin Whisper ni Claude reales).

## Estado (24 dic 2026)
- Historial numerado de sugerencias (antes cada actualización reemplazaba a la anterior y se perdían).
- Usada en reuniones reales en Windows. Agregado el idioma por reunión (antes estaba fijo en español).

- `iniciar` detecta si ya hay otro Escriba en el puerto y ofrece cerrarlo (antes el navegador abría el panel viejo).

## Historial (17 dic 2026)
- v0.1.0 construida y probada en Linux con Claude simulado (servidor, sesión, copiloto, resolver, minuta).
