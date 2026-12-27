// Ficha de un producto: datos, fotos de la biblioteca, colores, stock y estado.
// El servidor vuelve a validar todo; acá solo se arma el pedido y se muestran
// los errores junto a cada campo.
import { api, avisar, el, ocupado } from "./panel.js";

const datos = JSON.parse(document.getElementById("datos-producto")?.textContent || "{}");
const id = datos.id;
const MAX_IMAGENES = datos.maxImagenes || 8;
const MAX_COLORES = datos.maxColores || 12;
const MAX_BYTES = (datos.maxMb || 10) * 1024 * 1024;
const HEX = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/;

let imagenes = [...(datos.imagenes || [])];        // [{id, nombre, vista, estado}]
let anteriores = [...(datos.anteriores || [])];    // direcciones de /static/fotos que se conservan
let colores = [...(datos.colores || [])];
let sucio = false;

const marcar = () => { sucio = true; };
window.addEventListener("beforeunload", (evento) => {
  if (sucio) evento.preventDefault();
});

function volverConAviso(texto, destino) {
  sucio = false;
  sessionStorage.setItem("aviso-panel", texto);
  if (destino) location.assign(destino);
  else location.reload();
}

/* ---------- Fotos elegidas ---------- */
const listaFotos = document.querySelector("[data-fotos]");
const vacioFotos = document.querySelector("[data-fotos-vacio]");
const cuentaFotos = document.querySelector("[data-fotos-cuenta]");
const errorImagenes = document.getElementById("error-imagenes");

function mover(indice, paso) {
  const destino = indice + paso;
  if (destino < 0 || destino >= imagenes.length) return;
  [imagenes[indice], imagenes[destino]] = [imagenes[destino], imagenes[indice]];
  marcar();
  pintarFotos();
  listaFotos.children[destino]?.querySelector(paso < 0 ? "[data-antes]" : "[data-despues]")?.focus();
}

function pintarFotos() {
  listaFotos.replaceChildren(...imagenes.map((foto, i) => {
    const problema = foto.estado === "papelera" ? "Está en la papelera: no se muestra en la tienda."
      : foto.estado === "falta" ? "Ya no está en la biblioteca: quitala." : "";
    return el("li", { class: `foto-producto${problema ? " tiene-problema" : ""}` },
      el("span", { class: "foto-producto__marco" },
        foto.vista ? el("img", { src: foto.vista, alt: "", loading: "lazy", decoding: "async" }) : null),
      el("span", { class: "foto-producto__datos" },
        i === 0 ? el("span", { class: "foto-producto__principal", text: "Principal" }) : null,
        el("span", { class: "foto-producto__nombre", text: foto.nombre }),
        problema ? el("span", { class: "foto-producto__problema", text: problema }) : null),
      el("span", { class: "foto-producto__botones" },
        el("button", { class: "boton boton--borde boton--chico", type: "button", "data-antes": true,
          disabled: i === 0, "aria-label": `Mover «${foto.nombre}» antes`, text: "Antes" }),
        el("button", { class: "boton boton--borde boton--chico", type: "button", "data-despues": true,
          disabled: i === imagenes.length - 1, "aria-label": `Mover «${foto.nombre}» después`, text: "Después" }),
        el("button", { class: "boton boton--peligro boton--chico", type: "button", "data-quitar": true,
          "aria-label": `Quitar «${foto.nombre}» del producto`, text: "Quitar" })));
  }));
  listaFotos.querySelectorAll("li").forEach((li, i) => {
    li.querySelector("[data-antes]").addEventListener("click", () => mover(i, -1));
    li.querySelector("[data-despues]").addEventListener("click", () => mover(i, 1));
    li.querySelector("[data-quitar]").addEventListener("click", () => {
      imagenes.splice(i, 1);
      marcar();
      pintarFotos();
      avisar("Foto quitada. Se aplica al guardar.");
    });
  });
  vacioFotos.hidden = imagenes.length > 0;
  cuentaFotos.textContent = imagenes.length ? `${imagenes.length} de ${MAX_IMAGENES}` : "";
}

/* ---------- Fotos anteriores a la biblioteca ---------- */
const listaAnteriores = document.querySelector("[data-anteriores]");
const todasAnteriores = [...anteriores];

