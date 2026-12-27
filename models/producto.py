# models/producto.py
"""Qué se acepta al crear o editar un producto (API con token y panel).

Reglas que no dependen de la base: largos, formatos y valores permitidos.
Lo que sí depende de la base (que las fotos existan, que nadie haya cambiado
el producto mientras tanto) lo controla servicios.productos.

- `fotos` es de solo lectura: la arma el servidor a partir de `imagenes`
  (ids de la biblioteca) y de las fotos anteriores de /static/fotos/.
- El stock solo se carga al crear. Después se cambia con una operación
  aparte (CambioStock), así editar otros datos nunca lo pisa.
"""

import re
import unicodedata
from typing import Literal

from bson import ObjectId
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Las seis categorías de la tienda (las mismas claves que usa el menú).
CATEGORIAS = {
    "aros": "Aros",
    "pulseras": "Pulseras",
    "collares": "Collares",
    "anillos": "Anillos",
    "tobilleras": "Tobilleras",
    "gargantillas": "Gargantillas",
}
_SINGULAR = {"aro": "aros", "pulsera": "pulseras", "collar": "collares", "anillo": "anillos",
             "tobillera": "tobilleras", "gargantilla": "gargantillas"}

NOMBRE_MAXIMO = 80
TIPO_MAXIMO = 40
DESCRIPCION_MAXIMA = 1000
MAX_COLORES = 12
MAX_IMAGENES = 8
PRECIO_MAXIMO = 10_000_000
STOCK_MAXIMO = 100_000

_HEX = re.compile(r"^#(?:[0-9a-f]{3}|[0-9a-f]{6})$")


def singular(categoria: str) -> str:
    """"collares" → "collar" (como guardaban la categoría los productos anteriores al panel)."""
    return next(s for s, p in _SINGULAR.items() if p == categoria)


def categoria_canonica(texto: str | None) -> str | None:
    """«Collar», «collares», «COLLARES» → "collares". None si no es una de las seis."""
    t = unicodedata.normalize("NFD", str(texto or "").strip().lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    if t in CATEGORIAS:
        return t
    return _SINGULAR.get(t)


def _texto_en_linea(valor: str) -> str:
    """Sin caracteres de control y con los espacios colapsados."""
    texto = unicodedata.normalize("NFC", valor)
    texto = "".join(c if unicodedata.category(c)[0] != "C" else " " for c in texto)
    return re.sub(r"\s+", " ", texto).strip()


def _texto_largo(valor: str) -> str:
    """Como _texto_en_linea, pero respeta los saltos de línea (máximo una línea vacía seguida)."""
    texto = unicodedata.normalize("NFC", valor).replace("\r\n", "\n").replace("\r", "\n")
    lineas = []
    for linea in texto.split("\n"):
        linea = "".join(c if unicodedata.category(c)[0] != "C" else " " for c in linea)
        lineas.append(re.sub(r"[ \t\u00a0]+", " ", linea).strip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lineas)).strip()


class _Producto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nombre: str = Field(max_length=200)
    categoria: str = Field(max_length=40)
    tipo: str | None = Field(default=None, max_length=200)
    precio: float = Field(gt=0, le=PRECIO_MAXIMO, allow_inf_nan=False)
    colores: list[str] = Field(default_factory=list, max_length=MAX_COLORES)
    descripcion: str | None = Field(default=None, max_length=4000)
    imagenes: list[str] = Field(default_factory=list, max_length=MAX_IMAGENES)

    @model_validator(mode="before")
    @classmethod
    def _campos_de_solo_lectura(cls, datos):
        if isinstance(datos, dict) and "fotos" in datos:
            raise ValueError("«fotos» es de solo lectura: asigná las fotos con «imagenes», "
                             "una lista de ids de la biblioteca de imágenes.")
        return datos

    @field_validator("nombre")
    @classmethod
    def _nombre(cls, valor: str) -> str:
        valor = _texto_en_linea(valor)
        if len(valor) < 2:
            raise ValueError("Escribí el nombre del producto.")
        if len(valor) > NOMBRE_MAXIMO:
            raise ValueError(f"El nombre puede tener hasta {NOMBRE_MAXIMO} caracteres.")
        return valor

    @field_validator("categoria")
    @classmethod
    def _categoria(cls, valor: str) -> str:
        canonica = categoria_canonica(valor)
        if canonica is None:
            raise ValueError("Elegí una categoría: " + ", ".join(n.lower() for n in CATEGORIAS.values()) + ".")
        return canonica

    @field_validator("tipo")
    @classmethod
    def _tipo(cls, valor: str | None) -> str | None:
        valor = _texto_en_linea(valor or "")
        if len(valor) > TIPO_MAXIMO:
            raise ValueError(f"El tipo puede tener hasta {TIPO_MAXIMO} caracteres.")
        return valor or None

    @field_validator("precio")
    @classmethod
    def _precio(cls, valor: float) -> float:
        return round(valor, 2)

    @field_validator("colores")
    @classmethod
    def _colores(cls, valores: list[str]) -> list[str]:
        limpios = []
        for valor in valores:
            color = str(valor).strip().lower()
            if not _HEX.fullmatch(color):
                raise ValueError("Cada color tiene que ser un código como #d4af37.")
            if color not in limpios:
                limpios.append(color)
        return limpios

    @field_validator("descripcion")
    @classmethod
    def _descripcion(cls, valor: str | None) -> str | None:
        valor = _texto_largo(valor or "")
        if len(valor) > DESCRIPCION_MAXIMA:
            raise ValueError(f"La descripción puede tener hasta {DESCRIPCION_MAXIMA} caracteres.")
        return valor or None

    @field_validator("imagenes")
    @classmethod
    def _imagenes(cls, valores: list[str]) -> list[str]:
        limpios = []
        for valor in valores:
            if not isinstance(valor, str) or not ObjectId.is_valid(valor):
                raise ValueError("Una de las fotos no es válida: elegila de nuevo desde la biblioteca.")
            if valor not in limpios:
                limpios.append(valor)
        return limpios


class Producto(_Producto):
    """Producto nuevo. Sin estado, la API lo publica (como hasta ahora)."""
    stock: int = Field(default=0, ge=0, le=STOCK_MAXIMO)
    estado: Literal["publicado", "borrador"] = "publicado"


# Nombre más claro para el código nuevo; Producto se conserva por compatibilidad.
ProductoNuevo = Producto


class ProductoCambios(_Producto):
    """Edición de un producto existente: todo menos el stock y el estado.

    version: la que se vio al abrir el formulario. Si otra persona guardó
    entretanto, se rechaza en vez de pisar sus cambios. La API puede omitirla.
    fotos_anteriores: solo el panel. Las fotos de /static/fotos/ que se
    conservan (no se pueden agregar nuevas: solo quitar).
    """
    version: int | None = Field(default=None, ge=0)
    fotos_anteriores: list[str] | None = Field(default=None, max_length=20)

    @model_validator(mode="before")
    @classmethod
    def _sin_stock(cls, datos):
        if isinstance(datos, dict) and ("stock" in datos or "estado" in datos):
            raise ValueError("El stock y el estado no se cambian al editar: el stock tiene su propia operación "
                             "(PATCH /productos/{id}/stock) y el estado se cambia desde el panel.")
        return datos


class CambioStock(BaseModel):
    """`anterior` es el stock que se vio: si entretanto entró una venta, se rechaza."""
    model_config = ConfigDict(extra="forbid")
    anterior: int = Field(ge=0, le=STOCK_MAXIMO)
    nuevo: int = Field(ge=0, le=STOCK_MAXIMO)
