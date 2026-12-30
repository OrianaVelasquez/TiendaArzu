"""Pruebas del sistema de pedidos y stock (etapa 1).

Desde la etapa F los pedidos entran solo por POST /checkout/pedidos (con
retiro en el local, que no tiene costo de envío): POST /pedidos/ está
retirada y se comprueba que responde 410 sin crear nada.

Usan una base de datos DESCARTABLE en el mismo cluster (nunca "mi_tienda"):
se crea al empezar y se elimina al terminar.

    .venv/Scripts/python.exe pruebas/probar_pedidos.py
"""

import asyncio
import secrets
import os
import sys
import uuid
from datetime import timedelta
from pathlib import Path

BASE = f"arzu_pruebas_{uuid.uuid4().hex[:8]}"
os.environ["MONGODB_DB"] = BASE
os.environ["CORREO_MODO"] = "prueba"   # correos en memoria: nunca sale nada
# Límite de pedidos por IP muy alto: las pruebas crean muchos pedidos desde la misma IP
os.environ["PEDIDOS_POR_IP_15_MIN"] = os.environ["PEDIDOS_POR_IP_DIA"] = "100000"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
from bson import ObjectId  # noqa: E402

from database import client, db  # noqa: E402
from main import app  # noqa: E402
import config  # noqa: E402
from security import crear_token, hashear  # noqa: E402
from servicios import pedidos as servicio  # noqa: E402

assert db.name == BASE and BASE != "mi_tienda"

resultados = []


def comprobar(nombre, condicion, detalle=""):
    resultados.append((nombre, bool(condicion)))
    print(("OK   " if condicion else "FALLA"), nombre, detalle if not condicion else "")


async def producto(nombre, stock, precio=1000):
    r = await db.productos.insert_one({"nombre": nombre, "categoria": "aros", "tipo": None, "precio": precio,
                                       "colores": [], "fotos": [], "stock": stock})
    return str(r.inserted_id)


async def stock(pid):
    return (await db.productos.find_one({"_id": ObjectId(pid)}))["stock"]


RUTA = "/checkout/pedidos"


def pedido(*items, **extra):
    return {"nombre": "Clienta Prueba", "telefono": "11 2345 6789", "email": "clienta@ejemplo.com",
            "entrega": {"metodo": "retiro"},
            "items": [{"producto_id": p, "cantidad": c, "color": None} for p, c in items], **extra}


