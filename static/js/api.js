// Comunicación con el backend FastAPI. Usa los endpoints existentes sin cambiarlos:
//   GET  /productos/          lista (acepta ?categoria=)
//   GET  /productos/{id}      un producto
//   POST /pedidos/            crea un pedido {nombre, telefono, items[]} (contrato anterior)
//   POST /checkout/resumen    resumen con precios reales, sin reservar
//   POST /checkout/pedidos    confirma la compra (datos + entrega)
//   GET  /checkout/sucursales sucursales de Andreani (etapa 3)

export class ErrorApi extends Error {
  // `detalle`: lo que respondió el servidor en "detail" (texto, lista de
  // errores de validación por campo, u objeto {codigo, mensaje}).
  constructor(mensaje, estado, detalle = null) {
    super(mensaje);
    this.estado = estado;
    this.detalle = detalle;
  }
}

async function pedir(ruta, opciones = {}) {
  let respuesta;
  try {
    const { headers = {}, ...resto } = opciones;
    respuesta = await fetch(ruta, {
      ...resto,
      headers: { Accept: "application/json", ...(opciones.body ? { "Content-Type": "application/json" } : {}), ...headers },
    });
  } catch {
    throw new ErrorApi("No hay conexión con la tienda. Revisá tu internet y probá de nuevo.", 0);
  }
  if (!respuesta.ok) {
    let detalle = "";
    let crudo = null;
    try {
      const datos = await respuesta.json();
      crudo = datos.detail ?? null;
      detalle = typeof crudo === "string" ? crudo : (typeof crudo?.mensaje === "string" ? crudo.mensaje : "");
    } catch { /* respuesta sin JSON */ }
    throw new ErrorApi(detalle || `La tienda respondió con un error (${respuesta.status}).`, respuesta.status, crudo);
  }
  return respuesta.status === 204 ? null : respuesta.json();
}

let cacheProductos = null;

export function listarProductos({ refrescar = false } = {}) {
  if (!cacheProductos || refrescar) {
    cacheProductos = pedir("/productos/").catch((error) => {
      cacheProductos = null;
      throw error;
    });
  }
  return cacheProductos;
}

export function verProducto(id) {
  return pedir(`/productos/${encodeURIComponent(id)}`);
}

// `clave`: identificador único del intento de compra. Si el pedido se reenvía
// (doble clic, conexión que se corta), el servidor devuelve el mismo pedido
// en lugar de crear otro y descontar el stock dos veces.
export function crearPedido(pedido, { clave } = {}) {
  return pedir("/pedidos/", {
    method: "POST",
    body: JSON.stringify(pedido),
    headers: clave ? { "Idempotency-Key": clave } : {},
  });
}

// --- Checkout ----------------------------------------------------------------
// El navegador sólo manda productos, cantidades y colores: precios, subtotales
// y total los calcula el servidor con los datos de la base.
export function resumenCheckout(items, metodo = null) {
  return pedir("/checkout/resumen", { method: "POST", body: JSON.stringify({ items, metodo }) });
}

export function confirmarCheckout(pedido, { clave } = {}) {
  return pedir("/checkout/pedidos", {
    method: "POST",
    body: JSON.stringify(pedido),
    headers: clave ? { "Idempotency-Key": clave } : {},
  });
}

export function sucursalesAndreani(codigoPostal) {
  return pedir(`/checkout/sucursales?codigo_postal=${encodeURIComponent(codigoPostal)}`);
}
