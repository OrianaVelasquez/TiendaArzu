// Página del carrito: lista editable y resumen. La compra se termina en /checkout
// (static/js/checkout.js); POST /pedidos/ sigue disponible para clientes anteriores.

import { listarProductos } from "./api.js";
import { leerCarrito, guardarCarrito, cambiarCantidad, quitarDelCarrito, subtotal, cantidadTotal, alCambiarCarrito } from "./carrito-estado.js";
import { el, formatearPrecio, nombreColor, colorValido, movimientoReducido } from "./utilidades.js";
import { sinFoto } from "./piezas.js";

const $ = (s) => document.querySelector(s);
const nodos = {
  cuerpo: $("[data-cuerpo]"),
  vacio: $("[data-carrito-vacio]"),
  lista: $("[data-lista]"),
  avisoLista: $("[data-aviso-lista]"),
  cuenta: $("[data-cuenta]"),
  subtotal: $("[data-subtotal]"),
  total: $("[data-total]"),
  continuar: $("[data-continuar]"),
  errorEnvio: $("[data-error-envio]"),
};

const ICONO_QUITAR = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>';

// Líneas que no se pueden comprar así como están (se detectan al consultar la API).
// Clave: producto + color. Valor: { texto, elegir } (elegir: ofrecer otro color).
// Nunca se cambia el color por otro: la persona elige o quita la línea.
const noDisponibles = new Map();
const claveLinea = (i) => `${i.producto_id}|${i.variante_id || ""}|${i.color || ""}`;
const nombreDelColor = (i) => i.variante?.nombre || (i.color ? nombreColor(i.color) : "");
const bloqueada = (i) => noDisponibles.has(claveLinea(i));

function filaItem(item, indice) {
  const problema = noDisponibles.get(claveLinea(item));
  const agotado = Boolean(problema);
  const tope = Number.isFinite(item.stock) && item.stock > 0 ? item.stock : Infinity;
  const colorLinea = nombreDelColor(item);
  const nombreLinea = `${item.nombre}${colorLinea ? `, ${colorLinea}` : ""}`;

  const menos = el("button", { type: "button", "aria-label": `Restar una unidad de ${nombreLinea}`, disabled: item.cantidad <= 1 || agotado }, "−");
  const mas = el("button", { type: "button", "aria-label": `Sumar una unidad de ${nombreLinea}`, disabled: item.cantidad >= tope || agotado }, "+");
  menos.addEventListener("click", () => cambiarCantidad(indice, item.cantidad - 1));
  mas.addEventListener("click", () => cambiarCantidad(indice, item.cantidad + 1));

  const quitar = el("button", { type: "button", class: "item__quitar", "aria-label": `Quitar ${nombreLinea} del carrito` }, "Quitar");
  quitar.insertAdjacentHTML("afterbegin", ICONO_QUITAR);

  const li = el("li", { class: `item${agotado ? " item--agotado" : ""}` },
    el("div", { class: "item__interior" },
      el("div", { class: "item__foto" },
        item.foto ? el("img", { src: item.foto, alt: "", loading: "lazy" }) : sinFoto(item)),
      el("div", { class: "item__datos" },
        el("h3", { class: "item__nombre" }, item.nombre),
        item.color && colorValido(item.color)
          ? el("p", { class: "item__color" }, el("span", { style: `--c:${item.color}`, "aria-hidden": "true" }), colorLinea)
          : null,
        el("p", { class: "item__unitario" }, `${formatearPrecio(item.precio)} c/u`),
        agotado ? el("p", { class: "item__alerta" }, problema.texto) : null,
        agotado && problema.elegir
          ? el("p", { class: "item__elegir" }, el("a", { href: `/productos-tienda?producto=${encodeURIComponent(item.producto_id)}` }, "Elegir otro color"))
          : null,
      ),
      el("div", { class: "item__acciones" },
        el("div", { class: "cantidad", role: "group", "aria-label": `Cantidad de ${nombreLinea}` },
          menos, el("output", { "aria-live": "polite" }, String(item.cantidad)), mas),
        el("p", { class: "item__total precio" }, formatearPrecio(item.precio * item.cantidad)),
        quitar,
      ),
    ),
  );

  quitar.addEventListener("click", () => {
    if (movimientoReducido()) { quitarDelCarrito(indice); return; }
    li.dataset.saliendo = "true";
    let hecho = false;
    const terminar = () => { if (!hecho) { hecho = true; quitarDelCarrito(indice); } };
    li.addEventListener("transitionend", (ev) => { if (ev.target === li && ev.propertyName === "grid-template-rows") terminar(); });
    setTimeout(terminar, 700);
  });
  return li;
}

