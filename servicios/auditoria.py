"""Registro de actividad del panel: quién hizo qué y cuándo.

Nunca se guardan contraseñas, tokens ni datos personales de clientes: solo
el usuario del panel, la acción, un detalle corto, la IP y el navegador.
Si el registro falla (por ejemplo, un corte de red), la acción del panel
sigue adelante: la auditoría nunca debe bloquear el trabajo.
"""

import logging
from datetime import datetime, timezone

import config
from database import db

log = logging.getLogger("arzu.auditoria")

# Acciones que hoy registra el panel (etapa A). Las etapas siguientes suman las suyas.
ACCIONES = {
    "ingreso": "Ingresó al panel",
    "ingreso_fallido": "Intento de ingreso fallido",
    "ingreso_bloqueado": "Ingreso bloqueado por demasiados intentos",
    "salida": "Cerró sesión",
    "password_cambiada": "Cambió la contraseña",
    "password_fallida": "Contraseña actual incorrecta al intentar cambiarla",
    "sesion_cerrada": "Cerró una sesión abierta en otro dispositivo",
    "sesiones_cerradas": "Cerró las sesiones de otros dispositivos",
    # Etapa B: pedidos. El detalle guarda solo el número y los estados, nunca
    # datos de quien compra ni el texto de la nota o del motivo.
    "pedido_estado": "Cambió el estado de un pedido",
    "pedido_nota": "Agregó una nota interna a un pedido",
    "pedido_envio": "Cargó el costo de envío de un pedido",
    "pedido_envio_aceptado": "Registró que quien compra aceptó el costo de envío",
    "medio_subido": "Subió una foto",
    "medio_reemplazado": "Reemplazó una foto",
    "medio_alt": "Cambió el texto alternativo de una foto",
    "medio_papelera": "Mandó una foto a la papelera",
    "medio_restaurado": "Restauró una foto de la papelera",
    "medio_eliminado": "Borró una foto del todo",
    "papelera_vaciada": "Vació la papelera de fotos",
    # Etapa D1: productos. El detalle guarda el id, el nombre y qué cambió.
    "producto_creado": "Creó un producto",
    "producto_editado": "Editó un producto",
    "producto_stock": "Cambió el stock de un producto",
    "producto_publicado": "Publicó un producto en la tienda",
    "producto_oculto": "Pasó un producto a borrador",
    "producto_archivado": "Archivó un producto",
    "producto_restaurado": "Restauró un producto archivado",
    "producto_eliminado": "Borró un producto del todo",
}


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


async def registrar(accion: str, *, usuario: dict | str | None = None, ip: str | None = None,
                    agente: str | None = None, detalle: dict | None = None, origen: str = "panel") -> None:
    if isinstance(usuario, dict):
        nombre, usuario_id = usuario.get("username"), usuario.get("_id")
    else:
        nombre, usuario_id = usuario, None
    documento = {
        "tienda_id": config.TIENDA_ID,
        "fecha": _ahora(),
        "accion": accion,
        "usuario": (nombre or "")[:50] or None,
        "usuario_id": usuario_id,
        "origen": origen,
        "ip": (ip or "")[:64] or None,
        "agente": (agente or "")[:200] or None,
        "detalle": detalle or None,
    }
    try:
        await db.auditoria.insert_one(documento)
    except Exception:  # la auditoría nunca bloquea la acción
        log.exception("No se pudo registrar la acción %s", accion)


def _resumen(evento: dict) -> str | None:
    """Una línea legible del detalle, para las listas de actividad."""
    detalle = evento.get("detalle") or {}
    if evento["accion"] == "pedido_estado" and detalle.get("numero"):
        from servicios.panel_pedidos import NOMBRES_ESTADO
        desde = NOMBRES_ESTADO.get(detalle.get("desde"), detalle.get("desde"))
        hasta = NOMBRES_ESTADO.get(detalle.get("hasta"), detalle.get("hasta"))
        return f"{detalle['numero']}: de {desde} a {hasta}"
    if evento["accion"] == "pedido_envio" and detalle.get("numero"):
        from servicios.panel_pedidos import pesos
        return f"{detalle['numero']}: envío {pesos(detalle.get('costo'))}, total {pesos(detalle.get('total'))}"
    if evento["accion"] in ("pedido_nota", "pedido_envio_aceptado") and detalle.get("numero"):
        return detalle["numero"]
    if evento["accion"].startswith("medio_") and detalle.get("nombre"):
        return detalle["nombre"]
    if evento["accion"] == "producto_editado" and detalle.get("nombre"):
        from servicios.panel_pedidos import pesos
        partes = [c for c in detalle.get("cambios") or [] if c != "precio"]
        if "precio_antes" in detalle:
            partes.insert(0, f"precio de {pesos(detalle['precio_antes'])} a {pesos(detalle['precio_despues'])}")
        return f"{detalle['nombre']}: {', '.join(partes)}" if partes else detalle["nombre"]
    if evento["accion"] == "producto_stock" and detalle.get("nombre"):
        return f"{detalle['nombre']}: stock de {detalle.get('antes')} a {detalle.get('despues')}"
    if evento["accion"].startswith("producto_") and detalle.get("nombre"):
        return detalle["nombre"]
    if evento["accion"] == "papelera_vaciada":
        n = detalle.get("borradas", 0)
        return f"{n} {'foto borrada' if n == 1 else 'fotos borradas'}"
    return None


def _publico(evento: dict) -> dict:
    detalle = evento.get("detalle") or {}
    return {
        "resumen": _resumen(evento),
        "pedido": detalle.get("numero") if evento["accion"].startswith("pedido_") else None,
        # Las fotos borradas del todo ya no tienen página
        "medio": detalle.get("medio") if evento["accion"].startswith("medio_")
                 and evento["accion"] != "medio_eliminado" else None,
        # Los productos borrados del todo ya no tienen página
        "producto": detalle.get("producto") if evento["accion"].startswith("producto_")
                    and evento["accion"] != "producto_eliminado" else None,
        "fecha": evento["fecha"],
        "accion": evento["accion"],
        "texto": ACCIONES.get(evento["accion"], evento["accion"]),
        "usuario": evento.get("usuario"),
        "ip": evento.get("ip"),
        "agente": evento.get("agente"),
        "origen": evento.get("origen"),
    }


async def recientes(*, usuario: str | None = None, acciones: list[str] | None = None,
                    limite: int = 20) -> list[dict]:
    filtro: dict = {"tienda_id": config.TIENDA_ID}
    if usuario:
        filtro["usuario"] = usuario
    if acciones:
        filtro["accion"] = {"$in": acciones}
    eventos = await db.auditoria.find(filtro).sort("fecha", -1).limit(max(1, min(limite, 100))).to_list()
    return [_publico(e) for e in eventos]