function pintarAnteriores() {
  if (!listaAnteriores) return;
  listaAnteriores.replaceChildren(...todasAnteriores.map((url) => {
    const queda = anteriores.includes(url);
    const nombre = url.split("/").pop();
    const boton = el("button", { class: `boton ${queda ? "boton--peligro" : "boton--borde"} boton--chico`, type: "button",
      "aria-label": `${queda ? "Quitar" : "Conservar"} ${nombre}`, text: queda ? "Quitar" : "Conservar" });
    boton.addEventListener("click", () => {
      anteriores = queda ? anteriores.filter((u) => u !== url) : todasAnteriores.filter((u) => u === url || anteriores.includes(u));
      marcar();
      pintarAnteriores();
    });
    return el("li", { class: `foto-producto${queda ? "" : " se-quita"}` },
      el("span", { class: "foto-producto__marco" }, el("img", { src: url, alt: "", loading: "lazy", decoding: "async" })),
      el("span", { class: "foto-producto__datos" },
        el("span", { class: "foto-producto__nombre", text: nombre }),
        queda ? null : el("span", { class: "foto-producto__problema", text: "Se quita al guardar." })),
      el("span", { class: "foto-producto__botones" }, boton));
  }));
}

/* ---------- Colores ---------- */
const listaColores = document.querySelector("[data-colores]");
const vacioColores = document.querySelector("[data-colores-vacio]");
const muestra = document.getElementById("color-muestra");
const codigo = document.getElementById("color-codigo");
const errorColores = document.getElementById("error-colores");

function pintarColores() {
  listaColores.replaceChildren(...colores.map((color, i) => {
    const boton = el("button", { class: "color-producto__quitar", type: "button", "aria-label": `Quitar el color ${color}`, text: "×" });
    boton.addEventListener("click", () => {
      colores.splice(i, 1);
      marcar();
      pintarColores();
      codigo.focus();
    });
    const punto = el("span", { class: "color-producto__muestra", "aria-hidden": "true" });
    punto.style.setProperty("--c", color);
    return el("li", { class: "color-producto" }, punto, el("span", { class: "color-producto__codigo", text: color }), boton);
  }));
  vacioColores.hidden = colores.length > 0;
}

