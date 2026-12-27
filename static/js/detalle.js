// Ficha de producto en un <dialog>: galería, colores, stock, cantidad y agregar al carrito.

import { el, formatearPrecio, nombreCategoria, colorValido, nombreColor } from "./utilidades.js";
import { fotoProducto, sinFoto, estadoStock } from "./piezas.js";
import { agregarAlCarrito, enCarrito } from "./carrito-estado.js";
import { mostrarAviso, volarAlCarrito } from "./app.js";

const dialogo = document.querySelector("[data-detalle]");
const $ = (sel) => dialogo.querySelector(sel);

const nodos = {
  fotos: $("[data-fotos]"),
  miniaturas: $("[data-miniaturas]"),
  cat: $("[data-d-cat]"),
  nombre: $("[data-d-nombre]"),
  precio: $("[data-d-precio]"),
  stock: $("[data-d-stock]"),
  descripcion: $("[data-d-descripcion]"),
  coloresCaja: $("[data-d-colores-caja]"),
  colores: $("[data-d-colores]"),
  colorNombre: $("[data-d-color-nombre]"),
  agotados: $("[data-d-agotados]"),
  menos: $("[data-menos]"),
  mas: $("[data-mas]"),
  valor: $("[data-valor]"),
  agregar: $("[data-agregar]"),
  agregarTexto: $("[data-agregar-texto]"),
  mensaje: $("[data-d-mensaje]"),
};

let actual = null;
let cantidad = 1;
let color = null;
let variante = null;   // color elegido de un producto con stock por color
let alCerrar = null;

const variantesDe = (p) => (Array.isArray(p?.variantes) ? p.variantes : []).filter((v) => v && v.id && colorValido(v.hex));
const stockDe = (v) => Number(v?.stock) || 0;

// Lo que todavía se puede sumar: del color elegido, o del producto si no tiene colores propios
function disponible() {
  if (!actual) return 0;
  if (variantesDe(actual).length) {
    if (!variante) return Math.max(0, ...variantesDe(actual).map((v) => stockDe(v) - enCarrito(actual._id, v.id)));
    return Math.max(0, stockDe(variante) - enCarrito(actual._id, variante.id));
  }
  return Math.max(0, (Number(actual.stock) || 0) - enCarrito(actual._id));
}

function pintarCantidad() {
  const max = disponible();
  cantidad = Math.max(1, Math.min(cantidad, Math.max(1, max)));
  nodos.valor.textContent = String(cantidad);
  nodos.menos.disabled = cantidad <= 1;
  nodos.mas.disabled = cantidad >= max;
  const sinStock = variante ? stockDe(variante) <= 0 : (Number(actual.stock) || 0) <= 0;
  nodos.agregar.disabled = sinStock || max <= 0;
  nodos.agregarTexto.textContent = sinStock ? "Sin stock por ahora" : max <= 0 ? "Ya está todo en tu carrito" : "Agregar al carrito";
}

function pintarStock() {
  // Con un color elegido, el aviso es el de ese color
  const { nivel, texto } = estadoStock(variante ? { stock: variante.stock } : actual);
  nodos.stock.textContent = texto;
  nodos.stock.dataset.nivel = nivel;
}

// Consulta por WhatsApp: el enlace sólo existe si hay un número configurado
// en templates/contenido/marca.html (`whatsapp`). El mensaje nombra la pieza.
function pintarConsulta() {
  const enlace = dialogo.querySelector("[data-consulta-whatsapp]");
  if (!enlace) return;
  const texto = `Hola, quiero consultar por ${actual.nombre || "un accesorio"} de Arzú.`;
  enlace.href = `https://wa.me/${enlace.dataset.numero}?text=${encodeURIComponent(texto)}`;
}

function irAFoto(i) {
  const foto = nodos.fotos.children[i];
  if (!foto) return;
  nodos.fotos.scrollTo({ left: foto.offsetLeft, behavior: "smooth" });
}

