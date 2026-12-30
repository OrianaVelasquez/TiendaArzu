"""Pruebas de la etapa D2: colores con su propio stock (variantes) y paleta.

Usan una base DESCARTABLE (nunca "mi_tienda") que se borra al terminar, y
toman una "huella" de la base real y de static/fotos/ antes y después para
comprobar que no cambiaron. Los pedidos se crean solo en la base de prueba.

    .venv/Scripts/python.exe pruebas/probar_panel_variantes.py
"""

import asyncio
import hashlib
import os
import re
import sys
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path

BASE = f"arzu_pruebas_{uuid.uuid4().hex[:8]}"
os.environ["MONGODB_DB"] = BASE
os.environ["CORREO_MODO"] = "prueba"   # correos en memoria: nunca sale nada
# Límite de pedidos por IP muy alto: las pruebas crean muchos pedidos desde la misma IP
os.environ["PEDIDOS_POR_IP_15_MIN"] = os.environ["PEDIDOS_POR_IP_DIA"] = "100000"
os.environ["MEDIA_LOCAL_DIR"] = tempfile.mkdtemp(prefix="arzu_variantes_")
os.environ["ALMACENAMIENTO"] = "local"
os.environ["ENTORNO"] = "desarrollo"
RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

import httpx  # noqa: E402
from bson import ObjectId, json_util  # noqa: E402
from pydantic import ValidationError  # noqa: E402

import config  # noqa: E402
from database import db  # noqa: E402
from main import app  # noqa: E402
from models.pedido import ItemPedido  # noqa: E402
from models.producto import (CambioStockColores, ProductoCambios, ProductoNuevo,  # noqa: E402
                             SepararStock)
from security import crear_token, hashear  # noqa: E402
from servicios import acceso, colores, medios, panel_pedidos, productos  # noqa: E402
from servicios import pedidos as servicio_pedidos  # noqa: E402

assert db.name == BASE and BASE != "mi_tienda"

ORIGEN = "https://prueba"
CLAVE_DUENA = "Collares de Perlas 2026"
CLAVE_EDITOR = "Pulseras Tejidas 2026"
resultados = []


def comprobar(nombre, condicion, detalle=""):
    resultados.append((nombre, bool(condicion)))
    print(("OK   " if condicion else "FALLA"), nombre, detalle if not condicion else "")


def cliente(ip="127.0.0.1", origen=ORIGEN):
    transporte = httpx.ASGITransport(app=app, client=(ip, 5000))
    return httpx.AsyncClient(transport=transporte, base_url=ORIGEN, headers={"Origin": origen} if origen else {})


async def ingresar(c, usuario, password):
    r = await c.post("/admin/api/ingresar", json={"usuario": usuario, "password": password})
    assert r.status_code == 200, r.text
    pagina = await c.get("/admin")
    return re.search(r'<meta name="csrf" content="([^"]+)"', pagina.text).group(1)


def huella_carpeta(carpeta: Path) -> str:
    total = hashlib.sha256()
    for ruta in sorted(carpeta.rglob("*")):
        if ruta.is_file():
            total.update(str(ruta.relative_to(carpeta)).encode())
            total.update(ruta.read_bytes())
    return total.hexdigest()


async def huella_real():
    from pymongo import AsyncMongoClient
    otro = AsyncMongoClient(os.environ["MONGODB_URL"])
    real = otro["mi_tienda"]
    resumen = {}
    for nombre in sorted(await real.list_collection_names()):
        documentos = await real[nombre].find({}).sort("_id", 1).to_list()
        resumen[nombre] = hashlib.sha256(json_util.dumps(documentos, sort_keys=True).encode()).hexdigest()
    await otro.close()
    return resumen


def invalido(modelo, datos):
    try:
        modelo(**datos)
        return None
    except ValidationError as error:
        return error.errors()[0]["msg"]


BASICO = {"nombre": "Aros Prueba", "categoria": "aros", "precio": 1000}


def compra(*items, nombre="Clienta Prueba"):
    """items: (producto, cantidad) o (producto, cantidad, variante_id) o (producto, cantidad, None, color)."""
    lineas = []
    for it in items:
        p, n, vid, color = (tuple(it) + (None, None))[:4]
        lineas.append({"producto_id": p, "cantidad": n, "variante_id": vid, "color": color})
    return {"nombre": nombre, "telefono": "351 234 5678", "email": "clienta@ejemplo.com", "dni": "30.123.456",
            "items": lineas}


async def doc(pid):
    return await db.productos.find_one({"_id": ObjectId(pid)})


def por_nombre(producto, nombre):
    return next(v for v in producto.get("variantes") or [] if v["nombre"] == nombre)


async def consistente(pid) -> bool:
    p = await doc(pid)
    return productos.stock_consistente(p) and p["stock"] == sum(v["stock"] for v in p.get("variantes") or [])