muestra?.addEventListener("input", () => { codigo.value = muestra.value; });
codigo?.addEventListener("input", () => {
  const valor = codigo.value.trim().toLowerCase();
  if (/^#[0-9a-f]{6}$/.test(valor)) muestra.value = valor;
});
document.querySelector("[data-agregar-color]")?.addEventListener("click", () => {
  errorColores.textContent = "";
  codigo.removeAttribute("aria-invalid");
  let valor = codigo.value.trim().toLowerCase();
  if (valor && !valor.startsWith("#")) valor = `#${valor}`;
  const problema = !HEX.test(valor) ? "Escribí un código como #d4af37."
    : colores.includes(valor) ? "Ese color ya está."
    : colores.length >= MAX_COLORES ? `Hasta ${MAX_COLORES} colores por producto.` : "";
  if (problema) {
    errorColores.textContent = problema;
    codigo.setAttribute("aria-invalid", "true");
    codigo.focus();
    return;
  }
  colores.push(valor);
  marcar();
  pintarColores();
});

/* ---------- Descripción ---------- */
const descripcion = document.getElementById("descripcion");
const cuentaDescripcion = document.querySelector("[data-cuenta-descripcion]");
descripcion?.addEventListener("input", () => { cuentaDescripcion.textContent = descripcion.value.length; });

/* ---------- Guardar ---------- */
const form = document.querySelector("[data-producto]");
const errorGeneral = document.querySelector("[data-error-general]");
form?.addEventListener("input", marcar);

// «12.500», «12500», «12500,50», «$ 12.500» → 12500 / 12500.5
function leerPrecio(texto) {
  let t = String(texto).replace(/[$\s]/g, "");
  if (/^\d{1,3}(\.\d{3})+(,\d{1,2})?$/.test(t)) t = t.replace(/\./g, "").replace(",", ".");
  else t = t.replace(",", ".");
  return /^\d+(\.\d{1,2})?$/.test(t) ? Number(t) : NaN;
}

function limpiarErrores() {
  errorGeneral.textContent = "";
  form.querySelectorAll(".campo__error").forEach((p) => { p.textContent = ""; });
  errorImagenes.textContent = "";
  form.querySelectorAll("[aria-invalid]").forEach((c) => c.removeAttribute("aria-invalid"));
}

function errorEnCampo(campo, mensaje) {
  const destino = { imagenes: "error-imagenes", colores: "error-colores" }[campo] || `error-${campo}`;
  const nodo = document.getElementById(destino);
  if (!nodo) return false;
  nodo.textContent = mensaje;
  const control = document.getElementById(campo === "stock" ? "stock-inicial" : campo);
  control?.setAttribute("aria-invalid", "true");
  return control || nodo;
}

form?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  limpiarErrores();
  const boton = evento.submitter || form.querySelector("button[type=submit]");
  const valores = new FormData(form);
  const precio = leerPrecio(valores.get("precio"));
  const cuerpo = {
    nombre: valores.get("nombre"),
    categoria: valores.get("categoria"),
    tipo: valores.get("tipo") || null,
    precio,
    colores,
    descripcion: valores.get("descripcion") || null,
    imagenes: imagenes.filter((f) => f.estado !== "falta").map((f) => f.id),
  };
  const locales = [];
  if (String(cuerpo.nombre).trim().length < 2) locales.push(["nombre", "Escribí el nombre del producto."]);
  if (!cuerpo.categoria) locales.push(["categoria", "Elegí una categoría."]);
  if (!(precio > 0)) locales.push(["precio", "Escribí el precio en pesos, por ejemplo 12500."]);
  if (id) {
    Object.assign(cuerpo, { version: datos.version });
    if (listaAnteriores) cuerpo.fotos_anteriores = anteriores;
  } else {
    const stock = Number(valores.get("stock"));
    if (!Number.isInteger(stock) || stock < 0) locales.push(["stock", "El stock tiene que ser un número entero, 0 o más."]);
    Object.assign(cuerpo, { stock, estado: boton.dataset.estado || "borrador" });
  }
  if (locales.length) {
    locales.forEach(([campo, mensaje]) => errorEnCampo(campo, mensaje));
    document.getElementById(locales[0][0] === "stock" ? "stock-inicial" : locales[0][0])?.focus();
    return;
  }

  ocupado(boton, true, "Guardando…");
  try {
    const r = await api(id ? `/admin/api/productos/${encodeURIComponent(id)}` : "/admin/api/productos",
      { metodo: "POST", datos: cuerpo });
    if (id) volverConAviso(r.cambios ? "Cambios guardados." : "No había cambios para guardar.");
    else volverConAviso(cuerpo.estado === "publicado" ? "Producto creado y publicado." : "Producto guardado como borrador.",
      `/admin/productos/${r.producto.id}`);
  } catch (error) {
    ocupado(boton, false);
    const lista = Array.isArray(error.detalle) ? error.detalle : [];
    let primero = null;
    for (const item of lista) {
      const campo = item.loc?.[1];
      const lugar = campo && errorEnCampo(campo, String(item.msg || "").replace(/^Value error, /, ""));
      primero ||= lugar;
    }
    if (!primero) {
      const enFotos = String(error.detalle?.codigo || "").startsWith("foto");
      (enFotos ? errorImagenes : errorGeneral).textContent = error.message;
      primero = enFotos ? errorImagenes : errorGeneral;
    }
    if (primero.focus && primero.matches?.("input, select, textarea")) primero.focus();
    else primero.scrollIntoView?.({ block: "center" });
  }
});

/* ---------- Stock (operación aparte) ---------- */
const formStock = document.querySelector("[data-stock]");
let stockVisto = datos.stock || 0;
formStock?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const campo = document.getElementById("stock");
  const error = document.getElementById("error-stock");
  error.textContent = "";
  campo.removeAttribute("aria-invalid");
  const nuevo = Number(campo.value);
  if (campo.value === "" || !Number.isInteger(nuevo) || nuevo < 0 || nuevo > 100000) {
    error.textContent = "Escribí un número entero, de 0 a 100000.";
    campo.setAttribute("aria-invalid", "true");
    campo.focus();
    return;
  }
  const boton = formStock.querySelector("button[type=submit]");
  ocupado(boton, true, "Guardando…");
  try {
    const r = await api(`/admin/api/productos/${encodeURIComponent(id)}/stock`, {
      metodo: "POST", datos: { anterior: stockVisto, nuevo } });
    stockVisto = r.producto.stock;
    campo.value = stockVisto;
    avisar(`Stock guardado: ${stockVisto} ${stockVisto === 1 ? "unidad" : "unidades"}.`);
  } catch (e) {
    error.textContent = e.message;
    campo.setAttribute("aria-invalid", "true");
    if (e.detalle?.codigo === "stock_cambio") {
      stockVisto = e.detalle.stock;
      campo.value = stockVisto;
    }
  } finally {
    ocupado(boton, false);
  }
});

