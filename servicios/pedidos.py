"""Pedidos: reserva de stock, número legible, estados e historial.

Reglas de concurrencia (ver docs/pedidos.md):
- El stock se descuenta con una actualización condicional ("solo si alcanza")
  dentro de una transacción. Si dos compras compiten por la última unidad,
  MongoDB detecta el conflicto, reintenta la segunda y ya no encuentra stock.
- Un pedido con varios productos se reserva entero o no se reserva nada.
- Cada cambio de estado se aplica sólo si el pedido sigue en el estado
  anterior: repetir la misma operación no vuelve a mover el stock.
- La clave de idempotencia (header Idempotency-Key) hace que un reintento del
  mismo pedido devuelva el pedido ya creado en lugar de crear otro.
"""

import logging
from collections import Counter
from datetime import datetime, timedelta, timezone

from bson import ObjectId
from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, OperationFailure

import config
from database import client, db
from models.pedido import Pedido

log = logging.getLogger("arzu.pedidos")

ESTADOS = ("pendiente_pago", "pagado", "preparando", "despachado", "entregado", "cancelado", "vencido")

# Qué estado puede seguir a cuál. Los finales no tienen salida.
TRANSICIONES = {
    "pendiente_pago": {"pagado", "cancelado", "vencido"},
    "pagado": {"preparando", "cancelado"},
    "preparando": {"despachado", "entregado", "cancelado"},  # entregado: retiro en mano
    "despachado": {"entregado"},
    "entregado": set(),
    "cancelado": set(),
    "vencido": set(),
}

# stock_estado de cada pedido:
#   reservado   → el stock ya se descontó y el pedido no está pago
#   confirmado  → pagado: el stock queda descontado
#   liberado    → cancelado o vencido: el stock ya se devolvió (una sola vez)
#   sin_reserva → pedido anterior a este sistema: nunca descontó stock
LIBERAN_STOCK = {"cancelado", "vencido"}

# Estados en los que el pago ya está confirmado (cuentan como venta).
PAGADOS = ("pagado", "preparando", "despachado", "entregado")

VERSION_ESQUEMA = 2


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def _cantidades_por_producto(items) -> Counter:
    total = Counter()
    for it in items:
        pid = it["producto_id"] if isinstance(it, dict) else it.producto_id
        cant = it["cantidad"] if isinstance(it, dict) else it.cantidad
        total[pid] += int(cant)
    return total


