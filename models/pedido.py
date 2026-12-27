import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StrictInt, field_validator, model_validator

# Estados de un pedido (ver docs/pedidos.md para las transiciones permitidas)
EstadoPedido = Literal[
    "pendiente_pago",
    "pagado",
    "preparando",
    "despachado",
    "entregado",
    "cancelado",
    "vencido",
]


class ItemPedido(BaseModel):
    producto_id: str
    cantidad: int = Field(gt=0)
    color: str | None = Field(default=None, max_length=30)
    # Etapa D2: el color con stock propio que se eligió (id permanente del color)
    variante_id: str | None = Field(default=None, max_length=20)

    @field_validator("variante_id")
    @classmethod
    def variante_valida(cls, valor: str | None) -> str | None:
        if valor in (None, ""):
            return None
        if not re.fullmatch(r"v[0-9a-f]{8}", valor):
            raise ValueError("El color elegido no es válido. Elegilo de nuevo.")
        return valor


class Pedido(BaseModel):
    """Lo que recibe POST /pedidos/.

    Contrato existente: nombre, telefono, items (sin cambios).
    Campos nuevos, todos opcionales para no romper el carrito actual:
    email, dni, notas.
    """

    nombre: str = Field(min_length=2, max_length=100)
    telefono: str = Field(max_length=30)
    items: list[ItemPedido] = Field(min_length=1, max_length=50)   # una lista de items, uno por cada producto del carrito
    email: EmailStr | None = None
    dni: str | None = None
    notas: str | None = Field(default=None, max_length=500)

    @field_validator("nombre")
    @classmethod
    def nombre_limpio(cls, valor: str) -> str:
        valor = " ".join(valor.split())
        if len(valor) < 2:
            raise ValueError("Escribí tu nombre.")
        return valor

    @field_validator("telefono")
    @classmethod
    def telefono_valido(cls, valor: str) -> str:
        # Misma regla que el carrito: entre 8 y 15 dígitos (código de área incluido)
        digitos = re.sub(r"\D", "", valor)
        if not 8 <= len(digitos) <= 15:
            raise ValueError("Escribí un teléfono con código de área, por ejemplo 11 2345 6789.")
        return valor.strip()

    @field_validator("dni")
    @classmethod
    def dni_valido(cls, valor: str | None) -> str | None:
        if valor is None or not valor.strip():
            return None
        digitos = re.sub(r"\D", "", valor)
        if not 7 <= len(digitos) <= 8:
            raise ValueError("El DNI debe tener 7 u 8 números.")
        return digitos


# ---------------------------------------------------------------------------
# Checkout (etapa 2): compra como invitado, con datos y entrega obligatorios.
# El modelo Pedido de arriba no cambia: sigue siendo el de POST /pedidos/.
# ---------------------------------------------------------------------------

# Las 24 jurisdicciones de Argentina
PROVINCIAS = (
    "Buenos Aires", "Ciudad Autónoma de Buenos Aires", "Catamarca", "Chaco", "Chubut",
    "Córdoba", "Corrientes", "Entre Ríos", "Formosa", "Jujuy", "La Pampa", "La Rioja",
    "Mendoza", "Misiones", "Neuquén", "Río Negro", "Salta", "San Juan", "San Luis",
    "Santa Cruz", "Santa Fe", "Santiago del Estero", "Tierra del Fuego", "Tucumán",
)

MetodoEntrega = Literal["andreani_domicilio", "andreani_sucursal", "retiro"]


def texto_limpio(valor: str | None, *, lineas: bool = False) -> str | None:
    """Quita caracteres de control/invisibles y espacios de más. Vacío → None."""
    if valor is None:
        return None
    permitidos = {"\n"} if lineas else set()
    valor = "".join(c for c in valor
                    if c in permitidos or unicodedata.category(c)[0] != "C")
    if lineas:
        valor = "\n".join(" ".join(linea.split()) for linea in valor.splitlines()).strip()
    else:
        valor = " ".join(valor.split())
    return valor or None


class Direccion(BaseModel):
    codigo_postal: str = Field(max_length=10)
    provincia: str = Field(max_length=40)
    localidad: str = Field(max_length=80)
    calle: str | None = Field(default=None, max_length=100)
    numero: str | None = Field(default=None, max_length=10)
    piso: str | None = Field(default=None, max_length=10)
    departamento: str | None = Field(default=None, max_length=10)
    referencias: str | None = Field(default=None, max_length=200)

    @field_validator("localidad", "calle", "numero", "piso", "departamento", "referencias", mode="before")
    @classmethod
    def limpiar(cls, valor):
        return texto_limpio(valor) if isinstance(valor, str) else valor

    @field_validator("codigo_postal")
    @classmethod
    def codigo_postal_valido(cls, valor: str) -> str:
        # 4 dígitos (5000) o CPA (X5000ABC)
        cp = re.sub(r"[\s-]", "", valor).upper()
        if not re.fullmatch(r"\d{4}|[A-Z]\d{4}[A-Z]{3}", cp):
            raise ValueError("Escribí un código postal válido, por ejemplo 5000 o X5000ABC.")
        return cp

    @field_validator("provincia")
    @classmethod
    def provincia_valida(cls, valor: str) -> str:
        valor = texto_limpio(valor) or ""
        if valor not in PROVINCIAS:
            raise ValueError("Elegí una provincia de la lista.")
        return valor

    @field_validator("localidad")
    @classmethod
    def localidad_valida(cls, valor: str | None) -> str:
        if not valor or len(valor) < 2:
            raise ValueError("Escribí tu localidad.")
        return valor


