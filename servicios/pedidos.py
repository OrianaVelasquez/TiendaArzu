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
            # Solo productos publicados (los viejos no tienen estado: cuentan como publicados)
            producto = await db.productos.find_one_and_update(
                {"_id": ObjectId(pid), "stock": {"$gte": cantidad}, "estado": {"$nin": ["borrador", "archivado"]}},
                {"$inc": {"stock": -cantidad}},
                session=session,
            )
            if producto is None:
                actual = await db.productos.find_one({"_id": ObjectId(pid)}, session=session)
                if actual is None:
                    raise HTTPException(status_code=404, detail="Producto no encontrado")
                if actual.get("estado") in ("borrador", "archivado"):
                    raise HTTPException(status_code=409, detail=(
                        f"{actual.get('nombre') or 'Un producto'} ya no está disponible en la tienda."))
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
# Orígenes administrativos: todo cambio hecho por una persona de la tienda
# lleva usuario y queda en la auditoría, sea cual sea la ruta que lo hizo.
ORIGENES_ADMIN = {"panel", "api"}


def _con_punto(texto: str) -> str:
    """'el cliente' → 'el cliente.' (no toca lo que ya termina en . ! ? …)."""
    texto = texto.rstrip()
    return texto if texto.endswith((".", "!", "?", "…")) else f"{texto}."


def envio_pendiente(pedido: dict) -> str | None:
    """Por qué todavía no se puede cobrar este pedido, o None si se puede.

    Mientras el envío no tenga costo, o quien compra no haya aceptado el costo
    cotizado, el total a cobrar no está definido.
    """
    entrega = pedido.get("entrega") or {}
    if entrega.get("costo_estado") == "a_cotizar":
        return "El envío todavía no tiene costo: cargalo y avisalo antes de confirmar el pago."
    # Solo los costos cargados a mano desde el panel esperan la aceptación
    # (costo_aceptado: False). Una cotización automática futura, mostrada en
    # el checkout antes de comprar, no lleva ese campo.
    if entrega.get("costo_estado") == "cotizado" and entrega.get("costo_aceptado") is False:
        return "Quien compra todavía no aceptó el costo de envío: confirmá que lo aceptó antes de confirmar el pago."
    return None


async def _auditar(accion: str, pedido: dict, *, usuario: str | None, origen: str,
                   ip: str | None, agente: str | None, usuario_id: ObjectId | None = None, **detalle) -> None:
    from servicios import auditoria   # import tardío: auditoría no depende de pedidos
    # Con el id interno, el registro sigue apuntando a la cuenta aunque cambie el nombre de usuario
    quien = {"username": usuario, "_id": usuario_id} if usuario_id is not None else usuario
    await auditoria.registrar(accion, usuario=quien, ip=ip, agente=agente, origen=origen,
                              detalle={"numero": pedido.get("numero") or str(pedido["_id"]), **detalle})


async def cambiar_estado(pedido_id: ObjectId, nuevo: str, *, motivo: str | None = None,
                         origen: str = "panel", usuario: str | None = None,
                         esperado: str | None = None, ip: str | None = None,
                         agente: str | None = None, usuario_id: ObjectId | None = None) -> tuple[dict, bool]:
    """Devuelve (pedido, hubo_cambio). Repetir el mismo cambio no hace nada.

    origen    "panel" o "api" (cambios de una persona: exigen usuario y se
              auditan), "sistema" (vencimiento automático)
    usuario   quién hizo el cambio (queda en el historial y en la auditoría)
    esperado  estado que veía quien hizo el cambio: si el pedido ya está en
              otro, no se toca (409). Evita actuar sobre una pantalla vieja.
    """
    if nuevo not in ESTADOS:
        raise HTTPException(status_code=422, detail="Estado inválido")
    if origen in ORIGENES_ADMIN and not usuario:
        # Ningún cambio administrativo sin saber quién lo hizo
        raise ValueError("Un cambio de estado administrativo necesita el usuario que lo hace.")
    anterior = {}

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
        if nuevo == "pagado" and (falta := envio_pendiente(pedido)):
            raise HTTPException(status_code=409, detail={"codigo": "envio_pendiente", "mensaje": falta})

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
            texto = f"{_con_punto(texto or 'Cambio de estado.')} Stock devuelto."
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
        anterior["estado"] = actual
        return actualizado, True

    async with client.start_session() as session:
        actualizado, hubo_cambio = await session.with_transaction(operacion)
    if hubo_cambio and origen in ORIGENES_ADMIN:
        await _auditar("pedido_estado", actualizado, usuario=usuario, usuario_id=usuario_id, origen=origen, ip=ip, agente=agente,
                       desde=anterior["estado"], hasta=nuevo)
    return actualizado, hubo_cambio


# ---------------------------------------------------------------------------
# Envío a cotizar (Andreani todavía no da precios: se cotiza a mano)
# ---------------------------------------------------------------------------
# Solo mientras el pedido espera el pago. Nunca cambia items ni precios: el
# total pasa a ser productos + envío, el total original queda en
# `total_original` y cada cambio queda en `envio_historial` y en la auditoría.
# Después de cargar el costo hay que marcar que quien compra lo aceptó; hasta
# entonces el pedido no se puede pasar a pagado (ver envio_pendiente).
COSTO_ENVIO_MAXIMO = 10_000_000


