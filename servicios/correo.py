"""Correos automáticos de los pedidos (etapa E). Ver docs/correo.md.

Dos correos por pedido nuevo, enviados DESPUÉS de guardarlo:
  cliente  «Recibimos tu pedido ARZ-000123»: aclara que el pago no está
           confirmado y que no pague hasta recibir las indicaciones.
  tienda   «Nuevo pedido ARZ-000123»: todos los datos para gestionarlo, con
           Reply-To de quien compra (al responder desde Gmail, le llega a ella).

Garantías:
- Si el correo falla, el pedido ya está guardado: nunca se pierde la compra.
- Cada envío se "reserva" con una actualización condicional sobre el pedido
  (correos.<destino>.estado). Un reintento de la misma compra, un doble clic
  en «Reenviar» o dos procesos a la vez no mandan el mismo correo dos veces.
- Sin credenciales de Gmail no se intenta ninguna conexión.
- En los registros del servidor solo queda el número de pedido y el resultado:
  nunca direcciones de correo, teléfonos ni domicilios.

Transportes (config.CORREO_MODO):
  gmail       Gmail API (HTTPS + OAuth2, sin SMTP: Render Free bloquea SMTP)
  simulado    guarda cada correo como .eml en CORREO_LOCAL_DIR (desarrollo)
  prueba      los guarda en memoria (pruebas automáticas)
  desactivado no genera nada
"""

import asyncio
import base64
import logging
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate
from pathlib import Path

import httpx
from bson import ObjectId
from fastapi import HTTPException
from jinja2 import Environment, FileSystemLoader, select_autoescape
from pymongo import ReturnDocument

import config
from database import db

log = logging.getLogger("arzu.correo")

DESTINOS = ("cliente", "tienda")
NOMBRES_DESTINO = {"cliente": "Confirmación a quien compra", "tienda": "Aviso a la tienda"}
# Un envío que quedó "enviando" más de este tiempo (por ejemplo, el servidor se
# reinició en el medio) se puede volver a intentar.
ENVIANDO_VENCE = timedelta(minutes=10)
MAXIMO_HISTORIAL = 100
REMITENTE_SIMULADO = "pedidos@arzu.invalid"


class ErrorCorreo(Exception):
    """Falla al enviar. `mensaje` es corto y sin datos personales: se guarda en el pedido."""

    def __init__(self, mensaje: str, *, estado: str = "fallido"):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.estado = estado


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Transportes
# ---------------------------------------------------------------------------
class Desactivado:
    modo = "desactivado"

    def __init__(self, motivo: str = "El envío de correos está desactivado."):
        self.motivo = motivo

    def disponible(self) -> tuple[bool, str]:
        return False, self.motivo

    async def enviar(self, mensaje: EmailMessage) -> str:
        raise ErrorCorreo(self.motivo, estado="sin_configurar")


class Simulado:
    """No envía nada: guarda los correos para revisarlos.

    carpeta=None → solo en memoria (pruebas). Con carpeta, además escribe un
    archivo .eml por correo, que se abre con cualquier programa de correo.
    `fallar` permite simular un error del proveedor en las pruebas.
    """

    def __init__(self, carpeta: str | Path | None = None):
        self.carpeta = Path(carpeta) if carpeta else None
        self.modo = "simulado" if carpeta else "prueba"
        self.enviados: list[EmailMessage] = []
        self.fallar: str | None = None

    def disponible(self) -> tuple[bool, str]:
        return True, ""

    async def enviar(self, mensaje: EmailMessage) -> str:
        if self.fallar:
            raise ErrorCorreo(self.fallar)
        identificador = f"sim-{uuid.uuid4().hex[:12]}"
        self.enviados.append(mensaje)
        if self.carpeta:
            self.carpeta.mkdir(parents=True, exist_ok=True)
            base = re.sub(r"[^A-Za-z0-9-]+", "_", str(mensaje.get("Subject") or "correo")).strip("_")[:60]
            (self.carpeta / f"{base}-{identificador}.eml").write_bytes(bytes(mensaje))
        return identificador


