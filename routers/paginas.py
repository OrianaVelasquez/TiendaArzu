# routers/paginas.py
from fastapi import APIRouter, Request
from fastapi.templating import Jinja2Templates
import config
from models.pedido import PROVINCIAS
from servicios import productos as catalogo

router = APIRouter()
templates = Jinja2Templates(directory="templates")

@router.get("/")
async def inicio(request: Request):
    productos = await catalogo.catalogo()
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"productos": productos},
    )

@router.get("/contacto")
async def contacto(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="contacto.html"
    )

@router.get("/nosotros")
async def nosotros(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="nosotros.html"
    )

@router.get("/productos-tienda")
async def tienda(request: Request, categoria: str | None = None):
    productos = await catalogo.catalogo(categoria)
    return templates.TemplateResponse(
        request=request,
        name="productos.html",
        context={"productos": productos, "categoria": categoria},
    )


@router.get("/carrito")
async def carrito(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="carrito.html"
    )



@router.get("/checkout")
async def finalizar_compra(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="checkout.html",
        context={"provincias": PROVINCIAS, "reserva_minutos": config.RESERVA_MINUTOS,
                 # Costo fijo de la moto, ya en texto; None = "a cotizar"
                 "costo_moto": ("$ " + f"{config.COSTO_ENVIO_MOTO:,}".replace(",", "."))
                               if config.COSTO_ENVIO_MOTO else None},
    )
