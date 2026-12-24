/* Escriba — interfaz web (vanilla JS, sin dependencias). */
"use strict";

/* ================================================================ utilidades */
const $ = (sel, raiz = document) => raiz.querySelector(sel);
const $$ = (sel, raiz = document) => Array.from(raiz.querySelectorAll(sel));
const COMPACTO = document.documentElement.classList.contains("compacto");

/** Crea un elemento: h("div", {class: "x", onclick: fn}, "texto", otroNodo). El texto siempre va escapado. */
function h(tag, props, ...hijos) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "html") e.innerHTML = v; // solo con HTML ya saneado (md())
    else if (k.startsWith("on") && typeof v === "function") e.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(e.dataset, v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of hijos.flat()) {
    if (c === null || c === undefined || c === false) continue;
    e.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return e;
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function api(ruta, { method = "GET", body } = {}) {
  const opciones = { method, headers: {} };
  if (body !== undefined) {
    opciones.headers["Content-Type"] = "application/json";
    opciones.body = JSON.stringify(body);
  }
  let r;
  try {
    r = await fetch(ruta, opciones);
  } catch {
    throw new Error("No hay conexión con Escriba. ¿Está corriendo el servidor?");
  }
  let datos = null;
  try { datos = await r.json(); } catch { /* sin cuerpo */ }
  if (!r.ok) {
    let msg = `Error ${r.status}`;
    if (datos && datos.detail) {
      msg = typeof datos.detail === "string"
        ? datos.detail
        : (Array.isArray(datos.detail) ? datos.detail.map((d) => d.msg || JSON.stringify(d)).join("; ") : JSON.stringify(datos.detail));
    }
    const err = new Error(msg);
    err.status = r.status;
    throw err;
  }
  return datos;
}

function parseFecha(s) {
  if (!s) return null;
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) {
    const [y, m, d] = s.split("-").map(Number);
    return new Date(y, m - 1, d);
  }
  const d = new Date(s);
  return isNaN(d) ? null : d;
}
const LOCALE = "es-MX";
function fmtFechaHora(s) {
  const d = parseFecha(s);
  if (!d) return "";
  return d.toLocaleString(LOCALE, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}
function fmtHora(s) {
  const d = parseFecha(s);
  return d ? d.toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" }) : "";
}
function fmtDia(s) {
  const d = parseFecha(s);
  if (!d) return "";
  const hoy = new Date(); hoy.setHours(0, 0, 0, 0);
  const dia = new Date(d); dia.setHours(0, 0, 0, 0);
  const dif = Math.round((dia - hoy) / 86400000);
  if (dif === 0) return "Hoy";
  if (dif === 1) return "Mañana";
  if (dif === -1) return "Ayer";
  return d.toLocaleDateString(LOCALE, { weekday: "short", day: "numeric", month: "short" });
}
function fmtRelativo(s) {
  const d = parseFecha(s);
  if (!d) return "";
  const min = Math.round((d - Date.now()) / 60000);
  if (min < -1) return min > -60 ? `hace ${-min} min` : "";
  if (min <= 1) return "ahora";
  if (min < 60) return `en ${min} min`;
  const h_ = Math.floor(min / 60);
  return h_ < 24 ? `en ${h_} h ${min % 60 ? (min % 60) + " min" : ""}`.trim() : "";
}
function mmss(seg) {
  seg = Math.max(0, Math.floor(seg || 0));
  const h_ = Math.floor(seg / 3600), m = Math.floor((seg % 3600) / 60), s = seg % 60;
  const p = (n) => String(n).padStart(2, "0");
  return h_ ? `${h_}:${p(m)}:${p(s)}` : `${p(m)}:${p(s)}`;
}
function duracion(inicio, fin) {
  const a = parseFecha(inicio), b = parseFecha(fin);
  if (!a || !b) return "";
  const min = Math.round((b - a) / 60000);
  return min < 60 ? `${min} min` : `${Math.floor(min / 60)} h ${min % 60} min`;
}

async function copiar(texto, boton) {
  try {
    await navigator.clipboard.writeText(texto);
  } catch {
    const ta = h("textarea", { style: "position:fixed;opacity:0" });
    ta.value = texto;
    document.body.append(ta);
    ta.select();
    try { document.execCommand("copy"); } finally { ta.remove(); }
  }
  if (boton) {
    const antes = boton.textContent;
    boton.textContent = "Copiado";
    boton.classList.add("ok");
    setTimeout(() => { boton.textContent = antes; boton.classList.remove("ok"); }, 1400);
  }
}

function conCarga(boton, promesa) {
  if (boton) { boton.disabled = true; boton.classList.add("cargando"); }
  return Promise.resolve(promesa).finally(() => {
    if (boton) { boton.disabled = false; boton.classList.remove("cargando"); }
  });
}

/* ================================================================ markdown seguro */
/* Escapa TODO el HTML primero y luego aplica un subconjunto de markdown. */
function mdInline(texto) {
  const codigos = [];
  let s = esc(texto).replace(/`([^`]+)`/g, (_, c) => {
    codigos.push(c);
    return `\u0000${codigos.length - 1}\u0000`;
  });
  s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, etiqueta, url) =>
    /^(https?:\/\/|mailto:)/i.test(url)
      ? `<a href="${url}" target="_blank" rel="noopener noreferrer">${etiqueta}</a>`
      : etiqueta);
  s = s.replace(/\*\*(?=\S)([\s\S]*?\S)\*\*/g, "<strong>$1</strong>")
       .replace(/__(?=\S)([\s\S]*?\S)__/g, "<strong>$1</strong>")
       .replace(/(^|[^*\w])\*(?=\S)([^*]*?\S)\*(?!\*)/g, "$1<em>$2</em>")
       .replace(/(^|[^_\w])_(?=\S)([^_]*?\S)_(?![_\w])/g, "$1<em>$2</em>")
       .replace(/~~(?=\S)([\s\S]*?\S)~~/g, "<del>$1</del>");
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${codigos[Number(i)]}</code>`);
}

const RE_LISTA = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
const RE_SEP_TABLA = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

function celdas(linea) {
  return linea.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
}

