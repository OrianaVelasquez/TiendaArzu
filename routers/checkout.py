"""Checkout como invitado. No requiere cuenta ni sesión.

POST /checkout/resumen     resumen con precios reales (no reserva stock)
POST /checkout/pedidos     crea el pedido: datos + entrega, reserva stock y,
                           ya guardado, manda los correos automáticos

Las respuestas no incluyen datos personales: la persona ya los conoce y
nadie más puede consultar un pedido sin sesión de administración.
"""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Header

from models.pedido import PedidoCheckout, ResumenCheckout
from servicios import checkout, correo, envios
from servicios import pedidos as servicio

router = APIRouter(prefix="/checkout", tags=["checkout"])


@router.post("/resumen")
async def resumen(datos: ResumenCheckout):
    return await checkout.resumir(datos.items, datos.metodo)


@router.post("/pedidos", status_code=201)
async def confirmar(
    pedido: PedidoCheckout,
    tareas: BackgroundTasks,
    idempotency_key: Annotated[str | None, Header(max_length=100)] = None,
):
    entrega = await envios.armar_entrega(pedido.entrega)
    documento = await servicio.crear_pedido(
        pedido, idempotency_key,
        entrega=entrega, origen="checkout",
        total_esperado=pedido.total_esperado, subtotal_esperado=pedido.subtotal_esperado,
        validar_colores=True, extra=correo.estado_inicial(),
    )
    # Los correos salen después de responder: el pedido ya está guardado y un
    # error de correo no puede afectarlo. Si es un reintento de la misma compra
    # (misma Idempotency-Key), lo que ya se envió no se vuelve a enviar.
    tareas.add_task(correo.enviar_confirmaciones, documento["_id"])
    entrega_guardada = documento.get("entrega") or {}
    conocido = entrega_guardada.get("costo_estado") != "a_cotizar"
    return {
        "id": str(documento["_id"]),
        "numero": documento.get("numero"),
        "estado": documento.get("estado"),
        "reserva_vence": documento.get("reserva_vence"),
        "subtotal": documento.get("subtotal", documento["total"]),
        "costo_envio": documento.get("costo_envio"),
        # Sin costo de envío no hay total: "a confirmar"
        "total": documento["total"] if conocido else None,
        "total_confirmado": conocido,
        "entrega": {
            "metodo": entrega_guardada.get("metodo"),
            "nombre": entrega_guardada.get("nombre"),
            "costo_estado": entrega_guardada.get("costo_estado"),
        },
    }
