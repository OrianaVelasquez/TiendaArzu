// Detalle de una foto: descripción (texto alternativo), reemplazo, papelera,
// restaurar y borrado definitivo. El servidor vuelve a validar todo.
import { api, avisar, el, ocupado } from "./panel.js";

const ficha = document.querySelector("[data-medio]");
const id = ficha?.dataset.medio;
const version = Number(ficha?.dataset.version || 1);
const MAX_BYTES = Number(ficha?.dataset.maxMb || 10) * 1024 * 1024;
const ruta = (accion) => `/admin/api/medios/${encodeURIComponent(id)}/${accion}`;

function volverConAviso(texto, destino) {
  sessionStorage.setItem("aviso-panel", texto);
  if (destino) location.assign(destino);
  else location.reload();
}

/* ---------- Descripción ---------- */
const formAlt = document.querySelector("[data-alt]");
const campoAlt = document.getElementById("alt");
const cuenta = document.querySelector("[data-alt-cuenta]");
const errorAlt = document.getElementById("error-alt");

campoAlt?.addEventListener("input", () => { cuenta.textContent = campoAlt.value.length; });
formAlt?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  errorAlt.textContent = "";
  campoAlt.removeAttribute("aria-invalid");
  const boton = formAlt.querySelector("button[type=submit]");
  ocupado(boton, true, "Guardando…");
  try {
    const r = await api(ruta("alt"), { metodo: "POST", datos: { alt: campoAlt.value } });
    campoAlt.value = r.alt;
    cuenta.textContent = r.alt.length;
    document.querySelector(".ficha__img")?.setAttribute("alt", r.alt);
    avisar(r.alt ? "Descripción guardada." : "La foto quedó sin descripción.");
  } catch (error) {
    errorAlt.textContent = error.message;
    campoAlt.setAttribute("aria-invalid", "true");
  } finally {
    ocupado(boton, false);
  }
});

/* ---------- Reemplazar ---------- */
const formReemplazo = document.querySelector("[data-reemplazo]");
const campoArchivo = document.getElementById("reemplazo");
const errorReemplazo = document.getElementById("error-reemplazo");

formReemplazo?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  errorReemplazo.textContent = "";
  campoArchivo.removeAttribute("aria-invalid");
  const archivo = campoArchivo.files[0];
  const problema = !archivo ? "Elegí la foto nueva."
    : archivo.size > MAX_BYTES ? `La foto pesa más de ${MAX_BYTES / 1024 / 1024} MB.` : "";
  if (problema) {
    errorReemplazo.textContent = problema;
    campoArchivo.setAttribute("aria-invalid", "true");
    campoArchivo.focus();
    return;
  }
  const boton = formReemplazo.querySelector("button[type=submit]");
  ocupado(boton, true, "Subiendo y preparando…");
  try {
    const r = await api(`${ruta("reemplazo")}?version=${version}`, { metodo: "POST", archivo });
    volverConAviso(r.cambio ? "Listo: la foto se reemplazó." : "Es el mismo archivo: la foto no cambió.");
  } catch (error) {
    ocupado(boton, false);
    errorReemplazo.textContent = error.message;
    campoArchivo.setAttribute("aria-invalid", "true");
    if (error.detalle?.codigo === "duplicada" && error.detalle.medio) {
      errorReemplazo.append(" ", el("a", { href: `/admin/imagenes/${error.detalle.medio}`, text: "Ver esa foto" }));
    }
  }
});

/* ---------- Papelera, restaurar y borrar del todo (con confirmación) ---------- */
const dialogo = document.querySelector("[data-dialogo]");
const titulo = document.querySelector("[data-dialogo-titulo]");
const texto = document.querySelector("[data-dialogo-texto]");
const listaUsos = document.querySelector("[data-dialogo-usos]");
const errorDialogo = document.querySelector("[data-dialogo-error]");
const confirmar = document.querySelector("[data-dialogo-confirmar]");
const errorAcciones = document.querySelector("[data-acciones-error]");
const nombre = ficha?.dataset.nombre || "esta foto";
let pendiente = null;

function mostrarUsos(usos) {
  listaUsos.replaceChildren(...usos.map((u) => el("li", { class: "uso" },
    el("span", { class: "uso__seccion", text: u.seccion }),
    u.url ? el("a", { href: u.url, text: u.texto }) : u.texto)));
  listaUsos.hidden = !usos.length;
}

function preguntar(opciones) {
  pendiente = opciones;
  titulo.textContent = opciones.titulo;
  texto.textContent = opciones.texto;
  errorDialogo.textContent = "";
  mostrarUsos([]);
  confirmar.textContent = opciones.boton;
  confirmar.hidden = false;
  dialogo.showModal();
  dialogo.querySelector("[data-dialogo-volver]").focus();
}

dialogo?.querySelector("[data-dialogo-volver]")?.addEventListener("click", () => dialogo.close());
dialogo?.querySelector("form")?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  if (!pendiente) return;
  ocupado(confirmar, true, "Un momento…");
  try {
    await api(ruta(pendiente.accion), { metodo: "POST" });
    volverConAviso(pendiente.listo, pendiente.destino);
  } catch (error) {
    ocupado(confirmar, false);
    errorDialogo.textContent = error.message;
    if (error.detalle?.codigo === "en_uso") {
      mostrarUsos(error.detalle.usos || []);
      confirmar.hidden = true;
    }
  }
});

document.querySelector("[data-papelera]")?.addEventListener("click", () => preguntar({
  accion: "papelera", boton: "Mandar a la papelera", titulo: "Mandar a la papelera",
  texto: `Deja de estar disponible para usar en la tienda. Podés restaurarla durante ${ficha.dataset.dias} días; después se borra del todo.`,
  listo: `«${nombre}» está en la papelera.`, destino: "/admin/imagenes",
}));

document.querySelector("[data-eliminar]")?.addEventListener("click", () => preguntar({
  accion: "eliminar", boton: "Borrar del todo", titulo: "Borrar del todo",
  texto: "Se borran la foto, todos sus tamaños y su copia maestra. No se puede deshacer.",
  listo: `«${nombre}» se borró del todo.`, destino: "/admin/imagenes?estado=papelera",
}));

const restaurarBoton = document.querySelector("[data-restaurar]");
restaurarBoton?.addEventListener("click", async () => {
  errorAcciones.textContent = "";
  ocupado(restaurarBoton, true, "Restaurando…");
  try {
    await api(ruta("restaurar"), { metodo: "POST" });
    volverConAviso(`«${nombre}» volvió a la biblioteca.`);
  } catch (error) {
    ocupado(restaurarBoton, false);
    errorAcciones.textContent = error.message;
  }
});