function md(fuente) {
  const lineas = String(fuente ?? "").replace(/\r\n?/g, "\n").split("\n");
  const out = [];
  let i = 0;
  const esInicioBloque = (l, sig) =>
    /^\s*```/.test(l) || /^#{1,6}\s/.test(l) || /^\s*>/.test(l) || RE_LISTA.test(l) ||
    /^\s*([-*_])(\s*\1){2,}\s*$/.test(l) || (l.includes("|") && sig !== undefined && RE_SEP_TABLA.test(sig));

  while (i < lineas.length) {
    const l = lineas[i];
    if (/^\s*```/.test(l)) {
      const cod = [];
      i++;
      while (i < lineas.length && !/^\s*```/.test(lineas[i])) cod.push(lineas[i++]);
      i++;
      out.push(`<pre><code>${esc(cod.join("\n"))}</code></pre>`);
      continue;
    }
    if (!l.trim()) { i++; continue; }
    let m = l.match(/^(#{1,6})\s+(.*?)\s*#*\s*$/);
    if (m) {
      const n = m[1].length;
      out.push(`<h${n}>${mdInline(m[2])}</h${n}>`);
      i++;
      continue;
    }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(l)) { out.push("<hr>"); i++; continue; }
    if (/^\s*>/.test(l)) {
      const cita = [];
      while (i < lineas.length && /^\s*>/.test(lineas[i])) cita.push(lineas[i++].replace(/^\s*>\s?/, ""));
      out.push(`<blockquote>${md(cita.join("\n"))}</blockquote>`);
      continue;
    }
    if (l.includes("|") && i + 1 < lineas.length && RE_SEP_TABLA.test(lineas[i + 1])) {
      const cab = celdas(l);
      i += 2;
      const filas = [];
      while (i < lineas.length && lineas[i].includes("|") && lineas[i].trim()) filas.push(celdas(lineas[i++]));
      out.push("<table><thead><tr>" + cab.map((c) => `<th>${mdInline(c)}</th>`).join("") + "</tr></thead><tbody>" +
        filas.map((f) => "<tr>" + cab.map((_, k) => `<td>${mdInline(f[k] ?? "")}</td>`).join("") + "</tr>").join("") +
        "</tbody></table>");
      continue;
    }
    if (RE_LISTA.test(l)) {
      const items = [];
      while (i < lineas.length) {
        const li = lineas[i];
        const mm = li.match(RE_LISTA);
        if (mm) {
          items.push({ nivel: mm[1].replace(/\t/g, "    ").length, ordenada: /\d/.test(mm[2]), texto: mm[3] });
          i++;
        } else if (!li.trim() && i + 1 < lineas.length && RE_LISTA.test(lineas[i + 1])) {
          i++;
        } else if (/^\s{2,}\S/.test(li) && items.length) {
          items[items.length - 1].texto += " " + li.trim();
          i++;
        } else break;
      }
      out.push(renderLista(items));
      continue;
    }
    const parrafo = [];
    while (i < lineas.length && lineas[i].trim() && !(parrafo.length && esInicioBloque(lineas[i], lineas[i + 1]))) {
      parrafo.push(lineas[i++].trim());
    }
    out.push(`<p>${parrafo.map(mdInline).join("<br>")}</p>`);
  }
  return out.join("\n");
}

function renderLista(items) {
  let html = "";
  const pila = [];
  for (const it of items) {
    while (pila.length && it.nivel < pila[pila.length - 1].nivel) {
      html += `</li></${pila.pop().tag}>`;
    }
    const tag = it.ordenada ? "ol" : "ul";
    if (pila.length && it.nivel === pila[pila.length - 1].nivel && pila[pila.length - 1].tag !== tag) {
      html += `</li></${pila.pop().tag}>`; // cambia de viñetas a números (o al revés) en el mismo nivel
    }
    if (!pila.length || it.nivel > pila[pila.length - 1].nivel) {
      html += `<${tag}>`;
      pila.push({ nivel: it.nivel, tag });
    } else {
      html += "</li>";
    }
    const chk = it.texto.match(/^\[( |x|X)\]\s+(.*)$/);
    html += chk
      ? `<li class="check">${chk[1] === " " ? "☐" : "☑"} ${mdInline(chk[2])}`
      : `<li>${mdInline(it.texto)}`;
  }
  while (pila.length) html += `</li></${pila.pop().tag}>`;
  return html;
}

/* ================================================================ toasts y modal */
function toast(texto, { nivel = "info", accion = null, ms = 6000 } = {}) {
  const t = h("div", { class: `toast ${nivel}`, role: nivel === "error" ? "alert" : "status" },
    h("span", { class: "txt" }, texto));
  if (accion) {
    t.append(h("button", { class: "btn btn-sec btn-chico", onclick: () => { accion.fn(); t.remove(); } }, accion.texto));
  }
  t.append(h("button", { class: "btn btn-sec btn-chico", "aria-label": "Cerrar", onclick: () => t.remove() }, "×"));
  $("#toasts").append(t);
  if (ms) setTimeout(() => t.remove(), ms);
  const todos = $$("#toasts .toast");
  if (todos.length > 4) todos[0].remove();
}

const modal = { id: 0, texto: "" };
function abrirModal(titulo, markdown = null, textoPensando = "Pensando…") {
  modal.id++;
  modal.texto = markdown || "";
  $("#modalTitulo").textContent = titulo;
  $("#modalCuerpo").innerHTML = markdown === null ? `<p class="pensando">${esc(textoPensando)}</p>` : md(markdown);
  $("#modal").classList.remove("oculto");
  $("#modalCuerpo").scrollTop = 0;
  return modal.id;
}
function llenarModal(id, markdown) {
  if (id !== modal.id || $("#modal").classList.contains("oculto")) return;
  modal.texto = markdown || "";
  $("#modalCuerpo").innerHTML = md(markdown || "_(sin contenido)_");
}
function errorModal(id, err) {
  if (id !== modal.id) return;
  $("#modalCuerpo").innerHTML = `<p class="vacio">${esc(err.message || err)}</p>`;
}
function cerrarModal() { $("#modal").classList.add("oculto"); modal.id++; }
const modalAbierto = () => !$("#modal").classList.contains("oculto");

$("#modalCerrar").addEventListener("click", cerrarModal);
$("#modalCopiar").addEventListener("click", (e) => copiar(modal.texto, e.currentTarget));
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") cerrarModal(); });

/* ================================================================ pestañas */
const PESTANAS = ["vivo", "preparar", "clases", "historial"];
let pestanaActual = "vivo";
function activarTab(nombre) {
  if (!PESTANAS.includes(nombre)) nombre = "vivo";
  if (COMPACTO) nombre = "vivo";
  pestanaActual = nombre;
  $$(".pestana").forEach((b) => {
    const on = b.dataset.tab === nombre;
    b.classList.toggle("activa", on);
    b.setAttribute("aria-selected", on);
  });
  $$(".vista").forEach((v) => v.classList.toggle("activa", v.id === `vista-${nombre}`));
  if (location.hash.slice(1) !== nombre) history.replaceState(null, "", (nombre === "vivo" ? location.pathname + location.search : "#" + nombre));
  if (nombre === "preparar") { cargarPreparaciones().then(cargarProximos); }
  if (nombre === "clases") { cargarCursos().then(() => { cargarTareas(); if (!repaso.cargado) cargarRepaso(); }); }
  if (nombre === "historial") cargarReuniones();
}
$$(".pestana").forEach((b) => b.addEventListener("click", () => activarTab(b.dataset.tab)));

/* ================================================================ estado de la sesión */
const st = {
  estado: { grabando: false, reunion: null, modo: "normal", auto: false },
  reunionId: null,
  inicioMs: null,
  modoAnterior: "normal",
  rehidratar: false,
  hidratando: false,
  bufferEventos: [],
  segIds: new Set(),
  pegado: true,
  copilotoMs: null,
  pensandoHasta: 0,
  sugNumero: 0,
  sugSinVer: 0,
  sugClaves: new Set(),
  sugLotes: new Set(),
  alertaPrev: null,
  pedidos: { resumen: 0, respuesta: 0, preparacion: 0 },
};

function aplicarEstado(e) {
  e = e || {};
  st.estado = { ...st.estado, ...e };
  const grabando = !!e.grabando;
  const reunion = e.reunion || null;
  document.body.classList.toggle("grabando", grabando);

  const titulo = reunion ? reunion.titulo : (e.disponible === false ? "Sesión no disponible" : "Sin sesión");
  $("#sesionTitulo").textContent = grabando ? titulo : (reunion ? `${titulo} (detenida)` : titulo);
  $("#sesionTitulo").title = titulo;
  st.inicioMs = !grabando ? null
    : (typeof e.duracion_s === "number" && e.duracion_s > 0) ? Date.now() - e.duracion_s * 1000
    : (reunion && parseFecha(reunion.inicio)?.getTime()) || Date.now();
  if (!grabando) $("#recTiempo").textContent = "--:--";

  const btn = $("#btnSesion");
  btn.classList.remove("confirmar");
  btn.classList.toggle("btn-detener", grabando);
  btn.classList.toggle("btn-iniciar", !grabando);
  btn.textContent = grabando ? "Detener" : "Iniciar";
  $("#inicioSesion").classList.toggle("oculto", grabando);

  pintarModo(e.modo || "normal");
  pintarIdioma(e.idioma, e.idioma_actual);
  $("#autoToggle").checked = !!e.auto;

  if (reunion && reunion.id && (reunion.id !== st.reunionId || st.rehidratar)) {
    st.rehidratar = false;
    hidratar(reunion.id, reunion.id !== st.reunionId);
  }
}

function pintarModo(modo) {
  st.estado.modo = modo;
  $$(".modo").forEach((b) => {
    const on = b.dataset.modo === modo;
    b.classList.toggle("activo", on);
    b.setAttribute("aria-checked", on);
  });
  document.body.classList.toggle("modo-dinamica-activo", modo === "dinamica");
  document.body.classList.toggle("modo-entrevista", modo === "entrevista");
}

function pintarIdioma(idioma, actual) {
  $("#idiomaCtl").classList.toggle("oculto", !idioma);
  if (!idioma) return;
  const sel = $("#idiomaSel");
  sel.options[0].textContent = idioma === "auto" && actual ? `Automático (${actual})` : "Automático";
  sel.value = idioma;
}

async function cargarIdiomas() {
  const sel = $("#idiomaSel");
  try {
    const { frecuentes, todos } = await api("/api/idiomas");
    [["Frecuentes", frecuentes], ["Todos", todos]].forEach(([titulo, lista]) => {
      const grupo = document.createElement("optgroup");
      grupo.label = titulo;
      lista.forEach((i) => grupo.append(new Option(i.nombre, i.codigo)));
      sel.append(grupo);
    });
    pintarIdioma(st.estado.idioma, st.estado.idioma_actual);
  } catch (err) {
    toast(`No pude cargar los idiomas: ${err.message}`, { nivel: "error" });
  }
}

async function cambiarIdioma(idioma) {
  const { idioma: previo, idioma_actual: actual } = st.estado;
  try {
    await api("/api/idioma", { method: "POST", body: { idioma } });
    st.estado.idioma = idioma;
    toast(idioma === "auto" ? "Escriba detectará el idioma de la reunión."
      : `Idioma: ${$("#idiomaSel").selectedOptions[0].textContent}.`, { ms: 3500 });
  } catch (err) {
    pintarIdioma(previo, actual);
    toast(`No pude cambiar el idioma: ${err.message}`, { nivel: "error" });
  }
}

async function hidratar(reunionId, nueva) {
  st.reunionId = reunionId;
  st.hidratando = true;
  st.bufferEventos = [];
  try {
    const r = await api(`/api/reuniones/${reunionId}`);
    limpiarTranscripcion();
    if (nueva) limpiarCopiloto();
    (r.segmentos || []).forEach((s) => agregarSegmento(s, false));
    irAbajo();
    // Se rehace completo para incluir lo que llegó mientras el panel estuvo desconectado.
    const { scrollTop } = feed;
    vaciarHistorial();
    (r.copiloto_historial || []).forEach(agregarAlHistorial);
    feed.scrollTop = nueva ? 0 : scrollTop;
    if (r.copiloto) renderCopiloto(r.copiloto, false);
  } catch (err) {
    toast(`No pude cargar la reunión: ${err.message}`, { nivel: "error" });
  } finally {
    st.hidratando = false;
    const pendientes = st.bufferEventos;
    st.bufferEventos = [];
    pendientes.forEach(manejarEvento);
  }
}

setInterval(() => {
  if (st.inicioMs) $("#recTiempo").textContent = mmss((Date.now() - st.inicioMs) / 1000);
  actualizarFrescura();
}, 1000);

/* ================================================================ transcripción */
const cont = $("#transcripcion");
cont.addEventListener("scroll", () => {
  st.pegado = cont.scrollTop + cont.clientHeight >= cont.scrollHeight - 40;
  if (st.pegado) $("#btnNuevos").classList.add("oculto");
});
$("#btnNuevos").addEventListener("click", irAbajo);

function irAbajo() {
  cont.scrollTop = cont.scrollHeight;
  st.pegado = true;
  $("#btnNuevos").classList.add("oculto");
}

function limpiarTranscripcion() {
  st.segIds.clear();
  cont.replaceChildren(h("p", { class: "vacio", id: "transcripcionVacia" }, "La transcripción aparecerá aquí cuando empiece la reunión."));
}

/** Crea/extiende burbujas. Une segmentos seguidos del mismo hablante (pausas < 20 s). */
function burbujaEn(contenedor, s) {
  const quien = s.hablante === "yo" ? "yo" : "ellos";
  const ultima = contenedor.lastElementChild;
  if (ultima && ultima.classList.contains("burbuja") && ultima.dataset.hablante === quien &&
      (Number(s.t_inicio) - Number(ultima.dataset.tfin || 0)) < 20) {
    ultima.append(" ", h("span", { "data-seg": s.id }, s.texto));
    ultima.dataset.tfin = s.t_fin;
    return ultima;
  }
  const b = h("div", { class: `burbuja ${quien}`, dataset: { hablante: quien, tfin: s.t_fin } },
    h("span", { class: "meta" }, `${quien === "yo" ? "Yo" : "Ellos"} · ${mmss(s.t_inicio)}`),
    h("span", { "data-seg": s.id }, s.texto));
  contenedor.append(b);
  return b;
}

function agregarSegmento(s, desplazar = true) {
  if (!s || st.segIds.has(s.id)) return;
  st.segIds.add(s.id);
  $("#transcripcionVacia")?.remove();
  const estabaPegado = st.pegado;
  burbujaEn(cont, s);
  if (!desplazar) return;
  if (estabaPegado) cont.scrollTop = cont.scrollHeight;
  else $("#btnNuevos").classList.remove("oculto");
}

/* ================================================================ copiloto */
const TIPOS_SUG = {
  aportar: "Aportar", preguntar: "Preguntar", resolver: "Resolver", conectar: "Conectar", resumir: "Resumir",
  respuesta: "Te preguntaron",
};

/* Historial de sugerencias: cada actualización del copiloto es un lote que entra arriba y ya no se borra.
   La numeración sale solo del orden de los lotes, así que se conserva al recargar el panel. */
const feed = $("#sugerencias");
feed.addEventListener("scroll", () => { if (feed.scrollTop < 40) marcarNuevas(0); });
$("#btnNuevasSug").addEventListener("click", () => { feed.scrollTop = 0; marcarNuevas(0); });

function marcarNuevas(n) {
  st.sugSinVer = n;
  $("#btnNuevasSug").textContent = n === 1 ? "1 nueva ↑" : `${n} nuevas ↑`;
  $("#btnNuevasSug").classList.toggle("oculto", !n);
}

function vaciarHistorial() {
  st.sugNumero = 0;
  st.sugClaves.clear();
  st.sugLotes.clear();
  feed.replaceChildren(h("p", { class: "vacio" }, "Las sugerencias aparecerán aquí, la más nueva arriba. Pulsa «Sugerir ya» (S) si las necesitas ahora."));
  marcarNuevas(0);
}

/** Preguntas que te hicieron y sugerencias de un lote, en orden de prioridad. */
function elementosDeLote(d) {
  const lista = (x) => (Array.isArray(x) ? x : []);
  return [
    ...lista(d.preguntas_para_mi).filter((p) => p && (p.pregunta || p.respuesta_sugerida))
      .map((p) => ({ tipo: "respuesta", pregunta: p.pregunta, texto: p.respuesta_sugerida || "" })),
    ...lista(d.sugerencias_participacion).filter((s) => s && s.texto),
  ];
}

function tarjetaSugerencia(s, numero, hora) {
  const tipo = TIPOS_SUG[s.tipo] ? s.tipo : "aportar";
  return h("article", { class: `sug t-${tipo}` },
    h("div", { class: "sug-cab" },
      h("span", { class: "numero" }, `#${numero}`),
      h("span", { class: "tipo" }, TIPOS_SUG[tipo]),
      h("span", { class: "hora" }, hora)),
    s.pregunta ? h("p", { class: "q" }, `«${s.pregunta}»`) : null,
    s.texto ? h("p", { class: "texto" }, s.texto) : null,
    s.por_que ? h("span", { class: "porque" }, s.por_que) : null,
    s.texto ? h("button", { class: "btn btn-sec btn-chico copiar", onclick: (e) => copiar(s.texto, e.currentTarget) }, "Copiar") : null);
}

