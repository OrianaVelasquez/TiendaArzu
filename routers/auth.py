from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import OAuth2PasswordRequestForm
from database import db
from security import verificar, crear_token

# ---------------------------- Busca el usuario en Mongo --------------------
router = APIRouter(prefix="/auth", tags=["auth"])

@router.post("/login")
async def login(form: Annotated[OAuth2PasswordRequestForm, Depends()]):
    usuario = await db.usuarios.find_one({"username": form.username})   # 1. el usuario que escribieron
    if usuario is None or not verificar(form.password, usuario["password"]):  # 2. el campo con el hash
    #hay 2 formas de fallar:
    #1) usuario no existe o 2) contraseña no coincide
        raise HTTPException(status_code=401, detail="Usuario o contraseña incorrectos")
    return {"access_token": crear_token(form.username), "token_type": "bearer"}