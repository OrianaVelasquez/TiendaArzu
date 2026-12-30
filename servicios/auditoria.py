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
    # Etapa E: correos. El detalle guarda el número, a quién y el resultado; nunca la dirección.
    "pedido_correo_reenviado": "Reenvió un correo de un pedido",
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
    # Etapa D2: colores con stock propio y paleta.
    "producto_colores": "Cambió los colores de un producto",
    "producto_color_quitado": "Quitó un color de un producto",
    "producto_stock_separado": "Separó el stock de un producto por color",
    "color_creado": "Agregó un color a la paleta",
    "color_editado": "Editó un color de la paleta",
    "color_desactivado": "Desactivó un color de la paleta",
    "color_activado": "Volvió a activar un color de la paleta",
    # Contenido editable: Categorías, Marca, Nosotros y Contacto (se publican al
    # guardar) y Portada (borrador, publicación). El detalle guarda la sección y
    # qué campos cambiaron, no los textos.
    "contenido_editado": "Editó el contenido de la tienda",
    "portada_borrador": "Guardó cambios en el borrador de la portada",
    "portada_publicada": "Publicó la portada",
    "portada_descartada": "Descartó el borrador de la portada",
    # Testimonios: el detalle guarda solo el id y el puntaje, nunca el nombre ni el texto.
    "testimonio_creado": "Cargó un testimonio",
    "testimonio_editado": "Editó un testimonio",
    "testimonio_activado": "Mostró un testimonio en la tienda",
    "testimonio_desactivado": "Ocultó un testimonio de la tienda",
    "testimonio_eliminado": "Borró un testimonio",
}

# Nombres legibles de los campos del contenido, para la lista de actividad
_CAMPOS_CONTENIDO = {
    "categorias": "categorías", "lema": "lema", "redes": "redes", "whatsapp": "WhatsApp",
    "correo_consultas": "correo de consultas", "bajada": "bajada", "fotos": "fotos",
    "elegidos_titulo": "título de los elegidos", "elegidos_bajada": "bajada de los elegidos",
    "destacados": "productos elegidos", "titulo": "título", "firma": "frase manuscrita", "parrafos": "texto",
    "cierre": "cierre", "foto": "foto", "leyenda": "leyenda de la foto", "envios": "envíos", "pagos": "pagos",
}

# Cómo se cuenta cada cambio de color de un producto (producto_colores)
_CAMBIO_COLOR = {
    "agregado": lambda c: f"agregó {c.get('color')}" + (f" con {c['stock']}" if c.get("stock") else ""),
    "nombre": lambda c: f"{c.get('antes')} pasó a llamarse {c.get('despues')}",
    "codigo": lambda c: f"cambió el código de {c.get('color')}",
    "deshabilitado": lambda c: f"deshabilitó {c.get('color')}",
    "habilitado": lambda c: f"habilitó {c.get('color')}",
    "orden": lambda c: "cambió el orden",
}


def _stock_colores(detalle: dict) -> str:
    partes = [f"{c.get('color')} de {c.get('antes')} a {c.get('despues')}" for c in detalle.get("colores") or []]
    return f"{detalle['nombre']}: stock de " + ", ".join(partes)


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
    if evento["accion"] == "pedido_correo_reenviado" and detalle.get("numero"):
        a_quien = "a quien compra" if detalle.get("destino") == "cliente" else "a la tienda"
        resultado = {"enviado": "enviado", "fallido": "falló", "sin_configurar": "sin configurar"}.get(
            detalle.get("resultado"), detalle.get("resultado"))
        return f"{detalle['numero']}: {a_quien}, {resultado}"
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
        if detalle.get("colores"):
            return _stock_colores(detalle)
        return f"{detalle['nombre']}: stock de {detalle.get('antes')} a {detalle.get('despues')}"
    if evento["accion"] == "producto_colores" and detalle.get("nombre"):
        partes = [_CAMBIO_COLOR[c["tipo"]](c) for c in detalle.get("cambios") or [] if c.get("tipo") in _CAMBIO_COLOR]
        return f"{detalle['nombre']}: {', '.join(dict.fromkeys(partes))}" if partes else detalle["nombre"]
    if evento["accion"] == "producto_color_quitado" and detalle.get("nombre"):
        return f"{detalle['nombre']}: {detalle.get('color')}"
    if evento["accion"] == "producto_stock_separado" and detalle.get("nombre"):
        reparto = ", ".join(f"{c.get('color')} {c.get('stock')}" for c in detalle.get("reparto") or [])
        return f"{detalle['nombre']}: {detalle.get('stock')} en total ({reparto})"
    if evento["accion"] == "color_editado" and detalle.get("nombre"):
        antes = detalle.get("nombre_antes")
        return f"{antes} pasó a llamarse {detalle['nombre']}" if antes and antes != detalle["nombre"] else detalle["nombre"]
    if evento["accion"].startswith("color_") and detalle.get("nombre"):
        return detalle["nombre"]
    if evento["accion"].startswith("producto_") and detalle.get("nombre"):
        return detalle["nombre"]
    if evento["accion"] in ("contenido_editado", "portada_borrador", "portada_publicada") and detalle.get("nombre"):
        campos = [_CAMPOS_CONTENIDO.get(c, c) for c in detalle.get("cambios") or []]
        return f"{detalle['nombre']}: {', '.join(campos)}" if campos else detalle["nombre"]
    if evento["accion"] == "testimonio_creado" or evento["accion"] == "testimonio_editado":
        return f"{detalle.get('puntaje')} de 5" if detalle.get("puntaje") else None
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
