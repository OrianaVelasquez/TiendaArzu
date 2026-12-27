// Estado del carrito en localStorage (clave "carrito", igual que la versión anterior).
// Cada ítem: { producto_id, variante_id, variante: {nombre, hex}, nombre, precio, color, cantidad, foto, stock }
// Con colores (variantes), cada color es una línea propia y `stock` es el de ese color.
// Al enviar el pedido sólo se mandan producto_id, variante_id, cantidad y color.

const CLAVE = "carrito";
const EVENTO = "carrito:cambio";

export function leerCarrito() {
  try {
    const datos = JSON.parse(localStorage.getItem(CLAVE));
    return Array.isArray(datos) ? datos.filter((i) => i && i.producto_id && i.cantidad > 0) : [];
  } catch {
    return [];
  }
}

export function guardarCarrito(carrito) {
  localStorage.setItem(CLAVE, JSON.stringify(carrito));
  window.dispatchEvent(new CustomEvent(EVENTO, { detail: carrito }));
}

export function cantidadTotal(carrito = leerCarrito()) {
  return carrito.reduce((suma, item) => suma + item.cantidad, 0);
}

export function subtotal(carrito = leerCarrito()) {
  return carrito.reduce((suma, item) => suma + item.precio * item.cantidad, 0);
}

function tope(item) {
  return Number.isFinite(item.stock) && item.stock > 0 ? item.stock : Infinity;
}

// Misma línea: mismo producto y mismo color (por id de variante, o por código en
// productos sin variantes).
export function mismaLinea(item, productoId, varianteId, color) {
  if (item.producto_id !== productoId) return false;
  if (varianteId || item.variante_id) return (item.variante_id || null) === (varianteId || null);
  return (item.color ?? null) === (color ?? null);
}

// Unidades de ese producto (o de ese color) que ya están en el carrito
export function enCarrito(productoId, varianteId = null, carrito = leerCarrito()) {
  return carrito
    .filter((i) => i.producto_id === productoId && (!varianteId || i.variante_id === varianteId))
    .reduce((s, i) => s + i.cantidad, 0);
}

// Devuelve { ok, cantidad, motivo }
export function agregarAlCarrito(producto, { variante = null, color = null, cantidad = 1 } = {}) {
  const carrito = leerCarrito();
  const stock = Number(variante ? variante.stock : producto.stock) || 0;
  if (stock <= 0) {
    return { ok: false, motivo: variante ? `El color ${variante.nombre} no tiene stock por ahora.` : "Este producto no tiene stock por ahora." };
  }
  const varianteId = variante ? variante.id : null;
  const hex = variante ? variante.hex : color;

  let item = carrito.find((i) => mismaLinea(i, producto._id, varianteId, hex));
  const disponible = stock - enCarrito(producto._id, varianteId, carrito);
  if (disponible <= 0) {
    return { ok: false, motivo: `Ya tenés en el carrito las ${stock} unidades disponibles${variante ? ` de ${variante.nombre}` : ""}.` };
  }
  const suma = Math.min(cantidad, disponible);

  if (item) {
    item.cantidad += suma;
  } else {
    item = {
      producto_id: producto._id,
      variante_id: varianteId,
      variante: variante ? { nombre: variante.nombre, hex: variante.hex } : null,
      nombre: producto.nombre,
      precio: Number(producto.precio),
      color: hex,
      cantidad: suma,
      foto: producto.fotos?.[0] || null,
      stock,
    };
    carrito.push(item);
  }
  item.stock = stock;
  guardarCarrito(carrito);
  return {
    ok: true,
    cantidad: suma,
    motivo: suma < cantidad ? `Sumamos ${suma}: es lo que queda en stock.` : "",
  };
}

export function cambiarCantidad(indice, cantidad) {
  const carrito = leerCarrito();
  const item = carrito[indice];
  if (!item) return;
  item.cantidad = Math.max(1, Math.min(cantidad, tope(item)));
  guardarCarrito(carrito);
}

export function quitarDelCarrito(indice) {
  const carrito = leerCarrito();
  carrito.splice(indice, 1);
  guardarCarrito(carrito);
}

export function vaciarCarrito() {
  localStorage.removeItem(CLAVE);
  window.dispatchEvent(new CustomEvent(EVENTO, { detail: [] }));
}

export function alCambiarCarrito(funcion) {
  window.addEventListener(EVENTO, (e) => funcion(e.detail));
  // Otra pestaña modificó el carrito
  window.addEventListener("storage", (e) => {
    if (e.key === CLAVE) funcion(leerCarrito());
  });
}