function pintarGaleria() {
  const fotos = (actual.fotos || []).filter((f) => typeof f === "string" && f.trim());
  nodos.fotos.replaceChildren();
  nodos.miniaturas.replaceChildren();
  if (!fotos.length) {
    nodos.fotos.append(el("div", { class: "detalle__foto" }, sinFoto(actual)));
    return;
  }
  fotos.forEach((src, i) => {
    nodos.fotos.append(el("div", { class: "detalle__foto" },
      el("img", { src, alt: `${actual.nombre}, foto ${i + 1} de ${fotos.length}`, decoding: "async", loading: i === 0 ? "eager" : "lazy" })));
  });
  if (fotos.length > 1) {
    fotos.forEach((src, i) => {
      nodos.miniaturas.append(el("button", {
        type: "button",
        class: "detalle__mini",
        "aria-label": `Ver foto ${i + 1}`,
        "aria-current": i === 0 ? "true" : "false",
        onclick: () => irAFoto(i),
      }, el("img", { src, alt: "", loading: "lazy" })));
    });
  }
}

// Marca la miniatura de la foto visible al deslizar
nodos.fotos.addEventListener("scroll", () => {
  const i = Math.round(nodos.fotos.scrollLeft / Math.max(1, nodos.fotos.clientWidth));
  [...nodos.miniaturas.children].forEach((b, k) => b.setAttribute("aria-current", String(k === i)));
}, { passive: true });

function elegirColor(c, v = null) {
  color = c;
  variante = v;
  nodos.colorNombre.textContent = v ? v.nombre : c ? nombreColor(c) : "elegí uno";
  dialogo.style.setProperty("--color-elegido", c || "transparent");
  dialogo.dataset.conColor = String(Boolean(c));
  nodos.mensaje.textContent = "";
}

// Colores con su propio stock: los agotados se ven tachados y no se pueden elegir
function pintarVariantes(variantes) {
  nodos.colores.replaceChildren();
  nodos.coloresCaja.hidden = false;
  const conStock = variantes.filter((v) => stockDe(v) > 0);
  const agotados = variantes.filter((v) => stockDe(v) <= 0);
  variantes.forEach((v) => {
    const agotado = stockDe(v) <= 0;
    const input = el("input", {
      type: "radio", name: "color-detalle", value: v.id,
      "aria-label": agotado ? `${v.nombre}, sin stock` : v.nombre,
      disabled: agotado,
    });
    input.addEventListener("change", () => { elegirColor(v.hex, v); pintarStock(); pintarCantidad(); });
    if (conStock.length === 1 && conStock[0] === v) input.checked = true;
    nodos.colores.append(el("label", {
      class: `color-opcion${agotado ? " es-agotado" : ""}`, style: `--c:${v.hex}`,
      title: agotado ? `${v.nombre}: sin stock` : v.nombre,
    }, input, el("span")));
  });
  if (nodos.agotados) {
    nodos.agotados.textContent = agotados.length ? `Sin stock: ${agotados.map((v) => v.nombre).join(", ")}.` : "";
    nodos.agotados.hidden = !agotados.length;
  }
  // Un único color con stock se elige solo; si no, la persona elige
  if (conStock.length === 1) elegirColor(conStock[0].hex, conStock[0]);
  else elegirColor(null, null);
}

function pintarColores() {
  const variantes = variantesDe(actual);
  if (variantes.length) { pintarVariantes(variantes); return; }
  if (nodos.agotados) { nodos.agotados.textContent = ""; nodos.agotados.hidden = true; }
  const colores = (actual.colores || []).filter(colorValido);
  nodos.colores.replaceChildren();
  nodos.coloresCaja.hidden = colores.length === 0;
  colores.forEach((c, i) => {
    const input = el("input", { type: "radio", name: "color-detalle", value: c, "aria-label": nombreColor(c) });
    input.addEventListener("change", () => elegirColor(c));
    nodos.colores.append(el("label", { class: "color-opcion", style: `--c:${c}`, title: nombreColor(c) }, input, el("span")));
    if (colores.length === 1 && i === 0) { input.checked = true; }
  });
  elegirColor(colores.length === 1 ? colores[0] : null);
}

