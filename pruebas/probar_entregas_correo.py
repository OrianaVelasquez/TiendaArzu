"""Pruebas de la etapa E: entregas manuales y correos automáticos.

Usan una base DESCARTABLE en el mismo cluster (nunca "mi_tienda"): se crea al
empezar y se elimina al terminar. Toman una "huella" de la base real antes y
después para comprobar que no cambió ni un documento.

Ningún correo sale de esta computadora: el transporte de correo es el de
prueba (en memoria) y la Gmail API se prueba contra un servidor falso
(httpx.MockTransport) con credenciales inventadas. No hay conexión a Google.

    .venv/Scripts/python.exe pruebas/probar_entregas_correo.py
"""

import asyncio
import base64
import email
import hashlib
import logging
import os
import re
import sys
import uuid
from datetime import timedelta
from email import policy
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

BASE = f"arzu_pruebas_{uuid.uuid4().hex[:8]}"
os.environ["MONGODB_DB"] = BASE
os.environ["CORREO_MODO"] = "prueba"   # correos en memoria: nunca sale nada
# Límite de pedidos por IP muy alto: las pruebas crean muchos pedidos desde la misma IP
os.environ["PEDIDOS_POR_IP_15_MIN"] = os.environ["PEDIDOS_POR_IP_DIA"] = "100000"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
from bson import ObjectId, json_util  # noqa: E402

import config  # noqa: E402
from database import db  # noqa: E402
from main import app  # noqa: E402
from security import hashear  # noqa: E402
from servicios import acceso, auditoria, correo, panel_pedidos  # noqa: E402
from servicios import pedidos as servicio  # noqa: E402

assert db.name == BASE and BASE != "mi_tienda"

ORIGEN = "https://prueba"
CLAVE_DUENA = "Collares de Perlas 2026"
CLAVE_EDITOR = "Pulseras Tejidas 2026"
CORREO_TIENDA = "tienda@ejemplo.com"
resultados = []


def comprobar(nombre, condicion, detalle=""):
    resultados.append((nombre, bool(condicion)))
    print(("OK   " if condicion else "FALLA"), nombre, detalle if not condicion else "")


def cliente(ip="127.0.0.1", origen=ORIGEN):
    transporte = httpx.ASGITransport(app=app, client=(ip, 5000))
    cabeceras = {"Origin": origen} if origen else {}
    return httpx.AsyncClient(transport=transporte, base_url=ORIGEN, headers=cabeceras)


async def ingresar(c, usuario, password):
    r = await c.post("/admin/api/ingresar", json={"usuario": usuario, "password": password})
    assert r.status_code == 200, r.text
    pagina = await c.get("/admin")
    return re.search(r'<meta name="csrf" content="([^"]+)"', pagina.text).group(1)


async def producto(nombre, stock, precio=1000, **extra):
    r = await db.productos.insert_one({"nombre": nombre, "categoria": "aros", "tipo": None, "precio": precio,
                                       "colores": [], "fotos": [], "stock": stock, **extra})
    return str(r.inserted_id)


async def stock_de(pid):
    return (await db.productos.find_one({"_id": ObjectId(pid)}))["stock"]


MOTO = {"metodo": "moto", "dentro_circunvalacion": True,
        "direccion": {"calle": "Bv. San Juan", "numero": "450", "piso": "3", "departamento": "A",
                      "referencias": "Barrio Centro"}}
RETIRO = {"metodo": "retiro"}
OTRA = {"metodo": "otra_localidad", "direccion": {
    "codigo_postal": "4400", "provincia": "Salta", "localidad": "Salta", "calle": "Caseros", "numero": "100"}}


def compra(*items, entrega=None, nombre="Clienta Prueba", email_="clienta@ejemplo.com", **extra):
    datos = {"nombre": nombre, "telefono": "351 234 5678", "email": email_, "entrega": entrega or RETIRO,
             "items": [dict(zip(("producto_id", "cantidad", "variante_id"), i)) for i in items]}
    datos.update(extra)
    return datos


async def pedido(numero):
    return await db.pedidos.find_one({"numero": numero})


def partes(mensaje):
    """(texto, html) de un EmailMessage."""
    texto = mensaje.get_body(preferencelist=("plain",)).get_content()
    html = mensaje.get_body(preferencelist=("html",)).get_content()
    return texto, html


def de_pedido(transporte, numero):
    return [m for m in transporte.enviados if numero in str(m["Subject"])]


async def huella_real():
    """SHA-256 de todos los documentos de la base real (solo lectura)."""
    from pymongo import AsyncMongoClient
    otro = AsyncMongoClient(os.environ["MONGODB_URL"])
    real = otro["mi_tienda"]
    resumen = {}
    for nombre in sorted(await real.list_collection_names()):
        documentos = await real[nombre].find({}).sort("_id", 1).to_list()
        resumen[nombre] = hashlib.sha256(json_util.dumps(documentos, sort_keys=True).encode()).hexdigest()
    await otro.close()
    return resumen


