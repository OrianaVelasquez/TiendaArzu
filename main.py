import asyncio
import base64
import hashlib
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

import config
from panel import api as panel_api, paginas as panel_paginas
from routers import productos, auth, pedidos, paginas, checkout, medios as rutas_medios
from servicios import acceso, almacenamiento, colores, contenido, limites, medios, testimonios
from servicios import productos as servicio_productos
from servicios.pedidos import asegurar_indices, vencer_reservas

log = logging.getLogger("arzu")


async def liberar_reservas_vencidas():
    """Cada INTERVALO_LIMPIEZA_SEGUNDOS devuelve el stock de pedidos sin pagar vencidos.
    Si hubiera varios procesos haciendo lo mismo, cada pedido se vence una sola vez."""
    while True:
        try:
            vencidos = await vencer_reservas()
            if vencidos:
                log.info("Reservas vencidas liberadas: %s", vencidos)
        except Exception:  # un error puntual (por ejemplo de red) no detiene la tarea
            log.exception("No se pudieron revisar las reservas vencidas")
        await asyncio.sleep(config.INTERVALO_LIMPIEZA_SEGUNDOS)


async def limpiar_papelera():
    """Cada hora borra del todo las fotos que llevan PAPELERA_DIAS en la papelera
    y los archivos de versiones reemplazadas hace ese tiempo."""
    while True:
        try:
            if medios.disponible()[0] or await medios.hay_pendientes():
                resultado = await medios.limpiar()
                if any(resultado.values()):
                    log.info("Limpieza de la papelera de fotos: %s", resultado)
        except Exception:
            log.exception("No se pudo limpiar la papelera de fotos")
        await asyncio.sleep(3600)


@asynccontextmanager
async def ciclo_de_vida(app: FastAPI):
    try:
        await asegurar_indices()
    except Exception:  # sin conexión al arrancar: la tienda igual levanta
        log.exception("No se pudieron verificar los índices de MongoDB")
    try:
        await acceso.asegurar_indices()
    except Exception:
        log.exception("No se pudieron verificar los índices del panel")
    try:
        await medios.asegurar_indices()
    except Exception:
        log.exception("No se pudieron verificar los índices de las imágenes")
    try:
        await servicio_productos.asegurar_indices()
    except Exception:
        log.exception("No se pudieron verificar los índices de los productos")
    try:
        await colores.asegurar_indices()
    except Exception:
        log.exception("No se pudieron verificar los índices de la paleta de colores")
    try:
        await limites.asegurar_indices()
    except Exception:
        log.exception("No se pudieron verificar los índices del límite de pedidos")
    try:
        await contenido.asegurar_indices()
        await testimonios.asegurar_indices()
    except Exception:
        log.exception("No se pudieron verificar los índices del contenido editable")
    tareas = [asyncio.create_task(liberar_reservas_vencidas()), asyncio.create_task(limpiar_papelera())]
    yield
    for tarea in tareas:
        tarea.cancel()


app = FastAPI(lifespan=ciclo_de_vida)
app.mount("/static", StaticFiles(directory="static"), name="static")
app.include_router(paginas.router)
app.include_router(productos.router)
app.include_router(auth.router)
app.include_router(pedidos.router)
app.include_router(checkout.router)
app.include_router(rutas_medios.router)
app.include_router(panel_api.router)      # antes que las páginas: /admin/api/... no es una sección
app.include_router(panel_paginas.router)

# Cabeceras de seguridad SOLO para el panel: la tienda pública no cambia.
def _csp_panel() -> str:
    # img-src: el propio sitio, las vistas previas locales de las fotos que se
    # están por subir (blob:) y, con R2, el dominio público de las fotos.
    fotos = almacenamiento.actual().origen_publico()
    return (
        "default-src 'self'; script-src 'self'; "
        "style-src 'self' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
        f"img-src 'self' data: blob:{' ' + fotos if fotos else ''}; connect-src 'self'; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )


def _hashes_scripts_tienda() -> str:
    """Hashes CSP de los <script> en línea fijos de la plantilla base de la tienda.

    Se calculan del archivo, así no se desactualizan si alguien cambia ese script.
    Un script con Jinja adentro no es fijo: no se habilita (y las pruebas lo notan).
    """
    texto = (Path(__file__).resolve().parent / "templates" / "base.html").read_text(encoding="utf-8")
    hashes = []
    for cuerpo in re.findall(r"<script>(.*?)</script>", texto, flags=re.S):
        if "{{" in cuerpo or "{%" in cuerpo:
            continue
        hashes.append("'sha256-" + base64.b64encode(hashlib.sha256(cuerpo.encode()).digest()).decode() + "'")
    return " ".join(hashes)


# La vista previa de la portada es una página de la TIENDA mostrada dentro del panel:
# necesita lo que la tienda usa (su script en línea y los atributos style="--i/--c" de
# animaciones y puntos de color). Esta política vale SOLO para esa ruta; el resto del
# panel conserva la suya. Los estilos en línea no se pueden habilitar por hash porque
# sus valores cambian (colores de cada producto); los scripts sí, uno por uno.
RUTA_VISTA_PREVIA = "/admin/portada/vista-previa"


def _csp_vista_previa() -> str:
    fotos = almacenamiento.actual().origen_publico()
    return (
        f"default-src 'self'; script-src 'self' {_hashes_scripts_tienda()}; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
        f"img-src 'self' data:{' ' + fotos if fotos else ''}; connect-src 'self'; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )


CSP_VISTA_PREVIA = _csp_vista_previa()

CABECERAS_PANEL = {
    "Content-Security-Policy": _csp_panel(),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex, nofollow",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


@app.middleware("http")
async def cabeceras_panel(request: Request, call_next):
    respuesta = await call_next(request)
    ruta = request.url.path
    if ruta == "/admin" or ruta.startswith("/admin/"):
        respuesta.headers.update(CABECERAS_PANEL)
        if ruta == RUTA_VISTA_PREVIA:
            respuesta.headers["Content-Security-Policy"] = CSP_VISTA_PREVIA
    elif ruta.startswith("/static/admin/"):
        # El navegador revalida siempre (304 si no cambió): tras una
        # actualización el panel nunca queda corriendo código viejo.
        respuesta.headers["Cache-Control"] = "no-cache"
    return respuesta

# La página de inicio ("/") la sirve routers/paginas.py.
