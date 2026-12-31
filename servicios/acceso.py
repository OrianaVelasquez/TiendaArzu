"""Acceso al panel: usuarios, límite de intentos, sesiones y contraseñas.

Sesiones
  - El navegador guarda un token aleatorio en una cookie HttpOnly; en MongoDB
    (`sesiones`) se guarda solo su hash SHA-256. Quien lea la base no puede
    usar las sesiones.
  - Una sesión vence a las SESION_HORAS o tras SESION_INACTIVIDAD_MINUTOS sin
    uso, al cerrar sesión, al cambiar la contraseña (también desde
    herramientas/admin.py) o si la cuenta se desactiva.
  - Cada sesión tiene su propio token CSRF.

Límite de intentos (`intentos_acceso`)
  - LOGIN_INTENTOS_USUARIO fallos para un usuario, o LOGIN_INTENTOS_IP desde
    una IP, dentro de LOGIN_VENTANA_MINUTOS bloquean nuevos intentos hasta que
    los fallos viejos salen de la ventana. MongoDB borra los registros solo.
"""

import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone

from bson import ObjectId
from pymongo.errors import OperationFailure
from starlette.concurrency import run_in_threadpool

import config
from database import db
from models.usuario import problema_password
from security import hashear, verificar

# Qué puede hacer cada rol. "editor" queda listo para cuando se sumen cuentas.
PERMISOS = {
    # imagenes_eliminar: borrar fotos del todo (vaciar la papelera). Solo la dueña.
    # productos_eliminar: borrar del todo un producto archivado. Solo la dueña.
    "duena": {"panel", "pedidos", "productos", "productos_eliminar", "contenido", "imagenes", "imagenes_eliminar",
              "marca", "usuarios", "auditoria"},
    "editor": {"panel", "productos", "contenido", "imagenes"},
}


class Bloqueado(Exception):
    """Demasiados intentos fallidos: hay que esperar."""


class PasswordIncorrecta(Exception):
    """La contraseña actual no coincide."""


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def rol_de(usuario: dict) -> str:
    rol = usuario.get("rol") or "duena"     # cuentas creadas antes del panel: dueña
    return rol if rol in PERMISOS else "editor"


def permisos_de(usuario: dict) -> set[str]:
    return PERMISOS[rol_de(usuario)]


def _activo(usuario: dict | None) -> bool:
    return bool(usuario) and usuario.get("activo", True) is not False


def _de_esta_tienda() -> dict:
    # Las cuentas creadas antes del panel no tienen tienda_id: son de esta tienda.
    return {"$or": [{"tienda_id": config.TIENDA_ID}, {"tienda_id": {"$exists": False}}]}


async def buscar_usuario(username: str) -> dict | None:
    return await db.usuarios.find_one({"username": username, **_de_esta_tienda()})


# ------------------------------------------------------------ intentos
_HASH_FICTICIO: str | None = None


def _hash_ficticio() -> str:
    """Hash de una contraseña al azar: se verifica contra él cuando el usuario no
    existe, para que la respuesta tarde lo mismo y no revele qué usuarios existen."""
    global _HASH_FICTICIO
    if _HASH_FICTICIO is None:
        _HASH_FICTICIO = hashear(secrets.token_urlsafe(24))
    return _HASH_FICTICIO


def _claves(usuario: str, ip: str) -> tuple[str, str]:
    return f"u:{usuario.strip().lower()[:50]}", f"ip:{ip[:64]}"


async def bloqueado(usuario: str, ip: str) -> bool:
    desde = ahora() - timedelta(minutes=config.LOGIN_VENTANA_MINUTOS)
    clave_u, clave_ip = _claves(usuario, ip)
    fallos_u = await db.intentos_acceso.count_documents({"clave": clave_u, "fecha": {"$gte": desde}})
    if fallos_u >= config.LOGIN_INTENTOS_USUARIO:
        return True
    fallos_ip = await db.intentos_acceso.count_documents({"clave": clave_ip, "fecha": {"$gte": desde}})
    return fallos_ip >= config.LOGIN_INTENTOS_IP


async def registrar_fallo(usuario: str, ip: str) -> None:
    fecha = ahora()
    expira = fecha + timedelta(minutes=config.LOGIN_VENTANA_MINUTOS)
    await db.intentos_acceso.insert_many([
        {"clave": clave, "fecha": fecha, "expira": expira} for clave in _claves(usuario, ip)
    ])


async def limpiar_fallos(usuario: str) -> None:
    clave_u, _ = _claves(usuario, "")
    await db.intentos_acceso.delete_many({"clave": clave_u})


