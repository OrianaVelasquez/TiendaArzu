"""Lo que reciben las secciones de contenido del panel.

Categorías, Marca, Portada, Nosotros, Contacto y Testimonios. Todo es texto
simple: sin HTML (las plantillas lo escapan igual) y sin caracteres de
control. Las fotos llegan como el id de una foto de la biblioteca, o vacías
para volver a la foto original de la tienda.

Decisiones que estos modelos hacen cumplir:
- Categorías: las seis del modelo de productos, ni una más ni una menos (se
  ordenan y se ocultan, no se crean ni se borran).
- Envíos y pagos: se cambia el texto de cada línea; las líneas son fijas,
  porque cada una corresponde a algo que el checkout ofrece de verdad.
- Marca: lema, redes y canales de consulta. Nombre, logo y color no se editan.
"""

import re
import unicodedata
from urllib.parse import urlsplit

from bson import ObjectId
from pydantic import BaseModel, ConfigDict, EmailStr, Field, StrictBool, StrictInt, field_validator, model_validator

from models.producto import CATEGORIAS

LEMA_MAXIMO = 120
MAX_PARRAFOS = 8
MAX_DESTACADOS = 6
OPINION_MAXIMA = 280

# Redes que la tienda muestra (los íconos están en templates/partials/redes.html)
# y los dominios que se aceptan para cada una.
REDES = {
    "instagram": ("Instagram", ("instagram.com",)),
    "facebook": ("Facebook", ("facebook.com", "fb.com")),
    "tiktok": ("TikTok", ("tiktok.com",)),
}
# Una línea por cada forma de entrega y de pago que tiene el checkout.
ENVIOS = ("moto", "retiro", "envio")
PAGOS = ("transferencia",)