function agregarAlHistorial(d) {
  if (d.copiloto_id != null) {
    if (st.sugLotes.has(d.copiloto_id)) return;
    st.sugLotes.add(d.copiloto_id);
  }
  const nuevos = elementosDeLote(d).filter((s) => {
    const clave = JSON.stringify([s.pregunta || "", s.texto]);
    return !st.sugClaves.has(clave) && st.sugClaves.add(clave);
  });
  if (!nuevos.length) return;

  const fecha = parseFecha(d.creado) || new Date();
  const hora = `${String(fecha.getHours()).padStart(2, "0")}:${String(fecha.getMinutes()).padStart(2, "0")}`;
  // La primera del lote es la mejor para decir ya: va arriba y lleva el número más alto.
  st.sugNumero += nuevos.length;
  const lote = h("div", { class: "lote" }, ...nuevos.map((s, i) => tarjetaSugerencia(s, st.sugNumero - i, hora)));

  // Si estás leyendo una anterior, esa tarjeta no se mueve de su sitio.
  const leyendo = feed.scrollTop >= 40;
  const borde = feed.getBoundingClientRect().top;
  const ancla = leyendo ? $$(".sug", feed).find((x) => x.getBoundingClientRect().bottom > borde) : null;
  const antes = ancla?.getBoundingClientRect().top;
  $(".vacio", feed)?.remove();
  feed.prepend(lote);
  if (ancla) {
    feed.scrollTop += ancla.getBoundingClientRect().top - antes;
    marcarNuevas(st.sugSinVer + nuevos.length);
  } else {
    feed.scrollTop = 0;
  }
}

