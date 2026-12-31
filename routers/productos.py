"""API de productos (/productos): la que lee la tienda y la que se usa desde /docs (solo en desarrollo).

Lectura (pública): solo productos publicados, con los campos que necesita la
tienda. `fotos` llega armada desde la biblioteca de imágenes.

Escritura (con token): cuenta activa de la tienda y permiso "productos",
igual que /pedidos. Toda escritura queda en Actividad con origen "api".
- POST crea (sin estado, lo publica, como antes).
- PUT edita todo menos el stock y el estado. `fotos` es de solo lectura: las
  fotos se asignan con `imagenes` (ids de la biblioteca).
- PATCH /{id}/stock cambia el stock solo si sigue siendo el que se vio.
  Con colores (etapa D2): {"colores": [{"id", "anterior", "nuevo"}, ...]},
  todo junto o nada.
- DELETE archiva (no borra): el borrado definitivo es solo de la dueña, desde el panel.

Colores (etapa D2): POST acepta `variantes` (nombre, código y stock de cada
color); PUT acepta `variantes` sin stock (los colores existentes por su id,
los nuevos sin id y con `stock_inicial`). Separar el stock compartido y
quitar un color se hacen desde el panel.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from models.producto import CambioStock, CambioStockColores, ProductoCambios, ProductoNuevo
from security import usuario_con_permiso
from servicios import productos as servicio

router = APIRouter(prefix="/productos", tags=["productos"])

puede_productos = usuario_con_permiso("productos")


def _contexto(request: Request) -> dict:
    return {"origen": "api", "ip": request.client.host if request.client else None,
            "agente": request.headers.get("user-agent", "")[:200]}


def _error(error: servicio.ProductoError) -> HTTPException:
    if error.estado == 404:
        return HTTPException(status_code=404, detail="Producto no encontrado")
    return HTTPException(status_code=error.estado, detail={"codigo": error.codigo, "mensaje": error.mensaje,
                                                           **error.extra})


async def _producto(producto_id: str) -> dict:
    oid = servicio.como_id(producto_id)
    if oid is None:
        raise HTTPException(status_code=422, detail="Id inválido")
    producto = await servicio.buscar(oid)
    if producto is None:
        raise HTTPException(status_code=404, detail="Producto no encontrado")
    return producto


# ------------------------------------------------------------------ lectura
@router.get("/")
async def listar(categoria: str | None = None):
    return await servicio.catalogo(categoria)


@router.get("/{producto_id}")
async def ver(producto_id: str):
    if servicio.como_id(producto_id) is None:
        raise HTTPException(status_code=422, detail="Id inválido")
    producto = await servicio.uno_para_tienda(producto_id)
    if producto is None:
        raise HTTPException(status_code=404, detail="Producto no encontrado")
    return producto


# ---------------------------------------------------------------- escritura
@router.post("/", status_code=201)
async def crear(producto: ProductoNuevo, request: Request, usuario: dict = Depends(puede_productos)):
    try:
        creado = await servicio.crear(producto, usuario=usuario, **_contexto(request))
    except servicio.ProductoError as error:
        raise _error(error)
    return {"id": str(creado["_id"])}


@router.put("/{producto_id}")
async def editar(producto_id: str, producto: ProductoCambios, request: Request,
                 usuario: dict = Depends(puede_productos)):
    actual = await _producto(producto_id)
    datos = producto.model_copy(update={"fotos_anteriores": None})   # la API no toca las fotos anteriores
    try:
        actualizado, cambios = await servicio.editar(actual["_id"], datos, usuario=usuario, **_contexto(request))
    except servicio.ProductoError as error:
        raise _error(error)
    return {"mensaje": "Producto actualizado" if cambios else "Sin cambios",
            "version": int(actualizado.get("version") or 0)}


@router.patch("/{producto_id}/stock")
async def stock(producto_id: str, cambio: CambioStock | CambioStockColores, request: Request,
                usuario: dict = Depends(puede_productos)):
    actual = await _producto(producto_id)
    try:
        if isinstance(cambio, CambioStockColores):
            actualizado = await servicio.cambiar_stock_colores(actual["_id"], cambio.colores, usuario=usuario,
                                                               **_contexto(request))
            return {"stock": int(actualizado.get("stock") or 0),
                    "colores": {v["id"]: int(v.get("stock") or 0) for v in servicio.variantes_de(actualizado)}}
        actualizado = await servicio.cambiar_stock(actual["_id"], anterior=cambio.anterior, nuevo=cambio.nuevo,
                                                   usuario=usuario, **_contexto(request))
    except servicio.ProductoError as error:
        raise _error(error)
    return {"stock": int(actualizado.get("stock") or 0)}


@router.delete("/{producto_id}", status_code=204)
async def archivar(producto_id: str, request: Request, usuario: dict = Depends(puede_productos)):
    actual = await _producto(producto_id)
    try:
        await servicio.cambiar_estado(actual["_id"], "archivar", usuario=usuario, **_contexto(request))
    except servicio.ProductoError as error:
        raise _error(error)
    return Response(status_code=204)
