# models/producto.py
"""Qué se acepta al crear o editar un producto (API con token y panel).

Reglas que no dependen de la base: largos, formatos y valores permitidos.
Lo que sí depende de la base (que las fotos existan, que nadie haya cambiado
el producto mientras tanto) lo controla servicios.productos.

- `fotos` es de solo lectura: la arma el servidor a partir de `imagenes`
  (ids de la biblioteca) y de las fotos anteriores de /static/fotos/.
- El stock solo se carga al crear. Después se cambia con una operación
  aparte (CambioStock), así editar otros datos nunca lo pisa.
- Variantes por color (etapa D2): cada color tiene un id permanente, nombre,
  código y su propio stock. Editar un color (nombre, código, habilitado,
  orden) nunca toca su stock: el stock se cambia con CambioStockColores.
  Los productos nuevos con colores siempre usan variantes; los anteriores
  con «colores» y un solo stock siguen funcionando hasta que se separen.
"""

import re
import secrets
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

NOMBRE_COLOR_MAXIMO = 30

_HEX = re.compile(r"^#(?:[0-9a-f]{3}|[0-9a-f]{6})$")
ID_VARIANTE = re.compile(r"^v[0-9a-f]{8}$")


def nuevo_id_variante() -> str:
    """Id permanente de un color: no cambia aunque cambien su nombre o su código."""
    return "v" + secrets.token_hex(4)


def hex_valido(valor) -> str:
    color = str(valor or "").strip().lower()
    if not _HEX.fullmatch(color):
        raise ValueError("Cada color tiene que ser un código como #d4af37.")
    return color


def nombre_color(valor) -> str:
    texto = _texto_en_linea(str(valor or ""))
    if not texto:
        raise ValueError("Escribí el nombre del color.")
    if len(texto) > NOMBRE_COLOR_MAXIMO:
        raise ValueError(f"El nombre del color puede tener hasta {NOMBRE_COLOR_MAXIMO} caracteres.")
    return texto


def clave_color(nombre: str) -> str:
    """«Rosa», «rosa» y «Rosá» son el mismo nombre de color."""
    t = unicodedata.normalize("NFD", nombre.strip().casefold())
    return re.sub(r"\s+", " ", "".join(c for c in t if unicodedata.category(c) != "Mn"))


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


def _sin_repetir(variantes: list) -> list:
    if len(variantes) > MAX_COLORES:
        raise ValueError(f"Un producto puede tener hasta {MAX_COLORES} colores.")
    vistas = set()
    for v in variantes:
        clave = clave_color(v.nombre)
        if clave in vistas:
            raise ValueError(f"El color «{v.nombre}» está repetido: cada color necesita un nombre distinto.")
        vistas.add(clave)
    return variantes


