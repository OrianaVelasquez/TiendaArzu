from typing import Annotated

from bson import ObjectId
from fastapi import APIRouter, Depends, Header, HTTPException, Request

from database import db
from models.pedido import CambioEstado, Pedido
from security import usuario_con_permiso
from servicios import pedidos as servicio

router = APIRouter(prefix="/pedidos", tags=["pedidos"])


# Contrato existente: recibe {nombre, telefono, items} y devuelve {id, total}.
# Ahora además valida y reserva stock, y devuelve numero, estado y reserva_vence.
# Header opcional Idempotency-Key: si se repite, devuelve el mismo pedido.
@router.post("/", status_code=201)
async def crear_pedido(
    pedido: Pedido,
    idempotency_key: Annotated[str | None, Header(max_length=100)] = None,
):
    documento = await servicio.crear_pedido(pedido, idempotency_key)
    return {
        "id": str(documento["_id"]),
        "total": documento["total"],
        "numero": documento.get("numero"),
        "estado": documento.get("estado"),
        "reserva_vence": documento.get("reserva_vence"),
    }


# Ver y cambiar pedidos exige una cuenta activa de la tienda con permiso "pedidos"
# (el mismo que usa el panel), no solo un token bien firmado.
puede_pedidos = usuario_con_permiso("pedidos")


@router.get("/", dependencies=[Depends(puede_pedidos)])  # ve todos
async def listar(estado: str | None = None):
    filtro = {}
    if estado is not None:
        filtro["estado"] = estado
    pedidos = await db.pedidos.find(filtro).sort("_id", -1).to_list()
    return [servicio.publico(p) for p in pedidos]


async def _buscar(referencia: str) -> dict:
    """Acepta el _id o el número legible (ARZ-000123)."""
    if ObjectId.is_valid(referencia):
        pedido = await db.pedidos.find_one({"_id": ObjectId(referencia)})
    else:
        pedido = await db.pedidos.find_one({"numero": referencia.upper()})
    if pedido is None:
        raise HTTPException(status_code=404, detail="Pedido no encontrado")
    return pedido


@router.get("/{referencia}", dependencies=[Depends(puede_pedidos)])
async def ver(referencia: str):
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
