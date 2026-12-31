"""Pruebas de la etapa B del panel: pedidos y tablero (incluye el cierre de la
etapa: envío a cotizar, auditoría de la API con token y WhatsApp).

Usan una base DESCARTABLE en el mismo cluster (nunca "mi_tienda"): se crea al
empezar y se elimina al terminar. Además toman una "huella" de la base real
antes y después, para comprobar que no cambió ni un documento.

    .venv/Scripts/python.exe pruebas/probar_panel_pedidos.py
"""

import asyncio
import hashlib
import json
import os
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

BASE = f"arzu_pruebas_{uuid.uuid4().hex[:8]}"
os.environ["MONGODB_DB"] = BASE
os.environ["CORREO_MODO"] = "prueba"   # correos en memoria: nunca sale nada
# Límite de pedidos por IP muy alto: las pruebas crean muchos pedidos desde la misma IP
os.environ["PEDIDOS_POR_IP_15_MIN"] = os.environ["PEDIDOS_POR_IP_DIA"] = "100000"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
from bson import ObjectId, json_util  # noqa: E402
from pydantic import ValidationError  # noqa: E402

import config  # noqa: E402
from database import db  # noqa: E402
from main import app  # noqa: E402
from models.pedido import CambioEstadoPanel, NotaInterna, Pedido  # noqa: E402
import jwt  # noqa: E402

from security import ALGORITHM, SECRET_KEY, crear_token, hashear  # noqa: E402
from servicios import acceso, panel_pedidos  # noqa: E402
from servicios import pedidos as servicio  # noqa: E402

assert db.name == BASE and BASE != "mi_tienda"

ORIGEN = "https://prueba"
CLAVE_DUENA = "Collares de Perlas 2026"
CLAVE_EDITOR = "Pulseras Tejidas 2026"
ARG = timezone(timedelta(hours=-3))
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


async def producto(nombre, stock, precio=1000, fotos=(), **extra):
    r = await db.productos.insert_one({"nombre": nombre, "categoria": "aros", "tipo": None, "precio": precio,
                                       "colores": ["#d4af37"], "fotos": list(fotos), "stock": stock, **extra})
    return str(r.inserted_id)


async def stock_de(pid):
    return (await db.productos.find_one({"_id": ObjectId(pid)}))["stock"]


RETIRO = {"metodo": "retiro"}
# Etapa E: el envío a otra localidad reemplaza a Andreani a domicilio (también "a cotizar")
DOMICILIO = {"metodo": "otra_localidad", "direccion": {
    "codigo_postal": "5000", "provincia": "Córdoba", "localidad": "Córdoba",
    "calle": "Av. Colón", "numero": "1234"}}


def compra(*items, entrega=None, nombre="Persona Prueba", **extra):
    return {"nombre": nombre, "telefono": "351 234 5678", "email": "prueba@ejemplo.com",
            "dni": "30123456", "entrega": entrega or RETIRO,
            "items": [{"producto_id": p, "cantidad": n, "color": col} for p, n, col in
                      ((i + (None,))[:3] for i in items)], **extra}


async def pedido(numero):
    return await db.pedidos.find_one({"numero": numero})


def fijo(p):
    """Lo que el panel nunca puede cambiar de un pedido."""
    return json_util.dumps({k: p.get(k) for k in
                            ("items", "total", "subtotal", "costo_envio", "comprador", "nombre",
                             "telefono", "entrega", "creado", "notas", "numero")}, sort_keys=True)


def productos_fijos(p):
    """Lo que ni siquiera cotizar el envío puede cambiar."""
    entrega = p.get("entrega") or {}
    return json_util.dumps({**{k: p.get(k) for k in
                               ("items", "subtotal", "comprador", "nombre", "telefono", "creado", "notas", "numero")},
                            "entrega": {k: entrega.get(k) for k in ("metodo", "nombre", "direccion")}}, sort_keys=True)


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


