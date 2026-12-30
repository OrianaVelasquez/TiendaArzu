"""Pruebas del checkout (etapa 2).

Igual que pruebas/probar_pedidos.py: usan una base DESCARTABLE en el mismo
cluster (nunca "mi_tienda"), que se elimina al terminar.

    .venv/Scripts/python.exe pruebas/probar_checkout.py
"""

import asyncio
import secrets
import os
import sys
import uuid
from pathlib import Path

BASE = f"arzu_pruebas_{uuid.uuid4().hex[:8]}"
os.environ["MONGODB_DB"] = BASE
os.environ["CORREO_MODO"] = "prueba"   # correos en memoria: nunca sale nada
# Límite de pedidos por IP muy alto: las pruebas crean muchos pedidos desde la misma IP
os.environ["PEDIDOS_POR_IP_15_MIN"] = os.environ["PEDIDOS_POR_IP_DIA"] = "100000"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
from bson import ObjectId  # noqa: E402

from database import db  # noqa: E402
from main import app  # noqa: E402
import config  # noqa: E402
from security import crear_token, hashear  # noqa: E402
from servicios import pedidos as servicio  # noqa: E402

assert db.name == BASE and BASE != "mi_tienda"

resultados = []


def comprobar(nombre, condicion, detalle=""):
    resultados.append((nombre, bool(condicion)))
    print(("OK   " if condicion else "FALLA"), nombre, detalle if not condicion else "")


async def producto(nombre, stock, precio=1000, colores=(), fotos=()):
    r = await db.productos.insert_one({"nombre": nombre, "categoria": "aros", "tipo": None, "precio": precio,
                                       "colores": list(colores), "fotos": list(fotos), "stock": stock})
    return str(r.inserted_id)


async def stock(pid):
    return (await db.productos.find_one({"_id": ObjectId(pid)}))["stock"]


async def cantidad_pedidos():
    return await db.pedidos.count_documents({})


# Etapa E: Andreani ya no se ofrece. Otra localidad pide la dirección completa;
# la moto, calle y número dentro de Circunvalación (Córdoba capital).
DOMICILIO = {"metodo": "otra_localidad", "direccion": {
    "codigo_postal": "x5000abc", "provincia": "Córdoba", "localidad": "  Villa Allende ",
    "calle": "Av. Hipólito Yrigoyen", "numero": "123", "piso": "4", "departamento": "B",
    "referencias": "Timbre 4B"}}
SUCURSAL = {"metodo": "moto", "dentro_circunvalacion": True, "direccion": {
    "provincia": "Salta", "localidad": "Otra", "calle": "Bv. San Juan", "numero": "1"}}
RETIRO = {"metodo": "retiro", "direccion": {"codigo_postal": "5000", "provincia": "Córdoba",
                                            "localidad": "Córdoba", "calle": "No va", "numero": "1"}}


def compra(*items, entrega=None, **extra):
    datos = {"nombre": "Clienta Prueba", "telefono": "351 234 5678", "email": "Clienta@Ejemplo.com",
             "dni": "30.123.456", "entrega": entrega or RETIRO,
             "items": [{"producto_id": p, "cantidad": c, "color": col} for p, c, col in
                       ((i + (None,))[:3] for i in items)]}
    datos.update(extra)
    return datos


