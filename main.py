import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

import config
from routers import productos, auth, pedidos, paginas, checkout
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

# La página de inicio ("/") la sirve routers/paginas.py.
