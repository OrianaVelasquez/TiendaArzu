from pwdlib import PasswordHash #pwdlib convierte las contraseñas en hashes
import os #var entorno como clave secreta
import jwt #crea y firma token
from datetime import datetime, timedelta, timezone #calculan cuando vence el token
from dotenv import load_dotenv
from typing import Annotated
from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer
from jwt.exceptions import InvalidTokenError

#-------------------------------- Caja de herramientas --------------------------
password_hash = PasswordHash.recommended() #crea herramienta que sabe hashear
load_dotenv()
SECRET_KEY = os.environ["SECRET_KEY"]
ALGORITHM = "HS256" #firma el token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login")

async def get_current_user(token: Annotated[str, Depends(oauth2_scheme)]):
    error = HTTPException(status_code=401, detail="Token inválido o vencido")
    try:
        datos = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        #jwt.decode hace 2 controles
        # La forma coincida con la secret_key y q el token no haya vencido
    except InvalidTokenError:
        raise error
    username = datos.get("sub") #sub es el dato q guarde en crear token
    if username is None:
        raise error
    return username


def hashear(password: str) -> str: #recibe contraseña en texto y devuelve texto ilegible
    return password_hash.hash(password)

def verificar(password: str, hash_guardado: str) -> bool: #recibe lo q escribió la persona y devuelve true o false
    return password_hash.verify(password, hash_guardado)

TOKEN_MINUTOS = 60


def vencimiento_token() -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=TOKEN_MINUTOS)


def crear_token(username: str, sid: str | None = None, expira: datetime | None = None) -> str: #pulsera de entrada
    expira = expira or vencimiento_token() #caclula hora de vencimiento
    # iat: cuándo se emitió. Permite invalidar tokens viejos si cambia la contraseña.
    datos = {"sub": username, "exp": expira, "iat": int(datetime.now(timezone.utc).timestamp())}
    if sid is not None:
        # sid: la sesión registrada de este token (servicios/acceso.crear_sesion_api).
        datos["sid"] = sid
    return jwt.encode(datos, SECRET_KEY, algorithm=ALGORITHM) #lo firma


def _emitido_antes(momento: datetime | None, emitido: float) -> bool:
    """¿El token (iat, en segundos) se emitió antes de `momento`?"""
    if momento is None:
        return False
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=timezone.utc)
    # iat tiene precisión de segundos: un corte dentro del mismo segundo cuenta como anterior
    return momento.timestamp() >= emitido + 1


def usuario_con_permiso(permiso: str):
    """Dependencia para la API con token: exige una cuenta real, activa y con permiso.

    get_current_user solo verifica la firma y el vencimiento del token. Esta,
    además, busca la cuenta en esta tienda, rechaza cuentas desactivadas,
    tokens emitidos antes del último cambio de contraseña y tokens cuya sesión
    se cerró (401), y exige el permiso pedido (403). Devuelve el documento del usuario.

    Un token con "sid" vale mientras su sesión registrada exista. Los emitidos
    antes del registro (sin "sid", vencen solos en TOKEN_MINUTOS) se aceptan
    hasta que la cuenta cierre sus otras sesiones (tokens_desde).
    """
    async def dependencia(token: Annotated[str, Depends(oauth2_scheme)]) -> dict:
        from servicios import acceso   # import tardío: acceso importa este módulo
        error = HTTPException(status_code=401, detail="Token inválido o vencido",
                              headers={"WWW-Authenticate": "Bearer"})
        try:
            datos = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        except InvalidTokenError:
            raise error
        username, emitido = datos.get("sub"), datos.get("iat")
        if not isinstance(username, str) or not isinstance(emitido, (int, float)):
            raise error
        usuario = await acceso.buscar_usuario(username)
        if usuario is None or usuario.get("activo", True) is False:
            raise error
        if _emitido_antes(usuario.get("password_cambiada"), emitido):
            raise error
        sid = datos.get("sid")
        if sid is not None:
            if not await acceso.sesion_api_vigente(sid, usuario["_id"]):
                raise error
        elif _emitido_antes(usuario.get("tokens_desde"), emitido):
            raise error
        if permiso not in acceso.permisos_de(usuario):
            raise HTTPException(status_code=403, detail="Tu cuenta no tiene permiso para esto.")
        return usuario
    return dependencia