/* ---------- Publicar, pasar a borrador, restaurar ---------- */
const errorAcciones = document.querySelector("[data-acciones-error]");
const LISTO = {
  publicar: "Publicado: ya se ve en la tienda.",
  ocultar: "Pasó a borrador: ya no se ve en la tienda.",
  restaurar: "Restaurado.",
  archivar: "Archivado: ya no se ve en la tienda.",
};

async function cambiarEstado(accion) {
  await api(`/admin/api/productos/${encodeURIComponent(id)}/${accion}`, { metodo: "POST" });
}

document.querySelectorAll("[data-accion]").forEach((boton) => {
  boton.addEventListener("click", async () => {
    errorAcciones.textContent = "";
    if (sucio && !confirm("Tenés cambios sin guardar en los datos del producto. ¿Seguís igual? Se van a perder.")) return;
    ocupado(boton, true, "Un momento…");
    try {
      await cambiarEstado(boton.dataset.accion);
      volverConAviso(LISTO[boton.dataset.accion]);
    } catch (error) {
      ocupado(boton, false);
      errorAcciones.textContent = error.message;
    }
  });
});

/* ---------- Archivar y borrar del todo (con confirmación) ---------- */
const dialogo = document.querySelector("[data-dialogo]");
const confirmar = dialogo?.querySelector("[data-dialogo-confirmar]");
const errorDialogo = dialogo?.querySelector("[data-dialogo-error]");
let pendiente = null;

function preguntar(opciones) {
  pendiente = opciones;
  dialogo.querySelector("[data-dialogo-titulo]").textContent = opciones.titulo;
  dialogo.querySelector("[data-dialogo-texto]").textContent = opciones.texto;
  errorDialogo.textContent = "";
  confirmar.textContent = opciones.boton;
  dialogo.showModal();
  dialogo.querySelector("[data-dialogo-volver]").focus();
}
dialogo?.querySelector("[data-dialogo-volver]")?.addEventListener("click", () => dialogo.close());
dialogo?.querySelector("form")?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  if (!pendiente) return;
  ocupado(confirmar, true, "Un momento…");
  try {
    await pendiente.hacer();
    volverConAviso(pendiente.listo, pendiente.destino);
  } catch (error) {
    ocupado(confirmar, false);
    errorDialogo.textContent = error.message;
  }
});

const nombreProducto = document.getElementById("nombre")?.defaultValue || "el producto";
document.querySelector("[data-archivar]")?.addEventListener("click", () => preguntar({
  titulo: "Archivar el producto",
  texto: "Deja de verse en la tienda y no se puede comprar. Conserva sus datos, su stock y sus fotos; lo podés restaurar desde Archivados.",
  boton: "Archivar", listo: `«${nombreProducto}» está archivado.`,
  hacer: () => cambiarEstado("archivar"),
}));
document.querySelector("[data-eliminar]")?.addEventListener("click", () => preguntar({
  titulo: "Borrar del todo",
  texto: "Se borra el producto y no se puede deshacer. Los pedidos ya hechos no cambian, y sus fotos quedan en la biblioteca.",
  boton: "Borrar del todo", listo: `«${nombreProducto}» se borró del todo.`, destino: "/admin/productos?estado=archivado",
  hacer: () => api(`/admin/api/productos/${encodeURIComponent(id)}/eliminar`, { metodo: "POST" }),
}));

/* ---------- Selector de fotos de la biblioteca ---------- */
const selector = document.querySelector("[data-selector]");
const listaSelector = selector?.querySelector("[data-selector-lista]");
const vacioSelector = selector?.querySelector("[data-selector-vacio]");
const masSelector = selector?.querySelector("[data-selector-mas]");
const cuentaSelector = selector?.querySelector("[data-selector-cuenta]");
const errorSelector = selector?.querySelector("[data-selector-error]");
const buscarSelector = selector?.querySelector("[data-selector-buscar]");
const estadoSubida = selector?.querySelector("[data-selector-subida]");
let consulta = { q: "", pagina: 1, paginas: 1 };

