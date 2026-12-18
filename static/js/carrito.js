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

// Productos que ya no existen en la tienda (se detectan al consultar la API)
const noDisponibles = new Set();
function filaItem(item, indice) {
  const agotado = noDisponibles.has(item.producto_id);
  const tope = Number.isFinite(item.stock) && item.stock > 0 ? item.stock : Infinity;
  const nombreLinea = `${item.nombre}${item.color ? `, ${nombreColor(item.color)}` : ""}`;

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
          ? el("p", { class: "item__color" }, el("span", { style: `--c:${item.color}`, "aria-hidden": "true" }), nombreColor(item.color))
          : null,
        el("p", { class: "item__unitario" }, `${formatearPrecio(item.precio)} c/u`),
        agotado ? el("p", { class: "item__alerta" }, "Este producto ya no está disponible. Quitalo para poder seguir con la compra.") : null,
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
  const total = subtotal(carrito.filter((i) => !noDisponibles.has(i.producto_id)));
  nodos.subtotal.textContent = formatearPrecio(total);
  nodos.total.textContent = formatearPrecio(total);
  const bloqueado = carrito.some((i) => noDisponibles.has(i.producto_id));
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
  const carrito = leerCarrito();
  const cambios = [];
  noDisponibles.clear();
  carrito.forEach((item) => {
    const p = porId.get(item.producto_id);
    if (!p) { noDisponibles.add(item.producto_id); return; }
    const precio = Number(p.precio);
    if (precio !== item.precio) cambios.push(`cambió el precio de ${p.nombre}`);
    item.precio = precio;
    item.nombre = p.nombre;
    item.foto = p.fotos?.[0] || null;
    item.stock = Number(p.stock) || 0;
    if (item.stock <= 0) noDisponibles.add(item.producto_id);
    else if (item.cantidad > item.stock) {
      item.cantidad = item.stock;
      cambios.push(`ajustamos ${p.nombre} al stock disponible (${item.stock})`);
    }
  });
  nodos.avisoLista.textContent = cambios.length ? `Actualizamos tu carrito: ${cambios.join("; ")}.` : "";
  guardarCarrito(carrito);
}

// Con productos que ya no se pueden comprar, no se avanza al checkout
nodos.continuar.addEventListener("click", (e) => {
  if (leerCarrito().some((i) => noDisponibles.has(i.producto_id))) {
    e.preventDefault();
    nodos.errorEnvio.textContent = "Quitá los productos que ya no están disponibles para seguir con la compra.";
  }
});

alCambiarCarrito(pintar);
pintar();
sincronizar();
