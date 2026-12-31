"""Modelos de las cuentas del panel administrativo.

`Usuario` describe un documento de la colección `usuarios`. El campo `password`
guarda siempre el HASH (argon2), nunca la contraseña: el validador lo exige.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

# Roles del panel. Hoy hay una sola cuenta (dueña); "editor" queda preparado
# para sumar personas que administren contenido y productos más adelante.
Rol = Literal["duena", "editor"]

USUARIO_MINIMO = 4
USUARIO_MAXIMO = 50
PASSWORD_MINIMO = 12
PASSWORD_MAXIMO = 200   # límite alto: evita que alguien mande textos enormes a argon2


def problema_password(nueva: str, *, usuario: str | None = None) -> str | None:
    """Devuelve el motivo por el que una contraseña nueva no sirve, o None si sirve.
    Mismas reglas que herramientas/admin.py."""
    if len(nueva) < PASSWORD_MINIMO:
        return f"Usá al menos {PASSWORD_MINIMO} caracteres. Una frase de varias palabras funciona bien."
    if len(nueva) > PASSWORD_MAXIMO:
        return f"Usá como máximo {PASSWORD_MAXIMO} caracteres."
    if nueva.lower() == nueva or nueva.upper() == nueva or not any(c.isdigit() for c in nueva):
        return "Combiná mayúsculas, minúsculas y al menos un número."
    if usuario and usuario.lower() in nueva.lower():
        return "No incluyas tu nombre de usuario en la contraseña."
    return None


class Usuario(BaseModel):
    """Cuenta guardada en `usuarios`."""

    username: str = Field(min_length=USUARIO_MINIMO, max_length=USUARIO_MAXIMO,
                          pattern=r"^[A-Za-z0-9._-]+$")
    password: str                      # hash argon2, nunca texto plano
    rol: Rol = "duena"
    activo: bool = True
    tienda_id: str = Field(min_length=1, max_length=40)
    password_cambiada: datetime | None = None
    ultimo_ingreso: datetime | None = None

    @field_validator("password")
    @classmethod
    def es_hash(cls, valor: str) -> str:
        if not valor.startswith("$argon2"):
            raise ValueError("password debe ser un hash argon2, nunca la contraseña en texto plano")
        return valor


class Ingreso(BaseModel):
    """Lo que manda el formulario de ingreso al panel."""

    usuario: str = Field(min_length=1, max_length=USUARIO_MAXIMO)
    password: str = Field(min_length=1, max_length=PASSWORD_MAXIMO)

    @field_validator("usuario")
    @classmethod
    def sin_espacios(cls, valor: str) -> str:
        return valor.strip()


class CambioPassword(BaseModel):
    """Cambio de contraseña desde "Mi cuenta"."""

    actual: str = Field(min_length=1, max_length=PASSWORD_MAXIMO)
    nueva: str = Field(min_length=1, max_length=PASSWORD_MAXIMO)
    repetir: str = Field(min_length=1, max_length=PASSWORD_MAXIMO)

    @field_validator("nueva")
    @classmethod
    def segura(cls, valor: str) -> str:
        problema = problema_password(valor)
        if problema:
            raise ValueError(problema)
        return valor

    @model_validator(mode="after")
    def coinciden(self):
        if self.nueva != self.repetir:
            raise ValueError("Las contraseñas nuevas no coinciden.")
        if self.nueva == self.actual:
            raise ValueError("La contraseña nueva tiene que ser distinta de la actual.")
        return self
