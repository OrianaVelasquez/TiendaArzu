"""Resumen del checkout: precios, fotos y stock reales, sin reservar nada.

El navegador sólo manda qué productos, cuántos y de qué color. Nombre, foto,
precio, subtotal y total salen siempre de la base. La reserva de stock ocurre
recién al confirmar (servicios.pedidos.crear_pedido).

Colores con stock propio (etapa D2): cada línea se controla contra el stock de
su color. Si el color se deshabilitó o se quitó, la línea queda marcada para
que la persona elija otro o lo quite: nunca se cambia por otro color.
"""

from collections import Counter

from models.pedido import ItemPedido
from servicios import envios, productos as catalogo


async def resumir(items: list[ItemPedido], metodo: str | None = None) -> dict:
    # Solo productos publicados: uno en borrador o archivado figura como "ya no está"
    productos = await catalogo.visibles_por_id(list({it.producto_id for it in items}))

    # Qué color es cada línea (para sumar lo pedido de un mismo color en varias líneas)
    elegidos = []
    for it in items:
        p = productos.get(it.producto_id)
        elegidos.append(catalogo.resolver_variante(p, it.variante_id, it.color) if p else (None, None, None))
    pedidas = Counter()
    for it, (variante, _, _) in zip(items, elegidos):
        pedidas[(it.producto_id, variante["id"] if variante else None)] += it.cantidad

    lineas, problemas, subtotal = [], [], 0
    for it, (variante, codigo, mensaje) in zip(items, elegidos):
        p = productos.get(it.producto_id)
        if p is None:
            lineas.append({"producto_id": it.producto_id, "variante_id": it.variante_id, "cantidad": it.cantidad,
                           "color": it.color, "disponible": False, "motivo": "no_existe"})
            problemas.append("Un producto de tu carrito ya no está en la tienda.")
            continue
        precio = p["precio"]
        nombre = p.get("nombre")
        linea = {
            "producto_id": it.producto_id,
            "variante_id": variante["id"] if variante else it.variante_id,
            "variante": catalogo.copia_variante(variante) if variante else None,
            "nombre": nombre,
            "foto": (p.get("fotos") or [None])[0],
            "color": variante["hex"] if variante else it.color,
            "cantidad": it.cantidad,
            "precio_unitario": precio,
            "subtotal": precio * it.cantidad,
            "disponible": True,
        }
        if codigo:
            # Color deshabilitado, quitado o sin elegir: se avisa, no se reemplaza
            linea.update(disponible=False, motivo=codigo, stock=0)
            problemas.append(mensaje)
            lineas.append(linea)
            continue
        if variante:
            stock = max(0, int(variante.get("stock") or 0))
            quien = f"{nombre} ({variante.get('nombre')})"
        else:
            stock = max(0, int(p.get("stock") or 0))
            quien = nombre
        linea["stock"] = stock
        colores = [str(c).strip().lower() for c in p.get("colores") or []]
        if stock == 0:
            linea.update(disponible=False, motivo="sin_stock")
            problemas.append(f"{quien} se quedó sin stock.")
        elif pedidas[(it.producto_id, variante["id"] if variante else None)] > stock:
            linea.update(disponible=False, motivo="stock_insuficiente")
            problemas.append(f"No hay stock suficiente de {quien}: quedan {stock}.")
        elif not variante and it.color and colores and it.color.strip().lower() not in colores:
            linea.update(disponible=False, motivo="color")
            problemas.append(f"El color elegido para {nombre} no está disponible.")
        else:
            subtotal += linea["subtotal"]
        lineas.append(linea)

    envio = await envios.cotizar(metodo)
    # Sin costo de envío conocido no hay total: nunca se muestra un total que
    # sume un envío que todavía no existe (queda "a confirmar").
    conocido = envio["costo"] is not None
    return {
        "items": lineas,
        "subtotal": subtotal,
        "envio": {"metodo": metodo, "nombre": envios.METODOS.get(metodo, {}).get("nombre"), **envio},
        "total": subtotal + envio["costo"] if conocido else None,
        "total_confirmado": conocido,
        "problemas": list(dict.fromkeys(problemas)),   # sin repetidos, en orden
        "listo": not problemas,
    }
