// Panel de Arzú: piezas comunes a todas las pantallas.
// - api(): pedidos al backend con el token CSRF y manejo de errores
// - avisar(): mensaje breve abajo de la pantalla
// - menú lateral como cajón en el celular, cerrar sesión, mostrar contraseñas

let csrf = document.querySelector('meta[name="csrf"]')?.content || "";

// Al cambiar la contraseña la sesión se renueva y llega un token CSRF nuevo.
export function actualizarCsrf(token) {
  if (token) csrf = token;
}

export class ErrorPanel extends Error {
  constructor(mensaje, estado, detalle) {
    super(mensaje);
    this.estado = estado;
    this.detalle = detalle;
  }
}

export const limpiarMensaje = (texto = "") => String(texto).replace(/^Value error, /, "");

export function mensajeDe(cuerpo, estado) {
  const detalle = cuerpo?.detail;
  if (typeof detalle === "string") return detalle;
  if (detalle && !Array.isArray(detalle) && detalle.mensaje) return detalle.mensaje;
  if (Array.isArray(detalle) && detalle.length) return limpiarMensaje(detalle[0].msg);
  if (estado === 429) return "Hubo demasiados intentos. Esperá unos minutos y volvé a probar.";
  if (estado >= 500) return "El servidor tuvo un problema. Probá de nuevo en unos segundos.";
  return "No pudimos completar la acción. Probá de nuevo.";
}

// archivo: un File o Blob que se manda tal cual (las fotos del panel); su
// nombre viaja en la cabecera X-Nombre-Archivo.
export async function api(ruta, { metodo = "GET", datos, archivo, redirigir = true } = {}) {
  const opciones = { method: metodo, credentials: "same-origin", headers: { Accept: "application/json" } };
  if (metodo !== "GET") opciones.headers["X-CSRF-Token"] = csrf;
  if (archivo !== undefined) {
    opciones.headers["Content-Type"] = "application/octet-stream";
    if (archivo.name) opciones.headers["X-Nombre-Archivo"] = encodeURIComponent(archivo.name.slice(0, 150));
    opciones.body = archivo;
  } else if (datos !== undefined) {
    opciones.headers["Content-Type"] = "application/json";
    opciones.body = JSON.stringify(datos);
  }
  let respuesta;
  try {
    respuesta = await fetch(ruta, opciones);
  } catch {
    throw new ErrorPanel("No hay conexión. Revisá internet y probá de nuevo.", 0);
  }
  let cuerpo = null;
  try { cuerpo = await respuesta.json(); } catch { /* respuesta sin JSON */ }
  if (respuesta.status === 401 && redirigir) {
    const aqui = location.pathname + location.search + location.hash;
    location.assign(`/admin/ingresar?siguiente=${encodeURIComponent(aqui)}`);
  }
  if (!respuesta.ok) throw new ErrorPanel(mensajeDe(cuerpo, respuesta.status), respuesta.status, cuerpo?.detail);
  return cuerpo;
}

let temporizador;
export function avisar(texto) {
  const aviso = document.querySelector("[data-aviso]");
  if (!aviso) return;
  clearTimeout(temporizador);
  aviso.textContent = "";
  requestAnimationFrame(() => { aviso.textContent = texto; });
  temporizador = setTimeout(() => { aviso.textContent = ""; }, 6000);
}

export function ocupado(boton, estado, textoOcupado) {
  if (estado) {
    boton.dataset.texto = boton.textContent;
    boton.textContent = textoOcupado;
    boton.setAttribute("aria-busy", "true");
    boton.disabled = true;
  } else {
    if (boton.dataset.texto) boton.textContent = boton.dataset.texto;
    boton.removeAttribute("aria-busy");
    boton.disabled = false;
  }
}

const fechaLarga = new Intl.DateTimeFormat("es-AR", {
  day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  timeZone: "America/Argentina/Buenos_Aires",
});
export const fecha = (iso) => (iso ? fechaLarga.format(new Date(iso)) : "");

export function el(etiqueta, atributos = {}, ...hijos) {
  const nodo = document.createElement(etiqueta);
  for (const [clave, valor] of Object.entries(atributos)) {
    if (valor === false || valor == null) continue;
    if (clave === "class") nodo.className = valor;
    else if (clave === "text") nodo.textContent = valor;
    else nodo.setAttribute(clave, valor === true ? "" : valor);
  }
  nodo.append(...hijos.filter((h) => h != null && h !== false));
  return nodo;
}

/* ---------- Aviso que sobrevive a una recarga (por ejemplo, tras cambiar un estado) ---------- */
const avisoGuardado = sessionStorage.getItem("aviso-panel");
if (avisoGuardado) {
  sessionStorage.removeItem("aviso-panel");
  avisar(avisoGuardado);
}

/* ---------- Mostrar u ocultar contraseñas ---------- */
document.querySelectorAll("[data-mostrar]").forEach((boton) => {
  const campo = document.getElementById(boton.dataset.mostrar);
  if (!campo) return;
  boton.addEventListener("click", () => {
    const visible = campo.type === "text";
    campo.type = visible ? "password" : "text";
    boton.textContent = visible ? "Mostrar" : "Ocultar";
    boton.setAttribute("aria-pressed", String(!visible));
    campo.focus();
  });
});

/* ---------- Menú lateral (cajón en el celular) ---------- */
const lateral = document.querySelector("[data-lateral]");
const abrir = document.querySelector("[data-abre-menu]");
const cerrar = document.querySelector("[data-cierra-menu]");
const velo = document.querySelector("[data-velo]");
const escritorio = window.matchMedia("(min-width: 60em)");

function menu(abierto, { devolverFoco = true } = {}) {
  if (!lateral) return;
  lateral.dataset.abierto = String(abierto);
  abrir?.setAttribute("aria-expanded", String(abierto));
  if (velo) velo.hidden = !abierto;
  lateral.inert = !escritorio.matches && !abierto;
  document.body.style.overflow = abierto && !escritorio.matches ? "hidden" : "";
  if (abierto) lateral.querySelector("[aria-current], a")?.focus();
  else if (devolverFoco && !escritorio.matches) abrir?.focus();
}

if (lateral) {
  menu(false, { devolverFoco: false });
  abrir?.addEventListener("click", () => menu(true));
  cerrar?.addEventListener("click", () => menu(false));
  velo?.addEventListener("click", () => menu(false));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && lateral.dataset.abierto === "true") menu(false);
  });
  escritorio.addEventListener("change", () => menu(false, { devolverFoco: false }));
}

/* ---------- Cerrar sesión ---------- */
document.querySelectorAll("[data-salir]").forEach((boton) => {
  boton.addEventListener("click", async () => {
    ocupado(boton, true, "Cerrando sesión…");
    try {
      await api("/admin/api/salir", { metodo: "POST", redirigir: false });
    } catch (error) {
      if (error.estado !== 401) {
        ocupado(boton, false);
        avisar(error.message);
        return;
      }
    }
    location.assign("/admin/ingresar");
  });
});
