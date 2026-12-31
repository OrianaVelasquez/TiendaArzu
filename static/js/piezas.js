// Construye la tarjeta de un producto ("pieza").
// Misma estructura que la macro `pieza` de templates/partials/macros.html.

import { el, formatearPrecio, nombreCategoria, colorValido, nombreColor } from "./utilidades.js";

export function fotoProducto(producto, indice = 0) {
  const foto = producto.fotos?.[indice];
  return typeof foto === "string" && foto.trim() ? foto.trim() : null;
}

export function sinFoto(producto) {
  return el("div", { class: "sin-foto", "aria-hidden": "true" },
    el("span", { class: "sin-foto__inicial" }, (producto.nombre || "A").trim().charAt(0).toUpperCase()),
    el("span", { class: "sin-foto__texto" }, "foto en camino"),
  );
}

// Estados de disponibilidad: los únicos tres que usa la tienda.
// Se usan en el catálogo, en la ficha y en "Elegidos por Arzú".
// ("A pedido" y "En preparación" no están activos: no hay datos en el backend.)
export const POCAS_UNIDADES = 3;

export function estadoStock(producto) {
  const stock = Number(producto?.stock) || 0;
  if (stock <= 0) return { nivel: "agotado", texto: "Sin stock" };
  if (stock <= POCAS_UNIDADES) return { nivel: "poco", texto: "¡Quedan pocas unidades!" };
  return { nivel: "ok", texto: "Disponible" };
}

// Texto + marca con forma propia (llena, media, vacía): no depende sólo del color
export function etiquetaEstado(producto, clase = "estado") {
  const { nivel, texto } = estadoStock(producto);
  return el("span", { class: clase, "data-nivel": nivel }, texto);
}

export function stickerStock(producto) {
  const { nivel, texto } = estadoStock(producto);
  if (nivel === "agotado") return el("span", { class: "sticker sticker--agotado" }, texto);
  if (nivel === "poco") return el("span", { class: "sticker sticker--poco" }, texto);
  return null;
}

// Colores de la tarjeta: con variantes, nombre propio y agotados tachados.
export function coloresPieza(producto) {
  const variantes = Array.isArray(producto.variantes) ? producto.variantes : [];
  if (variantes.length) {
    return variantes.filter((v) => colorValido(v.hex))
      .map((v) => ({ hex: v.hex, nombre: v.nombre || nombreColor(v.hex), agotado: (Number(v.stock) || 0) <= 0 }));
  }
  return (producto.colores || []).filter(colorValido).map((c) => ({ hex: c, nombre: nombreColor(c), agotado: false }));
}

export function crearPieza(producto, { destacada = false } = {}) {
  const foto = fotoProducto(producto);
  const colores = coloresPieza(producto);
  const categoria = nombreCategoria(producto.categoria);

  return el("article", { class: `pieza${destacada ? " pieza--destacada" : ""}`, "data-id": producto._id },
    el("a", {
      class: "pieza__enlace",
      href: `/productos-tienda?producto=${encodeURIComponent(producto._id)}`,
      "data-abrir-producto": producto._id,
    },
      el("div", { class: "pieza__foto" },
        foto ? el("img", { src: foto, alt: producto.nombre || "Producto de Arzú", loading: "lazy", decoding: "async" }) : sinFoto(producto),
        el("span", { class: "pieza__ver", "aria-hidden": "true" }, "Ver pieza"),
      ),
      stickerStock(producto),
      el("div", { class: "pieza__info" },
        el("h3", { class: "pieza__nombre" }, producto.nombre || "Sin nombre"),
        el("p", { class: "pieza__precio precio" }, formatearPrecio(producto.precio)),
        el("p", { class: "pieza__cat" }, producto.tipo ? `${categoria}, ${producto.tipo}` : categoria),
      ),
    ),
    colores.length
      ? el("ul", { class: "pieza__colores", "aria-label": "Colores disponibles" },
        colores.map((c) => el("li", { style: `--c:${c.hex}`, class: c.agotado ? "es-agotado" : null, title: c.agotado ? `${c.nombre}, sin stock` : c.nombre },
          el("span", { class: "solo-lectores" }, c.agotado ? `${c.nombre}, sin stock` : c.nombre))))
      : null,
  );
}