async def main():
    await servicio.asegurar_indices()
    # La API de pedidos exige una cuenta real y activa con permiso "pedidos":
    # se crea en esta base descartable (la contraseña no se usa, es aleatoria).
    await db.usuarios.insert_one({"username": "pruebas", "password": hashear(secrets.token_urlsafe(24)),
                                  "rol": "duena", "tienda_id": config.TIENDA_ID})
    token = crear_token("pruebas")
    auth = {"Authorization": f"Bearer {token}"}
    transporte = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transporte, base_url="http://prueba") as c:

        # --- POST /pedidos/ retirada (etapa F) --------------------------------
        a = await producto("Aros Prueba", 5, precio=1500)
        viejo = {"nombre": "Clienta Prueba", "telefono": "11 2345 6789",
                 "items": [{"producto_id": a, "cantidad": 2, "color": None}]}
        r = await c.post("/pedidos/", json=viejo, headers={"Idempotency-Key": "viejo-1"})
        detalle = r.json().get("detail") or {}
        comprobar("POST /pedidos/ responde 410 (retirada)", r.status_code == 410, r.text)
        comprobar("…con código, mensaje y la ruta nueva",
                  detalle.get("codigo") == "ruta_retirada" and detalle.get("mensaje") and detalle.get("usar") == RUTA, detalle)
        r = await c.post("/pedidos/", content=b"no es json", headers={"Content-Type": "application/json"})
        comprobar("…también con un cuerpo inválido (no lo lee)", r.status_code == 410, r.text)
        comprobar("…y no crea pedidos ni toca el stock",
                  await db.pedidos.count_documents({}) == 0 and await stock(a) == 5)
        r = await c.get("/openapi.json")
        comprobar("POST /pedidos/ ya no figura en la documentación de la API",
                  "post" not in r.json()["paths"].get("/pedidos/", {}), r.json()["paths"].get("/pedidos/"))

        # --- Crear pedido -----------------------------------------------------
        r = await c.post(RUTA, json=pedido((a, 2)))
        d = r.json()
        comprobar("POST /checkout/pedidos responde 201", r.status_code == 201, r.text)
        comprobar("la respuesta trae id y total (retiro: sin envío)", "id" in d and d.get("total") == 3000, d)
        comprobar("número legible ARZ-000001", d.get("numero") == "ARZ-000001", d)
        comprobar("estado pendiente_pago con vencimiento", d.get("estado") == "pendiente_pago" and d.get("reserva_vence"), d)
        comprobar("stock reservado (5 → 3)", await stock(a) == 3)
        doc = await db.pedidos.find_one({"_id": ObjectId(d["id"])})
        comprobar("guarda nombre y precio del momento", doc["items"][0]["nombre"] == "Aros Prueba" and doc["items"][0]["precio_unitario"] == 1500)
        comprobar("guarda fecha, comprador e historial", doc.get("creado") and doc["comprador"]["telefono"] and len(doc["historial"]) == 1)

        # --- Validaciones ----------------------------------------------------
        r = await c.post(RUTA, json=pedido((a, 4)))
        comprobar("pedir más que el stock → 409", r.status_code == 409 and "quedan 3" in r.json()["detail"], r.text)
        comprobar("el 409 no descuenta stock", await stock(a) == 3)
        r = await c.post(RUTA, json=pedido((str(ObjectId()), 1)))
        comprobar("producto inexistente → 404", r.status_code == 404)
        r = await c.post(RUTA, json=pedido(("no-es-un-id", 1)))
        comprobar("id inválido → 422", r.status_code == 422)
        r = await c.post(RUTA, json=pedido())
        comprobar("pedido sin productos → 422", r.status_code == 422)
        r = await c.post(RUTA, json={**pedido((a, 1)), "telefono": "123"})
        comprobar("teléfono inválido → 422", r.status_code == 422)
        r = await c.post(RUTA, json=pedido((a, 1), email="no-es-mail"))
        comprobar("email inválido → 422", r.status_code == 422)
        r = await c.post(RUTA, json=pedido((a, 1), email="clienta@ejemplo.com", dni="30.123.456"))
        comprobar("datos opcionales del comprador se guardan", r.status_code == 201)
        doc = await db.pedidos.find_one({"_id": ObjectId(r.json()["id"])})
        comprobar("email y DNI normalizado", doc["comprador"]["email"] == "clienta@ejemplo.com" and doc["comprador"]["dni"] == "30123456")

        # --- Todo o nada con varios productos ---------------------------------
        b = await producto("Pulsera Prueba", 1)
        cc = await producto("Collar Prueba", 0)
        antes_b = await stock(b)
        r = await c.post(RUTA, json=pedido((b, 1), (cc, 1)))
        comprobar("si un producto no alcanza, falla todo el pedido", r.status_code == 409)
        comprobar("…y el otro producto no queda descontado", await stock(b) == antes_b)
        dos_colores = pedido((b, 1), (b, 1))
        r = await c.post(RUTA, json=dos_colores)
        comprobar("dos líneas del mismo producto suman contra el stock", r.status_code == 409 and await stock(b) == 1)

        # --- Concurrencia: la última unidad ------------------------------------
        ultima = await producto("Última unidad", 1)
        respuestas = await asyncio.gather(*[c.post(RUTA, json=pedido((ultima, 1))) for _ in range(25)])
        codigos = sorted(x.status_code for x in respuestas)
        comprobar("25 compras simultáneas de la última unidad: 1 gana", codigos.count(201) == 1 and codigos.count(409) == 24, codigos)
        comprobar("stock final 0, nunca negativo", await stock(ultima) == 0)
        comprobar("un solo pedido creado para esa unidad",
                  await db.pedidos.count_documents({"items.producto_id": ultima}) == 1)

        # --- Idempotencia --------------------------------------------------------
        d1 = await producto("Idempotente", 10)
        h = {"Idempotency-Key": "intento-123"}
        r1 = await c.post(RUTA, json=pedido((d1, 2)), headers=h)
        r2 = await c.post(RUTA, json=pedido((d1, 2)), headers=h)
        comprobar("reintento con la misma clave devuelve el mismo pedido", r1.json()["id"] == r2.json()["id"])
        comprobar("…y descuenta una sola vez (10 → 8)", await stock(d1) == 8)
        h2 = {"Idempotency-Key": "intento-simultaneo"}
        rs = await asyncio.gather(*[c.post(RUTA, json=pedido((d1, 1)), headers=h2) for _ in range(10)])
        ids = {x.json().get("id") for x in rs}
        comprobar("10 envíos simultáneos con la misma clave → 1 pedido", len(ids) == 1 and all(x.status_code == 201 for x in rs), [x.status_code for x in rs])
        comprobar("…y una sola unidad descontada (8 → 7)", await stock(d1) == 7)

        # --- Estados e historial ---------------------------------------------------
        e = await producto("Estados", 4)
        pid = (await c.post(RUTA, json=pedido((e, 2)))).json()["id"]
        r = await c.patch(f"/pedidos/{pid}/estado", json={"estado": "pagado"})
        comprobar("cambiar estado sin login → 401", r.status_code == 401)
        r = await c.patch(f"/pedidos/{pid}/estado", json={"estado": "pagado"}, headers=auth)
        comprobar("pendiente_pago → pagado", r.status_code == 200 and r.json()["pedido"]["stock_estado"] == "confirmado")
        r = await c.patch(f"/pedidos/{pid}/estado", json={"estado": "pagado"}, headers=auth)
        comprobar("repetir 'pagado' no cambia nada", r.json()["cambio"] is False)
        r = await c.patch(f"/pedidos/{pid}/estado", json={"estado": "entregado"}, headers=auth)
        comprobar("transición inválida pagado → entregado → 409", r.status_code == 409)
        comprobar("stock sigue descontado tras pagar (4 → 2)", await stock(e) == 2)
        rs = await asyncio.gather(*[c.patch(f"/pedidos/{pid}/estado", json={"estado": "cancelado"}, headers=auth) for _ in range(5)])
        comprobar("5 cancelaciones simultáneas: una aplica", sum(x.json().get("cambio") is True for x in rs) == 1, [x.text[:80] for x in rs])
        comprobar("…y el stock vuelve una sola vez (2 → 4)", await stock(e) == 4)
        r = await c.get(f"/pedidos/{pid}", headers=auth)
        hist = [h["estado"] for h in r.json()["historial"]]
        comprobar("historial completo", hist == ["pendiente_pago", "pagado", "cancelado"], hist)
        num = r.json()["numero"]
        r = await c.get(f"/pedidos/{num.lower()}", headers=auth)
        comprobar("buscar por número legible", r.status_code == 200 and r.json()["_id"] == pid)

        # Flujo completo hasta entregado
        f = await producto("Flujo", 3)
        pid2 = (await c.post(RUTA, json=pedido((f, 1)))).json()["id"]
        for est in ["pagado", "preparando", "despachado", "entregado"]:
            r = await c.patch(f"/pedidos/{pid2}/estado", json={"estado": est}, headers=auth)
        comprobar("pagado → preparando → despachado → entregado", r.status_code == 200 and r.json()["pedido"]["estado"] == "entregado")
        r = await c.patch(f"/pedidos/{pid2}/estado", json={"estado": "cancelado"}, headers=auth)
        comprobar("un pedido entregado no se puede cancelar", r.status_code == 409 and await stock(f) == 2)

        # --- Vencimiento de reservas ------------------------------------------------
        v = await producto("Vence", 3)
        pid3 = (await c.post(RUTA, json=pedido((v, 3)))).json()["id"]
        comprobar("reserva de 3 unidades (3 → 0)", await stock(v) == 0)
        n = await servicio.vencer_reservas()
        comprobar("una reserva vigente no vence", n == 0 and await stock(v) == 0)
        await db.pedidos.update_one({"_id": ObjectId(pid3)}, {"$set": {"reserva_vence": servicio.ahora() - timedelta(minutes=1)}})
        vencidos = await asyncio.gather(servicio.vencer_reservas(), servicio.vencer_reservas(), servicio.vencer_reservas())
        comprobar("3 limpiezas simultáneas vencen el pedido una vez", sum(vencidos) == 1, vencidos)
        comprobar("…y devuelven el stock una sola vez (0 → 3)", await stock(v) == 3)
        doc = await db.pedidos.find_one({"_id": ObjectId(pid3)})
        comprobar("estado vencido y reserva liberada", doc["estado"] == "vencido" and doc["stock_estado"] == "liberado")
        r = await c.patch(f"/pedidos/{pid3}/estado", json={"estado": "pagado"}, headers=auth)
        comprobar("un pedido vencido no se puede marcar pagado", r.status_code == 409)

        # --- Listado (sigue igual) ----------------------------------------------------
        r = await c.get("/pedidos/")
        comprobar("GET /pedidos/ sigue pidiendo login", r.status_code == 401)
        r = await c.get("/pedidos/", headers=auth)
        comprobar("GET /pedidos/ lista con _id como texto y sin claves internas",
                  r.status_code == 200 and isinstance(r.json()[0]["_id"], str)
                  and all("clave_idempotencia" not in p for p in r.json()))
        r = await c.get("/pedidos/?estado=vencido", headers=auth)
        comprobar("filtro por estado", r.status_code == 200 and len(r.json()) == 1)

    # --- Migración de pedidos con el formato anterior ---------------------------------
    from herramientas import migrar_pedidos as mig
    mig.CARPETA_RESPALDOS = Path(os.environ.get("TEMP", ".")) / f"respaldo_{BASE}"
    viejo_ok = await producto("Viejo", 2)
    viejos = [
        {"nombre": "Ana", "telefono": "1122334455", "items": [{"producto_id": viejo_ok, "cantidad": 1, "color": None}], "total": 1000, "estado": "pendiente"},
        {"nombre": "Bea", "telefono": "1122334466", "items": [{"producto_id": str(ObjectId()), "cantidad": 2, "color": "#fff"}], "total": 5000, "estado": "pendiente"},
    ]
    ids_viejos = [(await db.pedidos.insert_one(dict(x))).inserted_id for x in viejos]
    stock_antes = await stock(viejo_ok)
    resumen = await mig.migrar(aplicar=False)
    comprobar("migración en modo prueba no escribe", resumen["a_migrar"] == 2 and await db.pedidos.count_documents({"_id": {"$in": ids_viejos}, "version_esquema": {"$exists": True}}) == 0)
    resumen = await mig.migrar(aplicar=True)
    comprobar("migración aplica a los 2 pedidos viejos", resumen["migrados"] == 2, resumen)
    comprobar("se generó un respaldo", Path(resumen.get("respaldo", "x")).exists())
    m1 = await db.pedidos.find_one({"_id": ids_viejos[0]})
    m2 = await db.pedidos.find_one({"_id": ids_viejos[1]})
    comprobar("conserva datos originales", m1["nombre"] == "Ana" and m1["total"] == 1000 and m1["estado_anterior"] == "pendiente")
    comprobar("agrega número, fecha, comprador e historial", m1["numero"].startswith("ARZ-") and m1["creado"] and m1["comprador"]["nombre"] == "Ana" and m1["historial"])
    comprobar("nombre del producto si existe, vacío si no", m1["items"][0]["nombre"] == "Viejo" and m2["items"][0]["nombre"] is None and m2["items"][0]["color"] == "#fff")
    comprobar("migración no toca el stock", await stock(viejo_ok) == stock_antes)
    resumen = await mig.migrar(aplicar=True)
    comprobar("volver a migrar no hace nada", resumen["a_migrar"] == 0)
    r = await servicio.cambiar_estado(ids_viejos[0], "cancelado", usuario="pruebas")
    comprobar("cancelar un pedido migrado no suma stock que nunca se reservó", await stock(viejo_ok) == stock_antes)
    numeros = [p["numero"] async for p in db.pedidos.find({"numero": {"$exists": True}})]
    comprobar("números de pedido únicos", len(numeros) == len(set(numeros)))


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
sys.exit(1 if fallas else 0)
