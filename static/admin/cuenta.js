// Mi cuenta: cambio de contraseña, sesiones abiertas y actividad propia.
import { actualizarCsrf, api, avisar, el, fecha, limpiarMensaje, ocupado } from "./panel.js";

/* ---------- Contraseña ---------- */
const formulario = document.querySelector("[data-password]");
const campos = {
  actual: document.getElementById("actual"),
  nueva: document.getElementById("nueva"),
  repetir: document.getElementById("repetir"),
};
const errorGeneral = formulario.querySelector("[data-error]");
const boton = formulario.querySelector('button[type="submit"]');

const reglas = {
  largo: (v) => v.length >= 12,
  mezcla: (v) => v !== v.toLowerCase() && v !== v.toUpperCase(),
  numero: (v) => /\d/.test(v),
};

function marcarReglas() {
  const valor = campos.nueva.value;
  for (const [clave, cumple] of Object.entries(reglas)) {
    formulario.querySelector(`[data-regla="${clave}"]`).dataset.cumple = String(cumple(valor));
  }
}
campos.nueva.addEventListener("input", marcarReglas);

function errores(lista = {}, general = "") {
  for (const [nombre, campo] of Object.entries(campos)) {
    const texto = lista[nombre] || "";
    formulario.querySelector(`[data-error-de="${nombre}"]`).textContent = texto;
    if (texto) campo.setAttribute("aria-invalid", "true");
    else campo.removeAttribute("aria-invalid");
  }
  errorGeneral.textContent = general;
  const primero = Object.keys(campos).find((n) => lista[n]);
  if (primero) campos[primero].focus();
}

function validar() {
  const { actual, nueva, repetir } = Object.fromEntries(Object.entries(campos).map(([k, c]) => [k, c.value]));
  const lista = {};
  if (!actual) lista.actual = "Escribí tu contraseña actual.";
  if (!Object.values(reglas).every((r) => r(nueva))) {
    lista.nueva = "La contraseña nueva todavía no cumple las tres condiciones de la lista.";
  } else if (nueva === actual) {
    lista.nueva = "La contraseña nueva tiene que ser distinta de la actual.";
  }
  if (!lista.nueva && repetir !== nueva) lista.repetir = "No coincide con la contraseña nueva.";
  return lista;
}

formulario.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const lista = validar();
  if (Object.keys(lista).length) return errores(lista);
  errores();
  ocupado(boton, true, "Cambiando…");
  try {
    const r = await api("/admin/api/cuenta/password", {
      metodo: "POST",
      datos: { actual: campos.actual.value, nueva: campos.nueva.value, repetir: campos.repetir.value },
    });
    actualizarCsrf(r.csrf);
    formulario.reset();
    marcarReglas();
    avisar(r.sesiones_cerradas
      ? `Contraseña cambiada. Cerramos ${r.sesiones_cerradas} ${r.sesiones_cerradas === 1 ? "sesión" : "sesiones"} en otros dispositivos.`
      : "Contraseña cambiada.");
    cargarSesiones();
    cargarActividad();
  } catch (e) {
    const detalle = e.detalle;
    if (detalle && detalle.campo) errores({ [detalle.campo]: detalle.mensaje });
    else if (Array.isArray(detalle)) {
      const campo = detalle[0]?.loc?.at(-1);
      if (campo in campos) errores({ [campo]: limpiarMensaje(detalle[0].msg) });
      else errores({}, e.message);
    } else errores({}, e.message);
  } finally {
    ocupado(boton, false);
  }
});

/* ---------- Sesiones abiertas ---------- */
const listaSesiones = document.querySelector("[data-sesiones]");
const cerrarOtras = document.querySelector("[data-cerrar-otras]");

function equipo(agente = "") {
  const navegador = /Edg\//.test(agente) ? "Edge" : /OPR\//.test(agente) ? "Opera"
    : /Chrome\//.test(agente) ? "Chrome" : /Firefox\//.test(agente) ? "Firefox"
    : /Safari\//.test(agente) ? "Safari" : "Navegador";
  const sistema = /Android/.test(agente) ? "Android" : /iPhone|iPad/.test(agente) ? "iPhone o iPad"
    : /Windows/.test(agente) ? "Windows" : /Mac OS X/.test(agente) ? "Mac" : /Linux/.test(agente) ? "Linux" : "";
  return sistema ? `${navegador} en ${sistema}` : navegador;
}

async function cargarSesiones() {
  listaSesiones.setAttribute("aria-busy", "true");
  try {
    const sesiones = await api("/admin/api/cuenta/sesiones");
    listaSesiones.replaceChildren(...sesiones.map((s) => {
      const fila = el("li", { class: "sesion" },
        el("p", { class: "sesion__equipo" }, s.tipo === "api" ? "Token de la API" : equipo(s.agente),
          s.actual ? el("span", { class: "sesion__actual", text: "Este dispositivo" }) : null),
        el("p", { class: "sesion__datos", text: `Último uso: ${fecha(s.ultima_actividad)}${s.ip ? `, desde ${s.ip}` : ""}` }),
      );
      if (!s.actual) {
        const cerrar = el("button", { class: "boton boton--borde boton--chico", type: "button", text: "Cerrar" });
        cerrar.addEventListener("click", async () => {
          ocupado(cerrar, true, "Cerrando…");
          try {
            await api(`/admin/api/cuenta/sesiones/${s.id}`, { metodo: "DELETE" });
            avisar("Sesión cerrada.");
          } catch (e) {
            avisar(e.message);
          }
          cargarSesiones();
          cargarActividad();
        });
        fila.append(cerrar);
      }
      return fila;
    }));
    cerrarOtras.hidden = !sesiones.some((s) => !s.actual);
  } catch (e) {
    listaSesiones.replaceChildren(el("li", { class: "vacio", text: e.message }));
  } finally {
    listaSesiones.removeAttribute("aria-busy");
  }
}

cerrarOtras.addEventListener("click", async () => {
  ocupado(cerrarOtras, true, "Cerrando…");
  try {
    const r = await api("/admin/api/cuenta/sesiones/cerrar-otras", { metodo: "POST" });
    avisar(r.cerradas === 1 ? "Cerramos 1 sesión." : `Cerramos ${r.cerradas} sesiones.`);
  } catch (e) {
    avisar(e.message);
  } finally {
    ocupado(cerrarOtras, false);
  }
  cargarSesiones();
  cargarActividad();
});

/* ---------- Actividad propia ---------- */
const listaActividad = document.querySelector("[data-actividad]");
const ALERTAS = new Set(["ingreso_fallido", "ingreso_bloqueado", "password_fallida"]);

async function cargarActividad() {
  try {
    const eventos = await api("/admin/api/cuenta/actividad");
    listaActividad.replaceChildren(...(eventos.length
      ? eventos.map((e) => el("li", { class: `registro__fila${ALERTAS.has(e.accion) ? " es-alerta" : ""}` },
          el("span", { class: "registro__que", text: e.texto }),
          el("span", { class: "registro__cuando", text: fecha(e.fecha) })))
      : [el("li", { class: "vacio", text: "Todavía no hay actividad registrada." })]));
  } catch (e) {
    listaActividad.replaceChildren(el("li", { class: "vacio", text: e.message }));
  } finally {
    listaActividad.removeAttribute("aria-busy");
  }
}

cargarSesiones();
cargarActividad();