class GmailAPI:
    """Gmail API por HTTPS. Pide un token de acceso con el refresh token
    (OAuth2) y manda el mensaje con users.messages.send.

    No se usa SMTP: el plan gratuito de Render bloquea los puertos de correo.
    `transporte_http` permite probarlo sin red (httpx.MockTransport).
    """

    modo = "gmail"
    TOKEN_URL = "https://oauth2.googleapis.com/token"
    ENVIO_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"

    def __init__(self, client_id: str, client_secret: str, refresh_token: str, *,
                 transporte_http: httpx.AsyncBaseTransport | None = None, espera: float = 15.0):
        self._credenciales = {"client_id": client_id, "client_secret": client_secret,
                              "refresh_token": refresh_token, "grant_type": "refresh_token"}
        self._transporte = transporte_http
        self._espera = espera
        self._token: str | None = None
        self._vence = 0.0
        self._candado = asyncio.Lock()

    def disponible(self) -> tuple[bool, str]:
        return True, ""

    def _cliente(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self._transporte, timeout=self._espera)

    async def _token_vigente(self, http: httpx.AsyncClient, *, renovar: bool = False) -> str:
        async with self._candado:
            if self._token and not renovar and time.monotonic() < self._vence:
                return self._token
            try:
                r = await http.post(self.TOKEN_URL, data=self._credenciales)
            except httpx.HTTPError:
                raise ErrorCorreo("No se pudo conectar con Google para autorizar el envío.") from None
            if r.status_code != 200:
                # 400/401: refresh token vencido o revocado (por ejemplo, una app
                # de Google en modo "Testing" vence a los 7 días)
                raise ErrorCorreo(f"Google rechazó la autorización de Gmail (código {r.status_code}). "
                                  "Revisá las credenciales.")
            try:
                datos = r.json()
                self._token = datos["access_token"]
                self._vence = time.monotonic() + max(60, int(datos.get("expires_in", 3600)) - 120)
            except (ValueError, KeyError, TypeError):
                raise ErrorCorreo("Google respondió la autorización en un formato inesperado.") from None
            return self._token

    async def enviar(self, mensaje: EmailMessage) -> str:
        crudo = base64.urlsafe_b64encode(bytes(mensaje)).decode("ascii")
        async with self._cliente() as http:
            for intento in (1, 2):
                token = await self._token_vigente(http, renovar=intento == 2)
                try:
                    r = await http.post(self.ENVIO_URL, json={"raw": crudo},
                                        headers={"Authorization": f"Bearer {token}"})
                except httpx.HTTPError:
                    raise ErrorCorreo("No se pudo conectar con Gmail.") from None
                if r.status_code == 401 and intento == 1:
                    continue   # token vencido antes de tiempo: se renueva una vez
                break
        if r.status_code == 200:
            try:
                return str(r.json().get("id") or "")
            except ValueError:
                return ""
        if r.status_code == 429 or r.status_code >= 500:
            raise ErrorCorreo(f"Gmail no pudo enviarlo ahora (código {r.status_code}). Probá reenviarlo más tarde.")
        # Nunca se guarda el cuerpo de la respuesta: puede repetir datos del mensaje
        raise ErrorCorreo(f"Gmail rechazó el correo (código {r.status_code}).")


def gmail_configurado() -> bool:
    return all((config.GMAIL_CLIENT_ID, config.GMAIL_CLIENT_SECRET, config.GMAIL_REFRESH_TOKEN,
                config.CORREO_REMITENTE))


def _elegir():
    modo = config.CORREO_MODO
    if not modo:
        modo = ("gmail" if gmail_configurado() else "desactivado") if config.EN_PRODUCCION else "simulado"
    if modo == "gmail":
        if not gmail_configurado():
            return Desactivado("Faltan las credenciales de Gmail: el correo no se envió.")
        return GmailAPI(config.GMAIL_CLIENT_ID, config.GMAIL_CLIENT_SECRET, config.GMAIL_REFRESH_TOKEN)
    if modo == "simulado":
        return Simulado(config.CORREO_LOCAL_DIR)
    if modo == "prueba":
        return Simulado(None)
    return Desactivado()


_transporte = None


def actual():
    global _transporte
    if _transporte is None:
        _transporte = _elegir()
    return _transporte


def usar(transporte) -> None:
    """Cambia el transporte (pruebas)."""
    global _transporte
    _transporte = transporte