def texto(valor, *, campo: str, maximo: int, minimo: int = 1) -> str:
    """Una línea de texto: sin caracteres de control y con los espacios colapsados."""
    if valor is None:
        valor = ""
    if not isinstance(valor, str):
        raise ValueError(f"{campo}: tiene que ser texto.")
    limpio = "".join(" " if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") else c for c in valor)
    limpio = re.sub(r"\s+", " ", limpio).strip()
    if len(limpio) < minimo:
        raise ValueError(f"Completá {campo}." if minimo == 1 else f"{campo}: al menos {minimo} caracteres.")
    if len(limpio) > maximo:
        raise ValueError(f"{campo}: hasta {maximo} caracteres.")
    return limpio


def id_foto(valor) -> str | None:
    """Id de una foto de la biblioteca, o None para la foto original de la tienda."""
    if valor in (None, ""):
        return None
    if not isinstance(valor, str) or not ObjectId.is_valid(valor):
        raise ValueError("Una de las fotos no es válida. Elegila de nuevo.")
    return valor


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Seccion(_Base):
    """Toda sección se guarda con la versión que se estaba editando (para no pisar cambios ajenos)."""
    version: StrictInt = Field(ge=0)


# ----------------------------------------------------------------- Categorías
class Categoria(_Base):
    clave: str
    nombre: str
    bajada: str = ""
    foto: str | None = None
    visible: StrictBool

    @field_validator("clave")
    @classmethod
    def _clave(cls, valor: str) -> str:
        if valor not in CATEGORIAS:
            raise ValueError("Esa categoría no existe en la tienda.")
        return valor

    @field_validator("nombre")
    @classmethod
    def _nombre(cls, valor) -> str:
        return texto(valor, campo="el nombre de la categoría", maximo=30)

    @field_validator("bajada")
    @classmethod
    def _bajada(cls, valor) -> str:
        return texto(valor, campo="la bajada", maximo=80, minimo=0)

    @field_validator("foto")
    @classmethod
    def _foto(cls, valor):
        return id_foto(valor)


class CategoriasDatos(_Seccion):
    categorias: list[Categoria]

    @model_validator(mode="after")
    def _las_seis(self):
        claves = [c.clave for c in self.categorias]
        if sorted(claves) != sorted(CATEGORIAS):
            raise ValueError("Tienen que estar las seis categorías, una sola vez cada una.")
        if not any(c.visible for c in self.categorias):
            raise ValueError("Dejá al menos una categoría visible en la tienda.")
        return self


# ---------------------------------------------------------------------- Marca
class Redes(_Base):
    instagram: str = ""
    facebook: str = ""
    tiktok: str = ""

    @field_validator("instagram", "facebook", "tiktok")
    @classmethod
    def _url(cls, valor, info) -> str:
        valor = (valor or "").strip()
        if not valor:
            return ""
        nombre, dominios = REDES[info.field_name]
        if len(valor) > 200 or any(c.isspace() for c in valor):
            raise ValueError(f"El enlace de {nombre} no es válido.")
        partes = urlsplit(valor)
        host = (partes.hostname or "").lower()
        if partes.scheme != "https" or not any(host == d or host.endswith("." + d) for d in dominios):
            raise ValueError(f"El enlace de {nombre} tiene que empezar con https:// y ser de {dominios[0]}.")
        return valor


class MarcaDatos(_Seccion):
    lema: str
    redes: Redes
    whatsapp: str = ""
    correo_consultas: EmailStr | None = None

    @field_validator("lema")
    @classmethod
    def _lema(cls, valor) -> str:
        return texto(valor, campo="el lema", maximo=LEMA_MAXIMO)

    @field_validator("whatsapp")
    @classmethod
    def _whatsapp(cls, valor) -> str:
        digitos = re.sub(r"[\s\-().+]", "", valor or "")
        if not digitos:
            return ""
        if not digitos.isdigit() or not 10 <= len(digitos) <= 15:
            raise ValueError("El WhatsApp va con código de país y de área, solo números: por ejemplo 5493511234567.")
        return digitos

    @field_validator("correo_consultas", mode="before")
    @classmethod
    def _correo_vacio(cls, valor):
        return None if valor in (None, "") or (isinstance(valor, str) and not valor.strip()) else valor.strip()

    @field_validator("correo_consultas")
    @classmethod
    def _correo(cls, valor):
        return valor.lower() if valor else None


# -------------------------------------------------------------------- Portada
class PortadaDatos(_Seccion):
    bajada: str
    fotos: list[str | None] = Field(min_length=3, max_length=3)
    elegidos_titulo: str
    elegidos_bajada: str = ""
    destacados: list[str] = Field(default_factory=list, max_length=MAX_DESTACADOS)

    @field_validator("bajada")
    @classmethod
    def _bajada(cls, valor) -> str:
        return texto(valor, campo="la bajada de la portada", maximo=400)

    @field_validator("fotos")
    @classmethod
    def _fotos(cls, valor):
        return [id_foto(v) for v in valor]

    @field_validator("elegidos_titulo")
    @classmethod
    def _titulo(cls, valor) -> str:
        return texto(valor, campo="el título de los elegidos", maximo=60)

    @field_validator("elegidos_bajada")
    @classmethod
    def _bajada_elegidos(cls, valor) -> str:
        return texto(valor, campo="la bajada de los elegidos", maximo=200, minimo=0)

    @field_validator("destacados")
    @classmethod
    def _destacados(cls, valor):
        if any(not isinstance(v, str) or not ObjectId.is_valid(v) for v in valor):
            raise ValueError("Uno de los productos elegidos no es válido.")
        if len(set(valor)) != len(valor):
            raise ValueError("Un producto está elegido dos veces.")
        return valor


# ------------------------------------------------------------------- Nosotros
class NosotrosDatos(_Seccion):
    titulo: str
    firma: str = ""
    parrafos: list[str] = Field(min_length=1, max_length=MAX_PARRAFOS)
    cierre: str = ""
    foto: str | None = None

    @field_validator("titulo")
    @classmethod
    def _titulo(cls, valor) -> str:
        return texto(valor, campo="el título", maximo=60)

    @field_validator("firma")
    @classmethod
    def _firma(cls, valor) -> str:
        return texto(valor, campo="la frase manuscrita", maximo=60, minimo=0)

    @field_validator("parrafos")
    @classmethod
    def _parrafos(cls, valor):
        limpios = [texto(p, campo="cada párrafo", maximo=800, minimo=0) for p in valor]
        limpios = [p for p in limpios if p]
        if not limpios:
            raise ValueError("Escribí al menos un párrafo.")
        return limpios

    @field_validator("cierre")
    @classmethod
    def _cierre(cls, valor) -> str:
        return texto(valor, campo="el cierre", maximo=300, minimo=0)

    @field_validator("foto")
    @classmethod
    def _foto(cls, valor):
        return id_foto(valor)


# ------------------------------------------------------------------- Contacto
class Envios(_Base):
    moto: str
    retiro: str
    envio: str

    @field_validator("moto", "retiro", "envio")
    @classmethod
    def _linea(cls, valor) -> str:
        return texto(valor, campo="cada forma de entrega", maximo=60)


class Pagos(_Base):
    transferencia: str

    @field_validator("transferencia")
    @classmethod
    def _linea(cls, valor) -> str:
        return texto(valor, campo="la forma de pago", maximo=60)


class ContactoDatos(_Seccion):
    titulo: str
    bajada: str
    foto: str | None = None
    leyenda: str = ""
    envios: Envios
    pagos: Pagos

    @field_validator("titulo")
    @classmethod
    def _titulo(cls, valor) -> str:
        return texto(valor, campo="el título", maximo=60)

    @field_validator("bajada")
    @classmethod
    def _bajada(cls, valor) -> str:
        return texto(valor, campo="la bajada", maximo=300)

    @field_validator("leyenda")
    @classmethod
    def _leyenda(cls, valor) -> str:
        return texto(valor, campo="la leyenda de la foto", maximo=80, minimo=0)

    @field_validator("foto")
    @classmethod
    def _foto(cls, valor):
        return id_foto(valor)


class VersionPortada(_Base):
    """Publicar o descartar el borrador de la portada: la versión que se está viendo."""
    version: StrictInt = Field(ge=1)


# ---------------------------------------------------------------- Testimonios
class Testimonio(_Base):
    nombre: str
    opinion: str
    puntaje: StrictInt = Field(ge=1, le=5)
    fecha: str = ""
    permiso: StrictBool
    activo: StrictBool

    @field_validator("nombre")
    @classmethod
    def _nombre(cls, valor) -> str:
        return texto(valor, campo="el nombre", maximo=60)

    @field_validator("opinion")
    @classmethod
    def _opinion(cls, valor) -> str:
        return texto(valor, campo="la opinión", maximo=OPINION_MAXIMA, minimo=3)

    @field_validator("fecha")
    @classmethod
    def _fecha(cls, valor) -> str:
        return texto(valor, campo="la fecha", maximo=30, minimo=0)

    @model_validator(mode="after")
    def _con_permiso(self):
        if self.activo and not self.permiso:
            raise ValueError("Para mostrarla en la tienda, marcá que la persona dio permiso para publicarla.")
        return self


class TestimonioCambios(Testimonio):
    version: StrictInt = Field(ge=1)
