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

def crear_token(username: str) -> str: #pulsera de entrada
    expira = datetime.now(timezone.utc) + timedelta(minutes=60) #caclula hora de vencimiento
    # iat: cuándo se emitió. Permite invalidar tokens viejos si cambia la contraseña.
    datos = {"sub": username, "exp": expira, "iat": int(datetime.now(timezone.utc).timestamp())}
    return jwt.encode(datos, SECRET_KEY, algorithm=ALGORITHM) #lo firma


def usuario_con_permiso(permiso: str):
    """Dependencia para la API con token: exige una cuenta real, activa y con permiso.

    get_current_user solo verifica la firma y el vencimiento del token. Esta,
    además, busca la cuenta en esta tienda, rechaza cuentas desactivadas y
    tokens emitidos antes del último cambio de contraseña (401), y exige el
    permiso pedido (403). Devuelve el documento del usuario.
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
        cambiada = usuario.get("password_cambiada")
        if cambiada is not None:
            if cambiada.tzinfo is None:
                cambiada = cambiada.replace(tzinfo=timezone.utc)
            # iat tiene precisión de segundos: un cambio dentro del mismo segundo cuenta como anterior
            if cambiada.timestamp() >= emitido + 1:
                raise error
        if permiso not in acceso.permisos_de(usuario):
            raise HTTPException(status_code=403, detail="Tu cuenta no tiene permiso para esto.")
        return usuario
    return dependencia
