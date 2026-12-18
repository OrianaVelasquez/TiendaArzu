// Estado del carrito en localStorage (clave "carrito", igual que la versión anterior).
// Cada ítem: { producto_id, nombre, precio, color, cantidad, foto, stock }
// Al enviar el pedido sólo se mandan producto_id, cantidad y color (contrato de la API).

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

// Devuelve { ok, cantidad, motivo }
export function agregarAlCarrito(producto, { color = null, cantidad = 1 } = {}) {
  const carrito = leerCarrito();
  const stock = Number(producto.stock) || 0;
  if (stock <= 0) return { ok: false, motivo: "Este producto no tiene stock por ahora." };

  let item = carrito.find((i) => i.producto_id === producto._id && i.color === color);
  const yaEnCarrito = carrito
    .filter((i) => i.producto_id === producto._id)
    .reduce((s, i) => s + i.cantidad, 0);
  const disponible = stock - yaEnCarrito;
  if (disponible <= 0) {
    return { ok: false, motivo: `Ya tenés en el carrito las ${stock} unidades disponibles.` };
  }
  const suma = Math.min(cantidad, disponible);

  if (item) {
    item.cantidad += suma;
  } else {
    item = {
      producto_id: producto._id,
      nombre: producto.nombre,
      precio: Number(producto.precio),
      color,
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
