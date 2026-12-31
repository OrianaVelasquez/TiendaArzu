"""Dependencias de seguridad del panel: sesión, CSRF, origen y permisos."""

import secrets
from urllib.parse import urlparse

from fastapi import Depends, HTTPException, Request, Response

import config
from servicios import acceso

METODOS_SEGUROS = {"GET", "HEAD", "OPTIONS"}


def ip_cliente(request: Request) -> str:
    # Detrás del proxy del hosting, uvicorn --proxy-headers deja acá la IP real.
    return request.client.host if request.client else "desconocida"


def agente(request: Request) -> str:
    return request.headers.get("user-agent", "")[:200]


def origen_permitido(request: Request) -> bool:
    """El pedido viene de una página de este mismo sitio.

    Los navegadores mandan Origin (o al menos Referer) en los POST. Si viene y es
    de otro sitio, se rechaza. Si no viene ninguno (clientes que no son un
    navegador), deciden la cookie SameSite=Strict y el token CSRF."""
    host = request.headers.get("host", "")
    for cabecera in ("origin", "referer"):
        valor = request.headers.get(cabecera)
        if valor:
            return valor != "null" and urlparse(valor).netloc == host
    return True


def poner_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        config.COOKIE_SESION, token,
        max_age=config.SESION_HORAS * 3600,
        httponly=True,                 # JavaScript no la puede leer
        secure=config.COOKIE_SEGURA,   # solo viaja por HTTPS
        samesite="strict",             # no viaja en pedidos que vienen de otros sitios
        path="/admin",                 # la tienda pública nunca la recibe
    )


def borrar_cookie(response: Response) -> None:
    response.delete_cookie(config.COOKIE_SESION, path="/admin",
                           secure=config.COOKIE_SEGURA, httponly=True, samesite="strict")


async def sesion_opcional(request: Request) -> dict | None:
    return await acceso.sesion_valida(request.cookies.get(config.COOKIE_SESION))


async def requiere_sesion(request: Request) -> dict:
    sesion = await sesion_opcional(request)
    if sesion is None:
        raise HTTPException(status_code=401, detail="Tu sesión venció. Ingresá de nuevo.")
    request.state.sesion = sesion
    return sesion


async def requiere_csrf(request: Request, sesion: dict = Depends(requiere_sesion)) -> dict:
    """Para todo lo que modifica algo: mismo origen + token CSRF de la sesión."""
    if request.method in METODOS_SEGUROS:
        return sesion
    enviado = request.headers.get("x-csrf-token", "")
    if not origen_permitido(request) or not secrets.compare_digest(enviado, sesion["csrf"]):
        raise HTTPException(status_code=403, detail="No pudimos verificar el pedido. Recargá la página y probá de nuevo.")
    return sesion


def requiere_permiso(permiso: str):
    async def dependencia(sesion: dict = Depends(requiere_csrf)) -> dict:
        if permiso not in acceso.permisos_de(sesion["usuario"]):
            raise HTTPException(status_code=403, detail="Tu cuenta no tiene permiso para esta sección.")
        return sesion
    return dependencia


def destino_seguro(siguiente: str | None) -> str:
    """Adónde volver después de ingresar: solo rutas del panel (evita redirecciones a otros sitios)."""
    if (siguiente and len(siguiente) <= 200 and siguiente.isprintable() and " " not in siguiente
            and (siguiente == "/admin" or siguiente.startswith(("/admin/", "/admin?")))
            and "\\" not in siguiente and "://" not in siguiente
            and not siguiente.startswith("/admin/ingresar")):
        return siguiente
    return "/admin"
