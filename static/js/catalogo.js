// Catálogo: carga productos desde la API, filtra, busca, ordena y abre la ficha.
// El estado vive en la URL (?categoria=, ?q=, ?orden=, ?stock=1, ?producto=)
// para que se pueda compartir un enlace o volver atrás.

import { listarProductos, verProducto } from "./api.js";
import { el, bajadaCategoria, claveCategoria, nombreCategoria, nombreColor, movimientoReducido } from "./utilidades.js";
import { crearPieza } from "./piezas.js";
import { abrirDetalle, cerrarDetalle } from "./detalle.js";

const rejilla = document.querySelector("[data-rejilla]");
const estadoTexto = document.querySelector("[data-estado]");
const cajaCats = document.querySelector("[data-cats]");
const buscar = document.querySelector("[data-buscar]");
const orden = document.querySelector("[data-orden]");
const soloStock = document.querySelector("[data-solo-stock]");
const bajada = document.querySelector("[data-bajada]");
const bajadaGeneral = bajada?.textContent || "";

let productos = [];

const estado = (() => {
  const p = new URLSearchParams(location.search);
  return {
    categoria: p.get("categoria") ? claveCategoria(p.get("categoria")) : "",
    q: p.get("q") || "",
    orden: p.get("orden") || "",
    stock: p.get("stock") === "1",
  };
})();

buscar.value = estado.q;
orden.value = estado.orden;
soloStock.checked = estado.stock;

function escribirUrl({ producto = undefined, agregarHistorial = false } = {}) {
  const p = new URLSearchParams(location.search);
  const poner = (k, v) => (v ? p.set(k, v) : p.delete(k));
  poner("categoria", estado.categoria);
  poner("q", estado.q.trim());
  poner("orden", estado.orden);
  poner("stock", estado.stock ? "1" : "");
  if (producto !== undefined) poner("producto", producto);
  const url = `${location.pathname}${p.toString() ? `?${p}` : ""}`;
  if (agregarHistorial) history.pushState(null, "", url);
  else history.replaceState(null, "", url);
}

const normalizar = (t) => String(t ?? "").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");

function coincideBusqueda(p, q) {
  if (!q) return true;
  const texto = normalizar([p.nombre, p.categoria, nombreCategoria(p.categoria), p.tipo, ...(p.colores || []).map(nombreColor), ...(p.variantes || []).map((v) => v.nombre)].join(" "));
  return normalizar(q).split(/\s+/).filter(Boolean).every((palabra) => texto.includes(palabra));
}

function filtrar() {
  let lista = productos.filter((p) =>
    (!estado.categoria || claveCategoria(p.categoria) === estado.categoria) &&
    (!estado.stock || (Number(p.stock) || 0) > 0) &&
    coincideBusqueda(p, estado.q));
  const porPrecio = (a, b) => (Number(a.precio) || 0) - (Number(b.precio) || 0);
  if (estado.orden === "precio-asc") lista.sort(porPrecio);
  else if (estado.orden === "precio-desc") lista.sort((a, b) => porPrecio(b, a));
  else if (estado.orden === "nombre") lista.sort((a, b) => String(a.nombre).localeCompare(String(b.nombre), "es"));
  else lista.sort((a, b) => ((Number(b.stock) || 0) > 0) - ((Number(a.stock) || 0) > 0)); // con stock primero
  return lista;
}

/* ---------- Fichas de categoría (salen de los datos reales) ---------- */
function pintarCategorias() {
  const conteo = new Map();
  productos.forEach((p) => {
    const clave = claveCategoria(p.categoria);
    if (!clave) return;
    const previo = conteo.get(clave) || { nombre: nombreCategoria(p.categoria), cantidad: 0 };
    previo.cantidad++;
    conteo.set(clave, previo);
  });
  // Si la URL pide una categoría que no existe en los datos, igual se muestra (con 0)
  if (estado.categoria && !conteo.has(estado.categoria)) {
    conteo.set(estado.categoria, { nombre: nombreCategoria(estado.categoria), cantidad: 0 });
  }
  const ficha = (clave, nombre, cantidad) => el("button", {
    type: "button",
    class: "ficha",
    "aria-pressed": String(estado.categoria === clave),
    onclick: () => {
      estado.categoria = clave;
      escribirUrl();
      pintarCategorias();
      pintar({ animar: true });
    },
  }, nombre, el("span", { class: "ficha__cant" }, String(cantidad)));

  cajaCats.replaceChildren(
    ficha("", "Todo", productos.length),
    ...[...conteo.entries()]
      .sort((a, b) => b[1].cantidad - a[1].cantidad)
      .map(([clave, { nombre, cantidad }]) => ficha(clave, nombre, cantidad)),
  );
}