async def autenticar(usuario: str, password: str, ip: str) -> dict | None:
    """Devuelve el usuario si los datos son correctos; None si no.
    Lanza Bloqueado si hay demasiados intentos fallidos recientes."""
    if await bloqueado(usuario, ip):
        raise Bloqueado()
    cuenta = await buscar_usuario(usuario)
    if cuenta is None:
        await run_in_threadpool(verificar, password, _hash_ficticio())
        correcto = False
    else:
        correcto = await run_in_threadpool(verificar, password, cuenta["password"]) and _activo(cuenta)
    if not correcto:
        await registrar_fallo(usuario, ip)
        return None
    await limpiar_fallos(usuario)
    return cuenta


# ------------------------------------------------------------ sesiones
async def crear_sesion(usuario: dict, ip: str, agente: str) -> tuple[str, dict]:
    """Crea una sesión y devuelve (token para la cookie, documento guardado)."""
    token = secrets.token_urlsafe(32)
    fecha = ahora()
    documento = {
        "token_hash": hash_token(token),
        "csrf": secrets.token_urlsafe(32),
        "usuario_id": usuario["_id"],
        "username": usuario["username"],
        "tienda_id": usuario.get("tienda_id") or config.TIENDA_ID,
        "creada": fecha,
        "ultima_actividad": fecha,
        "expira": fecha + timedelta(hours=config.SESION_HORAS),
        "ip": ip[:64],
        "agente": agente[:200],
    }
    resultado = await db.sesiones.insert_one(documento)
    documento["_id"] = resultado.inserted_id
    await db.usuarios.update_one({"_id": usuario["_id"]}, {"$set": {"ultimo_ingreso": fecha}})
    return token, documento


# Los tokens de la API (POST /auth/login) también se registran como sesiones,
# con tipo "api": así aparecen en "Sesiones abiertas", se cierran uno por uno y
# "Cerrar las demás sesiones" los revoca. Su token_hash es un valor al azar que
# nunca se entrega a nadie (el índice único lo exige) y, además, sesion_valida
# las excluye: una sesión de la API nunca sirve como cookie del panel.
TIPO_API = "api"


async def crear_sesion_api(usuario: dict, ip: str, agente: str, expira: datetime) -> ObjectId:
    """Registra un token de la API recién emitido. Devuelve el id que va en el token ("sid")."""
    fecha = ahora()
    resultado = await db.sesiones.insert_one({
        "tipo": TIPO_API,
        "token_hash": hash_token(secrets.token_urlsafe(32)),
        "usuario_id": usuario["_id"],
        "username": usuario["username"],
        "tienda_id": usuario.get("tienda_id") or config.TIENDA_ID,
        "creada": fecha,
        "ultima_actividad": fecha,
        "expira": expira,   # el índice TTL la borra cuando vence el token
        "ip": ip[:64],
        "agente": agente[:200],
    })
    return resultado.inserted_id


async def sesion_api_vigente(sid: str, usuario_id: ObjectId) -> bool:
    """¿El token con este sid sigue registrado (no se cerró ni venció) para esta cuenta?"""
    if not isinstance(sid, str) or not ObjectId.is_valid(sid):
        return False
    sesion = await db.sesiones.find_one({"_id": ObjectId(sid), "usuario_id": usuario_id, "tipo": TIPO_API})
    if sesion is None:
        return False
    momento = ahora()
    if sesion["expira"] <= momento:
        await db.sesiones.delete_one({"_id": sesion["_id"]})
        return False
    if momento - sesion["ultima_actividad"] > timedelta(seconds=60):
        await db.sesiones.update_one({"_id": sesion["_id"]}, {"$set": {"ultima_actividad": momento}})
    return True


async def sesion_valida(token: str | None) -> dict | None:
    """Devuelve la sesión (con su usuario en "usuario") si sigue vigente; si no, None."""
    if not token or len(token) > 200:
        return None
    sesion = await db.sesiones.find_one({"token_hash": hash_token(token), "tipo": {"$ne": TIPO_API}})
    if sesion is None:
        return None
    momento = ahora()
    inactiva = sesion["ultima_actividad"] + timedelta(minutes=config.SESION_INACTIVIDAD_MINUTOS) <= momento
    if sesion["expira"] <= momento or inactiva:
        await db.sesiones.delete_one({"_id": sesion["_id"]})
        return None
    usuario = await db.usuarios.find_one({"_id": sesion["usuario_id"]})
    cambiada = (usuario or {}).get("password_cambiada")
    if not _activo(usuario) or (cambiada and cambiada > sesion["creada"]):
        await db.sesiones.delete_one({"_id": sesion["_id"]})
        return None
    if momento - sesion["ultima_actividad"] > timedelta(seconds=60):
        await db.sesiones.update_one({"_id": sesion["_id"]}, {"$set": {"ultima_actividad": momento}})
    sesion["usuario"] = usuario
    return sesion