class _Color(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nombre: str = Field(max_length=200)
    hex: str = Field(max_length=20)
    activa: bool = True
    # Guardar también el color en la paleta (si no hay otro con ese nombre)
    a_paleta: bool = False

    @field_validator("nombre")
    @classmethod
    def _nombre(cls, valor: str) -> str:
        return nombre_color(valor)

    @field_validator("hex")
    @classmethod
    def _hex(cls, valor: str) -> str:
        return hex_valido(valor)


class VarianteNueva(_Color):
    """Un color con su stock (al crear un producto o al separar el stock compartido)."""
    stock: int = Field(default=0, ge=0, le=STOCK_MAXIMO)


class VarianteEditada(_Color):
    """Un color al editar el producto. Sin stock: el de los colores existentes se cambia aparte.

    id: el de un color existente, o vacío para uno nuevo.
    stock_inicial: solo para colores nuevos.
    """
    id: str | None = Field(default=None, max_length=20)
    stock_inicial: int | None = Field(default=None, ge=0, le=STOCK_MAXIMO)

    @model_validator(mode="before")
    @classmethod
    def _sin_stock(cls, datos):
        if isinstance(datos, dict) and "stock" in datos:
            raise ValueError("El stock de cada color se cambia aparte (PATCH /productos/{id}/stock con «colores»); "
                             "para un color nuevo usá «stock_inicial».")
        return datos

    @field_validator("id")
    @classmethod
    def _id(cls, valor: str | None) -> str | None:
        if valor in (None, ""):
            return None
        if not ID_VARIANTE.fullmatch(valor):
            raise ValueError("Uno de los colores no es válido: recargá la página.")
        return valor

    @model_validator(mode="after")
    def _stock_solo_nuevos(self):
        if self.id is not None and self.stock_inicial is not None:
            raise ValueError("El stock de un color que ya existe se cambia aparte, no al editar.")
        return self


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
    def _colores(cls, valores: list[str] | None) -> list[str] | None:
        if valores is None:
            return None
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
    """Producto nuevo. Sin estado, la API lo publica (como hasta ahora).

    Sin colores: `stock`. Con colores: `variantes`, cada una con su stock (el
    total lo calcula el servidor). Los colores compartidos (`colores` con un
    solo stock) quedan solo para los productos anteriores.
    """
    stock: int = Field(default=0, ge=0, le=STOCK_MAXIMO)
    estado: Literal["publicado", "borrador"] = "publicado"
    variantes: list[VarianteNueva] = Field(default_factory=list, max_length=MAX_COLORES)

    @model_validator(mode="before")
    @classmethod
    def _stock_por_color(cls, datos):
        if isinstance(datos, dict) and datos.get("variantes") and "stock" in datos:
            raise ValueError("Con colores, el stock se indica en cada color: el total lo calcula la tienda.")
        return datos

    @field_validator("variantes")
    @classmethod
    def _variantes(cls, valores: list[VarianteNueva]) -> list[VarianteNueva]:
        return _sin_repetir(valores)

    @model_validator(mode="after")
    def _sin_colores_compartidos(self):
        if self.colores:
            raise ValueError("Los colores nuevos tienen su propio stock: mandalos en «variantes» "
                             "(nombre, código y stock de cada color), no en «colores».")
        return self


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
    # None = no se tocan. `colores`: solo productos anteriores (y solo para quitar).
    colores: list[str] | None = Field(default=None, max_length=MAX_COLORES)
    variantes: list[VarianteEditada] | None = Field(default=None, max_length=MAX_COLORES)

    @field_validator("variantes")
    @classmethod
    def _variantes(cls, valores: list[VarianteEditada] | None) -> list[VarianteEditada] | None:
        if valores is None:
            return None
        ids = [v.id for v in valores if v.id]
        if len(ids) != len(set(ids)):
            raise ValueError("Un color aparece dos veces: recargá la página.")
        return _sin_repetir(valores)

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


class CambioStockColor(CambioStock):
    id: str = Field(max_length=20)

    @field_validator("id")
    @classmethod
    def _id(cls, valor: str) -> str:
        if not ID_VARIANTE.fullmatch(valor):
            raise ValueError("Uno de los colores no es válido: recargá la página.")
        return valor


class CambioStockColores(BaseModel):
    """Stock de varios colores a la vez: se aplica todo junto o nada."""
    model_config = ConfigDict(extra="forbid")
    colores: list[CambioStockColor] = Field(min_length=1, max_length=MAX_COLORES)

    @field_validator("colores")
    @classmethod
    def _uno_por_color(cls, valores: list[CambioStockColor]) -> list[CambioStockColor]:
        if len({v.id for v in valores}) != len(valores):
            raise ValueError("Un color aparece dos veces.")
        return valores


class SepararStock(BaseModel):
    """Pasar un producto con un solo stock a stock por color.

    `anterior`: el stock que se vio. La suma de los colores tiene que ser
    exactamente ese número: no se crean ni se pierden unidades.
    """
    model_config = ConfigDict(extra="forbid")
    anterior: int = Field(ge=0, le=STOCK_MAXIMO)
    variantes: list[VarianteNueva] = Field(min_length=1, max_length=MAX_COLORES)

    @field_validator("variantes")
    @classmethod
    def _variantes(cls, valores: list[VarianteNueva]) -> list[VarianteNueva]:
        return _sin_repetir(valores)

    @model_validator(mode="after")
    def _suma_exacta(self):
        suma = sum(v.stock for v in self.variantes)
        if suma != self.anterior:
            raise ValueError(f"El reparto tiene que sumar exactamente {self.anterior} "
                             f"{'unidad' if self.anterior == 1 else 'unidades'}: ahora suma {suma}.")
        return self