export function abrirDetalle(producto, { cerrar } = {}) {
  actual = producto;
  cantidad = 1;
  alCerrar = cerrar || null;
  const cat = nombreCategoria(producto.categoria);
  nodos.cat.textContent = producto.tipo ? `${cat}, ${producto.tipo}` : cat;
  nodos.nombre.textContent = producto.nombre || "Sin nombre";
  nodos.precio.textContent = formatearPrecio(producto.precio);
  // Texto simple (nunca HTML): los saltos de línea los respeta el CSS
  const descripcion = typeof producto.descripcion === "string" ? producto.descripcion.trim() : "";
  nodos.descripcion.textContent = descripcion;
  nodos.descripcion.hidden = !descripcion;
  nodos.mensaje.textContent = "";
  pintarGaleria();
  pintarConsulta();
  pintarColores();
  pintarStock();
  pintarCantidad();
  if (!dialogo.open) dialogo.showModal();
  nodos.fotos.scrollLeft = 0;
  document.documentElement.style.overflow = "hidden";
}

export function cerrarDetalle() {
  if (!dialogo.open) return;
  dialogo.dataset.cerrando = "true";
  const terminar = () => {
    dialogo.dataset.cerrando = "false";
    dialogo.close();
  };
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) terminar();
  else setTimeout(terminar, 260);
}

dialogo.addEventListener("close", () => {
  document.documentElement.style.overflow = "";
  dialogo.dataset.cerrando = "false";
  const cb = alCerrar;
  alCerrar = null;
  actual = null;
  cb?.();
});

dialogo.addEventListener("cancel", (e) => { e.preventDefault(); cerrarDetalle(); });
dialogo.querySelector("[data-cerrar-detalle]").addEventListener("click", cerrarDetalle);
// Clic en el fondo oscuro
dialogo.addEventListener("click", (e) => { if (e.target === dialogo) cerrarDetalle(); });

nodos.menos.addEventListener("click", () => { cantidad--; pintarCantidad(); });
nodos.mas.addEventListener("click", () => { cantidad++; pintarCantidad(); });

nodos.agregar.addEventListener("click", async () => {
  if (!actual) return;
  const hayColores = !nodos.coloresCaja.hidden;
  if (hayColores && !color && !variante) {
    nodos.mensaje.textContent = "Elegí un color para continuar.";
    nodos.coloresCaja.animate(
      [{ transform: "translateX(0)" }, { transform: "translateX(-6px)" }, { transform: "translateX(6px)" }, { transform: "translateX(0)" }],
      { duration: 320, easing: "ease-in-out" },
    );
    nodos.colores.querySelector("input:not(:disabled)")?.focus();
    return;
  }
  const producto = actual;
  const elegida = variante;
  const resultado = agregarAlCarrito(producto, { variante: elegida, color, cantidad });
  if (!resultado.ok) {
    nodos.mensaje.textContent = resultado.motivo;
    pintarCantidad();
    return;
  }
  nodos.agregar.dataset.listo = "true";
  nodos.agregarTexto.textContent = "¡Agregado!";
  await volarAlCarrito(nodos.agregar, color || "#49b976");
  mostrarAviso({
    titulo: `Sumaste ${producto.nombre}`,
    texto: resultado.motivo || `${resultado.cantidad} ${resultado.cantidad === 1 ? "unidad" : "unidades"}${elegida ? `, color ${elegida.nombre}` : color ? `, color ${nombreColor(color)}` : ""}.`,
    foto: fotoProducto(producto),
    enlace: { href: "/carrito", texto: "Ver carrito" },
  });
  setTimeout(() => {
    nodos.agregar.dataset.listo = "false";
    if (actual === producto) { cantidad = 1; pintarCantidad(); }
  }, 900);
});
