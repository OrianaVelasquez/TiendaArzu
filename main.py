import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

import config
from panel import api as panel_api, paginas as panel_paginas
from routers import productos, auth, pedidos, paginas, checkout
from servicios import acceso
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
    tarea = asyncio.create_task(liberar_reservas_vencidas())
    yield
    tarea.cancel()


app = FastAPI(lifespan=ciclo_de_vida)
app.mount("/static", StaticFiles(directory="static"), name="static")
app.include_router(paginas.router)
app.include_router(productos.router)
app.include_router(auth.router)
app.include_router(pedidos.router)
app.include_router(checkout.router)
app.include_router(panel_api.router)      # antes que las páginas: /admin/api/... no es una sección
app.include_router(panel_paginas.router)

# Cabeceras de seguridad SOLO para el panel: la tienda pública no cambia.
CABECERAS_PANEL = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; "
        "style-src 'self' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
        "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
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
    elif ruta.startswith("/static/admin/"):
        # El navegador revalida siempre (304 si no cambió): tras una
        # actualización el panel nunca queda corriendo código viejo.
        respuesta.headers["Cache-Control"] = "no-cache"
    return respuesta

# La página de inicio ("/") la sirve routers/paginas.py.
