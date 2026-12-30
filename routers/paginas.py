# routers/paginas.py
# Páginas de la tienda. Todas reciben `sitio`: el contenido que se edita desde
# el panel (categorías, marca, portada, nosotros, contacto), ya armado por
# servicios.contenido. Mientras nadie lo edite, es el contenido de siempre.
from fastapi import APIRouter, Request
from fastapi.templating import Jinja2Templates
import config
from models.pedido import PROVINCIAS
from servicios import contenido, testimonios
from servicios import productos as catalogo

router = APIRouter()
templates = Jinja2Templates(directory="templates")


async def _pagina(request: Request, nombre: str, *, vista_previa: bool = False, **contexto):
    sitio = await contenido.publico(borrador_portada=vista_previa)
    return templates.TemplateResponse(request=request, name=nombre,
                                      context={"sitio": sitio, "vista_previa": vista_previa, **contexto})


async def pagina_inicio(request: Request, *, vista_previa: bool = False):
    """El inicio; con vista_previa (solo desde el panel) muestra el borrador de la portada."""
    productos = await catalogo.catalogo()
    return await _pagina(request, "index.html", vista_previa=vista_previa, productos=productos,
                         testimonios=await testimonios.publicos())


@router.get("/")
async def inicio(request: Request):
    return await pagina_inicio(request)


@router.get("/contacto")
async def contacto(request: Request):
    return await _pagina(request, "contacto.html")


@router.get("/nosotros")
async def nosotros(request: Request):
    return await _pagina(request, "nosotros.html")


@router.get("/productos-tienda")
async def tienda(request: Request, categoria: str | None = None):
    productos = await catalogo.catalogo(categoria)
    return await _pagina(request, "productos.html", productos=productos, categoria=categoria)


@router.get("/carrito")
async def carrito(request: Request):
    return await _pagina(request, "carrito.html")


@router.get("/checkout")
async def finalizar_compra(request: Request):
    return await _pagina(request, "checkout.html",
                         provincias=PROVINCIAS, reserva_minutos=config.RESERVA_MINUTOS,
                         # Costo fijo de la moto, ya en texto; None = "a cotizar"
                         costo_moto=("$ " + f"{config.COSTO_ENVIO_MOTO:,}".replace(",", "."))
                                    if config.COSTO_ENVIO_MOTO else None)
