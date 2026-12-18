"""Checkout como invitado (etapa 2). No requiere cuenta ni sesión.

POST /checkout/resumen     resumen con precios reales (no reserva stock)
POST /checkout/pedidos     crea el pedido: datos + entrega, reserva stock
GET  /checkout/sucursales  sucursales de Andreani (todavía no conectado)

Las respuestas no incluyen datos personales: la persona ya los conoce y
nadie más puede consultar un pedido sin sesión de administración.
"""

from typing import Annotated

from fastapi import APIRouter, Header, Query

from models.pedido import PedidoCheckout, ResumenCheckout
from servicios import checkout, envios
from servicios import pedidos as servicio

router = APIRouter(prefix="/checkout", tags=["checkout"])


@router.post("/resumen")
async def resumen(datos: ResumenCheckout):
    return await checkout.resumir(datos.items, datos.metodo)


@router.post("/pedidos", status_code=201)
async def confirmar(
    pedido: PedidoCheckout,
    idempotency_key: Annotated[str | None, Header(max_length=100)] = None,
):
    entrega = await envios.armar_entrega(pedido.entrega)
    documento = await servicio.crear_pedido(
        pedido, idempotency_key,
        entrega=entrega, origen="checkout",
        total_esperado=pedido.total_esperado, validar_colores=True,
    )
    entrega_guardada = documento.get("entrega") or {}
    return {
        "id": str(documento["_id"]),
        "numero": documento.get("numero"),
        "estado": documento.get("estado"),
        "reserva_vence": documento.get("reserva_vence"),
        "subtotal": documento.get("subtotal", documento["total"]),
        "costo_envio": documento.get("costo_envio"),
        "total": documento["total"],
        "entrega": {
            "metodo": entrega_guardada.get("metodo"),
            "nombre": entrega_guardada.get("nombre"),
            "costo_estado": entrega_guardada.get("costo_estado"),
        },
    }


@router.get("/sucursales")
async def sucursales(codigo_postal: Annotated[str, Query(min_length=4, max_length=10)]):
    return await envios.listar_sucursales(codigo_postal)
