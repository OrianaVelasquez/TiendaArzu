// Secciones de contenido del panel: Categorías, Marca, Portada, Nosotros y Contacto.
// Junta los valores del formulario (ver templates/admin/_contenido.html), los manda
// con la versión que se estaba editando y maneja las fotos, el orden y las listas.
import { api, avisar, el, ocupado } from "./panel.js";

const datos = JSON.parse(document.getElementById("datos-contenido")?.textContent || "{}");
const form = document.querySelector("[data-contenido]");
const errorForm = form?.querySelector("[data-error-contenido]");
let modificado = false;

/* ---------- Juntar los valores ---------- */
function poner(destino, ruta, valor) {
  const partes = ruta.split(".");
  let nodo = destino;
  partes.forEach((parte, i) => {
    const clave = /^\d+$/.test(parte) ? Number(parte) : parte;
    if (i === partes.length - 1) {
      nodo[clave] = valor;
      return;
    }
    if (nodo[clave] === undefined) nodo[clave] = /^\d+$/.test(partes[i + 1]) ? [] : {};
    nodo = nodo[clave];
  });
}

function valorDe(campo) {
  if (campo.matches("[data-foto]")) return campo.dataset.valor || null;
  if (campo.type === "checkbox") return campo.checked;
  if (campo.dataset.numero !== undefined) return Number(campo.value);
  return campo.value;
}

const fuera = (nodo, selector) => !nodo.parentElement?.closest(selector);

export function juntar(raiz = form) {
  const salida = {};
  raiz.querySelectorAll("[data-campo]").forEach((campo) => {
    if (fuera(campo, "[data-item]")) poner(salida, campo.dataset.campo, valorDe(campo));
  });
  raiz.querySelectorAll("[data-lista]").forEach((lista) => {
    salida[lista.dataset.lista] = [...lista.querySelectorAll(":scope > [data-item]")].map((item) => {
      const objeto = {};
      item.querySelectorAll("[data-campo-item]").forEach((campo) => { objeto[campo.dataset.campoItem] = valorDe(campo); });
      return objeto;
    });
  });
  raiz.querySelectorAll("[data-lista-textos]").forEach((lista) => {
    salida[lista.dataset.listaTextos] = [...lista.querySelectorAll("[data-texto]")].map((t) => t.value);
  });
  raiz.querySelectorAll("[data-lista-ids]").forEach((lista) => {
    salida[lista.dataset.listaIds] = [...lista.querySelectorAll(":scope > [data-id]")].map((li) => li.dataset.id);
  });
  return salida;
}

/* ---------- Guardar ---------- */
function recargar(texto) {
  modificado = false;
  sessionStorage.setItem("aviso-panel", texto);
  location.reload();
}

export function marcarModificado() {
  modificado = true;
}
export const hayCambios = () => modificado;

form?.addEventListener("input", marcarModificado);
form?.addEventListener("change", marcarModificado);
window.addEventListener("beforeunload", (evento) => {
  if (modificado) evento.preventDefault();
});

form?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  errorForm.textContent = "";
  const boton = form.querySelector("button[type=submit]");
  ocupado(boton, true, "Guardando…");
  try {
    await api(datos.url, { metodo: "POST", datos: { ...juntar(), version: datos.version } });
    recargar(form.dataset.listo || "Cambios guardados.");
  } catch (error) {
    ocupado(boton, false);
    errorForm.textContent = error.message;
    errorForm.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
});