# ---------------------------------------------------------------------------
# Contenido
# ---------------------------------------------------------------------------
_plantillas = Environment(
    loader=FileSystemLoader(str(Path(__file__).resolve().parent.parent / "templates" / "correos")),
    # Todo dato de quien compra se escapa en la versión HTML
    autoescape=select_autoescape(enabled_extensions=("html",), default_for_string=False),
    trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True,
)


def importes(pedido: dict) -> dict:
    """Textos de productos, envío y total. Nunca un total con un envío que no existe."""
    from servicios.panel_pedidos import pesos
    entrega = pedido.get("entrega") or {}
    estado = entrega.get("costo_estado")
    subtotal = pedido.get("subtotal")
    if subtotal is None:
        subtotal = pedido.get("total")
    if estado == "a_cotizar":
        envio, total, confirmado = "A cotizar", "A confirmar", False
    elif estado == "sin_costo":
        envio, total, confirmado = "Sin costo", pesos(pedido.get("total")), True
    elif pedido.get("costo_envio") is not None:
        envio, total, confirmado = pesos(pedido.get("costo_envio")), pesos(pedido.get("total")), True
    else:
        envio, total, confirmado = "A coordinar", pesos(pedido.get("total")), True
    return {"subtotal": pesos(subtotal), "envio": envio, "total": total, "total_confirmado": confirmado,
            "envio_a_cotizar": estado == "a_cotizar",
            "envio_por_aceptar": estado == "cotizado" and entrega.get("costo_aceptado") is False}


def _lineas_direccion(direccion: dict | None) -> list[str]:
    d = direccion or {}
    lineas = []
    if d.get("calle"):
        linea = f"{d['calle']} {d.get('numero') or ''}".strip()
        if d.get("piso"):
            linea += f", piso {d['piso']}"
        if d.get("departamento"):
            linea += f", depto. {d['departamento']}"
        lineas.append(linea)
    zona = ", ".join(x for x in (d.get("localidad"), d.get("provincia")) if x)
    if d.get("codigo_postal"):
        zona = f"{zona} ({d['codigo_postal']})" if zona else f"CP {d['codigo_postal']}"
    if zona:
        lineas.append(zona)
    if d.get("referencias"):
        lineas.append(f"Indicaciones: {d['referencias']}")
    return lineas


def _fecha_larga(valor: datetime | None) -> str:
    from servicios.panel_pedidos import ARGENTINA, MESES
    if not valor:
        return ""
    local = (valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)).astimezone(ARGENTINA)
    return f"{local.day} de {MESES[local.month - 1]} de {local.year}, {local:%H:%M}"


def enlace_panel(numero: str) -> str:
    return f"{config.SITIO_URL}/admin/pedidos/{numero}"


def datos(pedido: dict) -> dict:
    """Todo lo que usan las plantillas de correo, ya en texto."""
    from servicios.panel_pedidos import _color, pesos
    comprador = pedido.get("comprador") or {}
    entrega = pedido.get("entrega") or {}
    numero = pedido.get("numero") or str(pedido["_id"])
    items = []
    for it in pedido.get("items") or []:
        color = _color(it.get("color"), it.get("variante"))
        items.append({"nombre": it.get("nombre") or "Producto", "color": color["nombre"] if color else None,
                      "cantidad": it.get("cantidad"), "precio": pesos(it.get("precio_unitario")),
                      "subtotal": pesos(it.get("subtotal"))})
    nombre = comprador.get("nombre") or pedido.get("nombre") or ""
    return {
        "numero": numero,
        "fecha": _fecha_larga(pedido.get("creado")),
        "nombre": nombre,
        "nombre_corto": nombre.split(" ")[0] if nombre else "",
        "email": comprador.get("email"),
        "telefono": comprador.get("telefono") or pedido.get("telefono"),
        "dni": comprador.get("dni"),
        "items": items,
        "importes": importes(pedido),
        "metodo": entrega.get("metodo"),
        "entrega": entrega.get("nombre") or "A coordinar",
        "direccion": _lineas_direccion(entrega.get("direccion")),
        "circunvalacion": bool(entrega.get("dentro_circunvalacion")),
        "notas": pedido.get("notas"),
        "enlace": enlace_panel(numero),
        "enlace_completo": bool(config.SITIO_URL),
        "reserva_horas": config.RESERVA_MINUTOS // 60 if config.RESERVA_MINUTOS >= 120 else None,
        "tienda": config.CORREO_NOMBRE,
    }


