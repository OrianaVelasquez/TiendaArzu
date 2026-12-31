// Ficha de un producto: datos, fotos de la biblioteca, colores, stock y estado.
// El servidor vuelve a validar todo; acá solo se arma el pedido y se muestran
// los errores junto a cada campo.
//
// Colores (etapa D2), según el modo del producto:
//   nuevo / variantes  editor de colores con stock propio
//   compartido         colores anteriores con un solo stock: se pueden quitar o separar
//   simple             sin colores: se le pueden agregar separando su stock
import { api, avisar, el, ocupado } from "./panel.js";
import { editorColores, claveColor } from "./colores-editor.js";

const datos = JSON.parse(document.getElementById("datos-producto")?.textContent || "{}");
const id = datos.id;
const MAX_IMAGENES = datos.maxImagenes || 8;
const MAX_COLORES = datos.maxColores || 12;
const MAX_BYTES = (datos.maxMb || 10) * 1024 * 1024;
const MODO = datos.modo || "nuevo";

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
const errorColores = document.getElementById("error-colores");
const paleta = datos.paleta || [];
const plural = (n, uno, varios) => `${n} ${n === 1 ? uno : varios}`;

// Colores compartidos (productos anteriores): solo se pueden quitar
const listaColores = document.querySelector("[data-colores]");
function pintarColores() {
  if (!listaColores) return;
  listaColores.replaceChildren(...colores.map((color, i) => {
    const boton = el("button", { class: "color-producto__quitar", type: "button", "aria-label": `Quitar el color ${color}`, text: "×" });
    boton.addEventListener("click", () => {
      colores.splice(i, 1);
      marcar();
      pintarColores();
    });
    const punto = el("span", { class: "color-producto__muestra", "aria-hidden": "true" });
    punto.style.setProperty("--c", color);
    return el("li", { class: "color-producto" }, punto, el("span", { class: "color-producto__codigo", text: color }), boton);
  }));
}

// Colores con stock propio: editor (producto nuevo o con stock por color)
const cajaEditor = document.querySelector("[data-editor-colores]");
const totalColores = document.querySelector("[data-colores-total]");
const stockGeneral = document.querySelector("[data-stock-general]");
let editor = null;

function actualizarTotal() {
  if (!editor || MODO !== "nuevo") return;
  const hay = editor.items.length > 0;
  if (stockGeneral) stockGeneral.hidden = hay;
  totalColores.hidden = !hay;
  const suma = editor.items.reduce((t, i) => t + (Number.isInteger(i.stock) ? i.stock : 0), 0);
  totalColores.textContent = `Stock total: ${plural(suma, "unidad", "unidades")} (la suma de los colores).`;
}

if (cajaEditor) {
  editor = editorColores(cajaEditor, {
    items: (datos.variantes || []).map((v) => ({ id: v.id, nombre: v.nombre, hex: v.hex, activa: v.activa,
      stockActual: v.stock, abiertos: v.abiertos || 0 })),
    paleta,
    max: MAX_COLORES,
    maxNombre: datos.maxNombreColor || 30,
    // Al crear, cada color lleva su stock; al editar, solo los colores nuevos (stock inicial)
    conStock: (item) => !item.id,
    etiquetaStock: MODO === "nuevo" ? "Stock" : "Stock inicial",
    alCambiar: () => { marcar(); actualizarTotal(); },
    quitar: (item) => {
      // Qué hacer en vez de quitarlo: si ya no se vende, solo se explica por qué sigue
      const cola = item.activa === false ? "por eso no se puede quitar, pero ya no se vende." : "para que no se venda, desmarcá «Se vende».";
      if (item.stockActual > 0) return { motivo: `Tiene ${plural(item.stockActual, "unidad", "unidades")}: ${cola}` };
      if (item.abiertos > 0) return { motivo: `Tiene ${plural(item.abiertos, "pedido abierto", "pedidos abiertos")}: ${cola}` };
      if ((datos.variantes || []).length === 1) return { motivo: item.activa === false ? "Es el único color: no se puede quitar, pero ya no se vende." : "Es el único color: si no querés venderlo, desmarcá «Se vende»." };
      return { hacer: () => quitarColor(item) };
    },
  });
  actualizarTotal();
}

