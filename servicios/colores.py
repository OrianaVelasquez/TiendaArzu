"""Paleta de colores (etapa D2): nombres y códigos para elegir rápido al cargar productos.

Es solo una herramienta de selección. Los productos copian el nombre y el
código del color: editar, desactivar o reactivar un color de la paleta no
cambia productos ni pedidos. Permiso: "productos" (lo decide quien llama).
"""

from datetime import datetime, timezone

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import config
from database import db
from models.producto import clave_color
from servicios import auditoria


class ColorError(Exception):
    def __init__(self, mensaje: str, estado: int = 409, codigo: str = "color"):
        super().__init__(mensaje)
        self.mensaje, self.estado, self.codigo = mensaje, estado, codigo


def ahora() -> datetime:
    return datetime.now(timezone.utc)


async def asegurar_indices() -> None:
    await db.colores.create_index([("tienda_id", 1), ("clave", 1)], name="nombre_unico", unique=True)


def publico(color: dict) -> dict:
    return {"id": str(color["_id"]), "nombre": color.get("nombre"), "hex": color.get("hex"),
            "activo": color.get("activo", True)}


async def listar(*, incluir_inactivos: bool = False) -> list[dict]:
    filtro = {"tienda_id": config.TIENDA_ID}
    if not incluir_inactivos:
        filtro["activo"] = True
    colores = await db.colores.find(filtro).collation({"locale": "es", "strength": 1}).sort(
        [("activo", -1), ("nombre", 1)]).limit(500).to_list()
    return [publico(c) for c in colores]


async def _auditar(accion: str, color: dict, *, usuario: dict, origen: str, ip: str | None, agente: str | None,
                   **extra) -> None:
    await auditoria.registrar(accion, usuario=usuario, ip=ip, agente=agente, origen=origen,
                              detalle={"color": str(color["_id"]), "nombre": color.get("nombre"),
                                       "hex": color.get("hex"), **extra})


def _repetido(nombre: str) -> ColorError:
    return ColorError(f"Ya hay un color «{nombre}» en la paleta.", 409, "color_repetido")


async def crear(nombre: str, hex: str, *, usuario: dict, origen: str = "panel", ip: str | None = None,
                agente: str | None = None) -> dict:
    momento = ahora()
    documento = {"_id": ObjectId(), "tienda_id": config.TIENDA_ID, "nombre": nombre, "clave": clave_color(nombre),
                 "hex": hex, "activo": True, "creado": momento, "actualizado": momento,
                 "creado_por": usuario.get("username")}
    try:
        await db.colores.insert_one(documento)
    except DuplicateKeyError:
        raise _repetido(nombre)
    await _auditar("color_creado", documento, usuario=usuario, origen=origen, ip=ip, agente=agente)
    return documento


async def crear_si_falta(nombre: str, hex: str, *, usuario: dict, origen: str = "panel", ip: str | None = None,
                         agente: str | None = None) -> bool:
    """Desde la ficha de un producto: si ya hay un color con ese nombre, no se toca."""
    try:
        await crear(nombre, hex, usuario=usuario, origen=origen, ip=ip, agente=agente)
        return True
    except ColorError:
        return False


async def _buscar(color_id: ObjectId) -> dict:
    color = await db.colores.find_one({"_id": color_id, "tienda_id": config.TIENDA_ID})
    if color is None:
        raise ColorError("Ese color ya no está en la paleta.", 404, "no_existe")
    return color


async def editar(color_id: ObjectId, nombre: str, hex: str, *, usuario: dict, origen: str = "panel",
                 ip: str | None = None, agente: str | None = None) -> dict:
    actual = await _buscar(color_id)
    if actual.get("nombre") == nombre and actual.get("hex") == hex:
        return actual
    try:
        actualizado = await db.colores.find_one_and_update(
            {"_id": color_id, "tienda_id": config.TIENDA_ID},
            {"$set": {"nombre": nombre, "clave": clave_color(nombre), "hex": hex, "actualizado": ahora()}},
            return_document=ReturnDocument.AFTER)
    except DuplicateKeyError:
        raise _repetido(nombre)
    if actualizado is None:
        raise ColorError("Ese color ya no está en la paleta.", 404, "no_existe")
    await _auditar("color_editado", actualizado, usuario=usuario, origen=origen, ip=ip, agente=agente,
                   nombre_antes=actual.get("nombre"), hex_antes=actual.get("hex"))
    return actualizado


async def activar(color_id: ObjectId, activo: bool, *, usuario: dict, origen: str = "panel",
                  ip: str | None = None, agente: str | None = None) -> dict:
    actual = await _buscar(color_id)
    if actual.get("activo", True) == activo:
        return actual
    actualizado = await db.colores.find_one_and_update(
        {"_id": color_id, "tienda_id": config.TIENDA_ID},
        {"$set": {"activo": activo, "actualizado": ahora()}}, return_document=ReturnDocument.AFTER)
    await _auditar("color_activado" if activo else "color_desactivado", actualizado, usuario=usuario,
                   origen=origen, ip=ip, agente=agente)
    return actualizado