const elegida = (fotoId) => imagenes.some((f) => f.id === fotoId);
function contarElegidas() {
  cuentaSelector.textContent = `${imagenes.length} de ${MAX_IMAGENES} fotos elegidas.`;
}

function itemSelector(medio) {
  const boton = el("button", { class: "selector__foto", type: "button", "aria-pressed": String(elegida(medio.id)),
    title: medio.nombre },
    el("span", { class: "selector__marco" },
      medio.vista ? el("img", { src: medio.vista, alt: "", loading: "lazy", decoding: "async" }) : null),
    el("span", { class: "selector__nombre", text: medio.nombre }),
    el("span", { class: "selector__marca", "aria-hidden": "true" }));
  boton.addEventListener("click", () => {
    errorSelector.textContent = "";
    if (elegida(medio.id)) {
      imagenes = imagenes.filter((f) => f.id !== medio.id);
    } else if (imagenes.length >= MAX_IMAGENES) {
      errorSelector.textContent = `Hasta ${MAX_IMAGENES} fotos por producto. Quitá alguna para sumar otra.`;
      return;
    } else {
      imagenes.push({ id: medio.id, nombre: medio.nombre, vista: medio.vista, estado: "activo" });
    }
    boton.setAttribute("aria-pressed", String(elegida(medio.id)));
    marcar();
    contarElegidas();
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
      : "La biblioteca está vacía. Subí fotos desde acá o desde Imágenes.";
    masSelector.hidden = consulta.pagina >= consulta.paginas;
  } catch (error) {
    errorSelector.textContent = error.message;
  }
}

document.querySelector("[data-abrir-selector]")?.addEventListener("click", () => {
  consulta = { q: "", pagina: 1, paginas: 1 };
  selector.querySelector("#selector-q").value = "";
  contarElegidas();
  selector.showModal();
  cargar();
});
buscarSelector?.addEventListener("submit", (evento) => {
  evento.preventDefault();
  consulta = { q: selector.querySelector("#selector-q").value.trim(), pagina: 1, paginas: 1 };
  cargar();
});
masSelector?.addEventListener("click", () => {
  consulta.pagina += 1;
  cargar({ agregar: true });
});
selector?.querySelector("[data-selector-listo]")?.addEventListener("click", () => selector.close());
selector?.addEventListener("close", () => {
  pintarFotos();
  document.querySelector("[data-abrir-selector]")?.focus();
});

// Subir fotos nuevas sin salir del producto: quedan en la biblioteca y se eligen solas
selector?.querySelector("[data-selector-archivos]")?.addEventListener("change", async (evento) => {
  const archivos = [...evento.target.files];
  evento.target.value = "";
  errorSelector.textContent = "";
  const problemas = [];
  for (const [i, archivo] of archivos.entries()) {
    if (archivo.size > MAX_BYTES) {
      problemas.push(`${archivo.name}: pesa más de ${datos.maxMb} MB.`);
      continue;
    }
    estadoSubida.textContent = `Subiendo ${i + 1} de ${archivos.length}…`;
    try {
      const r = await api("/admin/api/medios", { metodo: "POST", archivo });
      const medio = r.medio;
      if (medio.estado === "papelera") {
        problemas.push(`${archivo.name}: ya estaba en la papelera de la biblioteca. Restaurala desde Imágenes.`);
        continue;
      }
      if (!elegida(medio.id) && imagenes.length < MAX_IMAGENES) {
        imagenes.push({ id: medio.id, nombre: medio.nombre, vista: medio.vista, estado: "activo" });
        marcar();
      }
      listaSelector.querySelector(`[data-id="${medio.id}"]`)?.remove();
      listaSelector.prepend(itemSelector(medio));
      vacioSelector.hidden = true;
      contarElegidas();
    } catch (error) {
      problemas.push(`${archivo.name}: ${error.message}`);
    }
  }
  estadoSubida.textContent = "";
  errorSelector.textContent = problemas.join(" ");
});

pintarFotos();
pintarAnteriores();
pintarColores();
