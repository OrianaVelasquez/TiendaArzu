from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordRequestForm
from security import crear_token
from servicios import acceso, auditoria

# ---------------------------- Busca el usuario en Mongo --------------------
# Login con token (lo usa /docs). Comparte con el panel el límite de intentos
# y el registro de actividad: así no sirve para probar contraseñas sin freno.
router = APIRouter(prefix="/auth", tags=["auth"])

@router.post("/login")
async def login(form: Annotated[OAuth2PasswordRequestForm, Depends()], request: Request):
    ip = request.client.host if request.client else "desconocida"
    agente = request.headers.get("user-agent", "")
    try:
        usuario = await acceso.autenticar(form.username, form.password, ip)
    except acceso.Bloqueado:
        await auditoria.registrar("ingreso_bloqueado", usuario=form.username, ip=ip, agente=agente, origen="api")
        raise HTTPException(status_code=429, detail="Demasiados intentos. Esperá unos minutos y volvé a probar.")
    #hay 2 formas de fallar:
    #1) usuario no existe o 2) contraseña no coincide
    if usuario is None:
        await auditoria.registrar("ingreso_fallido", usuario=form.username, ip=ip, agente=agente, origen="api")
        raise HTTPException(status_code=401, detail="Usuario o contraseña incorrectos")
    await auditoria.registrar("ingreso", usuario=usuario, ip=ip, agente=agente, origen="api")
    return {"access_token": crear_token(usuario["username"]), "token_type": "bearer"}
