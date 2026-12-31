"""Límite de frecuencia para crear pedidos (checkout).

Cada pedido nuevo suma 1 a dos contadores de la dirección IP: uno por ventana
de 15 minutos y otro por día (config.PEDIDOS_POR_IP_15_MIN y
config.PEDIDOS_POR_IP_DIA). Si alguno se pasa del límite, el pedido no se crea
(429) y la respuesta dice cuántos segundos esperar.

Por qué en MongoDB y no en memoria: Render puede reiniciar el servicio (o
dormirlo) y podría correr más de un proceso. Un contador en memoria se
reiniciaría con el servicio y cada proceso llevaría el suyo. En MongoDB, el
contador es uno solo para todos y sobrevive a los reinicios. El incremento es
atómico ($inc con upsert), así que las compras simultáneas no se lo saltean.

- Los contadores se borran solos: un índice TTL elimina cada documento cuando
  termina su ventana.
- No se guarda la IP: el documento usa una huella (HMAC con SECRET_KEY) que no
  se puede revertir a la dirección.
- Los intentos rechazados (429) se descuentan: los contadores reflejan pedidos
  admitidos. Sí cuentan los admitidos que después fallan (sin stock, precio
  cambiado), porque el límite se revisa antes de intentar crear el pedido.
- Ventanas fijas (de reloj, en UTC): en el borde entre dos ventanas se podrían
  hacer hasta el doble de pedidos seguidos. Para frenar el vaciado automático
  de stock alcanza.
- Depende de que la IP sea la de quien compra (ver docs/despliegue.md, «Proxy
  de Render»). Si todas las visitas llegaran con la IP del proxy, el límite
  sería compartido: por eso los valores por defecto son holgados.
"""

import hashlib
import hmac
import math
import os
from datetime import datetime, timedelta, timezone

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import config
from database import db

coleccion = db.limites
MARGEN = timedelta(minutes=1)   # el TTL borra el contador un poco después de que termina su ventana


class LimiteSuperado(Exception):
    """Demasiados pedidos desde la misma IP. `espera`: segundos hasta poder volver a intentar."""

    def __init__(self, espera: int):
        super().__init__(f"Límite de pedidos superado; esperar {espera} s")
        self.espera = espera


def ventanas() -> list[tuple[str, int, int]]:
    """(nombre, duración en segundos, límite). Se leen al momento: las pruebas los cambian."""
    return [("15min", 15 * 60, config.PEDIDOS_POR_IP_15_MIN),
            ("dia", 24 * 60 * 60, config.PEDIDOS_POR_IP_DIA)]


def huella(ip: str | None) -> str:
    """Identificador de la IP que no permite recuperarla (HMAC con la clave del servidor)."""
    clave = os.environ.get("SECRET_KEY", "").encode()
    return hmac.new(clave, (ip or "desconocida").encode(), hashlib.sha256).hexdigest()[:32]


async def asegurar_indices() -> None:
    await coleccion.create_index("vence", expireAfterSeconds=0, name="vencimiento")


async def _sumar(clave: str, vence: datetime) -> int:
    cambio = {"$inc": {"n": 1}, "$setOnInsert": {"tipo": "pedidos", "vence": vence}}
    for intento in (1, 2):
        try:
            documento = await coleccion.find_one_and_update(
                {"_id": clave}, cambio, upsert=True, return_document=ReturnDocument.AFTER)
            return documento["n"]
        except DuplicateKeyError:
            # Dos upserts simultáneos del mismo contador nuevo: el segundo vuelve a
            # intentar y ya encuentra el documento creado.
            if intento == 2:
                raise
    raise AssertionError("inalcanzable")


async def contar_pedido(ip: str | None, momento: datetime | None = None) -> None:
    """Suma un pedido a los contadores de la IP. Lanza LimiteSuperado si se pasó de alguno."""
    momento = momento or datetime.now(timezone.utc)
    segundos = momento.timestamp()
    persona = huella(ip)
    espera = 0.0
    sumados = []
    for nombre, duracion, limite in ventanas():
        inicio = int(segundos // duracion) * duracion
        fin = datetime.fromtimestamp(inicio + duracion, tz=timezone.utc)
        clave = f"pedidos:{nombre}:{inicio}:{persona}"
        cantidad = await _sumar(clave, fin + MARGEN)
        sumados.append(clave)
        if cantidad > limite:
            espera = max(espera, inicio + duracion - segundos)
    if espera:
        # El intento rechazado no queda contado: quien reintenta después de un
        # 429 no gasta su cupo del día con pedidos que nunca se crearon.
        for clave in sumados:
            await coleccion.update_one({"_id": clave}, {"$inc": {"n": -1}})
        raise LimiteSuperado(max(1, math.ceil(espera)))
