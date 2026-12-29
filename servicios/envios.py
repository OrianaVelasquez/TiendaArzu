"""Modalidades de entrega del checkout (etapa E: entregas manuales).

Único lugar donde se decide el costo de envío. No hay conexión con ningún
correo ni empresa de envíos: no se inventan precios.

  moto            Córdoba capital, dentro de Circunvalación. Costo fijo de
                  COSTO_ENVIO_MOTO; sin esa variable, queda "a cotizar".
  retiro          Retiro coordinado en Nueva Córdoba: sin costo.
  otra_localidad  Resto del país: el costo queda "a cotizar" y la tienda lo
                  informa por correo antes del pago.

Los pedidos anteriores con Andreani guardaron su método y su nombre en el
propio pedido: se siguen mostrando tal cual (ver METODOS_ANTERIORES).
"""

import config
from models.pedido import Entrega

METODOS = {
    "moto": {"nombre": "Envío en moto en Córdoba capital", "proveedor": None},
    "retiro": {"nombre": "Retiro coordinado en Nueva Córdoba", "proveedor": None},
    "otra_localidad": {"nombre": "Envío a otra localidad o provincia", "proveedor": None},
}

# Solo para mostrar pedidos viejos: no se pueden elegir en pedidos nuevos.
METODOS_ANTERIORES = {
    "andreani_domicilio": {"nombre": "Andreani a domicilio", "proveedor": "andreani"},
    "andreani_sucursal": {"nombre": "Andreani a sucursal", "proveedor": "andreani"},
}

# costo_estado:
#   sin_elegir   → todavía no se eligió la modalidad (solo en el resumen)
#   sin_costo    → retiro: $0
#   tarifa_fija  → moto con COSTO_ENVIO_MOTO: costo conocido al comprar
#   a_cotizar    → el costo todavía no se conoce: el total queda "a confirmar"
#   cotizado     → costo cargado a mano desde el panel (entrega.cotizacion =
#                  "manual"); espera que quien compra lo acepte (costo_aceptado)
MENSAJE_A_COTIZAR = ("El costo de envío todavía no está definido: te lo confirmamos por correo "
                     "antes del pago, junto con el total.")


def nombre_de(metodo: str | None) -> str | None:
    return (METODOS.get(metodo) or METODOS_ANTERIORES.get(metodo) or {}).get("nombre")


async def cotizar(metodo: str | None, direccion: dict | None = None, items: list | None = None) -> dict:
    """Devuelve {costo, estado, mensaje}. `costo` es None cuando no se conoce."""
    if metodo is None:
        return {"costo": None, "estado": "sin_elegir", "mensaje": "Elegí cómo querés recibir tu pedido."}
    if metodo == "retiro":
        return {"costo": 0, "estado": "sin_costo", "mensaje": "Sin costo de envío."}
    if metodo == "moto" and config.COSTO_ENVIO_MOTO:
        return {"costo": config.COSTO_ENVIO_MOTO, "estado": "tarifa_fija",
                "mensaje": "Costo fijo dentro de Circunvalación."}
    return {"costo": None, "estado": "a_cotizar", "mensaje": MENSAJE_A_COTIZAR}


async def armar_entrega(entrega: Entrega) -> dict:
    """Subdocumento `entrega` que se guarda en el pedido."""
    direccion = entrega.direccion.model_dump(exclude_none=True) if entrega.direccion else None
    cotizacion = await cotizar(entrega.metodo, direccion)
    documento = {
        "metodo": entrega.metodo,
        "nombre": METODOS[entrega.metodo]["nombre"],
        "proveedor": None,
        "direccion": direccion,
        "costo": cotizacion["costo"],
        "costo_estado": cotizacion["estado"],
    }
    if entrega.metodo == "moto":
        # Lo declara quien compra; la tienda lo verifica a mano
        documento["dentro_circunvalacion"] = True
    return documento