/* ---------- Ordenar (subir y bajar) ---------- */
document.querySelectorAll("[data-lista], [data-lista-ids]").forEach((lista) => {
  lista.addEventListener("click", (evento) => {
    const boton = evento.target.closest("[data-subir], [data-bajar], [data-quitar]");
    if (!boton) return;
    const item = boton.closest("[data-item], [data-id]");
    const nombre = item.dataset.nombre || "El elemento";
    if (boton.matches("[data-quitar]")) {
      const siguiente = item.nextElementSibling || item.previousElementSibling;
      item.remove();
      lista.dispatchEvent(new Event("change", { bubbles: true }));
      (siguiente?.querySelector("button") || lista.closest("form")?.querySelector("button"))?.focus();
      avisar(`${nombre} se quitó. Guardá para que se aplique.`);
      return;
    }
    const subir = boton.matches("[data-subir]");
    const vecino = subir ? item.previousElementSibling : item.nextElementSibling;
    if (!vecino) return;
    if (subir) vecino.before(item);
    else vecino.after(item);
    boton.focus();
    const puesto = [...lista.children].indexOf(item) + 1;
    lista.dispatchEvent(new Event("change", { bubbles: true }));
    avisar(`${nombre} quedó en el puesto ${puesto}.`);
  });
});

/* ---------- Listas de textos (párrafos) ---------- */
document.querySelectorAll("[data-lista-textos]").forEach((lista) => {
  const maximo = Number(lista.dataset.maximo || 8);
  const agregar = document.querySelector(`[data-agregar-texto="${lista.dataset.listaTextos}"]`);
  const plantilla = document.getElementById(`plantilla-${lista.dataset.listaTextos}`);
  const contar = () => {
    const n = lista.querySelectorAll("[data-texto]").length;
    if (agregar) agregar.hidden = n >= maximo;
    lista.querySelectorAll("[data-quitar-texto]").forEach((b) => { b.hidden = n <= 1; });
    lista.querySelectorAll("[data-numero-texto]").forEach((s, i) => { s.textContent = String(i + 1); });
  };
  agregar?.addEventListener("click", () => {
    const nuevo = plantilla.content.firstElementChild.cloneNode(true);
    lista.append(nuevo);
    contar();
    marcarModificado();
    nuevo.querySelector("[data-texto]")?.focus();
  });
  lista.addEventListener("click", (evento) => {
    const boton = evento.target.closest("[data-quitar-texto]");
    if (!boton) return;
    boton.closest("[data-texto-item]").remove();
    contar();
    marcarModificado();
    agregar?.focus();
  });
  contar();
});

/* ---------- Fotos ---------- */
const selector = document.querySelector("[data-selector-foto]");
let campoFoto = null;
let consulta = { q: "", pagina: 1, paginas: 1 };

function vista(campo) {
  let img = campo.querySelector("[data-foto-vista]");
  if (!img) {
    img = el("img", { alt: "", "data-foto-vista": true });
    campo.querySelector(".foto-campo__marco").prepend(img);
  }
  return img;
}

function ponerFoto(campo, medio) {
  const img = vista(campo);
  const sin = campo.querySelector("[data-foto-sin]");
  const origen = campo.querySelector("[data-foto-origen]");
  const volver = campo.querySelector("[data-foto-original]");
  if (medio) {
    campo.dataset.valor = medio.id;
    img.src = medio.vista;
    img.hidden = false;
    sin.hidden = true;
    origen.textContent = `De la biblioteca: ${medio.nombre}`;
    volver.hidden = false;
  } else {
    campo.dataset.valor = "";
    const original = campo.dataset.originalSrc;
    if (original) img.src = original;
    img.hidden = !original;
    sin.hidden = Boolean(original);
    origen.textContent = original ? "Foto original de la tienda" : "Todavía no tiene foto";
    volver.hidden = true;
  }
  marcarModificado();
}

document.querySelectorAll("[data-foto]").forEach((campo) => {
  campo.querySelector("[data-foto-original]")?.addEventListener("click", () => {
    ponerFoto(campo, null);
    avisar(campo.dataset.originalSrc ? "Vuelve la foto original. Guardá para que se aplique."
      : "Se quitó la foto. Guardá para que se aplique.");
    campo.querySelector("[data-foto-elegir]")?.focus();
  });
  campo.querySelector("[data-foto-elegir]")?.addEventListener("click", () => abrirSelector(campo));
});

