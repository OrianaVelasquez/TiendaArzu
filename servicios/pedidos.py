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
from servicios import productos as catalogo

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


def _cantidades_por_linea(items) -> Counter:
    """Unidades por (producto, color). Color None: producto sin stock por color."""
    total = Counter()
    for it in items:
        variante = it.get("variante") if isinstance(it.get("variante"), dict) else {}
        total[(it["producto_id"], variante.get("id"))] += int(it["cantidad"])
    return total


async def _devolver(pid: str, variante_id: str | None, cantidad: int, session) -> None:
    """Devuelve stock de un pedido que se cancela o vence.

    Con color: vuelve a ese color (y al total, en la misma operación), aunque el
    color esté deshabilitado. No lo vuelve a habilitar: esas unidades no se venden
    hasta que alguien lo habilite a mano desde el panel.
    """
    oid = ObjectId(pid)
    if variante_id:
        resultado = await db.productos.update_one(
            {"_id": oid, "variantes.id": variante_id},
            {"$inc": {"variantes.$[v].stock": cantidad, "stock": cantidad}},
            array_filters=[{"v.id": variante_id}], session=session)
    else:
        resultado = await db.productos.update_one(
            {"_id": oid, "variantes.0": {"$exists": False}}, {"$inc": {"stock": cantidad}}, session=session)
    if resultado.matched_count == 0 and await db.productos.count_documents({"_id": oid}, session=session):
        # No debería pasar: quitar un color o separar el stock se bloquean con pedidos abiertos.
        # Antes que desincronizar el total, no se devuelve y queda registrado.
        log.error("No se pudo devolver %s unidades del producto %s (color %s)", cantidad, pid, variante_id)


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
def _sin_reserva(actual: dict | None, variante_id: str | None) -> HTTPException:
    """Por qué no se pudo reservar (la transacción se aborta: nada queda descontado)."""
    if actual is None:
        return HTTPException(status_code=404, detail="Producto no encontrado")
    nombre = actual.get("nombre") or "Un producto"
    if actual.get("estado") in ("borrador", "archivado"):
        return HTTPException(status_code=409, detail=f"{nombre} ya no está disponible en la tienda.")
    if variante_id:
        variante = catalogo.buscar_variante(actual, variante_id)
        if variante is None or not catalogo.activa(variante):
            return HTTPException(status_code=409, detail=(
                f"El color elegido de {nombre} ya no está disponible. Elegí otro color o quitalo del carrito."))
        nombre = f"{nombre} ({variante.get('nombre')})"
        quedan = max(0, int(variante.get("stock") or 0))
    else:
        if catalogo.tiene_variantes(actual):
            return HTTPException(status_code=422, detail=f"Elegí un color para {nombre}.")
        quedan = max(0, int(actual.get("stock") or 0))
    return HTTPException(status_code=409, detail=(f"{nombre} se quedó sin stock." if quedan == 0
                                                  else f"No hay stock suficiente de {nombre}: quedan {quedan}."))


def _total_distinto(detalle: str, total: float) -> HTTPException:
    return HTTPException(status_code=409, detail={
        "codigo": "total_cambio", "mensaje": detalle, "total": total})


async def existe_clave(clave: str) -> bool:
    """True si ya hay un pedido creado con esa Idempotency-Key (un reintento de la misma compra)."""
    return await db.pedidos.find_one({"clave_idempotencia": clave}, {"_id": 1}) is not None