function limpiarCopiloto() {
  vaciarHistorial();
  st.alertaPrev = null;
  st.copilotoMs = null;
  $("#alerta").classList.add("oculto");
  ["#bloqueContexto", "#bloqueIdeas", "#bloqueTerminos", "#bloquePendientes"]
    .forEach((s) => $(s).classList.add("oculto"));
}

function renderCopiloto(d, nuevo = true) {
  if (!d) return;
  // Alerta
  const alerta = $("#alerta");
  if (d.alerta) {
    alerta.textContent = d.alerta;
    alerta.classList.remove("oculto");
    if (d.alerta !== st.alertaPrev) {
      alerta.classList.remove("nueva");
      void alerta.offsetWidth; // reinicia la animación
      alerta.classList.add("nueva");
    }
  } else {
    alerta.classList.add("oculto");
  }
  st.alertaPrev = d.alerta || null;

  if (nuevo) agregarAlHistorial(d);

  // Tema y resumen
  $("#tema").textContent = d.tema_actual || "";
  $("#resumen").textContent = d.resumen || "";
  $("#bloqueContexto").classList.toggle("oculto", !(d.tema_actual || d.resumen));

  // Ideas, términos, pendientes
  const lista = (sel, bloque, arr) => {
    const items = (Array.isArray(arr) ? arr : []).filter(Boolean);
    $(bloque).classList.toggle("oculto", !items.length);
    $(sel).replaceChildren(...items.map((x) => h("li", {}, typeof x === "string" ? x : JSON.stringify(x))));
  };
  lista("#ideas", "#bloqueIdeas", d.ideas_clave);
  lista("#pendientes", "#bloquePendientes", d.pendientes);
  const terms = (Array.isArray(d.terminos) ? d.terminos : []).filter((t) => t && t.termino);
  $("#bloqueTerminos").classList.toggle("oculto", !terms.length);
  $("#terminos").replaceChildren(...terms.flatMap((t) => [h("dt", {}, t.termino), h("dd", {}, t.explicacion || "")]));

  st.copilotoMs = nuevo ? Date.now() : (parseFecha(d.creado)?.getTime() ?? Date.now());
  st.pensandoHasta = 0;
  actualizarFrescura();
}

function actualizarFrescura() {
  const f = $("#frescura");
  if (Date.now() < st.pensandoHasta) {
    f.textContent = "Pensando…";
    f.classList.add("pensando");
    return;
  }
  f.classList.remove("pensando");
  if (!st.copilotoMs) { f.textContent = ""; return; }
  const s = Math.round((Date.now() - st.copilotoMs) / 1000);
  f.textContent = s < 5 ? "recién" : s < 60 ? `hace ${s} s` : `hace ${Math.floor(s / 60)} min`;
}

/* ================================================================ acciones en vivo */
async function sugerirYa() {
  const btn = $("#btnSugerir");
  try {
    await conCarga(btn, api("/api/copiloto/ahora", { method: "POST" }));
    st.pensandoHasta = Date.now() + 45000;
    actualizarFrescura();
  } catch (err) {
    toast(err.message, { nivel: "error" });
  }
}

async function resumir(minutos) {
  st.pedidos.resumen = Date.now();
  const id = abrirModal(`Resumen · últimos ${minutos} min`, null, "Resumiendo…");
  try {
    const r = await api("/api/resumir", { method: "POST", body: { minutos } });
    llenarModal(id, r.markdown);
  } catch (err) {
    errorModal(id, err);
  } finally {
    st.pedidos.resumen = Date.now();
  }
}

