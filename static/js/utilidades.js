// Utilidades compartidas: formato de precios, categorías, colores y movimiento.

const formatoPesos = new Intl.NumberFormat("es-AR", {
  style: "currency",
  currency: "ARS",
  maximumFractionDigits: 0,
});

export function formatearPrecio(valor) {
  return formatoPesos.format(Number(valor) || 0);
}

// "Aros", "aro", "ÁROS " -> "aro" ; "Collares" / "collar" -> "collar"
export function claveCategoria(texto) {
  let t = String(texto ?? "")
    .trim()
    .toLowerCase()
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "");
  if (/[rlndz]es$/.test(t)) t = t.slice(0, -2);
  else if (t.endsWith("s")) t = t.slice(0, -1);
  return t;
}

const NOMBRES_CATEGORIA = {
  aro: "Aros",
  pulsera: "Pulseras",
  collar: "Collares",
  anillo: "Anillos",
  tobillera: "Tobilleras",
  gargantilla: "Gargantillas",
};
const BAJADAS_CATEGORIA = {};

// Los nombres y bajadas que se editan en el panel (Categorías) llegan en la página
// (templates/base.html, #datos-categorias). Sin ellos quedan los de arriba.
try {
  const editadas = JSON.parse(document.getElementById("datos-categorias")?.textContent || "{}");
  for (const [clave, datos] of Object.entries(editadas)) {
    if (datos?.nombre) NOMBRES_CATEGORIA[clave] = String(datos.nombre);
    if (datos?.bajada) BAJADAS_CATEGORIA[clave] = String(datos.bajada);
  }
} catch { /* sin datos: nombres de siempre */ }

export function bajadaCategoria(texto) {
  return BAJADAS_CATEGORIA[claveCategoria(texto)] || "";
}

export function nombreCategoria(texto) {
  const clave = claveCategoria(texto);
  if (NOMBRES_CATEGORIA[clave]) return NOMBRES_CATEGORIA[clave];
  const limpio = String(texto ?? "").trim();
  return limpio ? limpio[0].toUpperCase() + limpio.slice(1) : "Sin categoría";
}

// Nombres legibles para colores frecuentes; si no, se muestra el código.
const NOMBRES_COLOR = {
  "#d4af37": "Dorado",
  "#c0c0c0": "Plateado",
  "#ffd700": "Dorado",
  "#000000": "Negro",
  "#ffffff": "Blanco",
};

export function nombreColor(color) {
  const c = String(color ?? "").trim().toLowerCase();
  return NOMBRES_COLOR[c] || c;
}

export function colorValido(color) {
  return typeof color === "string" && CSS.supports("color", color);
}

export function movimientoReducido() {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function punteroFino() {
  return window.matchMedia("(hover: hover) and (pointer: fine)").matches;
}

// Crea un elemento con atributos e hijos sin usar innerHTML con datos externos.
export function el(etiqueta, atributos = {}, ...hijos) {
  const nodo = document.createElement(etiqueta);
  for (const [clave, valor] of Object.entries(atributos)) {
    if (valor === false || valor == null) continue;
    if (clave === "class") nodo.className = valor;
    else if (clave === "style") nodo.style.cssText = valor;
    else if (clave.startsWith("on") && typeof valor === "function") nodo.addEventListener(clave.slice(2), valor);
    else if (clave in nodo && typeof valor !== "string") nodo[clave] = valor;
    else nodo.setAttribute(clave, valor === true ? "" : valor);
  }
  for (const hijo of hijos.flat()) {
    if (hijo == null || hijo === false) continue;
    nodo.append(hijo instanceof Node ? hijo : document.createTextNode(String(hijo)));
  }
  return nodo;
}
