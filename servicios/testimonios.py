"""Testimonios: reseñas reales de clientas y clientes, con su permiso.

Colección `testimonios`:
    {_id, tienda_id, nombre, opinion, puntaje (1..5), fecha (texto libre),
     permiso, activo, version, creado, creado_por, actualizado, actualizado_por}

- No se cargan reseñas de ejemplo ni inventadas: la colección empieza vacía y
  el inicio de la tienda no muestra la sección hasta que haya una activa.
- `permiso`: quien la carga confirma que la persona aceptó que se publique. Sin
  eso no se puede mostrar (lo valida models.contenido.Testimonio).
- La auditoría guarda solo el id y el puntaje: nunca el nombre ni el texto de
  la persona.
Permiso: "contenido" (lo decide quien llama).
"""

from datetime import datetime, timezone

from bson import ObjectId
from pymongo import ReturnDocument

import config
from database import db
from servicios import auditoria

MAXIMO_EN_TIENDA = 12


class TestimonioError(Exception):
    def __init__(self, mensaje: str, estado: int = 409, codigo: str = "testimonio"):
        super().__init__(mensaje)
        self.mensaje, self.estado, self.codigo = mensaje, estado, codigo


def ahora() -> datetime:
    return datetime.now(timezone.utc)


async def asegurar_indices() -> None:
    await db.testimonios.create_index([("tienda_id", 1), ("activo", 1), ("creado", -1)], name="tienda")


def para_panel(t: dict) -> dict:
    return {"id": str(t["_id"]), "nombre": t.get("nombre", ""), "opinion": t.get("opinion", ""),
            "puntaje": t.get("puntaje", 5), "fecha": t.get("fecha") or "", "permiso": bool(t.get("permiso")),
            "activo": bool(t.get("activo")), "version": t.get("version", 1), "creado": t.get("creado"),
            "actualizado": t.get("actualizado"), "actualizado_por": t.get("actualizado_por")}


async def listar_panel() -> list[dict]:
    documentos = await db.testimonios.find({"tienda_id": config.TIENDA_ID}).sort(
        [("creado", -1), ("_id", -1)]).limit(500).to_list()
    return [para_panel(t) for t in documentos]


async def publicos() -> list[dict]:
    """Los que se muestran en el inicio. Si MongoDB falla, ninguno (la sección no aparece)."""
    try:
        documentos = await db.testimonios.find(
            {"tienda_id": config.TIENDA_ID, "activo": True, "permiso": True}).sort(
            [("creado", -1), ("_id", -1)]).limit(MAXIMO_EN_TIENDA).to_list()
    except Exception:
        return []
    return [{"nombre": t["nombre"], "opinion": t["opinion"], "puntaje": t["puntaje"], "fecha": t.get("fecha") or ""}
            for t in documentos]


async def _auditar(accion: str, t: dict, *, usuario: dict, ip: str | None, agente: str | None) -> None:
    await auditoria.registrar(accion, usuario=usuario, ip=ip, agente=agente,
                              detalle={"testimonio": str(t["_id"]), "puntaje": t.get("puntaje")})


async def crear(datos: dict, *, usuario: dict, ip: str | None = None, agente: str | None = None) -> dict:
    momento = ahora()
    documento = {"_id": ObjectId(), "tienda_id": config.TIENDA_ID, **datos, "version": 1, "creado": momento,
                 "creado_por": usuario.get("username"), "actualizado": momento,
                 "actualizado_por": usuario.get("username")}
    await db.testimonios.insert_one(documento)
    await _auditar("testimonio_creado", documento, usuario=usuario, ip=ip, agente=agente)
    return documento


async def _buscar(testimonio_id: ObjectId) -> dict:
    t = await db.testimonios.find_one({"_id": testimonio_id, "tienda_id": config.TIENDA_ID})
    if t is None:
        raise TestimonioError("Ese testimonio ya no existe.", 404, "no_existe")
    return t


async def editar(testimonio_id: ObjectId, datos: dict, version: int, *, usuario: dict, ip: str | None = None,
                 agente: str | None = None) -> dict:
    actual = await _buscar(testimonio_id)
    if all(actual.get(k) == v for k, v in datos.items()):
        return actual
    hecho = await db.testimonios.find_one_and_update(
        {"_id": testimonio_id, "tienda_id": config.TIENDA_ID, "version": version},
        {"$set": {**datos, "actualizado": ahora(), "actualizado_por": usuario.get("username")},
         "$inc": {"version": 1}}, return_document=ReturnDocument.AFTER)
    if hecho is None:
        raise TestimonioError("Alguien cambió este testimonio mientras lo editabas. Recargá la página.", 409,
                              "version")
    if bool(actual.get("activo")) != hecho["activo"]:
        accion = "testimonio_activado" if hecho["activo"] else "testimonio_desactivado"
    else:
        accion = "testimonio_editado"
    await _auditar(accion, hecho, usuario=usuario, ip=ip, agente=agente)
    return hecho


async def eliminar(testimonio_id: ObjectId, *, usuario: dict, ip: str | None = None, agente: str | None = None) -> None:
    actual = await _buscar(testimonio_id)
    resultado = await db.testimonios.delete_one({"_id": testimonio_id, "tienda_id": config.TIENDA_ID})
    if resultado.deleted_count:
        await _auditar("testimonio_eliminado", actual, usuario=usuario, ip=ip, agente=agente)