async function resolverProblema() {
  st.pedidos.respuesta = Date.now();
  const id = abrirModal("Resolver problema", null, "Pensando con calma…");
  try {
    const r = await api("/api/resolver", { method: "POST", body: { minutos: 4 } });
    llenarModal(id, r.markdown);
  } catch (err) {
    errorModal(id, err);
  } finally {
    st.pedidos.respuesta = Date.now();
  }
}

async function preguntar(texto) {
  texto = (texto || "").trim();
  if (!texto) return;
  st.pedidos.respuesta = Date.now();
  const id = abrirModal(texto, null, "Buscando la respuesta…");
  try {
    const r = await api("/api/preguntar", { method: "POST", body: { pregunta: texto } });
    llenarModal(id, r.markdown);
  } catch (err) {
    errorModal(id, err);
  } finally {
    st.pedidos.respuesta = Date.now();
  }
}

async function cambiarModo(modo) {
  const previo = st.estado.modo;
  if (modo === previo) return;
  if (modo !== "dinamica") st.modoAnterior = modo;
  pintarModo(modo);
  try {
    await api("/api/modo", { method: "POST", body: { modo } });
    if (modo === "dinamica") toast("Modo Dinámica: sugerencias de participación cada ~25 s.", { ms: 3500 });
  } catch (err) {
    pintarModo(previo);
    toast(`No pude cambiar el modo: ${err.message}`, { nivel: "error" });
  }
}

function alternarDinamica() {
  cambiarModo(st.estado.modo === "dinamica" ? (st.modoAnterior || "normal") : "dinamica");
}

async function iniciarSesion() {
  const titulo = $("#iniciarTitulo").value.trim();
  const modo = st.estado.modo;
  let tipo = $("#iniciarTipo").value;
  if (tipo === "reunion" && (modo === "entrevista" || modo === "clase")) tipo = modo;
  const btn = $("#btnSesion");
  try {
    const r = await conCarga(btn, api("/api/sesion/iniciar", { method: "POST", body: { titulo, tipo } }));
    $("#iniciarTitulo").value = "";
    if (r && r.estado) aplicarEstado(r.estado);
    toast("Grabando. Recuerda avisar a los participantes que tomas notas.", { nivel: "exito", ms: 8000 });
  } catch (err) {
    toast(`No pude iniciar: ${err.message}`, { nivel: "error" });
  }
}

let temporizadorConfirmar = null;
async function botonSesion() {
  const btn = $("#btnSesion");
  if (!st.estado.grabando) return iniciarSesion();
  // Detener pide un segundo clic: evita cortar una entrevista por accidente.
  if (!btn.classList.contains("confirmar")) {
    btn.classList.add("confirmar");
    btn.textContent = "¿Detener?";
    clearTimeout(temporizadorConfirmar);
    temporizadorConfirmar = setTimeout(() => {
      btn.classList.remove("confirmar");
      if (st.estado.grabando) btn.textContent = "Detener";
    }, 3000);
    return;
  }
  clearTimeout(temporizadorConfirmar);
  try {
    const r = await conCarga(btn, api("/api/sesion/detener", { method: "POST", body: { generar_minuta: true } }));
    if (r && r.estado) aplicarEstado(r.estado);
    toast("Sesión detenida. La minuta se está generando…", { ms: 5000 });
  } catch (err) {
    aplicarEstado(st.estado);
    toast(`No pude detener: ${err.message}`, { nivel: "error" });
  }
}

$("#btnSesion").addEventListener("click", botonSesion);
$("#iniciarForm").addEventListener("submit", (e) => { e.preventDefault(); iniciarSesion(); });
$("#btnSugerir").addEventListener("click", sugerirYa);
$("#btnResolver")?.addEventListener("click", resolverProblema);
$$("[data-resumir]").forEach((b) => b.addEventListener("click", () => resumir(Number(b.dataset.resumir))));
$$(".modo").forEach((b) => b.addEventListener("click", () => cambiarModo(b.dataset.modo)));
$("#idiomaSel").addEventListener("change", (e) => cambiarIdioma(e.target.value));
cargarIdiomas();
$("#preguntaForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const inp = $("#preguntaInput");
  preguntar(inp.value);
  inp.value = "";
  inp.blur();
});
$("#autoToggle").addEventListener("change", async (e) => {
  const activo = e.target.checked;
  try {
    await api("/api/auto", { method: "POST", body: { activo } });
    toast(activo ? "Auto-detección activada: grabaré cuando abras Teams o Meet." : "Auto-detección desactivada.", { ms: 3500 });
  } catch (err) {
    e.target.checked = !activo;
    toast(`No pude cambiar la auto-detección: ${err.message}`, { nivel: "error" });
  }
});

/* ================================================================ atajos */
document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const t = e.target;
  const escribiendo = t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));
  if (e.key === "Escape") {
    if (modalAbierto()) { cerrarModal(); e.preventDefault(); }
    else if (escribiendo) t.blur();
    return;
  }
  if (escribiendo) return;

  if (pestanaActual === "clases" && !modalAbierto() && teclaRepaso(e)) return;

  const k = e.key.toLowerCase();
  if (k === "s") { e.preventDefault(); sugerirYa(); }
  else if (k === "r") { e.preventDefault(); resumir(5); }
  else if (k === "d") { e.preventDefault(); alternarDinamica(); }
  else if (k === "l") { e.preventDefault(); resolverProblema(); }
  else if (e.key === "/") {
    e.preventDefault();
    if (modalAbierto()) cerrarModal();
    if (COMPACTO) { const q = prompt("Pregúntale a Escriba:"); if (q) preguntar(q); return; }
    activarTab("vivo");
    $("#preguntaInput").focus();
  }
});

/* ================================================================ WebSocket */
const ws = { sock: null, intentos: 0, ping: null, primera: true, avisoTimer: null };

function conectarWS() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  let sock;
  try {
    sock = new WebSocket(`${proto}//${location.host}/ws`);
  } catch {
    return programarReconexion();
  }
  ws.sock = sock;
  sock.onopen = () => {
    ws.intentos = 0;
    clearTimeout(ws.avisoTimer);
    $("#conexion").classList.add("oculto");
    if (!ws.primera) st.rehidratar = true; // pudimos perder segmentos mientras no había conexión
    ws.primera = false;
    clearInterval(ws.ping);
    ws.ping = setInterval(() => { if (sock.readyState === 1) sock.send("ping"); }, 25000);
  };
  sock.onmessage = (m) => {
    let ev;
    try { ev = JSON.parse(m.data); } catch { return; }
    manejarEvento(ev);
  };
  sock.onclose = () => {
    clearInterval(ws.ping);
    if (ws.sock === sock) programarReconexion();
  };
  sock.onerror = () => { try { sock.close(); } catch { /* nada */ } };
}

function programarReconexion() {
  clearTimeout(ws.avisoTimer);
  ws.avisoTimer = setTimeout(() => $("#conexion").classList.remove("oculto"), 1500);
  const espera = Math.min(1000 * 2 ** ws.intentos, 10000);
  ws.intentos++;
  setTimeout(conectarWS, espera);
}

const reciente = (ms) => Date.now() - ms < 90000;

