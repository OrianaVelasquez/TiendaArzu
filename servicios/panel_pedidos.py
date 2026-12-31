"""Pedidos en el panel (etapa B): listado, búsqueda, detalle, notas internas y tablero.

Este módulo solo LEE pedidos y productos, salvo una operación propia:
- agregar una nota interna: $push sobre `notas_internas` (nunca edita ni
  borra las anteriores).
Cambiar el estado y cargar el costo de un envío a cotizar los hace
servicios.pedidos (validan, dejan historial y auditan).
Nada de lo que hay acá escribe items, precios, totales ni datos de quien compra.
"""

import re
from urllib.parse import quote
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from bson import ObjectId

import config
from database import db
from servicios.pedidos import COTIZABLES, PAGADOS, TRANSICIONES, ahora, envio_pendiente

# Hora de Argentina (UTC-3, sin horario de verano)
ARGENTINA = timezone(timedelta(hours=-3))
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre")

NOMBRES_ESTADO = {
    "pendiente_pago": "Esperando el pago",
    "pagado": "Pagado",
    "preparando": "En preparación",
    "despachado": "Despachado",
    "entregado": "Entregado",
    "cancelado": "Cancelado",
    "vencido": "Vencido",
}

# El recorrido normal de un pedido, en orden (el "hilo" del detalle)
CAMINO = ("pendiente_pago", "pagado", "preparando", "despachado", "entregado")

# Botón que lleva a cada estado desde el panel
BOTONES = {
    "pagado": "Confirmar el pago",
    "preparando": "Empezar a preparar",
    "despachado": "Marcar como despachado",
    "entregado": "Marcar como entregado",
    "cancelado": "Cancelar el pedido",
}

# Estados que piden algo de la tienda
PARA_ATENDER = ("pendiente_pago", "pagado", "preparando")

ORIGENES = {"tienda": "Tienda", "panel": "Panel", "sistema": "Automático", "api": "API"}

POR_PAGINA = 25
MAXIMO_NOTAS = 200

COLOR_HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def de_la_tienda() -> dict:
    """Documentos de esta tienda. Los anteriores al panel no tienen tienda_id."""
    return {"$or": [{"tienda_id": config.TIENDA_ID}, {"tienda_id": {"$exists": False}}]}


def transiciones_panel(estado: str | None) -> list[str]:
    """Estados a los que el panel puede llevar un pedido. `vencido` lo pone solo el sistema."""
    return [e for e in ("pagado", "preparando", "despachado", "entregado", "cancelado")
            if e in TRANSICIONES.get(estado or "", set())]


# ---------------------------------------------------------------------------
# Formatos (se registran como filtros de Jinja en panel/paginas.py)
# ---------------------------------------------------------------------------
def _utc(valor: datetime) -> datetime:
    return valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)


def pesos(valor) -> str:
    """12500 → $ 12.500 (sin decimales, como la tienda)."""
    if valor is None:
        return "—"
    return "$ " + f"{round(float(valor)):,}".replace(",", ".")


def fecha_corta(valor: datetime | None) -> str:
    """17 dic, 23:37 (con el año si no es el actual)."""
    if not valor:
        return ""
    local = _utc(valor).astimezone(ARGENTINA)
    anio = "" if local.year == ahora().astimezone(ARGENTINA).year else f" {local.year}"
    return f"{local.day} {MESES[local.month - 1][:3]}{anio}, {local:%H:%M}"


