"""Confirmación del destino para las herramientas que escriben en MongoDB.

Toda herramienta que cambia datos llama a `confirmar_destino` ANTES de leer o
escribir nada. Muestra la base de datos y el servidor a los que está
conectada (sin usuario ni contraseña) y:

- si la base es la real (mi_tienda), exige escribir su nombre exacto;
- con cualquier otra base, continúa después de mostrarla.

Si no se confirma, la herramienta termina sin tocar la base.
"""

import os
from urllib.parse import urlsplit

BASE_REAL = "mi_tienda"


def servidor(url: str | None = None) -> str:
    """El servidor de la conexión, sin usuario, contraseña ni parámetros."""
    url = os.environ.get("MONGODB_URL", "") if url is None else url
    try:
        partes = urlsplit(url)
        return partes.hostname or "desconocido"
    except ValueError:
        return "desconocido"


def mostrar_destino(nombre_base: str, accion: str, *, salida=None, url: str | None = None) -> None:
    """Muestra a qué base y servidor va a ir la operación (para las que solo leen)."""
    salida = salida or print
    salida("")
    salida(f"  Base de datos de destino: {nombre_base}")
    salida(f"  Servidor:                 {servidor(url)}")
    salida(f"  Operación:                {accion}")
    salida("")


def confirmar_destino(nombre_base: str, accion: str, *, entrada=None, salida=None,
                      url: str | None = None) -> bool:
    """Para las operaciones que escriben. True si se puede seguir.

    `entrada` y `salida` se reemplazan en las pruebas; sin ellas se usan
    input y print (buscados al llamar, para que las pruebas puedan simularlos).
    """
    entrada, salida = entrada or input, salida or print
    mostrar_destino(nombre_base, accion, salida=salida, url=url)
    if nombre_base != BASE_REAL:
        return True
    salida(f"  ATENCIÓN: «{BASE_REAL}» es la base REAL de la tienda (pedidos, productos y cuentas reales).")
    try:
        respuesta = entrada(f"  Para continuar escribí exactamente «{BASE_REAL}» (cualquier otra cosa cancela): ")
    except EOFError:
        respuesta = ""
    if respuesta.strip() != BASE_REAL:
        salida("  No se confirmó. No se hizo ningún cambio.")
        return False
    return True