function manejarEvento(ev) {
  if (!ev || !ev.tipo) return;
  const d = ev.datos || {};
  if (st.hidratando && (ev.tipo === "segmento" || ev.tipo === "copiloto")) {
    st.bufferEventos.push(ev);
    return;
  }
  switch (ev.tipo) {
    case "estado":
      aplicarEstado(d);
      break;
    case "segmento":
      if (st.reunionId == null || d.reunion_id === st.reunionId) agregarSegmento(d);
      break;
    case "copiloto":
      if (d.reunion_id == null || d.reunion_id === st.reunionId) renderCopiloto(d, true);
      break;
    case "resumen":
      if (!reciente(st.pedidos.resumen) && d.markdown) {
        toast(`Resumen de los últimos ${d.minutos ?? "?"} min listo.`, {
          accion: { texto: "Ver", fn: () => abrirModal(`Resumen · últimos ${d.minutos ?? "?"} min`, d.markdown) },
        });
      }
      break;
    case "respuesta":
      if (!reciente(st.pedidos.respuesta) && d.markdown) {
        toast("Respuesta lista.", { accion: { texto: "Ver", fn: () => abrirModal(d.pregunta || "Respuesta", d.markdown) } });
      }
      break;
    case "minuta":
      toast("La minuta está lista.", {
        nivel: "exito", ms: 12000,
        accion: { texto: "Ver", fn: () => { activarTab("historial"); verReunion(d.reunion_id); } },
      });
      if (pestanaActual === "historial") {
        cargarReuniones();
        if (hist.actual === d.reunion_id) verReunion(d.reunion_id);
      }
      break;
    case "preparacion":
      if (!reciente(st.pedidos.preparacion)) {
        toast(`Preparación lista: ${d.titulo || ""}`, {
          nivel: "exito", ms: 12000,
          accion: d.markdown ? { texto: "Ver", fn: () => abrirModal(d.titulo || "Preparación", d.markdown) } : null,
        });
      }
      if (pestanaActual === "preparar") cargarPreparaciones().then(() => renderProximos());
      break;
    case "aviso":
      toast(d.texto || "", { nivel: d.nivel === "error" ? "error" : "info", ms: d.nivel === "error" ? 10000 : 6000 });
      break;
    default:
      break;
  }
}

/* ================================================================ Prepararme */
const prep = { lista: [], eventos: [], errorCal: null };

async function cargarPreparaciones() {
  try {
    prep.lista = await api("/api/preparaciones");
  } catch (err) {
    prep.lista = [];
    $("#preparaciones").replaceChildren(h("p", { class: "vacio" }, err.message));
    return;
  }
  const cont_ = $("#preparaciones");
  if (!prep.lista.length) {
    cont_.replaceChildren(h("p", { class: "vacio" }, "Aún no hay preparaciones. Pulsa «Preparar» en un evento o usa el formulario."));
    return;
  }
  cont_.replaceChildren(...prep.lista.map((p) => h("button", {
    class: "fila", onclick: () => abrirModal(p.titulo, p.contenido_md),
  },
    h("span", { class: "titulo" }, p.titulo),
    h("span", { class: "sub" }, [p.inicio ? `Evento: ${fmtFechaHora(p.inicio)}` : null, `Preparada ${fmtFechaHora(p.creado)}`].filter(Boolean).join(" · ")))));
}

async function cargarProximos() {
  $("#proximos").replaceChildren(h("p", { class: "vacio" }, "Cargando calendario…"));
  try {
    prep.eventos = await api("/api/calendario/proximos");
    prep.errorCal = null;
  } catch (err) {
    prep.eventos = [];
    prep.errorCal = err.status === 503
      ? `El calendario no está disponible (${err.message}). Revisa «calendarios_ics» en config.yaml.`
      : err.message;
  }
  renderProximos();
}

function textoAsistentes(a) {
  if (!Array.isArray(a)) return [];
  return a.map((x) => (typeof x === "string" ? x : (x && (x.nombre || x.email || x.name)) || "")).filter(Boolean);
}

function renderProximos() {
  const cont_ = $("#proximos");
  if (prep.errorCal) { cont_.replaceChildren(h("p", { class: "vacio" }, prep.errorCal)); return; }
  if (!prep.eventos.length) { cont_.replaceChildren(h("p", { class: "vacio" }, "No hay eventos en las próximas 48 horas.")); return; }
  cont_.replaceChildren(...prep.eventos.map((ev) => {
    const guardada = ev.uid ? prep.lista.find((p) => p.evento_uid === ev.uid) : null;
    const asis = textoAsistentes(ev.asistentes);
    const rel = fmtRelativo(ev.inicio);
    const btnPrep = h("button", { class: `btn ${guardada ? "btn-sec" : "btn-primario"} btn-chico` }, guardada ? "Rehacer" : "Preparar");
    btnPrep.addEventListener("click", () => prepararEvento(ev, btnPrep));
    return h("div", { class: "evento" },
      h("div", { class: "cuando" }, h("b", {}, fmtHora(ev.inicio)), fmtDia(ev.inicio), rel ? h("div", {}, rel) : null),
      h("div", { class: "info" },
        h("div", { class: "titulo" },
          ev.plataforma ? h("span", { class: "insignia" }, ev.plataforma) : null,
          guardada ? h("span", { class: "insignia ok" }, "lista") : null,
          ev.titulo || "(sin título)"),
        asis.length ? h("div", { class: "sub" }, `${asis.length} asistente${asis.length === 1 ? "" : "s"}: ${asis.slice(0, 3).join(", ")}${asis.length > 3 ? "…" : ""}`) : null),
      h("div", { style: "display:flex;gap:.35rem;flex-wrap:wrap;justify-content:flex-end" },
        guardada ? h("button", { class: "btn btn-sec btn-chico", onclick: () => abrirModal(guardada.titulo, guardada.contenido_md) }, "Ver") : null,
        ev.enlace && /^https?:\/\//i.test(ev.enlace) ? h("a", { class: "btn btn-sec btn-chico", href: ev.enlace, target: "_blank", rel: "noopener noreferrer", style: "text-decoration:none" }, "Unirse") : null,
        btnPrep));
  }));
}

async function pedirPreparacion(cuerpo, boton) {
  st.pedidos.preparacion = Date.now();
  const id = abrirModal(cuerpo.titulo, null, "Preparando tu reunión… (puede tardar un minuto)");
  try {
    const r = await conCarga(boton, api("/api/preparar", { method: "POST", body: cuerpo }));
    llenarModal(id, r.markdown);
    await cargarPreparaciones();
    renderProximos();
    return true;
  } catch (err) {
    errorModal(id, err);
    return false;
  } finally {
    st.pedidos.preparacion = Date.now();
  }
}

function prepararEvento(ev, boton) {
  const inicio = parseFecha(ev.inicio);
  return pedirPreparacion({
    titulo: ev.titulo || "Reunión",
    descripcion: [ev.descripcion, ev.ubicacion ? `Ubicación: ${ev.ubicacion}` : ""].filter(Boolean).join("\n\n"),
    extra: "",
    inicio: inicio ? inicio.toISOString() : null,
    asistentes: textoAsistentes(ev.asistentes),
    evento_uid: ev.uid || null,
  }, boton);
}