class Entrega(BaseModel):
    metodo: MetodoEntrega
    direccion: Direccion | None = None
    # Id de una sucursal real de Andreani. La lista se conecta en la etapa 3;
    # hasta entonces llega vacío y la sucursal se coordina con la tienda.
    sucursal_id: str | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def datos_segun_metodo(self):
        if self.metodo == "retiro":
            # El retiro no necesita dirección: no se guarda aunque llegue
            self.direccion = None
            self.sucursal_id = None
            return self
        if self.direccion is None:
            raise ValueError("Completá los datos de entrega.")
        if self.metodo == "andreani_domicilio":
            if not self.direccion.calle or len(self.direccion.calle) < 2:
                raise ValueError("Escribí la calle de entrega.")
            if not self.direccion.numero:
                raise ValueError("Escribí el número de la dirección (o S/N).")
            self.sucursal_id = None
        else:  # andreani_sucursal: alcanza con la zona para elegir la sucursal
            self.direccion.calle = self.direccion.numero = None
            self.direccion.piso = self.direccion.departamento = self.direccion.referencias = None
        return self


class PedidoCheckout(Pedido):
    """Lo que recibe POST /checkout/pedidos: todos los datos son obligatorios."""

    email: EmailStr
    dni: str
    entrega: Entrega
    # Total que vio la persona en el resumen. Si los precios cambiaron en el
    # medio, el pedido no se crea y se muestra el resumen nuevo. Nunca se usa
    # como precio: el importe siempre sale de la base.
    total_esperado: float | None = Field(default=None, ge=0)

    @field_validator("nombre")
    @classmethod
    def nombre_limpio(cls, valor: str) -> str:
        valor = texto_limpio(valor) or ""
        if len(valor) < 2 or len(valor.split()) < 2:
            raise ValueError("Escribí tu nombre y apellido.")
        return valor

    @field_validator("email")
    @classmethod
    def email_minusculas(cls, valor: str) -> str:
        return valor.strip().lower()

    @field_validator("dni")
    @classmethod
    def dni_valido(cls, valor: str) -> str:
        digitos = re.sub(r"\D", "", valor or "")
        if not 7 <= len(digitos) <= 8:
            raise ValueError("El DNI debe tener 7 u 8 números.")
        return digitos

    @field_validator("notas")
    @classmethod
    def notas_limpias(cls, valor: str | None) -> str | None:
        return texto_limpio(valor, lineas=True)


class ResumenCheckout(BaseModel):
    """Lo que recibe POST /checkout/resumen: sólo productos y método de entrega."""

    items: list[ItemPedido] = Field(min_length=1, max_length=50)
    metodo: MetodoEntrega | None = None


class CambioEstado(BaseModel):
    """Lo que recibe PATCH /pedidos/{id}/estado (requiere login)."""

    estado: EstadoPedido
    motivo: str | None = Field(default=None, max_length=300)


# ---------------------------------------------------------------------------
# Panel (etapa B). Lo único que el panel puede cambiar de un pedido es el
# estado, sus notas internas y el costo de un envío "a cotizar" (antes del
# pago). Cualquier otro campo que llegue (precio, items, total, datos de quien
# compra) se rechaza: extra="forbid".
# ---------------------------------------------------------------------------
class CambioEstadoPanel(BaseModel):
    """Lo que recibe POST /admin/api/pedidos/{numero}/estado."""

    model_config = ConfigDict(extra="forbid")

    estado: EstadoPedido
    # Estado que se veía en pantalla al tocar el botón (control de concurrencia)
    desde: EstadoPedido
    motivo: str | None = Field(default=None, max_length=300)

    @field_validator("motivo")
    @classmethod
    def motivo_limpio(cls, valor: str | None) -> str | None:
        return texto_limpio(valor)


class NotaInterna(BaseModel):
    """Lo que recibe POST /admin/api/pedidos/{numero}/notas. Solo la ve el panel."""

    model_config = ConfigDict(extra="forbid")

    texto: str = Field(max_length=1000)

    @field_validator("texto")
    @classmethod
    def texto_valido(cls, valor: str) -> str:
        valor = texto_limpio(valor, lineas=True) or ""
        if len(valor) < 2:
            raise ValueError("Escribí la nota.")
        return valor


class CostoEnvio(BaseModel):
    """Lo que recibe POST /admin/api/pedidos/{numero}/envio.

    El total no se recibe: lo calcula el servidor (subtotal guardado + envío).
    """

    model_config = ConfigDict(extra="forbid")

    costo: StrictInt = Field(ge=0, le=10_000_000)
    # Costo de envío que se veía en pantalla (None si todavía no tenía): si ya
    # cambió, se rechaza en lugar de pisarlo.
    costo_visto: StrictInt | None = Field(default=None, ge=0)


class EnvioAceptado(BaseModel):
    """Lo que recibe POST /admin/api/pedidos/{numero}/envio/aceptado."""

    model_config = ConfigDict(extra="forbid")

    # El costo que quien compra aceptó, tal como se ve en pantalla
    costo_visto: StrictInt = Field(ge=0)
