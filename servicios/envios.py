"""Métodos de entrega del checkout.

Único lugar donde se decide el costo de envío y de dónde salen las sucursales.
Hoy NO hay conexión con Andreani: no se inventan precios ni sucursales.
  - Retiro en Nueva Córdoba: sin costo.
  - Andreani (domicilio o sucursal): el costo queda "a_cotizar" y se confirma
    con la persona antes del pago.

Etapa 3: reemplazar el cuerpo de `cotizar` y `listar_sucursales` por la
consulta a la API real de Andreani (con sus credenciales en .env). El resto del
checkout no necesita cambios: ya maneja costo conocido, costo a cotizar y
sucursales no disponibles.
"""

from models.pedido import Entrega

METODOS = {
    "andreani_domicilio": {"nombre": "Andreani a domicilio", "proveedor": "andreani"},
    "andreani_sucursal": {"nombre": "Andreani a sucursal", "proveedor": "andreani"},
    "retiro": {"nombre": "Retiro coordinado en Nueva Córdoba", "proveedor": None},
}

# costo_estado:
#   sin_costo → retiro: $0
#   a_cotizar → Andreani todavía no conectado: el costo se informa antes del pago
#   cotizado  → costo cargado a mano desde el panel (entrega.cotizacion =
#               "manual", espera que quien compra lo acepte: costo_aceptado)
#               o, en la etapa 3, devuelto por Andreani
MENSAJE_A_COTIZAR = ("El costo de envío por Andreani todavía no se calcula en la tienda: "
                     "te lo confirmamos antes del pago.")


async def cotizar(metodo: str | None, direccion: dict | None = None, items: list | None = None) -> dict:
    """Devuelve {costo, estado, mensaje}. `costo` es None cuando no se conoce."""
    if metodo is None:
        return {"costo": None, "estado": "sin_elegir", "mensaje": "Elegí cómo querés recibir tu pedido."}
    if metodo == "retiro":
        return {"costo": 0, "estado": "sin_costo", "mensaje": "Sin costo de envío."}
    # Etapa 3: cotización real de Andreani con `direccion` e `items` (peso/medidas).
    return {"costo": None, "estado": "a_cotizar", "mensaje": MENSAJE_A_COTIZAR}


async def listar_sucursales(codigo_postal: str) -> dict:
    """Sucursales de Andreani cercanas a un código postal.

    Etapa 3: consultar la API de Andreani. Hasta entonces se informa que la
    lista no está disponible y la sucursal se coordina con la tienda.
    """
    return {
        "disponible": False,
        "sucursales": [],
        "mensaje": ("Todavía no podemos mostrar las sucursales de Andreani en la tienda. "
                    "Con tu código postal elegimos con vos la sucursal más cercana."),
    }


async def armar_entrega(entrega: Entrega) -> dict:
    """Subdocumento `entrega` que se guarda en el pedido."""
    direccion = entrega.direccion.model_dump(exclude_none=True) if entrega.direccion else None
    cotizacion = await cotizar(entrega.metodo, direccion)
    return {
        "metodo": entrega.metodo,
        "nombre": METODOS[entrega.metodo]["nombre"],
        "proveedor": METODOS[entrega.metodo]["proveedor"],
        "direccion": direccion,
        # Etapa 3: validar `entrega.sucursal_id` contra la lista real de Andreani
        # y guardar su nombre y dirección. Hoy no hay cómo verificarlo: no se guarda.
        "sucursal": None,
        "costo": cotizacion["costo"],
        "costo_estado": cotizacion["estado"],
    }