class Registros(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lineas = []

    def emit(self, registro):
        self.lineas.append(registro.getMessage())


async def main():
    huella_antes = await huella_real()
    await acceso.asegurar_indices()
    await servicio.asegurar_indices()
    await db.usuarios.insert_one({"username": "duena_prueba", "password": hashear(CLAVE_DUENA),
                                  "rol": "duena", "tienda_id": config.TIENDA_ID})
    await db.usuarios.insert_one({"username": "editor_prueba", "password": hashear(CLAVE_EDITOR),
                                  "rol": "editor", "tienda_id": config.TIENDA_ID})
    config.CORREO_TIENDA = CORREO_TIENDA
    config.SITIO_URL = "https://arzu.ejemplo"

    # ------------------------------------------------- sin credenciales reales
    transporte = correo.actual()
    comprobar("las pruebas usan el correo de prueba en memoria (sin red ni archivos)",
              isinstance(transporte, correo.Simulado) and transporte.modo == "prueba" and transporte.carpeta is None)
    comprobar("sin credenciales de Gmail: no se elige la Gmail API",
              not isinstance(correo._elegir(), correo.GmailAPI))
    guardado = (config.CORREO_MODO, config.EN_PRODUCCION, config.GMAIL_CLIENT_ID, config.GMAIL_CLIENT_SECRET,
                config.GMAIL_REFRESH_TOKEN, config.CORREO_REMITENTE)
    try:
        config.GMAIL_CLIENT_ID = config.GMAIL_CLIENT_SECRET = config.GMAIL_REFRESH_TOKEN = ""
        config.CORREO_MODO = "gmail"
        elegido = correo._elegir()
        comprobar("modo gmail sin credenciales → desactivado, sin intentar conectarse",
                  isinstance(elegido, correo.Desactivado) and "credenciales" in elegido.motivo)
        config.CORREO_MODO, config.EN_PRODUCCION = "", True
        comprobar("producción sin credenciales → desactivado", isinstance(correo._elegir(), correo.Desactivado))
        config.EN_PRODUCCION = False
        dev = correo._elegir()
        comprobar("desarrollo sin modo → simulado en carpeta local (ignorada por Git)",
                  isinstance(dev, correo.Simulado) and dev.carpeta is not None and dev.modo == "simulado")
        config.CORREO_MODO = "gmail"
        config.GMAIL_CLIENT_ID, config.GMAIL_CLIENT_SECRET = "id-inventado", "secreto-inventado"
        config.GMAIL_REFRESH_TOKEN, config.CORREO_REMITENTE = "token-inventado", "tienda@ejemplo.com"
        comprobar("con las cuatro variables → Gmail API", isinstance(correo._elegir(), correo.GmailAPI))
    finally:
        (config.CORREO_MODO, config.EN_PRODUCCION, config.GMAIL_CLIENT_ID, config.GMAIL_CLIENT_SECRET,
         config.GMAIL_REFRESH_TOKEN, config.CORREO_REMITENTE) = guardado
    comprobar("el transporte de las pruebas sigue siendo el de memoria", correo.actual() is transporte)

    registros = Registros()
    logging.getLogger("arzu.correo").addHandler(registros)
    logging.getLogger("arzu.correo").setLevel(logging.INFO)

    aros = await producto("Aros Celestes", 10, precio=12500, variantes=[
        {"id": "v0000000a", "nombre": "Dorado", "hex": "#d4af37", "stock": 6, "activa": True, "orden": 0},
        {"id": "v0000000b", "nombre": "Plateado", "hex": "#c0c0c0", "stock": 4, "activa": True, "orden": 1}])
    pulsera = await producto("Pulsera <i>Amber</i>", 5, precio=8000)
    collar = await producto("Collar Luna", 20, precio=15000)

    async with cliente(origen=None) as tienda:
        # ------------------------------------------------------ página y textos
        r = await tienda.get("/checkout")
        # Solo la sección del checkout: el pie común muestra el contenido de marca (fuera de esta etapa)
        pagina = r.text[r.text.index('<section class="pago'):r.text.index("</section>", r.text.index('<section class="pago'))]
        comprobar("checkout: ofrece moto, retiro y otra localidad",
                  all(f'value="{m}"' in pagina for m in ("moto", "retiro", "otra_localidad")))
        comprobar("checkout: ya no ofrece Andreani ni Correo Argentino",
                  "andreani" not in pagina.lower() and "correo argentino" not in pagina.lower())
        comprobar("checkout: sin textos de medios de pago integrados",
                  not any(x in pagina for x in ("Débito", "débito", "Crédito", "crédito", "tarjeta")))
        comprobar("checkout: el DNI es opcional y el teléfono obligatorio sin exigir WhatsApp",
                  re.search(r'<input id="dni"[^>]*>', pagina) and "required" not in re.search(r'<input id="dni"[^>]*>', pagina).group(0)
                  and "DNI <span class=\"dato__opcional\">(opcional)</span>" in pagina
                  and "required" in re.search(r'<input id="telefono"[^>]*>', pagina).group(0)
                  and "Teléfono o WhatsApp" not in pagina)
        comprobar("checkout: sin COSTO_ENVIO_MOTO la moto figura «A cotizar»",
                  re.search(r'value="moto".*?metodo__costo">A cotizar<', pagina, re.S) is not None)
        comprobar("checkout: avisa que no hay que pagar hasta recibir el correo", "No hagas ningún pago" in pagina)
        r = await tienda.get("/carrito")
        principal = r.text[r.text.index("<main"):r.text.index("</main>")] if "<main" in r.text else r.text
        comprobar("carrito: el paso de compra ya no menciona Andreani", r.status_code == 200 and "Andreani" not in principal)
        r = await tienda.get("/static/js/checkout.js")
        comprobar("checkout.js: sin consultas de sucursales de Andreani",
                  "sucursal" not in r.text.lower() and "andreani" not in r.text.lower())

        # ------------------------------------------------------------ importes
        r = await tienda.post("/checkout/resumen", json={"items": [{"producto_id": collar, "cantidad": 1}], "metodo": "moto"})
        d = r.json()
        comprobar("resumen moto sin tarifa: envío a cotizar y total a confirmar",
                  d["envio"]["estado"] == "a_cotizar" and d["total"] is None and d["subtotal"] == 15000)
        config.COSTO_ENVIO_MOTO = 3500
        try:
            r = await tienda.post("/checkout/resumen", json={"items": [{"producto_id": collar, "cantidad": 1}], "metodo": "moto"})
            d = r.json()
            comprobar("resumen moto con COSTO_ENVIO_MOTO: tarifa fija, total = productos + moto",
                      d["envio"] == {**d["envio"], "estado": "tarifa_fija", "costo": 3500}
                      and d["total"] == 18500 and d["total_confirmado"] is True, d)
            pagina = (await tienda.get("/checkout")).text
            comprobar("checkout: muestra la tarifa fija de la moto", "$ 3.500" in pagina)
            r = await tienda.post("/checkout/pedidos", json=compra((collar, 1), entrega=MOTO, total_esperado=18500))
            d = r.json()
            comprobar("pedido moto con tarifa: 201, envío 3500 y total 18500",
                      r.status_code == 201 and d["costo_envio"] == 3500 and d["total"] == 18500
                      and d["total_confirmado"] is True and d["entrega"]["costo_estado"] == "tarifa_fija", r.text)
            n_moto = d["numero"]
        finally:
            config.COSTO_ENVIO_MOTO = None
        doc = await pedido(n_moto)
        comprobar("moto: dirección de Córdoba capital y declaración de Circunvalación guardadas",
                  doc["entrega"]["direccion"]["localidad"] == "Córdoba" and doc["entrega"]["direccion"]["provincia"] == "Córdoba"
                  and doc["entrega"]["dentro_circunvalacion"] is True and doc["entrega"]["nombre"] == "Envío en moto en Córdoba capital")

        r = await tienda.post("/checkout/pedidos", json=compra((pulsera, 1), entrega=RETIRO, dni=""))
        d = r.json()
        comprobar("retiro: sin costo, total conocido, sin DNI", r.status_code == 201 and d["costo_envio"] == 0
                  and d["total"] == 8000 and d["total_confirmado"] is True)
        n_retiro = d["numero"]
        comprobar("retiro: no guarda dirección", (await pedido(n_retiro))["entrega"]["direccion"] is None)

        r = await tienda.post("/checkout/pedidos", json=compra((aros, 2, "v0000000a"), entrega=OTRA, dni="30.123.456",
                                                                 notas="<img src=x onerror=alert(1)> para regalo"))
        d = r.json()
        comprobar("otra localidad: envío a cotizar y total a confirmar (nunca 25000 como total final)",
                  r.status_code == 201 and d["subtotal"] == 25000 and d["costo_envio"] is None and d["total"] is None
                  and d["total_confirmado"] is False, r.text)
        n_otra = d["numero"]
        comprobar("stock del color reservado una sola vez (6 → 4)",
                  (await db.productos.find_one({"_id": ObjectId(aros)}))["variantes"][0]["stock"] == 4)

        # Importes del navegador: se ignoran; un subtotal distinto al real se rechaza
        antes = await db.pedidos.count_documents({})
        r = await tienda.post("/checkout/pedidos", json=compra((collar, 1), entrega=OTRA, subtotal_esperado=1))
        comprobar("subtotal visto distinto (envío a cotizar) → 409 sin crear pedido",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "total_cambio"
                  and await db.pedidos.count_documents({}) == antes)
        r = await tienda.post("/checkout/pedidos", json={**compra((collar, 1), entrega=RETIRO), "total": 1,
                                                         "costo_envio": 999, "subtotal": 1})
        comprobar("los importes que manda el navegador se ignoran", r.status_code == 201 and r.json()["total"] == 15000)
        await servicio.cambiar_estado(ObjectId(r.json()["id"]), "cancelado", usuario="pruebas")
        r = await tienda.post("/checkout/pedidos", json=compra((collar, 1), dni="123"))
        comprobar("DNI escrito pero inválido → 422", r.status_code == 422)
        r = await tienda.post("/checkout/pedidos", json=compra((collar, 1), telefono=""))
        comprobar("sin teléfono → 422", r.status_code == 422)

    # ----------------------------------------------------------------- correos
    m_otra = de_pedido(transporte, n_otra)
    asuntos = sorted(str(m["Subject"]) for m in m_otra)
    comprobar("se generan dos correos por pedido, con los asuntos pedidos",
              asuntos == [f"Nuevo pedido {n_otra}", f"Recibimos tu pedido {n_otra}"], asuntos)
    al_cliente = next(m for m in m_otra if str(m["Subject"]).startswith("Recibimos"))
    a_la_tienda = next(m for m in m_otra if str(m["Subject"]).startswith("Nuevo"))
    comprobar("correo al cliente: va a quien compró y se responde a la tienda",
              al_cliente["To"].addresses[0].addr_spec == "clienta@ejemplo.com"
              and al_cliente["Reply-To"].addresses[0].addr_spec == (config.CORREO_REMITENTE or correo.REMITENTE_SIMULADO))
    comprobar("correo a la tienda: va a la tienda con Reply-To de quien compró",
              a_la_tienda["To"].addresses[0].addr_spec == CORREO_TIENDA
              and a_la_tienda["Reply-To"].addresses[0].addr_spec == "clienta@ejemplo.com")
    texto, html = partes(al_cliente)
    for nombre, condicion in [
        ("número", n_otra in texto), ("producto y color", "Aros Celestes (Dorado)" in texto),
        ("cantidad", "x 2" in texto), ("subtotal", "Productos: $ 25.000" in texto),
        ("modalidad", "Envío a otra localidad o provincia" in texto), ("dirección", "Caseros 100" in texto and "Salta, Salta (4400)" in texto),
        ("envío a cotizar", "Envío: A cotizar" in texto), ("total a confirmar", "Total: A confirmar" in texto),
        ("recibimos el pedido", "Recibimos tu pedido" in texto),
        ("el pago no está confirmado", "Todavía no confirmamos el pago" in texto),
        ("el total no está confirmado", "el total tampoco está confirmado" in texto),
        ("la tienda escribe por este medio", "por este mismo medio" in texto),
        ("no pagar todavía", "No hagas ningún pago hasta recibir nuestras indicaciones" in texto),
        ("se puede responder", "Podés responder a este correo" in texto),
    ]:
        comprobar(f"correo al cliente: {nombre}", condicion)
    comprobar("correo al cliente: no dice que el pago o la compra estén confirmados",
              not re.search(r"pago (está )?confirmado|compra (finalizada|confirmada)|pedido confirmado", texto + html, re.I))
    comprobar("correo al cliente: no incluye el DNI", "30123456" not in texto + html)
    comprobar("correo al cliente: la versión HTML dice lo mismo",
              "No hagas ningún pago hasta recibir nuestras indicaciones" in html and "A confirmar" in html)
    texto_t, html_t = partes(a_la_tienda)
    for nombre, condicion in [
        ("nombre", "Clienta Prueba" in texto_t), ("correo", "clienta@ejemplo.com" in texto_t),
        ("teléfono", "351 234 5678" in texto_t), ("DNI cuando lo hay", "DNI: 30123456" in texto_t),
        ("productos con color y cantidad", "Aros Celestes (Dorado) x 2 a $ 12.500: $ 25.000" in texto_t),
        ("subtotal", "Productos: $ 25.000" in texto_t), ("modalidad", "Envío a otra localidad o provincia" in texto_t),
        ("dirección completa", "Caseros 100" in texto_t and "Salta, Salta (4400)" in texto_t),
        ("envío pendiente", "Envío: A cotizar" in texto_t), ("total pendiente", "Total: A confirmar" in texto_t),
        ("número", n_otra in texto_t),
        ("enlace al panel", f"https://arzu.ejemplo/admin/pedidos/{n_otra}" in texto_t
         and f'href="https://arzu.ejemplo/admin/pedidos/{n_otra}"' in html_t),
    ]:
        comprobar(f"correo a la tienda: {nombre}", condicion)

    m_moto = de_pedido(transporte, n_moto)
    t_moto = partes(next(m for m in m_moto if str(m["Subject"]).startswith("Recibimos")))[0]
    comprobar("moto con tarifa: el correo muestra envío y total, sin «A confirmar»",
              "Envío: $ 3.500" in t_moto and "Total: $ 18.500" in t_moto and "A confirmar" not in t_moto
              and "el total tampoco está confirmado" not in t_moto)
    t_moto_t = partes(next(m for m in m_moto if str(m["Subject"]).startswith("Nuevo")))[0]
    comprobar("moto: el aviso a la tienda pide verificar Circunvalación", "dentro de Circunvalación" in t_moto_t)
    t_retiro = partes(next(m for m in de_pedido(transporte, n_retiro) if str(m["Subject"]).startswith("Recibimos")))[0]
    comprobar("retiro: sin costo y coordinación del retiro",
              "Envío: Sin costo" in t_retiro and "Total: $ 8.000" in t_retiro and "punto exacto de retiro" in t_retiro)
    comprobar("retiro sin DNI: el aviso a la tienda no muestra DNI",
              "DNI" not in partes(next(m for m in de_pedido(transporte, n_retiro) if str(m["Subject"]).startswith("Nuevo")))[0])

    doc = await pedido(n_otra)
    comprobar("el pedido registra cada correo: enviado, modo de prueba, un intento",
              all(doc["correos"][d]["estado"] == "enviado" and doc["correos"][d]["modo"] == "prueba"
                  and doc["correos"][d]["intentos"] == 1 and doc["correos"][d]["enviado"] for d in ("cliente", "tienda")),
              doc.get("correos"))
    comprobar("y deja dos entradas en el historial de correos", len(doc.get("correos_historial", [])) == 2)

    # Escape del contenido y cabeceras seguras
    async with cliente(origen=None) as tienda:
        r = await tienda.post("/checkout/pedidos", json=compra(
            (pulsera, 1), nombre="Ana <script>alert(1)</script>\r\nBcc: espia@ejemplo.com", entrega=RETIRO,
            notas='<a href="https://malo.ejemplo">clic</a>'))
    comprobar("nombre con etiquetas y saltos de línea: el pedido se crea igual", r.status_code == 201, r.text)
    n_xss = r.json()["numero"]
    m_xss = de_pedido(transporte, n_xss)
    _, html_c = partes(next(m for m in m_xss if str(m["Subject"]).startswith("Recibimos")))
    _, html_t = partes(next(m for m in m_xss if str(m["Subject"]).startswith("Nuevo")))
    comprobar("HTML: el nombre y la nota se escapan (sin etiquetas activas)",
              "<script>" not in html_c + html_t and "&lt;script&gt;" in html_t
              and '<a href="https://malo.ejemplo">' not in html_t and "&lt;a href=" in html_t)
    comprobar("HTML: el nombre del producto también se escapa", "<i>Amber</i>" not in html_t and "&lt;i&gt;Amber" in html_t)
    comprobar("cabeceras: un salto de línea en el nombre no agrega destinatarios",
              all(m.get("Bcc") is None and len(m["To"].addresses) == 1 for m in m_xss)
              and all("\n" not in str(m["To"]) and "\n" not in str(m["Reply-To"]) for m in m_xss))
    texto_otra, html_otra = partes(a_la_tienda)
    comprobar("la nota con <img> llega escapada a la tienda",
              "<img" not in html_otra and "&lt;img src=x" in html_otra)

    # Reintento de la misma compra: no duplica pedido ni correos
    async with cliente(origen=None) as tienda:
        clave = {"Idempotency-Key": "etapa-e-reintento-1"}
        s0 = await stock_de(collar)
        r1 = await tienda.post("/checkout/pedidos", json=compra((collar, 1)), headers=clave)
        r2 = await tienda.post("/checkout/pedidos", json=compra((collar, 1)), headers=clave)
        n_rep = r1.json()["numero"]
        comprobar("reintento con la misma clave: el mismo pedido y una sola reserva",
                  r1.json()["id"] == r2.json()["id"] and await stock_de(collar) == s0 - 1)
        comprobar("reintento: los correos no se duplican (uno a cada destino)",
                  len(de_pedido(transporte, n_rep)) == 2, [str(m["Subject"]) for m in de_pedido(transporte, n_rep)])
    antes = len(transporte.enviados)
    await asyncio.gather(*[correo.enviar_confirmaciones((await pedido(n_rep))["_id"]) for _ in range(6)])
    comprobar("seis envíos automáticos simultáneos de un pedido ya enviado: ninguno sale", len(transporte.enviados) == antes)
    # Pedido con correos sin enviar: varios procesos a la vez → uno solo por destino
    await db.pedidos.update_one({"numero": n_rep}, {"$set": {"correos": correo.estado_inicial()["correos"]}})
    await asyncio.gather(*[correo.enviar_confirmaciones((await pedido(n_rep))["_id"]) for _ in range(6)])
    comprobar("seis envíos simultáneos de un pedido pendiente: exactamente uno por destino",
              len(transporte.enviados) == antes + 2, len(transporte.enviados) - antes)

    # ------------------------------------------------- fallas del proveedor
    transporte.fallar = "Gmail no pudo enviarlo ahora (código 503). Probá reenviarlo más tarde."
    async with cliente(origen=None) as tienda:
        r = await tienda.post("/checkout/pedidos", json=compra((collar, 1), entrega=OTRA))
    transporte.fallar = None
    comprobar("si el correo falla, el pedido igual se guarda (201)", r.status_code == 201)
    n_falla = r.json()["numero"]
    doc = await pedido(n_falla)
    comprobar("…y queda registrado como fallido con el motivo",
              doc["correos"]["cliente"]["estado"] == "fallido" and "503" in doc["correos"]["cliente"]["error"]
              and doc["correos"]["cliente"]["ultimo_intento"] and doc["estado"] == "pendiente_pago")
    comprobar("…y el panel lo marca para atender",
              any(m["clave"] == "correo" for m in panel_pedidos.atencion(doc)))

    correo.usar(correo.Desactivado("Faltan las credenciales de Gmail: el correo no se envió."))
    async with cliente(origen=None) as tienda:
        r = await tienda.post("/checkout/pedidos", json=compra((collar, 1)))
    correo.usar(transporte)
    n_sin = r.json()["numero"]
    doc = await pedido(n_sin)
    comprobar("sin correo configurado: el pedido se crea y queda «sin configurar»",
              r.status_code == 201 and doc["correos"]["cliente"]["estado"] == "sin_configurar"
              and doc["correos"]["tienda"]["estado"] == "sin_configurar")

    texto_logs = "\n".join(registros.lineas)
    comprobar("los registros del servidor no tienen correos, teléfonos ni direcciones",
              registros.lineas and not re.search(r"@|351 ?234|Caseros|Bv\. San Juan|Clienta", texto_logs), texto_logs[:300])
    comprobar("los registros sí dicen número de pedido y resultado", n_falla in texto_logs and "fallido" in texto_logs)

    # -------------------------------------------- Gmail API contra un servidor falso
    pedidos_http = []

    def responder(estado_token=200, estados_envio=(200,)):
        cola = list(estados_envio)

        def manejador(request: httpx.Request):
            pedidos_http.append(request)
            if request.url.host == "oauth2.googleapis.com":
                if estado_token != 200:
                    return httpx.Response(estado_token, json={"error": "invalid_grant", "email": "clienta@ejemplo.com"})
                return httpx.Response(200, json={"access_token": f"acceso-{len(pedidos_http)}", "expires_in": 3600})
            codigo = cola.pop(0) if cola else 200
            if codigo == 200:
                return httpx.Response(200, json={"id": "msg-falso-1"})
            return httpx.Response(codigo, json={"error": {"message": "rechazado para clienta@ejemplo.com"}})
        return httpx.MockTransport(manejador)

    gmail = correo.GmailAPI("id-inventado", "secreto-inventado", "token-inventado", transporte_http=responder())
    mensaje = correo.armar(await pedido(n_otra), "cliente")
    identificador = await gmail.enviar(mensaje)
    token_req, envio_req = pedidos_http[0], pedidos_http[1]
    formulario = parse_qs(token_req.content.decode())
    comprobar("Gmail API: pide el token por OAuth2 con el refresh token",
              str(token_req.url) == "https://oauth2.googleapis.com/token" and token_req.method == "POST"
              and formulario.get("grant_type") == ["refresh_token"] and formulario.get("refresh_token") == ["token-inventado"])
    cuerpo = __import__("json").loads(envio_req.content)
    recuperado = email.message_from_bytes(base64.urlsafe_b64decode(cuerpo["raw"]), policy=policy.default)
    comprobar("Gmail API: envía por HTTPS a users.messages.send con el token y el mensaje en base64url",
              str(envio_req.url) == "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
              and envio_req.headers["authorization"].startswith("Bearer acceso-")
              and str(recuperado["Subject"]) == f"Recibimos tu pedido {n_otra}" and identificador == "msg-falso-1")
    pedidos_http.clear()
    gmail = correo.GmailAPI("id-inventado", "secreto-inventado", "token-inventado",
                            transporte_http=responder(estados_envio=(401, 200)))
    await gmail.enviar(mensaje)
    comprobar("Gmail API: un 401 renueva el token una sola vez y reintenta",
              [r.url.host for r in pedidos_http] == ["oauth2.googleapis.com", "gmail.googleapis.com",
                                                     "oauth2.googleapis.com", "gmail.googleapis.com"])
    for nombre, gm, esperado in [
        ("autorización rechazada", correo.GmailAPI("a", "b", "c", transporte_http=responder(estado_token=400)), "autorización"),
        ("error temporal (503)", correo.GmailAPI("a", "b", "c", transporte_http=responder(estados_envio=(503,))), "503"),
        ("mensaje rechazado (400)", correo.GmailAPI("a", "b", "c", transporte_http=responder(estados_envio=(400,))), "400"),
    ]:
        try:
            await gm.enviar(mensaje)
            comprobar(f"Gmail API: {nombre} → error", False)
        except correo.ErrorCorreo as error:
            comprobar(f"Gmail API: {nombre} → error corto, sin repetir la respuesta de Google",
                      esperado in error.mensaje and "@" not in error.mensaje, error.mensaje)

    def sin_red(request):
        raise httpx.ConnectError("sin red")
    try:
        await correo.GmailAPI("a", "b", "c", transporte_http=httpx.MockTransport(sin_red)).enviar(mensaje)
        comprobar("Gmail API: sin conexión → error", False)
    except correo.ErrorCorreo as error:
        comprobar("Gmail API: sin conexión → error controlado", "conectar" in error.mensaje)

    # ------------------------------------------------------------------ panel
    async with cliente() as c, cliente(ip="127.0.0.2") as ce:
        token = await ingresar(c, "duena_prueba", CLAVE_DUENA)
        token_e = await ingresar(ce, "editor_prueba", CLAVE_EDITOR)
        h = {"X-CSRF-Token": token}

        r = await c.get(f"/admin/pedidos/{n_otra}")
        pagina = r.text
        comprobar("detalle: muestra los correos automáticos y su estado",
                  r.status_code == 200 and "Correos automáticos" in pagina and "Confirmación a quien compra" in pagina
                  and "Aviso a la tienda" in pagina and "modo de prueba" in pagina and "Enviado el" in pagina)
        enlace = re.search(r'href="(mailto:[^"]+)">Responder por correo', pagina)
        partes_mailto = urlsplit(enlace.group(1).replace("&amp;", "&")) if enlace else None
        consulta = parse_qs(partes_mailto.query) if partes_mailto else {}
        comprobar("detalle: «Responder por correo» abre el correo con destinatario y número en el asunto",
                  partes_mailto and unquote(partes_mailto.path) == "clienta@ejemplo.com"
                  and n_otra in consulta.get("subject", [""])[0], enlace.group(1) if enlace else pagina[:0])
        comprobar("detalle: WhatsApp sigue como opción secundaria",
                  'class="boton boton--borde" href="https://wa.me/' in pagina)
        comprobar("detalle: total «a confirmar» y envío «a cotizar»",
                  "<dd>a confirmar</dd>" in pagina and "falta cotizarlo" in pagina)
        comprobar("detalle: ya no habla de Andreani en un pedido nuevo", "Andreani" not in pagina)
        r = await c.get("/admin/pedidos?estado=pendiente_pago")
        fila = re.search(rf'{n_otra}</a>.*?</tr>', r.text, re.S)
        comprobar("listado: el total del pedido a cotizar figura «A confirmar»", fila and "A confirmar" in fila.group(0))

        # Reenvío manual
        antes = len(transporte.enviados)
        r = await c.post(f"/admin/api/pedidos/{n_otra}/correo", headers=h, json={"destino": "cliente", "intentos_visto": 1})
        comprobar("reenviar la confirmación → 200 y sale un correo más",
                  r.status_code == 200 and r.json()["ok"] and len(transporte.enviados) == antes + 1, r.text)
        doc = await pedido(n_otra)
        ultimo = doc["correos_historial"][-1]
        comprobar("el reenvío queda en el historial del pedido con el usuario",
                  doc["correos"]["cliente"]["intentos"] == 2 and ultimo["reenvio"] is True
                  and ultimo["usuario"] == "duena_prueba" and ultimo["destino"] == "cliente")
        r = await c.post(f"/admin/api/pedidos/{n_otra}/correo", headers=h, json={"destino": "cliente", "intentos_visto": 1})
        comprobar("doble clic (mismo intento visto) → 409 y no sale otro correo",
                  r.status_code == 409 and len(transporte.enviados) == antes + 1)
        evento = await db.auditoria.find_one({"accion": "pedido_correo_reenviado"})
        comprobar("auditoría: registra número, destino y resultado, sin la dirección",
                  evento and evento["detalle"] == {"numero": n_otra, "destino": "cliente", "resultado": "enviado"}
                  and evento["usuario"] == "duena_prueba" and "@" not in json_util.dumps(evento["detalle"]))
        recientes = await auditoria.recientes(acciones=["pedido_correo_reenviado"])
        comprobar("la actividad lo describe", recientes and recientes[0]["resumen"] == f"{n_otra}: a quien compra, enviado")
        pagina = (await c.get(f"/admin/pedidos/{n_otra}")).text
        comprobar("el historial del pedido muestra el reenvío", "Correo reenviado a quien compra" in pagina)

        r = await c.post(f"/admin/api/pedidos/{n_falla}/correo", headers=h,
                         json={"destino": "cliente", "intentos_visto": (await pedido(n_falla))["correos"]["cliente"]["intentos"]})
        doc = await pedido(n_falla)
        comprobar("reintentar un correo fallido lo envía y ya no pide atención",
                  r.status_code == 200 and doc["correos"]["cliente"]["estado"] == "enviado"
                  and not any(m["clave"] == "correo" for m in panel_pedidos.atencion(doc)))
        r = await c.post(f"/admin/api/pedidos/{n_otra}/correo", headers=h, json={"destino": "tienda", "intentos_visto": 1})
        comprobar("también se puede reenviar el aviso a la tienda", r.status_code == 200 and r.json()["ok"])

        r = await c.post(f"/admin/api/pedidos/{n_otra}/correo", json={"destino": "cliente", "intentos_visto": 2})
        comprobar("reenviar sin token CSRF → 403", r.status_code == 403)
        r = await ce.post(f"/admin/api/pedidos/{n_otra}/correo", headers={"X-CSRF-Token": token_e},
                          json={"destino": "cliente", "intentos_visto": 2})
        comprobar("reenviar sin permiso de pedidos (editor) → 403", r.status_code == 403)
        for nombre, datos in [("destino inválido", {"destino": "otro", "intentos_visto": 2}),
                              ("con un campo de más", {"destino": "cliente", "intentos_visto": 2, "email": "x@y.com"}),
                              ("sin intentos vistos", {"destino": "cliente"})]:
            r = await c.post(f"/admin/api/pedidos/{n_otra}/correo", headers=h, json=datos)
            comprobar(f"reenviar {nombre} → 422", r.status_code == 422)

        # ------------------------------------------------ cotización y estados
        r = await c.post(f"/admin/api/pedidos/{n_otra}/estado", headers=h, json={"estado": "pagado", "desde": "pendiente_pago"})
        comprobar("envío a cotizar: no se puede marcar pagado (409)",
                  r.status_code == 409 and (await pedido(n_otra))["estado"] == "pendiente_pago")
        vence_antes = (await pedido(n_otra))["reserva_vence"]
        r = await c.post(f"/admin/api/pedidos/{n_otra}/envio", headers=h, json={"costo": 6200, "costo_visto": None})
        doc = await pedido(n_otra)
        comprobar("cotizar a mano: el servidor recalcula el total (25000 + 6200)",
                  r.status_code == 200 and doc["total"] == 31200 and doc["costo_envio"] == 6200
                  and doc["total_original"] == 25000 and doc["envio_historial"][-1]["usuario"] == "duena_prueba")
        comprobar("cotizar no cambia el vencimiento de la reserva", doc["reserva_vence"] == vence_antes)
        pagina = (await c.get(f"/admin/pedidos/{n_otra}")).text
        aviso = re.search(r'href="(mailto:[^"]+)">Avisar el costo por correo', pagina)
        comprobar("cotizado: botón «Avisar el costo por correo» con el costo y el total",
                  aviso and "6.200" in unquote(aviso.group(1).replace("&amp;", "&"))
                  and "31.200" in unquote(aviso.group(1).replace("&amp;", "&")))
        r = await c.post(f"/admin/api/pedidos/{n_otra}/estado", headers=h, json={"estado": "pagado", "desde": "pendiente_pago"})
        comprobar("cotizado pero sin aceptar: sigue sin poder marcarse pagado", r.status_code == 409)
        await c.post(f"/admin/api/pedidos/{n_otra}/envio/aceptado", headers=h, json={"costo_visto": 6200})
        s_antes = (await db.productos.find_one({"_id": ObjectId(aros)}))["variantes"][0]["stock"]
        r = await c.post(f"/admin/api/pedidos/{n_otra}/estado", headers=h, json={"estado": "pagado", "desde": "pendiente_pago"})
        doc = await pedido(n_otra)
        comprobar("aceptado: se marca pagado y el stock queda descontado sin moverse",
                  r.status_code == 200 and doc["estado"] == "pagado" and doc["stock_estado"] == "confirmado"
                  and (await db.productos.find_one({"_id": ObjectId(aros)}))["variantes"][0]["stock"] == s_antes)

        # Moto con tarifa fija: se paga directo; si se corrige, hay que aceptar el nuevo costo
        r = await c.post(f"/admin/api/pedidos/{n_moto}/envio", headers=h, json={"costo": 5000, "costo_visto": 3500})
        doc = await pedido(n_moto)
        comprobar("moto: la tarifa fija se puede corregir (fuera de Circunvalación)",
                  r.status_code == 200 and doc["entrega"]["costo_estado"] == "cotizado" and doc["total"] == 20000
                  and doc["total_original"] == 18500 and doc["entrega"]["costo_aceptado"] is False)
        r = await c.post(f"/admin/api/pedidos/{n_moto}/estado", headers=h, json={"estado": "pagado", "desde": "pendiente_pago"})
        comprobar("moto corregida: no se cobra hasta que se acepte el costo nuevo", r.status_code == 409)
        r = await c.post(f"/admin/api/pedidos/{n_retiro}/estado", headers=h, json={"estado": "pagado", "desde": "pendiente_pago"})
        comprobar("retiro: se puede marcar pagado sin cotizar nada", r.status_code == 200)

        # Reservas: el plazo no cambió y no se libera antes de tiempo
        doc = await pedido(n_falla)
        comprobar("la reserva sigue siendo de 48 horas", config.RESERVA_MINUTOS == 2880
                  and abs((doc["reserva_vence"] - doc["creado"]) - timedelta(hours=48)) < timedelta(seconds=5))
        s0 = await stock_de(collar)
        await servicio.vencer_reservas()
        comprobar("antes de vencer, la reserva no se libera",
                  (await pedido(n_falla))["estado"] == "pendiente_pago" and await stock_de(collar) == s0)
        await db.pedidos.update_one({"numero": n_falla}, {"$set": {"reserva_vence": servicio.ahora() - timedelta(seconds=1)}})
        await servicio.vencer_reservas()
        await servicio.vencer_reservas()
        comprobar("vencida: el stock vuelve una sola vez",
                  (await pedido(n_falla))["estado"] == "vencido" and await stock_de(collar) == s0 + 1)
        r = await c.post(f"/admin/api/pedidos/{n_falla}/correo", headers=h,
                         json={"destino": "cliente", "intentos_visto": (await pedido(n_falla))["correos"]["cliente"]["intentos"]})
        comprobar("un pedido vencido no reenvía «Recibimos tu pedido» (409)", r.status_code == 409)

        # -------------------------------------------- pedidos anteriores (Andreani)
        momento = servicio.ahora()
        anteriores = [
            {"numero": "ARZ-900001", "tienda_id": config.TIENDA_ID, "creado": momento, "estado": "pendiente_pago",
             "stock_estado": "sin_reserva", "comprador": {"nombre": "Compra Vieja", "telefono": "351 999 0000",
                                                           "email": "vieja@ejemplo.com", "dni": "20111222"},
             "items": [{"producto_id": collar, "cantidad": 1, "nombre": "Collar Luna", "precio_unitario": 15000, "subtotal": 15000}],
             "subtotal": 15000, "costo_envio": None, "total": 15000, "origen": "checkout",
             "entrega": {"metodo": "andreani_domicilio", "nombre": "Andreani a domicilio", "proveedor": "andreani",
                         "direccion": {"codigo_postal": "5000", "provincia": "Córdoba", "localidad": "Córdoba",
                                       "calle": "Av. Colón", "numero": "1234"}, "sucursal": None,
                         "costo": None, "costo_estado": "a_cotizar"},
             "historial": [{"estado": "pendiente_pago", "fecha": momento, "origen": "tienda"}]},
            {"numero": "ARZ-900002", "tienda_id": config.TIENDA_ID, "creado": momento, "estado": "entregado",
             "stock_estado": "confirmado", "comprador": {"nombre": "Otra Vieja", "telefono": "351 999 0001",
                                                          "email": "otra@ejemplo.com", "dni": None},
             "items": [{"producto_id": collar, "cantidad": 1, "nombre": "Collar Luna", "precio_unitario": 15000, "subtotal": 15000}],
             "subtotal": 15000, "costo_envio": 4000, "total": 19000, "total_original": 15000, "origen": "checkout",
             "entrega": {"metodo": "andreani_sucursal", "nombre": "Andreani a sucursal", "proveedor": "andreani",
                         "direccion": {"codigo_postal": "5000", "provincia": "Córdoba", "localidad": "Córdoba"},
                         "sucursal": None, "costo": 4000, "costo_estado": "cotizado", "costo_aceptado": True,
                         "cotizacion": "manual"},
             "historial": [{"estado": "entregado", "fecha": momento, "origen": "panel"}]},
        ]
        await db.pedidos.insert_many(anteriores)
        copias = {p["numero"]: json_util.dumps(await pedido(p["numero"]), sort_keys=True) for p in anteriores}
        for p in anteriores:
            r = await c.get(f"/admin/pedidos/{p['numero']}")
            comprobar(f"pedido anterior {p['entrega']['nombre']}: se ve en el panel",
                      r.status_code == 200 and p["entrega"]["nombre"] in r.text and "ya no se ofrece" in r.text
                      and "anterior a los correos automáticos" in r.text)
        pagina = (await c.get("/admin/pedidos/ARZ-900002")).text
        comprobar("pedido anterior con sucursal: conserva su ayuda y su envío", "sucursal de Andreani" in pagina
                  and "$ 4.000" in pagina and "$ 19.000" in pagina)
        r = await c.post("/admin/api/pedidos/ARZ-900001/correo", headers=h, json={"destino": "cliente", "intentos_visto": 0})
        comprobar("pedido anterior: no se le mandan correos automáticos (409)",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "sin_correos")
        r = await c.get("/admin/pedidos")
        comprobar("el listado muestra los pedidos anteriores", r.status_code == 200 and "ARZ-900001" in r.text)
        despues = {n: json_util.dumps(await pedido(n), sort_keys=True) for n in copias}
        comprobar("ver e intentar reenviar no modificó los pedidos anteriores", despues == copias)

        r = await c.get("/admin")
        comprobar("el inicio del panel sigue funcionando", r.status_code == 200)

    async with cliente(origen=None) as tienda:
        for ruta in ("/", "/productos-tienda", "/carrito", "/checkout", "/contacto", "/nosotros"):
            comprobar(f"la tienda: {ruta} → 200", (await tienda.get(ruta)).status_code == 200)

    logging.getLogger("arzu.correo").removeHandler(registros)
    huella_despues = await huella_real()
    comprobar("la base real (mi_tienda) no cambió ni un documento", huella_antes == huella_despues and huella_antes,
              [k for k in huella_antes if huella_antes.get(k) != huella_despues.get(k)])
    comprobar("no se escribió ninguna carpeta de correos simulados en el proyecto",
              not (Path(__file__).resolve().parent.parent / config.CORREO_LOCAL_DIR).exists())


async def limpiar():
    from pymongo import AsyncMongoClient
    otro = AsyncMongoClient(os.environ["MONGODB_URL"])
    await otro.drop_database(BASE)
    quedan = await otro.list_database_names()
    await otro.close()
    return BASE not in quedan, "mi_tienda" in quedan

try:
    asyncio.run(main())
finally:
    # Siempre se borra la base descartable, aunque una prueba falle
    borrada, real = asyncio.run(limpiar())
print(f"\nBase de prueba {BASE} eliminada: {borrada} | base real intacta: {real}")
fallas = [n for n, ok in resultados if not ok]
print(f"{len(resultados) - len(fallas)}/{len(resultados)} pruebas OK")
if fallas:
    sys.exit(1)
