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
    datos = {"sub": username, "exp": expira} #arma los datos
    return jwt.encode(datos, SECRET_KEY, algorithm=ALGORITHM) #lo firma