/* ---------- Rejilla ---------- */
function pintar({ animar = false } = {}) {
  const lista = filtrar();
  rejilla.setAttribute("aria-busy", "false");

  // Con una categoría elegida, la bajada de esa categoría (panel → Categorías)
  if (bajada) bajada.textContent = (estado.categoria && bajadaCategoria(estado.categoria)) || bajadaGeneral;

  const filtros = [];
  if (estado.categoria) filtros.push(nombreCategoria(estado.categoria));
  if (estado.q.trim()) filtros.push(`“${estado.q.trim()}”`);
  if (estado.stock) filtros.push("con stock");
  estadoTexto.textContent = `${lista.length} ${lista.length === 1 ? "pieza" : "piezas"}${filtros.length ? ` en ${filtros.join(", ")}` : ""}`;

  if (!lista.length) {
    rejilla.replaceChildren(el("div", { class: "catalogo__vacio" },
      el("p", { class: "catalogo__vacio-titulo" }, productos.length ? "No encontramos piezas con esos filtros." : "Todavía no hay productos cargados."),
      el("p", {}, productos.length ? "Probá con otra palabra o mirá toda la colección." : "Volvé pronto, o escribinos y te contamos qué hay disponible."),
      productos.length
        ? el("button", { type: "button", class: "boton", onclick: limpiarFiltros }, "Ver toda la colección")
        : el("a", { class: "boton", href: "/contacto" }, "Escribinos"),
    ));
    return;
  }

  const piezas = lista.map((p, i) => {
    // La primera pieza se agranda sólo si tiene foto: un hueco vacío grande no aporta
    const pieza = crearPieza(p, { destacada: i === 0 && lista.length >= 4 && (p.fotos || []).length > 0 });
    pieza.style.setProperty("--i", Math.min(i, 12));
    return pieza;
  });
  rejilla.replaceChildren(...piezas);
  rejilla.dataset.animar = String(animar && !movimientoReducido());
  if (animar) {
    rejilla.classList.remove("catalogo__rejilla--entra");
    void rejilla.offsetWidth;
    rejilla.classList.add("catalogo__rejilla--entra");
  }
}

function limpiarFiltros() {
  estado.categoria = "";
  estado.q = "";
  estado.stock = false;
  buscar.value = "";
  soloStock.checked = false;
  escribirUrl();
  pintarCategorias();
  pintar({ animar: true });
}

function errorDeCarga(error) {
  rejilla.setAttribute("aria-busy", "false");
  estadoTexto.textContent = "";
  rejilla.replaceChildren(el("div", { class: "catalogo__vacio catalogo__vacio--error" },
    el("p", { class: "catalogo__vacio-titulo" }, "No pudimos cargar la colección."),
    el("p", {}, error.message),
    el("button", { type: "button", class: "boton", onclick: cargar }, "Probar de nuevo"),
  ));
}

/* ---------- Ficha de producto ---------- */
async function abrirProductoPorId(id, { agregarHistorial = false } = {}) {
  let producto = productos.find((p) => p._id === id);
  if (!producto) {
    try {
      producto = await verProducto(id);
    } catch (error) {
      escribirUrl({ producto: "" });
      estadoTexto.textContent = error.estado === 404 || error.estado === 422
        ? "Ese producto ya no está disponible."
        : error.message;
      return;
    }
  }
  if (agregarHistorial) {
    escribirUrl({ producto: id, agregarHistorial: true });
    entradaPropia = true;
  }
  abrirDetalle(producto, {
    cerrar: () => {
      if (cerradoPorHistorial) {
        cerradoPorHistorial = false;
        return;
      }
      // Si abrimos la ficha agregando una entrada, cerrar = volver atrás.
      if (entradaPropia) history.back();
      else if (new URLSearchParams(location.search).get("producto")) escribirUrl({ producto: "" });
      entradaPropia = false;
    },
  });
}

let entradaPropia = false;
let cerradoPorHistorial = false;

rejilla.addEventListener("click", (e) => {
  const enlace = e.target.closest("[data-abrir-producto]");
  if (!enlace || e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
  e.preventDefault();
  abrirProductoPorId(enlace.dataset.abrirProducto, { agregarHistorial: true });
});

// Botón "atrás" del navegador o del celular: cierra o abre la ficha según la URL
window.addEventListener("popstate", () => {
  const id = new URLSearchParams(location.search).get("producto");
  if (id) abrirProductoPorId(id);
  else if (document.querySelector("[data-detalle]").open) {
    entradaPropia = false;
    cerradoPorHistorial = true;
    cerrarDetalle();
  }
});

/* ---------- Controles ---------- */
let esperaBusqueda;
buscar.addEventListener("input", () => {
  clearTimeout(esperaBusqueda);
  esperaBusqueda = setTimeout(() => {
    estado.q = buscar.value;
    escribirUrl();
    pintar();
  }, 180);
});
buscar.addEventListener("keydown", (e) => { if (e.key === "Enter") buscar.blur(); });
orden.addEventListener("change", () => { estado.orden = orden.value; escribirUrl(); pintar({ animar: true }); });
soloStock.addEventListener("change", () => { estado.stock = soloStock.checked; escribirUrl(); pintar({ animar: true }); });

/* ---------- Carga ---------- */
async function cargar() {
  rejilla.setAttribute("aria-busy", "true");
  estadoTexto.textContent = "Cargando la colección…";
  try {
    productos = await listarProductos({ refrescar: true });
  } catch (error) {
    errorDeCarga(error);
    return;
  }
  pintarCategorias();
  pintar({ animar: true });
  const id = new URLSearchParams(location.search).get("producto");
  if (id) abrirProductoPorId(id);
}

cargar();