def _direccion(nombre: str | None, email: str) -> Address | str:
    try:
        return Address(display_name=nombre or "", addr_spec=email)
    except (ValueError, IndexError, TypeError):
        return Address(addr_spec=email)


def armar(pedido: dict, destino: str) -> EmailMessage:
    """Arma el correo (texto y HTML). No envía nada."""
    contexto = datos(pedido)
    remitente = config.CORREO_REMITENTE or REMITENTE_SIMULADO
    mensaje = EmailMessage()
    mensaje["From"] = _direccion(config.CORREO_NOMBRE, remitente)
    if destino == "cliente":
        if not contexto["email"]:
            raise ErrorCorreo("El pedido no tiene correo de quien compra.")
        mensaje["Subject"] = f"Recibimos tu pedido {contexto['numero']}"
        mensaje["To"] = _direccion(contexto["nombre"], contexto["email"])
        mensaje["Reply-To"] = _direccion(config.CORREO_NOMBRE, remitente)
    else:
        mensaje["Subject"] = f"Nuevo pedido {contexto['numero']}"
        mensaje["To"] = _direccion(config.CORREO_NOMBRE, config.CORREO_TIENDA or remitente)
        if contexto["email"]:
            # Responder desde Gmail le escribe directamente a quien compró
            mensaje["Reply-To"] = _direccion(contexto["nombre"], contexto["email"])
    mensaje["Date"] = formatdate(localtime=False)
    mensaje.set_content(_plantillas.get_template(f"{destino}.txt").render(**contexto))
    mensaje.add_alternative(_plantillas.get_template(f"{destino}.html").render(**contexto), subtype="html")
    return mensaje


# ---------------------------------------------------------------------------
# Envío con control de duplicados
# ---------------------------------------------------------------------------
def estado_inicial() -> dict:
    """Campo `correos` de un pedido nuevo (lo guarda servicios.pedidos.crear_pedido)."""
    return {"correos": {d: {"estado": "pendiente", "intentos": 0} for d in DESTINOS}}


async def _reservar(pedido_id: ObjectId, destino: str, *, reenvio: bool,
                    intentos_visto: int | None = None) -> dict | None:
    """Marca el correo como "enviando" solo si nadie más lo está enviando (y, en
    el envío automático, si todavía no salió). Devuelve el pedido o None."""
    campo = f"correos.{destino}"
    momento = _ahora()
    libre = {f"{campo}.estado": {"$nin": ["enviando"] if reenvio else ["enviando", "enviado"]}}
    colgado = {f"{campo}.estado": "enviando", f"{campo}.ultimo_intento": {"$lt": momento - ENVIANDO_VENCE}}
    filtro = {"_id": pedido_id, campo: {"$exists": True}, "$or": [libre, colgado]}
    if intentos_visto is not None:
        filtro[f"{campo}.intentos"] = intentos_visto
    return await db.pedidos.find_one_and_update(
        filtro,
        {"$set": {f"{campo}.estado": "enviando", f"{campo}.ultimo_intento": momento},
         "$inc": {f"{campo}.intentos": 1}},
        return_document=ReturnDocument.AFTER)