async def siguiente_numero(session=None) -> str:
    contador = await db.contadores.find_one_and_update(
        {"_id": "pedidos"},
        {"$inc": {"valor": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
        session=session,
    )
    return f"{config.PREFIJO_PEDIDO}-{contador['valor']:06d}"


# ---------------------------------------------------------------------------
# Crear pedido (reserva de stock)
# ---------------------------------------------------------------------------
def _total_distinto(detalle: str, total: float) -> HTTPException:
    return HTTPException(status_code=409, detail={
        "codigo": "total_cambio", "mensaje": detalle, "total": total})


async def crear_pedido(datos: Pedido, clave: str | None = None, *, entrega: dict | None = None,
                       origen: str = "carrito", total_esperado: float | None = None,
                       validar_colores: bool = False) -> dict:
    """Crea el pedido y reserva su stock en una sola transacción.

    Sin los argumentos opcionales se comporta como siempre (POST /pedidos/).
    El checkout pasa además:
      entrega          subdocumento armado por servicios.envios (incluye el costo)
      total_esperado   total que vio la persona; si no coincide → 409, sin reservar
      validar_colores  el color elegido tiene que ser uno de los del producto
    """
    if clave:
        existente = await db.pedidos.find_one({"clave_idempotencia": clave})
        if existente:
            return existente

    for it in datos.items:
        if not ObjectId.is_valid(it.producto_id):
            raise HTTPException(status_code=422, detail="Id inválido")
    cantidades = _cantidades_por_producto(datos.items)

    async def operacion(session):
        if clave:
            existente = await db.pedidos.find_one({"clave_idempotencia": clave}, session=session)
            if existente:
                return existente

        # 1. Reservar: descuenta sólo si alcanza (atómico por producto)
        productos = {}
        for pid, cantidad in cantidades.items():
            producto = await db.productos.find_one_and_update(
                {"_id": ObjectId(pid), "stock": {"$gte": cantidad}},
                {"$inc": {"stock": -cantidad}},
                session=session,
            )
            if producto is None:
                actual = await db.productos.find_one({"_id": ObjectId(pid)}, session=session)
                if actual is None:
                    raise HTTPException(status_code=404, detail="Producto no encontrado")
                quedan = max(0, int(actual.get("stock") or 0))
                nombre = actual.get("nombre") or "Un producto"
                detalle = (f"{nombre} se quedó sin stock." if quedan == 0
                           else f"No hay stock suficiente de {nombre}: quedan {quedan}.")
                raise HTTPException(status_code=409, detail=detalle)   # aborta: nada queda descontado
            productos[pid] = producto

        if validar_colores:
            for it in datos.items:
                colores = [str(c).strip().lower() for c in productos[it.producto_id].get("colores") or []]
                if it.color and colores and it.color.strip().lower() not in colores:
                    nombre = productos[it.producto_id].get("nombre") or "un producto"
                    raise HTTPException(status_code=422, detail=f"El color elegido para {nombre} no está disponible.")

        # 2. Foto del momento de la compra: nombre y precio de la base
        items, total = [], 0
        for it in datos.items:
            p = productos[it.producto_id]
            precio = p["precio"]
            items.append({
                "producto_id": it.producto_id,
                "cantidad": it.cantidad,
                "color": it.color,
                "nombre": p.get("nombre"),
                "precio_unitario": precio,
                "subtotal": precio * it.cantidad,
            })
            total += precio * it.cantidad

        subtotal = total
        costo_envio = entrega.get("costo") if entrega else None
        total = subtotal + (costo_envio or 0)
        if total_esperado is not None and abs(total - total_esperado) > 0.5:
            # Cambió un precio desde que se armó el resumen: se aborta todo
            raise _total_distinto("Cambió el precio de algún producto. Revisá el resumen actualizado.", total)

        momento = ahora()
        comprador = {"nombre": datos.nombre, "telefono": datos.telefono,
                     "email": datos.email, "dni": datos.dni}
        documento = {
            "numero": await siguiente_numero(session),
            "version_esquema": VERSION_ESQUEMA,
            "tienda_id": config.TIENDA_ID,
            "creado": momento,
            "actualizado": momento,
            "comprador": comprador,
            # Copia en el nivel superior, como en el formato anterior
            "nombre": datos.nombre,
            "telefono": datos.telefono,
            "items": items,
            "total": total,
            "estado": "pendiente_pago",
            "stock_estado": "reservado",
            "reserva_vence": momento + timedelta(minutes=config.RESERVA_MINUTOS),
            "historial": [{"estado": "pendiente_pago", "fecha": momento,
                           "motivo": "Pedido recibido. Stock reservado.", "origen": "tienda"}],
            "notas": datos.notas,
            "origen": origen,
        }
        if entrega is not None:
            documento["subtotal"] = subtotal
            documento["costo_envio"] = costo_envio
            documento["entrega"] = entrega
        if clave:
            documento["clave_idempotencia"] = clave
        resultado = await db.pedidos.insert_one(documento, session=session)
        documento["_id"] = resultado.inserted_id
        return documento

    try:
        async with client.start_session() as session:
            return await session.with_transaction(operacion)
    except DuplicateKeyError:
        # Dos reintentos simultáneos con la misma clave: gana uno, el otro
        # devuelve ese mismo pedido (su reserva se deshizo con la transacción).
        if clave:
            existente = await db.pedidos.find_one({"clave_idempotencia": clave})
            if existente:
                return existente
        raise


# ---------------------------------------------------------------------------
# Cambiar estado (con historial y devolución de stock una sola vez)
# ---------------------------------------------------------------------------
async def cambiar_estado(pedido_id: ObjectId, nuevo: str, *, motivo: str | None = None,
                         origen: str = "panel", usuario: str | None = None,
                         esperado: str | None = None) -> tuple[dict, bool]:
    """Devuelve (pedido, hubo_cambio). Repetir el mismo cambio no hace nada.

    usuario   quién hizo el cambio desde el panel (queda en el historial)
    esperado  estado que veía quien hizo el cambio: si el pedido ya está en
              otro, no se toca (409). Evita actuar sobre una pantalla vieja.
    """
    if nuevo not in ESTADOS:
        raise HTTPException(status_code=422, detail="Estado inválido")

    async def operacion(session):
        pedido = await db.pedidos.find_one({"_id": pedido_id}, session=session)
        if pedido is None:
            raise HTTPException(status_code=404, detail="Pedido no encontrado")
        actual = pedido.get("estado")
        if esperado is not None and actual != esperado:
            raise HTTPException(status_code=409, detail={
                "codigo": "estado_cambio", "estado": actual,
                "mensaje": "Este pedido cambió mientras lo mirabas. Recargá la página para ver cómo está ahora."})
        if actual == nuevo:
            return pedido, False
        if nuevo not in TRANSICIONES.get(actual, set()):
            raise HTTPException(status_code=409, detail=f"Un pedido {actual} no puede pasar a {nuevo}.")

        stock_estado = pedido.get("stock_estado")
        momento = ahora()
        cambios = {"estado": nuevo, "actualizado": momento}
        devolver = nuevo in LIBERAN_STOCK and stock_estado in ("reservado", "confirmado")
        if devolver:
            cambios["stock_estado"] = "liberado"
        elif nuevo == "pagado" and stock_estado == "reservado":
            cambios["stock_estado"] = "confirmado"
        if nuevo != "pendiente_pago":
            cambios["reserva_vence"] = None

        texto = motivo or {
            "vencido": "La reserva de stock venció sin pago.",
            "cancelado": "Pedido cancelado.",
        }.get(nuevo)
        if devolver:
            texto = f"{texto or 'Cambio de estado.'} Stock devuelto."
        entrada = {"estado": nuevo, "fecha": momento, "motivo": texto, "origen": origen}
        if usuario:
            entrada["usuario"] = usuario
        actualizado = await db.pedidos.find_one_and_update(
            {"_id": pedido_id, "estado": actual, "stock_estado": stock_estado},
            {"$set": cambios, "$push": {"historial": entrada}},
            return_document=ReturnDocument.AFTER,
            session=session,
        )
        if actualizado is None:   # no debería pasar dentro de la transacción
            raise HTTPException(status_code=409, detail="El pedido cambió mientras se actualizaba. Probá de nuevo.")

        if devolver:
            for pid, cantidad in _cantidades_por_producto(pedido.get("items", [])).items():
                if ObjectId.is_valid(pid):
                    await db.productos.update_one({"_id": ObjectId(pid)}, {"$inc": {"stock": cantidad}},
                                                  session=session)
        return actualizado, True

    async with client.start_session() as session:
        return await session.with_transaction(operacion)


# ---------------------------------------------------------------------------
# Reservas vencidas
# ---------------------------------------------------------------------------
async def vencer_reservas() -> int:
    """Pasa a 'vencido' los pedidos sin pagar cuya reserva venció y devuelve su stock."""
    candidatos = await db.pedidos.find(
        {"estado": "pendiente_pago", "stock_estado": "reservado", "reserva_vence": {"$lte": ahora()}},
        {"_id": 1},
    ).to_list()
    vencidos = 0
    for p in candidatos:
        try:
            _, hubo = await cambiar_estado(p["_id"], "vencido", origen="sistema")
            vencidos += hubo
        except HTTPException:
            pass   # otro proceso lo cambió antes (por ejemplo, se pagó): no se toca
    return vencidos


# ---------------------------------------------------------------------------
# Índices (se crean al arrancar; crearlos de nuevo no hace nada)
# ---------------------------------------------------------------------------
INDICES = [
    # numero y clave sólo existen en pedidos nuevos o migrados: el filtro
    # parcial evita que los documentos sin ese campo choquen entre sí.
    ("pedidos", [("numero", 1)], {"name": "numero_unico", "unique": True,
                                  "partialFilterExpression": {"numero": {"$type": "string"}}}),
    ("pedidos", [("clave_idempotencia", 1)], {"name": "clave_idempotencia_unica", "unique": True,
                                              "partialFilterExpression": {"clave_idempotencia": {"$type": "string"}}}),
    ("pedidos", [("estado", 1), ("reserva_vence", 1)], {"name": "reservas_por_vencer"}),
    ("pedidos", [("creado", -1)], {"name": "por_fecha"}),
    # Listado del panel: filtrar por estado y ordenar por fecha
    ("pedidos", [("estado", 1), ("creado", -1)], {"name": "por_estado_fecha"}),
]


async def asegurar_indices() -> None:
    for coleccion, claves, opciones in INDICES:
        try:
            await db[coleccion].create_index(claves, **opciones)
        except OperationFailure as error:
            log.warning("No se pudo crear el índice %s: %s", opciones["name"], error)
    # El contador tiene que existir antes de usarlo dentro de una transacción
    await db.contadores.update_one({"_id": "pedidos"}, {"$setOnInsert": {"valor": 0}}, upsert=True)


def publico(pedido: dict) -> dict:
    """Pedido listo para JSON (sin la clave de idempotencia)."""
    salida = {k: v for k, v in pedido.items() if k != "clave_idempotencia"}
    salida["_id"] = str(pedido["_id"])
    return salida