function quitarColor(item) {
  preguntar({
    titulo: `Quitar ${item.nombre}`,
    texto: `${item.nombre} deja de ser un color de este producto. Los pedidos ya hechos lo conservan.` +
      (sucio ? " Tenés otros cambios sin guardar: se van a perder." : ""),
    boton: "Quitar el color", listo: `Se quitó ${item.nombre}.`,
    hacer: () => api(`/admin/api/productos/${encodeURIComponent(id)}/colores/${encodeURIComponent(item.id)}/quitar`,
      { metodo: "POST" }),
  });
}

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
    descripcion: valores.get("descripcion") || null,
    imagenes: imagenes.filter((f) => f.estado !== "falta").map((f) => f.id),
  };
  if (MODO === "compartido") cuerpo.colores = colores;
  const problemaColor = editor?.validar();
  if (editor && MODO === "variantes") {
    cuerpo.variantes = editor.items.map((i) => (i.id
      ? { id: i.id, nombre: i.nombre.trim(), hex: i.hex, activa: i.activa !== false }
      : { nombre: i.nombre.trim(), hex: i.hex, activa: i.activa !== false, stock_inicial: i.stock, a_paleta: !!i.a_paleta }));
  }
  const locales = [];
  if (String(cuerpo.nombre).trim().length < 2) locales.push(["nombre", "Escribí el nombre del producto."]);
  if (!cuerpo.categoria) locales.push(["categoria", "Elegí una categoría."]);
  if (!(precio > 0)) locales.push(["precio", "Escribí el precio en pesos, por ejemplo 12500."]);
  if (id) {
    Object.assign(cuerpo, { version: datos.version });
    if (listaAnteriores) cuerpo.fotos_anteriores = anteriores;
  } else if (editor && editor.items.length) {
    // Con colores, el stock va en cada color: el total lo calcula la tienda
    Object.assign(cuerpo, { estado: boton.dataset.estado || "borrador",
      variantes: editor.items.map((i) => ({ nombre: i.nombre.trim(), hex: i.hex, activa: i.activa !== false,
        stock: i.stock, a_paleta: !!i.a_paleta })) });
  } else {
    const stock = Number(valores.get("stock"));
    if (!Number.isInteger(stock) || stock < 0) locales.push(["stock", "El stock tiene que ser un número entero, 0 o más."]);
    Object.assign(cuerpo, { stock, estado: boton.dataset.estado || "borrador" });
  }
  if (locales.length || problemaColor) {
    locales.forEach(([campo, mensaje]) => errorEnCampo(campo, mensaje));
    if (locales.length) document.getElementById(locales[0][0] === "stock" ? "stock-inicial" : locales[0][0])?.focus();
    else problemaColor.focus();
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
      const mensaje = String(item.msg || "").replace(/^Value error, /, "");
      let lugar = null;
      if (campo === "variantes" && Number.isInteger(item.loc?.[2])) lugar = editor?.errorEnFila(item.loc[2], mensaje);
      else if (campo === "variantes") { errorColores.textContent = mensaje; lugar = errorColores; }
      else lugar = campo && errorEnCampo(campo, mensaje);
      primero ||= lugar;
    }
    if (!primero) {
      const codigoError = String(error.detalle?.codigo || "");
      const destino = codigoError.startsWith("foto") ? errorImagenes
        : ["colores", "quitar_color", "sin_colores"].includes(codigoError) ? errorColores : errorGeneral;
      destino.textContent = error.message;
      primero = destino;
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

/* ---------- Stock por color (todo junto o nada) ---------- */
const formStockColores = document.querySelector("[data-stock-colores]");
const vistos = Object.fromEntries((datos.variantes || []).map((v) => [v.id, v.stock]));
formStockColores?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const error = document.getElementById("error-stock");
  error.textContent = "";
  const campos = [...formStockColores.querySelectorAll("[data-stock-color]")];
  campos.forEach((c) => c.removeAttribute("aria-invalid"));
  const malo = campos.find((c) => c.value === "" || !Number.isInteger(Number(c.value)) || Number(c.value) < 0 || Number(c.value) > 100000);
  if (malo) {
    error.textContent = "Cada color necesita un número entero, de 0 a 100000.";
    malo.setAttribute("aria-invalid", "true");
    malo.focus();
    return;
  }
  const cambios = campos.map((c) => ({ id: c.dataset.stockColor, anterior: vistos[c.dataset.stockColor], nuevo: Number(c.value) }))
    .filter((c) => c.anterior !== c.nuevo);
  if (!cambios.length) { avisar("No había cambios de stock."); return; }
  const boton = formStockColores.querySelector("button[type=submit]");
  ocupado(boton, true, "Guardando…");
  try {
    const r = await api(`/admin/api/productos/${encodeURIComponent(id)}/stock`, { metodo: "POST", datos: { colores: cambios } });
    for (const v of r.producto.variantes) {
      vistos[v.id] = v.stock;
      const campo = formStockColores.querySelector(`[data-stock-color="${v.id}"]`);
      if (campo) campo.value = v.stock;
    }
    pintarTotalStock(r.producto);
    avisar(`Stock guardado: ${plural(r.producto.stock, "unidad", "unidades")} en total.`);
  } catch (e) {
    error.textContent = e.message;
    if (e.detalle?.codigo === "stock_cambio" && e.detalle.colores) {
      // Entró una venta: se muestran los valores actuales para decidir de nuevo
      for (const [vid, stock] of Object.entries(e.detalle.colores)) {
        vistos[vid] = stock;
        const campo = formStockColores.querySelector(`[data-stock-color="${vid}"]`);
        if (campo) { campo.value = stock; campo.setAttribute("aria-invalid", "true"); }
      }
    }
  } finally {
    ocupado(boton, false);
  }
});

