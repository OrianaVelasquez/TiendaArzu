"""Administración de usuarios del panel (sin contraseñas en el código).

Uso, desde la carpeta del proyecto:

    .venv/Scripts/python.exe herramientas/admin.py cambiar-password
    .venv/Scripts/python.exe herramientas/admin.py crear

La contraseña se escribe por teclado sin mostrarse (getpass), se pide dos
veces y se guarda solamente su hash (argon2). Nunca se imprime ni se escribe
en ningún archivo.

Antes de hacer nada muestra la base de datos de destino (MONGODB_DB) y, si es
la real (mi_tienda), pide escribir su nombre para confirmar.
"""

import asyncio
import sys
from datetime import datetime, timezone
from getpass import getpass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
from database import db  # noqa: E402
from herramientas.destino import confirmar_destino  # noqa: E402
from security import hashear, verificar  # noqa: E402

MINIMO = 12


def pedir_password(usuario_actual: dict | None = None) -> str:
    while True:
        nueva = getpass(f"Nueva contraseña (mínimo {MINIMO} caracteres, no se muestra): ")
        if len(nueva) < MINIMO:
            print(f"Muy corta: usá al menos {MINIMO} caracteres. Una frase de varias palabras funciona bien.")
            continue
        if nueva.lower() == nueva or nueva.upper() == nueva or not any(c.isdigit() for c in nueva):
            print("Combiná mayúsculas, minúsculas y al menos un número.")
            continue
        if usuario_actual and verificar(nueva, usuario_actual["password"]):
            print("Es igual a la contraseña actual. Elegí una distinta.")
            continue
        if getpass("Repetila: ") != nueva:
            print("No coinciden. Probá de nuevo.")
            continue
        return nueva


async def cambiar_password() -> None:
    username = input("Usuario administrador: ").strip()
    usuario = await db.usuarios.find_one({"username": username})
    if usuario is None:
        print("No existe ese usuario. No se cambió nada.")
        return
    actual = getpass("Contraseña actual (no se muestra): ")
    if not verificar(actual, usuario["password"]):
        print("La contraseña actual no es correcta. No se cambió nada.")
        return
    nueva = pedir_password(usuario)
    await db.usuarios.update_one(
        {"_id": usuario["_id"]},
        {"$set": {"password": hashear(nueva), "password_cambiada": datetime.now(timezone.utc)}},
    )
    print("Listo: contraseña actualizada. Las sesiones del panel se cerraron; los tokens de /docs vencen solos en menos de 60 minutos.")


async def crear() -> None:
    username = input("Nuevo usuario administrador: ").strip()
    if len(username) < 4:
        print("El usuario debe tener al menos 4 caracteres.")
        return
    if await db.usuarios.find_one({"username": username}):
        print("Ese usuario ya existe. Usá 'cambiar-password' para cambiar su contraseña.")
        return
    nueva = pedir_password()
    await db.usuarios.insert_one({
        "username": username,
        "password": hashear(nueva),
        "password_cambiada": datetime.now(timezone.utc),
        "rol": "duena",
        "activo": True,
        "tienda_id": config.TIENDA_ID,
    })
    print("Listo: usuario creado.")


ACCIONES = {
    "cambiar-password": (cambiar_password, "cambiar la contraseña de un usuario del panel"),
    "crear": (crear, "crear un usuario administrador (rol dueña)"),
}


def ejecutar(accion: str, *, entrada=None, salida=None) -> int:
    """Confirma el destino y recién entonces ejecuta la acción. Devuelve el código de salida."""
    funcion, descripcion = ACCIONES[accion]
    if not confirmar_destino(db.name, descripcion, entrada=entrada, salida=salida):
        return 1
    asyncio.run(funcion())
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ACCIONES:
        print(__doc__)
        sys.exit(1)
    sys.exit(ejecutar(sys.argv[1]))