$("#prepForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const titulo = $("#prepTitulo").value.trim();
  if (!titulo) return;
  const ok = await pedirPreparacion({
    titulo, descripcion: $("#prepDesc").value.trim(), extra: $("#prepExtra").value.trim(),
  }, $("#prepForm button[type=submit]"));
  if (ok) { $("#prepTitulo").value = ""; $("#prepDesc").value = ""; $("#prepExtra").value = ""; }
});
$("#btnRecargarCal").addEventListener("click", cargarProximos);
$("#btnRecargarPreps").addEventListener("click", () => cargarPreparaciones().then(renderProximos));

/* ================================================================ Clases */
const clases = { cursos: new Map() };

async function cargarCursos() {
  try {
    const lista = await api("/api/cursos");
    clases.cursos = new Map(lista.map((c) => [c.id, c]));
    const sel = $("#tareaCurso");
    const valor = sel.value;
    sel.replaceChildren(h("option", { value: "" }, "Sin curso"), ...lista.map((c) => h("option", { value: c.id }, c.nombre)));
    sel.value = valor;
  } catch { /* sin cursos */ }
}
const nombreCurso = (id) => (id != null && clases.cursos.get(id)?.nombre) || "";

function etiquetaFecha(f) {
  const d = parseFecha(f);
  if (!d) return null;
  const hoy = new Date(); hoy.setHours(0, 0, 0, 0);
  const dia = new Date(d); dia.setHours(0, 0, 0, 0);
  const dif = Math.round((dia - hoy) / 86400000);
  if (dif < 0) return h("span", { class: "vencida" }, `Vencida (${fmtDia(f)})`);
  if (dif <= 1) return h("span", { class: "pronto" }, dif === 0 ? "Vence hoy" : "Vence mañana");
  return h("span", {}, `Vence ${fmtDia(f)}`);
}

async function cargarTareas() {
  const lista = $("#tareas");
  let tareas;
  try {
    tareas = await api(`/api/tareas?estado=${$("#verHechas").checked ? "todas" : "pendiente"}`);
  } catch (err) {
    lista.replaceChildren(h("li", { class: "vacio" }, err.message));
    return;
  }
  if (!tareas.length) { lista.replaceChildren(h("li", { class: "vacio" }, "Nada pendiente. ¡Vas al corriente!")); return; }
  lista.replaceChildren(...tareas.map((t) => {
    const hecha = t.estado === "hecha";
    const chk = h("input", { type: "checkbox", "aria-label": "Marcar como hecha" });
    chk.checked = hecha;
    const li = h("li", { class: `tarea${hecha ? " hecha" : ""}` }, chk,
      h("span", { class: "desc" }, t.descripcion,
        h("span", { class: "sub" }, ...[nombreCurso(t.curso_id), etiquetaFecha(t.fecha_limite), t.responsable && t.responsable !== "yo" ? `Responsable: ${t.responsable}` : null]
          .filter(Boolean).flatMap((x, k) => (k ? [" · ", x] : [x])))));
    chk.addEventListener("change", async () => {
      try {
        await api(`/api/tareas/${t.id}/hecha`, { method: "POST", body: { hecha: chk.checked } });
        li.classList.toggle("hecha", chk.checked);
        if (chk.checked && !$("#verHechas").checked) setTimeout(() => { li.remove(); if (!$("#tareas").children.length) cargarTareas(); }, 700);
      } catch (err) {
        chk.checked = !chk.checked;
        toast(err.message, { nivel: "error" });
      }
    });
    return li;
  }));
}

$("#verHechas").addEventListener("change", cargarTareas);
$("#tareaForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const descripcion = $("#tareaDesc").value.trim();
  if (!descripcion) return;
  const curso = $("#tareaCurso").value;
  try {
    await api("/api/tareas", { method: "POST", body: {
      descripcion, curso_id: curso ? Number(curso) : null, fecha_limite: $("#tareaFecha").value || null, responsable: "yo",
    } });
    $("#tareaDesc").value = ""; $("#tareaFecha").value = "";
    cargarTareas();
  } catch (err) {
    toast(err.message, { nivel: "error" });
  }
});

$("#btnPlan").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  $("#plan").innerHTML = '<p class="pensando">Armando tu plan de estudio…</p>';
  try {
    const r = await conCarga(btn, api("/api/plan"));
    $("#plan").innerHTML = md(r.markdown || "_(sin contenido)_");
    btn.textContent = "Regenerar";
  } catch (err) {
    $("#plan").replaceChildren(h("p", { class: "vacio" }, err.message));
  }
});

/* --- repaso tipo flashcard */
const repaso = { cola: [], actual: null, mostrada: false, cargado: false, hechas: 0, reintentos: new Map() };
const NOTAS = ["Ni idea", "Muy mal", "Mal", "Con esfuerzo", "Bien", "Perfecta"];

async function cargarRepaso() {
  repaso.cargado = true;
  try {
    repaso.cola = await api("/api/tarjetas/hoy");
  } catch (err) {
    $("#repaso").replaceChildren(h("p", { class: "vacio" }, err.message));
    return;
  }
  repaso.hechas = 0;
  repaso.reintentos.clear();
  siguienteTarjeta();
}

function siguienteTarjeta() {
  repaso.actual = repaso.cola.shift() || null;
  repaso.mostrada = false;
  renderTarjeta();
}

function renderTarjeta() {
  const caja = $("#repaso");
  const pendientes = repaso.cola.length + (repaso.actual ? 1 : 0);
  $("#repasoContador").textContent = pendientes ? `${pendientes} por repasar` : "";
  const t = repaso.actual;
  if (!t) {
    caja.replaceChildren(h("div", { class: "flash" },
      h("div", { class: "preg" }, repaso.hechas ? "Listo por hoy." : "No hay tarjetas para hoy."),
      h("div", { class: "muted" }, repaso.hechas ? `Repasaste ${repaso.hechas} tarjeta${repaso.hechas === 1 ? "" : "s"}.` : "Se crean solas a partir de la minuta de cada clase."),
      h("div", {}, h("button", { class: "btn btn-sec btn-chico", onclick: cargarRepaso }, "Volver a cargar"))));
    return;
  }
  const flash = h("div", { class: "flash" },
    nombreCurso(t.curso_id) ? h("div", { class: "curso" }, nombreCurso(t.curso_id)) : null,
    h("div", { class: "preg md", html: md(t.pregunta) }));
  if (repaso.mostrada) {
    flash.append(h("div", { class: "resp md", html: md(t.respuesta) }));
    caja.replaceChildren(flash, h("div", { class: "calificar" },
      ...NOTAS.map((n, k) => h("button", { class: `btn btn-sec c${k}`, title: `Tecla ${k}`, onclick: () => calificar(k) }, h("b", {}, k), n))));
  } else {
    caja.replaceChildren(flash, h("button", { class: "btn btn-primario", onclick: mostrarRespuesta }, "Mostrar respuesta (espacio)"));
  }
}

function mostrarRespuesta() { repaso.mostrada = true; renderTarjeta(); }

async function calificar(calidad) {
  const t = repaso.actual;
  if (!t) return;
  try {
    await api(`/api/tarjetas/${t.id}/calificar`, { method: "POST", body: { calidad } });
  } catch (err) {
    toast(err.message, { nivel: "error" });
    return;
  }
  repaso.hechas++;
  // Si no te la sabías, vuelve al final de la cola (máximo 2 veces por sesión).
  const n = repaso.reintentos.get(t.id) || 0;
  if (calidad < 3 && n < 2) { repaso.reintentos.set(t.id, n + 1); repaso.cola.push(t); }
  siguienteTarjeta();
}

