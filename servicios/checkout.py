"""Resumen del checkout: precios, fotos y stock reales, sin reservar nada.

El navegador sólo manda qué productos, cuántos y de qué color. Nombre, foto,
precio, subtotal y total salen siempre de la base. La reserva de stock ocurre
recién al confirmar (servicios.pedidos.crear_pedido).
"""

from collections import Counter

from models.pedido import ItemPedido
from servicios import envios, productos as catalogo


async def resumir(items: list[ItemPedido], metodo: str | None = None) -> dict:
    # Solo productos publicados: uno en borrador o archivado figura como "ya no está"
    productos = await catalogo.visibles_por_id(list({it.producto_id for it in items}))

    pedidas = Counter()
    for it in items:
        pedidas[it.producto_id] += it.cantidad

    lineas, problemas, subtotal = [], [], 0
    for it in items:
        p = productos.get(it.producto_id)
        if p is None:
            lineas.append({"producto_id": it.producto_id, "cantidad": it.cantidad, "color": it.color,
                           "disponible": False, "motivo": "no_existe"})
            problemas.append("Un producto de tu carrito ya no está en la tienda.")
            continue
        stock = max(0, int(p.get("stock") or 0))
        precio = p["precio"]
        colores = [str(c).strip().lower() for c in p.get("colores") or []]
        linea = {
            "producto_id": it.producto_id,
            "nombre": p.get("nombre"),
            "foto": (p.get("fotos") or [None])[0],
            "color": it.color,
            "cantidad": it.cantidad,
            "precio_unitario": precio,
            "subtotal": precio * it.cantidad,
            "stock": stock,
            "disponible": True,
        }
        if stock == 0:
            linea.update(disponible=False, motivo="sin_stock")
            problemas.append(f"{p.get('nombre')} se quedó sin stock.")
        elif pedidas[it.producto_id] > stock:
            linea.update(disponible=False, motivo="stock_insuficiente")
            problemas.append(f"No hay stock suficiente de {p.get('nombre')}: quedan {stock}.")
        elif it.color and colores and it.color.strip().lower() not in colores:
            linea.update(disponible=False, motivo="color")
            problemas.append(f"El color elegido para {p.get('nombre')} no está disponible.")
        else:
            subtotal += linea["subtotal"]
        lineas.append(linea)

    envio = await envios.cotizar(metodo)
    return {
        "items": lineas,
        "subtotal": subtotal,
        "envio": {"metodo": metodo, "nombre": envios.METODOS.get(metodo, {}).get("nombre"), **envio},
        "total": subtotal + (envio["costo"] or 0),
        "problemas": list(dict.fromkeys(problemas)),   # sin repetidos, en orden
        "listo": not problemas,
    }