async def main():
    huella_antes = await huella_real()
    fotos_antes = huella_carpeta(RAIZ / "static" / "fotos")
    await acceso.asegurar_indices()
    await medios.asegurar_indices()
    await productos.asegurar_indices()
    await colores.asegurar_indices()
    await servicio_pedidos.asegurar_indices()
    await db.usuarios.insert_one({"username": "duena_prueba", "password": hashear(CLAVE_DUENA),
                                  "rol": "duena", "tienda_id": config.TIENDA_ID})
    await db.usuarios.insert_one({"username": "editor_prueba", "password": hashear(CLAVE_EDITOR),
                                  "rol": "editor", "tienda_id": config.TIENDA_ID})
    DUENA = {"Authorization": f"Bearer {crear_token('duena_prueba')}", "User-Agent": "prueba-api"}

    # ================================================== 1. Modelos
    color = lambda n, h, s=0, **e: {"nombre": n, "hex": h, "stock": s, **e}  # noqa: E731
    comprobar("modelo: un producto con colores y su stock es válido",
              invalido(ProductoNuevo, {**BASICO, "variantes": [color("Rojo", "#c0392b", 3)]}) is None)
    for nombre, cambios in [
        ("stock general junto con colores", {"stock": 3, "variantes": [color("Rojo", "#c0392b", 3)]}),
        ("colores compartidos en un producto nuevo", {"colores": ["#c0392b"]}),
        ("dos colores con el mismo nombre (mayúsculas y tildes)",
         {"variantes": [color("Rosá", "#ffc0cb"), color(" rosa ", "#ff0000")]}),
        ("más de 12 colores", {"variantes": [color(f"C{i}", "#000000") for i in range(13)]}),
        ("un código que no es de color", {"variantes": [color("Rojo", "red; x:url(//malo)")]}),
        ("un nombre de color vacío", {"variantes": [color("   ", "#000000")]}),
        ("un nombre de color de 31 caracteres", {"variantes": [color("a" * 31, "#000000")]}),
        ("stock negativo en un color", {"variantes": [color("Rojo", "#c0392b", -1)]}),
        ("un campo que no existe en un color", {"variantes": [color("Rojo", "#c0392b", oculto=1)]}),
    ]:
        comprobar(f"modelo: rechaza {nombre}", invalido(ProductoNuevo, {**BASICO, **cambios}) is not None)
    comprobar("modelo: al editar, un color no lleva «stock» (se cambia aparte)",
              invalido(ProductoCambios, {**BASICO, "version": 1, "variantes": [
                  {"id": "v0000abcd", "nombre": "Rojo", "hex": "#c0392b", "stock": 9}]}) is not None)
    comprobar("modelo: al editar, «stock_inicial» solo va en colores nuevos",
              invalido(ProductoCambios, {**BASICO, "version": 1, "variantes": [
                  {"id": "v0000abcd", "nombre": "Rojo", "hex": "#c0392b", "stock_inicial": 2}]}) is not None)
    comprobar("modelo: al editar, un id de color inválido se rechaza",
              invalido(ProductoCambios, {**BASICO, "version": 1, "variantes": [
                  {"id": "../x", "nombre": "Rojo", "hex": "#c0392b"}]}) is not None)
    for suma in (7, 14):
        error = invalido(SepararStock, {"anterior": 10, "variantes": [color("Rojo", "#c0392b", suma - 2),
                                                                     color("Negro", "#222222", 2)]})
        comprobar(f"modelo: separar 10 unidades con un reparto de {suma} se rechaza",
                  error and "exactamente 10" in error, error)
    comprobar("modelo: separar con un reparto exacto es válido",
              invalido(SepararStock, {"anterior": 10, "variantes": [color("Rojo", "#c0392b", 6),
                                                                   color("Negro", "#222222", 4)]}) is None)
    comprobar("modelo: cambiar el stock de un color dos veces en el mismo pedido se rechaza",
              invalido(CambioStockColores, {"colores": [{"id": "v0000abcd", "anterior": 1, "nuevo": 2},
                                                        {"id": "v0000abcd", "anterior": 1, "nuevo": 3}]}) is not None)
    comprobar("modelo: un pedido con un id de color inválido se rechaza",
              invalido(ItemPedido, {"producto_id": str(ObjectId()), "cantidad": 1, "variante_id": "{$ne:1}"})
              is not None)
    nombre_limpio = ProductoNuevo(**{**BASICO, "variantes": [color("  Verde\x00 agua\t", "#7FFFD4", 1)]})
    comprobar("modelo: limpia el nombre y normaliza el código del color",
              nombre_limpio.variantes[0].nombre == "Verde agua" and nombre_limpio.variantes[0].hex == "#7fffd4",
              nombre_limpio.model_dump())

    async with cliente() as c, cliente(ip="127.0.0.2") as ce, cliente(origen=None) as tienda, \
            cliente(origen=None) as anonimo:
        h = {"X-CSRF-Token": await ingresar(c, "duena_prueba", CLAVE_DUENA)}
        he = {"X-CSRF-Token": await ingresar(ce, "editor_prueba", CLAVE_EDITOR)}

        async def crear(nombre, variantes, cliente_=c, cabeceras=h, **extra):
            r = await cliente_.post("/admin/api/productos", headers=cabeceras, json={
                **BASICO, "nombre": nombre, "variantes": variantes, **extra})
            assert r.status_code == 201, r.text
            return r.json()["producto"]["id"]

        async def pedir(*items, nombre="Clienta Prueba"):
            # Por el checkout de la tienda, con retiro en el local (POST /pedidos/ se retiró en la etapa F)
            return await tienda.post("/checkout/pedidos",
                                     json={**compra(*items, nombre=nombre), "entrega": {"metodo": "retiro"}})

        async def editar_colores(pid, variantes, cliente_=c, cabeceras=h, **extra):
            p = await doc(pid)
            return await cliente_.post(f"/admin/api/productos/{pid}", headers=cabeceras, json={
                "nombre": p["nombre"], "categoria": p["categoria"], "precio": p["precio"], "tipo": p.get("tipo"),
                "descripcion": p.get("descripcion") or "", "imagenes": [], "version": p.get("version") or 0,
                "variantes": variantes, **extra})

        def como_editada(p, **cambios_por_nombre):
            salida = []
            for v in productos.variantes_de(p):
                item = {"id": v["id"], "nombre": v["nombre"], "hex": v["hex"], "activa": productos.activa(v)}
                item.update(cambios_por_nombre.get(v["nombre"], {}))
                salida.append(item)
            return salida

        # ================================================== 2. Crear con colores
        r = await c.post("/admin/api/productos", headers=h, json={**BASICO, "nombre": "Aros Trío", "variantes": [
            color("Rojo", "#c0392b", 3), color("Negro", "#222222", 0), color("Verde", "#2e8b57", 2, a_paleta=True)]})
        comprobar("panel: crear un producto con tres colores → 201", r.status_code == 201, r.text[:200])
        trio = r.json()["producto"]["id"]
        p = await doc(trio)
        ids = [v["id"] for v in p["variantes"]]
        comprobar("…el total es la suma de los colores (3 + 0 + 2 = 5)", p["stock"] == 5 and await consistente(trio))
        comprobar("…cada color tiene un id permanente, distinto y con formato fijo",
                  len(set(ids)) == 3 and all(re.fullmatch(r"v[0-9a-f]{8}", i) for i in ids))
        comprobar("…con su orden y habilitados", [v["orden"] for v in p["variantes"]] == [0, 1, 2]
                  and all(v["activa"] for v in p["variantes"]))
        comprobar("…y sin colores compartidos", p["colores"] == [])
        evento = await db.auditoria.find_one({"accion": "producto_creado", "detalle.producto": trio})
        comprobar("…la Actividad registra cada color con su stock",
                  evento and evento["detalle"].get("colores") == [{"color": "Rojo", "stock": 3},
                                                                  {"color": "Negro", "stock": 0},
                                                                  {"color": "Verde", "stock": 2}],
                  evento and evento.get("detalle"))
        paleta = {x["nombre"] for x in await colores.listar()}
        comprobar("…«Guardar también en la paleta» guarda solo los colores marcados",
                  "Verde" in paleta and "Rojo" not in paleta, paleta)
        r = await c.post("/admin/api/productos", headers=h, json={**BASICO, "stock": 3, "variantes": [
            color("Rojo", "#c0392b", 3)]})
        comprobar("panel: crear con stock general y colores a la vez → 422", r.status_code == 422)
        r = await c.post("/admin/api/productos", headers=h, json={**BASICO, "colores": ["#c0392b"]})
        comprobar("panel: crear con colores compartidos → 422", r.status_code == 422)
        rojo, negro, verde = ids

        # ================================================== 3. Lo que ve la tienda
        publico = (await tienda.get(f"/productos/{trio}")).json()
        comprobar("tienda: cada color con nombre, código y stock",
                  publico["variantes"] == [{"id": rojo, "nombre": "Rojo", "hex": "#c0392b", "stock": 3},
                                           {"id": negro, "nombre": "Negro", "hex": "#222222", "stock": 0},
                                           {"id": verde, "nombre": "Verde", "hex": "#2e8b57", "stock": 2}],
                  publico["variantes"])
        comprobar("tienda: los colores compartidos se arman de los colores habilitados",
                  publico["colores"] == ["#c0392b", "#222222", "#2e8b57"] and publico["stock"] == 5)
        comprobar("tienda: el color agotado sigue visible (la ficha lo muestra tachado)",
                  any(v["id"] == negro and v["stock"] == 0 for v in publico["variantes"]))

        # ================================================== 4. Comprar por color
        r = await pedir((trio, 2, rojo))
        comprobar("pedido: comprar 2 de Rojo → 201", r.status_code == 201, r.text[:200])
        pedido_rojo = r.json()["id"]
        p = await doc(trio)
        comprobar("…descuenta de Rojo y del total en la misma operación (Rojo 1, total 3)",
                  por_nombre(p, "Rojo")["stock"] == 1 and p["stock"] == 3 and await consistente(trio))
        item = (await db.pedidos.find_one({"_id": ObjectId(pedido_rojo)}))["items"][0]
        comprobar("…el pedido guarda una copia del color (id, nombre y código)",
                  item.get("variante") == {"id": rojo, "nombre": "Rojo", "hex": "#c0392b"}
                  and item["color"] == "#c0392b", item)
        antes = await doc(trio)
        n_pedidos = await db.pedidos.count_documents({})
        r = await pedir((trio, 1, negro))
        comprobar("pedido: un color sin stock → 409 y no se crea nada",
                  r.status_code == 409 and "Negro" in r.text and await db.pedidos.count_documents({}) == n_pedidos,
                  r.text)
        r = await pedir((trio, 1))
        comprobar("pedido: sin elegir color en un producto con colores → 422 «Elegí un color»",
                  r.status_code == 422 and "Elegí un color" in r.text, r.text)
        r = await pedir((trio, 1, rojo), (trio, 5, verde))
        comprobar("pedido: dos colores, uno sin stock suficiente → 409",
                  r.status_code == 409 and "Verde" in r.text, r.text)
        comprobar("…todo o nada: Rojo no se descontó y no hay pedido nuevo",
                  await doc(trio) == antes and await db.pedidos.count_documents({}) == n_pedidos)
        r = await pedir((trio, 1, rojo), (trio, 1, rojo))
        comprobar("pedido: dos líneas del mismo color suman (2 de Rojo con 1 en stock → 409)",
                  r.status_code == 409 and await doc(trio) == antes)
        r = await pedir((trio, 1, None, "#2E8B57"))
        comprobar("pedido: un carrito anterior con solo el código se acepta si es de un único color",
                  r.status_code == 201 and por_nombre(await doc(trio), "Verde")["stock"] == 1, r.text[:200])
        pedido_verde = r.json()["id"]
        r = await pedir((trio, 1, None, "#123456"))
        comprobar("pedido: un código que no es de ninguno de sus colores → 422, nunca otro color",
                  r.status_code == 422)
        r = await pedir((trio, 1, "v00000000"))
        comprobar("pedido: un color que no existe → 409", r.status_code == 409)

        # Dos colores con el mismo código: el código solo no alcanza
        gemelos = await crear("Aros Gemelos", [color("Rosa", "#ffc0cb", 2), color("Rosa viejo", "#ffc0cb", 2)])
        r = await pedir((gemelos, 1, None, "#ffc0cb"))
        comprobar("pedido: un código que comparten dos colores → 422 (no se elige uno solo)",
                  r.status_code == 422 and (await doc(gemelos))["stock"] == 4)

        # Concurrencia: la última unidad de un color
        ultima = await crear("Aros Última", [color("Azul", "#1f4e79", 1), color("Blanco", "#ffffff", 5)])
        azul, blanco = [v["id"] for v in (await doc(ultima))["variantes"]]
        respuestas = await asyncio.gather(*[pedir((ultima, 1, azul), nombre=f"Clienta {i}") for i in range(8)])
        codigos = sorted(x.status_code for x in respuestas)
        p = await doc(ultima)
        comprobar("concurrencia: 8 compras de la última unidad de Azul → exactamente una se crea",
                  codigos.count(201) == 1 and codigos.count(409) == 7, codigos)
        comprobar("…Azul queda en 0, nunca negativo, y el total sigue sincronizado",
                  por_nombre(p, "Azul")["stock"] == 0 and p["stock"] == 5 and await consistente(ultima))
        respuestas = await asyncio.gather(*[pedir((ultima, 1, blanco), nombre=f"Clienta B{i}") for i in range(7)])
        p = await doc(ultima)
        comprobar("concurrencia: 7 compras de Blanco con 5 en stock → 5 se crean y Blanco queda en 0",
                  sorted(x.status_code for x in respuestas).count(201) == 5 and por_nombre(p, "Blanco")["stock"] == 0
                  and p["stock"] == 0 and await consistente(ultima))

        # ================================================== 5. Checkout por color
        r = await tienda.post("/checkout/resumen", json={"items": [
            {"producto_id": trio, "cantidad": 1, "variante_id": verde},
            {"producto_id": trio, "cantidad": 1, "variante_id": negro},
            {"producto_id": trio, "cantidad": 1}]})
        lineas = r.json()["items"]
        comprobar("checkout: cada línea dice su color y su stock",
                  lineas[0]["variante"] == {"id": verde, "nombre": "Verde", "hex": "#2e8b57"}
                  and lineas[0]["stock"] == 1 and lineas[0]["disponible"], lineas[0])
        comprobar("checkout: un color agotado → «sin_stock», sin elegir → «elegir_color»",
                  lineas[1]["motivo"] == "sin_stock" and lineas[2]["motivo"] == "elegir_color"
                  and r.json()["listo"] is False, lineas)

        # ================================================== 6. Deshabilitar un color
        r = await editar_colores(trio, como_editada(await doc(trio), Verde={"activa": False}))
        comprobar("panel: deshabilitar Verde → 200", r.status_code == 200, r.text[:200])
        p = await doc(trio)
        comprobar("…no toca su stock ni el total", por_nombre(p, "Verde")["stock"] == 1 and p["stock"] == 2
                  and not por_nombre(p, "Verde")["activa"])
        publico = (await tienda.get(f"/productos/{trio}")).json()
        comprobar("tienda: el color deshabilitado no aparece y su stock no se vende",
                  verde not in [v["id"] for v in publico["variantes"]] and publico["stock"] == 1
                  and "#2e8b57" not in publico["colores"], publico)
        r = await tienda.post("/checkout/resumen", json={"items": [{"producto_id": trio, "cantidad": 1,
                                                                    "variante_id": verde}]})
        linea = r.json()["items"][0]
        comprobar("checkout: un color deshabilitado en el carrito → «color», nunca se reemplaza",
                  linea["motivo"] == "color" and linea["variante"] is None and linea["disponible"] is False
                  and "Elegí otro color" in " ".join(r.json()["problemas"]), r.json())
        r = await tienda.post("/checkout/pedidos", json={**compra((trio, 1, verde)), "entrega": {
            "metodo": "retiro", "direccion": {"codigo_postal": "5000", "provincia": "Córdoba",
                                              "localidad": "Córdoba", "calle": "x", "numero": "1"}}})
        comprobar("checkout: confirmar con un color deshabilitado → 409 y no se reserva",
                  r.status_code == 409 and por_nombre(await doc(trio), "Verde")["stock"] == 1, r.text)
        r = await pedir((trio, 1, None, "#2e8b57"))
        comprobar("pedido: un carrito anterior con el código de un color deshabilitado → 409",
                  r.status_code == 409)

        # B: un pedido de un color deshabilitado que se cancela devuelve a ese color
        await servicio_pedidos.cambiar_estado(ObjectId(pedido_verde), "cancelado", usuario="pruebas")
        p = await doc(trio)
        comprobar("cancelar: la unidad vuelve a Verde aunque esté deshabilitado (Verde 2, total 3)",
                  por_nombre(p, "Verde")["stock"] == 2 and p["stock"] == 3 and await consistente(trio))
        comprobar("…Verde sigue deshabilitado y esas unidades no se venden",
                  not por_nombre(p, "Verde")["activa"] and (await tienda.get(f"/productos/{trio}")).json()["stock"] == 1)
        # Vencer: Rojo deshabilitado con un pedido pendiente
        r = await editar_colores(trio, como_editada(await doc(trio), Rojo={"activa": False}))
        await db.pedidos.update_one({"_id": ObjectId(pedido_rojo)},
                                    {"$set": {"reserva_vence": servicio_pedidos.ahora() - timedelta(minutes=1)}})
        vencidos = await servicio_pedidos.vencer_reservas()
        p = await doc(trio)
        comprobar("vencer: el pedido vence y las 2 unidades vuelven a Rojo (deshabilitado)",
                  vencidos >= 1 and por_nombre(p, "Rojo")["stock"] == 3 and p["stock"] == 5
                  and not por_nombre(p, "Rojo")["activa"] and await consistente(trio))
        comprobar("…sin volver a habilitarlo: la tienda no vende Rojo",
                  (await tienda.get(f"/productos/{trio}")).json()["stock"] == 0)
        r = await editar_colores(trio, como_editada(await doc(trio), Rojo={"activa": True}, Verde={"activa": True}))
        comprobar("panel: volver a habilitar Rojo y Verde → vuelven a la venta",
                  r.status_code == 200 and (await tienda.get(f"/productos/{trio}")).json()["stock"] == 5)

        # ================================================== 7. Editar mientras se vende
        p = await doc(trio)
        r = await pedir((trio, 1, rojo))
        pedido_rojo2 = r.json()["id"]
        r = await c.post(f"/admin/api/productos/{trio}", headers=h, json={
            "nombre": p["nombre"], "categoria": p["categoria"], "precio": p["precio"], "imagenes": [],
            "version": p["version"], "variantes": como_editada(p, Rojo={"nombre": "Rojo cereza"})})
        q = await doc(trio)
        comprobar("editar: renombrar un color con la versión vista, después de una venta → 200",
                  r.status_code == 200, r.text[:200])
        comprobar("…la venta no se pisa: Rojo sigue en 2 y el total en 4",
                  por_nombre(q, "Rojo cereza")["stock"] == 2 and q["stock"] == 4 and await consistente(trio))
        item = (await db.pedidos.find_one({"_id": ObjectId(pedido_rojo)}))["items"][0]
        comprobar("…los pedidos guardan el nombre que tenía al comprar", item["variante"]["nombre"] == "Rojo")
        evento = await db.auditoria.find_one({"accion": "producto_colores", "detalle.producto": trio},
                                             sort=[("_id", -1)])
        comprobar("…la Actividad registra el cambio de nombre del color",
                  evento and {"tipo": "nombre", "id": rojo, "antes": "Rojo", "despues": "Rojo cereza"}
                  in evento["detalle"]["cambios"], evento and evento["detalle"])
        r = await editar_colores(trio, [v for v in como_editada(await doc(trio)) if v["id"] != negro])
        comprobar("editar: dejar afuera un color existente → 422 «quitar_color» (se quita con «Quitar»)",
                  r.status_code == 422 and r.json()["detail"]["codigo"] == "quitar_color")
        r = await editar_colores(trio, como_editada(await doc(trio)) + [
            {"id": "v99999999", "nombre": "Fantasma", "hex": "#000000"}])
        comprobar("editar: un id de color que no existe → 409", r.status_code == 409)
        antes = await doc(trio)
        r = await editar_colores(trio, como_editada(antes) + [
            {"nombre": "Dorado", "hex": "#d4af37", "stock_inicial": 4, "a_paleta": False}])
        p = await doc(trio)
        comprobar("editar: agregar un color con stock inicial 4 → el total sube 4 en la misma operación",
                  r.status_code == 200 and por_nombre(p, "Dorado")["stock"] == 4
                  and p["stock"] == antes["stock"] + 4 and await consistente(trio), r.text[:200])
        dorado = por_nombre(p, "Dorado")["id"]
        r = await editar_colores(trio, como_editada(p) + [{"nombre": "dorado", "hex": "#ffd700"}])
        comprobar("editar: un color nuevo con el nombre de otro → 422", r.status_code == 422)
        p = await doc(trio)
        r = await c.post(f"/admin/api/productos/{trio}", headers=h, json={
            "nombre": p["nombre"], "categoria": p["categoria"], "precio": p["precio"], "imagenes": [],
            "version": p["version"] - 1, "variantes": como_editada(p, Negro={"nombre": "Negro mate"})})
        comprobar("editar: con una versión vieja → 409 y no cambia nada",
                  r.status_code == 409 and await doc(trio) == p)
        r = await editar_colores(trio, como_editada(p), colores=["#000000"])
        comprobar("editar: mandar colores compartidos a un producto con colores propios → 422",
                  r.status_code == 422)

        # ================================================== 8. Stock por color
        p = await doc(trio)
        sr, sn = por_nombre(p, "Rojo cereza")["stock"], por_nombre(p, "Negro")["stock"]
        r = await c.post(f"/admin/api/productos/{trio}/stock", headers=h, json={"colores": [
            {"id": rojo, "anterior": sr, "nuevo": sr + 3}, {"id": negro, "anterior": sn, "nuevo": 6}]})
        q = await doc(trio)
        comprobar("stock: cambiar dos colores a la vez → 200 y el total se ajusta con la diferencia",
                  r.status_code == 200 and por_nombre(q, "Negro")["stock"] == 6
                  and q["stock"] == p["stock"] + 3 + 6 - sn and await consistente(trio), r.text[:200])
        evento = await db.auditoria.find_one({"accion": "producto_stock", "detalle.producto": trio},
                                             sort=[("_id", -1)])
        comprobar("…la Actividad registra el antes y después de cada color",
                  evento and {"id": negro, "color": "Negro", "antes": sn, "despues": 6} in evento["detalle"]["colores"])
        r = await c.post(f"/admin/api/productos/{trio}/stock", headers=h, json={"colores": [
            {"id": rojo, "anterior": sr, "nuevo": 0}, {"id": negro, "anterior": 6, "nuevo": 1}]})
        detalle = r.json()["detail"]
        comprobar("stock: con el stock viejo de un color → 409 con el stock actual de cada color",
                  r.status_code == 409 and detalle["codigo"] == "stock_cambio"
                  and detalle["colores"][rojo] == sr + 3, detalle)
        comprobar("…todo o nada: Negro tampoco cambió", por_nombre(await doc(trio), "Negro")["stock"] == 6)
        r = await c.post(f"/admin/api/productos/{trio}/stock", headers=h, json={"anterior": 10, "nuevo": 2})
        comprobar("stock: el stock general de un producto con colores → 409 «stock_por_color»",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "stock_por_color")
        q = await doc(trio)
        r = await tienda.patch(f"/productos/{trio}/stock", headers=DUENA, json={"colores": [
            {"id": dorado, "anterior": por_nombre(q, "Dorado")["stock"], "nuevo": 1}]})
        comprobar("API: PATCH /productos/{id}/stock por color → 200 con el stock de cada color",
                  r.status_code == 200 and r.json()["colores"][dorado] == 1
                  and r.json()["stock"] == (await doc(trio))["stock"] and await consistente(trio), r.text)
        evento = await db.auditoria.find_one({"accion": "producto_stock", "detalle.producto": trio, "origen": "api"})
        comprobar("…queda en la Actividad con origen API", evento is not None)
        r = await anonimo.patch(f"/productos/{trio}/stock", json={"colores": [
            {"id": dorado, "anterior": 1, "nuevo": 50}]})
        comprobar("API: sin token → 401 y no cambia", r.status_code == 401
                  and por_nombre(await doc(trio), "Dorado")["stock"] == 1)

        # ================================================== 9. Separar el stock compartido
        simple = (await db.productos.insert_one({
            "nombre": "Collar Viejo", "categoria": "collares", "precio": 4000.0, "colores": ["#d4af37", "#c0c0c0"],
            "fotos": [], "stock": 10})).inserted_id
        simple = str(simple)
        reparto = lambda a, b: [color("Dorado", "#d4af37", a), color("Plateado", "#c0c0c0", b, a_paleta=True)]  # noqa: E731
        r = await c.post(f"/admin/api/productos/{simple}/separar", headers=h,
                         json={"anterior": 10, "variantes": reparto(5, 2)})
        comprobar("separar: un reparto que no suma (7 de 10) → 422", r.status_code == 422)
        r = await c.post(f"/admin/api/productos/{simple}/separar", headers=h,
                         json={"anterior": 10, "variantes": reparto(10, 4)})
        comprobar("separar: un reparto que se pasa (14 de 10) → 422", r.status_code == 422)
        r = await pedir((simple, 1, None, "#d4af37"))
        pedido_simple = r.json()["id"]
        comprobar("pedido: un producto con colores compartidos se compra como antes (10 → 9)",
                  r.status_code == 201 and (await doc(simple))["stock"] == 9)
        r = await c.post(f"/admin/api/productos/{simple}/separar", headers=h,
                         json={"anterior": 10, "variantes": reparto(6, 4)})
        comprobar("separar: con una venta en el medio (vio 10, hay 9) → 409 «stock_cambio»",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "stock_cambio"
                  and r.json()["detail"]["stock"] == 9)
        r = await c.post(f"/admin/api/productos/{simple}/separar", headers=h,
                         json={"anterior": 9, "variantes": reparto(5, 4)})
        comprobar("separar: con un pedido abierto del producto → 409 «pedidos_abiertos»",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "pedidos_abiertos"
                  and "variantes" not in await doc(simple))
        await servicio_pedidos.cambiar_estado(ObjectId(pedido_simple), "cancelado", usuario="pruebas")
        r = await c.post(f"/admin/api/productos/{simple}/separar", headers=h,
                         json={"anterior": 10, "variantes": reparto(6, 4)})
        p = await doc(simple)
        comprobar("separar: sin pedidos abiertos y con reparto exacto → 200",
                  r.status_code == 200 and [v["stock"] for v in p["variantes"]] == [6, 4]
                  and p["stock"] == 10 and await consistente(simple), r.text[:200])
        comprobar("…los colores compartidos quedan guardados como historia", p["colores"] == ["#d4af37", "#c0c0c0"])
        evento = await db.auditoria.find_one({"accion": "producto_stock_separado", "detalle.producto": simple})
        comprobar("…la Actividad registra el stock y el reparto",
                  evento and evento["detalle"]["stock"] == 10 and len(evento["detalle"]["reparto"]) == 2)
        comprobar("…y «Plateado» quedó en la paleta", "Plateado" in {x["nombre"] for x in await colores.listar()})
        r = await c.post(f"/admin/api/productos/{simple}/separar", headers=h,
                         json={"anterior": 10, "variantes": reparto(6, 4)})
        comprobar("separar: otra vez → 409 «ya_separado»", r.status_code == 409
                  and r.json()["detail"]["codigo"] == "ya_separado")
        r = await pedir((simple, 1, None, "#c0c0c0"))
        comprobar("pedido: el carrito anterior con «Plateado» sigue funcionando (un único color con ese código)",
                  r.status_code == 201 and por_nombre(await doc(simple), "Plateado")["stock"] == 3)
        await servicio_pedidos.cambiar_estado(ObjectId(r.json()["id"]), "cancelado", usuario="pruebas")
        sin_colores = (await db.productos.insert_one({"nombre": "Pulsera Sola", "categoria": "pulseras",
                                                      "precio": 900.0, "fotos": [], "stock": 3})).inserted_id
        r = await pedir((str(sin_colores), 1, dorado))
        comprobar("pedido: elegir un color en un producto sin colores → 422", r.status_code == 422)
        r = await editar_colores(str(sin_colores), [{"nombre": "Rojo", "hex": "#ff0000", "stock_inicial": 3}])
        comprobar("editar: agregar colores a un producto sin colores → 422 (se separa el stock)",
                  r.status_code == 422 and r.json()["detail"]["codigo"] == "sin_colores")

        # ================================================== 10. Quitar un color
        r = await c.post(f"/admin/api/productos/{trio}/colores/{dorado}/quitar", headers=h)
        comprobar("quitar: un color con stock → 409 «color_con_stock»",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "color_con_stock")
        quitar = await crear("Aros Quitar", [color("Rojo", "#ff0000", 2), color("Negro", "#000000", 0),
                                             color("Gris", "#888888", 1)])
        qr, qn, qg = [v["id"] for v in (await doc(quitar))["variantes"]]
        r = await pedir((quitar, 1, qr))
        abierto_rojo = r.json()["id"]
        r = await c.post(f"/admin/api/productos/{quitar}/colores/{qn}/quitar", headers=h)
        p = await doc(quitar)
        comprobar("quitar: Negro sin stock se quita aunque haya un pedido abierto de Rojo",
                  r.status_code == 200 and qn not in [v["id"] for v in p["variantes"]] and await consistente(quitar),
                  r.text[:200])
        evento = await db.auditoria.find_one({"accion": "producto_color_quitado", "detalle.producto": quitar})
        comprobar("…queda en la Actividad", evento and evento["detalle"]["color"] == "Negro")
        r = await pedir((quitar, 1, qg))
        pedido_gris = r.json()["id"]
        comprobar("…Gris vendido: queda en 0", por_nombre(await doc(quitar), "Gris")["stock"] == 0)
        for estado in ("pendiente_pago", "pagado", "preparando"):
            if estado != "pendiente_pago":
                await servicio_pedidos.cambiar_estado(ObjectId(pedido_gris), estado, usuario="pruebas")
            r = await c.post(f"/admin/api/productos/{quitar}/colores/{qg}/quitar", headers=h)
            comprobar(f"quitar: Gris con un pedido {estado} que lo incluye → 409 «pedidos_abiertos»",
                      r.status_code == 409 and r.json()["detail"]["codigo"] == "pedidos_abiertos")
        await servicio_pedidos.cambiar_estado(ObjectId(pedido_gris), "despachado", usuario="pruebas")
        r = await ce.post(f"/admin/api/productos/{quitar}/colores/{qg}/quitar", headers=he)
        comprobar("quitar: con el pedido ya despachado, el editor quita Gris → 200", r.status_code == 200,
                  r.text[:200])
        item = (await db.pedidos.find_one({"_id": ObjectId(pedido_gris)}))["items"][0]
        comprobar("…el pedido conserva la copia del color quitado",
                  item["variante"] == {"id": qg, "nombre": "Gris", "hex": "#888888"})
        detalle = (await c.get(f"/admin/pedidos/{pedido_gris}")).text
        comprobar("…y el panel lo sigue mostrando con su nombre", "Gris" in detalle)
        r = await c.post(f"/admin/api/productos/{quitar}/colores/{qr}/quitar", headers=h)
        comprobar("quitar: el último color → 409 «ultimo_color»",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "ultimo_color")
        r = await c.post(f"/admin/api/productos/{quitar}/colores/v12345678/quitar", headers=h)
        comprobar("quitar: un color que no está → 404", r.status_code == 404)
        await servicio_pedidos.cambiar_estado(ObjectId(abierto_rojo), "cancelado", usuario="pruebas")
        comprobar("…cancelar el pedido de Rojo devuelve a Rojo", por_nombre(await doc(quitar), "Rojo")["stock"] == 2
                  and await consistente(quitar))

        # ================================================== 11. Permisos y seguridad
        r = await anonimo.post(f"/admin/api/productos/{trio}/separar", json={"anterior": 1, "variantes": []})
        comprobar("seguridad: separar sin sesión → 401 o 403", r.status_code in (401, 403))
        r = await c.post(f"/admin/api/productos/{trio}/colores/{dorado}/quitar")
        comprobar("seguridad: quitar sin token CSRF → 403", r.status_code == 403)
        r = await anonimo.post("/admin/api/colores", json={"nombre": "Lila", "hex": "#c8a2c8"})
        comprobar("seguridad: crear un color de la paleta sin sesión → 401 o 403", r.status_code in (401, 403))
        malo = "<img src=x onerror=alert(1)>"
        xss = await crear("Aros XSS", [color(malo, "#000001", 1)], cliente_=ce, cabeceras=he)
        ficha = (await c.get(f"/admin/productos/{xss}")).text
        comprobar("seguridad: un nombre de color con HTML se escapa en la ficha",
                  "<img src=x" not in ficha and "&lt;img" in ficha)
        bloque = re.search(r'<script type="application/json" id="datos-producto">(.*?)</script>', ficha, re.S)
        comprobar("…y en los datos JSON de la ficha no hay «<»", bloque and "<" not in bloque.group(1))
        listado = (await c.get("/admin/productos")).text
        comprobar("…también en el listado", "<img src=x" not in listado)
        catalogo = (await tienda.get("/productos-tienda")).text
        comprobar("…y en el catálogo de la tienda", "<img src=x" not in catalogo)

        # ================================================== 12. Paleta
        r = await c.post("/admin/api/colores", headers=h, json={"nombre": "Lila", "hex": "#C8A2C8"})
        comprobar("paleta: crear un color → 201", r.status_code == 201 and r.json()["color"]["hex"] == "#c8a2c8",
                  r.text)
        lila = r.json()["color"]["id"]
        r = await ce.post("/admin/api/colores", headers=he, json={"nombre": " LÍLA ", "hex": "#000000"})
        comprobar("paleta: otro con el mismo nombre (mayúsculas y tildes) → 409",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "color_repetido")
        verde_paleta = next(x for x in await colores.listar() if x["nombre"] == "Verde")
        antes = await doc(trio)
        r = await c.post(f"/admin/api/colores/{verde_paleta['id']}", headers=h,
                         json={"nombre": "Verde botella", "hex": "#006a4e"})
        comprobar("paleta: editar un color → 200", r.status_code == 200)
        comprobar("…no cambia los productos que lo usan", await doc(trio) == antes)
        r = await c.post(f"/admin/api/colores/{lila}/desactivar", headers=h)
        activos = {x["nombre"] for x in (await c.get("/admin/api/colores")).json()["colores"]}
        todos = {x["nombre"] for x in (await c.get("/admin/api/colores?todos=1")).json()["colores"]}
        comprobar("paleta: un color desactivado no se ofrece, pero sigue en la lista completa",
                  r.status_code == 200 and "Lila" not in activos and "Lila" in todos)
        pagina = await c.get("/admin/colores")
        comprobar("paleta: la página de colores abre", pagina.status_code == 200 and "Verde botella" in pagina.text)
        for accion in ("color_creado", "color_editado", "color_desactivado"):
            comprobar(f"paleta: «{accion}» queda en la Actividad",
                      await db.auditoria.count_documents({"accion": accion}) >= 1)
        actividad = await c.get("/admin/actividad")
        comprobar("panel: la Actividad abre con los eventos de colores", actividad.status_code == 200)

        # ================================================== 13. Tablero
        tablero = await panel_pedidos.stock()
        sin = [(f["nombre"], f["color"]) for f in tablero["sin_stock"]]
        comprobar("tablero: los avisos son por color (Aros Última: Azul y Blanco sin stock)",
                  ("Aros Última", "Azul") in sin and ("Aros Última", "Blanco") in sin, sin)
        await editar_colores(ultima, como_editada(await doc(ultima), Azul={"activa": False}))
        sin = [(f["nombre"], f["color"]) for f in (await panel_pedidos.stock())["sin_stock"]]
        comprobar("tablero: un color deshabilitado no avisa", ("Aros Última", "Azul") not in sin
                  and ("Aros Última", "Blanco") in sin, sin)
        inicio = await c.get("/admin")
        comprobar("panel: el inicio abre con los avisos por color", inicio.status_code == 200 and "Blanco" in inicio.text)
        ficha = await c.get(f"/admin/productos/{simple}")
        comprobar("panel: la ficha de un producto separado abre", ficha.status_code == 200)
        ficha = await c.get(f"/admin/productos/{sin_colores}")
        comprobar("panel: la ficha de un producto sin colores abre", ficha.status_code == 200)

        # ================================================== 14. Todo sincronizado
        todos_ok = True
        async for p in db.productos.find({"variantes.0": {"$exists": True}}):
            todos_ok &= productos.stock_consistente(p) and all(v["stock"] >= 0 for v in p["variantes"])
        comprobar("al final: todos los productos con colores tienen el total igual a la suma, sin negativos",
                  todos_ok)

    # ================================================== Limpieza
    from pymongo import AsyncMongoClient
    otro = AsyncMongoClient(os.environ["MONGODB_URL"])
    await otro.drop_database(BASE)
    eliminada = BASE not in await otro.list_database_names()
    await otro.close()
    import shutil
    shutil.rmtree(os.environ["MEDIA_LOCAL_DIR"], ignore_errors=True)
    intacta = await huella_real() == huella_antes and huella_carpeta(RAIZ / "static" / "fotos") == fotos_antes
    comprobar("la base real y static/fotos no cambiaron", intacta)
    print(f"\nBase de prueba {BASE} eliminada: {eliminada} | base real intacta: {intacta}")
    ok = sum(1 for _, r in resultados if r)
    print(f"{ok}/{len(resultados)} pruebas OK")
    sys.exit(0 if ok == len(resultados) else 1)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        # Si algo se cortó a mitad de camino, la base descartable igual se borra
        async def _borrar():
            from pymongo import AsyncMongoClient
            otro = AsyncMongoClient(os.environ["MONGODB_URL"])
            if BASE.startswith("arzu_pruebas_") and BASE != "mi_tienda":
                await otro.drop_database(BASE)
            await otro.close()
        asyncio.run(_borrar())
