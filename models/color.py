# models/color.py
"""Paleta de colores del panel (etapa D2).

La paleta es una ayuda para elegir: cada producto guarda su propia copia del
nombre y el código, así que cambiar o desactivar un color de la paleta no
cambia ningún producto ni pedido.
"""

from pydantic import BaseModel, ConfigDict, Field, field_validator

from models.producto import hex_valido, nombre_color


class ColorPaleta(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nombre: str = Field(max_length=200)
    hex: str = Field(max_length=20)

    @field_validator("nombre")
    @classmethod
    def _nombre(cls, valor: str) -> str:
        return nombre_color(valor)

    @field_validator("hex")
    @classmethod
    def _hex(cls, valor: str) -> str:
        return hex_valido(valor)