function pintar() {
  const carrito = leerCarrito();
  const vacio = carrito.length === 0;
  nodos.cuerpo.hidden = vacio;
  nodos.vacio.hidden = !vacio;
  const n = cantidadTotal(carrito);
  nodos.cuenta.textContent = vacio ? "" : `${n} ${n === 1 ? "pieza" : "piezas"}`;
  if (vacio) return;

  nodos.lista.replaceChildren(...carrito.map(filaItem));
  const total = subtotal(carrito.filter((i) => !bloqueada(i)));
  nodos.subtotal.textContent = formatearPrecio(total);
  nodos.total.textContent = formatearPrecio(total);
  const bloqueado = carrito.some(bloqueada);
  nodos.continuar.setAttribute("aria-disabled", String(bloqueado));
  if (!bloqueado) nodos.errorEnvio.textContent = "";
}

/* ---------- Actualiza precios, fotos y stock con los datos de la tienda ---------- */
async function sincronizar({ refrescar = false } = {}) {
  let productos;
  try {
    productos = await listarProductos({ refrescar });
  } catch {
    nodos.avisoLista.textContent = "No pudimos confirmar precios y stock en este momento. Los vas a ver confirmados en el siguiente paso.";
    return;
  }
  const porId = new Map(productos.map((p) => [p._id, p]));
  let carrito = leerCarrito();
  const cambios = [];
  noDisponibles.clear();
  const marcar = (item, texto, elegir = false) => noDisponibles.set(claveLinea(item), { texto, elegir });
  carrito.forEach((item) => {
    const p = porId.get(item.producto_id);
    if (!p) { marcar(item, "Este producto ya no está disponible. Quitalo para poder seguir con la compra."); return; }
    const precio = Number(p.precio);
    if (precio !== item.precio) cambios.push(`cambió el precio de ${p.nombre}`);
    item.precio = precio;
    item.nombre = p.nombre;
    item.foto = p.fotos?.[0] || null;

    const variantes = Array.isArray(p.variantes) ? p.variantes : [];
    let stock;
    if (variantes.length) {
      let v = item.variante_id ? variantes.find((x) => x.id === item.variante_id) : null;
      if (!item.variante_id && item.color) {
        // Carrito anterior a los colores con stock: sólo si el código es de un único color
        const iguales = variantes.filter((x) => x.hex === String(item.color).trim().toLowerCase());
        if (iguales.length === 1) v = iguales[0];
      }
      if (!v) {
        item.stock = 0;
        marcar(item, item.variante_id || item.color
          ? `El color ${nombreDelColor(item) || "elegido"} ya no está disponible. Elegí otro color o quitalo.`
          : "Elegí un color para esta pieza o quitala.", true);
        return;
      }
      item.variante_id = v.id;
      item.variante = { nombre: v.nombre, hex: v.hex };
      item.color = v.hex;
      stock = Number(v.stock) || 0;
    } else {
      if (item.variante_id) {
        item.stock = 0;
        marcar(item, "Esta pieza cambió sus opciones de color. Elegila de nuevo o quitala.", true);
        return;
      }
      stock = Number(p.stock) || 0;
    }
    item.stock = stock;
    if (stock <= 0) {
      marcar(item, variantes.length
        ? `El color ${nombreDelColor(item)} se quedó sin stock. Elegí otro color o quitalo.`
        : "Este producto se quedó sin stock. Quitalo para poder seguir con la compra.", variantes.length > 0);
    } else if (item.cantidad > stock) {
      item.cantidad = stock;
      cambios.push(`ajustamos ${p.nombre}${item.variante ? ` (${item.variante.nombre})` : ""} al stock disponible (${stock})`);
    }
  });
  // Dos líneas que resultaron ser el mismo color se juntan (sin pasar el stock)
  const unidas = [];
  for (const item of carrito) {
    const igual = item.variante_id && unidas.find((u) => u.producto_id === item.producto_id && u.variante_id === item.variante_id);
    if (igual) igual.cantidad = Math.min(igual.cantidad + item.cantidad, igual.stock || Infinity);
    else unidas.push(item);
  }
  carrito = unidas;
  nodos.avisoLista.textContent = cambios.length ? `Actualizamos tu carrito: ${cambios.join("; ")}.` : "";
  guardarCarrito(carrito);
}

// Con productos que ya no se pueden comprar, no se avanza al checkout
nodos.continuar.addEventListener("click", (e) => {
  if (leerCarrito().some(bloqueada)) {
    e.preventDefault();
    nodos.errorEnvio.textContent = "Revisá las piezas marcadas: elegí otro color o quitalas para seguir con la compra.";
  }
});

alCambiarCarrito(pintar);
pintar();
sincronizar();