const listaSelector = selector?.querySelector("[data-selector-lista]");
const vacioSelector = selector?.querySelector("[data-selector-vacio]");
const masSelector = selector?.querySelector("[data-selector-mas]");
const errorSelector = selector?.querySelector("[data-selector-error]");

function itemSelector(medio) {
  const boton = el("button", { class: "selector__foto", type: "button", title: medio.nombre,
    "aria-pressed": String(campoFoto?.dataset.valor === medio.id) },
    el("span", { class: "selector__marco" },
      medio.vista ? el("img", { src: medio.vista, alt: "", loading: "lazy", decoding: "async" }) : null),
    el("span", { class: "selector__nombre", text: medio.nombre }),
    el("span", { class: "selector__marca", "aria-hidden": "true" }));
  boton.addEventListener("click", () => {
    if (!medio.vista) {
      errorSelector.textContent = "Esa foto todavía no tiene una versión para la tienda.";
      return;
    }
    ponerFoto(campoFoto, medio);
    selector.close();
    avisar(`Elegiste «${medio.nombre}». Guardá para que se aplique.`);
  });
  return el("li", { "data-id": medio.id }, boton);
}

async function cargar({ agregar = false } = {}) {
  errorSelector.textContent = "";
  try {
    const r = await api(`/admin/api/medios?q=${encodeURIComponent(consulta.q)}&pagina=${consulta.pagina}`);
    consulta.paginas = r.paginas;
    const nuevos = r.medios.map(itemSelector);
    if (agregar) listaSelector.append(...nuevos);
    else listaSelector.replaceChildren(...nuevos);
    vacioSelector.hidden = r.total > 0;
    vacioSelector.textContent = consulta.q ? `No hay fotos con «${consulta.q}».`
      : "La biblioteca está vacía. Subí fotos desde Imágenes.";
    masSelector.hidden = consulta.pagina >= consulta.paginas;
  } catch (error) {
    errorSelector.textContent = error.message;
  }
}

function abrirSelector(campo) {
  if (!selector) return;
  campoFoto = campo;
  consulta = { q: "", pagina: 1, paginas: 1 };
  selector.querySelector("#selector-q").value = "";
  selector.querySelector("[data-selector-para]").textContent = `Para: ${campo.dataset.etiqueta}.`;
  selector.showModal();
  cargar();
}

selector?.querySelector("[data-selector-buscar]")?.addEventListener("submit", (evento) => {
  evento.preventDefault();
  consulta = { q: selector.querySelector("#selector-q").value.trim(), pagina: 1, paginas: 1 };
  cargar();
});
masSelector?.addEventListener("click", () => {
  consulta.pagina += 1;
  cargar({ agregar: true });
});
selector?.querySelector("[data-selector-cerrar]")?.addEventListener("click", () => selector.close());
selector?.addEventListener("close", () => campoFoto?.querySelector("[data-foto-elegir]")?.focus());

selector?.querySelector("[data-selector-archivo]")?.addEventListener("change", async (evento) => {
  const archivo = evento.target.files[0];
  evento.target.value = "";
  if (!archivo) return;
  const estado = selector.querySelector("[data-selector-subida]");
  errorSelector.textContent = "";
  estado.textContent = "Subiendo…";
  try {
    const r = await api("/admin/api/medios", { metodo: "POST", archivo });
    if (r.medio.estado === "papelera") {
      errorSelector.textContent = "Esa foto ya estaba en la papelera de la biblioteca. Restaurala desde Imágenes.";
      return;
    }
    ponerFoto(campoFoto, r.medio);
    selector.close();
    avisar(`Se subió «${r.medio.nombre}» y quedó elegida. Guardá para que se aplique.`);
  } catch (error) {
    errorSelector.textContent = error.message;
  } finally {
    estado.textContent = "";
  }
});

export { datos, recargar };