def _error_envio(mensaje: str, codigo: str = "envio") -> HTTPException:
    return HTTPException(status_code=409, detail={"codigo": codigo, "mensaje": mensaje})


async def cotizar_envio(pedido_id: ObjectId, costo: int, *, costo_visto: int | None, usuario: str,
                        origen: str = "panel", ip: str | None = None,
                        agente: str | None = None, usuario_id: ObjectId | None = None) -> tuple[dict, bool]:
    """Carga (o corrige) el costo de envío cotizado. Devuelve (pedido, hubo_cambio)."""
    if not usuario:
        raise ValueError("Cotizar el envío necesita el usuario que lo hace.")
    if not 0 <= costo <= COSTO_ENVIO_MAXIMO:
        raise HTTPException(status_code=422, detail="El costo de envío no es válido.")
    pedido = await db.pedidos.find_one({"_id": pedido_id})
    if pedido is None:
        raise HTTPException(status_code=404, detail="Pedido no encontrado")
    entrega = pedido.get("entrega") or {}
    if entrega.get("costo_estado") not in ("a_cotizar", "cotizado"):
        raise _error_envio("Este pedido no tiene un envío para cotizar.")
    if pedido.get("estado") != "pendiente_pago":
        raise _error_envio("El costo de envío solo se carga antes de confirmar el pago.")
    actual = pedido.get("costo_envio")
    if costo_visto != actual:
        raise _error_envio("El costo de envío cambió mientras lo mirabas. Recargá la página.", "envio_cambio")
    if entrega.get("costo_estado") == "cotizado" and actual == costo:
        return pedido, False
    subtotal = pedido.get("subtotal")
    if subtotal is None:
        raise _error_envio("Este pedido no tiene guardado el subtotal de productos: no se puede sumar el envío.")

    momento = ahora()
    total = subtotal + costo
    registro = {"fecha": momento, "usuario": usuario, "origen": origen, "accion": "cotizado",
                "costo_anterior": actual, "costo": costo, "total_anterior": pedido.get("total"), "total": total}
    cambios = {"costo_envio": costo, "total": total, "actualizado": momento,
               "entrega.costo": costo, "entrega.costo_estado": "cotizado", "entrega.costo_aceptado": False,
               "entrega.cotizacion": "manual"}
    if "total_original" not in pedido:
        cambios["total_original"] = pedido.get("total")   # el total del momento de la compra
    resultado = await db.pedidos.update_one(
        {"_id": pedido_id, "estado": "pendiente_pago", "costo_envio": actual,
         "entrega.costo_estado": entrega.get("costo_estado")},
        {"$set": cambios, "$push": {"envio_historial": registro}})
    if resultado.modified_count != 1:
        raise _error_envio("El pedido cambió mientras lo mirabas. Recargá la página.", "envio_cambio")
    actualizado = await db.pedidos.find_one({"_id": pedido_id})
    await _auditar("pedido_envio", actualizado, usuario=usuario, usuario_id=usuario_id, origen=origen, ip=ip, agente=agente,
                   costo=costo, costo_anterior=actual, total=total)
    return actualizado, True


async def aceptar_envio(pedido_id: ObjectId, *, costo_visto: int, usuario: str, origen: str = "panel",
                        ip: str | None = None, agente: str | None = None,
                        usuario_id: ObjectId | None = None) -> dict:
    """Registra que quien compra aceptó el costo cotizado (el que se ve en pantalla)."""
    if not usuario:
        raise ValueError("Registrar la aceptación necesita el usuario que lo hace.")
    pedido = await db.pedidos.find_one({"_id": pedido_id})
    if pedido is None:
        raise HTTPException(status_code=404, detail="Pedido no encontrado")
    entrega = pedido.get("entrega") or {}
    if pedido.get("estado") != "pendiente_pago" or entrega.get("costo_estado") != "cotizado":
        raise _error_envio("No hay un costo de envío cotizado para aceptar en este pedido.")
    if entrega.get("costo_aceptado") is not False:   # ya aceptado, o no hacía falta
        return pedido
    if pedido.get("costo_envio") != costo_visto:
        raise _error_envio("El costo de envío cambió mientras lo mirabas. Recargá la página.", "envio_cambio")
    momento = ahora()
    resultado = await db.pedidos.update_one(
        {"_id": pedido_id, "estado": "pendiente_pago", "costo_envio": costo_visto,
         "entrega.costo_estado": "cotizado", "entrega.costo_aceptado": {"$ne": True}},
        {"$set": {"entrega.costo_aceptado": True, "actualizado": momento},
         "$push": {"envio_historial": {"fecha": momento, "usuario": usuario, "origen": origen,
                                       "accion": "aceptado", "costo": costo_visto, "total": pedido.get("total")}}})
    if resultado.modified_count != 1:
        raise _error_envio("El pedido cambió mientras lo mirabas. Recargá la página.", "envio_cambio")
    actualizado = await db.pedidos.find_one({"_id": pedido_id})
    await _auditar("pedido_envio_aceptado", actualizado, usuario=usuario, usuario_id=usuario_id, origen=origen, ip=ip, agente=agente,
                   costo=costo_visto)
    return actualizado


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
    # Las notas internas del panel tienen un id ObjectId: JSON no lo entiende
    if pedido.get("notas_internas"):
        salida["notas_internas"] = [{**n, "id": str(n["id"])} if isinstance(n.get("id"), ObjectId) else n
                                    for n in pedido["notas_internas"]]
    return salida