async def _enviar_uno(pedido: dict, destino: str, *, origen: str, usuario: str | None = None) -> dict:
    """Envía un correo ya reservado y guarda el resultado. Nunca lanza."""
    numero = pedido.get("numero") or str(pedido["_id"])
    transporte = actual()
    campo = f"correos.{destino}"
    resultado = {"estado": "enviado", "modo": transporte.modo, "error": None, "id_mensaje": None}
    try:
        mensaje = armar(pedido, destino)
        resultado["id_mensaje"] = await transporte.enviar(mensaje) or None
    except ErrorCorreo as error:
        resultado.update(estado=error.estado, error=error.mensaje)
    except Exception:   # un error inesperado no puede tumbar nada: queda como fallido
        log.exception("Error inesperado al armar o enviar el correo %s del pedido %s", destino, numero)
        resultado.update(estado="fallido", error="Error inesperado al preparar el correo.")
    momento = _ahora()
    cambios = {f"{campo}.estado": resultado["estado"], f"{campo}.modo": resultado["modo"],
               f"{campo}.error": resultado["error"], f"{campo}.ultimo_intento": momento}
    if resultado["estado"] == "enviado":
        cambios[f"{campo}.enviado"] = momento
        cambios[f"{campo}.id_mensaje"] = resultado["id_mensaje"]
    registro = {"fecha": momento, "destino": destino, "estado": resultado["estado"], "modo": resultado["modo"],
                "error": resultado["error"], "origen": origen, "reenvio": origen == "panel"}
    if usuario:
        registro["usuario"] = usuario
    try:
        await db.pedidos.update_one(
            {"_id": pedido["_id"], f"{campo}.estado": "enviando"},
            {"$set": cambios, "$push": {"correos_historial": {"$each": [registro], "$slice": -MAXIMO_HISTORIAL}}})
    except Exception:
        log.exception("No se pudo guardar el resultado del correo %s del pedido %s", destino, numero)
    # Sin direcciones ni datos de quien compra: solo número, destino y resultado
    if resultado["estado"] == "enviado":
        log.info("Correo %s del pedido %s: enviado (%s)", destino, numero, resultado["modo"])
    else:
        log.warning("Correo %s del pedido %s: %s (%s)", destino, numero, resultado["estado"], resultado["error"])
    return resultado


async def enviar_confirmaciones(pedido_id: ObjectId) -> dict:
    """Los dos correos de un pedido nuevo. Se llama después de guardarlo.

    Repetirla (reintento de la misma compra) no reenvía lo que ya salió ni lo
    que se está enviando. Nunca lanza: un error de correo no afecta el pedido.
    """
    resultados = {}
    for destino in DESTINOS:
        try:
            pedido = await _reservar(pedido_id, destino, reenvio=False)
            if pedido is None:
                resultados[destino] = None   # ya enviado, en curso, o pedido sin correos
                continue
            resultados[destino] = await _enviar_uno(pedido, destino, origen="tienda")
        except Exception:
            log.exception("No se pudo procesar el correo %s del pedido %s", destino, pedido_id)
            resultados[destino] = {"estado": "fallido"}
    return resultados


# Estados del pedido en los que ya no tiene sentido reenviar «Recibimos tu pedido»
SIN_REENVIO = ("cancelado", "vencido")


async def reenviar(pedido: dict, destino: str, *, intentos_visto: int, usuario: str,
                   ip: str | None = None, agente: str | None = None,
                   usuario_id: ObjectId | None = None) -> dict:
    """Reenvío manual desde el panel. Queda en el historial y en la auditoría."""
    if destino not in DESTINOS:
        raise HTTPException(status_code=422, detail="Destino de correo inválido.")
    if not usuario:
        raise ValueError("Reenviar un correo necesita el usuario que lo hace.")
    if destino not in (pedido.get("correos") or {}):
        raise HTTPException(status_code=409, detail={"codigo": "sin_correos", "mensaje": (
            "Este pedido es anterior a los correos automáticos: escribile desde tu correo.")})
    if pedido.get("estado") in SIN_REENVIO:
        raise HTTPException(status_code=409, detail={"codigo": "correo_cerrado", "mensaje": (
            "El pedido está cancelado o vencido: no se reenvía la confirmación.")})
    reservado = await _reservar(pedido["_id"], destino, reenvio=True, intentos_visto=intentos_visto)
    if reservado is None:
        raise HTTPException(status_code=409, detail={"codigo": "correo_cambio", "mensaje": (
            "El correo se está enviando o ya se reenvió mientras mirabas. Recargá la página.")})
    resultado = await _enviar_uno(reservado, destino, origen="panel", usuario=usuario)
    from servicios import auditoria
    quien = {"username": usuario, "_id": usuario_id} if usuario_id is not None else usuario
    await auditoria.registrar("pedido_correo_reenviado", usuario=quien, ip=ip, agente=agente, detalle={
        "numero": pedido.get("numero") or str(pedido["_id"]), "destino": destino, "resultado": resultado["estado"]})
    return resultado