function teclaRepaso(e) {
  if (!repaso.actual) return false;
  if (!repaso.mostrada && (e.key === " " || e.key === "Enter")) { e.preventDefault(); mostrarRespuesta(); return true; }
  if (repaso.mostrada && /^[0-5]$/.test(e.key)) { e.preventDefault(); calificar(Number(e.key)); return true; }
  return false;
}

/* ================================================================ Historial */
const hist = { actual: null, lista: [] };
const TIPO_TXT = { entrevista: "Entrevista", clase: "Clase", reunion: "Reunión" };

async function cargarReuniones() {
  const cont_ = $("#reuniones");
  try {
    hist.lista = await api("/api/reuniones?limite=200");
  } catch (err) {
    cont_.replaceChildren(h("p", { class: "vacio" }, err.message));
    return;
  }
  if (!hist.lista.length) { cont_.replaceChildren(h("p", { class: "vacio" }, "Aún no hay reuniones grabadas.")); return; }
  cont_.replaceChildren(...hist.lista.map((r) => h("button", {
    class: `fila${r.id === hist.actual ? " activa" : ""}`, dataset: { id: r.id }, onclick: () => verReunion(r.id),
  },
    h("span", { class: "titulo" }, r.titulo),
    h("span", { class: "sub" },
      h("span", { class: `insignia ${r.tipo}` }, TIPO_TXT[r.tipo] || r.tipo),
      [fmtFechaHora(r.inicio), r.estado === "en_curso" ? "en curso" : duracion(r.inicio, r.fin)].filter(Boolean).join(" · ")))));
}

function resaltar(texto, q) {
  const palabras = (q.match(/[\p{L}\p{N}_]+/gu) || []).filter((p) => p.length > 1);
  let s = esc(texto);
  if (!palabras.length) return s;
  const re = new RegExp(`(${palabras.map((p) => esc(p).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "giu");
  return s.replace(re, "<mark>$1</mark>");
}

let buscarTimer = null;
async function buscar(q) {
  const caja = $("#resultadosBusqueda");
  q = q.trim();
  if (!q) { caja.classList.add("oculto"); $("#reuniones").classList.remove("oculto"); return; }
  let res;
  try {
    res = await api(`/api/buscar?q=${encodeURIComponent(q)}`);
  } catch (err) {
    caja.replaceChildren(h("p", { class: "vacio" }, err.message));
    caja.classList.remove("oculto");
    return;
  }
  $("#reuniones").classList.add("oculto");
  caja.classList.remove("oculto");
  if (!res.length) { caja.replaceChildren(h("p", { class: "vacio" }, "Sin resultados.")); return; }
  caja.replaceChildren(...res.map((s) => h("button", { class: "fila", onclick: () => verReunion(s.reunion_id, s.id) },
    h("span", { class: "titulo" }, s.titulo),
    h("span", { class: "sub" }, `${fmtFechaHora(s.reunion_inicio)} · ${s.hablante === "yo" ? "Yo" : "Ellos"} · ${mmss(s.t_inicio)}`),
    h("span", { class: "fragmento", html: resaltar(s.texto, q) }))));
}
$("#buscarForm").addEventListener("submit", (e) => { e.preventDefault(); clearTimeout(buscarTimer); buscar($("#buscarInput").value); });
$("#buscarInput").addEventListener("input", (e) => { clearTimeout(buscarTimer); buscarTimer = setTimeout(() => buscar(e.target.value), 350); });

async function verReunion(id, segId = null) {
  if (id == null) return;
  hist.actual = id;
  $$("#reuniones .fila").forEach((f) => f.classList.toggle("activa", Number(f.dataset.id) === id));
  const det = $("#detalle");
  det.replaceChildren(h("p", { class: "pensando" }, "Cargando…"));
  let r;
  try {
    r = await api(`/api/reuniones/${id}`);
  } catch (err) {
    det.replaceChildren(h("p", { class: "vacio" }, err.message));
    return;
  }
  if (hist.actual !== id) return;

  const minutaMd = r.resumen_md || "";
  const cuerpoMinuta = h("div", { class: "md" });
  if (minutaMd) cuerpoMinuta.innerHTML = md(minutaMd);
  else cuerpoMinuta.append(h("p", { class: "vacio" }, r.estado === "en_curso"
    ? "La reunión sigue en curso; la minuta se genera al terminar."
    : "La minuta aún no está lista (o no se generó)."));

  const cuerpoTrans = h("div", { class: "transcripcion-estatica" });
  if (r.segmentos?.length) r.segmentos.forEach((s) => burbujaEn(cuerpoTrans, s));
  else cuerpoTrans.append(h("p", { class: "vacio" }, "Sin transcripción."));

  const subTabs = h("div", { class: "sub-pestanas" });
  const mostrar = (cual) => {
    cuerpoMinuta.classList.toggle("oculto", cual !== "minuta");
    cuerpoTrans.classList.toggle("oculto", cual !== "trans");
    $$("button", subTabs).forEach((b) => b.classList.toggle("activa", b.dataset.cual === cual));
  };
  subTabs.append(
    h("button", { dataset: { cual: "minuta" }, onclick: () => mostrar("minuta") }, "Minuta"),
    h("button", { dataset: { cual: "trans" }, onclick: () => mostrar("trans") }, `Transcripción (${r.segmentos?.length || 0})`));

  const textoTrans = (r.segmentos || []).map((s) => `[${mmss(s.t_inicio)}] ${s.hablante === "yo" ? "Yo" : "Ellos"}: ${s.texto}`).join("\n");
  det.replaceChildren(
    h("div", { class: "detalle-cab" },
      h("div", {},
        h("h2", {}, r.titulo),
        h("div", { class: "muted" },
          h("span", { class: `insignia ${r.tipo}` }, TIPO_TXT[r.tipo] || r.tipo),
          [fmtFechaHora(r.inicio), r.fin ? duracion(r.inicio, r.fin) : "en curso", r.plataforma].filter(Boolean).join(" · "))),
      h("div", { style: "display:flex;gap:.4rem" },
        minutaMd ? h("button", { class: "btn btn-sec btn-chico", onclick: (e) => copiar(minutaMd, e.currentTarget) }, "Copiar minuta") : null,
        textoTrans ? h("button", { class: "btn btn-sec btn-chico", onclick: (e) => copiar(textoTrans, e.currentTarget) }, "Copiar transcripción") : null)),
    subTabs, cuerpoMinuta, cuerpoTrans);

  if (segId != null) {
    mostrar("trans");
    const el = cuerpoTrans.querySelector(`[data-seg="${Number(segId)}"]`);
    if (el) { el.closest(".burbuja")?.classList.add("resaltada"); el.scrollIntoView({ block: "center" }); }
  } else {
    mostrar(minutaMd ? "minuta" : "trans");
  }
}

/* ================================================================ arranque */
if (COMPACTO) document.title = "Escriba · copiloto";
activarTab(location.hash.slice(1) || "vivo");
window.addEventListener("hashchange", () => activarTab(location.hash.slice(1) || "vivo"));
conectarWS();