async def main():
    huella_antes = await huella_real()
    await acceso.asegurar_indices()
    await servicio.asegurar_indices()
    id_duena = (await db.usuarios.insert_one({"username": "duena_prueba", "password": hashear(CLAVE_DUENA),
                                              "rol": "duena", "tienda_id": config.TIENDA_ID})).inserted_id
    await db.usuarios.insert_one({"username": "editor_prueba", "password": hashear(CLAVE_EDITOR),
                                  "rol": "editor", "tienda_id": config.TIENDA_ID})

    aros = await producto("Aros Celestes", 10, precio=12500, fotos=["/static/fotos/aros.webp"])
    pulsera = await producto("Pulsera Amber", 2, precio=8000, fotos=["/static/fotos/pulsera.webp"])
    collar = await producto("Collar Luna", 0, precio=15000)
    choker = await producto("Choker Mar", 5, precio=9000, fotos=["  "])
    tobillera = await producto("Tobillera Sol", 6, precio=7000, fotos=["/static/fotos/t.webp"])
    await producto("Producto de otra tienda", 0, tienda_id="otra")

    # ------------------------------------------------------------ modelos
    for nombre, datos in [
        ("modelo: el cambio de estado no acepta un total", {"estado": "pagado", "desde": "pendiente_pago", "total": 1}),
        ("modelo: el cambio de estado no acepta items", {"estado": "pagado", "desde": "pendiente_pago", "items": []}),
        ("modelo: rechaza un estado inexistente", {"estado": "regalado", "desde": "pendiente_pago"}),
        ("modelo: exige el estado que se veía (desde)", {"estado": "pagado"}),
    ]:
        try:
            CambioEstadoPanel(**datos)
            comprobar(nombre, False)
        except ValidationError:
            comprobar(nombre, True)
    for nombre, datos in [("modelo: nota vacía", {"texto": "   "}), ("modelo: nota de más de 1000 caracteres", {"texto": "a" * 1001}),
                          ("modelo: la nota no acepta otros campos", {"texto": "hola", "estado": "pagado"})]:
        try:
            NotaInterna(**datos)
            comprobar(nombre, False)
        except ValidationError:
            comprobar(nombre, True)
    comprobar("modelo: la nota se limpia (espacios y caracteres invisibles)",
              NotaInterna(texto="  Pagó  por\u200b transferencia \x07 ").texto == "Pagó por transferencia")
    comprobar("búsqueda: '12', 'arz 12', '#000012' y 'ARZ-000012' son el mismo número",
              {panel_pedidos.numero_buscado(x) for x in ("12", "arz 12", "#000012", "ARZ-000012")} == {"ARZ-000012"})
    comprobar("búsqueda: un texto que no es número no busca nada", panel_pedidos.numero_buscado("Pulsera") is None)

    # ------------------------------------------------- pedidos de la tienda
    # Se crean por los mismos caminos que usa la tienda real. n3 es un pedido con
    # el formato del carrito anterior (sin entrega), como los que entraban por la
    # antigua POST /pedidos/ (retirada en la etapa F): se crea con el servicio.
    async with cliente(origen=None) as tienda:
        r1 = await tienda.post("/checkout/pedidos", json=compra((aros, 2, "#d4af37"), entrega=DOMICILIO,
                                                                    notas="Es para regalo"))
        r2 = await tienda.post("/checkout/pedidos", json=compra((pulsera, 1), nombre="<b>Ana</b> Prueba"))
        viejo = await servicio.crear_pedido(Pedido(nombre="Carrito Viejo", telefono="351 111 2222",
                                                   items=[{"producto_id": tobillera, "cantidad": 3}]))
        r4 = await tienda.post("/checkout/pedidos", json=compra((choker, 1)))
    comprobar("la tienda sigue creando pedidos (checkout) y existe el pedido del carrito anterior",
              all(r.status_code == 201 for r in (r1, r2, r4)) and viejo.get("origen") == "carrito"
              and "entrega" not in viejo, [r.status_code for r in (r1, r2, r4)])
    n1, n2, n4 = (r.json()["numero"] for r in (r1, r2, r4))
    n3 = viejo["numero"]
    p1 = await pedido(n1)
    comprobar("los pedidos nuevos llevan tienda_id", p1.get("tienda_id") == config.TIENDA_ID)
    comprobar("crear el pedido reservó el stock como siempre", await stock_de(aros) == 8 and await stock_de(tobillera) == 3)
    fijo_1 = fijo(p1)
    productos_1 = productos_fijos(p1)
    comprobar("n1 (envío a otra localidad) arranca con el envío a cotizar y el total sin envío",
              p1["entrega"]["costo_estado"] == "a_cotizar" and p1["costo_envio"] is None and p1["total"] == 25000)

    # Pedido anterior al sistema de stock (migrado): sin tienda_id ni precios por producto
    viejo = await db.pedidos.insert_one({
        "numero": "ARZ-000090", "version_esquema": 2, "creado": datetime.now(timezone.utc) - timedelta(days=3),
        "nombre": "Pedido Migrado", "telefono": "351 000 0000", "comprador": {"nombre": "Pedido Migrado", "telefono": "351 000 0000"},
        "items": [{"producto_id": aros, "cantidad": 1, "nombre": "Aros Celestes", "precio_unitario": None}],
        "total": 9000, "estado": "pendiente_pago", "stock_estado": "sin_reserva", "reserva_vence": None,
        "historial": [{"estado": "pendiente_pago", "fecha": datetime.now(timezone.utc) - timedelta(days=3), "origen": "migracion"}]})
    # Pedido de OTRA tienda: el panel no lo debe ver ni tocar
    ajeno = await db.pedidos.insert_one({
        "numero": "ARZ-000091", "tienda_id": "otra", "creado": datetime.now(timezone.utc), "nombre": "Otra Tienda",
        "items": [], "total": 500, "estado": "pendiente_pago", "stock_estado": "reservado", "historial": []})

    # ------------------------------------------------------------ sin sesión
    async with cliente("10.1.0.1") as c:
        for ruta in ("/admin/pedidos", f"/admin/pedidos/{n1}", "/admin/pedidos/ARZ-999999"):
            r = await c.get(ruta)
            comprobar(f"sin sesión, {ruta} lleva al ingreso (no revela si existe)",
                      r.status_code == 303 and r.headers["location"].startswith("/admin/ingresar"))
        r = await c.post(f"/admin/api/pedidos/{n1}/estado", json={"estado": "pagado", "desde": "pendiente_pago"})
        comprobar("sin sesión, cambiar un estado → 401", r.status_code == 401)
        r = await c.post(f"/admin/api/pedidos/{n1}/notas", json={"texto": "hola"})
        comprobar("sin sesión, agregar una nota → 401", r.status_code == 401)
        r = await c.post(f"/admin/api/pedidos/{n1}/envio", json={"costo": 100, "costo_visto": None})
        comprobar("sin sesión, cargar el costo de envío → 401", r.status_code == 401)
    comprobar("…y el pedido no cambió", (await pedido(n1))["estado"] == "pendiente_pago")

    # ------------------------------------------------------------ editor
    async with cliente("10.1.0.2") as ce:
        token_e = await ingresar(ce, "editor_prueba", CLAVE_EDITOR)
        comprobar("editor: no entra al listado de pedidos → 403", (await ce.get("/admin/pedidos")).status_code == 403)
        comprobar("editor: no entra al detalle → 403", (await ce.get(f"/admin/pedidos/{n1}")).status_code == 403)
        r = await ce.post(f"/admin/api/pedidos/{n1}/estado", headers={"X-CSRF-Token": token_e},
                          json={"estado": "pagado", "desde": "pendiente_pago"})
        comprobar("editor: no puede cambiar estados → 403", r.status_code == 403)
        r = await ce.post(f"/admin/api/pedidos/{n1}/notas", headers={"X-CSRF-Token": token_e}, json={"texto": "hola"})
        comprobar("editor: no puede agregar notas → 403", r.status_code == 403)
        r = await ce.post(f"/admin/api/pedidos/{n1}/envio", headers={"X-CSRF-Token": token_e},
                          json={"costo": 100, "costo_visto": None})
        comprobar("editor: no puede cargar el costo de envío → 403", r.status_code == 403)
        r = await ce.post(f"/admin/api/pedidos/{n1}/envio/aceptado", headers={"X-CSRF-Token": token_e},
                          json={"costo_visto": 100})
        comprobar("editor: no puede marcar el envío como aceptado → 403", r.status_code == 403)
        inicio_editor = (await ce.get("/admin")).text
        comprobar("editor: el inicio no muestra pedidos ni ventas",
                  "Para atender" not in inicio_editor and "Ventas de" not in inicio_editor and n1 not in inicio_editor)
        comprobar("editor: el inicio sí muestra el estado de los productos",
                  "Collar Luna" in inicio_editor and "Sin stock" in inicio_editor)
    comprobar("…y el pedido sigue igual", (await pedido(n1))["estado"] == "pendiente_pago" and
              not (await pedido(n1)).get("notas_internas"))

    # ------------------------------------------------------------ dueña
    async with cliente("10.1.0.3") as c:
        token = await ingresar(c, "duena_prueba", CLAVE_DUENA)
        h = {"X-CSRF-Token": token}

        async def estado(numero, nuevo, desde, motivo=None, **extra):
            return await c.post(f"/admin/api/pedidos/{numero}/estado", headers=h,
                                json={"estado": nuevo, "desde": desde, "motivo": motivo, **extra})

        # --- CSRF y origen
        r = await c.post(f"/admin/api/pedidos/{n1}/estado", json={"estado": "pagado", "desde": "pendiente_pago"})
        comprobar("sin token CSRF → 403", r.status_code == 403)
        r = await c.post(f"/admin/api/pedidos/{n1}/estado", headers={"X-CSRF-Token": "x" * 43},
                         json={"estado": "pagado", "desde": "pendiente_pago"})
        comprobar("con un token CSRF falso → 403", r.status_code == 403)
        r = await c.post(f"/admin/api/pedidos/{n1}/estado", headers={**h, "Origin": "https://otro-sitio.com"},
                         json={"estado": "pagado", "desde": "pendiente_pago"})
        comprobar("desde otro sitio, aun con el token → 403", r.status_code == 403)
        r = await c.post(f"/admin/api/pedidos/{n1}/notas", json={"texto": "hola"})
        comprobar("nota sin token CSRF → 403", r.status_code == 403)
        comprobar("…nada de eso cambió el pedido", fijo(await pedido(n1)) == fijo_1 and
                  (await pedido(n1))["estado"] == "pendiente_pago")

        # --- No se puede tocar el precio histórico
        r = await estado(n1, "pagado", "pendiente_pago", total=1, items=[])
        comprobar("mandar total o items junto al estado → 422 y no cambia nada",
                  r.status_code == 422 and (await pedido(n1))["estado"] == "pendiente_pago" and fijo(await pedido(n1)) == fijo_1)
        rutas = {(ruta.path, tuple(sorted(ruta.methods))) for ruta in __import__("panel.api", fromlist=["router"]).router.routes}
        de_pedidos = {r for r in rutas if "/pedidos" in r[0]}
        # Etapa E suma el reenvío de correos (no toca importes ni datos del pedido)
        comprobar("la API del panel solo tiene estas operaciones sobre pedidos: estado, notas, envío y correo",
                  de_pedidos == {("/admin/api/pedidos/{referencia}/estado", ("POST",)),
                                 ("/admin/api/pedidos/{referencia}/notas", ("POST",)),
                                 ("/admin/api/pedidos/{referencia}/envio", ("POST",)),
                                 ("/admin/api/pedidos/{referencia}/envio/aceptado", ("POST",)),
                                 ("/admin/api/pedidos/{referencia}/correo", ("POST",))}, de_pedidos)

        # --- Transiciones validadas en el servidor
        r = await estado(n1, "entregado", "pendiente_pago")
        comprobar("esperando el pago → entregado no está permitido (409)", r.status_code == 409, r.text)
        r = await estado(n1, "vencido", "pendiente_pago")
        comprobar("el panel no puede marcar un pedido como vencido (422)", r.status_code == 422)
        r = await estado(n1, "pagado", "preparando")
        comprobar("si la pantalla estaba vieja (el estado no coincide) → 409 sin cambios",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "estado_cambio"
                  and (await pedido(n1))["estado"] == "pendiente_pago")
        r = await estado("ARZ-999999", "pagado", "pendiente_pago")
        comprobar("un pedido que no existe → 404", r.status_code == 404)
        r = await estado("ARZ-000091", "cancelado", "pendiente_pago", motivo="No es nuestro")
        comprobar("un pedido de otra tienda → 404 y no se toca",
                  r.status_code == 404 and (await db.pedidos.find_one({"_id": ajeno.inserted_id}))["estado"] == "pendiente_pago")

        # --- Envío a cotizar (n1 es envío a otra localidad: el costo no se conoce al comprar)
        r = await estado(n1, "pagado", "pendiente_pago")
        comprobar("con el envío a cotizar no se puede confirmar el pago (409) y nada cambia",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "envio_pendiente"
                  and (await pedido(n1))["estado"] == "pendiente_pago" and fijo(await pedido(n1)) == fijo_1, r.text)
        pagina = (await c.get(f"/admin/pedidos/{n1}")).text
        comprobar("…el detalle ofrece cargar el costo y deshabilita el cobro explicando por qué",
                  "data-envio-form" in pagina and re.search(r'data-accion="pagado"[^>]*disabled', pagina)
                  and "todavía no tiene costo" in pagina and "falta cotizarlo" in pagina)

        async def envio(datos, ruta="envio", numero=n1):
            return await c.post(f"/admin/api/pedidos/{numero}/{ruta}", headers=h, json=datos)

        r = await c.post(f"/admin/api/pedidos/{n1}/envio", json={"costo": 4500, "costo_visto": None})
        comprobar("cargar el envío sin token CSRF → 403", r.status_code == 403)
        for nombre, datos in [("negativo", {"costo": -1}), ("con centavos", {"costo": 4500.5}),
                              ("escrito como texto", {"costo": "4500"}), ("enorme", {"costo": 10_000_001}),
                              ("junto con un total", {"costo": 4500, "total": 1}),
                              ("junto con items", {"costo": 4500, "items": []}),
                              ("junto con un subtotal", {"costo": 4500, "subtotal": 1}), ("vacío", {})]:
            r = await envio({"costo_visto": None, **datos})
            comprobar(f"costo de envío {nombre} → 422", r.status_code == 422, r.text)
        comprobar("…nada de eso cambió el pedido", fijo(await pedido(n1)) == fijo_1)
        r = await envio({"costo": 4500, "costo_visto": 999})
        comprobar("si el costo que se veía ya no es el actual → 409 sin tocar nada",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "envio_cambio" and fijo(await pedido(n1)) == fijo_1)
        r = await envio({"costo": 4500, "costo_visto": None})
        p1 = await pedido(n1)
        comprobar("cargar el costo cotizado → 200 y el servidor recalcula el total (productos + envío)",
                  r.status_code == 200 and r.json()["total"] == 29500 and p1["total"] == 29500
                  and p1["costo_envio"] == 4500 and p1["subtotal"] == 25000, r.text)
        comprobar("…el envío queda cotizado a mano y esperando que quien compra lo acepte",
                  p1["entrega"]["costo_estado"] == "cotizado" and p1["entrega"]["costo_aceptado"] is False
                  and p1["entrega"]["costo"] == 4500 and p1["entrega"]["cotizacion"] == "manual")
        comprobar("…guarda el total del momento de la compra", p1["total_original"] == 25000)
        comprobar("…productos, precios, subtotal, entrega y datos de quien compra no cambiaron",
                  productos_fijos(p1) == productos_1)
        e = (p1.get("envio_historial") or [{}])[-1]
        comprobar("…el cambio queda en el historial del envío, con quién lo hizo y los totales",
                  len(p1["envio_historial"]) == 1 and e["costo_anterior"] is None and e["costo"] == 4500
                  and e["total_anterior"] == 25000 and e["total"] == 29500 and e["usuario"] == "duena_prueba")
        comprobar("…el historial de estados no se tocó", len(p1["historial"]) == 1)
        evento = await db.auditoria.find_one({"accion": "pedido_envio"})
        comprobar("…y queda en la auditoría",
                  evento and evento["detalle"] == {"numero": n1, "costo": 4500, "costo_anterior": None, "total": 29500}
                  and evento["usuario"] == "duena_prueba" and evento["origen"] == "panel"
                  and evento["usuario_id"] == id_duena)
        r = await estado(n1, "pagado", "pendiente_pago")
        comprobar("con el envío cotizado pero sin aceptar tampoco se puede cobrar (409)",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "envio_pendiente"
                  and "no aceptó" in r.json()["detail"]["mensaje"] and (await pedido(n1))["estado"] == "pendiente_pago")
        pagina = (await c.get(f"/admin/pedidos/{n1}")).text
        comprobar("…el detalle muestra que falta la aceptación y ofrece registrarla",
                  "Falta que quien compra lo acepte" in pagina and "data-envio-aceptar" in pagina
                  and re.search(r'data-accion="pagado"[^>]*disabled', pagina))
        mensaje = re.search(r'href="https://wa\.me/5493512345678\?text=([^"]+)"', pagina)
        mensaje = unquote(mensaje.group(1)) if mensaje else ""
        comprobar("…con un mensaje de WhatsApp listo con el costo y el total",
                  "$ 4.500" in mensaje and "$ 29.500" in mensaje and n1 in mensaje, mensaje)
        comprobar("…muestra el total original y el cambio en el historial",
                  "Al comprar, el total era $ 25.000" in pagina and "Envío cotizado" in pagina
                  and "Total: $ 29.500 ($ 25.000 de productos más el envío)" in pagina)

        r = await envio({"costo": 5000, "costo_visto": None})
        comprobar("corregir con el costo viejo en pantalla → 409", r.status_code == 409)
        r = await envio({"costo": 5000, "costo_visto": 4500})
        comprobar("corregir el costo → 200 con el total nuevo", r.status_code == 200 and r.json()["total"] == 30000)
        r = await envio({"costo": 5000, "costo_visto": 5000})
        comprobar("guardar el mismo costo otra vez no suma historial",
                  r.status_code == 200 and len((await pedido(n1))["envio_historial"]) == 2)
        r = await envio({"costo": 4500, "costo_visto": 5000})
        p1 = await pedido(n1)
        comprobar("…cada corrección queda en el historial y el total original se conserva",
                  len(p1["envio_historial"]) == 3 and p1["envio_historial"][1]["costo_anterior"] == 4500
                  and p1["total"] == 29500 and p1["total_original"] == 25000
                  and await db.auditoria.count_documents({"accion": "pedido_envio"}) == 3)

        r = await envio({"costo_visto": 5000}, "envio/aceptado")
        comprobar("aceptar un costo que ya no es el actual → 409", r.status_code == 409 and
                  (await pedido(n1))["entrega"]["costo_aceptado"] is False)
        r = await envio({"costo_visto": 4500, "costo": 1}, "envio/aceptado")
        comprobar("aceptar no admite otros campos → 422", r.status_code == 422)
        r = await envio({"costo_visto": 4500}, "envio/aceptado")
        p1 = await pedido(n1)
        comprobar("registrar que quien compra aceptó → 200",
                  r.status_code == 200 and r.json()["costo_aceptado"] is True and p1["entrega"]["costo_aceptado"] is True)
        comprobar("…queda en el historial del envío y en la auditoría",
                  p1["envio_historial"][-1]["accion"] == "aceptado" and p1["envio_historial"][-1]["usuario"] == "duena_prueba"
                  and await db.auditoria.count_documents({"accion": "pedido_envio_aceptado"}) == 1
                  and (await db.auditoria.find_one({"accion": "pedido_envio_aceptado"}))["usuario_id"] == id_duena)
        r = await envio({"costo_visto": 4500}, "envio/aceptado")
        comprobar("…repetirlo no duplica nada", r.status_code == 200 and len((await pedido(n1))["envio_historial"]) == 4)
        comprobar("…y ni los productos ni los precios cambiaron en todo el proceso", productos_fijos(p1) == productos_1)
        r = await envio({"costo": 100, "costo_visto": None}, numero=n4)
        comprobar("un pedido con retiro no tiene envío para cotizar → 409",
                  r.status_code == 409 and (await pedido(n4)).get("costo_envio") == 0)
        fijo_1 = fijo(p1)   # desde acá, lo que no puede cambiar ya incluye el envío aceptado

        # --- Confirmar el pago
        historial_antes = len(p1["historial"])
        r = await estado(n1, "pagado", "pendiente_pago", motivo="Transferencia recibida")
        p1 = await pedido(n1)
        comprobar("confirmar el pago → 200", r.status_code == 200 and r.json()["cambio"] is True, r.text)
        comprobar("…el stock queda confirmado y la reserva deja de vencer",
                  p1["stock_estado"] == "confirmado" and p1["reserva_vence"] is None)
        comprobar("…el stock del producto no se vuelve a descontar", await stock_de(aros) == 8)
        ultimo = p1["historial"][-1]
        comprobar("…el historial suma el cambio con quién lo hizo y desde dónde",
                  len(p1["historial"]) == historial_antes + 1 and ultimo["estado"] == "pagado"
                  and ultimo["usuario"] == "duena_prueba" and ultimo["origen"] == "panel"
                  and ultimo["motivo"] == "Transferencia recibida")
        comprobar("…el historial anterior quedó igual", p1["historial"][0]["estado"] == "pendiente_pago")
        comprobar("…la confirmación avisa el total con el envío", "Se cobra $ 29.500" in (
            next(a["consecuencia"] for a in panel_pedidos.detalle({**p1, "estado": "pendiente_pago"})["acciones"]
                 if a["estado"] == "pagado")))
        r = await envio({"costo": 9000, "costo_visto": 4500})
        comprobar("una vez pagado, el costo de envío ya no se puede cambiar (409)",
                  r.status_code == 409 and (await pedido(n1))["total"] == 29500)
        comprobar("…precios, items, total y datos de quien compra no cambiaron", fijo(p1) == fijo_1)
        evento = await db.auditoria.find_one({"accion": "pedido_estado"})
        comprobar("…queda en la auditoría con el número y los estados",
                  evento and evento["detalle"] == {"numero": n1, "desde": "pendiente_pago", "hasta": "pagado"}
                  and evento["usuario"] == "duena_prueba" and evento["tienda_id"] == config.TIENDA_ID)
        comprobar("…con el id interno de la cuenta", evento["usuario_id"] == id_duena)

        r = await estado(n1, "pagado", "pendiente_pago")
        comprobar("repetir el mismo clic (pantalla vieja) → 409, sin duplicar historial",
                  r.status_code == 409 and len((await pedido(n1))["historial"]) == historial_antes + 1)
        r = await estado(n1, "pagado", "pagado")
        comprobar("pedir el estado que ya tiene → 200 sin cambios ni auditoría",
                  r.status_code == 200 and r.json()["cambio"] is False
                  and await db.auditoria.count_documents({"accion": "pedido_estado"}) == 1)
        r = await estado(n1, "entregado", "pagado")
        comprobar("pagado → entregado (saltando la preparación) → 409", r.status_code == 409)

        # --- Recorrido completo
        for nuevo, desde in (("preparando", "pagado"), ("despachado", "preparando"), ("entregado", "despachado")):
            r = await estado(n1, nuevo, desde)
            comprobar(f"{desde} → {nuevo} → 200", r.status_code == 200 and r.json()["estado"] == nuevo, r.text)
        p1 = await pedido(n1)
        comprobar("al final del recorrido el historial tiene los 5 pasos en orden",
                  [x["estado"] for x in p1["historial"]] == list(panel_pedidos.CAMINO))
        r = await estado(n1, "cancelado", "entregado", motivo="Me arrepentí")
        comprobar("un pedido entregado ya no cambia (409)", r.status_code == 409 and (await pedido(n1))["estado"] == "entregado")
        comprobar("después de todo el recorrido el precio histórico sigue intacto", fijo(await pedido(n1)) == fijo_1)
        comprobar("el stock nunca se tocó al avanzar", await stock_de(aros) == 8)

        # --- Retiro en mano: de preparación a entregado
        p4 = await pedido(n4)
        for nuevo, desde in (("pagado", "pendiente_pago"), ("preparando", "pagado"), ("entregado", "preparando")):
            r = await estado(n4, nuevo, desde)
        comprobar("retiro: en preparación → entregado (sin despacho) → 200", r.status_code == 200)

        # --- Cancelar
        r = await estado(n2, "cancelado", "pendiente_pago")
        comprobar("cancelar sin motivo → 422 (el motivo queda en el historial)",
                  r.status_code == 422 and r.json()["detail"]["campo"] == "motivo")
        r = await estado(n2, "cancelado", "pendiente_pago", motivo="  ")
        comprobar("cancelar con un motivo en blanco → 422", r.status_code == 422)
        comprobar("…el pedido sigue esperando el pago y con su stock reservado",
                  (await pedido(n2))["estado"] == "pendiente_pago" and await stock_de(pulsera) == 1)
        r = await estado(n2, "cancelado", "pendiente_pago", motivo="No respondió los mensajes")
        p2 = await pedido(n2)
        comprobar("cancelar con motivo → 200 y la unidad vuelve al stock",
                  r.status_code == 200 and await stock_de(pulsera) == 2 and p2["stock_estado"] == "liberado")
        comprobar("…el motivo y la devolución quedan en el historial, bien separados",
                  p2["historial"][-1]["motivo"] == "No respondió los mensajes. Stock devuelto.", p2["historial"][-1]["motivo"])
        r = await estado(n2, "pagado", "cancelado")
        comprobar("un pedido cancelado no se puede reabrir (409)", r.status_code == 409 and await stock_de(pulsera) == 2)

        # --- Cancelaciones simultáneas: el stock vuelve una sola vez
        respuestas = await asyncio.gather(*[estado(n3, "cancelado", "pendiente_pago", motivo="Duplicado")
                                            for _ in range(5)])
        exitos = [x for x in respuestas if x.status_code == 200 and x.json()["cambio"]]
        comprobar("5 cancelaciones a la vez: una sola gana", len(exitos) == 1,
                  [x.status_code for x in respuestas])
        comprobar("…y las 3 unidades vuelven una sola vez", await stock_de(tobillera) == 6)
        comprobar("…con una sola entrada nueva en el historial",
                  [x["estado"] for x in (await pedido(n3))["historial"]].count("cancelado") == 1)
        comprobar("…y un motivo sin punto final no se pega con la devolución",
                  (await pedido(n3))["historial"][-1]["motivo"] == "Duplicado. Stock devuelto.")
        comprobar("…y una sola auditoría de la cancelación",
                  await db.auditoria.count_documents({"accion": "pedido_estado", "detalle.numero": n3}) == 1)

        # --- Pedido migrado (sin reserva de stock)
        r = await estado("ARZ-000090", "cancelado", "pendiente_pago", motivo="Pedido de prueba viejo")
        comprobar("cancelar un pedido anterior al sistema de stock no suma unidades",
                  r.status_code == 200 and await stock_de(aros) == 8)

        # --- Notas internas
        r = await c.post(f"/admin/api/pedidos/{n1}/notas", headers=h, json={"texto": "Retira el jueves <script>alert(1)</script>"})
        comprobar("agregar una nota → 201", r.status_code == 201, r.text)
        p1 = await pedido(n1)
        nota = (p1.get("notas_internas") or [{}])[-1]
        comprobar("…queda guardada con el usuario y la fecha",
                  nota.get("usuario") == "duena_prueba" and isinstance(nota.get("fecha"), datetime))
        comprobar("…se puede anotar un pedido ya entregado sin cambiar su estado",
                  p1["estado"] == "entregado" and fijo(p1) == fijo_1)
        await c.post(f"/admin/api/pedidos/{n1}/notas", headers=h, json={"texto": "Segunda nota"})
        comprobar("…una nota nueva no borra las anteriores", len((await pedido(n1))["notas_internas"]) == 2)
        evento = await db.auditoria.find_one({"accion": "pedido_nota"})
        comprobar("…la auditoría registra la nota sin su texto",
                  evento and evento["detalle"] == {"numero": n1} and "Retira" not in json_util.dumps(evento))
        r = await c.post(f"/admin/api/pedidos/{n1}/notas", headers=h, json={"texto": " "})
        comprobar("una nota vacía → 422", r.status_code == 422)
        r = await c.post(f"/admin/api/pedidos/{n1}/notas", headers=h, json={"texto": "x" * 1001})
        comprobar("una nota de más de 1000 caracteres → 422", r.status_code == 422)
        r = await c.post(f"/admin/api/pedidos/{n1}/notas", headers=h, json={"texto": "hola", "total": 1})
        comprobar("una nota con otros campos (total) → 422 y el total no cambia",
                  r.status_code == 422 and fijo(await pedido(n1)) == fijo_1)
        await db.pedidos.update_one({"numero": n4}, {"$set": {"notas_internas": [
            {"id": ObjectId(), "texto": "n", "fecha": datetime.now(timezone.utc), "usuario": "x"}] * panel_pedidos.MAXIMO_NOTAS}})
        r = await c.post(f"/admin/api/pedidos/{n4}/notas", headers=h, json={"texto": "Una más"})
        comprobar(f"más de {panel_pedidos.MAXIMO_NOTAS} notas → 409", r.status_code == 409)
        await db.pedidos.update_one({"numero": n4}, {"$unset": {"notas_internas": ""}})

        # --- Auditoría sin datos personales
        eventos = json_util.dumps(await db.auditoria.find({"accion": {"$regex": "^pedido_"}}).to_list())
        comprobar("la auditoría de pedidos no guarda teléfonos, emails, DNI, nombres ni motivos",
                  not any(x in eventos for x in ("351 234 5678", "prueba@ejemplo.com", "30123456",
                                                 "Persona Prueba", "No respondió")))

        # --- Detalle
        r = await c.get(f"/admin/pedidos/{n1}")
        comprobar("detalle → 200", r.status_code == 200)
        comprobar("…muestra quien compra, productos, precio, total y entrega",
                  all(x in r.text for x in ("Persona Prueba", "351 234 5678", "prueba@ejemplo.com", "30123456",
                                            "Aros Celestes", "$ 12.500", "$ 25.000", "Av. Colón 1234", "Es para regalo")))
        comprobar("…muestra el historial y quién hizo cada cambio",
                  "Transferencia recibida" in r.text and "(duena_prueba)" in r.text)
        comprobar("…muestra las notas internas escapadas (sin HTML activo)",
                  "Retira el jueves &lt;script&gt;" in r.text and "<script>alert(1)" not in r.text)
        comprobar("…un pedido entregado no ofrece botones de cambio de estado", "data-accion=" not in r.text)
        comprobar("…el color se muestra con su muestra", 'fill="#d4af37"' in r.text and "Dorado" in r.text)
        await c.post("/checkout/pedidos", json=compra((aros, 1)))
        r5 = await db.pedidos.find_one(sort=[("_id", -1)])
        r = await c.get(f"/admin/pedidos/{r5['numero']}")
        acciones = re.findall(r'data-accion="([^"]+)"', r.text)
        comprobar("…un pedido sin pagar ofrece solo confirmar el pago y cancelar",
                  sorted(acciones) == ["cancelado", "pagado"], acciones)
        r = await c.get(f"/admin/pedidos/{r5['numero'].split('-')[1].lstrip('0')}")
        comprobar("…también se abre con el número corto", r.status_code == 200 and r5["numero"] in r.text)
        r = await c.get("/admin/pedidos/ARZ-000090")
        comprobar("…un pedido migrado muestra que no tiene precios por producto",
                  r.status_code == 200 and "precio no registrado" in r.text and "anterior al sistema de stock" in r.text)
        comprobar("un pedido de otra tienda → 404", (await c.get("/admin/pedidos/ARZ-000091")).status_code == 404)
        comprobar("un pedido que no existe → 404", (await c.get("/admin/pedidos/ARZ-999999")).status_code == 404)

        # --- Listado, búsqueda y filtros
        r = await c.get("/admin/pedidos")
        comprobar("listado → 200 con los pedidos de la tienda", r.status_code == 200 and all(n in r.text for n in (n1, n2, n3, n4)))
        comprobar("…incluye los pedidos anteriores al panel (sin tienda_id)", "ARZ-000090" in r.text)
        comprobar("…no muestra pedidos de otra tienda", "ARZ-000091" not in r.text and "Otra Tienda" not in r.text)
        comprobar("…escapa los nombres (sin HTML activo)", "&lt;b&gt;Ana&lt;/b&gt;" in r.text and "<b>Ana</b>" not in r.text)
        r = await c.get("/admin/pedidos", params={"q": n2.split("-")[1].lstrip("0")})
        filas = re.findall(r'class="tabla__enlace" href="/admin/pedidos/([^"]+)"', r.text)
        comprobar("buscar por número corto encuentra solo ese pedido", filas == [n2], filas)
        r = await c.get("/admin/pedidos", params={"q": "Pulsera"})
        comprobar("buscar por un texto que no es número avisa y no muestra pedidos",
                  "Buscá por número de pedido" in r.text and "tabla__enlace" not in r.text)
        r = await c.get("/admin/pedidos", params={"estado": "cancelado"})
        filas = set(re.findall(r'class="tabla__enlace" href="/admin/pedidos/([^"]+)"', r.text))
        comprobar("filtrar por estado muestra solo esos pedidos", filas == {n2, n3, "ARZ-000090"}, filas)
        r = await c.get("/admin/pedidos", params={"estado": "atencion"})
        filas = set(re.findall(r'class="tabla__enlace" href="/admin/pedidos/([^"]+)"', r.text))
        comprobar("«Para atender» muestra los pedidos sin pagar, pagados o en preparación", filas == {r5["numero"]}, filas)
        r = await c.get("/admin/pedidos", params={"estado": "inventado"})
        comprobar("un estado inexistente avisa y muestra todos", "Ese estado no existe" in r.text and n1 in r.text)

        # Fechas (hora de Argentina, "hasta" incluye todo el día)
        def en_argentina(*args):
            return datetime(*args, tzinfo=ARG).astimezone(timezone.utc)
        await db.pedidos.update_one({"numero": n2}, {"$set": {"creado": en_argentina(2026, 1, 31, 23, 30)}})
        await db.pedidos.update_one({"numero": n3}, {"$set": {"creado": en_argentina(2026, 2, 1, 0, 10)}})
        await db.pedidos.update_one({"numero": n4}, {"$set": {"creado": en_argentina(2026, 1, 1, 0, 0)}})
        r = await c.get("/admin/pedidos", params={"desde": "2026-01-01", "hasta": "2026-01-31"})
        filas = set(re.findall(r'class="tabla__enlace" href="/admin/pedidos/([^"]+)"', r.text))
        comprobar("filtrar por fechas usa la hora de Argentina e incluye el último día", filas == {n2, n4}, filas)
        r = await c.get("/admin/pedidos", params={"desde": "2026-01-31", "hasta": "2026-01-01"})
        comprobar("fechas invertidas se acomodan solas",
                  set(re.findall(r'class="tabla__enlace" href="/admin/pedidos/([^"]+)"', r.text)) == {n2, n4})
        r = await c.get("/admin/pedidos", params={"desde": "31/01/2026"})
        comprobar("una fecha inválida se ignora con aviso", "Alguna fecha no es válida" in r.text and n1 in r.text)
        r = await c.get("/admin/pedidos", params={"estado": "cancelado", "desde": "2026-01-01", "hasta": "2026-01-31"})
        comprobar("estado y fechas se combinan",
                  set(re.findall(r'class="tabla__enlace" href="/admin/pedidos/([^"]+)"', r.text)) == {n2})

        # Paginación
        ahora = datetime.now(timezone.utc)
        await db.pedidos.insert_many([{
            "numero": f"ARZ-{500 + i:06d}", "tienda_id": config.TIENDA_ID, "creado": ahora - timedelta(days=200, minutes=i),
            "nombre": f"Relleno {i}", "items": [{"cantidad": 1}], "total": 100, "estado": "entregado",
            "stock_estado": "confirmado", "historial": []} for i in range(30)])
        r1p = await c.get("/admin/pedidos", params={"estado": "entregado"})
        r2p = await c.get("/admin/pedidos", params={"estado": "entregado", "pagina": "2"})
        f1 = re.findall(r'class="tabla__enlace" href="/admin/pedidos/([^"]+)"', r1p.text)
        f2 = re.findall(r'class="tabla__enlace" href="/admin/pedidos/([^"]+)"', r2p.text)
        comprobar("el listado se pagina de a 25, sin repetir pedidos",
                  len(f1) == 25 and len(f2) == 7 and not set(f1) & set(f2) and "Página 2 de 2" in r2p.text, (len(f1), len(f2)))
        r = await c.get("/admin/pedidos", params={"pagina": "999"})
        comprobar("una página que no existe muestra la última", r.status_code == 200 and "Página 2 de 2" in r.text)
        await db.pedidos.delete_many({"nombre": {"$regex": "^Relleno "}})

    # ------------------------------------------------------------ tablero
    ahora = datetime.now(timezone.utc)
    hace_40 = ahora - timedelta(days=40)
    base = {"tienda_id": config.TIENDA_ID, "nombre": "Tablero", "items": [{"producto_id": aros, "cantidad": 1}]}
    await db.pedidos.insert_many([
        # pagado este mes → cuenta
        {**base, "numero": "ARZ-000701", "creado": ahora, "total": 1000, "costo_envio": 200, "estado": "preparando",
         "stock_estado": "confirmado", "historial": [{"estado": "pagado", "fecha": ahora}]},
        # creado el mes pasado pero pagado este mes → cuenta
        {**base, "numero": "ARZ-000702", "creado": hace_40, "total": 2000, "estado": "pagado",
         "stock_estado": "confirmado", "historial": [{"estado": "pagado", "fecha": ahora}]},
        # pagado el mes pasado → no cuenta
        {**base, "numero": "ARZ-000703", "creado": hace_40, "total": 4000, "estado": "entregado",
         "stock_estado": "confirmado", "historial": [{"estado": "pagado", "fecha": hace_40}]},
        # pagado este mes y después cancelado → no cuenta
        {**base, "numero": "ARZ-000704", "creado": ahora, "total": 8000, "estado": "cancelado",
         "stock_estado": "liberado", "historial": [{"estado": "pagado", "fecha": ahora}, {"estado": "cancelado", "fecha": ahora}]},
        # reserva que vence en 2 h → "por vencer"; esperando el pago → no cuenta como venta
        {**base, "numero": "ARZ-000705", "creado": ahora, "total": 16000, "estado": "pendiente_pago",
         "stock_estado": "reservado", "reserva_vence": ahora + timedelta(hours=2), "historial": [],
         "items": [{"producto_id": collar, "cantidad": 2}]},
        # reserva que vence en 30 h → todavía no
        {**base, "numero": "ARZ-000706", "creado": ahora, "total": 100, "estado": "pendiente_pago",
         "stock_estado": "reservado", "reserva_vence": ahora + timedelta(hours=30), "historial": []},
        # de otra tienda, pagado este mes → no cuenta
        {**base, "tienda_id": "otra", "numero": "ARZ-000707", "creado": ahora, "total": 32000, "estado": "pagado",
         "stock_estado": "confirmado", "historial": [{"estado": "pagado", "fecha": ahora}]},
    ])
    # n4 (retiro, entregado) se pagó en esta corrida: también cuenta (9000);
    # n1 se cobró con el envío cotizado: 25000 + 4500
    ventas = await panel_pedidos.ventas_del_mes()
    comprobar("ventas del mes: suma solo los pagos confirmados este mes que siguen en pie",
              ventas["total"] == 1000 + 2000 + 9000 + 29500 and ventas["pedidos"] == 4, ventas)
    comprobar("…y separa lo cobrado en envíos (incluye el envío cotizado)", ventas["envios"] == 200 + 4500, ventas)
    vencen = await panel_pedidos.reservas_por_vencer()
    comprobar("reservas por vencer: solo las que vencen dentro del aviso",
              [p["numero"] for p in vencen["pedidos"]] == ["ARZ-000705"], vencen)
    cuentas = await panel_pedidos.conteos()
    reales = {e: await db.pedidos.count_documents({"estado": e, "$or": [{"tienda_id": config.TIENDA_ID},
                                                                         {"tienda_id": {"$exists": False}}]})
              for e in servicio.ESTADOS}
    comprobar("los conteos por estado coinciden con la base", all(cuentas.get(e, 0) == n for e, n in reales.items()),
              (dict(cuentas), reales))
    stock = await panel_pedidos.stock()
    nombres = lambda clave: [x["nombre"] for x in stock[clave]]  # noqa: E731
    comprobar("productos sin stock (sin contar otras tiendas)", nombres("sin_stock") == ["Collar Luna"], nombres("sin_stock"))
    comprobar(f"productos con stock bajo ({config.STOCK_BAJO} o menos)", nombres("bajo") == ["Pulsera Amber"], nombres("bajo"))
    comprobar("productos sin fotos (una foto en blanco no cuenta)", nombres("sin_fotos") == ["Choker Mar", "Collar Luna"],
              nombres("sin_fotos"))
    comprobar("el producto sin stock informa las unidades reservadas en pedidos sin pagar",
              stock["sin_stock"][0]["reservadas"] == 2)

    async with cliente("10.1.0.4") as c:
        await ingresar(c, "duena_prueba", CLAVE_DUENA)
        r = await c.get("/admin")
        texto = r.text
        comprobar("el inicio de la dueña → 200", r.status_code == 200)
        comprobar("…muestra lo que hay para atender y la reserva por vencer",
                  "Para atender" in texto and "La reserva de ARZ-000705 vence en" in texto)
        comprobar("…muestra las ventas del mes con su monto", f"$ {41500:,}".replace(",", ".") in texto and "Ventas de" in texto)
        comprobar("…muestra los productos sin stock, con stock bajo y sin fotos",
                  all(x in texto for x in ("Collar Luna", "Pulsera Amber", "Choker Mar")))
        comprobar("…no muestra nada de otra tienda", "ARZ-000707" not in texto and "Producto de otra tienda" not in texto)
        comprobar("…muestra los últimos pedidos con enlace", 'href="/admin/pedidos/ARZ-000706"' in texto)
        r = await c.get("/admin/actividad")
        comprobar("la Actividad muestra los cambios de pedidos con enlace al pedido",
                  f'href="/admin/pedidos/{n1}"' in r.text and "de Pagado a En preparación" in r.text)

    # ------------------------------------------------ vencimiento automático
    await db.pedidos.update_one({"numero": "ARZ-000705"}, {"$set": {"reserva_vence": ahora - timedelta(minutes=1)}})
    stock_collar = await stock_de(collar)
    await servicio.vencer_reservas()
    comprobar("el vencimiento automático sigue funcionando y devuelve el stock",
              (await pedido("ARZ-000705"))["estado"] == "vencido" and await stock_de(collar) == stock_collar + 2)

    comprobar("el vencimiento automático (origen sistema) no se audita como acción de una persona",
              await db.auditoria.count_documents({"detalle.numero": "ARZ-000705"}) == 0)

    # ------------------------------------- toda vía administrativa se audita
    try:
        await servicio.cambiar_estado((await pedido(n4))["_id"], "cancelado", motivo="x", origen="panel")
        comprobar("el servicio rechaza un cambio del panel sin usuario", False)
    except ValueError:
        comprobar("el servicio rechaza un cambio del panel sin usuario", True)
    try:
        await servicio.cambiar_estado((await pedido(n4))["_id"], "cancelado", motivo="x", origen="api")
        comprobar("el servicio rechaza un cambio de la API sin usuario", False)
    except ValueError:
        comprobar("el servicio rechaza un cambio de la API sin usuario", True)

    # ------------------------------------------- API con token (PATCH /pedidos)
    await db.usuarios.insert_many([
        {"username": "inactiva_prueba", "password": hashear(CLAVE_DUENA), "rol": "duena",
         "tienda_id": config.TIENDA_ID, "activo": False},
        {"username": "otra_tienda_prueba", "password": hashear(CLAVE_DUENA), "rol": "duena", "tienda_id": "otra"},
        {"username": "cambio_prueba", "password": hashear(CLAVE_DUENA), "rol": "duena", "tienda_id": config.TIENDA_ID},
    ])
    token_cambio = crear_token("cambio_prueba")
    await db.usuarios.update_one({"username": "cambio_prueba"}, {"$set": {
        "password_cambiada": datetime.now(timezone.utc) + timedelta(seconds=2)}})
    sin_iat = jwt.encode({"sub": "duena_prueba", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
                         SECRET_KEY, algorithm=ALGORITHM)
    vencido = jwt.encode({"sub": "duena_prueba", "iat": 1, "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
                         SECRET_KEY, algorithm=ALGORITHM)
    falso = jwt.encode({"sub": "duena_prueba", "iat": int(datetime.now(timezone.utc).timestamp()),
                        "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}, "otra-clave-cualquiera-de-32-bytes!",
                       algorithm=ALGORITHM)
    async with cliente(origen=None) as tienda:
        r6 = await tienda.post("/checkout/pedidos", json=compra((aros, 1), nombre="Cancela Por API"))
        n6 = r6.json()["numero"]
        stock_antes = await stock_de(aros)

        async def patch(token, nuevo="cancelado", motivo="el cliente", numero=n6):
            cab = {"Authorization": f"Bearer {token}"} if token else {}
            return await tienda.patch(f"/pedidos/{numero}/estado", headers={**cab, "User-Agent": "prueba-api"},
                                      json={"estado": nuevo, "motivo": motivo})

        for nombre, token, codigo in [
            ("sin token", None, 401), ("con un token firmado con otra clave", falso, 401),
            ("con un token vencido", vencido, 401), ("con un token sin fecha de emisión", sin_iat, 401),
            ("de una cuenta que no existe", crear_token("fantasma_prueba"), 401),
            ("de una cuenta desactivada", crear_token("inactiva_prueba"), 401),
            ("de una cuenta de otra tienda", crear_token("otra_tienda_prueba"), 401),
            ("emitido antes del último cambio de contraseña", token_cambio, 401),
            ("de una cuenta sin permiso de pedidos (editor)", crear_token("editor_prueba"), 403),
        ]:
            r = await patch(token)
            comprobar(f"API: cambiar un estado {nombre} → {codigo}", r.status_code == codigo, (r.status_code, r.text[:120]))
        comprobar("…ninguno de esos intentos cambió el pedido",
                  (await pedido(n6))["estado"] == "pendiente_pago" and await stock_de(aros) == stock_antes)
        editor = {"Authorization": f"Bearer {crear_token('editor_prueba')}"}
        comprobar("API: el editor tampoco puede listar ni ver pedidos (403)",
                  (await tienda.get("/pedidos/", headers=editor)).status_code == 403
                  and (await tienda.get(f"/pedidos/{n6}", headers=editor)).status_code == 403)
        comprobar("API: listar pedidos sin token → 401", (await tienda.get("/pedidos/")).status_code == 401)

        duena = crear_token("duena_prueba")
        comprobar("API: la dueña puede listar y ver pedidos",
                  (await tienda.get("/pedidos/", headers={"Authorization": f"Bearer {duena}"})).status_code == 200
                  and (await tienda.get(f"/pedidos/{n6}", headers={"Authorization": f"Bearer {duena}"})).status_code == 200)
        await probar_listado_api(tienda, {"Authorization": f"Bearer {duena}"})
        r = await patch(duena)
        p6 = await pedido(n6)
        comprobar("API: la dueña cancela por PATCH → 200 y el stock vuelve",
                  r.status_code == 200 and p6["estado"] == "cancelado" and await stock_de(aros) == stock_antes + 1, r.text)
        ultimo = p6["historial"][-1]
        comprobar("…el historial separa bien el motivo de la devolución",
                  ultimo["motivo"] == "el cliente. Stock devuelto.", ultimo["motivo"])
        comprobar("…y registra quién lo hizo y que fue por la API",
                  ultimo["usuario"] == "duena_prueba" and ultimo["origen"] == "api")
        evento = await db.auditoria.find_one({"accion": "pedido_estado", "detalle.numero": n6})
        comprobar("…y queda en la auditoría, con origen API, IP y navegador",
                  evento and evento["origen"] == "api" and evento["usuario"] == "duena_prueba"
                  and evento["detalle"] == {"numero": n6, "desde": "pendiente_pago", "hasta": "cancelado"}
                  and evento["ip"] == "127.0.0.1" and evento["agente"] == "prueba-api" and evento["tienda_id"] == config.TIENDA_ID)
        comprobar("…con el id interno de la cuenta que usó el token", evento["usuario_id"] == id_duena)
        r = await patch(duena)
        comprobar("…repetirlo no cambia nada ni duplica la auditoría",
                  r.status_code == 200 and r.json()["cambio"] is False
                  and await db.auditoria.count_documents({"accion": "pedido_estado", "detalle.numero": n6}) == 1)
        r = await patch(duena, "pagado", None, numero=n6)
        comprobar("…y un pedido cancelado no se reabre por la API (409)", r.status_code == 409)

        # La API tampoco puede cobrar un pedido con el envío sin definir
        r7 = await tienda.post("/checkout/pedidos", json=compra((aros, 1), entrega=DOMICILIO, nombre="Envio Por API"))
        n7 = r7.json()["numero"]
        r = await patch(duena, "pagado", None, numero=n7)
        comprobar("API: con el envío a cotizar no se puede confirmar el pago (409)",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "envio_pendiente"
                  and (await pedido(n7))["estado"] == "pendiente_pago")
        p7 = await pedido(n7)
        await servicio.cotizar_envio(p7["_id"], 3000, costo_visto=None, usuario="duena_prueba")
        p7 = await pedido(n7)
        comprobar("el pedido con envío cotizado sin aceptar pide esperar la aceptación (no cobrar)",
                  [m["clave"] for m in panel_pedidos.atencion(p7)][-1] == "aceptar_envio"
                  and "cobrar" not in [m["clave"] for m in panel_pedidos.atencion(p7)],
                  panel_pedidos.atencion(p7))
        t = await panel_pedidos.tablero(con_pedidos=True, con_productos=False)
        comprobar("el tablero cuenta los envíos que esperan aceptación", t["por_aceptar"] == 1 and t["a_cotizar"] == 0, t)
        r = await patch(duena, "pagado", None, numero=n7)
        comprobar("API: con el envío cotizado sin aceptar tampoco se cobra (409)", r.status_code == 409)

    # ---------------------------------------------------------------- WhatsApp
    casos = {
        "351 234 5678": "5493512345678", "0351 15-234-5678": "5493512345678", "+54 9 351 234-5678": "5493512345678",
        "+54 351 15 234 5678": "5493512345678", "(011) 15 5555-4444": "5491155554444", "11 5555-4444": "5491155554444",
        "549 3512345678": "5493512345678", "0381 155-123456": "5493815123456", "+34 612 345 678": "34612345678",
        "234 5678": None, "15 234 5678": None, "": None, None: None, "hola": None,
    }
    for entrada, esperado in casos.items():
        comprobar(f"WhatsApp: {entrada!r} → {esperado}", panel_pedidos.whatsapp(entrada) == esperado,
                  panel_pedidos.whatsapp(entrada))
    async with cliente("10.1.0.5") as c:
        await ingresar(c, "duena_prueba", CLAVE_DUENA)
        r = await c.get(f"/admin/pedidos/{n6}")
        comprobar("el teléfono del detalle abre WhatsApp (no una llamada)",
                  'href="https://wa.me/5493512345678"' in r.text and 'href="tel:' not in r.text
                  and 'target="_blank" rel="noopener"' in r.text)
        await db.pedidos.update_one({"numero": n6}, {"$set": {"comprador.telefono": "234 5678"}})
        r = await c.get(f"/admin/pedidos/{n6}")
        comprobar("…si al número le falta el código de área, lo muestra sin enlace y lo avisa",
                  "wa.me" not in r.text.split('id="titulo-cliente"')[1] and "código de área" in r.text)
        r = await c.get("/admin/actividad")
        comprobar("la Actividad muestra los cambios hechos por la API y el envío cotizado",
                  f'href="/admin/pedidos/{n6}"' in r.text and "Cargó el costo de envío" in r.text
                  and "envío $ 4.500, total $ 29.500" in r.text)

    # ------------------------------------------------ la tienda sigue igual
    async with cliente(origen=None) as tienda:
        for ruta in ("/", "/productos-tienda", "/carrito", "/checkout", "/contacto", "/nosotros", "/productos/"):
            r = await tienda.get(ruta)
            comprobar(f"la tienda: {ruta} → 200", r.status_code == 200)

    indices = await db.pedidos.index_information()
    comprobar("índice para el listado por estado y fecha", "por_estado_fecha" in indices)

    huella_despues = await huella_real()
    comprobar("la base real (mi_tienda) no cambió ni un documento", huella_antes == huella_despues and huella_antes,
              [k for k in huella_antes if huella_antes.get(k) != huella_despues.get(k)])


CAMPOS_RESUMEN = {"_id", "numero", "creado", "estado", "cliente", "unidades", "total", "entrega", "total_pendiente"}


async def probar_listado_api(c, auth):
    """Auditoría B3: GET /pedidos/ paginado, de esta tienda y sin datos personales."""
    de_esta = {"$or": [{"tienda_id": config.TIENDA_ID}, {"tienda_id": {"$exists": False}}]}
    # Pedidos de relleno (datos inventados) para tener varias páginas; se borran al final
    momento = datetime.now(timezone.utc) - timedelta(days=30)
    relleno = await db.pedidos.insert_many(
        [{"numero": f"ARZ-{800 + i:06d}", "creado": momento, "estado": "pagado", "total": 1000,
          "comprador": {"nombre": f"Relleno {i}", "telefono": "351 234 5678", "email": "prueba@ejemplo.com"},
          "items": [{"cantidad": 1}], "notas_internas": "nota privada", "historial": [],
          **({"tienda_id": config.TIENDA_ID} if i % 2 else {})} for i in range(70)]
        + [{"numero": f"ARZ-{900 + i:06d}", "tienda_id": "otra", "creado": momento, "estado": "pagado", "total": 1,
            "comprador": {"nombre": "Ajeno"}, "items": [], "historial": []} for i in range(5)])
    total = await db.pedidos.count_documents(de_esta)
    ajenos = {p["numero"] for p in await db.pedidos.find({"tienda_id": {"$nin": [config.TIENDA_ID], "$exists": True}}).to_list()}
    comprobar("(datos) hay pedidos de otra tienda y más de una página de 50",
              {"ARZ-000091", "ARZ-000707"} <= ajenos and total > 50, (ajenos, total))

    r = await c.get("/pedidos/", headers=auth)
    lista = r.json()
    comprobar("listado: sigue siendo una lista, de a 50 por defecto",
              r.status_code == 200 and isinstance(lista, list) and len(lista) == 50, len(lista))
    comprobar("listado: el total y la página van en cabeceras",
              (r.headers.get("x-total-count"), r.headers.get("x-pagina"), r.headers.get("x-limite")) == (str(total), "1", "50"),
              dict(r.headers))
    comprobar("listado: no se guarda en caché", r.headers.get("cache-control") == "no-store")
    comprobar("listado: cada pedido trae solo el resumen", all(set(p) == CAMPOS_RESUMEN for p in lista),
              [sorted(set(p) ^ CAMPOS_RESUMEN) for p in lista if set(p) != CAMPOS_RESUMEN][:2])
    texto = json.dumps(lista)
    sensibles = ["351 234 5678", "prueba@ejemplo.com", "30123456", "telefono", "email", "dni", "direccion",
                 "notas_internas", "historial", "correos", "clave_idempotencia", "comprador", "items"]
    comprobar("listado: sin teléfono, correo, DNI, dirección, notas, historial ni correos",
              not [s for s in sensibles if s in texto], [s for s in sensibles if s in texto])

    # Recorrer todas las páginas de a 100 (el máximo)
    vistos, pagina = [], 1
    while True:
        r = await c.get(f"/pedidos/?limite=100&pagina={pagina}", headers=auth)
        if r.status_code != 200 or not r.json():
            break
        vistos += r.json()
        pagina += 1
    numeros = [p["numero"] for p in vistos]
    comprobar("paginación: recorriendo las páginas salen todos, sin repetir", len(vistos) == total == len({p["_id"] for p in vistos}),
              (len(vistos), total))
    comprobar("paginación: del más nuevo al más viejo", [p["_id"] for p in vistos] == sorted((p["_id"] for p in vistos), reverse=True))
    comprobar("aislamiento: ningún pedido de otra tienda en el listado", not ajenos & set(numeros), ajenos & set(numeros))
    comprobar("aislamiento: los pedidos anteriores al panel (sin tienda_id) sí están", "ARZ-000090" in numeros)
    r = await c.get(f"/pedidos/?limite=100&pagina={pagina + 5}", headers=auth)
    comprobar("una página que no existe → lista vacía con el total", r.status_code == 200 and r.json() == []
              and r.headers.get("x-total-count") == str(total))
    resumen = next(p for p in vistos if p["numero"] == "ARZ-000090")
    comprobar("el resumen trae nombre, unidades, total y estado",
              resumen["cliente"] == "Pedido Migrado" and resumen["unidades"] == 1 and resumen["total"] == 9000
              and resumen["estado"] == (await pedido("ARZ-000090"))["estado"], resumen)

    pagados = await db.pedidos.count_documents({"$and": [de_esta, {"estado": "pagado"}]})
    r = await c.get("/pedidos/?estado=pagado&limite=100", headers=auth)
    comprobar("filtro por estado: solo ese estado, de esta tienda, con su total",
              r.status_code == 200 and all(p["estado"] == "pagado" for p in r.json())
              and r.headers.get("x-total-count") == str(pagados) and "ARZ-000707" not in json.dumps(r.json()), r.text[:200])
    for nombre, consulta in [("límite 0", "limite=0"), ("límite 101", "limite=101"), ("página 0", "pagina=0"),
                             ("límite no numérico", "limite=todos"), ("estado demasiado largo", "estado=" + "x" * 31)]:
        r = await c.get(f"/pedidos/?{consulta}", headers=auth)
        comprobar(f"listado con {nombre} → 422", r.status_code == 422, r.status_code)

    # --- detalle y cambio de estado: tampoco alcanzan pedidos de otra tienda --------------
    ajeno = await db.pedidos.find_one({"numero": "ARZ-000707"})
    for ref in ("ARZ-000707", "arz-000707", "707", str(ajeno["_id"])):
        r = await c.get(f"/pedidos/{ref}", headers=auth)
        comprobar(f"detalle de un pedido de otra tienda ({ref}) → 404", r.status_code == 404, r.status_code)
    r = await c.patch("/pedidos/ARZ-000091/estado", headers=auth, json={"estado": "cancelado", "motivo": "x"})
    comprobar("cambiar el estado de un pedido de otra tienda → 404 y no cambia",
              r.status_code == 404 and (await pedido("ARZ-000091"))["estado"] == "pendiente_pago")
    r = await c.get("/pedidos/ARZ-000090", headers=auth)
    comprobar("el detalle de un pedido propio sigue completo (contrato sin cambios)",
              r.status_code == 200 and r.json()["comprador"]["nombre"] == "Pedido Migrado"
              and "clave_idempotencia" not in r.json() and r.headers.get("cache-control") == "no-store")
    comprobar("el detalle también acepta el número corto ('90')",
              (await c.get("/pedidos/90", headers=auth)).json().get("numero") == "ARZ-000090")
    comprobar("un número inexistente o un texto cualquiera → 404",
              (await c.get("/pedidos/ARZ-999999", headers=auth)).status_code == 404
              and (await c.get("/pedidos/cualquier-cosa", headers=auth)).status_code == 404)
    await db.pedidos.delete_many({"_id": {"$in": relleno.inserted_ids}})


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
