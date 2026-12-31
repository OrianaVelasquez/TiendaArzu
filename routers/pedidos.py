from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from database import db
from models.pedido import CambioEstado
from security import usuario_con_permiso
from servicios import panel_pedidos
from servicios import pedidos as servicio

router = APIRouter(prefix="/pedidos", tags=["pedidos"])


# Retirada (etapa F). Era la ruta de compra del carrito anterior al checkout:
# ninguna página la usa desde que existe POST /checkout/pedidos, que además
# pide correo y forma de entrega y tiene límite de pedidos por IP. Responde
# 410 (Gone) sin leer el cuerpo ni crear nada, para que una integración vieja
# reciba un error claro en lugar de un pedido incompleto.
@router.post("/", status_code=410, include_in_schema=False)
async def crear_pedido_retirado():
    raise HTTPException(status_code=410, detail={
        "codigo": "ruta_retirada",
        "mensaje": "Esta forma de hacer pedidos ya no está disponible. Hacé tu compra desde el carrito de la tienda.",
        "usar": "/checkout/pedidos",
    })


# Ver y cambiar pedidos exige una cuenta activa de la tienda con permiso "pedidos"
# (el mismo que usa el panel), no solo un token bien firmado.
puede_pedidos = usuario_con_permiso("pedidos")


LIMITE_POR_DEFECTO = 50
LIMITE_MAXIMO = 100

# El listado devuelve un resumen por pedido, sin datos de contacto, dirección,
# notas internas, historial ni correos: el detalle completo está en GET /pedidos/{ref}.
PROYECCION_RESUMEN = {
    "numero": 1, "creado": 1, "estado": 1, "comprador.nombre": 1, "nombre": 1,
    "items.cantidad": 1, "total": 1, "entrega.metodo": 1, "entrega.costo_estado": 1,
}


def _resumen(p: dict) -> dict:
    entrega = p.get("entrega") or {}
    return {
        "_id": str(p["_id"]),
        "numero": p.get("numero"),
        "creado": p.get("creado") or p["_id"].generation_time,
        "estado": p.get("estado"),
        "cliente": (p.get("comprador") or {}).get("nombre") or p.get("nombre"),
        "unidades": sum(int(i.get("cantidad") or 0) for i in p.get("items") or []),
        "total": p.get("total"),
        "entrega": entrega.get("metodo"),
        # Envío sin costo todavía: el total no incluye el envío
        "total_pendiente": entrega.get("costo_estado") == "a_cotizar",
    }


@router.get("/", dependencies=[Depends(puede_pedidos)])
async def listar(response: Response,
                 estado: str | None = Query(None, max_length=30),
                 pagina: int = Query(1, ge=1, le=100_000),
                 limite: int = Query(LIMITE_POR_DEFECTO, ge=1, le=LIMITE_MAXIMO)):
    """Pedidos de esta tienda, del más nuevo al más viejo, de a `limite` por página.

    Sigue siendo una lista (como antes); el total y la página van en las cabeceras
    X-Total-Count, X-Pagina y X-Limite.
    """
    filtro = panel_pedidos.de_la_tienda()
    if estado is not None:
        filtro = {"$and": [filtro, {"estado": estado}]}
    total = await db.pedidos.count_documents(filtro)
    pedidos = await (db.pedidos.find(filtro, PROYECCION_RESUMEN).sort("_id", -1)
                     .skip((pagina - 1) * limite).limit(limite).to_list())
    response.headers["X-Total-Count"] = str(total)
    response.headers["X-Pagina"] = str(pagina)
    response.headers["X-Limite"] = str(limite)
    response.headers["Cache-Control"] = "no-store"
    return [_resumen(p) for p in pedidos]


async def _buscar(referencia: str) -> dict:
    """Acepta el _id o el número legible (ARZ-000123, también '123'), solo de esta tienda."""
    pedido = await panel_pedidos.buscar(referencia)
    if pedido is None:
        raise HTTPException(status_code=404, detail="Pedido no encontrado")
    return pedido


@router.get("/{referencia}", dependencies=[Depends(puede_pedidos)])
async def ver(referencia: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return servicio.publico(await _buscar(referencia))


@router.patch("/{referencia}/estado")
async def cambiar_estado(referencia: str, cambio: CambioEstado, request: Request,
                         usuario: dict = Depends(puede_pedidos)):
    pedido = await _buscar(referencia)
    # origen "api": el servicio deja el usuario en el historial y registra el
    # cambio en la auditoría (igual que desde el panel).
    actualizado, hubo_cambio = await servicio.cambiar_estado(
        pedido["_id"], cambio.estado, motivo=cambio.motivo, origen="api",
        usuario=usuario["username"], usuario_id=usuario["_id"], ip=request.client.host if request.client else None,
        agente=request.headers.get("user-agent", "")[:200])
    return {"pedido": servicio.publico(actualizado), "cambio": hubo_cambio}
