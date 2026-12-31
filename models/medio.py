"""Datos que recibe la API del panel para las imágenes (etapa C).

Las fotos en sí no pasan por un modelo: llegan como cuerpo crudo del pedido
y las valida servicios.imagenes por su contenido.
"""

from pydantic import BaseModel, ConfigDict, Field


class TextoAlternativo(BaseModel):
    """Lo que recibe POST /admin/api/medios/{id}/alt. Vacío = sin texto alternativo."""

    model_config = ConfigDict(extra="forbid")

    alt: str = Field(max_length=250)