async def cerrar_sesion(sesion_id: ObjectId) -> None:
    await db.sesiones.delete_one({"_id": sesion_id})


async def listar_sesiones(usuario_id: ObjectId, actual_id: ObjectId) -> list[dict]:
    sesiones = await db.sesiones.find({"usuario_id": usuario_id}).sort("ultima_actividad", -1).to_list()
    return [{
        "id": str(s["_id"]),
        "actual": s["_id"] == actual_id,
        "creada": s["creada"],
        "ultima_actividad": s["ultima_actividad"],
        "ip": s.get("ip"),
        "agente": s.get("agente"),
        "tipo": s.get("tipo", "panel"),
    } for s in sesiones]


async def cerrar_sesion_ajena(usuario_id: ObjectId, sesion_id: str, actual_id: ObjectId) -> bool:
    """Cierra una sesión del mismo usuario que no sea la actual."""
    if not ObjectId.is_valid(sesion_id) or ObjectId(sesion_id) == actual_id:
        return False
    resultado = await db.sesiones.delete_one({"_id": ObjectId(sesion_id), "usuario_id": usuario_id})
    return resultado.deleted_count == 1


async def cerrar_otras(usuario_id: ObjectId, actual_id: ObjectId) -> int:
    """Cierra las demás sesiones del panel y los tokens de la API registrados.
    tokens_desde corta, además, los tokens emitidos antes de que existiera el
    registro (sin "sid"): ver security.usuario_con_permiso."""
    await db.usuarios.update_one({"_id": usuario_id}, {"$set": {"tokens_desde": ahora()}})
    resultado = await db.sesiones.delete_many({"usuario_id": usuario_id, "_id": {"$ne": actual_id}})
    return resultado.deleted_count


# ------------------------------------------------------------ contraseña
async def cambiar_password(sesion: dict, actual: str, nueva: str, ip: str, agente: str) -> tuple[str, dict, int]:
    """Cambia la contraseña, cierra todas las sesiones de la cuenta y abre una
    nueva para el dispositivo actual. Devuelve (token nuevo, sesión nueva, sesiones cerradas)."""
    usuario = sesion["usuario"]
    if await bloqueado(usuario["username"], ip):
        raise Bloqueado()
    if not await run_in_threadpool(verificar, actual, usuario["password"]):
        await registrar_fallo(usuario["username"], ip)
        raise PasswordIncorrecta()
    problema = problema_password(nueva, usuario=usuario["username"])
    if problema:
        raise ValueError(problema)
    momento = ahora()
    await db.usuarios.update_one(
        {"_id": usuario["_id"]},
        {"$set": {"password": await run_in_threadpool(hashear, nueva), "password_cambiada": momento}},
    )
    cerradas = (await db.sesiones.delete_many({"usuario_id": usuario["_id"]})).deleted_count
    usuario = await db.usuarios.find_one({"_id": usuario["_id"]})
    token, nueva_sesion = await crear_sesion(usuario, ip, agente)
    return token, nueva_sesion, max(0, cerradas - 1)


# ------------------------------------------------------------ índices
async def asegurar_indices() -> None:
    indices = [
        ("sesiones", [("token_hash", 1)], {"name": "token_unico", "unique": True}),
        ("sesiones", [("expira", 1)], {"name": "vence_sola", "expireAfterSeconds": 0}),
        ("sesiones", [("usuario_id", 1)], {"name": "por_usuario"}),
        ("intentos_acceso", [("clave", 1), ("fecha", -1)], {"name": "por_clave"}),
        ("intentos_acceso", [("expira", 1)], {"name": "vence_solo", "expireAfterSeconds": 0}),
        ("auditoria", [("tienda_id", 1), ("fecha", -1)], {"name": "por_fecha"}),
        ("auditoria", [("tienda_id", 1), ("usuario", 1), ("fecha", -1)], {"name": "por_usuario"}),
        ("usuarios", [("username", 1)], {"name": "usuario_unico", "unique": True}),
    ]
    for coleccion, claves, opciones in indices:
        try:
            await db[coleccion].create_index(claves, **opciones)
        except OperationFailure as error:  # por ejemplo, usuarios repetidos en una base vieja
            logging.getLogger("arzu").warning("No se pudo crear el índice %s: %s", opciones["name"], error)