async def crear_pedido(datos: Pedido, clave: str | None = None, *, entrega: dict | None = None,
                       origen: str = "carrito", total_esperado: float | None = None,
                       subtotal_esperado: float | None = None, validar_colores: bool = False,
                       extra: dict | None = None) -> dict:
    """Crea el pedido y reserva su stock en una sola transacción.

    Sin los argumentos opcionales crea un pedido con el formato del carrito
    anterior (sin entrega): así eran los pedidos de la antigua POST /pedidos/,
    retirada en la etapa F, y así los siguen creando las pruebas para revisar
    cómo se muestran los pedidos viejos. El checkout pasa además:
      entrega          subdocumento armado por servicios.envios (incluye el costo)
      total_esperado   total que vio la persona; si no coincide → 409, sin reservar
      subtotal_esperado  ídem con el subtotal de productos (sirve también cuando
                       el envío está a cotizar y todavía no hay total)
      validar_colores  el color elegido tiene que ser uno de los del producto
      extra            campos propios del pedido nuevo (por ejemplo, el estado
                       inicial de los correos automáticos)
    """
    if clave:
        existente = await db.pedidos.find_one({"clave_idempotencia": clave})
        if existente:
            return existente

    for it in datos.items:
        if not ObjectId.is_valid(it.producto_id):
            raise HTTPException(status_code=422, detail="Id inválido")
    ids = list(dict.fromkeys(ObjectId(it.producto_id) for it in datos.items))

    async def operacion(session):
        if clave:
            existente = await db.pedidos.find_one({"clave_idempotencia": clave}, session=session)
            if existente:
                return existente

        # 1. Qué color se compra en cada línea. Nunca se elige otro por su cuenta:
        #    si el color ya no está, se avisa y la persona actualiza su carrito.
        documentos = {str(p["_id"]): p for p in await db.productos.find({"_id": {"$in": ids}}, session=session).to_list()}
        elegidas = []
        for it in datos.items:
            p = documentos.get(it.producto_id)
            if p is None:
                raise HTTPException(status_code=404, detail="Producto no encontrado")
            variante, codigo, mensaje = catalogo.resolver_variante(p, it.variante_id, it.color)
            if codigo:
                raise HTTPException(status_code=409 if codigo == "color" else 422, detail=mensaje)
            elegidas.append(variante)
        cantidades = Counter()
        for it, variante in zip(datos.items, elegidas):
            cantidades[(it.producto_id, variante["id"] if variante else None)] += it.cantidad

        # 2. Reservar: descuenta sólo si alcanza, atómico por producto o por color.
        #    Con color: ese color (habilitado) y el total, en la misma operación.
        productos = {}
        for (pid, vid), cantidad in cantidades.items():
            # Solo productos publicados (los viejos no tienen estado: cuentan como publicados)
            filtro = {"_id": ObjectId(pid), "estado": {"$nin": ["borrador", "archivado"]}}
            opciones = {}
            if vid:
                filtro["variantes"] = {"$elemMatch": {"id": vid, "activa": {"$ne": False}, "stock": {"$gte": cantidad}}}
                cambio = {"$inc": {"variantes.$[v].stock": -cantidad, "stock": -cantidad}}
                opciones["array_filters"] = [{"v.id": vid}]
            else:
                filtro.update({"stock": {"$gte": cantidad}, "variantes.0": {"$exists": False}})
                cambio = {"$inc": {"stock": -cantidad}}
            producto = await db.productos.find_one_and_update(filtro, cambio, session=session, **opciones)
            if producto is None:
                raise _sin_reserva(await db.productos.find_one({"_id": ObjectId(pid)}, session=session), vid)
            productos[pid] = producto

        if validar_colores:
            # Productos anteriores con colores compartidos: el color tiene que ser uno de los suyos
            for it, variante in zip(datos.items, elegidas):
                if variante is not None:
                    continue
                colores = [str(c).strip().lower() for c in productos[it.producto_id].get("colores") or []]
                if it.color and colores and it.color.strip().lower() not in colores:
                    nombre = productos[it.producto_id].get("nombre") or "un producto"
                    raise HTTPException(status_code=422, detail=f"El color elegido para {nombre} no está disponible.")

        # 3. Foto del momento de la compra: nombre, precio y color de la base
        items, total = [], 0
        for it, variante in zip(datos.items, elegidas):
            p = productos[it.producto_id]
            precio = p["precio"]
            item = {
                "producto_id": it.producto_id,
                "cantidad": it.cantidad,
                "color": variante["hex"] if variante else it.color,
                "nombre": p.get("nombre"),
                "precio_unitario": precio,
                "subtotal": precio * it.cantidad,
            }
            if variante:
                # Copia: queda igual aunque después se renombre, se cambie o se quite el color
                item["variante"] = catalogo.copia_variante(variante)
            items.append(item)
            total += precio * it.cantidad

        subtotal = total
        costo_envio = entrega.get("costo") if entrega else None
        # Con el envío "a cotizar", `total` guarda solo los productos (como desde
        # la etapa B) y todas las pantallas y correos lo muestran "a confirmar".
        # Al cotizar el envío, el panel lo recalcula: subtotal + envío.
        total = subtotal + (costo_envio or 0)
        if total_esperado is not None and abs(total - total_esperado) > 0.5:
            # Cambió un precio desde que se armó el resumen: se aborta todo
            raise _total_distinto("Cambió el precio de algún producto. Revisá el resumen actualizado.", total)
        if subtotal_esperado is not None and abs(subtotal - subtotal_esperado) > 0.5:
            raise _total_distinto("Cambió el precio de algún producto. Revisá el resumen actualizado.", subtotal)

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
        if extra:
            documento.update(extra)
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
            for (pid, vid), cantidad in _cantidades_por_linea(pedido.get("items", [])).items():
                if ObjectId.is_valid(pid):
                    await _devolver(pid, vid, cantidad, session)
        anterior["estado"] = actual
        return actualizado, True

    async with client.start_session() as session:
        actualizado, hubo_cambio = await session.with_transaction(operacion)
    if hubo_cambio and origen in ORIGENES_ADMIN:
        await _auditar("pedido_estado", actualizado, usuario=usuario, usuario_id=usuario_id, origen=origen, ip=ip, agente=agente,
                       desde=anterior["estado"], hasta=nuevo)
    return actualizado, hubo_cambio


# ---------------------------------------------------------------------------
# Envío a cotizar (etapa E: todos los envíos fuera de la tarifa fija se cotizan a mano)
# ---------------------------------------------------------------------------
# Solo mientras el pedido espera el pago. Nunca cambia items ni precios: el
# total pasa a ser productos + envío, el total original queda en
# `total_original` y cada cambio queda en `envio_historial` y en la auditoría.
# Después de cargar el costo hay que marcar que quien compra lo aceptó; hasta
# entonces el pedido no se puede pasar a pagado (ver envio_pendiente).
COSTO_ENVIO_MAXIMO = 10_000_000
COTIZABLES = ("a_cotizar", "cotizado", "tarifa_fija")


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
    # tarifa_fija: la moto con su costo fijo se puede corregir (por ejemplo, si
    # la dirección resulta estar fuera de Circunvalación); pasa a "cotizado" y
    # quien compra tiene que aceptar el costo nuevo.
    if entrega.get("costo_estado") not in COTIZABLES:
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