function pintarTotalStock(p) {
  const nodo = document.querySelector("[data-stock-total]");
  if (!nodo) return;
  nodo.textContent = `Total: ${plural(p.stock, "unidad", "unidades")}` +
    (p.stock_vendible !== p.stock ? `, se venden ${p.stock_vendible}.` : ".");
}

// Mientras se escribe, el total muestra lo que va a quedar (todavía sin guardar)
formStockColores?.addEventListener("input", () => {
  let total = 0, vendible = 0;
  for (const campo of formStockColores.querySelectorAll("[data-stock-color]")) {
    const n = Math.max(0, Number.parseInt(campo.value, 10) || 0);
    total += n;
    const v = (datos.variantes || []).find((x) => x.id === campo.dataset.stockColor);
    if (!v || v.activa !== false) vendible += n;
  }
  pintarTotalStock({ stock: total, stock_vendible: vendible });
});

/* ---------- Separar el stock por color (o agregar colores a un producto sin colores) ---------- */
const separar = document.querySelector("[data-separar]");
const NOMBRES_CONOCIDOS = { "#d4af37": "Dorado", "#ffd700": "Dorado", "#c0c0c0": "Plateado", "#000000": "Negro", "#ffffff": "Blanco" };
let editorSeparar = null;

function sugerirNombres(codigos) {
  // Nombre de la paleta (por código) o de los conocidos; sin repetir
  const usados = new Set();
  return codigos.map((hex) => {
    let nombre = paleta.find((c) => c.hex === hex)?.nombre || NOMBRES_CONOCIDOS[hex] || "";
    if (nombre) {
      let n = 2;
      const base = nombre;
      while (usados.has(claveColor(nombre))) nombre = `${base} ${n++}`;
      usados.add(claveColor(nombre));
    }
    return { nombre, hex, activa: true, stock: 0 };
  });
}

function pintarSuma() {
  const suma = editorSeparar.items.reduce((t, i) => t + (Number.isInteger(i.stock) ? i.stock : 0), 0);
  const nodo = separar.querySelector("[data-separar-suma]");
  nodo.textContent = `Repartiste ${suma} de ${datos.stock}.`;
  nodo.classList.toggle("es-exacta", suma === datos.stock && editorSeparar.items.length > 0);
}

document.querySelector("[data-abrir-separar]")?.addEventListener("click", () => {
  if (sucio && !confirm("Tenés cambios sin guardar en los datos del producto. ¿Seguís igual? Se van a perder.")) return;
  editorSeparar = editorColores(separar.querySelector("[data-editor-separar]"), {
    items: sugerirNombres(colores), paleta, max: MAX_COLORES, maxNombre: datos.maxNombreColor || 30,
    conStock: () => true, habilitar: false, alCambiar: pintarSuma,
  });
  separar.querySelector("[data-separar-error]").textContent = "";
  pintarSuma();
  separar.showModal();
});
separar?.querySelector("[data-separar-volver]")?.addEventListener("click", () => separar.close());
separar?.querySelector("form")?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const error = separar.querySelector("[data-separar-error]");
  error.textContent = "";
  const problema = editorSeparar.validar();
  if (problema) { problema.focus(); return; }
  if (!editorSeparar.items.length) { error.textContent = "Agregá al menos un color."; return; }
  const suma = editorSeparar.items.reduce((t, i) => t + i.stock, 0);
  if (suma !== datos.stock) {
    error.textContent = `El reparto tiene que sumar exactamente ${datos.stock}: ahora suma ${suma}.`;
    return;
  }
  const boton = separar.querySelector("[data-separar-confirmar]");
  ocupado(boton, true, "Separando…");
  try {
    await api(`/admin/api/productos/${encodeURIComponent(id)}/separar`, { metodo: "POST", datos: {
      anterior: datos.stock,
      variantes: editorSeparar.items.map((i) => ({ nombre: i.nombre.trim(), hex: i.hex, stock: i.stock, a_paleta: !!i.a_paleta })),
    } });
    volverConAviso("Listo: el stock quedó separado por color.");
  } catch (e) {
    ocupado(boton, false);
    const lista = Array.isArray(e.detalle) ? e.detalle : [];
    const fila = lista.find((d) => d.loc?.[1] === "variantes" && Number.isInteger(d.loc?.[2]));
    if (fila) editorSeparar.errorEnFila(fila.loc[2], String(fila.msg).replace(/^Value error, /, ""));
    else error.textContent = e.message;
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
