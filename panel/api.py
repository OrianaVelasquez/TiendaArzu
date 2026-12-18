"""API del panel (/admin/api). Todo, salvo ingresar, exige sesión; todo lo que
modifica algo exige además el token CSRF y el mismo origen."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

import config
from models.usuario import CambioPassword, Ingreso
from panel.seguridad import (agente, borrar_cookie, destino_seguro, ip_cliente, origen_permitido,
                             poner_cookie, requiere_csrf, requiere_permiso, requiere_sesion)
from servicios import acceso, auditoria

router = APIRouter(prefix="/admin/api", tags=["panel"])

MENSAJE_BLOQUEO = ("Hubo demasiados intentos. Por seguridad, esperá "
                   f"{config.LOGIN_VENTANA_MINUTOS} minutos y volvé a probar.")


def _bloqueo() -> JSONResponse:
    return JSONResponse({"detail": MENSAJE_BLOQUEO}, status_code=429,
                        headers={"Retry-After": str(config.LOGIN_VENTANA_MINUTOS * 60)})


@router.post("/ingresar")
async def ingresar(datos: Ingreso, request: Request, siguiente: str | None = None):
    if not origen_permitido(request):
        raise HTTPException(status_code=403, detail="No pudimos verificar el pedido. Recargá la página y probá de nuevo.")
    ip, navegador = ip_cliente(request), agente(request)
    try:
        usuario = await acceso.autenticar(datos.usuario, datos.password, ip)
    except acceso.Bloqueado:
        await auditoria.registrar("ingreso_bloqueado", usuario=datos.usuario, ip=ip, agente=navegador)
        return _bloqueo()
    if usuario is None:
        await auditoria.registrar("ingreso_fallido", usuario=datos.usuario, ip=ip, agente=navegador)
        raise HTTPException(status_code=401, detail="El usuario o la contraseña no son correctos.")

    # Si ya había una sesión en este navegador, se reemplaza (nunca se reutiliza un token).
    anterior = await acceso.sesion_valida(request.cookies.get(config.COOKIE_SESION))
    if anterior:
        await acceso.cerrar_sesion(anterior["_id"])
    token, _ = await acceso.crear_sesion(usuario, ip, navegador)
    await auditoria.registrar("ingreso", usuario=usuario, ip=ip, agente=navegador)
    respuesta = JSONResponse({"usuario": usuario["username"], "rol": acceso.rol_de(usuario),
                              "siguiente": destino_seguro(siguiente)})
    poner_cookie(respuesta, token)
    return respuesta


@router.post("/salir")
async def salir(request: Request, sesion: dict = Depends(requiere_csrf)):
    await acceso.cerrar_sesion(sesion["_id"])
    await auditoria.registrar("salida", usuario=sesion["usuario"], ip=ip_cliente(request), agente=agente(request))
    respuesta = JSONResponse({"ok": True})
    borrar_cookie(respuesta)
    return respuesta


@router.get("/sesion")
async def sesion_actual(sesion: dict = Depends(requiere_sesion)):
    usuario = sesion["usuario"]
    return {
        "usuario": usuario["username"],
        "rol": acceso.rol_de(usuario),
        "permisos": sorted(acceso.permisos_de(usuario)),
        "vence": sesion["expira"],
    }


@router.post("/cuenta/password")
async def cambiar_password(datos: CambioPassword, request: Request, sesion: dict = Depends(requiere_csrf)):
    ip, navegador = ip_cliente(request), agente(request)
    try:
        token, nueva_sesion, cerradas = await acceso.cambiar_password(sesion, datos.actual, datos.nueva, ip, navegador)
    except acceso.Bloqueado:
        return _bloqueo()
    except acceso.PasswordIncorrecta:
        await auditoria.registrar("password_fallida", usuario=sesion["usuario"], ip=ip, agente=navegador)
        raise HTTPException(status_code=400, detail={"campo": "actual", "mensaje": "La contraseña actual no es correcta."})
    except ValueError as error:
        raise HTTPException(status_code=422, detail={"campo": "nueva", "mensaje": str(error)})
    await auditoria.registrar("password_cambiada", usuario=sesion["usuario"], ip=ip, agente=navegador,
                              detalle={"sesiones_cerradas": cerradas})
    # La sesión se renovó: el navegador recibe la cookie nueva y su token CSRF.
    respuesta = JSONResponse({"ok": True, "sesiones_cerradas": cerradas, "csrf": nueva_sesion["csrf"]})
    poner_cookie(respuesta, token)
    return respuesta


@router.get("/cuenta/sesiones")
async def sesiones(sesion: dict = Depends(requiere_sesion)):
    return await acceso.listar_sesiones(sesion["usuario_id"], sesion["_id"])


@router.delete("/cuenta/sesiones/{sesion_id}")
async def cerrar_una(sesion_id: str, request: Request, sesion: dict = Depends(requiere_csrf)):
    if not await acceso.cerrar_sesion_ajena(sesion["usuario_id"], sesion_id, sesion["_id"]):
        raise HTTPException(status_code=404, detail="Esa sesión ya no está abierta.")
    await auditoria.registrar("sesion_cerrada", usuario=sesion["usuario"], ip=ip_cliente(request), agente=agente(request))
    return {"ok": True}


@router.post("/cuenta/sesiones/cerrar-otras")
async def cerrar_otras(request: Request, sesion: dict = Depends(requiere_csrf)):
    cerradas = await acceso.cerrar_otras(sesion["usuario_id"], sesion["_id"])
    if cerradas:
        await auditoria.registrar("sesiones_cerradas", usuario=sesion["usuario"], ip=ip_cliente(request),
                                  agente=agente(request), detalle={"cantidad": cerradas})
    return {"ok": True, "cerradas": cerradas}


@router.get("/cuenta/actividad")
async def mi_actividad(sesion: dict = Depends(requiere_sesion)):
    return await auditoria.recientes(usuario=sesion["usuario"]["username"], limite=20)


@router.get("/actividad")
async def actividad(sesion: dict = Depends(requiere_permiso("auditoria"))):
    """Actividad de todas las cuentas de la tienda (solo la dueña)."""
    return await auditoria.recientes(limite=50)


@router.get("/{resto:path}", include_in_schema=False)
async def no_existe(resto: str, sesion: dict = Depends(requiere_sesion)):
    # Rutas desconocidas: primero se exige sesión, así no se revela qué existe.
    raise HTTPException(status_code=404, detail="No existe.")
