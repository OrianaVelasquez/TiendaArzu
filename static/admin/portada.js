// Portada: lo común (guardar el borrador, fotos, orden) está en contenido.js.
// Acá: agregar productos elegidos, publicar el borrador y descartarlo.
import { api, avisar, el, ocupado } from "./panel.js";
import { datos, hayCambios, marcarModificado, recargar } from "./contenido.js";

/* ---------- Elegidos ---------- */
const lista = document.querySelector("[data-lista-ids='destacados']");
const vacio = document.querySelector("[data-elegidos-vacio]");
const elegir = document.querySelector("[data-agregar-producto]");
const agregar = document.querySelector("[data-agregar-elegido]");
const MAXIMO = Number(agregar?.dataset.maximo || 6);

const contar = () => { vacio.hidden = lista.children.length > 0; };
new MutationObserver(contar).observe(lista, { childList: true });

agregar?.addEventListener("click", () => {
  const opcion = elegir.selectedOptions[0];
  if (!opcion?.value) {
    avisar("Elegí un producto de la lista.");
    elegir.focus();
    return;
  }
  if (lista.querySelector(`[data-id="${CSS.escape(opcion.value)}"]`)) {
    avisar("Ese producto ya está entre los elegidos.");
    return;
  }
  if (lista.children.length >= MAXIMO) {
    avisar(`Hasta ${MAXIMO} productos. Quitá alguno para sumar otro.`);
    return;
  }
  const nombre = opcion.textContent.replace(/ \((borrador|sin foto)\)$/, "");
  const nota = opcion.dataset.publicado !== "true" ? "es un borrador: no se ve hasta publicarlo"
    : opcion.dataset.conFoto !== "true" ? "no tiene foto: no se ve" : null;
  const boton = (accion, texto) => el("button", { class: "boton boton--borde boton--chico", type: "button",
    [`data-${accion}`]: true, "aria-label": `${texto} ${nombre}` }, texto);
  lista.append(el("li", { class: "elegidos-lista__item", "data-id": opcion.value, "data-nombre": nombre },
    el("span", { class: "elegidos-lista__nombre", text: nombre }),
    nota ? el("span", { class: "elegidos-lista__nota", text: nota }) : null,
    el("span", { class: "elegidos-lista__botones" }, boton("subir", "Subir"), boton("bajar", "Bajar"),
      boton("quitar", "Quitar"))));
  elegir.value = "";
  marcarModificado();
  avisar(`${nombre} se sumó a los elegidos. Guardá el borrador para que se aplique.`);
});

/* ---------- Publicar y descartar ---------- */
const dialogo = document.querySelector("[data-confirmar]");
const errorBorrador = document.querySelector("[data-error-borrador]");
let accionPendiente = null;

function preguntar({ titulo, texto, boton, accion }) {
  dialogo.querySelector("[data-confirmar-titulo]").textContent = titulo;
  dialogo.querySelector("[data-confirmar-texto]").textContent = texto;
  dialogo.querySelector("[data-confirmar-si]").textContent = boton;
  dialogo.querySelector("[data-confirmar-error]").textContent = "";
  accionPendiente = accion;
  dialogo.showModal();
  dialogo.querySelector("[data-confirmar-volver]").focus();
}

dialogo?.querySelector("[data-confirmar-volver]")?.addEventListener("click", () => dialogo.close());
dialogo?.querySelector("form")?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const boton = dialogo.querySelector("[data-confirmar-si]");
  ocupado(boton, true, "Un momento…");
  try {
    const texto = await accionPendiente();
    recargar(texto);
  } catch (error) {
    ocupado(boton, false);
    dialogo.querySelector("[data-confirmar-error]").textContent = error.message;
  }
});

document.querySelector("[data-publicar]")?.addEventListener("click", () => {
  errorBorrador.textContent = "";
  if (hayCambios()) {
    errorBorrador.textContent = "Tenés cambios sin guardar. Guardá el borrador antes de publicarlo.";
    return;
  }
  preguntar({
    titulo: "¿Publicar la portada?",
    texto: "El borrador pasa a ser la portada que ve todo el mundo en la tienda.",
    boton: "Publicar",
    accion: async () => {
      await api("/admin/api/contenido/portada/publicar", { metodo: "POST", datos: { version: datos.version } });
      return "La portada nueva ya está en la tienda.";
    },
  });
});

document.querySelector("[data-descartar]")?.addEventListener("click", () => {
  errorBorrador.textContent = "";
  preguntar({
    titulo: "¿Descartar el borrador?",
    texto: "Se pierden los cambios sin publicar y el formulario vuelve a la portada que se ve en la tienda.",
    boton: "Descartar",
    accion: async () => {
      await api("/admin/api/contenido/portada/descartar", { metodo: "POST", datos: { version: datos.version } });
      return "Borrador descartado. El formulario muestra la portada publicada.";
    },
  });
});