async def main():
    await servicio.asegurar_indices()
    # La API de pedidos exige una cuenta real y activa con permiso "pedidos":
    # se crea en esta base descartable (la contraseña no se usa, es aleatoria).
    await db.usuarios.insert_one({"username": "pruebas", "password": hashear(secrets.token_urlsafe(24)),
                                  "rol": "duena", "tienda_id": config.TIENDA_ID})
    auth = {"Authorization": f"Bearer {crear_token('pruebas')}"}
    transporte = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transporte, base_url="http://prueba") as c:

        # --- Página ------------------------------------------------------------
        r = await c.get("/checkout")
        comprobar("GET /checkout muestra la página", r.status_code == 200 and "Finalizar compra" in r.text)
        comprobar("la página lista las 24 provincias", r.text.count("<option>") == 24)
        for ruta in ("/", "/productos-tienda", "/carrito", "/contacto", "/nosotros"):
            r = await c.get(ruta)
            comprobar(f"la página {ruta} sigue funcionando", r.status_code == 200)

        # --- Resumen con precios del servidor ------------------------------------
        a = await producto("Aros Sol", 5, precio=1500, colores=["#D4AF37", "#c0c0c0"], fotos=["/static/x.webp"])
        b = await producto("Pulsera Luna", 1, precio=2000)
        agotado = await producto("Collar Agotado", 0, precio=3000)

        r = await c.post("/checkout/resumen", json={"items": [
            {"producto_id": a, "cantidad": 2, "color": "#d4af37", "precio": 1}, {"producto_id": b, "cantidad": 1}]})
        d = r.json()
        comprobar("resumen: precios de la base, ignora el precio enviado", r.status_code == 200 and d["subtotal"] == 5000, d)
        comprobar("resumen: nombre, foto, color, cantidad, unitario y subtotal",
                  d["items"][0] == {**d["items"][0], "nombre": "Aros Sol", "foto": "/static/x.webp", "color": "#d4af37",
                                    "cantidad": 2, "precio_unitario": 1500, "subtotal": 3000})
        comprobar("resumen sin método: envío sin elegir y sin total", d["envio"]["estado"] == "sin_elegir"
                  and d["total"] is None and d["total_confirmado"] is False)
        comprobar("el resumen no reserva stock", await stock(a) == 5 and await stock(b) == 1)

        r = await c.post("/checkout/resumen", json={"items": [{"producto_id": a, "cantidad": 1}], "metodo": "retiro"})
        comprobar("resumen retiro: envío $0", r.json()["envio"]["costo"] == 0 and r.json()["envio"]["estado"] == "sin_costo")
        for metodo in ("otra_localidad", "moto"):   # moto sin COSTO_ENVIO_MOTO: a cotizar
            r = await c.post("/checkout/resumen", json={"items": [{"producto_id": a, "cantidad": 1}], "metodo": metodo})
            e = r.json()["envio"]
            comprobar(f"resumen {metodo}: costo a cotizar, sin precio inventado y total a confirmar",
                      e["costo"] is None and e["estado"] == "a_cotizar" and r.json()["total"] is None
                      and r.json()["subtotal"] == 1500)
        for metodo in ("andreani_domicilio", "andreani_sucursal"):
            r = await c.post("/checkout/resumen", json={"items": [{"producto_id": a, "cantidad": 1}], "metodo": metodo})
            comprobar(f"resumen {metodo}: ya no se ofrece → 422", r.status_code == 422)

        r = await c.post("/checkout/resumen", json={"items": [
            {"producto_id": agotado, "cantidad": 1}, {"producto_id": b, "cantidad": 2},
            {"producto_id": str(ObjectId()), "cantidad": 1}, {"producto_id": a, "cantidad": 1, "color": "#123456"}]})
        d = r.json()
        motivos = [i.get("motivo") for i in d["items"]]
        comprobar("resumen marca sin stock, stock insuficiente, inexistente y color inválido",
                  motivos == ["sin_stock", "stock_insuficiente", "no_existe", "color"] and not d["listo"], motivos)
        comprobar("resumen con problemas no suma esas líneas", d["subtotal"] == 0)
        r = await c.post("/checkout/resumen", json={"items": [], "metodo": "retiro"})
        comprobar("resumen sin productos → 422", r.status_code == 422)

        r = await c.get("/checkout/sucursales", params={"codigo_postal": "5000"})
        comprobar("ya no existe la consulta de sucursales de Andreani", r.status_code == 404)

        # --- Campos obligatorios y validaciones ---------------------------------
        n0 = await cantidad_pedidos()
        casos = {
            "sin nombre": {"nombre": ""},
            "nombre sin apellido": {"nombre": "Clienta"},
            "sin email": {"email": None},
            "email inválido": {"email": "no-es-mail"},
            "DNI corto": {"dni": "123"},
            "sin teléfono": {"telefono": ""},
            "teléfono inválido": {"telefono": "123"},
            "sin método de entrega": {"entrega": None},
            "método inexistente": {"entrega": {"metodo": "drone"}},
            "Andreani a domicilio ya no se ofrece": {"entrega": {**DOMICILIO, "metodo": "andreani_domicilio"}},
            "Andreani a sucursal ya no se ofrece": {"entrega": {**DOMICILIO, "metodo": "andreani_sucursal"}},
            "domicilio sin dirección": {"entrega": {"metodo": "otra_localidad"}},
            "otra localidad sin código postal": {"entrega": {**DOMICILIO, "direccion": {**DOMICILIO["direccion"], "codigo_postal": ""}}},
            "otra localidad sin provincia": {"entrega": {**DOMICILIO, "direccion": {**DOMICILIO["direccion"], "provincia": None}}},
            "otra localidad sin localidad": {"entrega": {**DOMICILIO, "direccion": {**DOMICILIO["direccion"], "localidad": None}}},
            "moto sin dirección": {"entrega": {"metodo": "moto", "dentro_circunvalacion": True}},
            "moto sin calle": {"entrega": {**SUCURSAL, "direccion": {**SUCURSAL["direccion"], "calle": " "}}},
            "moto sin declarar Circunvalación": {"entrega": {**SUCURSAL, "dentro_circunvalacion": False}},
            "domicilio sin calle": {"entrega": {**DOMICILIO, "direccion": {**DOMICILIO["direccion"], "calle": ""}}},
            "domicilio sin número": {"entrega": {**DOMICILIO, "direccion": {**DOMICILIO["direccion"], "numero": None}}},
            "código postal inválido": {"entrega": {**DOMICILIO, "direccion": {**DOMICILIO["direccion"], "codigo_postal": "50"}}},
            "provincia inventada": {"entrega": {**DOMICILIO, "direccion": {**DOMICILIO["direccion"], "provincia": "Narnia"}}},
            "notas demasiado largas": {"notas": "x" * 501},
            "cantidad cero": {"items": [{"producto_id": a, "cantidad": 0}]},
        }
        for nombre, cambio in casos.items():
            datos = compra((a, 1))
            datos.update(cambio)
            if cambio.get("entrega", 1) is None:
                datos.pop("entrega")
            if "email" in cambio and cambio["email"] is None:
                datos.pop("email")
            r = await c.post("/checkout/pedidos", json=datos)
            comprobar(f"validación: {nombre} → 422", r.status_code == 422, r.status_code)
        comprobar("ninguna validación fallida crea pedidos ni toca stock", await cantidad_pedidos() == n0 and await stock(a) == 5)

        # --- Las tres entregas ---------------------------------------------------
        r = await c.post("/checkout/pedidos", json=compra((a, 2, "#D4AF37"), entrega=DOMICILIO, notas="Es\x07 para regalo"))
        d = r.json()
        comprobar("domicilio: 201 con número ARZ", r.status_code == 201 and d["numero"].startswith("ARZ-"), r.text)
        comprobar("otra localidad: productos 3000, envío a cotizar, total a confirmar (None)",
                  d["subtotal"] == 3000 and d["costo_envio"] is None and d["total"] is None
                  and d["total_confirmado"] is False and d["entrega"]["costo_estado"] == "a_cotizar")
        comprobar("la respuesta no expone datos personales",
                  not ({"nombre", "telefono", "email", "dni", "comprador"} & set(d)) and "direccion" not in d["entrega"])
        comprobar("domicilio: stock reservado (5 → 3)", await stock(a) == 3)
        doc = await db.pedidos.find_one({"_id": ObjectId(d["id"])})
        comprobar("guarda comprador completo normalizado",
                  doc["comprador"] == {"nombre": "Clienta Prueba", "telefono": "351 234 5678",
                                       "email": "clienta@ejemplo.com", "dni": "30123456"}, doc["comprador"])
        comprobar("guarda dirección normalizada",
                  doc["entrega"]["direccion"] == {"codigo_postal": "X5000ABC", "provincia": "Córdoba", "localidad": "Villa Allende",
                                                  "calle": "Av. Hipólito Yrigoyen", "numero": "123", "piso": "4",
                                                  "departamento": "B", "referencias": "Timbre 4B"}, doc["entrega"]["direccion"])
        comprobar("guarda método, sin proveedor y costo pendiente",
                  doc["entrega"]["metodo"] == "otra_localidad" and doc["entrega"]["proveedor"] is None
                  and doc["entrega"]["costo_estado"] == "a_cotizar" and doc["entrega"]["costo"] is None)
        comprobar("pedido de checkout: estado, reserva, historial y origen",
                  doc["estado"] == "pendiente_pago" and doc["stock_estado"] == "reservado" and doc["reserva_vence"]
                  and len(doc["historial"]) == 1 and doc["origen"] == "checkout" and doc["subtotal"] == 3000)
        comprobar("guarda nombre y precio del momento", doc["items"][0]["nombre"] == "Aros Sol" and doc["items"][0]["precio_unitario"] == 1500)
        comprobar("limpia caracteres de control en las notas", doc["notas"] == "Es para regalo", repr(doc["notas"]))

        r = await c.post("/checkout/pedidos", json=compra((a, 1), entrega=SUCURSAL))
        doc = await db.pedidos.find_one({"_id": ObjectId(r.json()["id"])})
        comprobar("moto: 201, siempre Córdoba capital aunque llegue otra provincia",
                  r.status_code == 201 and doc["entrega"]["direccion"] == {"provincia": "Córdoba", "localidad": "Córdoba",
                                                                          "calle": "Bv. San Juan", "numero": "1"}, doc["entrega"])
        comprobar("moto: guarda la declaración de Circunvalación y queda a cotizar sin COSTO_ENVIO_MOTO",
                  doc["entrega"]["dentro_circunvalacion"] is True and doc["entrega"]["costo_estado"] == "a_cotizar"
                  and doc["entrega"]["costo"] is None)
        r2 = await c.post("/checkout/pedidos", json=compra((a, 1), dni="", entrega={**SUCURSAL, "sucursal_id": "INVENTADA-1"}))
        doc2 = await db.pedidos.find_one({"_id": ObjectId(r2.json()["id"])})
        comprobar("DNI opcional: sin DNI se crea igual y se guarda vacío",
                  r2.status_code == 201 and doc2["comprador"]["dni"] is None and "sucursal_id" not in doc2["entrega"])
        await servicio.cambiar_estado(ObjectId(r2.json()["id"]), "cancelado", usuario="pruebas")

        r = await c.post("/checkout/pedidos", json=compra((b, 1), entrega=RETIRO))
        d = r.json()
        doc = await db.pedidos.find_one({"_id": ObjectId(d["id"])})
        comprobar("retiro: costo 0 y total final", d["costo_envio"] == 0 and d["total"] == 2000
                  and d["entrega"]["costo_estado"] == "sin_costo")
        comprobar("retiro: no guarda dirección aunque llegue", doc["entrega"]["direccion"] is None)
        comprobar("retiro: stock reservado (1 → 0)", await stock(b) == 0)

        # --- Sin stock, inexistente, color, precios manipulados ------------------
        n0, s_a = await cantidad_pedidos(), await stock(a)
        r = await c.post("/checkout/pedidos", json=compra((a, 1), (b, 1)))
        comprobar("sin stock en un producto → 409 y no reserva ninguno",
                  r.status_code == 409 and await stock(a) == s_a and await cantidad_pedidos() == n0, r.text)
        r = await c.post("/checkout/pedidos", json=compra((str(ObjectId()), 1)))
        comprobar("producto inexistente → 404", r.status_code == 404)
        r = await c.post("/checkout/pedidos", json=compra((a, 1, "#123456")))
        comprobar("color que el producto no tiene → 422 sin reservar", r.status_code == 422 and await stock(a) == s_a)
        r = await c.post("/checkout/pedidos", json={**compra((a, 1)), "total": 1, "subtotal": 1,
                                                    "items": [{"producto_id": a, "cantidad": 1, "precio": 1}]})
        comprobar("precios enviados por el navegador se ignoran", r.status_code == 201 and r.json()["total"] == 1500, r.text)
        await servicio.cambiar_estado(ObjectId(r.json()["id"]), "cancelado", usuario="pruebas")
        s_a = await stock(a)
        r = await c.post("/checkout/pedidos", json=compra((a, 1), total_esperado=999))
        det = r.json().get("detail", {})
        comprobar("total distinto al que se vio → 409 con el total real, sin reservar",
                  r.status_code == 409 and det.get("codigo") == "total_cambio" and det.get("total") == 1500
                  and await stock(a) == s_a, r.text)
        r = await c.post("/checkout/pedidos", json=compra((a, 1), total_esperado=1500))
        comprobar("total esperado correcto → 201", r.status_code == 201)
        await servicio.cambiar_estado(ObjectId(r.json()["id"]), "cancelado", usuario="pruebas")

        # --- Duplicados (doble clic, reintentos) ---------------------------------
        c1 = await producto("Anillo Doble", 3, precio=800)
        clave = {"Idempotency-Key": "prueba-checkout-1"}
        r1 = await c.post("/checkout/pedidos", json=compra((c1, 1)), headers=clave)
        r2 = await c.post("/checkout/pedidos", json=compra((c1, 1)), headers=clave)
        comprobar("reintento con la misma clave devuelve el mismo pedido",
                  r1.json()["id"] == r2.json()["id"] and r1.json()["numero"] == r2.json()["numero"])
        comprobar("el reintento no descuenta stock otra vez (3 → 2)", await stock(c1) == 2)
        clave2 = {"Idempotency-Key": "prueba-checkout-2"}
        respuestas = await asyncio.gather(*[c.post("/checkout/pedidos", json=compra((c1, 1)), headers=clave2) for _ in range(8)])
        ids = {x.json().get("id") for x in respuestas}
        comprobar("8 envíos simultáneos con la misma clave → un solo pedido",
                  len(ids) == 1 and all(x.status_code == 201 for x in respuestas), [x.status_code for x in respuestas])
        comprobar("y una sola reserva (2 → 1)", await stock(c1) == 1)

        # --- Última unidad: varios compradores a la vez ---------------------------
        ultima = await producto("Tobillera Única", 1, precio=900)
        respuestas = await asyncio.gather(*[c.post("/checkout/pedidos", json=compra((ultima, 1))) for _ in range(12)])
        codigos = sorted(x.status_code for x in respuestas)
        comprobar("12 compradores por la última unidad: gana uno", codigos.count(201) == 1 and codigos.count(409) == 11, codigos)
        comprobar("el stock no queda negativo", await stock(ultima) == 0)

        # --- POST /pedidos/ de la etapa 1: retirada en la etapa F ------------------
        antes = (await db.pedidos.count_documents({}), await stock(a))
        r = await c.post("/pedidos/", json={"nombre": "Viejo Formato", "telefono": "11 2345 6789",
                                            "items": [{"producto_id": a, "cantidad": 1, "color": None}]})
        comprobar("POST /pedidos/ anterior responde 410 y apunta al checkout",
                  r.status_code == 410 and r.json()["detail"].get("usar") == "/checkout/pedidos", r.text)
        comprobar("…sin crear pedido ni reservar stock", (await db.pedidos.count_documents({}), await stock(a)) == antes)
        r = await c.get("/pedidos/")
        comprobar("ver pedidos sigue pidiendo sesión", r.status_code == 401)
        r = await c.get(f"/pedidos/{d['numero']}")
        comprobar("un pedido no se puede consultar sin sesión", r.status_code == 401)
        r = await c.get(f"/pedidos/{d['numero']}", headers=auth)
        comprobar("el administrador ve la entrega del pedido", r.status_code == 200 and r.json()["entrega"]["metodo"] == "retiro")
        r = await c.patch(f"/pedidos/{d['numero']}/estado", json={"estado": "cancelado"}, headers=auth)
        comprobar("cancelar un pedido del checkout devuelve su stock", r.status_code == 200 and await stock(b) == 1)
        vencido = await c.post("/checkout/pedidos", json=compra((b, 1)))
        await db.pedidos.update_one({"_id": ObjectId(vencido.json()["id"])},
                                    {"$set": {"reserva_vence": servicio.ahora()}})
        await servicio.vencer_reservas()
        doc = await db.pedidos.find_one({"_id": ObjectId(vencido.json()["id"])})
        comprobar("una reserva vencida del checkout libera el stock", doc["estado"] == "vencido" and await stock(b) == 1)
        numeros = [p["numero"] async for p in db.pedidos.find({}, {"numero": 1})]
        comprobar("números de pedido únicos y correlativos",
                  len(numeros) == len(set(numeros)) and sorted(numeros)[0] == "ARZ-000001")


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
    borrada, real = asyncio.run(limpiar())
print(f"\nBase de prueba {BASE} eliminada: {borrada} | base real intacta: {real}")
fallas = [n for n, ok in resultados if not ok]
print(f"{len(resultados) - len(fallas)}/{len(resultados)} pruebas OK")
sys.exit(1 if fallas else 0)