def relativo(valor: datetime | None, momento: datetime | None = None) -> str:
    """'en 3 h', 'en 25 min', 'en 2 días', 'hace 10 min'."""
    if not valor:
        return ""
    momento = momento or ahora()
    segundos = (_utc(valor) - momento).total_seconds()
    minutos = int(abs(segundos) // 60)
    if minutos < 1:
        texto = "menos de un minuto"
    elif minutos < 60:
        texto = f"{minutos} min"
    elif minutos < 48 * 60:
        texto = f"{minutos // 60} h"
    else:
        dias = minutos // (24 * 60)
        texto = f"{dias} días"
    return f"en {texto}" if segundos >= 0 else f"hace {texto}"


def nombre_mes(momento: datetime | None = None) -> str:
    local = (momento or ahora()).astimezone(ARGENTINA)
    return MESES[local.month - 1]


# ---------------------------------------------------------------------------
# WhatsApp
# ---------------------------------------------------------------------------
def whatsapp(telefono: str | None) -> str | None:
    """Número para https://wa.me/ (solo dígitos, con código de país), o None.

    Los teléfonos argentinos se guardan como los escribe quien compra
    ("0351 15-123-4567", "+54 9 351 1234567", "351 1234567"...). WhatsApp
    necesita 54 + 9 + código de área sin 0 + número sin 15. Si no se puede
    armar con seguridad (por ejemplo, falta el código de área), devuelve None
    en lugar de adivinar.
    """
    if not telefono:
        return None
    crudo = telefono.strip()
    digitos = re.sub(r"\D", "", crudo)
    if crudo.startswith("+") and not digitos.startswith("54"):
        # Número de otro país, ya con su código: se usa tal cual
        return digitos if 8 <= len(digitos) <= 15 else None
    if digitos.startswith("00"):
        return None   # prefijo internacional sin "+": demasiado ambiguo
    if digitos.startswith("54"):
        digitos = digitos[2:]
        if digitos.startswith("9"):
            digitos = digitos[1:]
    digitos = digitos.removeprefix("0")
    if len(digitos) == 12:
        # Código de área (2 a 4 cifras) + 15 + número local: se saca el 15
        for largo in (2, 3, 4):
            if digitos[largo:largo + 2] == "15":
                digitos = digitos[:largo] + digitos[largo + 2:]
                break
    if len(digitos) != 10:
        return None
    return "549" + digitos


def mailto(email: str, asunto: str, cuerpo: str | None = None) -> str:
    """Enlace mailto: con asunto y texto inicial (se editan antes de enviar)."""
    enlace = f"mailto:{quote(email, safe='@')}?subject={quote(asunto)}"
    return enlace + (f"&body={quote(cuerpo)}" if cuerpo else "")


# ---------------------------------------------------------------------------
# Correos automáticos (etapa E)
# ---------------------------------------------------------------------------
def estado_correos(p: dict, momento: datetime | None = None) -> list[dict] | None:
    """Cómo están los correos del pedido. None: pedido anterior a los correos."""
    from servicios.correo import ENVIANDO_VENCE, NOMBRES_DESTINO, SIN_REENVIO
    correos = p.get("correos")
    if not isinstance(correos, dict):
        return None
    momento = momento or ahora()
    salida = []
    for destino in ("cliente", "tienda"):
        c = correos.get(destino)
        if not isinstance(c, dict):
            continue
        estado = c.get("estado") or "pendiente"
        ultimo = c.get("ultimo_intento")
        colgado = estado == "enviando" and (not ultimo or _utc(ultimo) < momento - ENVIANDO_VENCE)
        prueba = c.get("modo") in ("simulado", "prueba")
        if estado == "enviado":
            texto = "Generado en modo de prueba: no salió ningún correo real." if prueba else "Enviado."
            tono = "espera" if prueba else "listo"
        elif estado == "enviando" and not colgado:
            texto, tono = "Enviándose…", "espera"
        elif colgado:
            texto, tono = "El envío se interrumpió: no sabemos si salió.", "falta"
        elif estado == "fallido":
            texto, tono = f"No se pudo enviar. {c.get('error') or ''}".strip(), "falta"
        elif estado == "sin_configurar":
            texto, tono = f"No se envió: {c.get('error') or 'el correo no está configurado.'}", "falta"
        else:
            texto, tono = "Todavía no se envió.", "falta"
        salida.append({
            "destino": destino,
            "nombre": NOMBRES_DESTINO[destino],
            "estado": estado,
            "texto": texto,
            "tono": tono,
            "enviado": c.get("enviado") if estado == "enviado" else None,
            "ultimo_intento": ultimo,
            "intentos": int(c.get("intentos") or 0),
            "puede_reenviar": (estado != "enviando" or colgado) and p.get("estado") not in SIN_REENVIO,
            "boton": "Reenviar" if estado == "enviado" else "Volver a intentar",
        })
    return salida


# ---------------------------------------------------------------------------
# Qué pide atención en cada pedido
# ---------------------------------------------------------------------------
def atencion(pedido: dict, momento: datetime | None = None) -> list[dict]:
    """Motivos por los que un pedido necesita que la tienda haga algo.

    Cada motivo: {clave, texto, urgente}. Lista vacía = nada que hacer.
    """
    momento = momento or ahora()
    estado = pedido.get("estado")
    motivos = []
    if estado == "pendiente_pago":
        vence = pedido.get("reserva_vence")
        if vence and pedido.get("stock_estado") == "reservado":
            vence = _utc(vence)
            if vence <= momento:
                motivos.append({"clave": "vencida", "urgente": True,
                                "texto": "La reserva ya venció: se libera en unos segundos"})
            elif vence <= momento + timedelta(hours=config.RESERVA_AVISO_HORAS):
                motivos.append({"clave": "por_vencer", "urgente": True,
                                "texto": f"La reserva vence {relativo(vence, momento)}"})
        entrega = pedido.get("entrega") or {}
        if ((pedido.get("correos") or {}).get("cliente") or {}).get("estado") in ("fallido", "sin_configurar"):
            motivos.append({"clave": "correo", "urgente": False,
                            "texto": "El correo de confirmación no salió: reenvialo o escribile"})
        if entrega.get("costo_estado") == "a_cotizar":
            motivos.append({"clave": "cotizar", "urgente": False,
                            "texto": "Cotizar el envío y avisar el costo antes de cobrar"})
        elif envio_pendiente(pedido):
            motivos.append({"clave": "aceptar_envio", "urgente": False,
                            "texto": "Esperar que quien compra acepte el costo de envío"})
        else:
            motivos.append({"clave": "cobrar", "urgente": False, "texto": "Confirmar el pago"})
    elif estado == "pagado":
        motivos.append({"clave": "preparar", "urgente": False, "texto": "Pagado: empezar a prepararlo"})
    elif estado == "preparando":
        retiro = (pedido.get("entrega") or {}).get("metodo") == "retiro"
        motivos.append({"clave": "entregar", "urgente": False,
                        "texto": "Coordinar el retiro" if retiro else "Despacharlo"})
    return motivos


# ---------------------------------------------------------------------------
# Búsqueda y filtros
# ---------------------------------------------------------------------------
def numero_buscado(texto: str | None) -> str | None:
    """'ARZ-000123', 'arz123', '123' o '000123' → 'ARZ-000123'. Otro texto → None."""
    if not texto:
        return None
    limpio = re.sub(r"[\s#]", "", texto).upper()
    prefijo = config.PREFIJO_PEDIDO
    m = re.fullmatch(rf"(?:{prefijo}-?)?0*(\d{{1,9}})", limpio)
    if not m:
        return None
    return f"{prefijo}-{int(m.group(1)):06d}"


def _dia(texto: str | None) -> date | None:
    if not texto:
        return None
    try:
        return date.fromisoformat(texto)
    except ValueError:
        return None


def _inicio_del_dia(dia: date) -> datetime:
    """Medianoche de Argentina de ese día, en UTC."""
    return datetime(dia.year, dia.month, dia.day, tzinfo=ARGENTINA).astimezone(timezone.utc)


def filtros_de(estado: str | None, q: str | None, desde: str | None, hasta: str | None) -> dict:
    """Normaliza lo que llega por la URL. Lo inválido se ignora y se avisa."""
    avisos = []
    if estado not in (None, "", "todos", "atencion") and estado not in NOMBRES_ESTADO:
        avisos.append("Ese estado no existe: se muestran todos.")
        estado = None
    numero = None
    q = (q or "").strip()[:30]
    if q:
        numero = numero_buscado(q)
        if numero is None:
            avisos.append(f"Buscá por número de pedido, por ejemplo {config.PREFIJO_PEDIDO}-000123 o 123.")
    d_desde, d_hasta = _dia(desde), _dia(hasta)
    if desde and d_desde is None or hasta and d_hasta is None:
        avisos.append("Alguna fecha no es válida: se ignoró.")
    if d_desde and d_hasta and d_desde > d_hasta:
        d_desde, d_hasta = d_hasta, d_desde
    return {"estado": estado or "todos", "q": q, "numero": numero,
            "desde": d_desde, "hasta": d_hasta, "avisos": avisos}


def _consulta(f: dict, *, con_estado: bool = True) -> dict:
    condiciones = [de_la_tienda()]
    if f.get("numero"):
        condiciones.append({"numero": f["numero"]})
    elif f.get("q"):
        condiciones.append({"_id": None})          # búsqueda inválida: sin resultados
    if f.get("desde"):
        condiciones.append({"creado": {"$gte": _inicio_del_dia(f["desde"])}})
    if f.get("hasta"):
        condiciones.append({"creado": {"$lt": _inicio_del_dia(f["hasta"] + timedelta(days=1))}})
    if con_estado:
        if f["estado"] == "atencion":
            condiciones.append({"estado": {"$in": list(PARA_ATENDER)}})
        elif f["estado"] in NOMBRES_ESTADO:
            condiciones.append({"estado": f["estado"]})
    return {"$and": condiciones}


PROYECCION_LISTA = {
    "numero": 1, "creado": 1, "estado": 1, "stock_estado": 1, "reserva_vence": 1, "correos.cliente.estado": 1,
    "comprador.nombre": 1, "nombre": 1, "items.cantidad": 1, "total": 1,
    "entrega.metodo": 1, "entrega.nombre": 1, "entrega.costo_estado": 1, "entrega.costo_aceptado": 1,
}


def _fila(p: dict, momento: datetime) -> dict:
    items = p.get("items") or []
    return {
        "numero": p.get("numero") or str(p["_id"]),
        "ref": p.get("numero") or str(p["_id"]),
        "creado": p.get("creado") or p["_id"].generation_time,
        "cliente": (p.get("comprador") or {}).get("nombre") or p.get("nombre") or "Sin nombre",
        "unidades": sum(int(i.get("cantidad") or 0) for i in items),
        "total": p.get("total"),
        # Envío sin costo todavía: el total se muestra "a confirmar"
        "total_pendiente": (p.get("entrega") or {}).get("costo_estado") == "a_cotizar",
        "estado": p.get("estado"),
        "estado_nombre": NOMBRES_ESTADO.get(p.get("estado"), p.get("estado") or "Sin estado"),
        "entrega": (p.get("entrega") or {}).get("nombre"),
        "atencion": atencion(p, momento),
    }


async def conteos(f: dict | None = None) -> dict:
    """Cuántos pedidos hay en cada estado (respetando búsqueda y fechas, no el estado)."""
    consulta = _consulta(f, con_estado=False) if f else de_la_tienda()
    grupos = await (await db.pedidos.aggregate([
        {"$match": consulta}, {"$group": {"_id": "$estado", "n": {"$sum": 1}}}])).to_list()
    salida = Counter({g["_id"]: g["n"] for g in grupos})
    salida["todos"] = sum(g["n"] for g in grupos)
    salida["atencion"] = sum(salida[e] for e in PARA_ATENDER)
    return salida


async def listar(f: dict, pagina: int = 1) -> dict:
    consulta = _consulta(f)
    total = await db.pedidos.count_documents(consulta)
    paginas = max(1, -(-total // POR_PAGINA))
    pagina = min(max(1, pagina), paginas)
    cursor = (db.pedidos.find(consulta, PROYECCION_LISTA)
              .sort([("creado", -1), ("_id", -1)])
              .skip((pagina - 1) * POR_PAGINA).limit(POR_PAGINA))
    momento = ahora()
    filas = [_fila(p, momento) for p in await cursor.to_list()]
    return {"filas": filas, "total": total, "pagina": pagina, "paginas": paginas}


# ---------------------------------------------------------------------------
# Detalle
# ---------------------------------------------------------------------------
async def buscar(referencia: str) -> dict | None:
    """Por número (ARZ-000123, también '123') o por el _id de Mongo."""
    if ObjectId.is_valid(referencia):
        condicion = {"_id": ObjectId(referencia)}
    else:
        numero = numero_buscado(referencia)
        if numero is None:
            return None
        condicion = {"numero": numero}
    return await db.pedidos.find_one({"$and": [de_la_tienda(), condicion]})


def _color(valor, variante: dict | None = None) -> dict | None:
    if isinstance(variante, dict) and variante.get("nombre"):
        # Pedidos con stock por color: el nombre y el código del momento de la compra
        hexa = variante.get("hex") if COLOR_HEX.match(str(variante.get("hex") or "")) else None
        return {"hex": hexa, "nombre": variante["nombre"]}
    if not valor:
        return None
    texto = str(valor).strip()
    nombres = {"#d4af37": "Dorado", "#c0c0c0": "Plateado", "#ffd700": "Dorado",
               "#000000": "Negro", "#ffffff": "Blanco"}
    hexa = texto if COLOR_HEX.match(texto) else None
    return {"hex": hexa, "nombre": nombres.get(texto.lower(), texto)}


def _consecuencia(nuevo: str, p: dict, unidades: int) -> str:
    """Qué va a pasar si se confirma el cambio (se muestra antes de hacerlo)."""
    stock_estado = p.get("stock_estado")
    if nuevo == "pagado":
        texto = ("El stock reservado queda descontado del todo y la reserva deja de vencer."
                 if stock_estado == "reservado" else
                 "Este pedido es anterior al sistema de stock: confirmar el pago no cambia el stock.")
        if (p.get("entrega") or {}).get("costo_estado") == "cotizado":
            texto += f" Se cobra {pesos(p.get('total'))}: productos más el envío cotizado."
        return texto
    if nuevo == "preparando":
        return "Indica que empezaste a armar el pedido. El stock no cambia."
    if nuevo == "despachado":
        return "Indica que el paquete ya salió. Después solo queda marcarlo como entregado."
    if nuevo == "entregado":
        return "Es el último paso: después ya no se puede cambiar el estado de este pedido."
    if nuevo == "cancelado":
        if stock_estado in ("reservado", "confirmado"):
            vuelven = f"Las {unidades} unidades vuelven" if unidades != 1 else "La unidad vuelve"
            return f"{vuelven} al stock. Un pedido cancelado no se puede reabrir."
        return ("Este pedido es anterior al sistema de stock: cancelarlo no suma unidades. "
                "Un pedido cancelado no se puede reabrir.")
    return ""


def detalle(p: dict) -> dict:
    """Todo lo que muestra la pantalla de un pedido, ya listo para la plantilla."""
    momento = ahora()
    comprador = p.get("comprador") or {}
    entrega = p.get("entrega") or {}
    estado = p.get("estado")
    items = []
    for it in p.get("items") or []:
        precio = it.get("precio_unitario")
        items.append({
            "nombre": it.get("nombre") or "Producto sin nombre",
            "cantidad": it.get("cantidad"),
            "color": _color(it.get("color"), it.get("variante")),
            "precio": precio,
            "subtotal": it.get("subtotal") if it.get("subtotal") is not None
                        else (precio * it.get("cantidad", 0) if precio is not None else None),
        })
    paso = CAMINO.index(estado) if estado in CAMINO else None
    retiro = entrega.get("metodo") == "retiro"
    siguientes = transiciones_panel(estado)
    # Botón principal: el siguiente paso del camino (en un retiro se salta "despachado")
    principal = None
    for candidato in ("pagado", "preparando", "entregado" if retiro else "despachado", "entregado"):
        if candidato in siguientes:
            principal = candidato
            break
    unidades = sum(int(i.get("cantidad") or 0) for i in p.get("items") or [])
    falta_envio = envio_pendiente(p)
    acciones = [{"estado": e, "texto": BOTONES[e], "principal": e == principal,
                 "peligro": e == "cancelado", "pide_motivo": e == "cancelado",
                 # El servidor rechaza cobrar sin envío definido; el botón lo avisa antes
                 "bloqueo": falta_envio if e == "pagado" else None,
                 "consecuencia": _consecuencia(e, p, unidades)} for e in siguientes]
    acciones.sort(key=lambda a: (not a["principal"], a["peligro"]))
    historial = [{
        "estado": h.get("estado"),
        "estado_nombre": NOMBRES_ESTADO.get(h.get("estado"), h.get("estado")),
        "fecha": h.get("fecha"),
        "motivo": h.get("motivo"),
        "origen": ORIGENES.get(h.get("origen"), h.get("origen") or ""),
        "usuario": h.get("usuario"),
    } for h in p.get("historial") or []]
    # Los cambios del costo de envío se intercalan en el mismo hilo, por fecha
    for e in p.get("envio_historial") or []:
        if e.get("accion") == "aceptado":
            titulo, texto = "Envío aceptado", f"Quien compra aceptó el envío de {pesos(e.get('costo'))}."
        elif e.get("costo_anterior") is None:
            titulo = "Envío cotizado"
            # Antes de cotizar, el total guardado eran solo los productos:
            # no se presenta como un "total anterior".
            texto = (f"Envío: {pesos(e.get('costo'))}. Total: {pesos(e.get('total'))} "
                     f"({pesos(e.get('total_anterior'))} de productos más el envío).")
        else:
            titulo = "Envío corregido"
            texto = (f"Envío: de {pesos(e.get('costo_anterior'))} a {pesos(e.get('costo'))}. "
                     f"Total: de {pesos(e.get('total_anterior'))} a {pesos(e.get('total'))}.")
        historial.append({"estado": "envio", "estado_nombre": titulo, "fecha": e.get("fecha"), "motivo": texto,
                          "origen": ORIGENES.get(e.get("origen"), e.get("origen") or ""),
                          "usuario": e.get("usuario")})
    # Y los correos automáticos y sus reenvíos
    for c in p.get("correos_historial") or []:
        a_quien = "a quien compra" if c.get("destino") == "cliente" else "a la tienda"
        reenvio = "reenviado" if c.get("reenvio") else "enviado"
        if c.get("estado") == "enviado":
            titulo = f"Correo {reenvio} {a_quien}"
            texto = ("Modo de prueba: no salió ningún correo real." if c.get("modo") in ("simulado", "prueba")
                     else None)
        else:
            titulo = f"Correo {a_quien}: no se envió"
            texto = c.get("error")
        historial.append({"estado": "correo", "estado_nombre": titulo, "fecha": c.get("fecha"), "motivo": texto,
                          "origen": ORIGENES.get(c.get("origen"), c.get("origen") or ""),
                          "usuario": c.get("usuario")})
    historial.sort(key=lambda h: _utc(h["fecha"]) if h.get("fecha") else momento)
    telefono = comprador.get("telefono") or p.get("telefono")
    numero_wa = whatsapp(telefono)
    nombre = (comprador.get("nombre") or p.get("nombre") or "").split(" ")[0]
    numero = p.get("numero") or str(p["_id"])
    aviso_envio = None
    if numero_wa and entrega.get("costo_estado") == "cotizado" and entrega.get("costo_aceptado") is False:
        # Mensaje listo para mandar el costo; se edita en WhatsApp antes de enviarlo
        aviso_envio = "https://wa.me/{}?text={}".format(numero_wa, quote(
            f"¡Hola{' ' + nombre if nombre else ''}! El envío de tu pedido {numero} cuesta "
            f"{pesos(p.get('costo_envio'))}. El total queda en {pesos(p.get('total'))} "
            f"({pesos(p.get('subtotal'))} de productos más el envío). ¿Lo confirmás?"))
    email = comprador.get("email")
    aviso_correo = None
    if email and entrega.get("costo_estado") == "cotizado" and entrega.get("costo_aceptado") is False:
        aviso_correo = mailto(email, f"Costo de envío de tu pedido {numero}", (
            f"¡Hola{' ' + nombre if nombre else ''}!\n\nEl envío de tu pedido {numero} cuesta "
            f"{pesos(p.get('costo_envio'))}. El total queda en {pesos(p.get('total'))} "
            f"({pesos(p.get('subtotal'))} de productos más el envío).\n\n¿Lo confirmás?\n"))
    notas = sorted(p.get("notas_internas") or [], key=lambda n: n.get("fecha") or momento, reverse=True)
    return {
        "_id": str(p["_id"]),
        "numero": p.get("numero") or str(p["_id"]),
        "ref": p.get("numero") or str(p["_id"]),
        "creado": p.get("creado") or p["_id"].generation_time,
        "actualizado": p.get("actualizado"),
        "estado": estado,
        "estado_nombre": NOMBRES_ESTADO.get(estado, estado or "Sin estado"),
        "final": not TRANSICIONES.get(estado or "", set()),
        "camino": [{"estado": e, "nombre": NOMBRES_ESTADO[e],
                    "hecho": paso is not None and i < paso, "actual": e == estado,
                    "salteado": retiro and e == "despachado"}
                   for i, e in enumerate(CAMINO)],
        "fuera_del_camino": estado not in CAMINO,
        "acciones": acciones,
        "atencion": atencion(p, momento),
        "stock_estado": p.get("stock_estado"),
        "reserva_vence": p.get("reserva_vence"),
        "cliente": {
            "nombre": comprador.get("nombre") or p.get("nombre"),
            "telefono": telefono,
            "whatsapp": f"https://wa.me/{numero_wa}" if numero_wa else None,
            "email": email,
            "dni": comprador.get("dni"),
            # Abre el programa de correo con el destinatario y el número de pedido
            "responder": mailto(email, f"Tu pedido {numero} en {config.CORREO_NOMBRE}",
                                f"¡Hola{' ' + nombre if nombre else ''}!\n\nTe escribimos por tu pedido {numero}.\n\n")
                         if email else None,
        },
        "correos": estado_correos(p, momento),
        "productos": items,
        "precios_completos": all(i["precio"] is not None for i in items),
        "subtotal": p.get("subtotal"),
        "costo_envio": p.get("costo_envio"),
        "total": p.get("total"),
        "total_pendiente": entrega.get("costo_estado") == "a_cotizar",
        "entrega": {
            "metodo": entrega.get("metodo"),
            "nombre": entrega.get("nombre"),
            # Pedidos anteriores a la etapa E (Andreani): se muestran como se guardaron
            "anterior": entrega.get("proveedor") == "andreani" or str(entrega.get("metodo") or "").startswith("andreani"),
            "dentro_circunvalacion": bool(entrega.get("dentro_circunvalacion")),
            "direccion": entrega.get("direccion") or {},
            "costo_estado": entrega.get("costo_estado"),
            "costo": entrega.get("costo"),
            "costo_aceptado": entrega.get("costo_aceptado"),
            "cotizacion": entrega.get("cotizacion"),
            # Se puede cargar o corregir el costo mientras el pedido espera el pago
            "cotizable": estado == "pendiente_pago" and entrega.get("costo_estado") in COTIZABLES
                         and p.get("subtotal") is not None,
            "aviso_whatsapp": aviso_envio,
            "aviso_correo": aviso_correo,
        } if entrega else None,
        "total_original": p.get("total_original"),
        "nota_cliente": p.get("notas"),
        "notas_internas": notas,
        "historial": historial,
        "origen": p.get("origen"),
    }


async def agregar_nota(pedido_id: ObjectId, texto: str, usuario: str) -> dict | None:
    """Suma una nota interna. Nunca modifica ni borra las anteriores."""
    nota = {"id": ObjectId(), "texto": texto, "fecha": ahora(), "usuario": usuario}
    resultado = await db.pedidos.update_one(
        {"$and": [de_la_tienda(), {"_id": pedido_id},
                  {f"notas_internas.{MAXIMO_NOTAS - 1}": {"$exists": False}}]},
        {"$push": {"notas_internas": nota}},
    )
    return nota if resultado.modified_count == 1 else None


# ---------------------------------------------------------------------------
# Tablero del inicio
# ---------------------------------------------------------------------------
def _inicio_de_mes(momento: datetime) -> tuple[datetime, datetime]:
    local = momento.astimezone(ARGENTINA)
    inicio = datetime(local.year, local.month, 1, tzinfo=ARGENTINA)
    fin = datetime(local.year + (local.month == 12), local.month % 12 + 1, 1, tzinfo=ARGENTINA)
    return inicio.astimezone(timezone.utc), fin.astimezone(timezone.utc)


async def ventas_del_mes(momento: datetime | None = None) -> dict:
    """Pedidos con el pago confirmado este mes (hora de Argentina).

    Cuenta la fecha en que se confirmó el pago (la primera vez que el pedido
    pasó a "pagado" en su historial; si no la tiene, la fecha de creación).
    Solo pedidos que hoy siguen pagados, en preparación, despachados o
    entregados: un pedido pagado y después cancelado no cuenta.
    """
    momento = momento or ahora()
    inicio, fin = _inicio_de_mes(momento)
    fecha_pago = {"$ifNull": [
        {"$min": {"$map": {
            "input": {"$filter": {"input": {"$ifNull": ["$historial", []]}, "as": "h",
                                  "cond": {"$eq": ["$$h.estado", "pagado"]}}},
            "as": "h", "in": "$$h.fecha"}}},
        "$creado"]}
    resultado = await (await db.pedidos.aggregate([
        {"$match": {"$and": [de_la_tienda(), {"estado": {"$in": list(PAGADOS)}}]}},
        {"$addFields": {"_fecha_pago": fecha_pago}},
        {"$match": {"_fecha_pago": {"$gte": inicio, "$lt": fin}}},
        {"$group": {"_id": None, "total": {"$sum": {"$ifNull": ["$total", 0]}},
                    "envios": {"$sum": {"$ifNull": ["$costo_envio", 0]}}, "pedidos": {"$sum": 1}}},
    ])).to_list()
    datos = resultado[0] if resultado else {"total": 0, "envios": 0, "pedidos": 0}
    return {"total": datos["total"], "envios": datos["envios"], "pedidos": datos["pedidos"],
            "mes": nombre_mes(momento)}


async def reservas_por_vencer(momento: datetime | None = None, limite: int = 5) -> dict:
    momento = momento or ahora()
    consulta = {"$and": [de_la_tienda(), {
        "estado": "pendiente_pago", "stock_estado": "reservado",
        "reserva_vence": {"$ne": None, "$lte": momento + timedelta(hours=config.RESERVA_AVISO_HORAS)}}]}
    cantidad = await db.pedidos.count_documents(consulta)
    pedidos = await db.pedidos.find(consulta, PROYECCION_LISTA).sort("reserva_vence", 1).limit(limite).to_list()
    return {"cantidad": cantidad,
            "pedidos": [{**_fila(p, momento), "vence": p["reserva_vence"],
                         "vence_en": relativo(p["reserva_vence"], momento)} for p in pedidos]}


def _tiene_fotos(producto: dict) -> bool:
    from servicios.productos import tiene_fotos   # import tardío: productos importa auditoría
    return tiene_fotos(producto)


async def stock(momento: datetime | None = None) -> dict:
    """Productos sin stock, con stock bajo y sin fotos.

    `reservadas`: unidades apartadas por pedidos que esperan el pago. Ya están
    descontadas del stock; si el pedido vence o se cancela, vuelven.
    """
    from servicios.productos import activa, variantes_de
    productos = await db.productos.find(
        {"$and": [de_la_tienda(), {"estado": {"$ne": "archivado"}}]},
        {"nombre": 1, "stock": 1, "fotos": 1, "imagenes": 1, "categoria": 1, "variantes": 1}).limit(1000).to_list()
    apartadas = await (await db.pedidos.aggregate([
        {"$match": {"$and": [de_la_tienda(), {"estado": "pendiente_pago", "stock_estado": "reservado"}]}},
        {"$unwind": "$items"},
        {"$group": {"_id": {"p": "$items.producto_id", "v": "$items.variante.id"}, "n": {"$sum": "$items.cantidad"}}},
    ])).to_list()
    reservadas = {(str(a["_id"].get("p")), a["_id"].get("v")): a["n"] for a in apartadas}

    # Una ficha por producto, o una por color habilitado si el producto tiene stock por color
    fichas = []
    for p in productos:
        base = {"id": str(p["_id"]), "nombre": p.get("nombre") or "Producto sin nombre", "categoria": p.get("categoria")}
        colores = [v for v in variantes_de(p) if activa(v)]
        if colores:
            fichas += [{**base, "color": v.get("nombre"), "hex": v.get("hex"), "stock": int(v.get("stock") or 0),
                        "reservadas": reservadas.get((base["id"], v["id"]), 0)} for v in colores]
        elif not variantes_de(p):
            fichas.append({**base, "color": None, "stock": int(p.get("stock") or 0),
                           "reservadas": reservadas.get((base["id"], None), 0)})

    orden = lambda f: (f["stock"], f["nombre"].lower(), (f.get("color") or "").lower())  # noqa: E731
    sin_stock = sorted((f for f in fichas if f["stock"] <= 0), key=orden)
    bajo = sorted((f for f in fichas if 0 < f["stock"] <= config.STOCK_BAJO), key=orden)
    sin_fotos = sorted(({"id": str(p["_id"]), "nombre": p.get("nombre") or "Producto sin nombre", "color": None}
                        for p in productos if not _tiene_fotos(p)), key=lambda f: f["nombre"].lower())
    return {"total": len(productos), "sin_stock": sin_stock, "bajo": bajo, "sin_fotos": sin_fotos,
            "umbral": config.STOCK_BAJO}


async def tablero(*, con_pedidos: bool, con_productos: bool) -> dict:
    momento = ahora()
    datos: dict = {"momento": momento}
    if con_pedidos:
        cuentas = await conteos()
        a_cotizar = await db.pedidos.count_documents({"$and": [de_la_tienda(), {
            "estado": "pendiente_pago", "entrega.costo_estado": "a_cotizar"}]})
        por_aceptar = await db.pedidos.count_documents({"$and": [de_la_tienda(), {
            "estado": "pendiente_pago", "entrega.costo_estado": "cotizado", "entrega.costo_aceptado": False}]})
        ultimos = await db.pedidos.find(de_la_tienda(), PROYECCION_LISTA).sort(
            [("creado", -1), ("_id", -1)]).limit(6).to_list()
        datos.update({
            "conteos": cuentas,
            "camino": [{"estado": e, "nombre": NOMBRES_ESTADO[e], "n": cuentas.get(e, 0)} for e in CAMINO],
            "cerrados": {e: cuentas.get(e, 0) for e in ("cancelado", "vencido")},
            "por_vencer": await reservas_por_vencer(momento),
            "a_cotizar": a_cotizar,
            "por_aceptar": por_aceptar,
            "ventas": await ventas_del_mes(momento),
            "ultimos": [_fila(p, momento) for p in ultimos],
        })
    if con_productos:
        datos["stock"] = await stock(momento)
    return datos
