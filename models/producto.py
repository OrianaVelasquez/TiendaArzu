# models/producto.py
from pydantic import BaseModel, Field
#- BaseModel: permite crear modelos que definen cómo deben estar estructurados nuestros datos.
# - Field: permite agregar reglas y validaciones a los campos.

class Producto(BaseModel):
    nombre: str
    categoria: str              # "collares"
    tipo: str | None = None     # "chokers"  - el None = none es que el campo puede tener valor o no
    precio: float = Field(gt=0) # mayor que cero
    colores: list[str] = []     # ["#d4af37", "#c0c0c0"]
    fotos: list[str] = []       # links de las imágenes
    stock: int = 0